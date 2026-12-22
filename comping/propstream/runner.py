"""PropStream browser runner (Playwright, sync API, headed Chromium).

  comping capture login
  comping capture deal --address "866 Steven St, Sun Prairie, WI" --out deals/866-steven-st

It drives the signed-in PropStream web app like a person would (search, open the
property, open the Comparables tab, change the filters, open photo viewers) and
records the JSON the app itself loads (`page.on("response")`). It never calls a
PropStream endpoint directly, except fetching the photo URLs the viewer shows.
It never types, reads or stores a password: sign-in is done by hand in the window
it opens. The browser profile lives under <data dir>/browser-profile, but
PropStream's session cookies end when the window closes, so `capture deal` waits
(up to 10 minutes) for a manual sign-in whenever the app shows its login page at
start-up. `capture login` is the same wait on its own.

Pacing and safety: one window, one tab, 2-4 s between actions that hit the
server. On a login page, a CAPTCHA or an unrecognised page it saves
<out>/failure.png and stops with a non-zero exit. It never retries in a loop.

All page-reading logic lives in this file. The pure helpers at the top have
tests (tests/test_runner.py); everything below `# --- browser` needs a browser.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse, parse_qs

import yaml

from comping.propstream import address as addr, mapper, photos

APP_URL = "https://app.propstream.com"
SEARCH_URL = APP_URL + "/search"
LOGIN_HOST = "login.propstream.com"
LOGIN_WAIT_S = 600
RADII = (0.5, 1.0, 2.0)
MIN_SOLD = 10                     # (kept for reference: the old raw-row target)
MIN_USABLE = 10                   # tight pull: usable sales wanted before stopping (sparse areas widen)
TIGHT_MONTHS = 12
WIDE_MONTHS = 18
WIDE_RADIUS = 2.0
SQFT_PCTS = (0.20, 0.25, 0.35)    # tight band first, then widened bands
WIDE_SQFT_PCT = 0.50
MIN_AREA_SALES = 150
# area pull: start at 2 mi / 18 months, widen one step at a time while the
# distinct sold sales seen stay under MIN_AREA_SALES
# (observed 2026-12-05: the app never returns rows beyond about 1 mile, whatever
# distance is typed, so only the months step adds sales)
AREA_LADDER = ((2.0, 18), (2.0, 24))
ROW_CAP = 100                     # the app returns at most this many rows per search
PAUSE_S = (2.0, 4.0)
HAND_WAIT_S = 600                 # how long the person has to open the house themselves
HAND_PREFIX = "Your turn:"        # the interface shows a log line that starts like this
PHOTO_PAUSE_S = (0.8, 1.6)


class CaptureError(RuntimeError):
    """Stop the run: a page the runner must not handle on its own."""


class SecurityStop(CaptureError):
    """Sign-in page, CAPTCHA / human check or an unknown page: stop everything
    (never retried). Other CaptureErrors are script stalls: a multi-house run
    skips that house and keeps the signed-in window."""


# ------------------------------------------------------------- pure helpers

def slugify(address: str) -> str:
    """'866 Steven St, Sun Prairie, WI' -> '866-steven-st-sun-prairie-wi'."""
    s = re.sub(r"[^a-z0-9]+", "-", (address or "").lower()).strip("-")
    return s or "deal"


def data_dir() -> Path:
    return Path(os.environ.get("COMPING_DATA_DIR", "data"))


def profile_dir() -> Path:
    return data_dir() / "browser-profile"


def classify_response(method: str, url: str) -> Optional[dict]:
    """Which app request is this? {'kind': 'detail', 'id', 'm'} for
    GET /property/<id>?m=..., {'kind': 'comparables'} for POST /property/comparables,
    else None. Mirrors capture.js."""
    try:
        u = urlparse(url)
    except ValueError:
        return None
    p = u.path
    if re.search(r"/property/comparables/?$", p):
        return {"kind": "comparables"} if (method or "GET").upper() == "POST" else None
    m = re.search(r"/property/(\d+)/?$", p)
    q = parse_qs(u.query)
    if m and "m" in q:
        return {"kind": "detail", "id": m.group(1), "m": q["m"][0]}
    return None


def property_id_from_url(url: str) -> Optional[str]:
    m = re.search(r"/search/(\d+)(?:[/?#]|$)", urlparse(url).path + "/")
    return m.group(1) if m else None


def classify_page(url: str, text: str = "", frame_urls: Optional[list] = None) -> str:
    """'login', 'captcha', 'app' or 'unknown' from the URL, visible text and
    frame URLs."""
    host = (urlparse(url).hostname or "").lower()
    low = (text or "").lower()
    frames = " ".join(frame_urls or []).lower()
    if re.search(r"recaptcha|hcaptcha|turnstile|challenges\.cloudflare|captcha", frames) or \
            re.search(r"captcha|verify you are (a )?human|are you a robot|unusual traffic", low):
        return "captcha"
    if host == LOGIN_HOST or host.startswith("login.") or "/login" in urlparse(url).path:
        return "login"
    if host == "app.propstream.com":
        return "app"
    return "unknown"


def sqft_band(subject_sf: Optional[float], pct: float) -> tuple[Optional[int], Optional[int]]:
    if not subject_sf:
        return None, None
    return int(math.floor(subject_sf * (1 - pct))), int(math.ceil(subject_sf * (1 + pct)))


def months_back(d: date, months: int) -> date:
    return mapper._months_before(d, months)


def ui_date(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def sold_sales(rows: list[dict], subject_id: Optional[str] = None) -> list[dict]:
    """Distinct sold sales in a comparables response (M and P rows merged),
    subject left out."""
    return [r for r in mapper.dedupe_rows([x for x in rows if isinstance(x, dict)])
            if mapper._pid(r, None) != str(subject_id)]


def _row_num(r: dict, *keys) -> Optional[float]:
    for k in keys:
        v = mapper._num(r.get(k))
        if v is not None:
            return v
    return None


def tight_ladder() -> list[tuple[float, float, int]]:
    """The tight pull's steps, (miles, sq ft band, months), in order: the
    distance first, then the size band, then the months (12 -> 18 -> 24) at
    the widest distance and band."""
    steps = [(m, p, TIGHT_MONTHS) for p in SQFT_PCTS for m in RADII]
    steps += [(RADII[-1], SQFT_PCTS[-1], mo) for mo in (18, 24)]
    return steps


def band_size(ps_size: Optional[float], owner_gla: Optional[float],
              owner_bsmt: Optional[float]) -> tuple[Optional[float], str]:
    """(size for the sq ft band, basis). When PropStream's size for the subject
    equals the owner's above-ground size plus finished basement (and not the
    above-ground alone), PropStream sizes in this market count the finished
    lower level: the band then uses that total, so neighbors are compared like
    with like. Otherwise the owner's size, else PropStream's."""
    from comping import sizes
    if (ps_size and owner_gla and owner_bsmt
            and ps_size > owner_gla * (1 + 2 * sizes.MATCH)
            and abs(ps_size - (owner_gla + owner_bsmt)) <= sizes.MATCH * (owner_gla + owner_bsmt)):
        return owner_gla + owner_bsmt, "total"
    return (owner_gla or ps_size), "above_grade"


def usable_sales(rows: list[dict], subject: dict, pct: float) -> list[dict]:
    """Distinct sold rows that can be comps: the subject's kind (never another
    kind), size known, and inside +/-pct of the subject's size (any known size
    when the subject's is unknown)."""
    gla = subject.get("gla")
    kind = subject.get("kind") or "house"
    out = []
    for r in sold_sales(rows, subject.get("id")):
        if mapper.is_same_kind(r, None, kind) is False:
            continue
        sf = (_row_num(r, "squareFeet", "livingSquareFeet")
              if subject.get("size_basis") == "total"
              else _row_num(r, "livingSquareFeet", "squareFeet"))
        if not sf:
            continue
        if gla and abs(sf - gla) / gla > pct:
            continue
        out.append(r)
    return out


