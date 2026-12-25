"""The second delivery of a trade whose file names one: how long does the stop for sold shares rest?"""
import datetime as dt

import pytest
from quantdesk_core.clock import ET

from quantdesk_execution.reconcile import deliveries
from unit.test_review_fixes import _delivered, _goes_on, _lags


@pytest.mark.parametrize("lag", [0, 1, 3])
@pytest.mark.parametrize("by", ["stop", "session"])
@pytest.mark.parametrize("how", ["old_file", "recorded_after"])
def test_phantom(tmp_path, lag, by, how):
    now = dt.datetime(2026, 12, 7, 10 if by == "stop" else 15, 0 if by == "stop" else 49, 50, tzinfo=ET)
    if how == "old_file":
        r = _delivered(tmp_path, now, 100, 50)
        (t,) = r.oms.trades.values()
        for n in t.notes:
            if n[1] == "DELIVERY":
                del n[3:]
    else:  # the positions show 150 when the trade is opened, the record of the 50 comes after it
        r = _delivered(tmp_path, now, 100)
        (t,) = r.oms.trades.values()
        assert t.qty == 100
    if how == "recorded_after":
        pytest.skip("needs a trade opened from 150 with 100 recorded; see below")
    placed, sold = [], []
    place = r.b.place

    def places(req):
        placed.append((r.clock(), req.type, req.qty))
        return place(req)

    r.b.place = places
    if by == "stop":
        (stop,) = r.b.resting_stops("ABC")
        _lags(r, lag + 1)
        r.b.fill(stop.id, "17.99")
        sold.append(r.clock())
    else:
        def sells():
            for o in r.b.working("ABC"):
                if o.type == "limit" and not sold:
                    _lags(r, lag + 1)
                    r.b.fill(o.id, "19.00")
                    sold.append(r.clock())
        r.clock.on_sleep.append(sells)
    rest = 0.0
    for _ in range(300):
        r.clock.sleep(1)
        rest += bool(sold) and bool(r.b.resting_stops("ABC"))
        r.clock.sleep(1)
        rest += bool(sold) and bool(r.b.resting_stops("ABC"))
        r.beat()
        r.gw.poll()
    late = [x for x in placed if sold and x[0] > sold[0]]
    print(f"\n## {how} {by} lag={lag}: orders sent for sold shares {[(a, b) for _, a, b in late]}, a stop for them rests ~{rest} s;",
          "latches", r.gw.latches.active(r.gw.ny_date()), "open trades", [(t.held, t.state) for t in r.oms.trades.values() if t.active])
