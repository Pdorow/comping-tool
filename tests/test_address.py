"""Matching a typed address to PropStream's spelling of it."""
import json
from types import SimpleNamespace

import pytest

from comping.propstream import address as addr
from comping.propstream import runner


def pick(typed, *listed):
    m, _ = addr.best_match(typed, list(listed))
    return listed[m.index] if m else None


SAME = [      # (typed, listed): one house, two spellings
    # lookups that failed on Paul's iMac
    ("W370s1647 Utica Rd, Dousman, WI 53118", "W370s1647 Utica Rd, Dousman, WI 53118"),
    ("w370s1647 utica rd, dousman, wi.", "W370s1647 Utica Rd, Dousman, WI 53118"),
    ("210 E Rener Rd #205, Elkhorn, WI", "210 Remer Rd #205, Elkhorn, WI 53121"),
    ("1320 6th st e, menominee, wi", "1320 6th St E, Menomonie, WI 54751"),
    ("13206th st e, menominee wi 54751", "1320 6th St E, Menomonie, WI 54751"),
    ("3510 whytecliff way sun pairie, wi 53590", "3510 Whytecliff Way, Sun Prairie, WI 53590"),
    # abbreviations, words for numbers, punctuation
    ("1520 South Grant Avenue, Janesville WI", "1520 S Grant Ave, Janesville, WI 53546"),
    ("407 East Third Ave., Elkhorn, WI", "407 E 3rd Ave, Elkhorn, WI 53121"),
    ("9034 W Mt. Vernon Ave, Milwaukee", "9034 W Mount Vernon Ave, Milwaukee, WI 53226"),
    ("100 Saint Paul Ave, Waukesha, WI", "100 St Paul Ave, Waukesha, WI 53188"),
    ("12 OKeefe Ct, Madison, WI", "12 O'Keefe Ct, Madison, WI 53704"),
    ("6394 Hwy 11, Delavan, WI", "6394 State Road 11, Delavan, WI 53115"),
    ("N7650 Cty Rd H, Elkhorn, WI", "N7650 County Highway H, Elkhorn, WI 53121"),
    # parts left out, or in another order
    ("437 Patricia, Elkhorn, WI", "437 Patricia St, Elkhorn, WI 53121"),
    ("415 Sunny Hill, Elkhorn, WI", "415 Sunny Hill Dr, Elkhorn, WI 53121"),
    ("437 Patricia St Elkhorn WI 53121", "437 Patricia St, Elkhorn, WI 53121"),
    ("437 patricia st elkhorn", "437 Patricia St, Elkhorn, WI 53121"),
    ("1721 Elm Ave, 53081", "1721 Elm Ave, Sheboygan, WI 53081"),
    ("2419 9th St, Sheboygan, WI", "2419 N 9th St, Sheboygan, WI 53083"),
    ("1320 E 6th St, Menomonie, WI", "1320 6th St E, Menomonie, WI 54751"),
    # units
    ("210 Remer Rd Unit 205, Elkhorn, WI", "210 Remer Rd #205, Elkhorn, WI 53121"),
    ("210 Remer Rd, Apt 205, Elkhorn, WI", "210 Remer Rd #205, Elkhorn, WI 53121"),
    ("210 Remer Rd 205 Elkhorn WI", "210 Remer Rd #205, Elkhorn, WI 53121"),
    ("182 Main St Unit A, Elkhorn, WI", "182A Main St, Elkhorn, WI 53121"),
    # rural and grid numbers
    ("W239 N1046 Oak Ln, Pewaukee, WI", "W239n1046 Oak Ln, Pewaukee, WI 53072"),
    ("4748 Overlook Dr, Elkhorn, WI", "W4748 Overlook Dr, Elkhorn, WI 53121"),
    # the post office town and the real town
    ("2400 S 100th St, Milwaukee, WI", "2400 S 100th St, West Allis, WI 53227"),
    ("3457 Whytecliff Way, Town of Burke, WI", "3457 Whytecliff Way, Sun Prairie, WI 53590"),
    # typos
    ("437 Patrica St, Elkhorn, WI", "437 Patricia St, Elkhorn, WI 53121"),
    ("3457 Whitecliff Way, Sun Prairie, WI", "3457 Whytecliff Way, Sun Prairie, WI 53590"),
]


@pytest.mark.parametrize("typed,listed", SAME)
def test_the_same_house_matches(typed, listed):
    assert pick(typed, listed) == listed