def rank_rows(rows: list[dict], subject: dict, max_n: int) -> list[dict]:
    """Up to max_n distinct sold rows of the subject's kind nearest it in size
    and distance: single-family for a house or twin home, condos for a condo.
    subject: {'id', 'gla', 'lat', 'lon'} and, for a condo, 'kind': 'condo',
    'address', 'parcel', 'subdivision'. Score = |dGLA|/GLA + distance/2 mi; a
    condo in the subject's building scores 1.0 better, one in its complex
    (subdivision) 0.5 better."""
    gla, lat, lon = subject.get("gla"), subject.get("lat"), subject.get("lon")
    kind = subject.get("kind") or "house"
    sub = str(subject.get("subdivision") or "").strip().lower()
    scored = []
    for r in sold_sales(rows, subject.get("id")):
        if mapper.is_same_kind(r, None, kind) is False:
            continue                       # another kind of property: never a candidate
        bonus = 0.0
        if kind == "condo":
            a = r.get("address")
            addr = r.get("streetAddress") or (a.get("streetAddress") if isinstance(a, dict)
                                              else a)
            if mapper.same_building(addr, r.get("apn"), subject.get("address"),
                                    subject.get("parcel")):
                bonus = 1.0
            elif sub and str(r.get("subdivision") or "").strip().lower() == sub:
                bonus = 0.5
        sf = (_row_num(r, "squareFeet", "livingSquareFeet")
              if subject.get("size_basis") == "total"
              else _row_num(r, "livingSquareFeet", "squareFeet"))
        d = mapper._num(r.get("distanceFromSubject"))
        d = d if d is not None else mapper.haversine_mi(
            lat, lon, _row_num(r, "latitude"), _row_num(r, "longitude"))
        size_part = abs(sf - gla) / gla if (sf and gla) else 1.0
        dist_part = (d / 2.0) if d is not None else 1.0
        scored.append((size_part + dist_part - bonus, mapper._pid(r, None), r))
    scored.sort(key=lambda x: (x[0], x[1] or ""))
    out, seen = [], set()
    for _, pid, r in scored:
        if pid in seen:
            continue
        seen.add(pid)
        out.append(r)
        if len(out) >= max_n:
            break
    return out


def assessor_subject_gla(detail: dict, log=print) -> Optional[float]:
    """The subject's living area from its public assessor card (saved, or one
    paced lookup) when PropStream has none, so the size filter can be used."""
    try:
        from comping.assessor.gather import gather
        sid = str(detail.get("id") or detail.get("propertyId"))
        recs = gather({"details": {sid: detail}, "comparables": []}, sid, data_dir(),
                      log=lambda m: None)
        g = mapper._num((recs.get(sid) or {}).get("gla_sf"))
        if g:
            log(f"subject GLA: not in PropStream, using {g:g} from the assessor card")
        return g
    except Exception as e:          # no card, no source, blocked: keep going without
        log(f"subject GLA: assessor card not available ({type(e).__name__})")
        return None


def load_extra(path: Optional[str]) -> dict:
    if not path:
        return {}
    import yaml
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a mapping at the top level")
    return data


@dataclass
class Recorder:
    """Keeps the app's own JSON responses, PII stripped at capture time."""
    details: dict = field(default_factory=dict)
    comparables: list = field(default_factory=list)
    log: list = field(default_factory=list)

    def add(self, info: dict, body: Any, request_body: Any = None) -> None:
        if body is None:
            return
        if info["kind"] == "detail":
            if isinstance(body, dict):
                self.details[info["id"]] = mapper.strip_pii(body)
        elif info["kind"] == "comparables":
            req = request_body
            if isinstance(req, str):
                try:
                    req = json.loads(req)
                except ValueError:
                    req = {}
            rows = body if isinstance(body, list) else _rows_of(body)
            self.comparables.append({"body": mapper.strip_pii(req or {}),
                                     "rows": mapper.strip_pii(rows)})

    def capture(self) -> dict:
        return {"details": self.details, "comparables": self.comparables,
                "runner_log": self.log}


