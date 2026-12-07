"""The photo-rating key the owner pasted once in the interface, kept in a file
only they can read (data/photo-rating.key). Loaded into this process's
environment so the photo rater (and any run started from here) can use it.
The key is never printed or logged."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

KEY_FILE = "photo-rating.key"


def key_path(data_dir: Optional[Path] = None) -> Path:
    return Path(data_dir or os.environ.get("COMPING_DATA_DIR", "data")) / KEY_FILE


def load_photo_key(data_dir: Optional[Path] = None) -> bool:
    """Put the saved key in ANTHROPIC_API_KEY unless one is already set.
    Returns True when a key is available afterwards."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return True
    try:
        key = key_path(data_dir).read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if key:
        os.environ["ANTHROPIC_API_KEY"] = key
        return True
    return False
