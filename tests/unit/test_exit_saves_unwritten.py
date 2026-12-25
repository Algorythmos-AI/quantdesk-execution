"""F4: what a trade whose file could not be written is worth, in this process and in the next one.

`tests/unit/test_exits_under_faults.py` states the requirement for one call on a full disk. These hold the rest of
the fix (`OMS.save`):

  * the failed save is paged once for the episode, and the file is written again at the first poll with room, also
    for a trade that has closed meanwhile;
  * the two saves that still raise: no entry is sent without its trade file, and a slippage count that cannot be
    kept is still a latch fault;
  * a trade kept only in memory is managed from memory for as long as the process lives;
  * after a restart the stale file never leads to a second sell or a second stop. The guards are the ones the
    gateway already had: a sell or a stop is in the journal before it is sent and a new process gives it back to
    its trade (`_relink`), a trade with a working sell sends no other, fills are booked from the legs again, and a
    sell is never larger than what the account's fresh position shows available.

The fault is the F4 tests' own (`Disk`): the real `TradeStore.save` runs and its fsync answers ENOSPC.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger

from doubles.rig import Rig
from quantdesk_execution.oms.manager import TRADE_FILE_UNWRITABLE
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit.test_exits_under_faults import Disk, always, covered

SYM = "ABC"
POLL_S = 2.0
LOTS = 10


class ProcessDied(BaseException):
    """The process ends here: nothing in the gateway may catch it."""


def opened(tmp: Path, mp: pytest.MonkeyPatch) -> tuple[Rig, Trade, Disk]:
    """Ten lots under their stop, every file written; from here on the test says when the disk is full."""
    r = Rig(tmp)
    r.arm()
    _, t = r.entered()
    assert t.held == LOTS and [x.qty for x in r.b.resting_stops(SYM)] == [LOTS]
    return r, t, Disk(mp, r)


def on_disk(r: Rig, t: Trade) -> dict[str, Any]:
    return dict(json.loads(r.oms.store.path(t.trade_id).read_text(encoding="utf-8")))


def exit_doc(r: Rig, limit: float = 19.98) -> dict[str, Any]:
    return r.intent("exit", qty=LOTS, limit=limit, stop=None)


def sells(r: Rig) -> list[Any]:
    """Every sell the broker was given but the stops."""
    return [o for o in r.b.orders.values() if o.side == "sell" and o.type in ("limit", "market")]


def sold(r: Rig) -> int:
    return sum(f.qty for f in r.b.fill_log if f.side == "sell")


def never_oversold(r: Rig) -> Callable[[], None]:
    """Checked whenever the gateway waits and after every poll: one working sell at most, never more lots on sale
    than the account holds, never more sold than bought."""

    def check() -> None:
        working = [x for x in r.b.working(SYM) if x.type in ("limit", "market")]
        assert len(working) <= 1, [(x.type, x.qty) for x in working]
        assert sum(x.qty - x.filled for x in r.b.working(SYM) if x.status != "held") <= r.b.held_qty(SYM)
        assert sold(r) <= LOTS and r.b.held_qty(SYM) >= 0

    r.clock.on_sleep.append(check)
    return check


def polls(r: Rig, n: int, each: Callable[[], None] = lambda: None) -> None:
    for _ in range(n):
        r.clock.sleep(POLL_S)
        r.beat()
        r.gw.poll()
        each()


def next_process(r: Rig) -> Trade:
    """A new process on the same disk and broker, under a new holder id as in production."""
    r.holder = "execution.serve.2"
    r.restart()
    (t,) = r.oms.trades.values()
    return t


# ---- the page, and the file that catches up ---------------------------------------------------------------------------
def test_f4_a_trade_file_that_cannot_be_written_is_paged_once_and_written_at_the_first_poll_with_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, disk = opened(tmp_path, monkeypatch)
    before = on_disk(r, t)
    r.fill_sells_when_sleeping(SYM)
    disk.full = always
    assert r.submit(exit_doc(r)).status == "accepted"
    assert t.state == "closed" and r.b.held_qty(SYM) == 0 and len(sells(r)) == 1
    assert disk.failed > 1 and r.pages.count(TRADE_FILE_UNWRITABLE) == 1  # one page for the episode, not one a save
    assert on_disk(r, t) == before and before["state"] == "open"  # the file is where the last good save left it
    polls(r, 2)
    assert on_disk(r, t) == before and r.pages.count(TRADE_FILE_UNWRITABLE) == 1  # still full: tried, not paged again
    disk.full = None
    polls(r, 1)  # the trade is closed: nothing but the poll's own retry would write its file now
    now = on_disk(r, t)
    assert now["state"] == "closed" and now["stop_broker_id"] == "" and len(now["exit_cids"]) == 1
    assert sum(int(q) for q, _ in now["sells"].values()) == LOTS and r.oms._unsaved == set()
    failed = disk.failed
    polls(r, 2)
    assert disk.failed == failed and len(sells(r)) == 1  # written: nothing is tried again, nothing was sent


def test_f4_a_later_episode_is_paged_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, t, disk = opened(tmp_path, monkeypatch)
    disk.full = always
    r.oms.note(t, "FIRST")
    r.oms.note(t, "SECOND")
    assert r.pages.count(TRADE_FILE_UNWRITABLE) == 1 and r.oms._unsaved == {t.trade_id}
    disk.full = None
    r.oms.note(t, "THIRD")  # the trade's next save writes the whole file: every note is in it
    assert r.oms._unsaved == set() and [n[1] for n in on_disk(r, t)["notes"]][-3:] == ["FIRST", "SECOND", "THIRD"]
    disk.full = always
    r.oms.note(t, "FOURTH")
    assert r.pages.count(TRADE_FILE_UNWRITABLE) == 2


def test_f4_an_error_that_is_not_the_disk_s_is_raised_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, _ = opened(tmp_path, monkeypatch)
    t.notes.append(["now", object()])  # a trade that cannot be written as JSON: a defect, never hidden
    with pytest.raises(TypeError):
        r.oms.save(t)
    assert TRADE_FILE_UNWRITABLE not in r.pages and r.oms._unsaved == set()


# ---- the two saves that still raise -----------------------------------------------------------------------------------
def test_f4_no_entry_is_sent_while_its_trade_file_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    disk = Disk(monkeypatch, r)
    r.quotes.set(SYM, "19.99", "20.01")
    disk.full = always
    doc = r.intent(qty=LOTS)
    res = r.submit(doc)
    assert res.status == "refused" and r.b.orders == {} and r.b.placed == []
    assert r.oms.s.ob.legs == {}  # nothing was journalled for a send either
    assert TRADE_FILE_UNWRITABLE in r.pages and r.trade(doc).state == "aborted" and not r.trade(doc).active
    disk.full = None
    polls(r, 1)
    assert r.b.orders == {} and on_disk(r, r.trade(doc))["state"] == "aborted"  # written once there is room; no send


def test_f4_a_slippage_count_that_cannot_be_saved_is_still_a_latch_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, disk = opened(tmp_path, monkeypatch)
    r.fill_sells_when_sleeping(SYM)
    disk.full = lambda was, now: bool(now["slip_checked"]) and not was["slip_checked"]
    assert r.submit(exit_doc(r)).status == "accepted" and t.state == "closed" and disk.failed == 0
    assert r.gw.armed()
    polls(r, 1)
    assert disk.failed == 1 and {"LATCH_UNREADABLE", "DISARMED_LATCH", TRADE_FILE_UNWRITABLE} <= set(r.pages)
    assert "LATCH" in r.gw.disarmed and r.gw.latch_fault and not r.gw.armed()


# ---- kept in memory only: safe for as long as the process lives --------------------------------------------------------
def test_f4_a_trade_kept_only_in_memory_is_managed_from_memory_until_it_is_flat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk is full from the first exit to the end. An exit that does not fill (its stop goes back), polls, a
    second exit that fills, then kill 3 and the first exit posted again: one sell at a time, one stop, nothing after
    the trade is flat. The file never moved; the process never needed it."""
    r, t, disk = opened(tmp_path, monkeypatch)
    before, check = on_disk(r, t), never_oversold(r)
    first_stop = r.b.resting_stops(SYM)[0].id
    disk.full = always
    first = exit_doc(r)
    assert r.submit(first).status == "accepted"
    (stop,) = r.b.resting_stops(SYM)  # the sell was not taken: it was cancelled and the stop rests again
    assert stop.id != first_stop and stop.qty == LOTS and t.stop_broker_id == stop.id and len(sells(r)) == 1
    polls(r, 3, check)
    assert [x.id for x in r.b.resting_stops(SYM)] == [stop.id] and len(sells(r)) == 1 and covered(r)
    assert "PROTECT_MISSING" not in r.pages
    r.fill_sells_when_sleeping(SYM)
    assert r.submit(exit_doc(r, 19.97)).status == "accepted"
    assert t.state == "closed" and r.b.held_qty(SYM) == 0 and sold(r) == LOTS and len(sells(r)) == 2
    orders = set(r.b.orders)
    r.kill(3)
    polls(r, 3, check)
    assert r.submit(dict(first)).status == "duplicate"
    assert r.submit(exit_doc(r, 19.96)).codes == ["NO_TRADE"]
    assert set(r.b.orders) == orders and r.b.working(SYM) == [] and sold(r) == LOTS
    assert on_disk(r, t) == before and r.pages.count(TRADE_FILE_UNWRITABLE) == 1