def _rows_of(body: Any) -> list:
    """Comparables response may be a list or wrap the list in an object."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for k in ("comparables", "properties", "results", "items", "data", "rows"):
            if isinstance(body.get(k), list):
                return body[k]
    return []


# --- browser ---------------------------------------------------------------

def _pause(lo_hi=PAUSE_S) -> None:
    time.sleep(random.uniform(*lo_hi))


def _say(msg: str) -> None:
    print(msg, flush=True)


class Runner:
    def __init__(self, page, out: Optional[Path], recorder: Optional[Recorder] = None):
        self.page = page
        self.out = out
        self.rec = recorder or Recorder()
        self.viewed: set = set()
        self.address_match: Optional[dict] = None    # how the typed address was matched
        self._typed = ""                             # what the search box holds
        page.on("response", self._on_response)

    # ---- observing
    def _on_response(self, resp) -> None:
        try:
            info = classify_response(resp.request.method, resp.url)
            if not info or resp.status != 200:
                return
            try:
                body = resp.json()
            except Exception:
                return
            self.rec.add(info, body, resp.request.post_data)
        except Exception:
            pass   # never break the page

    def log(self, msg: str) -> None:
        self.rec.log.append(msg)
        _say(msg)

    # ---- safety
    def fail(self, msg: str, kind=None) -> None:
        if self.out is not None:
            try:
                self.out.mkdir(parents=True, exist_ok=True)
                self.page.screenshot(path=str(self.out / "failure.png"), full_page=False)
                msg += f" (screenshot: {self.out / 'failure.png'})"
            except Exception:
                pass
        raise (kind or CaptureError)(msg)

    def check(self, where: str) -> None:
        p = self.page
        try:
            text = p.locator("body").inner_text(timeout=3000)[:5000]
        except Exception:
            text = ""
        state = classify_page(p.url, text, [f.url for f in p.frames])
        if state == "login":
            self.fail(f"{where}: PropStream shows the sign-in page. Run `comping capture login` "
                      "and sign in by hand, then retry", SecurityStop)
        if state == "captcha":
            self.fail(f"{where}: PropStream shows a CAPTCHA or human check. Stopped; "
                      "a person has to deal with it in the browser", SecurityStop)
        if state != "app":
            self.fail(f"{where}: unrecognised page {p.url}", SecurityStop)

    def close_updates_popup(self) -> None:
        """The 'PropStream Updates' dialog on the search page has a Close button.
        Only used on the search page, before any property panel is open."""
        btn = self.page.get_by_role("button", name="Close", exact=True)
        try:
            btn.first.wait_for(state="visible", timeout=4000)
            btn.first.click(timeout=2000)
            self.page.wait_for_timeout(600)
        except Exception:
            pass

    # ---- waiting on the app's own requests
    def _wait_response(self, pred: Callable[[dict], bool], action: Callable[[], None],
                       what: str, timeout_ms: int = 30000):
        def match(resp):
            info = classify_response(resp.request.method, resp.url)
            return bool(info) and pred(info)
        try:
            with self.page.expect_response(match, timeout=timeout_ms) as ri:
                action()
            resp = ri.value
        except CaptureError:
            raise
        except Exception:
            self.check(what)
            self.fail(f"{what}: the app did not load the expected data")
        self.page.wait_for_timeout(300)   # let the listener store the body
        return resp

    def _wait_until(self, cond: Callable[[], bool], what: str, timeout_s: float = 30) -> None:
        end = time.time() + timeout_s
        while time.time() < end:
            if cond():
                return
            self.page.wait_for_timeout(250)
        self.check(what)
        self.fail(f"{what}: timed out")

    # ---- steps
    def open_search(self) -> None:
        self.page.goto(SEARCH_URL, wait_until="domcontentloaded")
        try:
            self.page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:
            pass
        self.check("opening search")
        self.close_updates_popup()

    def search_address(self, address: str, by_hand: bool = False) -> str:
        """Find and open the property meant by an address as a person typed it;
        returns its property id. Spellings that find nothing are retried in
        other forms (address.queries), and the listed house that fits best is
        opened. When none is clearly it, by_hand lets the person open the right
        one in the window; otherwise the search fails."""
        text, notes, seen = self._find_suggestion(address)
        if text is not None:
            pid = self._open_suggestion(text)
            opened = mapper._address(self.rec.details[pid]) if pid else ""
            if pid and addr.contradicts(text, opened):
                self.log(f"chose {text!r} but {opened!r} opened")
                pid = None
            if pid:
                self.address_match = {"typed": address, "matched": text, "notes": notes,
                                      "by_hand": False}
                self.log(f"subject property id {pid}")
                return pid
        listed = "; ".join(seen[:5]) or "nothing"
        self.log(f"no clear match for {address!r}; PropStream listed: {listed}")
        self.check("address suggestions")       # signed out is not a missing address
        if not by_hand:
            self.fail(f"PropStream has no clear match for {address!r}. It listed: {listed}")
        pid = self._open_by_hand(address, listed)
        self.address_match = {"typed": address, "by_hand": True, "notes": [],
                              "matched": mapper._address(self.rec.details[pid])}
        self.log(f"subject property id {pid} (opened by hand)")
        return pid

    def _type_search(self, text: str) -> None:
        p = self.page
        box = p.get_by_placeholder(re.compile(r"Enter State, County, City", re.I))
        if not self._typed:
            try:
                box.first.wait_for(state="visible", timeout=15000)
            except Exception:
                self.check("search box")
                self.fail("search box not found on the search page")
            box.first.click()
        # the placeholder vanishes on focus, so type into the focused element
        p.keyboard.press("ControlOrMeta+a")
        p.keyboard.press("Backspace")
        if self._typed:
            p.wait_for_timeout(400)         # let the previous list go
        p.keyboard.type(text, delay=60)
        self._typed = text

    def _listed(self) -> list:
        """Visible options that are street addresses. Focusing the box shows a
        "Recent Searches" list (also role=option) whose hidden copy stays in the
        page, so only visible ones count."""
        opts = self.page.get_by_role("option")
        out = []
        for j, t in enumerate([t.strip() for t in opts.all_inner_texts()[:60]]):
            if addr.parse(t) and opts.nth(j).is_visible():
                out.append(t)
        return out

    def _find_suggestion(self, address: str) -> tuple:
        """(suggestion text or None, notes on how it differs, all addresses
        listed). An exact match is taken at once; anything less waits until
        every spelling was tried, so a better one can still turn up."""
        found: dict = {}                    # suggestion text -> the query that listed it
        self._typed = ""
        for k, q in enumerate(addr.queries(address)):
            self._type_search(q)
            last, same, end = None, 0, time.time() + (12 if k == 0 else 6)
            while time.time() < end:
                texts = self._listed()
                m, _ = addr.best_match(address, texts)
                if m and m.cost == 0:
                    self.log(f"suggestion chosen: {texts[m.index]}")
                    return texts[m.index], [], list(found) + texts
                same = same + 1 if texts == last else 0
                last = texts
                # an empty list may still be loading: give it longer to settle
                if same >= (3 if texts else 6):
                    break
                self.page.wait_for_timeout(500)
            for t in last or []:
                found.setdefault(t, q)
        texts = list(found)
        m, tied = addr.best_match(address, texts)
        if m is None:
            if tied:
                self.log("more than one house fits: " + "; ".join(texts[i] for i in tied))
            # the likeliest first, for the message
            return None, [], [texts[i] for i in tied] or texts
        text = texts[m.index]
        self.log(f"suggestion chosen: {text}"
                 + (f" (typed {address!r}: {'; '.join(m.notes)})" if m.notes else ""))
        if found[text] != self._typed:      # list it again so it can be clicked
            self._type_search(found[text])
        return text, m.notes, texts

    def _click_suggestion(self, text: str) -> bool:
        opts = self.page.get_by_role("option")
        end = time.time() + 12
        while time.time() < end:
            for j, t in enumerate(opts.all_inner_texts()[:60]):
                if t.strip() == text and opts.nth(j).is_visible():
                    try:
                        opts.nth(j).click(timeout=6000)
                        return True
                    except Exception:
                        return False
            self.page.wait_for_timeout(500)
        return False

    def _open_suggestion(self, text: str) -> Optional[str]:
        """Choose a suggestion and open its property. The property id, or None
        when it did not open (sign-in pages and the like still stop the run)."""
        p = self.page
        _pause()
        if not self._click_suggestion(text):
            # the option would not take a click (an address searched before can
            # show only as a "recent search" that will not): run the typed search
            # with the Search button and open the result card with this address
            self.log("suggestion click did not land: running the typed search instead")
            btn = p.get_by_role("button", name="Search", exact=True)
            try:
                btn.first.click(timeout=5000)
            except Exception:
                p.keyboard.press("Enter")
        details = p.get_by_text("Details", exact=True)
        try:
            details.first.wait_for(state="visible", timeout=20000)
            opener = details.first
        except Exception:
            # several properties matched (e.g. "S 12th St" and "S 12th Pl"): the
            # results list shows a card per property; open the one whose title is
            # this address
            opener = self._result_card(text)
            if opener is None:
                self.check("property card")
                self.log("the property card (with its Details button) did not appear")
                return None
            self.log(f"several properties matched: opening the card titled {text!r}")
        _pause()
        try:
            self._wait_response(lambda i: i["kind"] == "detail", lambda: opener.click(),
                                "opening the property")
            p.wait_for_url(re.compile(r"/search/\d+"), timeout=20000)
            pid = property_id_from_url(p.url)
            self._wait_until(lambda: pid in self.rec.details, "subject detail data")
        except SecurityStop:
            raise
        except Exception as e:
            self.log(f"the property page did not open: {e}")
            return None
        return pid

    def _open_by_hand(self, address: str, listed: str) -> str:
        """The window is open and signed in: ask the person to open the right
        house there, and carry on from the property page they open."""
        p = self.page
        start = property_id_from_url(p.url)
        self.log(f"{HAND_PREFIX} PropStream has no clear match for {address}. In the PropStream "
                 f"window, search for the house and open its Details page. The tool carries on "
                 f"from there. (Waiting up to {HAND_WAIT_S // 60} minutes.)")
        end = time.time() + HAND_WAIT_S
        while time.time() < end:
            try:
                p.wait_for_timeout(1000)
                pid = property_id_from_url(p.url)
            except Exception:
                raise CaptureError("the PropStream window was closed before a house was opened")
            if pid and pid != start and pid in self.rec.details:
                return pid
        self.check("waiting for the house to be opened")
        self.fail(f"PropStream has no clear match for {address}, and no house was opened by hand. "
                  f"It listed: {listed}")

    def _result_card(self, suggestion: str):
        """The results-list title link of exactly this address, or None. The
        list writes "3420 S 12th St Sheboygan, WI 53081" (no comma after the
        street); matched on the full title text."""
        street = suggestion.split(",")[0].strip()
        rest = ",".join(suggestion.split(",")[1:]).strip()
        title = re.compile(rf"^\s*{re.escape(street)}\s*,?\s*{re.escape(rest)}\s*$", re.I)
        loc = self.page.get_by_text(title)
        try:
            loc.first.wait_for(state="visible", timeout=5000)
        except Exception:
            return None
        n = loc.count()
        if n == 1:
            return loc.first
        # the same address can come back twice: the house and a land-only
        # record of its lot (no value, no sq ft). Keep the one whose card shows
        # building facts ("SQFT"); the card is the largest block around the
        # title that holds this title only once
        with_bldg = []
        for k in range(min(n, 6)):
            try:
                card_text = loc.nth(k).evaluate(
                    """(el, t) => { let c = el;
                        while (c.parentElement &&
                               c.parentElement.innerText.split(t).length - 1 <= 1) c = c.parentElement;
                        return c.innerText; }""", loc.nth(k).inner_text().strip())
            except Exception:
                continue
            if re.search(r"\bSQFT\b", card_text, re.I):
                with_bldg.append(k)
        return loc.nth(with_bldg[0]) if len(with_bldg) == 1 else None

    def open_comparables_tab(self) -> list:
        tab = self.page.get_by_text("Comparables & Nearby Listings", exact=True)
        try:
            tab.first.wait_for(state="visible", timeout=15000)
        except Exception:
            self.check("comparables tab")
            self.fail("'Comparables & Nearby Listings' tab not found")
        _pause()
        n0 = len(self.rec.comparables)
        self._wait_response(lambda i: i["kind"] == "comparables", lambda: tab.first.click(),
                            "opening the Comparables tab")
        self._wait_until(lambda: len(self.rec.comparables) > n0, "first comparables search")
        rows = self.rec.comparables[-1]["rows"]
        self.log(f"comparables tab opened: {len(rows)} rows (app defaults)")
        return rows

    def set_data_set_both(self) -> None:
        r = self.page.get_by_role("radio", name="Both", exact=True)
        try:
            r.first.wait_for(state="attached", timeout=10000)
        except Exception:
            self.fail("'Data Set: Both' radio not found on the Comparables tab")
        if r.first.is_checked():
            return
        _pause()
        n0 = len(self.rec.comparables)
        r.first.check(force=True)
        self._wait_until(lambda: len(self.rec.comparables) > n0, "data set Both")

    def apply_filters(self, want: dict, what: str) -> list:
        """want: {input name: text}. The inputs are named after the request
        fields (saleDateMin, squareFeetMax, distanceFromSubjectMax ...). Changing
        one re-runs the search after a short debounce; all changes are typed
        together and we wait for the search whose request body matches."""
        p = self.page
        changed = False
        for name, value in want.items():
            f = p.locator(f"input[name='{name}']")
            try:
                f.first.wait_for(state="visible", timeout=10000)
            except Exception:
                self.fail(f"filter '{name}' not found on the Comparables tab")
            if f.first.input_value().strip() == value:
                continue
            if not changed:
                _pause()
            changed = True
            f.first.click()
            f.first.fill(value)
            p.wait_for_timeout(250)
        if changed:
            self._wait_until(lambda: bool(self.rec.comparables) and
                             body_matches(self.rec.comparables[-1]["body"], want),
                             f"search for {what}")
        rows = self.rec.comparables[-1]["rows"] if self.rec.comparables else []
        return rows

    def open_viewer(self, pid: str) -> bool:
        """Open the photo viewer from the table row of pid, wait for its detail
        (?m=G), close the viewer. True when the detail was captured. Rows
        without a camera icon (no photos) cannot be opened and are skipped."""
        if pid in self.viewed:
            return pid in self.rec.details
        p = self.page
        closes = p.locator("button[name='close']")
        n_close = closes.count()
        if not self._reveal_row(pid):
            self.log(f"comp {pid}: row not found in the results table, skipped")
            return False
        cam = self._camera_loc(pid)
        if not cam.count():
            self.log(f"comp {pid}: no photo icon in its row (no photos), skipped")
            return False
        _pause()
        self._wait_response(lambda i: i["kind"] == "detail" and i["id"] == pid,
                            lambda: cam.first.click(timeout=10000), f"opening photos of {pid}")
        self.viewed.add(pid)
        self._wait_until(lambda: closes.count() > n_close, "photo viewer", timeout_s=10)
        p.wait_for_timeout(800)
        closes.last.click()
        self._wait_until(lambda: closes.count() == n_close, "closing the photo viewer",
                         timeout_s=10)
        return pid in self.rec.details

    def _row_loc(self, pid: str):
        return self.page.locator(f"[role='row'][row-id='M{pid}'], [role='row'][row-id='U{pid}']")

    def _camera_loc(self, pid: str):
        return self.page.locator(
            f"[role='row'][row-id='M{pid}'] [col-id='imageUrl'] svg, "
            f"[role='row'][row-id='U{pid}'] [col-id='imageUrl'] svg")

    def _reveal_row(self, pid: str) -> bool:
        """The grid (ag-grid) renders rows lazily: scroll its body viewport from
        the top until the row for pid is rendered."""
        p = self.page
        rows = self._row_loc(pid)
        vp = p.locator(".ag-body-viewport").first
        try:
            vp.evaluate("e => { e.scrollTop = 0; }")
        except Exception:
            return rows.count() > 0
        p.wait_for_timeout(300)
        for _ in range(80):
            if rows.count():
                try:
                    rows.first.scroll_into_view_if_needed(timeout=3000)
                except Exception:
                    pass
                p.wait_for_timeout(200)
                if rows.count():
                    return True
            moved = vp.evaluate("e => { const t = e.scrollTop; e.scrollTop = t + 250; "
                                "return e.scrollTop !== t; }")
            p.wait_for_timeout(300)
            if not moved:
                return rows.count() > 0
        return False


def body_matches(body: dict, want: dict) -> bool:
    """Does a comparables request body reflect the typed filter values?"""
    for k, v in want.items():
        b = (body or {}).get(k)
        if k.startswith("saleDate"):
            try:
                want_d = date(int(v[6:10]), int(v[0:2]), int(v[3:5]))
            except (ValueError, IndexError):
                return False
            if mapper.to_date(b) != want_d:
                return False
        else:
            bn, wn = mapper._num(b), mapper._num(v)
            if bn is None or wn is None or abs(bn - wn) > 1e-6:
                return False
    return True


# ------------------------------------------------------------------ commands

HOST_PORT = 9333                   # kept-open window (comping capture browser), localhost only


def _launch(pw, headless: bool = False):
    """(context, page). Attaches to the kept-open signed-in window started by
    `comping capture browser` when it is running (closing the returned context
    then only disconnects); else opens the window itself."""
    try:
        br = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{HOST_PORT}", timeout=3000)
        ctx = br.contexts[0]
        page = ctx.new_page()
        _say("attached to the open PropStream window")

        class _Attached:
            def close(self_inner):
                try:
                    page.close()
                except Exception:
                    pass
                try:
                    br.close()       # disconnects; the window stays open
                except Exception:
                    pass
        return _Attached(), page
    except Exception:
        pass
    return _open_window(pw, headless)


def _open_window(pw, headless: bool = False, port: Optional[int] = None):
    prof = profile_dir()
    prof.mkdir(parents=True, exist_ok=True)
    args = [f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1"] \
        if port else []
    ctx = pw.chromium.launch_persistent_context(
        str(prof), headless=headless, viewport={"width": 1440, "height": 900},
        accept_downloads=False, args=args)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    return ctx, page


def _signed_in(page) -> bool:
    """On the search page, with no 'Proceed' (sign out the other session)
    prompt waiting for the person."""
    if not page.url.startswith(SEARCH_URL):
        return False
    try:
        btn = page.get_by_role("button", name="Proceed", exact=True)
        return not (btn.count() and btn.first.is_visible())
    except Exception:
        return False


def wait_for_signin(page, timeout_s: int = LOGIN_WAIT_S) -> bool:
    """Let the person sign in by hand in the open window. Nothing is typed,
    read or stored by this script. True once the app's search page is open."""
    page.goto(APP_URL, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:
        pass
    if _signed_in(page):
        return True
    _say("PropStream needs a sign-in. Sign in by hand in the browser window "
         "(if it asks to sign out another session, choose Proceed); "
         f"waiting up to {timeout_s // 60} minutes...")
    end = time.time() + timeout_s
    while time.time() < end:
        if _signed_in(page):
            page.wait_for_timeout(2000)
            if _signed_in(page):
                return True
        page.wait_for_timeout(1000)
    return False


HOST_HOURS = 8
HOST_LOGIN_WAIT_S = 3600           # the kept-open window waits up to an hour for the one sign-in


def browser_host() -> int:
    """`comping capture browser`: open the PropStream window, wait for the
    person to sign in by hand, and keep it open (up to HOST_HOURS, or until it
    is closed or signed out) so capture commands attach to it instead of
    opening a new window that needs another sign-in."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx, page = _open_window(pw, port=HOST_PORT)
        try:
            if not wait_for_signin(page, timeout_s=HOST_LOGIN_WAIT_S):
                _say("Timed out waiting for sign-in.")
                return 2
            _say(f"Signed in. Keeping the window open for capture runs (up to {HOST_HOURS} h).")
            end = time.time() + HOST_HOURS * 3600
            while time.time() < end:
                if not ctx.pages:
                    _say("window closed")
                    return 0
                time.sleep(30)
            return 0
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def login() -> int:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        ctx, page = _launch(pw)
        try:
            if not wait_for_signin(page):
                _say("Timed out waiting for sign-in.")
                return 2
            _say(f"Signed in. Browser profile: {profile_dir()}")
            return 0
        finally:
            ctx.close()


def filter_values(start: date, end: date, band: tuple, miles: float) -> dict:
    """The Comparable Search inputs to type for one pull."""
    want = {"saleDateMin": ui_date(start), "saleDateMax": ui_date(end),
            "distanceFromSubjectMax": f"{miles:g}"}
    if band[0]:
        want["squareFeetMin"] = str(band[0])
    if band[1]:
        want["squareFeetMax"] = str(band[1])
    return want


def area_windows(end: date, months: int, step: int = 6) -> list[tuple[date, date]]:
    """Split the area-pull period into windows (newest first): the app returns
    at most ROW_CAP rows per search, nearest first."""
    out, hi = [], end
    for k in range(step, months + step, step):
        lo = months_back(end, min(k, months))
        out.append((lo, hi))
        hi = lo - timedelta(days=1)
        if k >= months:
            break
    return out


def split_window(lo: date, hi: date) -> tuple[tuple[date, date], tuple[date, date]]:
    """(newer half, older half) of a date window."""
    mid = lo + (hi - lo) / 2
    return (mid + timedelta(days=1), hi), (lo, mid)


def capture_deal(page, *, address: str, out: Path, premise: str = "as_is",
                 purpose: str = "offer", extra: Optional[dict] = None,
                 max_candidates: int = 20, effective: Optional[date] = None,
                 download_photos: bool = True, subject_photos: bool = False,
                 by_hand: bool = False) -> dict:
    """Drive an already open, signed-in page. Writes capture.json, deal.json and
    address_match.json to out and returns a summary dict. by_hand: someone is at
    the window and can open the house when the address has no clear match."""
    out.mkdir(parents=True, exist_ok=True)
    eff = effective or date.today()
    run = Runner(page, out)
    run.open_search()
    sid = run.search_address(address, by_hand=by_hand)
    subj = mapper.subject_from_detail(run.rec.details[sid])
    gla = subj.characteristics.gla_sf
    uch = (((extra or {}).get("subject") or {}).get("characteristics") or {})
    user_gla = mapper._num(uch.get("gla_sf"))
    band_gla, size_basis = band_size(gla, user_gla, mapper._num(uch.get("bsmt_finished_sf")))
    if size_basis == "total":
        run.log(f"subject size: PropStream {gla:g} sq ft is your {user_gla:g} above ground plus "
                f"finished basement, so PropStream sizes here count the lower level: the sq ft "
                f"band uses {band_gla:g}")
    if user_gla:
        if gla and abs(user_gla - gla) > 1:
            run.log(f"subject GLA: PropStream {gla:g}, using {user_gla:g} from --extra")
        elif not gla:
            run.log(f"subject GLA: not in PropStream, using {user_gla:g} from --extra")
        gla = user_gla
    if not gla:
        gla = assessor_subject_gla(run.rec.details[sid], run.log)
    if size_basis == "total":
        gla = band_gla
    kind = mapper.subject_kind(mapper.classify_attachment(None, run.rec.details[sid], None)[0])
    subject = {"id": sid, "gla": gla, "lat": subj.lat, "lon": subj.lon, "kind": kind,
               "size_basis": size_basis,
               "address": subj.address, "parcel": subj.parcel_id,
               "subdivision": subj.subdivision}
    if kind == "condo":
        run.log("subject is a condo: only condo sales are candidates (same building first)")
    run.log(f"subject: GLA {gla}, year built {subj.characteristics.year_built}")
    if not gla:
        run.log("subject GLA unknown: no sq ft filter, candidates ranked by distance only "
                "(give subject.characteristics.gla_sf in --extra)")
    (out / "address_match.json").write_text(json.dumps(run.address_match, indent=1),
                                            encoding="utf-8")
    run.open_comparables_tab()
    run.set_data_set_both()

    # tight pull: widen the distance, then the sq ft band, then the months, until
    # enough USABLE sales (subject's kind, size known and in the band) are seen
    tight_rows, used, usable = [], None, []
    ladder = tight_ladder()
    if not gla:                       # no size: the band changes nothing, skip those steps
        ladder = [st for st in ladder if st[1] == SQFT_PCTS[0] or st[2] != TIGHT_MONTHS]
    for k, (miles, pct, months) in enumerate(ladder):
        band = sqft_band(gla, pct)
        start = months_back(eff, months)
        rows = run.apply_filters(filter_values(start, eff, band, miles), f"{miles:g} mi")
        n = len(sold_sales(rows, sid))
        usable = usable_sales(rows, subject, pct)
        cap = " (row cap reached)" if len(rows) >= ROW_CAP else ""
        run.log(f"tight pull: {miles:g} mi, sq ft {band[0]}-{band[1]} (+/-{pct:.0%}), "
                f"last {months} months: {len(rows)} rows, {n} sold sales, "
                f"{len(usable)} usable{cap}")
        tight_rows, used = rows, {"miles": miles, "sqft_pct": pct, "sqft": band,
                                  "months": months, "usable": len(usable)}
        if len(usable) >= MIN_USABLE:
            break
        if k + 1 < len(ladder):
            nm, np_, nmo = ladder[k + 1]
            what = ("the distance" if nm != miles else "the sq ft band" if np_ != pct
                    else "the months")
            run.log(f"fewer than {MIN_USABLE} usable sales: widening {what}")

    # candidates come from the tight pull, while its rows are in the table:
    # usable sales first; the rest only when too few are usable
    picks = rank_rows(usable, subject, max_candidates)
    if len(picks) < 3:
        have = {mapper._pid(r, None) for r in picks}
        picks += [r for r in rank_rows(tight_rows, subject, max_candidates)
                  if mapper._pid(r, None) not in have][:max_candidates - len(picks)]
    run.log(f"{len(picks)} candidates picked (usable first, nearest in size and distance)")
    opened = 0
    for r in picks:
        if run.open_viewer(mapper._pid(r, None)):
            opened += 1
    run.log(f"photo viewer opened for {opened} of {len(picks)} candidates")

    # wide area pull, in windows because each search returns at most ROW_CAP rows
    # (a window that still hits the cap is split in two once); widened one step at
    # a time (AREA_LADDER) while fewer than MIN_AREA_SALES distinct sales are seen
    wide_band = sqft_band(gla, WIDE_SQFT_PCT)
    area_seen: dict = {}
    area_used = None
    for miles, months in AREA_LADDER:
        todo = [(lo, hi, True) for lo, hi in area_windows(eff, months)]
        while todo:
            lo, hi, may_split = todo.pop(0)
            try:
                rows = run.apply_filters(filter_values(lo, hi, wide_band, miles),
                                         f"area {miles:g} mi {lo}..{hi}")
            except SecurityStop:
                raise
            except CaptureError as e:
                if not area_seen:
                    raise
                # one area window that never answers (a stall, not a sign-out):
                # keep the sales already seen rather than lose the house
                run.log(f"area pull: {miles:g} mi, {lo} to {hi}: no answer ({e}); "
                        "window skipped, keeping the sales already seen")
                try:
                    run.page.keyboard.press("Escape")
                except Exception:
                    pass
                continue
            for r in sold_sales(rows, sid):
                area_seen[(mapper._pid(r, None), str(mapper._row_date(r)))] = 1
            capped = len(rows) >= ROW_CAP
            run.log(f"area pull: {miles:g} mi, sq ft {wide_band[0]}-{wide_band[1]}, "
                    f"{lo} to {hi}: {len(rows)} rows, {len(sold_sales(rows, sid))} sold sales"
                    + (" (row cap reached" + (": splitting the window)" if may_split
                                              else ": nearest only)") if capped else ""))
            if capped and may_split:
                a_, b_ = split_window(lo, hi)
                todo[0:0] = [(a_[0], a_[1], False), (b_[0], b_[1], False)]
        area_used = {"miles": miles, "months": months, "distinct_sales": len(area_seen)}
        run.log(f"area pull at {miles:g} mi / {months} months: {len(area_seen)} distinct "
                "sold sales so far")
        if len(area_seen) >= MIN_AREA_SALES:
            break
        if (miles, months) != AREA_LADDER[-1]:
            run.log(f"fewer than {MIN_AREA_SALES} area sales: widening the area pull")

    capd = run.rec.capture()
    (out / "capture.json").write_text(json.dumps(capd, indent=1, default=str), encoding="utf-8")

    photo_dir = out / "photos"
    got = failed = planned = 0
    if download_photos:
        plan = photos.download_plan(capd, mapper.sale_matches(capd, sid))
        if subject_photos:      # back-test: the subject's own sale listing photos
            sdet = run.rec.details.get(sid) or {}
            chosen = mapper.pick_image_set(sdet, mapper._row_date(sdet))
            for n, url in enumerate((chosen or {}).get("urls") or [], start=1):
                plan.append({"comp_id": "subject", "url": photos._full_url(url),
                             "dest": f"subject/{n}.jpg"})
            run.log(f"subject photos: {len((chosen or {}).get('urls') or [])} from its "
                    "sale listing" if chosen else "subject photos: no qualifying set")
        planned = len(plan)
        run.log(f"photo plan: {planned} images from qualifying image sets")
        if plan:
            got, failed = _download(page.context.request, plan, photo_dir, run)
    deal = mapper.build_deal(capd, subject_property_id=sid, purpose=purpose, premise=premise,
                             effective_date=eff.isoformat(), photo_dir=str(photo_dir),
                             extra=extra or {})
    (out / "deal.json").write_text(json.dumps(deal, indent=1, default=str), encoding="utf-8")
    summary = {"subject_id": sid, "candidates": len(deal["candidates"]),
               "area_sales": len(deal["area_sales"]), "photos_planned": planned,
               "photos_saved": got, "photos_failed": failed, "tight_pull": used}
    run.log(f"wrote {out / 'capture.json'} and {out / 'deal.json'}: {summary}")
    capd["runner_log"] = run.rec.log
    (out / "capture.json").write_text(json.dumps(capd, indent=1, default=str), encoding="utf-8")
    return summary


# --------------------------------------------------- twin-home (attachment) pull

TWIN_MONTHS = 24
TWIN_MILES = 1.0                   # the app returns nothing beyond about a mile
TWIN_SQFT = (500, 4000)            # wide band: overrides the app's default band
TWIN_PRICE = (200000, 400000)
TWIN_MAX_VIEWERS = 25              # photo viewers opened per anchor, at most


def load_anchors(path: Path) -> dict:
    """The twin pull plan (YAML): {anchors: [{address, why}], months, miles,
    price: [lo, hi], max_viewers}. Every anchor address is searched (its own
    detail, listing text and photos are captured) and its comparables are
    pulled for `months` within `miles`."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    anchors = [a if isinstance(a, dict) else {"address": str(a)}
               for a in data.get("anchors") or []]
    anchors = [a for a in anchors if a.get("address")]
    if not anchors:
        raise ValueError(f"{path}: no anchors (list of addresses) given")
    price = data.get("price") or list(TWIN_PRICE)
    return {"anchors": anchors, "months": int(data.get("months") or TWIN_MONTHS),
            "miles": float(data.get("miles") or TWIN_MILES),
            "price": (float(price[0]), float(price[1])),
            "max_viewers": int(data.get("max_viewers") or TWIN_MAX_VIEWERS)}


