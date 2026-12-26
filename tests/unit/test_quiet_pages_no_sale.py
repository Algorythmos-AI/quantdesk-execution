"""CANNOT_CLOSE: a trade is held, its stop may rest, and for five minutes in a row no sale could have been sent, because
the lease was not ours or the broker's view was too old to act on. A page only."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.rig import OCC, Rig
from quantdesk_execution import runtime
from quantdesk_execution.lease.lease import TTL
from quantdesk_execution.quiet import listed
from unit.test_quiet_pages_core import Desk, _until
from unit.test_quiet_pages_faults import loud, told_over
from unit.test_quiet_pages_flatten import after, armed, option, stock
from unit.test_quiet_pages_trade_watch import CODE, READS, _wired, away, full_disk, no_route, serve

SALE = "CANNOT_CLOSE"


def store_lost(r: Rig) -> None:
    r.lease_store.down = True


def another_holder(r: Rig) -> None:
    r.lease_store.rows["live-main"] = ["another", 99, after(r, 86400)]


def unreadable(r: Rig) -> None:
    """The reads fail; a send would still go through."""
    vars(r.b).update({k: no_route for k in READS if k != "cancel"})


def back(r: Rig) -> None:
    r.lease_store.down = False
    r.lease_store.rows.pop("live-main", None)
    for k in READS:
        vars(r.b).pop(k, None)


def cannot(r: Rig) -> bool:
    """This poll could not have sent a sale: the two silent pages the gateway has for it, still in force."""
    return bool(r.gw._firing & {"BROKER_VIEW_STALE"}) or not r.lease._renewed


def until_it_cannot(r: Rig) -> dt.datetime:
    while not cannot(r):
        serve(r, 1, step=1)
    return r.clock()


LOST = {"the store": store_lost, "another holder": another_holder, "the broker": unreadable}


@pytest.mark.parametrize("what", LOST)
def test_qp_no_sale_for_five_minutes_rings_once_and_not_before(tmp_path: Path, what: str) -> None:
    r = armed(tmp_path)
    t = stock(r)
    serve(r, 10)
    LOST[what](r)
    since = until_it_cannot(r)
    while r.clock() + dt.timedelta(seconds=1) < since + dt.timedelta(seconds=299):
        serve(r, 1, step=1)
        assert SALE not in r.pages
    serve(r, 8, step=1)
    assert r.pages.count(SALE) == 1 and t.held == 10 and r.b.resting_stops("ABC")
    serve(r, 1800)
    assert r.pages.count(SALE) == 1  # once a day while it lasts
    assert listed(SALE) and runtime.page_priority(SALE) == 5
    assert not listed("LEASE_LOST") and not listed("BROKER_VIEW_STALE")


@pytest.mark.parametrize("what", LOST)
def test_qp_a_loss_of_299_seconds_is_silent_and_the_next_one_counts_from_zero(tmp_path: Path, what: str) -> None:
    r = armed(tmp_path)
    stock(r)
    serve(r, 10)
    for _ in range(3):
        LOST[what](r)
        since = until_it_cannot(r)
        while r.clock() + dt.timedelta(seconds=1) < since + dt.timedelta(seconds=299):
            serve(r, 1, step=1)
        back(r)
        serve(r, 3, step=1)
        assert not cannot(r)
    assert SALE not in r.pages


def test_qp_the_five_minutes_without_a_sale_are_on_the_monotonic_clock(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    mono = [1000.0]
    r.gw.monotonic = lambda: mono[0]
    w = r.gw.trade_watch
    w.may_sell(False)
    w.check()
    r.clock.t += dt.timedelta(hours=1)
    for at, want in ((1299.999, 0), (1300.0, 1)):
        mono[0] = at
        w.may_sell(False)
        w.check()
        assert r.pages.count(SALE) == want


def test_qp_a_lease_loss_that_turns_into_a_broker_loss_is_one_loss(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    serve(r, 10)
    store_lost(r)
    serve(r, 200)
    unreadable(r)
    serve(r, 40)  # the last view is too old by now
    r.lease_store.down = False
    serve(r, 40)
    assert r.lease._renewed and SALE not in r.pages
    serve(r, 40)
    assert r.pages.count(SALE) == 1


def test_qp_one_poll_that_could_sell_ends_the_count_and_the_page(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    ended: list[str] = []
    r.gw.resolve = ended.append
    store_lost(r)
    serve(r, 280)
    r.lease_store.down = False
    serve(r, 1, step=1)
    store_lost(r)
    serve(r, 280)
    assert SALE not in r.pages and SALE not in ended
    serve(r, 30)
    assert r.pages.count(SALE) == 1 and SALE not in ended
    r.lease_store.down = False
    serve(r, 10)
    assert ended.count(SALE) == 1
    store_lost(r)
    serve(r, 320)
    assert r.pages.count(SALE) == 2


def test_qp_a_poll_that_ends_before_it_knows_whether_it_could_sell_counts_as_one_that_could_not(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    serve(r, 10)

    def broken() -> Any:
        raise RuntimeError("no")

    vars(r.gw).update(_entitlement=broken)
    serve(r, 290)
    assert SALE not in r.pages
    serve(r, 20)
    assert r.pages.count(SALE) == 1


@pytest.mark.parametrize("what", LOST)
def test_qp_no_sale_is_silent_with_nothing_held(tmp_path: Path, what: str) -> None:
    r = armed(tmp_path)
    serve(r, 10)
    LOST[what](r)
    serve(r, 1800)
    assert cannot(r) and SALE not in r.pages


def test_qp_a_trade_that_is_closed_meanwhile_ends_it(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = option(r)
    serve(r, 10)
    ended: list[str] = []
    r.gw.resolve = ended.append
    another_holder(r)
    serve(r, 200)
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.4")
    serve(r, 900)
    assert not t.held and cannot(r) and SALE not in r.pages
    assert SALE not in ended


def test_qp_a_second_gateway_that_never_gets_the_lease_rings(tmp_path: Path) -> None:
    """It holds the trade's file, and the first one, or whoever has the account, keeps the lease."""
    r = armed(tmp_path)
    t = stock(r)
    serve(r, 10)
    another_holder(r)
    r.restart()
    n = len(r.b.orders)
    serve(r, 290)
    assert SALE not in r.pages
    serve(r, 20)
    assert r.pages.count(SALE) == 1 and r.oms.trades[t.trade_id].held == 10 and len(r.b.orders) == n