# ---- a restart while the file is behind ---------------------------------------------------------------------------------
def test_f4_a_restart_after_a_sell_that_filled_unsaved_sends_no_second_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The exit's sell filled and nothing of it reached the trade's file: it still says ten lots held under the old
    stop. In the next process the exit is posted again, a new exit is asked and kill 3 is set, all before its first
    poll and after it. Nothing is sent: the account holds none of the lots, and the first poll books the fill from
    the sell's own leg and closes the trade."""
    r, t, disk = opened(tmp_path, monkeypatch)
    r.fill_sells_when_sleeping(SYM)
    disk.full = always
    doc = exit_doc(r)
    assert r.submit(doc).status == "accepted" and t.state == "closed" and sold(r) == LOTS
    stale = on_disk(r, t)
    assert stale["state"] == "open" and stale["stop_broker_id"] and stale["sells"] == {} and stale["exit_cids"] == []
    orders = set(r.b.orders)

    t = next_process(r)
    disk.full = None  # the next process has room; with none it does the same, from memory (the tests below)
    check = never_oversold(r)
    assert t.state == "open" and t.held == LOTS  # what the file says: the lots are sold
    r.kill(3)
    assert r.submit(dict(doc)).status == "duplicate"  # its sell is in the journal
    r.submit(exit_doc(r, 19.97))  # a new exit, before any poll: the account's fresh position shows no lot
    assert set(r.b.orders) == orders
    polls(r, 1, check)
    assert t.state == "closed" and t.held == 0  # booked from the leg, by the first poll
    polls(r, 20, check)
    r.submit(exit_doc(r, 19.96))
    assert set(r.b.orders) == orders and sold(r) == LOTS and r.b.held_qty(SYM) == 0
    assert on_disk(r, t)["state"] == "closed" and r.oms._unsaved == set()  # written by the save that closed it