def twin_targets(rows: list[dict], price: tuple, max_n: int,
                 skip: Optional[set] = None) -> list[dict]:
    """Sold rows that look like twin homes from the row alone (zero lot line by
    the parcel pattern, or a condo-platted twin home), in the price band, newest
    first: the rows whose photo viewer to open."""
    from comping.attachment import classify, is_condo_twin
    skip = skip or set()
    out = []
    for r in sold_sales(rows):
        pid = mapper._pid(r, None)
        amt = _row_num(r, "lastSaleAmount")
        if pid in skip or amt is None or not (price[0] <= amt <= price[1]):
            continue
        t, src, _ = classify(r, None, None, year_built=_row_num(r, "yearBuilt"))
        if t == "zero_lot_line" or is_condo_twin(src):
            out.append(r)
    out.sort(key=lambda r: mapper._row_date(r) or date.min, reverse=True)
    return out[:max_n]


def capture_twins(page, *, plan: dict, out: Path, effective: Optional[date] = None) -> dict:
    """Drive an already open, signed-in page through the twin pull plan. Writes
    <out>/capture_twins.json (merged into the deal by `capture rebuild`)."""
    out.mkdir(parents=True, exist_ok=True)
    eff = effective or date.today()
    run = Runner(page, out)
    opened = 0
    for a in plan["anchors"]:
        run.open_search()
        sid = run.search_address(a["address"])
        run.log(f"anchor {a['address']} ({a.get('why') or 'twin pull'}): property {sid}")
        run.open_comparables_tab()
        run.set_data_set_both()
        seen: list = []
        for lo, hi in area_windows(eff, plan["months"]):
            rows = run.apply_filters(filter_values(lo, hi, TWIN_SQFT, plan["miles"]),
                                     f"twins {a['address']} {lo}..{hi}")
            seen += rows
            run.log(f"  {lo} to {hi}: {len(rows)} rows, {len(sold_sales(rows))} sold"
                    + (" (row cap reached: nearest only)" if len(rows) >= ROW_CAP else ""))
            # the table shows the last search only: open viewers while it is shown
            for r in twin_targets(rows, plan["price"], plan["max_viewers"],
                                  skip=set(run.rec.details)):
                if run.open_viewer(mapper._pid(r, None)):
                    opened += 1
    capd = run.rec.capture()
    (out / "capture_twins.json").write_text(json.dumps(capd, indent=1, default=str),
                                            encoding="utf-8")
    summary = {"anchors": len(plan["anchors"]), "details": len(capd["details"]),
               "searches": len(capd["comparables"]), "viewers_opened": opened}
    run.log(f"wrote {out / 'capture_twins.json'}: {summary}")
    return summary


