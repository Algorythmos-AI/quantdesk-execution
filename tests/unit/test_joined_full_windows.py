"""Joined: one trade closed for a lost lease store while other traffic takes every call the minute's windows have left.

What the trade may still do then is what it holds (broker/budget.py): the way there (its stop, and a second one since a
sell of a part was lost) and the way back (the sell taken back, the stop rested again) must both be in it."""

from __future__ import annotations

import datetime as dt
import itertools
import threading
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.broker.budget import RateBudget, protective_floor
from quantdesk_execution.risk.database_lost import CUT_OFF_S, START_S
from unit.test_budget_floor import _metered, _refused
from unit.test_database_lost import Store
from unit.test_two_stops import two_stops

CALL_S, POLL_S = 0.2, 2.0
TAKE_BACK_S = 10.0  # a sell that rests is taken back from the cut-off on, not before it
UNTIL_S = 125.0
NAMES = ("account", "open_orders", "positions", "position", "clock", "get", "get_by_client_id", "place", "cancel")
RED = pytest.mark.xfail(
    strict=True, reason="the calls an exit holds with the store lost: the database rule's next head"
)


def _other_traffic(bud: RateBudget) -> None:
    """On a thread of its own, as other requests are: what a trade holds is spent by its own thread only."""

    def takes() -> None:
        for pool in ("routine", "lookup", "priority", "protect"):
            while not _refused(bud, pool):
                pass

    x = threading.Thread(target=takes)
    x.start()
    x.join()


def _night(tmp: Path, stops: int, sell: str, full_from: str) -> tuple[Rig, list[tuple[float, int, int, int]]]:
    """(age of the outage, lots held, lots under a stop, lots in a sell) at every change, looked at around each call."""
    r, t, _, _, extra = two_stops(tmp)
    if stops == 1:
        r.b.fill(extra, "1.50")
        for _ in range(5):
            r.clock.sleep(POLL_S)
            r.beat()
            r.gw.poll()
    assert len(r.b.resting_stops(OCC)) == stops and t.held == r.b.held_qty(OCC)
    store = Store(r.clock)
    store.rows = r.lease_store.rows
    r.gw.lease.store = store
    r.beat()
    r.gw.poll()
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    store.down, lost_at, full = True, r.clock().timestamp(), full_from == "the_start"
    seen: list[tuple[float, int, int, int]] = []

    def age() -> float:
        return r.clock().timestamp() - lost_at

    def look() -> None:
        sells = [x for x in r.b.working(OCC) if x.side == "sell"]
        stop = sum(x.qty - x.filled for x in sells if x.type == "stop")
        now = (age(), r.b.held_qty(OCC), stop, sum(x.qty - x.filled for x in sells) - stop)
        if not seen or now[1:] != seen[-1][1:]:
            seen.append(now)

    def wrap(name: str) -> None:
        real = getattr(r.b, name)

        def call(*a: Any, **kw: Any) -> Any:
            nonlocal full
            if full and age() >= START_S - POLL_S:
                _other_traffic(bud)
            r.clock.t += dt.timedelta(seconds=CALL_S)
            look()
            a_sell = name == "place" and a[0].type == "limit"
            if a_sell and sell == "refused":
                full = full or full_from == "the_sell"
                raise BrokerRejected(422, "refused")
            out = real(*a, **kw)
            if a_sell and sell == "fills":
                r.b.fill(a[0].client_order_id, str(a[0].limit_price))
            full = full or (name == "cancel" and full_from == "the_cancel") or (a_sell and full_from == "the_sell")
            look()
            return out

        setattr(r.b, name, call)

    for name in NAMES:
        wrap(name)
    while age() < UNTIL_S:
        r.beat()
        r.gw.poll()
        r.clock.sleep(POLL_S)
        look()
    seen.append((age(), *seen[-1][1:]))
    return r, seen


@pytest.mark.parametrize("stops", [1, 2])
@pytest.mark.parametrize(
    ("full_from", "sell"),
    [
        ("the_start", "unfilled"),
        ("the_start", "fills"),
        pytest.param("the_cancel", "unfilled", marks=RED),
        pytest.param("the_cancel", "refused", marks=RED),
        pytest.param("the_cancel", "fills", marks=RED),
        pytest.param("the_sell", "unfilled", marks=RED),
        ("the_sell", "refused"),
        ("the_sell", "fills"),
    ],
)
def test_joined_a_trade_closed_in_an_outage_with_every_call_window_full_is_flat_or_under_its_stops_by_the_cut_off(
    tmp_path: Path, stops: int, full_from: str, sell: str
) -> None:
    r, seen = _night(tmp_path, stops, sell, full_from)
    by = CUT_OFF_S + (TAKE_BACK_S if sell == "unfilled" else 0)
    after = [x for x, y in itertools.pairwise(seen) if y[0] > by]  # what stood at `by`, and every change since
    assert after and all(stop == held for _, held, stop, _ in after), seen
    bare = [y[0] - x[0] for x, y in itertools.pairwise(seen) if x[2] + x[3] < x[1]]
    assert sum(bare) < 60, seen  # so nothing is bare for as long as NO_KNOWN_STOP waits
    assert not [p for p in r.pages if p.startswith("NO_KNOWN_STOP")]
