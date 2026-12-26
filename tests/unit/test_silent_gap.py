"""Lots without a stop that rests and without a sell that can fill are paged once a trade within the resolver's window,
whatever keeps them so (LO-6, V3-9). Only a page: this path sends no order. Through the real adapter's reads."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, next_process, opened, polls
from unit.test_two_stops import _after_cancel

PAGE = "NO_STOP_ORDER_UNKNOWN_T1"


def _ask(r: Rig, how: str) -> None:
    if how == "kill3":
        r.kill(int(KillState.FLATTEN), ENGINE)
    elif how == "move":
        res = r.submit(r.intent("protect", engine=ENGINE, option=True, qty=1, stop=1.7, reason="TRAIL"))
        assert "INTENT_INVALID" not in res.codes  # taken, or remembered until its cancel has landed
    else:
        r.submit(exit_intent(r, how))


def _paged_after(r: Rig, seconds: float) -> float:
    return polls(r, seconds, until=lambda: PAGE in r.pages, every=2.0)


@pytest.mark.parametrize("how", ["kill3", "flatten", "exit", "move"])
def test_lo6_a_stop_whose_cancel_nobody_confirms_is_paged_within_the_window(tmp_path: Path, how: str) -> None:
    r, t = opened(tmp_path)
    net = RealReads(r)
    _after_cancel(r, net, ("id", "cid", "open"))
    r.pages.clear()
    at, sent = r.clock(), len(r.b.orders)
    _ask(r, how)
    _paged_after(r, 60)
    assert PAGE in r.pages and (r.clock() - at).total_seconds() <= 30
    polls(r, 60, every=2.0)
    assert r.pages.count(PAGE) == 1 and t.held == 1 and len(r.b.orders) == sent  # nothing sold, no stop rested blind


@pytest.mark.parametrize("how", ["kill3", "flatten", "exit", "move"])
def test_lo6_a_cancel_the_broker_leaves_pending_is_paged_within_the_window(tmp_path: Path, how: str) -> None:
    r, _ = opened(tmp_path)
    RealReads(r)
    r.b.slow_cancel = True
    r.pages.clear()
    at = r.clock()
    _ask(r, how)
    _paged_after(r, 60)
    assert PAGE in r.pages and (r.clock() - at).total_seconds() <= 30


@pytest.mark.parametrize("how", ["kill3", "flatten", "exit", "move"])
def test_lo6_an_ordinary_cancel_pages_nothing(tmp_path: Path, how: str) -> None:
    r, _ = opened(tmp_path)
    RealReads(r)
    r.fill_sells_when_sleeping(OCC)
    r.pages.clear()
    _ask(r, how)
    polls(r, 60, every=2.0)
    assert PAGE not in r.pages


def _sell_cannot_fill(r: Rig, t: Trade, status: str) -> None:
    """The exit's sell is not cancelled in its own wait and then reads `status`: nothing of it fills any more today."""
    plain = r.b.cancel

    def cancel(oid: str, **kw: Any) -> None:
        if r.b.orders[oid].type == "limit":
            r.b.orders[oid].status = status
            return
        plain(oid, **kw)

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    r.submit(exit_intent(r))


@pytest.mark.parametrize("dead", [False, True])
@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("status", ["done_for_day", "calculated"])
def test_v3_9_a_sell_that_cannot_fill_today_is_paged_when_no_stop_rests(
    tmp_path: Path, status: str, restart: bool, dead: bool
) -> None:
    r, t = opened(tmp_path)
    net = RealReads(r)
    r.pages.clear()
    _sell_cannot_fill(r, t, status)
    if restart:
        r.clock.sleep(121)
        next_process(r)
    if dead:
        net.dead = lambda kind, key: kind in ("id", "cid")
    sent = len(r.b.orders)
    assert _paged_after(r, 60) <= 32 and PAGE in r.pages
    polls(r, 60, every=2.0)
    assert r.pages.count(PAGE) == 1 and len(r.b.orders) == sent


def _part_filled(tmp_path: Path) -> tuple[Rig, Trade, RealReads]:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    net = RealReads(r)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=2, limit=2.0, stop=1.5, max_loss=500)
    assert r.submit(doc).status == "accepted"
    r.pages.clear()
    return r, r.trade(doc), net


@pytest.mark.parametrize("answer", ["dead", "404"])
def test_lo6_a_part_filled_purchase_the_order_list_shows_ended_has_its_stop_soon(tmp_path: Path, answer: str) -> None:
    r, t, net = _part_filled(tmp_path)
    ids = ("id", "cid")
    if answer == "dead":
        net.dead = lambda kind, key: kind in ids
    else:
        net.change = lambda kind, key, body: None if kind in ids else body
    r.b.fill(t.entry_cid, "2.00", 1)
    assert polls(r, 60, until=lambda: [x.qty for x in r.b.resting_stops(OCC)] == [1], every=2.0) <= 8
    polls(r, 60, every=2.0)
    assert r.b.held_qty(OCC) == t.held == 1 and [x.qty for x in r.b.resting_stops(OCC)] == [1]
    assert not [p for p in r.pages if p.startswith(("NO_STOP", "PROTECT"))]


@pytest.mark.parametrize("list_says", ["dead", "still working", "without it"])
@pytest.mark.parametrize("answer", ["dead", "404"])
def test_lo6_a_part_filled_purchase_nobody_shows_ended_gets_no_guess_but_a_page(
    tmp_path: Path, answer: str, list_says: str
) -> None:
    """The rest may still fill, so no stop is rested on a guess."""
    r, t, net = _part_filled(tmp_path)

    def change(kind: str, key: str, body: Any) -> Any:
        if kind in ("id", "cid"):
            return None if answer == "404" else body
        if kind != "list" or list_says == "dead":
            return body
        rows = [x for x in body if x["client_order_id"] != t.entry_cid]
        mine = [x | {"status": "partially_filled"} for x in body if x["client_order_id"] == t.entry_cid]
        return rows if list_says == "without it" else rows + mine

    net.change = change
    net.dead = lambda kind, key: (
        (kind in ("id", "cid") and answer == "dead") or (kind == "list" and list_says == "dead")
    )
    r.b.fill(t.entry_cid, "2.00", 1)
    assert _paged_after(r, 60) <= 26 and PAGE in r.pages
    polls(r, 60, every=2.0)
    assert r.pages.count(PAGE) == 1 and r.b.resting_stops(OCC) == []