def twins(args) -> int:
    from playwright.sync_api import sync_playwright
    plan = load_anchors(Path(args.anchors))
    out = Path(args.out)
    with sync_playwright() as pw:
        ctx, page = _launch(pw)
        try:
            if not wait_for_signin(page):
                print("capture stopped: nobody signed in to PropStream within "
                      f"{LOGIN_WAIT_S // 60} minutes", file=sys.stderr)
                return 2
            print(json.dumps(capture_twins(page, plan=plan, out=out), indent=1))
            return 0
        except CaptureError as e:
            print(f"capture stopped: {e}", file=sys.stderr)
            return 3
        finally:
            ctx.close()


_IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")


def is_image(body: Optional[bytes]) -> bool:
    """A JPEG, PNG, GIF or WebP file, not an error page served with status 200."""
    if not body or len(body) < 64:
        return False
    return body.startswith(_IMAGE_MAGIC) or (body[:4] == b"RIFF" and body[8:12] == b"WEBP")


PHOTO_PROGRESS_EVERY = 25     # a progress line so a long download never looks stuck


def _download(request, plan: list, photo_dir: Path, run: Runner) -> tuple[int, int]:
    got = failed = 0
    bad_streak = 0
    for item in plan:
        dest = photo_dir / item["dest"]
        if dest.is_file() and dest.stat().st_size > 0:
            got += 1
            continue
        err = None
        try:
            resp = request.get(item["url"], timeout=30000)
            ok = resp.ok and is_image(resp.body())
            if resp.ok and not ok:
                err = "not an image"
        except Exception as e:
            ok, resp = False, None
            err = str(e).splitlines()[0][:160]
        if ok:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(resp.body())
            got += 1
            bad_streak = 0
        else:
            failed += 1
            bad_streak += 1
            status = err if err else (resp.status if resp is not None else "error")
            if bad_streak == 1 or bad_streak % 10 == 0:
                run.log(f"photo {item['url']}: {status}")
            if bad_streak >= 5 and got == 0:
                run.log("photo server keeps failing; skipping the remaining photos")
                failed += len(plan) - got - failed
                break
        done = got + failed
        if done % PHOTO_PROGRESS_EVERY == 0 and done < len(plan):
            run.log(f"photos: {done} of {len(plan)} done")
        _pause(PHOTO_PAUSE_S)
    run.log(f"photos: {got} saved, {failed} not saved")
    return got, failed


