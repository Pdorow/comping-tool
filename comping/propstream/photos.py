"""Photo planning and attachment. No network access: the operator (or a separate
approved step) saves the files; this module only plans and links them."""
from __future__ import annotations

import os
import re
from typing import Optional

from comping.propstream import mapper

IMAGE_BASE = "https://images.propstream.com/"


def _full_url(u: str) -> str:
    if u.startswith(("http://", "https://")):
        return u
    return IMAGE_BASE + u.lstrip("/")


def download_plan(capture: dict, sale_matches: Optional[list] = None) -> list[dict]:
    """List the image URLs to save, per comp, from qualifying image sets only.

    sale_matches: list of {comp_id, property_id, sale_date} (see
    mapper.sale_matches); computed from the capture when None.
    Returns [{comp_id, url, dest}] with dest relative to the photo dir:
    "<comp_id>/<n>.jpg", n from 1.
    """
    if sale_matches is None:
        sale_matches = mapper.sale_matches(capture)
    details = {str(k): v for k, v in (capture.get("details") or {}).items()}
    plan: list[dict] = []
    for m in sale_matches:
        det = details.get(str(m["property_id"]))
        if not det:
            continue
        sd = m["sale_date"]
        if isinstance(sd, str):
            from datetime import date
            sd = date.fromisoformat(sd)
        chosen = mapper.pick_image_set(det, sd)
        if not chosen:
            continue
        for n, url in enumerate(chosen["urls"], start=1):
            plan.append({"comp_id": m["comp_id"], "url": _full_url(url),
                         "dest": f"{m['comp_id']}/{n}.jpg"})
    return plan


def attach_photos(deal: dict, photo_dir: str) -> dict:
    """Set each candidate's photo_paths from <photo_dir>/<comp_id>/<n>.jpg files
    already on disk. Only candidates whose image set qualified (marker in
    verification_log) get photos. Mutates and returns the deal."""
    for c in deal.get("candidates") or []:
        c["photo_paths"] = []
        log = c.get("verification_log") or []
        if not any(str(x).startswith(mapper.PHOTO_OK_PREFIX) for x in log):
            continue
        d = os.path.join(photo_dir, c["comp_id"])
        if not os.path.isdir(d):
            continue
        files = []
        for f in os.listdir(d):
            m = re.fullmatch(r"(\d+)\.jpg", f)
            if m and os.path.isfile(os.path.join(d, f)):
                files.append((int(m.group(1)), os.path.join(d, f)))
        c["photo_paths"] = [p for _, p in sorted(files)]
    return deal
