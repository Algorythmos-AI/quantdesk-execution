"""Scenes for stock deliveries (E14)."""
import datetime as dt
import json
from decimal import Decimal

import pytest
from quantdesk_core.clock import ET

from doubles.rig import Rig
from quantdesk_execution.reconcile import deliveries
from quantdesk_execution.types import AssetClass
from unit.test_review_fixes import _delivered, _goes_on, _lags

TEN = dt.datetime(2026, 12, 7, 10, 0, tzinfo=ET)


def show(r, what):
    print("\n##", what)
    print("  held", r.b.held_qty("ABC"), "orders", [(o.type, o.side, o.qty, o.status) for o in r.b.orders.values()])
    print("  trades", [(t.state, t.qty, t.sold_qty, [n[2:] for n in t.notes if n[1] == "DELIVERY"]) for t in r.oms.trades.values()])
    print("  deliveries", {k: (v["qty"], v["closed"]) for k, v in deliveries.load(r.data).items()})
    print("  pages", list(dict.fromkeys(r.pages)))


@pytest.mark.parametrize("lag", [0, 3])
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("names", ["one", "both"])
@pytest.mark.parametrize("by", ["stop", "session"])
def test_old_file(tmp_path, names, strict, lag, by):
    now = TEN if by == "stop" else dt.datetime(2026, 12, 7, 15, 49, 50, tzinfo=ET)
    r = _delivered(tmp_path, now, 100, 50)
    r.b.holds_lots_back = strict
    (t,) = r.oms.trades.values()
    if names == "one":
        for n in t.notes:
            if n[1] == "DELIVERY":
                del n[3:]
        r.oms.save(t)
        r.holder = "execution.serve.2"
        r.clock.sleep(120 if by == "stop" else 0)
        if by == "stop":
            r.restart()
            _goes_on(r, 2)
    if by == "stop":
        (stop,) = r.b.resting_stops("ABC")
        _lags(r, lag + 1)
        r.b.fill(stop.id, "17.99")
    else:
        done = []

        def sells():
            for o in r.b.working("ABC"):
                if o.type == "limit" and not done:
                    done.append(1)
                    _lags(r, lag + 1)
                    r.b.fill(o.id, "19.00")

        r.clock.on_sleep.append(sells)
    n = len(r.b.placed)
    _goes_on(r, 20)
    show(r, f"names={names} strict={strict} lag={lag} by={by} orders before={n} after={len(r.b.placed)}")
    print("  LEFT WORKING", [(o.type, o.qty) for o in r.b.working("ABC")])


def test_ended_long_ago_and_more_shares_than_recorded(tmp_path):
    for earlier in (False, True):
        p = tmp_path / str(earlier)
        p.mkdir()
        r = _delivered(p, dt.datetime(2026, 12, 7, 10, 0, tzinfo=ET), *([100] if earlier else []))
        if earlier:
            (stop,) = r.b.resting_stops("ABC")
            r.b.fill(stop.id, "17.99")
            _goes_on(r, 3)
            for t in r.oms.trades.values():  # as if weeks ago
                t.date = "2026-11-20"; [n.__setitem__(0, "2026-11-20T15:00:00Z") for n in t.notes]
        # a new delivery is recorded with 100, the account shows 200 (a split, or a leg posted late)
        r.b.pos["ABC"] = [200, Decimal(20), AssetClass.STOCK]
        deliveries.record(r.data, dt.date(2026, 12, 6), {"ABC": 100})
        n = len(r.pages)
        _goes_on(r, 60)
        show(r, f"earlier={earlier}; stops {[o.qty for o in r.b.resting_stops('ABC')]}; new pages {r.pages[n:]}")


def test_one_read_without_the_position(tmp_path):
    r = _delivered(tmp_path, TEN, 100)
    (did,) = deliveries.load(r.data)
    real = r.b.positions
    r.b.positions = lambda: []
    _goes_on(r, 1)
    r.b.positions = real
    _goes_on(r, 3)
    show(r, "one empty positions read while its trade is open")
    r.close_requests = [{"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": did, "qty": 100, "ts": "x"}]
    _goes_on(r, 10)
    show(r, "the owner asks to close it")


def test_one_read_without_the_position_before_the_open(tmp_path):
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 7, 9, 29, 50, tzinfo=ET))
    deliveries.record(r.data, dt.date(2026, 12, 4), {"ABC": 100})
    r.quotes.set("ABC", "19.00", "19.02")
    _goes_on(r, 1)
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]
    _goes_on(r, 30)
    show(r, "the positions show the delivery one poll after it is recorded")
