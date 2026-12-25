"""DB-2, DB-3 and DB-5 with a delivery open (shares an assignment or an exercise brought, a trade of no engine): nothing
sells it but the owner, so an outage leaves it under its plain stop. And one trade's error stops no other's close, nor the
latch, the end of the arming and the pages behind it."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.oms.manager import DATABASE_LOST, HELD_DATABASE_LOST
from quantdesk_execution.types import AssetClass
from unit.test_database_lost_calls import NAMES, OCCS, Many

SHARES = "XYZ"
CHECK_FAILED = "DATABASE_LOST_CHECK_FAILED"


class Delivered(Many):
    """`n` option trades and one delivery, which stands at `place` among them."""

    def __init__(self, tmp: Path, n: int, place: int) -> None:
        super().__init__(tmp, (1,) * n)
        r = self.r
        (r.data / "deliveries.json").write_text(
            json.dumps({"dlv-20261203-0001": {"symbol": SHARES, "qty": 100, "date": "2026-12-03"}})
        )
        r.b.pos[SHARES] = [100, Decimal(20), AssetClass.STOCK]
        r.quotes.set(SHARES, "19.99", "20.01")
        r.gw.poll()
        r.gw.poll()
        self.d: Any = r.gw.oms.find("execution", SHARES)
        assert self.d is not None and self.shares_stop() == 100 and r.gw.reconcile_clean
        rest = [t for t in r.gw.oms.active() if t is not self.d]
        order = [*rest[:place], self.d, *rest[place:]]
        r.gw.oms.trades = {t.trade_id: t for t in order}
        assert [t.trade_id for t in r.gw.oms.active()] == [t.trade_id for t in order]
        self.sells_fill = True
        self.calls.clear()

    def shares_stop(self) -> int:
        return sum(x.qty - x.filled for x in self.r.b.working(SHARES) if x.type == "stop")

    def touched(self) -> list[tuple[float, str, str]]:
        """What the broker was asked to do about the delivery."""
        return [c for c in self.calls if c[2] == SHARES and c[1].startswith(("cancel", "place"))]


def _told(s: Many) -> None:
    assert s.latched and not s.r.gw.armed() and s.paged("LATCH_DATABASE_LOST") == 1


# ---- the delivery ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("place", [0, 1, 2])
def test_db2_a_delivery_is_not_closed_and_keeps_no_other_trade_from_its_close(tmp_path: Path, place: int) -> None:
    s = Delivered(tmp_path, 2, place)
    s.lose()
    s.run(108)
    assert [t.state for t in s.trades] == ["closed", "closed"]
    assert {t.exit_reason for t in s.trades} == {DATABASE_LOST}
    assert s.touched() == [] and s.shares_stop() == 100 and s.d.state == "open"
    _told(s)
    assert s.paged(CHECK_FAILED) == 0
    assert [n[1] for n in s.d.notes if n[1].startswith("DATABASE_LOST")] == ["DATABASE_LOST_STOP_KEPT"]


def test_db5_a_delivery_alone_is_not_closed_and_the_latch_is_tripped(tmp_path: Path) -> None:
    s = Delivered(tmp_path, 0, 0)
    s.lose()
    s.run(108)
    assert s.touched() == [] and s.shares_stop() == 100
    _told(s)
    assert s.paged(CHECK_FAILED) == 0 and s.paged("DATABASE_LOST_NO_TRADE") == 0


def test_db2_no_kill_file_is_read_for_a_delivery(tmp_path: Path) -> None:
    """A kill closes an engine's trades, and a delivery is of none. The session's end still counts for it."""
    s = Delivered(tmp_path, 1, 0)
    gw = s.r.gw
    gw.kill.reading("options_clone", False)
    with pytest.raises(Exception, match="KILL_BAD_ENGINE"):
        gw.kill.reading("execution", False)
    assert gw._own_close_due(s.d) is False and gw._own_close_due(s.trades[0]) is False
    s.r.kill(3, "options_clone")
    assert gw._own_close_due(s.d) is False and gw._own_close_due(s.trades[0]) is True


@pytest.mark.parametrize(("at", "qty"), [(50.0, 40), (80.0, 40), (80.0, 100)])
def test_db3_an_owners_request_to_sell_a_delivery_waits_out_the_outage(tmp_path: Path, at: float, qty: int) -> None:
    """Asked where no sell may go any more, it is not marked as done: it sells once the lease is renewed, one time."""
    s = Delivered(tmp_path, 0, 0)
    s.lose()
    s.run(at)
    did = "dlv-20261203-0001"
    s.r.close_requests = [{"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": did, "qty": qty, "ts": "x"}]
    s.run(108)
    assert s.touched() == [] and s.shares_stop() == 100 and s.r.gw._close_seq == 0
    s.store.down = False
    s.run_for(60)
    assert s.r.b.held_qty(SHARES) == s.shares_stop() == 100 - qty and s.r.gw._close_seq == 41
    assert len(s.seen("place limit", None)) == 1


@pytest.mark.parametrize("restart", ["", "in the outage", "between the two"])
def test_db3_two_requests_that_waited_out_the_outage_sell_once_each_also_over_a_restart(
    tmp_path: Path, restart: str
) -> None:
    s = Delivered(tmp_path, 0, 0)
    s.lose()
    s.run(80)
    s.r.close_requests = [
        {"seq": n, "hash": "h", "engine": "execution", "symbol_ref": "dlv-20261203-0001", "qty": qty, "ts": "x"}
        for n, qty in ((41, 40), (42, 25))
    ]
    s.run(100)
    if restart == "in the outage":
        s.r.restart()
    s.run(108)
    assert s.touched() == [] and s.shares_stop() == 100 and s.r.gw._close_seq == 0
    if restart == "between the two":  # no price once the first has sold: the second waits, and the process ends
        real = s.r.b.place

        def place(req: Any) -> Any:
            if req.symbol == SHARES and req.type == "limit":
                s.r.quotes.q.pop(SHARES, None)
            return real(req)

        s.r.b.place = place  # type: ignore[method-assign]
    s.store.down = False
    s.poll_until(lambda: s.r.gw._close_seq > 0)
    if restart == "between the two":
        s.run_for(10)
        assert s.r.gw._close_seq == 41 and s.r.b.held_qty(SHARES) == s.shares_stop() == 60
        s.r.b.place = real  # type: ignore[method-assign]
        s.r.restart()
        s.r.quotes.set(SHARES, "19.99", "20.01")
    s.run_for(150)  # an old lease of the process before may have to run out first
    assert s.r.gw._close_seq == 42 and s.r.b.held_qty(SHARES) == s.shares_stop() == 35
    sold = [o.qty for o in s.r.b.orders.values() if o.symbol == SHARES and o.side == "sell" and o.type == "limit"]
    assert sold == [40, 25]


# ---- an error in one trade ---------------------------------------------------------------------------------------
def _fails_for(s: Many, obj: Any, name: str, trade_id: Callable[..., bool]) -> list[int]:
    real, seen = getattr(obj, name), [0]

    def call(*a: Any, **k: Any) -> Any:
        if trade_id(*a, **k):
            seen[0] += 1
            raise RuntimeError("one trade's own fault")
        return real(*a, **k)

    setattr(obj, name, call)
    return seen


@pytest.mark.parametrize("bad", [0, 1, 2])
def test_db2_an_error_in_one_trade_ends_neither_the_loop_nor_what_follows_it(tmp_path: Path, bad: int) -> None:
    s = Many(tmp_path, (1, 1, 1))
    s.sells_fill = True
    s.lose()
    seen = _fails_for(s, s.r.gw, "_own_close_due", lambda t: t is s.trades[bad])
    s.run(108)
    assert seen[0] > 1  # at each poll of the close, and paged once
    assert [t.state for i, t in enumerate(s.trades) if i != bad] == ["closed", "closed"]
    assert s.stop_of(bad) == 1 and s.trades[bad].state == "open"
    _told(s)
    assert s.paged(CHECK_FAILED) == 1
    assert "DATABASE_LOST_STOP_KEPT" in [n[1] for n in s.trades[bad].notes]


@pytest.mark.parametrize("bad", [0, 1])
def test_db3_an_exit_held_in_the_outage_is_carried_out_beside_one_that_fails(tmp_path: Path, bad: int) -> None:
    s = Many(tmp_path, (1, 1))
    s.lose()
    s.run(78)  # past the cut-off: both stops rest, and an exit is held
    for i in (0, 1):
        assert s.ask("exit", i, 1).status == "accepted" and not s.sells(i)
    s.sells_fill = True
    seen = _fails_for(s, s.r.gw, "submit", lambda doc, *_a, **_k: s.r.gw._symbol(doc) == OCCS[bad])
    s.store.down = False
    s.run_for(20)
    assert seen[0] > 1 and s.trades[1 - bad].state == "closed" and s.stop_of(bad) == 1
    assert s.paged(CHECK_FAILED) == 1
    assert s.r.b.held_qty(OCCS[bad]) == 1


@pytest.mark.parametrize("bad", [0, 1])
def test_db3_an_exit_that_joined_the_rules_sell_is_remembered_beside_a_trade_that_fails(
    tmp_path: Path, bad: int
) -> None:
    s = Many(tmp_path, (1, 1))
    s.lose()
    s.poll_until(lambda: bool(s.sells(0) and s.sells(1)))
    for i in (0, 1):
        assert s.ask("exit", i, 1).status == "accepted"
    seen = _fails_for(s, s.r.gw.database_lost, "_unsold", lambda t: t is s.trades[bad])
    s.run(100)
    assert seen[0] > 1 and s.under_stops()
    kept = [c for h in s.trades[1 - bad].held_exits.values() for c in h["codes"]]
    assert HELD_DATABASE_LOST in kept and s.paged(CHECK_FAILED) == 1


@pytest.mark.parametrize("bad", [0, 1, 2])
def test_db3_a_trade_whose_sells_cannot_be_told_keeps_no_other_from_its_stop_and_its_page(
    tmp_path: Path, bad: int
) -> None:
    """A question most steps of the rule ask fails for one trade, there alone: the holding of calls right after the
    renewal, the way back and the pages at the end go on for the others, and the poll itself never raises."""
    s = Many(tmp_path, (1, 1, 1))
    s.lose()
    seen = _fails_for(
        s,
        s.r.gw.oms,
        "_working_sell",
        lambda t: t is s.trades[bad] and sys._getframe(2).f_globals["__name__"].endswith("risk.database_lost"),
    )
    s.run(108)
    good = [i for i in range(3) if i != bad]
    assert seen[0] > 1 and all(s.stop_of(i) == 1 and not s.sells(i) for i in good)
    assert all(s.seen("place limit", i) for i in good)
    assert all("DATABASE_LOST_STOP_KEPT" in [n[1] for n in s.trades[i].notes] for i in good)
    _told(s)
    assert s.paged(CHECK_FAILED) == 1


@pytest.mark.parametrize("bad", [0, 1])
def test_db3_an_entry_that_cannot_be_ended_keeps_no_other_from_its_cancel(tmp_path: Path, bad: int) -> None:
    s = Many(tmp_path, (1,))
    entries = []
    for name, occ in list(zip(NAMES, OCCS, strict=True))[1:3]:
        s.r.quotes.set(occ, "1.95", "2.05")
        doc = s.r.intent(
            engine="options_clone", symbol=name, occ=occ, option=True, qty=1, limit=2.0, stop=1.5, max_loss=1000
        )
        assert s.r.submit(doc).status == "accepted"
        entries.append(s.r.trade(doc))
    s.lose()
    seen = _fails_for(s, s.r.gw.oms, "flatten_isolated", lambda t, *_a: t is entries[bad])
    s.run(108)
    assert seen[0] > 1 and s.paged(CHECK_FAILED) == 1
    assert [x.type for x in s.r.b.working(OCCS[2 - bad])] == []
