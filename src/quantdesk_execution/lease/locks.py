# Ported from trading-lab-research@96b66c09 src/wt/ops/locks.py; changes: one gateway lock under /data, no job names, no state dir from config.
"""A host-local exclusive lock (flock): a second gateway process on the same host refuses to start."""

from __future__ import annotations

import contextlib
import fcntl
from collections.abc import Iterator
from pathlib import Path


@contextlib.contextmanager
def process_lock(path: Path) -> Iterator[bool]:
    """Hold the lock for the block. Yields False (without the lock) when another process holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
