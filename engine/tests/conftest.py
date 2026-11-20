import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(autouse=True)
def _private_config_dir(tmp_path_factory):
    """Tests never read or append to the owner's ~/.config/reel (licence ledger, subscriptions).
    Plain os.environ, not monkeypatch: an autouse monkeypatch would be torn down last and change other
    fixtures' teardown order (test_voice_enhance clears a cache on a function the test patched)."""
    old = os.environ.get("REEL_CONFIG_DIR")
    os.environ["REEL_CONFIG_DIR"] = str(tmp_path_factory.mktemp("reel_config"))
    yield
    if old is None:
        os.environ.pop("REEL_CONFIG_DIR", None)
    else:
        os.environ["REEL_CONFIG_DIR"] = old


@pytest.fixture(autouse=True, scope="session")
def _private_heavy_lock(tmp_path_factory):
    """Test renders never queue behind (or block) a real Studio render on ~/.cache/reel/heavy.lock."""
    old = os.environ.get("REEL_HEAVY_LOCK")
    os.environ["REEL_HEAVY_LOCK"] = str(tmp_path_factory.mktemp("reel_slots") / "heavy.lock")
    yield
    if old is None:
        os.environ.pop("REEL_HEAVY_LOCK", None)
    else:
        os.environ["REEL_HEAVY_LOCK"] = old