def deal(args) -> int:
    from playwright.sync_api import sync_playwright
    out = Path(args.out)
    extra = load_extra(args.extra)
    with sync_playwright() as pw:
        ctx, page = _launch(pw)
        try:
            if not wait_for_signin(page):
                print("capture stopped: nobody signed in to PropStream within "
                      f"{LOGIN_WAIT_S // 60} minutes", file=sys.stderr)
                return 2
            capture_deal(page, address=args.address, out=out, premise=args.premise,
                         purpose=args.purpose, extra=extra,
                         max_candidates=args.max_candidates, by_hand=True)
            return 0
        except CaptureError as e:
            print(f"capture stopped: {e}", file=sys.stderr)
            return 3
        finally:
            ctx.close()


# --------------------------------------------------- back-test pilot (sold houses)

def pilot_pick(page, area: dict, plan: dict, out: Path,
               photos_root: Optional[Path] = None) -> dict:
    """From the area's seed address, pull its sold comparables in the window
    and pick the Nth qualifying sale (comping.backtest.pilot.pick). Returns the
    selection record (rule, seed, qualifying list, pick)."""
    from comping.backtest import pilot as bp
    today = date.fromisoformat(str(plan.get("pick_date") or date.today()))
    lo, hi = bp.window(plan, today)
    run = Runner(page, out)
    try:
        run.open_search()
        sid = run.search_address(area["seed"])
        run.open_comparables_tab()
        run.set_data_set_both()
        sq = plan.get("sqft") or [600, 4000]
        ladder = [float(m) for m in plan.get("miles_ladder") or [plan.get("miles") or 1.0]]
        need = int(plan.get("min_qualifying") or 0)
        for miles in ladder:          # sparse areas: widen until there are real choices
            rows = run.apply_filters(filter_values(lo, hi, (int(sq[0]), int(sq[1])), miles),
                                     f"pick {area['name']} {miles:g} mi {lo}..{hi}")
            chosen, listed = bp.pick(rows, area, int(plan.get("nth") or 7), lo, hi, sid)
            if len(listed) >= need:
                break
            if miles != ladder[-1]:
                run.log(f"pick {area['name']}: {len(listed)} qualify within {miles:g} mi "
                        f"(want {need}): widening")
        text_log = None
        if plan.get("screen_text") and listed:
            # round 4: open candidates' listings (their photo viewers, which
            # load the listing words) to screen out duplexes and comp-only
            # listings, and for a fixer pick to find strong distress wording
            def read(row):
                pid_ = row["property_id"]
                return run.rec.details.get(pid_) if run.open_viewer(pid_) else None
            got, text_log = bp.pick_by_text(listed, int(plan.get("nth") or 7),
                                            area.get("pick"), read)
            chosen = None if not got else {
                "property_id": got["property_id"], "address": f"{got['address']}, WI",
                "sold": got["sold"], "price": got["price"], "how": got["how"],
                "effective_date": (date.fromisoformat(got["sold"])
                                   - timedelta(days=30)).isoformat()}
            run.log(f"pick {area['name']}: {len(text_log)} listings opened; "
                    + (chosen["how"] if chosen else "none passed the screen"))
        run.log(f"pilot {area['name']}: {len(sold_sales(rows, sid))} sold rows, "
                f"{len(listed)} qualify; pick: {chosen['address'] if chosen else 'none'}")
        if chosen and photos_root is not None:
            # the property page carries no image sets: open the picked sale's
            # photo viewer while its row is in the table, and save the photo
            # set of that sale (the house's own listing photos)
            pid = chosen["property_id"]
            chosen["subject_photos"] = 0
            if run.open_viewer(pid):
                det = run.rec.details.get(pid) or {}
                pick_set = mapper.pick_image_set(det, date.fromisoformat(chosen["sold"]))
                urls = (pick_set or {}).get("urls") or []
                plan_ = [{"comp_id": "subject", "url": photos._full_url(u),
                          "dest": f"subject/{n}.jpg"} for n, u in enumerate(urls, start=1)]
                folder = photos_root / bp.slug(chosen["address"])
                if plan_:
                    got, _ = _download(page.context.request, plan_, folder / "photos", run)
                    chosen["subject_photos"] = got
                run.log(f"subject photos: {len(urls)} in its sale's photo set, "
                        f"{chosen['subject_photos']} saved")
        return {"area": area["name"], "seed": area["seed"], "seed_property_id": sid,
                "miles": miles,
                "window": [lo.isoformat(), hi.isoformat()], "rows": len(rows),
                "row_cap_reached": len(rows) >= ROW_CAP, "qualifying": listed,
                "nth": int(plan.get("nth") or 7), "pick": chosen, "text_screen": text_log}
    finally:
        try:
            page.remove_listener("response", run._on_response)
        except Exception:
            pass