def test_qp_a_gateway_that_starts_again_and_again_without_a_sale_rings(tmp_path: Path) -> None:
    """Every start would begin the five minutes again: the time is kept beside that of a bare trade."""
    r = armed(tmp_path)
    stock(r)
    serve(r, 10)
    another_holder(r)
    for _ in range(4):
        serve(r, 70)
        assert SALE not in r.pages
        r.restart()
    serve(r, 40)
    assert r.pages.count(SALE) == 1
    r.restart()
    serve(r, 2)
    assert r.pages.count(SALE) == 2  # by each process: the page of the last one may have died in its memory
    back(r)
    serve(r, 10)
    assert SALE not in json.loads((r.data / "bare_since.json").read_text())["since"]


def test_qp_core_no_sale_again_after_a_restart_in_the_same_half_hour_rings_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process that told of it is gone. The next one could sell at once, and tells that it is over."""
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        _wired(r, d)
        stock(r)
        store_lost(r)
        serve(r, 310)
        assert _until(lambda: loud(d, SALE) == 1)
        r.lease_store.down = False
        r.clock.t = after(r, TTL.total_seconds())
        r.restart()
        _wired(r, d)
        serve(r, 20)
        assert _until(lambda: told_over(d, SALE) == 1)
        store_lost(r)
        serve(r, 310)
        assert _until(lambda: loud(d, SALE) == 2) and told_over(d, SALE) == 1
    finally:
        d.close()


def test_qp_core_no_sale_again_after_a_process_that_died_before_it_told_the_end_rings_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its first poll that could sell took the time out of the file, and the end is told a poll later. The next process
    finds nothing kept, and tells it all the same."""
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        _wired(r, d)
        stock(r)
        store_lost(r)
        serve(r, 310)
        assert _until(lambda: loud(d, SALE) == 1)
        r.lease_store.down = False
        serve(r, 1, step=1)
        assert SALE not in json.loads((r.data / "bare_since.json").read_text())["since"] and told_over(d, SALE) == 0
        r.clock.t = after(r, TTL.total_seconds())
        r.restart()
        _wired(r, d)
        serve(r, 20)
        assert _until(lambda: told_over(d, SALE) == 1)
        store_lost(r)
        serve(r, 310)
        assert _until(lambda: loud(d, SALE) == 2) and told_over(d, SALE) == 1
    finally:
        d.close()


