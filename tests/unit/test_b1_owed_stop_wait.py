"""B1b, measured and not built: how long a stop the gateway owes waits behind the poll's own broker reads.

The gateway owes a stop: the last poll's send of it was refused for the rate limit. The stop is sized from the view
the poll reads, so it is sent after that poll's three reads, never before them
(`test_b1_a_stop_the_gateway_owes_is_sent_while_a_broker_read_is_slow` in test_b1_slow_broker_read.py is an expected
failure for that reason: a stop sized from an earlier view could be a sell for a position that is gone).

This test measures the limit that leaves. With each of the three reads taking the adapter's whole read limit
(`CALL_READ_S`), the stop still rests in that same poll, after the reads: the position is without its stop for three
read limits, and no longer. The seconds are printed (`pytest -s`), on the gateway's own clock.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import CALL_READ_S
from quantdesk_execution.gateway import LOCK_BUDGET_S

ENGINE = "options_clone"
VIEW_READS = ("account", "open_orders", "positions")  # the poll's three reads, in the order it makes them


def _slow(r: Rig, read: str, took_s: float, order: list[str]) -> None:
    """The next call of `read` takes `took_s` by the gateway's clock."""
    real = getattr(r.b, read)

    def slow(*a: Any, **k: Any) -> Any:
        setattr(r.b, read, real)
        r.clock.t += dt.timedelta(seconds=took_s)
        order.append(read)
        return real(*a, **k)

    setattr(r.b, read, slow)


def test_b1b_measured_an_owed_stop_rests_in_the_same_poll_after_three_reads_at_the_read_limit(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.b.local_budget_refusals = 1  # the stop's first send is refused before it leaves
    r.gw.poll()
    assert t.state == "open" and t.held == 1 and r.oms.stop_rate_limited == {t.trade_id}
    assert r.b.resting_stops(OCC) == []  # the gateway owes the stop

    order: list[str] = []
    for read in VIEW_READS:
        _slow(r, read, CALL_READ_S, order)
    r.beat()
    began = r.clock()
    r.gw.poll()  # one poll: its three reads each take the adapter's whole read limit

    (stop,) = r.b.resting_stops(OCC)  # the stop rests when that same poll ends
    assert (stop.qty, str(stop.stop), stop.status) == (1, "1.50", "new") and t.stop_broker_id == stop.id
    assert order == list(VIEW_READS)  # all three reads were made, and each was slow
    assert stop.submitted_at is not None
    waited = (stop.submitted_at - began).total_seconds()
    print(
        f"\nB1b measured: an owed stop was sent {waited:.1f} s into the poll, after its three broker reads "
        f"of {CALL_READ_S:.0f} s each (lock budget {LOCK_BUDGET_S:.0f} s)"
    )
    assert waited == 3 * CALL_READ_S  # after the reads, and not a second later
    assert [x.type for x in r.b.orders.values() if x.side == "sell"] == ["stop"]  # one stop, and no other sell
    assert r.gw.armed() and t.state == "open"
