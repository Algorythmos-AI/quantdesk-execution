"""DB-6: the database is back and the trade is under its stop again. A sell of this rule that ended as the poll read it by
its id, and not while the poll followed it, had left the trade `exiting`: its stop could not be raised, `unprotected` did
not count it, and a fill of its stop hours later was told as this rule's sale."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.outbox.machine import S
from unit.test_database_lost import Sim

BACK = pytest.mark.parametrize(("back", "fail_s"), [(70.0, 2.0), (47.0, 0.05)])  # frozen, and refused at once


def lost(tmp: Path, back: float, fail_s: float, *, sells_end: bool = True) -> Sim:
    """The store is back while the cancel of this rule's sell has not landed: it lands before the next poll."""
    s = Sim(tmp, call_s=0.15)
    s.land_s = 0.5
    s.poll()
    s.poll()
    s.log.clear()
    s.store.fail_s, s.store.down = fail_s, True
    if not sells_end:
        s.poll_until(lambda: bool(s.working("limit")))
        s.land_s = 10_000.0
    s.run(back)
    s.store.down = False
    assert s.t.state == "exiting" and s.t.exit_reason == "DATABASE_LOST"
    return s


def reopened(tmp: Path, back: float, fail_s: float) -> Sim:
    s = lost(tmp, back, fail_s)
    s.poll_until(s.stop_rests)
    s.run_for(12)
    assert s.stop_rests() and s.t.held == s.r.b.held_qty(OCC) == 1
    assert s.t.state == "open" and s.t.exit_reason == ""
    assert [n[1] for n in s.t.notes].count("REOPENED_AFTER_DATABASE_LOST") == 1  # the morning can explain the state
    return s


def raise_stop(s: Sim) -> Any:
    doc = s.r.intent("protect", engine="options_clone", option=True, qty=1, limit=2.0, stop=1.7, reason="TRAIL")
    return s.r.submit(doc)


@BACK
def test_db6_a_trade_put_back_under_its_stop_is_open_again_and_its_stop_can_be_raised(
    tmp_path: Path, back: float, fail_s: float
) -> None:
    s = reopened(tmp_path, back, fail_s)
    assert raise_stop(s).status == "accepted"
    s.run_for(12)
    assert s.stop_rests() and s.t.stop_price == Decimal("1.7")


@BACK
def test_db6_a_trade_open_again_that_loses_its_stop_trips_unprotected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, back: float, fail_s: float
) -> None:
    s = reopened(tmp_path, back, fail_s)

    def refuse(_req: Any) -> Any:
        raise BrokerRejected(422, "refused")

    monkeypatch.setattr(s.r.b, "place", refuse)
    s.r.b._cancel_now(s.r.b.orders[s.t.stop_broker_id])
    s.run_for(60)
    assert "unprotected" in s.r.gw.latches.active(s.r.gw.ny_date())


@BACK
def test_db6_a_stop_that_fills_after_the_trade_is_open_again_is_no_sale_of_this_rule(
    tmp_path: Path, back: float, fail_s: float
) -> None:
    s = reopened(tmp_path, back, fail_s)
    s.r.b.fill(s.t.stop_broker_id, "1.50")
    s.run_for(12)
    assert s.t.state == "closed" and s.t.exit_reason != "DATABASE_LOST" and s.paged("DATABASE_LOST_SOLD") == 0


def test_db6_a_trade_is_not_open_again_while_its_sell_may_still_work(tmp_path: Path) -> None:
    s = lost(tmp_path, 47.0, 0.05, sells_end=False)
    for _ in range(8):
        s.poll()
        assert s.t.state == "exiting" and s.working("limit") and not s.working("stop")
    landing = s._landing
    assert landing  # its cancel was asked, and has not landed
    s._landing = [(s.age, oid) for _, oid in landing]
    s.run_for(20)
    assert s.t.state == "open" and s.stop_rests()


def test_db6_a_trade_that_a_kill_closes_is_left_to_the_kill(tmp_path: Path) -> None:
    s = lost(tmp_path, 70.0, 2.0)
    s.r.quotes.q.pop(OCC)  # the kill has no price to sell at yet
    s.r.kill(3, "options_clone")
    for _ in range(8):
        s.poll()
        assert s.t.state == "exiting"
    s.sells_fill = True
    s.r.quotes.set(OCC, "1.95", "2.05")
    s.run_for(30)
    assert s.t.state == "closed" and s.t.exit_reason == "KILL_3" and s.r.b.held_qty(OCC) == 0