DIFFERENT = [
    ("407 E 3rd Ave, Elkhorn, WI", "407 E 5th Ave, Elkhorn, WI 53121"),       # old matcher took it
    ("3420 S 12th St, Sheboygan, WI", "3420 S 12th Pl, Sheboygan, WI 53081"),
    ("210 Remer Rd #205, Elkhorn, WI", "210 Remer Rd #104, Elkhorn, WI 53121"),
    ("210 Remer Rd #205, Elkhorn, WI", "210 Remer Rd, Elkhorn, WI 53121"),    # the building
    ("437 N Main St, Elkhorn, WI", "437 S Main St, Elkhorn, WI 53121"),
    ("437 Patricia St, Elkhorn, WI", "439 Patricia St, Elkhorn, WI 53121"),
    ("100 Main St, Elkhorn, WI", "100 Main St, Delavan, WI 53115"),
    ("100 Main St, Elkhorn, WI", "100 Main St, Elkhorn, NE 68022"),
    ("12 Oak St, Elkhorn, WI", "12 Elm St, Elkhorn, WI 53121"),
    ("W370s1647 Utica Rd, Dousman, WI", "W370s1674 Utica Rd, Dousman, WI 53118"),
    ("437 Patricia St, Elkhorn, WI", "No data"),
]


@pytest.mark.parametrize("typed,listed", DIFFERENT)
def test_a_different_house_never_matches(typed, listed):
    assert pick(typed, listed) is None


def test_the_closest_wins_and_ties_are_not_guessed():
    assert pick("210 Remer Rd #205, Elkhorn, WI", "210 Remer Rd #104, Elkhorn, WI 53121",
                "210 Remer Rd #205, Elkhorn, WI 53121").startswith("210 Remer Rd #205")
    assert pick("2400 S 100th St, West Allis, WI", "2400 S 100th St, Milwaukee, WI 53227",
                "2400 S 100th St, West Allis, WI 53227").endswith("West Allis, WI 53227")
    m, tied = addr.best_match("437 Main St, Elkhorn, WI",
                              ["437 N Main St, Elkhorn, WI", "437 S Main St, Elkhorn, WI"])
    assert m is None and tied == [0, 1]
    m, tied = addr.best_match("210 Remer Rd, Elkhorn, WI", ["210 Remer Rd #104, Elkhorn, WI",
                                                            "210 Remer Rd #205, Elkhorn, WI"])
    assert m is None and len(tied) == 2
    # one house listed twice (with and without its zip) is not a tie
    assert pick("437 Patricia St, Elkhorn", "437 Patricia St, Elkhorn, WI",
                "437 Patricia St, Elkhorn, WI 53121")


def test_text_without_a_house_number_is_not_an_address():
    assert addr.parse("Sun Prairie, WI") is None and addr.queries("Sun Prairie, WI") == ["Sun Prairie, WI"]
    assert pick("Sun Prairie, WI", "866 Steven St, Sun Prairie, WI 53590") is None
    assert pick("866 Steven St, Sun Prairie, WI", "866 Stevens Ave, Madison, WI",
                "866 Steven St, Sun Prairie, WI 53590").endswith("53590")


def test_queries_start_with_what_was_typed_and_never_repeat():
    q = addr.queries("210 E Rener Rd #205, Elkhorn, WI")
    assert q[0] == "210 E Rener Rd #205, Elkhorn, WI"
    assert "210 E Rener Rd, Elkhorn, WI" in q and "210 Rener" in q
    assert len({x.lower() for x in q}) == len(q)
    assert "1320 6th St E" not in q and "1320 E 6th St" in addr.queries("13206th st e, menominee wi")
    assert "6394 State Road 11, Delavan, WI" in addr.queries("6394 Hwy 11, Delavan, WI")


# ------------------------------------------------------------ the search box

class Option:
    def __init__(self, page, j):
        self.page, self.j = page, j

    def is_visible(self):
        return True

    def click(self, timeout=None):
        self.page.chosen = self.page.options()[self.j]