def pilot(args) -> int:
    """comping backtest-pilot capture: one browser session; per area pick the
    sold house by the fixed rule, then capture it as of its effective date
    (closing date minus 30 days) with its own listing photos. Writes
    <root>/selection.json and <root>/<slug>/{capture,deal,answer}.json."""
    from playwright.sync_api import sync_playwright
    from comping.backtest import pilot as bp
    plan = bp.load_plan(Path(args.plan))
    root = Path(args.out)
    root.mkdir(parents=True, exist_ok=True)
    sel_path = root / "selection.json"
    sel = json.loads(sel_path.read_text()) if sel_path.exists() else \
        {"rule": {k: v for k, v in plan.items() if k != "areas"}, "areas": []}
    done: set = set()
    with sync_playwright() as pw:
        ctx, page = _launch(pw)
        try:
            if not wait_for_signin(page):
                print("capture stopped: nobody signed in to PropStream within "
                      f"{LOGIN_WAIT_S // 60} minutes", file=sys.stderr)
                return 2
            _say("PILOT: signed in")
            for area in plan["areas"]:
                if area["name"] in done or (args.only and args.only.lower()
                                            not in area["name"].lower()):
                    continue
                try:
                    _pilot_area(page, area, plan, root, sel, sel_path, args)
                except SecurityStop:
                    raise
                except Exception as e:      # a script stall: skip this house, keep the window
                    msg = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
                    _say(f"PILOT: {area['name']} skipped ({msg})")
                    try:
                        page.screenshot(path=str(root / f"failure-{bp.slug(area['name'])}.png"))
                    except Exception:
                        pass
                    prev = next((a for a in sel["areas"] if a["area"] == area["name"]), None)
                    if prev is None:
                        prev = {"area": area["name"]}
                        sel["areas"].append(prev)
                    prev["last_error"] = msg
                    sel_path.write_text(json.dumps(sel, indent=1, default=str))
            _say("PILOT: pulls done")
            return 0
        except SecurityStop as e:
            sel_path.write_text(json.dumps(sel, indent=1, default=str))
            print(f"capture stopped: {e}", file=sys.stderr)
            return 3
        finally:
            ctx.close()