@pytest.mark.parametrize(
    "kept", ['{"day": "2026-12-01", "since": {}}', '{"day": "2026-11-30", "since": {}}', "{", None]
)
def test_qp_a_process_tells_the_end_of_no_sale_once_at_its_first_poll_that_can_sell(
    tmp_path: Path, kept: str | None
) -> None:
    """Whatever the file of the process before it says. With no file there was none, and nothing is told."""
    r = armed(tmp_path)
    stock(r)
    assert not (r.data / "bare_since.json").exists()
    if kept is not None:
        (r.data / "bare_since.json").write_text(kept)
    r.restart()
    ended: list[str] = []
    r.gw.resolve = ended.append
    store_lost(r)
    serve(r, 60)
    assert SALE not in ended
    back(r)
    serve(r, 2)
    assert ended.count(SALE) == (kept is not None)
    serve(r, 600)
    assert ended.count(SALE) == (kept is not None)


@pytest.mark.parametrize(("what", "silent"), [("the store", "LEASE_LOST"), ("the broker", "BROKER_VIEW_STALE")])
def test_qp_core_no_sale_rings_in_the_quiet_hours_and_the_page_before_it_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str, silent: str
) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        _wired(r, d)
        stock(r)
        serve(r, 10)
        LOST[what](r)
        serve(r, 200)
        sent = f"execution: {silent.lower()}"
        assert _until(lambda: any(sent in s.text.lower() for s in d.sent)) and loud(d, silent) == 0
        assert loud(d, SALE) == 0
        serve(r, 160)
        assert _until(lambda: loud(d, SALE) == 1) and loud(d, silent) == 0
    finally:
        d.close()


def test_qp_no_sale_rings_with_no_lease_no_broker_and_a_full_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path)
    stock(r)
    serve(r, 10)
    store_lost(r)
    away(r)
    full_disk(r, monkeypatch)
    vars(r.gw.trade_watch.times).update(_put=no_route)
    serve(r, 340)
    assert r.pages.count(SALE) == 1


def test_qp_a_new_day_tells_again_that_nothing_can_be_sold(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    serve(r, 10)
    unreadable(r)
    serve(r, 400)
    assert r.pages.count(SALE) == 1
    r.clock.t = dt.datetime(2026, 12, 2, 10, 0, tzinfo=ET)
    serve(r, 60)
    assert r.pages.count(SALE) == 2


def test_qp_the_orders_are_the_same_with_the_page_for_no_sale_and_without_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = []
    for name in ("with", "without"):
        (tmp_path / name).mkdir()
        r = armed(tmp_path / name)
        if name == "without":
            monkeypatch.setattr(type(r.gw.trade_watch), "_sale", lambda _self: None)
        t = stock(r)
        serve(r, 10)
        play: list[tuple[Callable[[Rig], None], float]] = [
            (another_holder, 400),
            (back, 20),
            (unreadable, 400),
            (back, 20),
        ]
        for step, s in play:
            step(r)
            serve(r, s)
        r.kill(3)
        r.fill_sells_when_sleeping("ABC")
        serve(r, 20)
        assert t.state == "closed" and (SALE in r.pages) == (name == "with")
        rows = [(o.symbol, o.side, o.type, o.qty, o.status, o.limit, o.stop) for o in r.b.orders.values()]
        got.append((rows, r.clock(), [p for p in r.pages if p != SALE]))
    assert got[0] == got[1]


def test_qp_a_short_loss_with_the_stop_last_seen_resting_is_silent(tmp_path: Path) -> None:
    r = armed(tmp_path)
    option(r)
    serve(r, 10)
    away(r)
    serve(r, 250)
    assert SALE not in r.pages and CODE not in r.pages  # its stop was last seen resting
