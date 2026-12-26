"""Three broker refusals of a trade's sell.

Today (oms/manager.py `MAX_SELL_REFUSALS`, `BLOCKED_SELL_EVERY`): the third refusal blocks the trade and pages
SELL_REFUSED_REPEATEDLY once; after every refusal the stop is put back; an engine's ordinary exits are no longer
sent; a flatten (kill 3, session end, expiry, a protection given up) keeps trying inside the session, one collared
limit sell each 30 s, never a market order. All of that is pinned here by the `test_guard_...` tests, which pass
today and must still pass.

Required, new: the third refusal also trips a standing latch of the gateway's own, `sell_refused`, exactly as the
`unprotected` latch is tripped (risk/latches.py): a file, in force until the owner removes it, read through
`Latches.active`; it pages LATCH_SELL_REFUSED once at the priority that wakes the owner; and the gateway is disarmed
for it as for any latch, by a journalled disarm whose reason is LATCH. No new disarm reason, and nothing new in the
control contract.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any

from doubles.night import (
    NightRig,
    disarm_codes,
    holds_into_the_next_day,
    latch_page,
    latched,
    nothing_latched,
    option_trade,
    run,
    wakes,
)
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.oms.manager import BLOCKED_SELL_EVERY, MAX_SELL_REFUSALS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
KIND = "sell_refused"  # the standing latch
PAGE = latch_page(KIND)  # LATCH_SELL_REFUSED
BLOCK_PAGE = "SELL_REFUSED_REPEATEDLY"
Asked = list[tuple[dt.datetime, OrderRequest]]


def _refusing_sells(r: NightRig) -> Asked:
    """The broker refuses every limit and market sell (a stop is taken); each one asked is kept with its time."""
    real, asked = r.b.place, []

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type in ("limit", "market"):
            asked.append((r.clock(), req))
            raise BrokerRejected(403, "no")
        return real(req)

    r.b.place = place  # type: ignore[method-assign]
    return asked


def _exit(r: NightRig, n: int) -> Any:
    doc = r.intent("exit", engine=ENGINE, option=True, qty=1, limit=1.9 - n / 100, stop=None, reason=f"X{n}")
    return r.submit(doc)


def _held(tmp_path: Path) -> tuple[NightRig, Trade, Asked]:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    return r, t, _refusing_sells(r)


def _blocked(tmp_path: Path) -> tuple[NightRig, Trade, Asked]:
    """The engine's exit refused by the broker three times."""
    r, t, asked = _held(tmp_path)
    for n in range(MAX_SELL_REFUSALS):
        _exit(r, n)
    assert MAX_SELL_REFUSALS == 3 and len(asked) == 3 and t.sell_refusals == 3
    return r, t, asked


# ---- required: red today ---------------------------------------------------------------------------------------
def test_three_broker_refusals_of_a_sell_trip_the_standing_latch_and_disarm(tmp_path: Path) -> None:
    r, t, asked = _held(tmp_path)
    before = disarm_codes(r)
    for n in range(2):
        _exit(r, n)
    r.gw.poll()
    assert len(asked) == 2 and nothing_latched(r) and disarm_codes(r) == before and r.gw.armed()  # two: nothing yet
    _exit(r, 2)
    r.gw.poll()
    assert len(asked) == 3 and t.sell_blocked
    assert latched(r, KIND), "three refusals of a trade's sell: no sell_refused latch"
    assert disarm_codes(r) == [*before, "LATCH"]  # the journal's disarm row: a latch
    assert [d["reason_code"] for d in r.disarm_reports] == ["LATCH"]  # and the api is told
    assert not r.gw.armed()
    run(r, 300)
    assert r.pages.count(PAGE) == 1 and wakes(PAGE)  # once, at the priority that wakes
    r.quotes.set("QRS", "19.99", "20.01")
    refused = r.submit(r.intent(engine="gap_hunter", symbol="QRS"))
    assert refused.status == "refused" and PAGE in refused.codes
    assert holds_into_the_next_day(r, KIND)  # standing: tomorrow's arming is refused for it