class Page:
    """A search box over a fixed table {typed text: [suggestions]}."""
    url = "https://app.propstream.com/search"
    frames = []

    def __init__(self, table):
        self.table, self.text, self.chosen, self.typed, self.clock = table, "", None, [], 0
        self.keyboard = SimpleNamespace(press=lambda k: setattr(self, "text", ""),
                                        type=self._type)

    def _type(self, text, delay=0):
        self.text = text
        self.typed.append(text)

    def on(self, *a):
        pass

    def options(self):
        return self.table.get(self.text, ["No data"])

    def get_by_placeholder(self, *_):
        one = SimpleNamespace(wait_for=lambda **k: None, click=lambda **k: None)
        return SimpleNamespace(first=one)

    def get_by_role(self, role, **_):
        return SimpleNamespace(all_inner_texts=self.options, nth=lambda j: Option(self, j))

    def wait_for_timeout(self, ms):
        self.clock += 1
        if self.clock > 500:
            raise AssertionError("the search never settled")

    def locator(self, *_):
        return SimpleNamespace(inner_text=lambda timeout=None: "Property search")


REMER = "210 Remer Rd #205, Elkhorn, WI 53121"


def make(table, detail=None, monkeypatch=None):
    page = Page(table)
    run = runner.Runner(page, None)
    if detail is not None:
        run.rec.details["7"] = {"address": detail}
        monkeypatch.setattr(run, "_open_suggestion", lambda text: (setattr(page, "chosen", text), "7")[1])
    return page, run


def test_exact_match_is_taken_from_the_first_query(monkeypatch):
    d = {"streetAddress": "W370s1647 Utica Rd", "cityName": "Dousman", "stateCode": "WI", "zip": "53118"}
    typed = "w370s1647 utica rd, dousman, wi."
    page, run = make({typed: ["W370s1647 Utica Rd, Dousman, WI 53118"]}, d, monkeypatch)
    assert run.search_address(typed) == "7"
    assert page.typed == [typed] and run.address_match["notes"] == []


def test_other_spellings_are_tried_and_the_difference_is_recorded(monkeypatch):
    d = {"streetAddress": "210 Remer Rd #205", "cityName": "Elkhorn", "stateCode": "WI"}
    page, run = make({"210 Rener": ["210 Rene Ct, Racine, WI 53402", REMER]}, d, monkeypatch)
    assert run.search_address("210 E Rener Rd #205, Elkhorn, WI") == "7"
    assert page.chosen == REMER
    assert page.typed[-1] == "210 Rener"           # that list is on screen to be clicked
    assert "spelled differently" in " ".join(run.address_match["notes"])


def test_no_clear_match_fails_with_the_list_or_asks_by_hand(monkeypatch):
    table = {"437 Main St, Elkhorn, WI": ["437 N Main St, Elkhorn, WI 53121",
                                          "437 S Main St, Elkhorn, WI 53121"]}
    _, run = make(table)
    with pytest.raises(runner.CaptureError, match="437 N Main St.*437 S Main St"):
        run.search_address("437 Main St, Elkhorn, WI")

    page, run = make(table)
    real = page.wait_for_timeout

    def person_opens_it(ms):
        real(ms)
        if ms == 1000:
            page.url = "https://app.propstream.com/search/55"
            run.rec.details["55"] = {"address": {"streetAddress": "437 S Main St",
                                                 "cityName": "Elkhorn", "stateCode": "WI"}}
    page.wait_for_timeout = person_opens_it
    assert run.search_address("437 Main St, Elkhorn, WI", by_hand=True) == "55"
    assert run.address_match["by_hand"] and "437 S Main St" in run.address_match["matched"]
    assert any(x.startswith(runner.HAND_PREFIX) for x in run.rec.log)


def test_wrong_property_opening_is_not_accepted(monkeypatch):
    d = {"streetAddress": "439 Patricia St", "cityName": "Elkhorn", "stateCode": "WI"}
    _, run = make({"437 Patricia St, Elkhorn, WI": ["437 Patricia St, Elkhorn, WI 53121"]}, d, monkeypatch)
    with pytest.raises(runner.CaptureError):
        run.search_address("437 Patricia St, Elkhorn, WI")


# ------------------------------------------------------------ the interface

def test_interface_shows_the_match_and_the_persons_turn():
    from comping.web import server
    assert server.HAND_PREFIX == runner.HAND_PREFIX
    assert server.address_note({"typed": "x", "matched": REMER, "notes": [], "by_hand": False}) is None
    note = server.address_note({"matched": REMER, "notes": ["it is unit 205"], "by_hand": False})
    assert REMER in note and "it is unit 205" in note
    job = server.Job("x", [{"key": "capture", "label": "Pull"}])
    job.say(f"{runner.HAND_PREFIX} open the house")
    assert job.to_dict()["your_turn"] == "open the house"
    job.say("subject property id 5")
    assert job.to_dict()["your_turn"] is None
    json.dumps(job.to_dict())