def _dies_once_the_sell_is_out(r: Rig) -> None:
    send = r.sender.send

    def sends(kind: str, intent_id: str, engine: str, req: OrderRequest, **kw: Any) -> Any:
        leg = send(kind, intent_id, engine, req, **kw)
        if req.side == "sell" and req.type == "limit":
            raise ProcessDied
        return leg

    r.sender.send = sends  # type: ignore[method-assign]


def _died_with_the_sell_working(
    tmp: Path, mp: pytest.MonkeyPatch, *, journal_too: bool = False
) -> tuple[Rig, Trade, Disk, dict[str, Any]]:
    """The worst restart: the stop is cancelled and the sell works at the broker, the process is gone, and nothing
    since before the stop's cancel is in the trade's file (it names the cancelled stop and no sell). With
    `journal_too` the journal took nothing either from the moment the disk was full (an exit still goes out, H4)."""
    r, t, disk = opened(tmp, mp)
    old_stop = r.b.resting_stops(SYM)[0].id
    disk.full = always
    _dies_once_the_sell_is_out(r)
    doc = exit_doc(r)
    with pytest.MonkeyPatch.context() as full:
        if journal_too:

            def no_space(*a: object, **k: object) -> None:
                raise ledger.LedgerWriteError("no space left on device")

            full.setattr(ledger, "append", no_space)
        with pytest.raises(ProcessDied):
            r.submit(doc)
    assert [(x.type, x.qty) for x in r.b.working(SYM)] == [("limit", LOTS)] and r.b.orders[
        old_stop
    ].status == "canceled"
    stale = on_disk(r, t)
    assert stale["state"] == "open" and stale["stop_broker_id"] == old_stop and stale["exit_cids"] == []
    return r, next_process(r), disk, doc


@pytest.mark.parametrize("disk_after", ["room", "still_full"])
def test_f4_a_restart_with_the_unsaved_sell_filled_meanwhile_sends_no_second_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disk_after: str
) -> None:
    r, t, disk, doc = _died_with_the_sell_working(tmp_path, monkeypatch)
    disk.full = None if disk_after == "room" else always
    r.b.fill(r.b.working(SYM)[0].id, "19.98")
    orders, check = set(r.b.orders), never_oversold(r)
    r.kill(3)
    assert r.submit(dict(doc)).status == "duplicate"
    r.submit(exit_doc(r, 19.97))
    polls(r, 20, check)
    r.submit(exit_doc(r, 19.96))
    assert set(r.b.orders) == orders and t.state == "closed" and sold(r) == LOTS and r.b.held_qty(SYM) == 0
    assert "PROTECT_MISSING" not in r.pages  # the cancelled stop the file names is never taken for a missing one


