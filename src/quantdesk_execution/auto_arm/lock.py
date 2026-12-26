"""The one short lock of the suspended marker, its memory and the night's record. The gateway and the end-of-day job beside
it both write them. It is a file of its own, empty, never renamed or removed. Its holder reads, checks and writes in one
step, so nothing of the other process falls in between."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Final

FILE: Final = "auto-arm.lock"
WAIT_S: Final = 0.5  # what it guards takes milliseconds; a poll never waits longer for it


@contextlib.contextmanager
def locked(data_dir: Path) -> Iterator[bool]:
    """False when it was not to be had in `WAIT_S`. Not to be taken twice by one caller."""
    try:
        fd = os.open(data_dir / FILE, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    except OSError:
        yield False
        return
    try:
        yield _flock(fd)
    finally:
        os.close(fd)  # and that lets it go


def _flock(fd: int) -> bool:
    end = time.monotonic() + WAIT_S
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            if time.monotonic() >= end:
                return False
        time.sleep(0.01)


def not_locked() -> OSError:
    return OSError(errno.EWOULDBLOCK, f"{FILE} is held")
