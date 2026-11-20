"""Heavy-stage slot (priorities-design §8, local part): at most N renders at a time across processes.

Studio runs several jobs side by side (studio/jobs.py, memory guard). Perception and Claude stages
overlap fine, but two renders at once only fight over the CPU/GPU and both finish later. A job that
reaches a heavy stage takes one of N slots — an `fcntl.flock` on a lock file — and holds it while
its consecutive heavy stages run; other jobs wait at that point and keep everything before it.

- Lock files: `~/.cache/reel/heavy.lock` (slot 0), `heavy.lock.1`, … (or `$REEL_HEAVY_LOCK`).
- `$REEL_HEAVY_SLOTS`: how many heavy stages may run at once (default 1; 0 = no slot, never wait).
- flock belongs to the open file, so the kernel releases it when the process dies (no stale locks),
  and two threads of one process exclude each other too.
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator

HEAVY_STAGES = frozenset({"render", "overlay", "composite", "variants"})
DEFAULT_SLOTS = 1
POLL_S = 0.25
_held = threading.local()  # the slot this thread holds (re-entrant within one thread)


def lock_path() -> Path:
    return Path(os.environ.get("REEL_HEAVY_LOCK") or Path.home() / ".cache" / "reel" / "heavy.lock")


def slots() -> int:
    raw = os.environ.get("REEL_HEAVY_SLOTS", "")
    try:
        return max(0, int(raw)) if raw.strip() else DEFAULT_SLOTS
    except ValueError:
        return DEFAULT_SLOTS


def _slot_file(base: Path, k: int) -> Path:
    return base if k == 0 else base.with_name(f"{base.name}.{k}")


def holder(k: int = 0) -> dict:
    """Who holds slot k (best effort: the pid/project written by the holder), {} when unknown."""
    try:
        return json.loads(_slot_file(lock_path(), k).read_text() or "{}")
    except (OSError, ValueError):
        return {}


class Slot:
    """One held slot; `waited_s` is how long the caller queued for it."""

    def __init__(self, index: int, waited_s: float):
        self.index, self.waited_s = index, waited_s


@contextmanager
def heavy_slot(*, label: str = "", on_wait: Callable[[dict], None] | None = None, timeout_s: float | None = None) -> Iterator[Slot | None]:
    """Hold one heavy slot for the block. `on_wait(holder_info)` is called once if every slot is taken.
    Yields None when slots are disabled (0). TimeoutError after `timeout_s` of waiting (None = forever)."""
    n = slots()
    if n <= 0 or getattr(_held, "slot", None) is not None:  # disabled, or this thread already holds one (nested call)
        yield getattr(_held, "slot", None)
        return
    base = lock_path()
    base.parent.mkdir(parents=True, exist_ok=True)
    t0, warned, fd, index = time.monotonic(), False, None, -1
    while fd is None:
        for k in range(n):
            f = os.open(_slot_file(base, k), os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(f)
                continue
            fd, index = f, k
            break
        if fd is not None:
            break
        if not warned and on_wait:
            on_wait(holder(0))
        warned = True
        if timeout_s is not None and time.monotonic() - t0 > timeout_s:
            raise TimeoutError(f"no heavy slot free after {timeout_s:.0f} s")
        time.sleep(POLL_S)
    try:
        os.ftruncate(fd, 0)
        os.write(fd, json.dumps({"pid": os.getpid(), "label": label, "since": time.time()}).encode())
        _held.slot = Slot(index, round(time.monotonic() - t0, 2))
        yield _held.slot
    finally:
        _held.slot = None
        try:
            os.ftruncate(fd, 0)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