@pytest.mark.parametrize("disk_after", ["room", "still_full"])
def test_f4_a_restart_with_the_unsaved_sell_still_working_keeps_it_the_trade_s_one_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disk_after: str
) -> None:
    """The new process finds the sell through its leg: while it works no other sell and no stop is sent, whatever
    is asked (the same exit again, a new exit, kill 3). Once it has ended unfilled the lots are closed by one sell
    at a time, never for more than the account holds."""
    r, t, disk, doc = _died_with_the_sell_working(tmp_path, monkeypatch)
    disk.full = None if disk_after == "room" else always
    (first,) = r.b.working(SYM)
    check = never_oversold(r)
    assert r.oms._working_sell(t) is not None and t.exit_cids == [first.cid]  # given back by the journal's leg
    assert r.submit(dict(doc)).status == "duplicate"
    r.submit(exit_doc(r, 19.97))
    r.kill(3)
    r.gw.poll()
    check()
    while r.b.orders[first.id].status not in ("canceled", "filled"):  # until the new process may write and ends it
        assert [x.id for x in r.b.working(SYM)] == [first.id] and len(sells(r)) == 1
        polls(r, 1, check)
    r.fill_sells_when_sleeping(SYM)
    polls(r, 40, check)
    assert t.state == "closed" and sold(r) == LOTS and r.b.held_qty(SYM) == 0 and r.b.working(SYM) == []


def test_f4_a_stop_that_went_back_unsaved_is_the_trade_s_one_stop_after_a_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An exit that did not fill: the sell was cancelled and a new stop rests, and the file still names the old,
    cancelled stop. The next process takes the new stop for the trade's: no second stop, and no page for a stop
    that was never missing."""
    r, t, disk = opened(tmp_path, monkeypatch)
    old_stop = r.b.resting_stops(SYM)[0].id
    disk.full = always
    assert r.submit(exit_doc(r)).status == "accepted"
    (stop,) = r.b.resting_stops(SYM)
    assert on_disk(r, t)["stop_broker_id"] == old_stop != stop.id
    pages = len(r.pages)

    # the new stop is the trade's through the journal's leg (`_relink` writes nothing), so every start finds it the same
    # way for as long as the file is not saved again
    for _ in range(2):
        t = next_process(r)
        assert t.stop_broker_id == stop.id and on_disk(r, t)["stop_broker_id"] == old_stop
    disk.full = None
    check = never_oversold(r)
    polls(r, 20, check)
    assert (
        [x.id for x in r.b.resting_stops(SYM)] == [stop.id] and sells(r)[0].status == "canceled" and len(sells(r)) == 1
    )
    assert "PROTECT_MISSING" not in r.pages[pages:] and "UNPROTECTED_NO_ROOM" not in r.pages[pages:]
    assert t.held == LOTS and on_disk(r, t)["stop_broker_id"] == stop.id  # saved with the count of its refused sells
    t = next_process(r)
    polls(r, 5, check)
    assert t.stop_broker_id == stop.id and [x.id for x in r.b.resting_stops(SYM)] == [stop.id] and len(sells(r)) == 1
    assert "PROTECT_MISSING" not in r.pages[pages:]


@pytest.mark.parametrize("fate", ["still_working", "filled"])
def test_f4_a_restart_after_a_disk_that_took_neither_the_file_nor_the_journal_sends_no_second_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fate: str
) -> None:
    """The whole disk was full: the sell went out and neither the trade's file nor the journal has it. The next
    process finds it in the broker's own order list (FF-1) before it sends anything: it is the trade's one sell again.
    Filled, the trade is closed and nothing is sent, for the exit posted again, a new exit or kill 3. Still working, it
    is followed to its end like any sell, and the lots are sold once."""
    r, t, disk, doc = _died_with_the_sell_working(tmp_path, monkeypatch, journal_too=True)
    disk.full = None
    (first,) = r.b.working(SYM)
    if fate == "filled":
        r.b.fill(first.id, "19.98")
    assert r.journal.healthy and r.oms._working_sell(t) is None and t.exit_cids == []  # no record knows of it
    orders, check, pages = set(r.b.orders), never_oversold(r), len(r.pages)
    r.clock.sleep(120)  # the lease of the process before runs out: this one may send, and reads the list
    r.kill(3)
    for _ in range(40):
        r.submit(dict(doc))
        r.submit(exit_doc(r, 19.97))
        polls(r, 1, check)
    assert t.exit_cids[0] == first.cid and "ORDER_FOUND_AT_BROKER" in [n[1] for n in t.notes]
    if fate == "still_working":
        assert sold(r) == 0 and covered(r) and r.b.orders[first.id].status == "canceled"  # kill 3 asked for less
        r.fill_sells_when_sleeping(SYM, kind="market", price="19.90")  # the collars are used up by now
        polls(r, 10, check)
    else:
        assert set(r.b.orders) == orders
    assert sold(r) == LOTS and r.b.held_qty(SYM) == 0 and t.state == "closed"
    assert not {"EXIT_POSITION_SHORTFALL", "POSITION_SHORTFALL", "UNPROTECTED_NO_ROOM"} & set(r.pages[pages:])
