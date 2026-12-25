"""More scenes for stock deliveries (E14)."""
import datetime as dt
from decimal import Decimal

import pytest
from quantdesk_core.clock import ET

from probe_sf_deliv import TEN, show
from quantdesk_execution.reconcile import deliveries
from quantdesk_execution.types import AssetClass
from unit.test_review_fixes import _delivered, _goes_on, _lags


def again(r):
    r.holder = "execution.serve.2"
    r.clock.sleep(120)
    r.restart()


@pytest.mark.parametrize("lag", [0, 3])
def test_a_restart_between_the_sale_and_its_booking(tmp_path, lag):
    r = _delivered(tmp_path, TEN, 100)
    (stop,) = r.b.resting_stops("ABC")
    _lags(r, 60 + 2 + lag)
    r.b.fill(stop.id, "17.99")
    n = len(r.b.placed)
    again(r)
    _goes_on(r, 15)
    show(r, f"restart after the fill, lag={lag}, sent after the sale {len(r.b.placed) - n}")


def test_the_deliveries_file_cannot_be_written_then_a_restart(tmp_path, monkeypatch):
    r = _delivered(tmp_path, TEN, 100)
    (stop,) = r.b.resting_stops("ABC")
    _lags(r, 70)
    r.b.fill(stop.id, "17.99")
    n = len(r.b.placed)
    real = deliveries.save

    def full(*a):
        raise OSError("full")

    monkeypatch.setattr(deliveries, "save", full)
    for _ in range(2):
        r.clock.sleep(2)
        r.beat()
        try:
            r.gw.poll()
        except OSError as e:
            print("  the poll raised", e)
    monkeypatch.setattr(deliveries, "save", real)
    print("  on disk", deliveries.load(r.data))
    again(r)
    _goes_on(r, 15)
    show(r, f"file not written, restart; sent after the sale {len(r.b.placed) - n}")


@pytest.mark.parametrize("restart", [False, True])
def test_a_part_of_the_stop_fills_and_the_broker_ends_the_rest(tmp_path, restart):
    r = _delivered(tmp_path, TEN, 100)
    (stop,) = r.b.resting_stops("ABC")
    _lags(r, 2)
    r.b.fill(stop.id, "17.99", 60)
    if restart:
        again(r)
    _goes_on(r, 3)
    show(r, "60 of 100 filled")
    r.b.cancel(stop.id)
    _goes_on(r, 10)
    show(r, "the rest cancelled by the broker")


def test_the_owner_sells_a_part_then_the_stop(tmp_path):
    r = _delivered(tmp_path, TEN, 100)
    (did,) = deliveries.load(r.data)
    r.close_requests = [{"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": did, "qty": 60, "ts": "x"}]

    def sells():
        for o in r.b.working("ABC"):
            if o.type == "limit":
                _lags(r, 3)
                r.b.fill(o.id, "19.00")

    r.clock.on_sleep.append(sells)
    _goes_on(r, 8)
    show(r, f"the owner sold 60; stops {[o.qty for o in r.b.resting_stops('ABC')]}")


@pytest.mark.parametrize("earlier", [False, True])
def test_the_same_day_s_second_row_is_posted_later(tmp_path, earlier):
    """16:45 finds 100 of the day, 07:00 finds 150 of the same day: the 50 are never recorded."""
    r = _delivered(tmp_path, TEN, *([100] if earlier else []))
    if earlier:
        (stop,) = r.b.resting_stops("ABC")
        r.b.fill(stop.id, "17.99")
        _goes_on(r, 3)
    day = dt.date(2026, 12, 6)
    deliveries.record(r.data, day, {"ABC": 100})
    print("\n  recorded again:", deliveries.record(r.data, day, {"ABC": 150}))
    r.b.pos["ABC"] = [150, Decimal(20), AssetClass.STOCK]
    n = len(r.pages)
    _goes_on(r, 300)
    show(r, f"earlier={earlier}; stops {[o.qty for o in r.b.resting_stops('ABC')]}; new pages in 10 min {r.pages[n:]}")
