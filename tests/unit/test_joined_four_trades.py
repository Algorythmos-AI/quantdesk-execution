"""Joined: four trades held when the lease store is lost, one of them under two stops, behind the broker's call budget.

Each part is right for one trade. Here they share one minute's calls: what one trade holds for its way back must neither
be missing for it nor leave another trade without its stop.

The rule for a lost store (DB-3) reads each trade's cancelled stop by its id in every poll. Each order has a wait of its
own after a failed read (C3-P), so it is the one unanswered lookup a poll (`oms/turns.py`) that keeps a dark broker from
taking a time-out for each trade."""

from __future__ import annotations

import datetime as dt
import itertools
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.broker.budget import protective_floor
from quantdesk_execution.risk.database_lost import CUT_OFF_S, START_S
from unit.test_budget_floor import _metered
from unit.test_database_lost import WINDOW_S, Store
from unit.test_database_lost_unread_stop import VIEW, Unread
from unit.test_joined_full_windows import CALL_S, NAMES, POLL_S, TAKE_BACK_S, UNTIL_S, _other_traffic
from unit.test_two_stops import two_stops

STOCKS = ("ABC", "DEF", "GHI")
BARE_S = 125.0  # the longest that lots may be without a stop and a sell in an outage
Seen = dict[str, list[tuple[float, int, int, int]]]


def _night(tmp: Path, sell: str, full_from: str) -> tuple[Rig, Seen]:
    """For each symbol (age of the outage, lots held, lots under a stop, lots in a sell) at every change."""
    r, *_ = two_stops(tmp)
    r.arm(max_positions=4, per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    for s in STOCKS:
        r.entered(symbol=s)
    symbols = (OCC, *STOCKS)
    assert [len(r.b.resting_stops(s)) for s in symbols] == [2, 1, 1, 1]
    store = Store(r.clock)
    store.rows = r.lease_store.rows
    r.gw.lease.store = store
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    for _ in range(35):  # what a minute of ordinary polls leaves in the windows
        r.beat()
        r.gw.poll()
        r.clock.sleep(POLL_S)
    store.down, lost_at, full = True, r.clock().timestamp(), full_from == "the_start"
    r.pages.clear()
    seen: Seen = {s: [] for s in symbols}

    def age() -> float:
        return r.clock().timestamp() - lost_at

    def look() -> None:
        for s in symbols:
            sells = [x for x in r.b.working(s) if x.side == "sell"]
            stop = sum(x.qty - x.filled for x in sells if x.type == "stop")
            now = (age(), r.b.held_qty(s), stop, sum(x.qty - x.filled for x in sells) - stop)
            if not seen[s] or now[1:] != seen[s][-1][1:]:
                seen[s].append(now)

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
                raise BrokerRejected(422, "refused")
            out = real(*a, **kw)
            if a_sell and sell == "fills":
                r.b.fill(a[0].client_order_id, str(a[0].limit_price))
            full = full or (name == "cancel" and full_from == "the_cancel")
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
    for s in symbols:
        seen[s].append((age(), *seen[s][-1][1:]))
    return r, seen


@pytest.mark.parametrize("sell", ["unfilled", "refused", "fills"])
@pytest.mark.parametrize("full_from", ["never", "the_start", "the_cancel"])
def test_joined_four_trades_in_an_outage_are_each_flat_or_under_their_stops_and_none_is_bare_for_four_seconds(
    tmp_path: Path, full_from: str, sell: str
) -> None:
    r, seen = _night(tmp_path, sell, full_from)
    for s, x in seen.items():
        assert all(stop + out <= held for _, held, stop, out in x), (s, x)  # never more on sale than held
        by = CUT_OFF_S + (TAKE_BACK_S if sell == "unfilled" else 0)
        after = [a for a, b in itertools.pairwise(x) if b[0] > by]
        assert after and all(stop == held for _, held, stop, _ in after), (s, x)
        bare = [b[0] - a[0] for a, b in itertools.pairwise(x) if a[2] + a[3] < a[1]]
        assert max(bare, default=0) < 4, (s, x)  # 1.5 s measured
    assert not [p for p in r.pages if p.startswith("NO_KNOWN_STOP")]
    if full_from == "never" and sell == "fills":
        assert [r.b.held_qty(s) for s in seen] == [0, 0, 0, 0]  # and with calls free every trade is closed


@pytest.mark.parametrize("timeout_s", [1.0, 10.0])
@pytest.mark.parametrize("names", [("get",), (*VIEW, "get")], ids=["reads by id", "every read"])
def test_joined_a_dark_broker_takes_one_lookups_time_out_a_poll_and_four_trades_come_back_under_their_stops(
    tmp_path: Path, names: tuple[str, ...], timeout_s: float
) -> None:
    s = Unread(tmp_path, (1, 1, 1, 1), land_s=1.0)
    s.timeout_s = timeout_s
    s.lose()
    s.poll_until(lambda: len(s.sent("cancel", "stop")) >= 4)
    s.fail = (names, s.age, 30.0)
    polls: list[tuple[float, int]] = []
    real = s.r.gw.poll

    def poll() -> Any:
        age, n = s.age, len(s.dead)
        out = real()
        polls.append((s.age - age, sum(1 for _, what in s.dead[n:] if what == "get")))
        return out

    s.r.gw.poll = poll  # type: ignore[method-assign]
    s.run(WINDOW_S - 5)
    assert max(n for _, n in polls) == 1
    # one time-out for a lookup, one for the view, and what the poll does besides
    assert max(took for took, _ in polls) <= timeout_s * (2 if len(names) > 1 else 1) + 6
    assert s.under_stops() and all(s.bare[i] and s.longest(i) <= BARE_S for i in range(4))


@pytest.mark.parametrize("land_s", [0.0, 5.0])
@pytest.mark.parametrize("full", ["from the start", "from the first cancel"])
def test_joined_four_trades_in_an_outage_with_every_window_used_up_end_under_their_stops(
    tmp_path: Path, full: str, land_s: float
) -> None:
    s = Unread(tmp_path, (1, 1, 1, 1), land_s=land_s)
    s.lose()
    if full == "from the start":
        s.full_from = START_S - 2
    else:
        s.poll_until(lambda: bool(s.sent("cancel", "stop")))
        s.full_from = 0.0
    s.run(WINDOW_S - 5)
    assert s.under_stops() and all(s.longest(i) <= BARE_S for i in range(4))
    assert bool(s.sent("cancel", "stop")) is (full != "from the start")  # no call to come back with: no stop goes