@BACK
@pytest.mark.parametrize("sold", [True, False])
def test_db6_a_sell_whose_end_only_the_list_told_is_read_by_its_id_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, back: float, fail_s: float, sold: bool
) -> None:
    """The list's row may lack a fill (LO-8). Opened before that read, a sale of this rule would not be told as one."""
    s = lost(tmp_path, back, fail_s)
    sell, get = s.r.b.rec(s.t.exit_cids[-1]), s.r.b.get
    silent = [True]

    def read(order_id: str, *a: Any, **k: Any) -> Any:
        if order_id == sell.id and silent:
            raise TransportError("TIMEOUT")
        return get(order_id, *a, **k)

    monkeypatch.setattr(s.r.b, "get", read)
    s.poll_until(lambda: sell.cid in s.r.gw.oms._read_again and s.stop_rests())
    s.run_for(12)
    assert s.t.state == "exiting" and s.t.exit_reason == "DATABASE_LOST"
    if sold:
        sell.filled, sell.avg = 1, Decimal("1.9")
        s.r.b.pos[OCC] = [0, *s.r.b.pos[OCC][1:]]
    silent.clear()
    s.poll_until(lambda: s.t.state != "exiting")
    assert (s.t.state, s.t.exit_reason) == (("closed", "DATABASE_LOST") if sold else ("open", ""))
    s.run_for(12)
    assert s.paged("DATABASE_LOST_SOLD") == int(sold)


DOUBTS: dict[str, Callable[[Sim, Any, pytest.MonkeyPatch], object]] = {
    "none": lambda s, leg, mp: None,
    "the sell may still work": lambda s, leg, mp: mp.setattr(leg, "state", S.CANCEL_REQUESTED),
    "the sell was never seen": lambda s, leg, mp: mp.setattr(leg, "state", S.ABSENT),
    "a fill has no price yet": lambda s, leg, mp: (
        mp.setattr(leg, "filled_qty", 1),
        mp.setattr(leg, "avg_price", None),
    ),
    "a sell is not in the journal": lambda s, leg, mp: mp.setattr(s.t, "exit_cids", [*s.t.exit_cids, "unknown"]),
    "a stop for one lot of two": lambda s, leg, mp: mp.setattr(s.t, "filled_qty", 2),
    "nothing is held": lambda s, leg, mp: mp.setattr(s.t, "filled_qty", 0),
    "its entry was closed": lambda s, leg, mp: mp.setattr(s.t, "state", "entering"),
    "no stop rests": lambda s, leg, mp: mp.setattr(s.r.gw, "open_orders", []),
    "the stop's cancel is out": lambda s, leg, mp: mp.setattr(s.r.gw.oms, "_cancel_asked", lambda _id: True),
    "the close is not this rule's": lambda s, leg, mp: mp.setattr(s.t, "exit_reason", "TARGET"),
    "the store is lost": lambda s, leg, mp: mp.setattr(s.r.gw.lease, "outage_s", lambda: 5.0),
    "the lease is not ours": lambda s, leg, mp: mp.setattr(s.r.gw.lease, "token", None),
    "the view is old": lambda s, leg, mp: mp.setattr(s.r.gw, "_may_close", lambda: False),
}


@pytest.mark.parametrize("doubt", DOUBTS)
def test_db6_any_doubt_leaves_the_trade_as_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, doubt: str) -> None:
    s = reopened(tmp_path, 47.0, 0.05)
    s.t.state, s.t.exit_reason = "exiting", "DATABASE_LOST"
    s.r.gw.oms.save(s.t)
    DOUBTS[doubt](s, s.r.gw.oms.s.ob.legs[s.t.exit_cids[-1]], monkeypatch)
    before, sent = s.t.state, list(s.log)
    s.r.gw.database_lost._reopen_all()
    assert s.t.state == ("open" if doubt == "none" else before) and s.log == sent
    assert [t.state for t in s.r.gw.oms.store.load_all()] == ["open" if doubt == "none" else "exiting"]  # on its file
    assert s.paged("DATABASE_LOST_CHECK_FAILED") == 0
