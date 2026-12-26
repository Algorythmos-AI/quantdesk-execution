"""FF-5: a stop that was raised is never lowered by a restart.

A raise is in the trade's file only after its save. With a file the disk would not take, the next process reads the
older, lower level: it then took a move that lowers the stop, and an unfilled exit put the stop back at the old price.
The level is on the orders themselves: the journal has each stop as it was sent and, when the journal took nothing
either, the broker has it (FF-1). The highest of them that was not refused is the trade's level, never the older file's.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from quantdesk_core import ledger

from doubles.rig import Rig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass, OrderRequest
from unit.test_exit_saves_unwritten import LOTS, SYM, exit_doc, next_process, on_disk, opened, polls, sold
from unit.test_exits_under_faults import Disk, always

RAISED = Decimal("19.50")


def _no_space(*a: object, **k: object) -> None:
    raise ledger.LedgerWriteError("no space left on device")


def _move(r: Rig, stop: float) -> list[str]:
    return list(r.submit(r.intent("protect", stop=stop, reason="TRAIL")).codes)


def _levels(r: Rig) -> list[tuple[Decimal | None, int]]:
    return [(x.stop, x.qty) for x in r.b.resting_stops(SYM)]


def _raised_unsaved(tmp: Path, mp: pytest.MonkeyPatch, *, journal_too: bool) -> tuple[Rig, Trade, Disk]:
    """The stop is raised while the disk is full, and a new process starts with room from the older file."""
    r, t, disk = opened(tmp, mp)
    disk.full = always
    with pytest.MonkeyPatch.context() as full:
        if journal_too:
            full.setattr(ledger, "append", _no_space)
        assert _move(r, 19.5) == []
    assert _levels(r) == [(RAISED, LOTS)] and Decimal(on_disk(r, t)["stop_price"]) == 19
    disk.full = None
    r.clock.sleep(120)  # the lease of the process before runs out
    t = next_process(r)
    r.beat()
    r.gw.poll()
    return r, t, disk


both = pytest.mark.parametrize("journal_too", [False, True], ids=["the_journal_has_it", "only_the_broker_has_it"])


@both
def test_ff5_a_move_under_the_raised_stop_is_refused_after_a_restart_from_an_older_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal_too: bool
) -> None:
    r, t, _ = _raised_unsaved(tmp_path, monkeypatch, journal_too=journal_too)
    assert _move(r, 19.4) == ["STOP_NOT_RAISED"]
    assert _levels(r) == [(RAISED, LOTS)] and t.stop_price == RAISED
    assert _move(r, 19.6) == [] and _levels(r) == [(Decimal("19.60"), LOTS)]


@both
def test_ff5_an_exit_that_does_not_fill_puts_the_stop_back_at_the_raised_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal_too: bool
) -> None:
    r, _, _ = _raised_unsaved(tmp_path, monkeypatch, journal_too=journal_too)
    r.submit(exit_doc(r))
    polls(r, 3)
    assert sold(r) == 0 and _levels(r) == [(RAISED, LOTS)]


def test_ff5_a_raise_the_broker_refused_is_not_the_level(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, t, _ = opened(tmp_path, monkeypatch)
    place = r.b.place

    def refuses(req: object) -> object:
        r.b.refuse_stop_types = {"stop"} if getattr(req, "stop_price", None) == RAISED else set()
        return place(req)  # type: ignore[arg-type]

    r.b.place = refuses  # type: ignore[method-assign, assignment]
    assert _move(r, 19.5) == ["STOP_MOVE_REFUSED"] and _levels(r) == [(Decimal("19.00"), LOTS)]
    r.restart()
    (t,) = r.oms.trades.values()
    polls(r, 2)
    assert t.stop_price == 19 and _levels(r) == [(Decimal("19.00"), LOTS)]


def test_ff5_a_refused_raise_is_not_the_level_when_the_old_stop_could_not_go_back_either(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process ends right there: the refused raise is the newest stop there is, and it is still not the level."""
    r, t, _ = opened(tmp_path, monkeypatch)
    r.b.refuse_stop_types = {"stop"}
    protect = r.oms.protect
    monkeypatch.setattr(r.oms, "protect", lambda *a: protect(*a) if t.stop_price == RAISED else None)
    assert _move(r, 19.5) == ["STOP_MOVE_REFUSED"] and _levels(r) == [] and t.stop_price == 19
    r.oms.save(t)
    r.b.refuse_stop_types = set()
    r.restart()
    (t,) = r.oms.trades.values()
    polls(r, 2)
    assert t.stop_price == 19 and _levels(r) == [(Decimal("19.00"), LOTS)]


def test_ff5_the_newest_stop_says_the_level_and_not_the_highest_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two stops in the journal, the higher one ended and the lower one sent after it: the later one is the level."""
    r, t, _ = opened(tmp_path, monkeypatch)
    for n, level in enumerate((RAISED, Decimal("19.00"))):
        req = OrderRequest(f"{t.trade_id}-p{n}", SYM, "sell", LOTS, "stop", "gtc", AssetClass.STOCK, stop_price=level)
        r.outbox.sent("protect", t.trade_id, t.engine, req, must_journal=True)
    r.restart()
    (t,) = r.oms.trades.values()
    assert len([x for x in r.outbox.for_intent(t.trade_id) if x.kind == "protect"]) == 2 and t.stop_price == 19


def test_ff5_a_level_between_two_ticks_stays_as_it_was_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The order is on the tick above it: that is the same level, not a higher one. Its intent, posted again after a
    healthy restart, is answered as before."""
    r, _, _ = opened(tmp_path, monkeypatch)
    ask = r.intent("protect", stop=19.503, reason="TRAIL")
    assert r.submit(ask).codes == [] and _levels(r) == [(Decimal("19.51"), LOTS)]
    r.restart()
    (t,) = r.oms.trades.values()
    polls(r, 2)
    assert t.stop_price == Decimal("19.503")
    assert r.submit(r.intent("protect", stop=19.503, reason="TRAIL_AGAIN")).status == "already_protected"


def test_ff5_a_remembered_raise_that_was_made_is_not_still_waiting_after_the_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, disk = opened(tmp_path, monkeypatch)
    r.b.slow_cancel = True
    ask = r.intent("protect", stop=19.5, reason="TRAIL")
    assert r.submit(ask).codes == ["STOP_MOVE_DEFERRED"] and on_disk(r, t)["stop_deferred"] is not None
    disk.full = always
    r.b.slow_cancel = False
    r.b.settle()
    polls(r, 2)
    assert _levels(r) == [(RAISED, LOTS)] and on_disk(r, t)["stop_deferred"] is not None
    (stop,) = r.b.resting_stops(SYM)
    disk.full = None
    r.clock.sleep(120)
    t = next_process(r)
    polls(r, 3)
    assert t.stop_price == RAISED and t.stop_deferred is None
    assert [x.id for x in r.b.resting_stops(SYM)] == [stop.id]  # the very stop: it is not cancelled to be rested again
    seen = r.gw.intent_view(ask["intent_id"], ask["engine"])
    assert seen is not None and seen["status"] == "accepted"
