"""A latch file that cannot be read holds entries (fail-closed) but is a fault, not a loss: entries are refused with
LATCH_UNREADABLE, never the loss latch's own code, and the disarm that follows is told apart from a loss disarm by
LATCH_UNREADABLE beside DISARMED_LATCH on every refusal until the owner arms again."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from doubles.rig import Rig

KINDS = ["day", "week", "correlated", "stop_slippage", "engine_gap_hunter"]


_qty = itertools.count(1)


def _refused(r: Rig) -> list[str]:
    res = r.submit(r.intent(qty=next(_qty)))  # a new intent each time: a repeat would get the first answer back
    assert res.status == "refused", res
    return list(res.codes)


def _corrupt(r: Rig, name: str) -> None:
    root = r.gw.latches.root
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text("{not json", encoding="utf-8")


@pytest.mark.parametrize("name", KINDS)
def test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss(tmp_path: Path, name: str) -> None:
    r = Rig(tmp_path)
    r.arm()
    _corrupt(r, name)
    codes = _refused(r)
    loss = "LATCH_" + name.split("_", maxsplit=1)[0].upper()
    assert "LATCH_UNREADABLE" in codes and loss not in codes


def test_an_unreadable_latch_folder_refuses_entries_as_a_fault(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    root = r.gw.latches.root
    if root.exists():
        root.rmdir()
    root.write_text("", encoding="utf-8")  # a file where the folder should be: it cannot be listed (root reads 000)
    codes = _refused(r)
    assert "LATCH_UNREADABLE" in codes and "LATCH_FOLDER" not in codes


def test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _corrupt(r, "day")
    r.gw.poll()  # the poll's latch check: disarmed, LATCH, paged as a fault
    assert not r.gw.armed() and "DISARMED_LATCH" in r.pages and "LATCH_UNREADABLE" in r.pages
    assert ("latch_unreadable", {"latches": ["day:unreadable"]}) in r.logs
    (r.gw.latches.root / "day").unlink()  # the file is gone: the disarm stands, and still says why
    codes = _refused(r)
    assert "DISARMED_LATCH" in codes and "LATCH_UNREADABLE" in codes
    r.restart()  # kept across a restart, with the disarm
    r.beat()
    r.gw.poll()  # the first poll reconciles; the arming is restored at the next, with its disarms
    r.gw.poll()
    assert r.gw.arming is not None and r.gw.latch_fault is True
    codes = _refused(r)
    assert "DISARMED_LATCH" in codes and "LATCH_UNREADABLE" in codes
    r.clock.sleep(60)
    r.arm()  # the owner arms again: the mark goes with the disarm
    assert r.gw.armed() and r.gw.latch_fault is False


def test_a_loss_latch_disarm_carries_disarmed_latch_alone(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.latches.trip("day", r.gw.ny_date().isoformat(), "DAY_LOSS", r.clock())
    r.gw.poll()
    assert not r.gw.armed()
    codes = _refused(r)
    assert "DISARMED_LATCH" in codes and "LATCH_DAY" in codes and "LATCH_UNREADABLE" not in codes
    _corrupt(r, "week")  # a fault after a loss disarm: refused for it while it lasts, but the disarm was a loss
    r.gw.poll()
    assert "LATCH_UNREADABLE" in _refused(r) and r.gw.latch_fault is False
    (r.gw.latches.root / "week").unlink()
    assert "LATCH_UNREADABLE" not in _refused(r)
