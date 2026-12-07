"""Tests never reach the Anthropic API: no key from the environment or from a
key file the owner saved in ./data is visible to them."""
import os

import pytest


@pytest.fixture(autouse=True)
def _no_real_photo_key(tmp_path, monkeypatch):
    saved = os.environ.pop("ANTHROPIC_API_KEY", None)
    monkeypatch.setenv("COMPING_DATA_DIR", str(tmp_path / "isolated-data"))
    yield
    os.environ.pop("ANTHROPIC_API_KEY", None)
    if saved is not None:
        os.environ["ANTHROPIC_API_KEY"] = saved