def test_three_refusals_of_the_gateways_own_flatten_sells_trip_it_too(tmp_path: Path) -> None:
    r, t, asked = _held(tmp_path)
    before = disarm_codes(r)
    r.kill(3)  # the owner's flatten: every collared sell of it is refused
    run(r, 60, every=2)
    assert t.sell_blocked and len(asked) >= 3 and r.pages.count(BLOCK_PAGE) == 1
    assert latched(r, KIND) and disarm_codes(r) == [*before, "LATCH"]
    assert r.pages.count(PAGE) == 1 and wakes(PAGE)


# ---- guards: green today, and still green with the rule ---------------------------------------------------------
def test_guard_the_third_refusal_blocks_the_trade_and_pages_once_at_the_priority_that_wakes(tmp_path: Path) -> None:
    r, t, _ = _held(tmp_path)
    for n in range(2):
        _exit(r, n)
    assert t.sell_refusals == 2 and not t.sell_blocked and BLOCK_PAGE not in r.pages  # two: not yet
    _exit(r, 2)
    assert t.sell_refusals == 3 and t.sell_blocked
    assert r.pages.count(BLOCK_PAGE) == 1 and r.pages.count(f"{BLOCK_PAGE}_T1") == 1
    assert wakes(f"{BLOCK_PAGE}_T1") and wakes(BLOCK_PAGE)
    run(r, 300)
    assert r.pages.count(f"{BLOCK_PAGE}_T1") == 1  # once a trade, never once a poll
    assert t.state == "open" and t.held == 1 and r.b.held_qty(OCC) == 1


def test_guard_after_every_refusal_the_stop_is_put_back(tmp_path: Path) -> None:
    r, t, _ = _held(tmp_path)
    for n in range(MAX_SELL_REFUSALS + 2):
        _exit(r, n)
        stops = r.b.resting_stops(OCC)
        assert len(stops) == 1 and stops[0].qty == 1 and stops[0].stop == Decimal("1.50")  # never bare, never two
        assert t.stop_broker_id == stops[0].id and t.state == "open"


def test_guard_a_blocked_trade_sends_no_ordinary_exit(tmp_path: Path) -> None:
    r, t, asked = _blocked(tmp_path)
    stop, placed = t.stop_broker_id, list(r.b.placed)
    for n in range(3, 6):
        r.clock.sleep(BLOCKED_SELL_EVERY.total_seconds() + 1)  # however long the engine waits
        res = _exit(r, n)
        assert res.status == "accepted" and res.detail["flat"] is False
        assert t.notes[-1][1] == "SELL_BLOCKED"
    assert len(asked) == 3 and r.b.placed == placed  # no sell was asked of the broker, and the stop was not touched
    assert t.stop_broker_id == stop and [x.id for x in r.b.resting_stops(OCC)] == [stop]


def test_guard_a_blocked_trades_flatten_tries_one_collared_limit_each_30_s_in_session_never_a_market_order(
    tmp_path: Path,
) -> None:
    r, t, asked = _blocked(tmp_path)
    assert r.gw._in_session()
    r.kill(3)
    run(r, 150, every=2)  # two and a half minutes of flatten, a poll every 2 s
    forced = asked[3:]
    assert 4 <= len(forced) <= 5, len(forced)  # one each 30 s, not one a poll
    assert all(q.type == "limit" and q.qty == 1 for _, q in forced)  # never a market order
    assert all(q.limit_price is not None and q.limit_price < Decimal("1.95") for _, q in forced)  # collared
    times = [at for at, _ in asked[2:]]  # from the last refusal before the block
    assert all(b - a >= BLOCKED_SELL_EVERY for a, b in pairwise(times))
    assert t.sell_blocked and t.state == "open" and r.b.held_qty(OCC) == 1
    assert len(r.b.resting_stops(OCC)) == 1  # the stop rests between the tries
    assert r.pages.count(f"{BLOCK_PAGE}_T1") == 1  # still paged once


def test_guard_a_blocked_trades_flatten_sends_nothing_after_the_close(tmp_path: Path) -> None:
    r, t, asked = _blocked(tmp_path)
    close = r.gw._close_at()
    assert close is not None
    r.clock.t = close + dt.timedelta(minutes=1)
    stop = t.stop_broker_id
    r.kill(3)
    run(r, 150, every=2)
    assert not r.gw._in_session() and len(asked) == 3
    assert t.stop_broker_id == stop and [x.id for x in r.b.resting_stops(OCC)] == [stop]