def _pilot_area(page, area: dict, plan: dict, root: Path, sel: dict, sel_path: Path,
                args) -> None:
    """One area of the pilot: a captured house only gets its own listing photos
    if they are missing; otherwise pick by the fixed rule and capture it."""
    from comping.backtest import pilot as bp
    t0 = time.time()
    prev = next((a for a in sel["areas"] if a["area"] == area["name"]), None)
    if prev and prev.get("captured") and prev.get("pick"):
        if any((root / prev["folder"] / "photos" / "subject").glob("*.jpg")):
            return
        again = pilot_pick(page, area, plan, root / "_select", photos_root=root)
        prev["pick"]["subject_photos"] = (again["pick"] or {}).get("subject_photos")
        prev["photos_pass_same_pick"] = ((again["pick"] or {}).get("property_id")
                                         == prev["pick"]["property_id"])
        prev.pop("last_error", None)
        sel_path.write_text(json.dumps(sel, indent=1, default=str))
        return
    if args.action_photos:
        return
    area = dict(area, exclude=list(area.get("exclude") or []) + [
        str(a["pick"]["address"]).split(",")[0].lower()
        for a in sel["areas"] if a.get("pick") and a["area"] != area["name"]])
    rec = pilot_pick(page, area, plan, root / "_select", photos_root=root)
    sel["areas"] = [a for a in sel["areas"] if a["area"] != area["name"]] + [rec]
    sel_path.write_text(json.dumps(sel, indent=1, default=str))
    ch = rec["pick"]
    if not ch:
        return
    folder = root / bp.slug(ch["address"])
    summary = capture_deal(page, address=ch["address"], out=folder, premise="as_is",
                           purpose="backtest",
                           effective=date.fromisoformat(ch["effective_date"]),
                           subject_photos=True)
    (folder / "answer.json").write_text(json.dumps(
        {"price": ch["price"], "sold": ch["sold"], "property_id": ch["property_id"],
         "comp_id": None, "area": area["name"]}, indent=1))
    rec.update(captured=True, folder=folder.name, capture=summary,
               capture_minutes=round((time.time() - t0) / 60, 1))
    sel_path.write_text(json.dumps(sel, indent=1, default=str))
