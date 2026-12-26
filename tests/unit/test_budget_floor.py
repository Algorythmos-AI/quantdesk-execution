"""P-BUD: routine order lookups never take the protective calls a stop, a sell, a cancel or a kill needs, and the
read-backs of a close are not held back by that rule.

A routine lookup uses the routine window first and may borrow the protective one only above its floor; a priority
lookup (the read-backs of the protective paths) may take any free protective call.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import to_utc_iso
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.rig import Rig
from quantdesk_execution.__main__ import POLL_STREAM_UP_S
from quantdesk_execution.broker.alpaca import AlpacaBroker, place_pool
from quantdesk_execution.broker.base import BrokerRejected, RateLimited, TransportError
from quantdesk_execution.broker.budget import (
    CLOSE_CALLS,
    EXIT_CALLS,
    HELD_KEEP,
    PARTIAL_CALLS,
    PROTECTIVE_PER_MIN,
    RESIZE_CALLS,
    ROUTINE_PER_MIN,
    SEND_RESERVE,
    TAIL_CALLS,
    BudgetExhausted,
    Pool,
    RateBudget,
    closes_per_minute,
    protective_floor,
)
from quantdesk_execution.oms.manager import CANCEL_OVERDUE_S
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.protect.orders import sell_request, stop_request
from quantdesk_execution.reconcile.poll import reconcile
from quantdesk_execution.types import AssetClass, Position

KEY = SecretStr("k")
OCC = "ABC261204C00020000"


def _order(**kw: Any) -> dict[str, Any]:
    base = {
        "id": "o1",
        "client_order_id": "c1",
        "symbol": OCC,
        "side": "sell",
        "qty": "1",
        "filled_qty": "0",
        "type": "limit",
        "limit_price": "2",
        "stop_price": None,
        "time_in_force": "day",
        "status": "new",
    }
    return {**base, **kw}


def _hammered(floor: int | None = None) -> tuple[AlpacaBroker, list[tuple[str, str]], int]:
    """The real adapter on its real budget, one instant: the routine window used up by the poll's reads, then 60
    order lookups by id (an unfilled exit read back twice a second for half a minute). Returns the broker, the
    calls that reached the wire, and how many of the lookups did."""
    sent: list[tuple[str, str]] = []
    acct = {"account_number": "LV12345678", "equity": "1", "last_equity": "1", "buying_power": "1", "status": "ACTIVE"}

    def h(req: httpx.Request) -> httpx.Response:
        sent.append((req.method, req.url.path))
        if req.url.path == "/v2/account":
            return httpx.Response(200, json=acct)
        if req.method == "DELETE":
            return httpx.Response(204)
        if req.url.path.endswith("/do-not-exercise"):
            return httpx.Response(200, json={})
        if req.url.path.startswith("/v2/positions/"):
            return httpx.Response(
                200, json={"symbol": OCC, "qty": "1", "avg_entry_price": "2", "asset_class": "us_option"}
            )
        return httpx.Response(200, json=_order())

    b = verified_adapter(KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(h), monotonic=lambda: 1000.0)
    if floor is not None:
        b.budget.set_floor(floor)
    for _ in range(ROUTINE_PER_MIN):
        b.account()
    looked = 0
    for _ in range(60):
        try:
            b.get("o1")
            looked += 1
        except TransportError as e:
            assert str(e) == "RATE_BUDGET"
    return b, sent, looked


def test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window() -> None:
    assert (EXIT_CALLS, CLOSE_CALLS, PROTECTIVE_PER_MIN) == (7, 8, 20)
    assert [protective_floor(n) for n in (0, 1, 2, 3, 4, 20, 100)] == [0, 10, 18, 20, 20, 20, 20]
    assert SEND_RESERVE == 2 and protective_floor(-1) == 0 and protective_floor(2, protective=10) == 10
    assert closes_per_minute() == 2 and closes_per_minute(40) == 5
    assert RateBudget().floor == PROTECTIVE_PER_MIN  # until an arming is read: routine lookups borrow nothing
    bud = RateBudget(protective=5)
    bud.set_floor(3)
    assert bud.floor == 3
    bud.set_floor(9)
    assert bud.floor == 5  # never more than the window
    with pytest.raises(ValueError, match="floor"):
        bud.set_floor(-1)
    with pytest.raises(ValueError, match="floor"):
        RateBudget(send_floor=-1)


@pytest.mark.parametrize(("floor", "lent"), [(None, 0), (20, 0), (16, 4), (8, 12), (0, 18)])
def test_pbud_routine_lookups_with_the_routine_window_full_take_only_what_lies_above_the_floor(
    floor: int | None, lent: int
) -> None:
    b, sent, looked = _hammered(floor)
    assert looked == lent
    assert len(sent) == ROUTINE_PER_MIN + lent  # a refused lookup opens no connection
    assert b.budget.used("protect") == lent and b.budget.refused == 60 - lent
    assert b.budget.room(PROTECTIVE_PER_MIN - lent) and not b.budget.room(PROTECTIVE_PER_MIN - lent + 1)


@pytest.mark.parametrize("call", ["stop", "sell", "cancel", "do_not_exercise", "position", "read_back", "by_cid"])
def test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out(call: str) -> None:
    b, sent, _ = _hammered(16)
    n = len(sent)
    if call == "stop":
        b.place(stop_request("s1", OCC, 1, AssetClass.OPTION, Decimal("1.50"), Decimal("1.40")))
    elif call == "sell":
        b.place(sell_request("x1", OCC, 1, AssetClass.OPTION, Decimal("1.90")))
    elif call == "cancel":
        b.cancel("o1")
    elif call == "do_not_exercise":
        b.do_not_exercise(OCC)
    elif call == "read_back":
        assert b.get("o1", priority=True) is not None  # a protective path's own lookup
    elif call == "by_cid":
        assert b.get_by_client_id("c1", priority=True) is not None
    else:
        assert b.position(OCC) is not None
    assert len(sent) == n + 1 and b.budget.used("protect") == 5
    with pytest.raises(TransportError, match="RATE_BUDGET"):
        b.get("o1")  # the routine kinds stay refused
    with pytest.raises(TransportError, match="RATE_BUDGET"):
        b.get_by_client_id("c1")
    assert len(sent) == n + 1


def test_pbud_a_priority_lookup_uses_the_routine_window_first_and_then_every_protective_call() -> None:
    bud = RateBudget(routine=2, protective=6, monotonic=lambda: 0.0)
    for _ in range(2):
        bud.take("priority")
    assert (bud.used("routine"), bud.used("protect")) == (2, 0)
    with pytest.raises(BudgetExhausted):
        bud.take("lookup")  # the floor is the whole window
    for _ in range(4):
        bud.take("priority")
    assert bud.used("protect") == 4
    with pytest.raises(BudgetExhausted):
        bud.take("priority")  # the last two are for sends


def test_pbud_read_backs_never_take_the_last_two_protective_calls_so_a_send_always_has_one() -> None:
    bud = RateBudget(monotonic=lambda: 0.0, send_floor=0)
    for _ in range(ROUTINE_PER_MIN):
        bud.take("routine")
    got = 0
    for _ in range(200):  # a cancel's confirmation, or a working sell, read back as fast as it will go
        try:
            bud.take("priority")
            got += 1
        except BudgetExhausted:
            pass
    assert got == PROTECTIVE_PER_MIN - SEND_RESERVE == 18 and bud.used("protect") == 18
    with pytest.raises(BudgetExhausted):
        bud.take("lookup")
    bud.take("protect")  # the sell
    bud.take("protect")  # the stop rested again
    with pytest.raises(BudgetExhausted):
        bud.take("protect")
    part = RateBudget(routine=0, protective=3, monotonic=lambda: 0.0)
    part.take("priority")
    with pytest.raises(BudgetExhausted):
        part.take("priority")  # two left: not for a read-back
    assert part.room(2) and not part.room(3)


def test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first() -> None:
    bud = RateBudget(routine=2, protective=20, monotonic=lambda: 0.0, send_floor=16)
    for _ in range(2):
        bud.take("lookup")
    assert (bud.used("routine"), bud.used("protect")) == (2, 0)
    for _ in range(4):
        bud.take("lookup")
    assert bud.used("protect") == 4
    with pytest.raises(BudgetExhausted):
        bud.take("lookup")
    for _ in range(16):
        bud.take("protect")
    with pytest.raises(BudgetExhausted):
        bud.take("protect")
    exact = RateBudget(routine=0, protective=3, monotonic=lambda: 0.0, send_floor=2)
    exact.take("lookup")
    with pytest.raises(BudgetExhausted):
        exact.take("lookup")  # the call that would cut into an exact floor is refused


def test_pbud_in_a_cool_down_routine_lookups_are_refused_and_protective_calls_and_their_lookups_go_out() -> None:
    now = [0.0]
    bud = RateBudget(routine=5, protective=5, monotonic=lambda: now[0], send_floor=0)
    bud.cool_down(30)
    pools: tuple[Pool, ...] = ("lookup", "routine", "relay")
    for pool in pools:
        with pytest.raises(BudgetExhausted):
            bud.take(pool)
    assert (bud.used("routine"), bud.used("protect"), bud.refused) == (0, 0, 3)
    bud.take("priority")
    bud.take("protect")
    assert bud.used("routine") + bud.used("protect") == 2
    now[0] = 30.0
    bud.take("lookup")  # the cool-down is over


# ---- a close on the real budget ---------------------------------------------------------------------------------
SYMS = ("ABC", "DEF", "GHI", "JKL")
_RAW: dict[int, tuple[Callable[[], Any], Callable[[], Any]]] = {}  # the double's own reads, not counted


def _metered(r: Rig) -> tuple[RateBudget, list[tuple[str, str]]]:
    """The rig's broker double behind a real RateBudget, each call counted in the window the adapter counts it in
    (`test_pbud_the_adapter_counts_each_call_in_its_window` pins those against the adapter itself)."""
    bud = RateBudget(monotonic=lambda: r.clock().timestamp())
    log: list[tuple[str, str]] = []

    def wrap(name: str, pool: Callable[..., str], refused: type[Exception]) -> None:
        real = getattr(r.b, name)

        def call(*a: Any, **kw: Any) -> Any:
            p = pool(*a, **kw)
            try:
                bud.take(p)  # type: ignore[arg-type]
            except BudgetExhausted:
                log.append((name, "refused"))
                raise (
                    RateLimited("local budget") if refused is RateLimited else TransportError("RATE_BUDGET")
                ) from None
            log.append((name, p))
            return real(*a, **kw)

        setattr(r.b, name, call)

    for name in ("get", "get_by_client_id"):
        wrap(name, lambda *a, priority=False, **kw: "priority" if priority else "lookup", TransportError)
    raw_positions = r.b.positions
    r.b.position = lambda symbol: next((p for p in raw_positions() if p.symbol == symbol), None)  # type: ignore[method-assign]
    wrap("position", lambda *a, **kw: "protect", TransportError)
    for name in ("account", "open_orders", "positions", "clock"):
        wrap(name, lambda *a, **kw: "routine", TransportError)
    wrap("cancel", lambda *a, protective=True, **kw: "cancel" if protective else "entry_cancel", RateLimited)
    wrap("do_not_exercise", lambda *a, **kw: "protect", RateLimited)
    wrap("place", place_pool, RateLimited)
    r.b.budget = bud  # type: ignore[attr-defined]
    return bud, log


def _open(tmp_path: Path, n: int) -> tuple[Rig, list[Trade], RateBudget, list[tuple[str, str]]]:
    """`n` filled entries with their stops resting, then the budget put in front of the broker with its routine
    window used up (a minute of polls) and the sells filling as soon as the gateway waits."""
    r = Rig(tmp_path)
    r.arm()
    trades = [r.entered(symbol=s)[1] for s in SYMS[:n]]
    r.oms.deadline = None
    for s in SYMS[:n]:
        r.fill_sells_when_sleeping(s)
    _RAW[id(r)] = (r.b.positions, r.b.open_orders)
    bud, log = _metered(r)
    bud.set_floor(protective_floor(4))
    for _ in range(ROUTINE_PER_MIN):
        bud.take("routine")
    return r, trades, bud, log


def _close(r: Rig, t: Trade, how: str) -> bool:
    positions, open_orders = _RAW[id(r)]
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    if how == "exit":
        return bool(r.oms.exit(t, t.held, None, "TARGET", pos, oo))
    return bool(r.oms.flatten(t, "KILL_3", pos, oo))


def _resting_stops(r: Rig, t: Trade) -> int:
    return len(r.b.resting_stops(t.symbol))


def test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first(
    tmp_path: Path,
) -> None:
    r, (t,), bud, log = _open(tmp_path, 1)
    assert _close(r, t, "exit") is True and t.state == "closed"
    assert log == [
        ("position", "protect"),  # the lots are still there
        ("get", "priority"),  # the stop, read back before its cancel
        ("cancel", "cancel"),
        ("get", "priority"),  # the cancel confirmed
        ("position", "protect"),  # one fresh read before the sell
        ("place", "sell"),
        ("get", "priority"),  # the sell, followed
        ("get", "priority"),  # ... to its fill
    ]
    # the stop's call was held and not needed: it went back when the trade closed
    assert len(log) == CLOSE_CALLS and bud.used("protect") == CLOSE_CALLS and bud.refused == 0
    assert bud.held(t.trade_id) == 0
    # one call short of EXIT_CALLS: nothing is touched, the stop stays
    r2, (t2,), bud2, log2 = _open(tmp_path / "b", 1)
    for _ in range(PROTECTIVE_PER_MIN - EXIT_CALLS + 1):
        bud2.take("protect")
    assert _close(r2, t2, "exit") is False and log2 == [] and _resting_stops(r2, t2) == 1
    assert t2.notes[-1][1] == "EXIT_DEFERRED_BUDGET"


@pytest.mark.parametrize("how", ["exit", "flatten"])
@pytest.mark.parametrize("n", [1, 2, 4])
def test_pbud_with_the_routine_window_full_the_sells_of_one_two_and_four_positions_go_out(
    tmp_path: Path, how: str, n: int
) -> None:
    r, trades, bud, log = _open(tmp_path, n)
    first = [_close(r, t, how) for t in trades]
    per_minute = closes_per_minute()
    assert first == [True] * min(n, per_minute) + [False] * max(n - per_minute, 0)
    for t, done in zip(trades, first, strict=True):
        if done:
            assert t.state == "closed" and t.held == 0
        else:  # deferred whole: its stop was never cancelled, and nothing of it was sent
            assert t.state == "open" and _resting_stops(r, t) == 1 and t.notes[-1][1] == "EXIT_DEFERRED_BUDGET"
    assert ("cancel", "refused") not in log and ("place", "refused") not in log
    assert [x for x in log if x[1] == "lookup"] == []  # every lookup of a close is a priority one
    # the rest go a minute later, when the window has rolled: four positions are flat in two passes
    r.clock.sleep(60.5)
    for _ in range(ROUTINE_PER_MIN):
        bud.take("routine")
    second = [_close(r, t, how) for t in trades if t.state != "closed"]
    assert second == [True] * (n - min(n, per_minute))
    assert all(t.state == "closed" and t.held == 0 for t in trades)
    assert len([x for x in r.b.orders.values() if x.side == "sell" and x.type == "limit" and x.filled]) == n


def test_pbud_a_cancel_s_confirmation_is_not_refused_while_routine_lookups_are(tmp_path: Path) -> None:
    """The case the floor must not make: the cancel sent, its confirmation refused, no sell and no stop."""
    r, (t,), _bud, log = _open(tmp_path, 1)
    with pytest.raises(TransportError, match="RATE_BUDGET"):
        r.b.get(t.stop_broker_id)  # a routine lookup: the floor holds it back
    assert log.pop() == ("get", "refused")
    assert _close(r, t, "exit") is True
    assert ("get", "refused") not in log and t.notes[-1][1] == "CLOSED"
    assert "EXIT_DEFERRED_STOP_UNCONFIRMED" not in [x[1] for x in t.notes]


def test_pbud_the_adapter_counts_each_call_in_its_window() -> None:
    b, _sent, _ = _hammered(0)  # routine full, the protective window lent out to the send reserve: 18 lookups in it
    assert b.budget.used("protect") == PROTECTIVE_PER_MIN - SEND_RESERVE
    fresh, _, _ = _hammered(20)
    used = fresh.budget.used
    fresh.get("o1", priority=True)
    fresh.get_by_client_id("c1", priority=True)
    fresh.position(OCC)
    fresh.cancel("o1")
    fresh.do_not_exercise(OCC)
    fresh.place(sell_request("x1", OCC, 1, AssetClass.OPTION, Decimal("1.90")))
    fresh.place(stop_request("s1", OCC, 1, AssetClass.OPTION, Decimal("1.50"), None))
    assert (used("routine"), used("protect")) == (ROUTINE_PER_MIN, 7)
    with pytest.raises(RateLimited):
        fresh.cancel("o1", protective=False)  # an entry's cancel is routine: nothing below the floor of 20
    fresh.budget.set_floor(12)
    fresh.cancel("o1", protective=False)  # 13 were free: one above the floor
    with pytest.raises(RateLimited):
        fresh.cancel("o1", protective=False)
    assert used("protect") == 8
    fresh.budget.set_floor(20)
    # which kind each send is: the last call a trade holds is its stop's, and only a stop's send says "stop"
    sell = sell_request("x2", OCC, 1, AssetClass.OPTION, Decimal("1.90"))
    assert place_pool(sell) == "sell" and place_pool(dataclasses.replace(sell, side="buy")) == "routine"
    assert place_pool(stop_request("s2", OCC, 1, AssetClass.OPTION, Decimal("1.50"), None)) == "stop"
    assert place_pool(stop_request("s3", OCC, 1, AssetClass.OPTION, Decimal("1.50"), Decimal("1.40"))) == "stop"
    assert place_pool(sell_request("x3", OCC, 1, AssetClass.OPTION, None, "market")) == "sell"
    with fresh.budget.spending("T", 1):
        assert fresh.budget.reserve("T", 4)
        assert used("protect") == 12
        fresh.cancel("o1")  # held: 3 left
        fresh.position(OCC)  # held: 2 left
        fresh.place(sell_request("x4", OCC, 1, AssetClass.OPTION, Decimal("1.90")))  # held: 1 left
        fresh.place(stop_request("s4", OCC, 1, AssetClass.OPTION, Decimal("1.50"), None))  # the last one
        assert fresh.budget.held("T") == 0 and used("protect") == 12
    buy = dataclasses.replace(sell_request("b1", OCC, 1, AssetClass.OPTION, Decimal("1.90")), side="buy")
    with pytest.raises(RateLimited):
        fresh.place(buy)  # an entry is a routine call: refused with the routine window full
    assert used("protect") == 12


# ---- who asks for which kind ------------------------------------------------------------------------------------
def _asked(r: Rig) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for name in ("get", "get_by_client_id"):
        real = getattr(r.b, name)

        def call(x: str, *, priority: bool = False, _real: Any = real, _name: str = name) -> Any:
            out.append((_name, priority))
            return _real(x, priority=priority)

        setattr(r.b, name, call)
    return out


def test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "0.79", "0.81")
    _, t = r.entered(option=True, limit=0.8, stop=0.5)
    asked = _asked(r)
    s = r.oms.s
    s.read_id(t.stop_broker_id)  # a lookup is routine unless its caller says it is a protective path's own
    s.confirm_terminal(t.stop_broker_id)
    assert len(asked) == 5 and all(a == ("get", False) for a in asked)
    asked.clear()
    s.read_id(t.stop_broker_id, priority=True)
    s.confirm_terminal(t.stop_broker_id, priority=True)
    assert len(asked) == 5 and all(a == ("get", True) for a in asked)
    asked.clear()
    s._open.pop(t.stop_broker_id, None)
    s._done.pop(t.stop_broker_id, None)
    s.view(t.stop_broker_id)  # an order that left the open-orders list: a routine lookup
    s.view(t.stop_broker_id)  # ... made once: what it read is this poll's view of the order
    assert asked == [("get", False)]
    s.snapshot([])  # the next poll's list, without the order
    s.view(t.stop_broker_id, priority=True)  # a priority lookup when it is the trade's stop or sell protect() follows
    assert asked == [("get", False), ("get", True)]
    asked.clear()
    entry, stop = r.outbox.legs[t.entry_cid], r.outbox.legs[t.stop_cid]
    assert (entry.kind, stop.kind) == ("entry", "protect")
    s.resolver.resolve(entry)
    s.read(entry)
    assert asked == [("get_by_client_id", False)] * 2
    asked.clear()
    s.resolver.resolve(stop)  # a stop or a sell whose send was not answered is looked up as its send was made
    s.read(stop)
    assert asked == [("get_by_client_id", True)] * 2


def test_pbud_an_arming_sizes_the_floor_from_its_max_positions_and_never_shrinks_it_under_open_trades(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.b.budget = RateBudget(monotonic=lambda: r.clock().timestamp())  # type: ignore[attr-defined]
    assert r.b.budget.floor == PROTECTIVE_PER_MIN  # type: ignore[attr-defined]
    r.arm(max_positions=1)
    assert r.b.budget.floor == protective_floor(1) == 10  # type: ignore[attr-defined]
    r.clock.sleep(1)
    r.arm(max_positions=2)
    assert r.b.budget.floor == 18  # type: ignore[attr-defined]
    r.entered()
    r.clock.sleep(1)
    r.arm(max_positions=1)
    assert r.b.budget.floor == 18  # type: ignore[attr-defined]  # a trade is open: not made smaller
    r.clock.sleep(1)
    r.arm(max_positions=4)
    assert r.b.budget.floor == PROTECTIVE_PER_MIN  # type: ignore[attr-defined]


# ---- a stop is never cancelled unless the calls to sell or to rest it again are already held ----------------------
def _tight(
    tmp_path: Path, pending: int, spent: int = 0, *, drained: bool = True
) -> tuple[Rig, Trade, RateBudget, list[tuple[str, str]]]:
    """One open trade of 10 with its stop resting; a cancel lands at the broker only at the `pending`-th look after
    it was asked (a read of the order that reaches the broker, or a later poll); limit sells are refused. The budget is as tight as routine traffic can make
    it: the routine window used up, routine lookups down to the floor of one position, and `spent` more protective
    calls gone to other work."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.oms.deadline = None
    r.b.slow_cancel = True
    r.b.refuse_stop_types.add("limit")  # only the limit sell is refused: stops still rest
    raw_get, seen = r.b.get, [0]

    def tick() -> None:
        if r.b.pending_cancel:
            seen[0] += 1
            if seen[0] >= pending:
                r.b.settle()
                seen[0] = 0

    def get(broker_order_id: str, *, priority: bool = False) -> Any:
        tick()
        return raw_get(broker_order_id, priority=priority)

    _TICK[id(r)] = tick

    r.b.get = get  # type: ignore[method-assign]
    _RAW[id(r)] = (r.b.positions, r.b.open_orders)
    bud, log = _metered(r)
    bud.set_floor(protective_floor(1))
    for _ in range(ROUTINE_PER_MIN):
        bud.take("routine")
    while drained:
        try:
            bud.take("lookup")
        except BudgetExhausted:
            break
    assert bud.used("protect") == (PROTECTIVE_PER_MIN - protective_floor(1) if drained else 0)
    for _ in range(spent):
        bud.take("protect")
    return r, t, bud, log


_TICK: dict[int, Callable[[], None]] = {}


def _protected(r: Rig, t: Trade) -> int:
    """Lots of the trade under a resting stop at the broker."""
    return sum(x.qty - x.filled for x in r.b.resting_stops(t.symbol))


def _waited_only_for_cancels_it_asked(r: Rig, t: Trade) -> bool:
    """Every time an exit stopped to wait for its stop's cancel, that cancel had been asked: an exit that cannot hold
    its calls stops before it reads or cancels anything, and no last guard has to refuse its cancel."""
    waits = [n[2] for n in t.notes if n[1] == "EXIT_DEFERRED_STOP_UNCONFIRMED"]
    return all(sid in r.oms.s.cancel_asks for sid in waits)


def _poll(r: Rig, t: Trade, *, exit_qty: int | None) -> None:
    """One later poll, a second on: the exit asked again (when `exit_qty`), then the poll's own protect."""
    r.clock.sleep(1.0)
    _TICK[id(r)]()
    positions, open_orders = _RAW[id(r)]
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)  # as the poll does: an order still in the list is answered from it
    if exit_qty is not None:
        r.oms.exit(t, exit_qty, None, "TARGET", pos, oo)
    if t.state == "open":
        r.oms.protect(t, pos, oo)


def test_pbud_a_close_holds_its_tail_before_the_cancel_and_gives_back_what_it_did_not_use(tmp_path: Path) -> None:
    r, t, bud, log = _tight(tmp_path, 1)
    used, refused = bud.used("protect"), bud.refused
    assert _close(r, t, "exit") is False
    assert [n[1] for n in t.notes][-2:] == ["EXIT_REFUSED_BY_BROKER", "PROTECTED"]
    assert log == [
        ("position", "protect"),  # the lots are still there
        ("get", "priority"),  # the stop, read back before its cancel
        ("cancel", "cancel"),  # held
        ("get", "refused"),  # the windows have none for its confirmation ...
        ("get", "refused"),
        ("get", "priority"),  # held: ... so the one held for it, at the third look (LO-4)
        ("position", "protect"),  # held: one fresh read before the sell
        ("place", "sell"),  # held; refused by the broker
        ("get_by_client_id", "priority"),  # the refused sell looked up once by its id
        ("place", "stop"),  # held: the stop rested again
    ]
    # the pre-read and three read-backs were counted as they were made; the four held calls when they were held
    assert bud.used("protect") == used + 8 and bud.held(t.trade_id) == 0 and bud.refused == refused + 2
    assert t.held == 10 and _protected(r, t) == 10


@pytest.mark.parametrize(
    ("pending", "spent"), [(1, 0), (4, 0), (4, 1), (3, 2), (2, 3), (1, 3), (5, 0), (6, 1), (9, 0), (9, 3)]
)
@pytest.mark.parametrize("retried", [True, False])
def test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again(
    tmp_path: Path, pending: int, spent: int, retried: bool
) -> None:
    """However slowly the broker confirms the cancel and however little is left in the windows, the lots end under
    a stop again (the sell is refused here), and no send is ever refused for want of a call."""
    r, t, bud, log = _tight(tmp_path, pending, spent)
    assert _close(r, t, "exit") is False
    cancelled = ("cancel", "cancel") in log
    assert not cancelled or bud.held(t.trade_id) >= 1 or _protected(r, t) == 10
    for _ in range(20):  # 20 s of polls: past the 15 s the stop is held back for the exit
        if not r.b.pending_cancel and _protected(r, t) == 10:
            break
        assert bud.held(t.trade_id) >= 1  # bare, or about to be: the stop's call is held all the while
        _poll(r, t, exit_qty=10 if retried else None)
    notes = [n[1] for n in t.notes]
    assert t.held == 10 and _protected(r, t) == 10 and not r.b.pending_cancel, notes
    assert "STOP_RATE_LIMITED" not in notes and ("place", "refused") not in log
    assert _waited_only_for_cancels_it_asked(r, t)


@pytest.mark.parametrize(("spent", "sold"), [(4, True), (6, True), (7, False), (10, False)])
def test_pbud_a_partial_exit_whose_sell_is_refused_ends_with_every_lot_under_a_stop(
    tmp_path: Path, spent: int, sold: bool
) -> None:
    """A partial holds nine calls before its stop's cancel: the close's six (the stop's read and the read that shows
    the cancel landed among them, LO-4), and the three that put the whole
    position back under one stop when the sell is refused (the remainder's stop cancelled, read, and rested again
    at full size). With room for them the exit goes on; without, the stop is not cancelled for a sell at all."""
    r, t, bud, log = _tight(tmp_path, 2, drained=False)
    for _ in range(spent):
        bud.take("protect")
    positions, open_orders = _RAW[id(r)]
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    assert r.oms.exit(t, 4, None, "TARGET", pos, oo) is False
    notes = [n[1] for n in t.notes]
    assert ("EXIT_REFUSED_BY_BROKER" in notes) is sold and "STOP_RATE_LIMITED" not in notes
    assert (("place", "sell") in log) is sold
    # every lot is under a stop, or the trade holds what puts it back: the read and the stop when the remainder's
    # stop is already being cancelled, and that cancel too when it is not
    assert _protected(r, t) == 10 or bud.held(t.trade_id) >= (2 if r.b.pending_cancel else 3)
    if sold:
        assert _protected(r, t) >= 6 and ("place", "stop") in log  # the remainder's stop rested before the sell
    for _ in range(20):
        if _protected(r, t) == 10 and not r.b.pending_cancel:
            break
        assert bud.held(t.trade_id) >= 1
        _poll(r, t, exit_qty=None)
    assert t.held == 10 and _protected(r, t) == 10 and not r.b.pending_cancel, [n[1] for n in t.notes]
    assert ("place", "refused") not in log and "STOP_RATE_LIMITED" not in [n[1] for n in t.notes]


def test_pbud_a_stop_of_the_wrong_size_is_kept_when_its_cancel_and_the_new_stop_cannot_be_held(
    tmp_path: Path,
) -> None:
    r, t, bud, log = _tight(tmp_path, 1)
    while bud.room(1):
        bud.take("protect")
    positions, open_orders = _RAW[id(r)]
    pos = {p.symbol: dataclasses.replace(p, qty=6, qty_available=0) for p in positions()}  # four lots sold by hand
    n = len(log)
    r.oms.protect(t, pos, open_orders())
    r.oms.protect(t, pos, open_orders())
    assert [x[1] for x in t.notes].count("STOP_RESIZE_DEFERRED_BUDGET") == 1  # noted once, not every poll
    assert log[n:] == [] and _protected(r, t) == 10 and bud.held(t.trade_id) == 0
    r.clock.sleep(61)  # the windows have moved on
    r.oms.protect(t, pos, open_orders())
    assert log[n:] == [("cancel", "cancel"), ("get", "priority"), ("place", "stop")]
    assert _protected(r, t) == 6 and bud.held(t.trade_id) == 0  # the stop rests at the new size: nothing is held


# ---- entry traffic is routine traffic -----------------------------------------------------------------------------
@pytest.mark.parametrize(("floor_for", "borrowed"), [(4, 0), (2, 2)])
def test_pbud_entries_that_run_out_of_time_leave_the_next_exit_its_room(
    tmp_path: Path, floor_for: int, borrowed: int
) -> None:
    """Three entries reach their TTL in one minute with the routine window full: their cancels and the twelve reads
    of their confirmations are routine traffic, so they take nothing below the floor and the exit goes out."""
    r = Rig(tmp_path)
    r.arm()
    _, held = r.entered(symbol=SYMS[0])
    waiting = [r.entered(symbol=s, fill=False, ttl=30)[1] for s in SYMS[1:4]]
    r.oms.deadline = None
    r.fill_sells_when_sleeping(SYMS[0])
    _RAW[id(r)] = (r.b.positions, r.b.open_orders)
    bud, log = _metered(r)
    bud.set_floor(protective_floor(floor_for))
    for _ in range(ROUTINE_PER_MIN):
        bud.take("routine")
    r.clock.sleep(31)  # the routine window is still full: 31 s on
    r.b.slow_cancel = True  # no cancel is confirmed: every confirmation is read to its last try
    for t in waiting:
        r.oms._sync_entry(t)
    kinds = {x for x in log}
    assert kinds <= {("cancel", "entry_cancel"), ("cancel", "refused"), ("get", "lookup"), ("get", "refused")}
    assert bud.used("protect") == borrowed == PROTECTIVE_PER_MIN - protective_floor(floor_for)
    r.b.settle()
    r.b.slow_cancel = False
    assert _close(r, held, "exit") is True and held.state == "closed"
    assert ("place", "sell") in log and held.notes[-1][1] == "CLOSED"


def test_pbud_an_engine_s_cancel_of_its_entry_is_routine_traffic_and_a_kill_s_is_protective(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered(fill=False)
    _RAW[id(r)] = (r.b.positions, r.b.open_orders)
    bud, log = _metered(r)
    for _ in range(ROUTINE_PER_MIN):
        bud.take("routine")
    n = len(log)
    res = r.submit(r.intent(kind="cancel", target=doc["intent_id"]))
    assert res.codes == ["CANCEL_NOT_SENT"]  # the routine window is full and the floor is the whole window
    assert ("cancel", "refused") in log[n:] and bud.used("protect") == 0
    pos, oo = {p.symbol: p for p in _RAW[id(r)][0]()}, _RAW[id(r)][1]()
    r.oms.flatten(t, "KILL_3", pos, oo)  # a flatten of a trade still entering cancels its entry: protective
    assert ("cancel", "cancel") in log and ("get", "priority") in log and t.state == "aborted"


def test_pbud_protect_reads_a_stop_that_left_the_open_orders_and_rests_it_again_with_the_routine_window_full(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    _RAW[id(r)] = (r.b.positions, r.b.open_orders)
    bud, log = _metered(r)
    assert bud.floor == PROTECTIVE_PER_MIN  # the floor is the whole window: a routine lookup borrows nothing
    for _ in range(ROUTINE_PER_MIN):
        bud.take("routine")
    stop = r.b.orders[t.stop_broker_id]
    r.b._cancel_now(stop)  # the broker ended the stop: it is no longer in the open-orders list
    positions, open_orders = _RAW[id(r)]
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)
    assert _protected(r, t) == 0
    r.oms.protect(t, pos, oo)
    assert log == [("get", "priority"), ("place", "stop")] and _protected(r, t) == 10
    assert [x[1] for x in t.notes][-2:] == ["PROTECT_MISSING", "PROTECTED"]
    # a sell leg that left the list is read the same way when its fills are booked
    log.clear()
    r.oms.s._done.clear()
    t.exit_cids.append(t.stop_cid)
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    r.oms.s.snapshot(_RAW[id(r)][1]())
    r.oms._book_sell_legs(t)
    assert log[0] == ("get", "priority")


# ---- the calls a trade holds (RateBudget.reserve) -------------------------------------------------------------------
def _budget(protective: int = 10, routine: int = 2) -> tuple[RateBudget, list[float]]:
    now = [1000.0]
    return RateBudget(routine=routine, protective=protective, monotonic=lambda: now[0]), now


def _refused(bud: RateBudget, pool: Pool) -> bool:
    try:
        bud.take(pool)
    except BudgetExhausted:
        return True
    return False


def test_pbud_a_reserve_is_all_or_nothing_is_debited_at_once_and_tops_up_to_the_number_asked() -> None:
    assert (TAIL_CALLS, PARTIAL_CALLS, RESIZE_CALLS) == (3, 3, 3)
    assert HELD_KEEP == {"protect": 2, "cancel": 2, "sell": 1, "stop": 0}
    bud, _ = _budget()
    assert bud.held("A") == 0 and bud.reserve("A", 0) and bud.held("A") == 0 and bud.used("protect") == 0
    assert bud.reserve("A", 4) and bud.held("A") == 4
    assert (bud.used("protect"), bud.used("routine")) == (4, 0)  # debited when held, the protective window first
    assert bud.reserve("A", 4) and bud.reserve("A", 3) and bud.held("A") == 4 and bud.used("protect") == 4
    assert bud.reserve("A", 6) and bud.held("A") == 6 and bud.used("protect") == 6  # topped up by the two missing
    assert bud.reserve("B", 6) and bud.held("B") == 6
    assert (bud.used("protect"), bud.used("routine")) == (10, 2)  # ... and then the routine window's spare calls
    assert not bud.reserve("C", 1) and bud.held("C") == 0 and bud.refused == 0
    bud.release("B")
    assert bud.held("B") == 0 and (bud.used("protect"), bud.used("routine")) == (6, 0)  # given back to both
    assert not bud.reserve("C", 7) and bud.held("C") == 0 and bud.used("protect") == 6  # one short: none is held
    assert bud.reserve("C", 6) and not bud.room(1)
    assert not bud.reserve("A", 7) and bud.held("A") == 6  # a failed top-up leaves what was held
    bud.release("nobody")
    assert bud.held("A") == 6 and bud.held("C") == 6


def test_pbud_only_the_trade_s_own_calls_use_what_it_holds_and_each_kind_leaves_what_comes_after_it() -> None:
    bud, _ = _budget(protective=4, routine=0)
    assert bud.reserve("A", 4) and not bud.room(1)
    assert _refused(bud, "protect") and _refused(bud, "stop") and bud.held("A") == 4  # nobody is spending
    with bud.spending("B", 1):
        assert _refused(bud, "stop") and _refused(bud, "priority") and bud.held("A") == 4  # another trade's calls
    with bud.spending("A", 1):
        for pool in ("routine", "lookup", "entry_cancel"):
            assert _refused(bud, pool)  # never routine traffic
        assert bud.held("A") == 4
        bud.take("protect")
        bud.take("cancel")
        # a read and a cancel leave two: the sell's call and the stop's, or the read that learns a cancel landed
        # and the stop's. A cancel asked again never takes them.
        assert bud.held("A") == 2 and _refused(bud, "protect") and _refused(bud, "cancel")
        bud.take("sell")
        assert bud.held("A") == 1 and _refused(bud, "sell")  # ... and the sell leaves the stop's
        bud.take("stop")
        assert bud.held("A") == 0 and _refused(bud, "stop")
    assert bud.used("protect") == 4  # counted once, when they were held
    bud2, _ = _budget(protective=4, routine=0)
    assert bud2.reserve("A", 2)
    with bud2.spending("A", 1):
        bud2.take("sell")  # the sell takes its own
        assert bud2.held("A") == 1
        bud2.take("sell")  # ... and no more: this one is counted in the window
        assert bud2.held("A") == 1 and bud2.used("protect") == 3
    with bud2.spending("A", 1), bud2.spending("B", 1):
        pass
    with bud2.spending("A", 1):
        with bud2.spending("B", 1):
            bud2.take("stop")  # B holds nothing: counted in the window
        assert bud2.held("A") == 1 and bud2.used("protect") == 4
        bud2.take("stop")  # back in A's own
        assert bud2.held("A") == 0
    assert _refused(bud2, "stop")


def test_pbud_a_read_back_uses_the_windows_first_and_a_held_call_only_above_what_its_path_keeps() -> None:
    bud, _ = _budget(protective=8, routine=0)
    assert bud.reserve("A", 5)
    with bud.spending("A"):  # a close: its read-backs keep the tail of three
        bud.take("priority")
        assert bud.held("A") == 5 and bud.used("protect") == 6  # the window had one above the send reserve
        bud.take("priority")
        bud.take("priority")
        assert bud.held("A") == 3 and bud.used("protect") == 6 and _refused(bud, "priority")
        with bud.spending("A", 1):  # the stop's upkeep: one is kept, for the stop
            bud.take("priority")
            bud.take("priority")
            assert bud.held("A") == 1 and _refused(bud, "priority")
        assert bud.reserve("A", 4) is False and bud.held("A") == 1  # two are free, three are missing
    bud2, _ = _budget(protective=8, routine=0)
    assert bud2.reserve("A", 5)
    with bud2.spending("A", 1):
        bud2.take("priority")  # the window's one
        with bud2.polling():  # a cancel's confirmation: the windows only, however much is held
            assert _refused(bud2, "priority") and bud2.held("A") == 5
            bud2.take("cancel")  # the trade's sends and cancels are not held back by it
            assert bud2.held("A") == 4
        bud2.take("priority")
        assert bud2.held("A") == 3  # outside the polling: as before
    with bud2.polling():
        assert _refused(bud2, "priority")  # no trade is spending: nothing changes
    with bud2.spending("A"):
        assert _refused(bud2, "priority") and bud2.held("A") == 3  # the default keeps the tail


def test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used() -> None:
    bud, now = _budget(protective=4, routine=1)
    assert bud.reserve("A", 5) and bud.held("A") == 5  # four from the protective window, one borrowed
    assert (bud.used("protect"), bud.used("routine")) == (4, 1) and not bud.room(1)
    now[0] += 3600.0  # an hour on, nothing has lapsed: the room is still the trade's, and nobody else's
    assert bud.held("A") == 5 and (bud.used("protect"), bud.used("routine")) == (4, 1)
    assert _refused(bud, "protect") and _refused(bud, "routine") and not bud.reserve("B", 1)
    with bud.spending("A", 1):
        bud.take("stop")  # used now: a call made at this moment, in the window it was held in
    assert bud.held("A") == 4 and bud.used("protect") == 4
    bud.release("A")  # the four never made are free at once; the one made stays counted for its minute
    assert bud.held("A") == 0 and (bud.used("protect"), bud.used("routine")) == (1, 0)
    now[0] += 59.9
    assert bud.used("protect") == 1 and bud.reserve("B", 3) and not bud.reserve("C", 2)
    now[0] += 0.1
    assert bud.used("protect") == 3 and bud.reserve("C", 2)  # the call made a minute ago has left the window
    bud.release("A")  # nothing held: nothing changes
    assert (bud.held("B"), bud.held("C"), bud.used("protect"), bud.used("routine")) == (3, 2, 4, 1)
    with bud.spending("C", 0):
        bud.take("stop")
        bud.take("stop")  # its last held call: the key holds nothing after it
        assert bud.held("C") == 0 and _refused(bud, "stop")
    bud.release("B")
    bud.release("C")
    assert (bud.used("protect"), bud.used("routine")) == (1, 1)  # C's two calls, one in each window it held in


def test_pbud_an_entry_s_cancel_is_routine_traffic_that_a_cool_down_does_not_hold_back() -> None:
    bud, _ = _budget(protective=6, routine=1)
    bud.set_floor(4)
    bud.take("entry_cancel")
    assert (bud.used("routine"), bud.used("protect")) == (1, 0)  # the routine window first
    bud.take("entry_cancel")
    bud.take("entry_cancel")
    assert bud.used("protect") == 2 and _refused(bud, "entry_cancel")  # above the floor only
    bud.set_floor(0)
    bud.take("entry_cancel")
    bud.take("entry_cancel")
    assert bud.used("protect") == 4 and _refused(bud, "entry_cancel")  # never the send reserve
    bud.cool_down(30)
    bud.set_floor(6)
    bud3, _ = _budget(protective=6, routine=1)
    bud3.cool_down(30)
    assert _refused(bud3, "routine") and _refused(bud3, "lookup")
    bud3.take("entry_cancel")  # a cancel only takes an order away: it goes out in a cool-down
    for pool in ("cancel", "sell", "stop", "protect"):
        bud3.take(pool)  # the protective kinds are counted as one
    assert (bud3.used("routine"), bud3.used("protect")) == (1, 4)


def _saturate(bud: RateBudget) -> None:
    """Other traffic takes every call the windows have left: routine, lookups and other trades' protective calls."""
    for pool in ("routine", "lookup", "protect"):
        while not _refused(bud, pool):
            pass
    bud.refused = 0


def _under_a_stop(r: Rig, t: Trade) -> int:
    """Lots of the trade under a stop that rests and is not being cancelled."""
    return sum(x.qty - x.filled for x in r.b.resting_stops(t.symbol) if x.id not in r.b.pending_cancel)


@pytest.mark.parametrize("pending", [1, *range(2, 131, 2), 75])  # the whole range, not a chosen few
@pytest.mark.parametrize("retried", [True, False])
def test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls(
    tmp_path: Path, pending: int, retried: bool
) -> None:
    """The invariant, with no time limit: lots that are not flat are all under a resting stop, or the trade holds
    the calls that put them back under one (the stop itself while none rests; the read and the stop while a
    remainder's stop is being cancelled; that cancel too while it still rests). Here every cancel takes `pending`
    polls (a second each) to land, every window is full at every poll, the exit is a partial of 4 in 10 and its
    sell is refused."""
    r, t, bud, log = _tight(tmp_path, 10**9, drained=False)
    metered, unasked, unheld = r.b.cancel, [], []

    def cancel(broker_order_id: str, **kw: Any) -> Any:
        was = broker_order_id in r.oms.s.cancel_asked
        if not was and bud.held(t.trade_id) < 3:
            unheld.append(broker_order_id)  # a first cancel without its own call, the read and the stop held
        try:
            return metered(broker_order_id, **kw)
        except RateLimited:
            if not was:
                unasked.append(broker_order_id)  # refused for a stop whose cancel was not asked before
            raise

    r.b.cancel = cancel  # type: ignore[method-assign]
    positions, open_orders = _RAW[id(r)]
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    assert r.oms.exit(t, 4, None, "TARGET", pos, oo) is False
    assert bud.held(t.trade_id) == 7 and r.b.pending_cancel  # the stop's cancel is asked with what follows it held
    since, asking = 0, 3 * pending + 60
    for n in range(1, asking + pending + 20):  # the engine asks again at every poll, then leaves it be
        _saturate(bud)
        if r.b.pending_cancel:
            since += 1
            if since >= pending:
                r.b.settle()
                since = 0
        _poll(r, t, exit_qty=4 if retried and n < asking else None)
        # a cancel asked again may be refused here (it never takes the two held calls); a stop's first cancel never
        # is: it is asked only with its own call, the read and the stop held
        assert unasked == [] and unheld == [], (n, unasked, unheld)
        assert _waited_only_for_cancels_it_asked(r, t), n
        held, covered, going = bud.held(t.trade_id), _under_a_stop(r, t), bool(r.b.pending_cancel)
        assert t.held == 10
        # no stop and no cancel in flight: the stop's own call. A cancel in flight: the read that learns it landed
        # and the stop. A remainder's stop resting with nothing asked: cancel, read and stop.
        assert covered == 10 or held >= (2 if going else 1 if covered == 0 else 3), (n, covered, held, going)
    notes = [x[1] for x in t.notes]
    assert "STOP_RESIZE_DEFERRED_BUDGET" not in notes and "STOP_RATE_LIMITED" not in notes, notes
    assert "PROTECT_MISSING" not in notes, notes  # its stops ended because this gateway cancelled them
    assert ("place", "refused") not in log
    # the stop rests again for every lot, and everything the trade held went back to the windows
    assert _under_a_stop(r, t) == 10 and not r.b.pending_cancel and bud.held(t.trade_id) == 0, notes


def test_pbud_three_partials_at_once_with_cancels_landing_forty_seconds_apart_keep_the_read_and_the_stop_held(
    tmp_path: Path,
) -> None:
    """Three trades, each a partial of 4 in 10 asked again at every poll, every window full at every poll, and the
    three stops' cancels landing 40, 80 and 120 polls after they were asked. While a trade's cancel is in flight it
    holds two calls, the read that learns the cancel landed and the stop; a cancel asked again never takes them.
    So no trade is ever found with its stop gone at the broker and no call to read that or to rest it again."""
    r = Rig(tmp_path)
    r.arm()
    trades = [r.entered(symbol=s)[1] for s in ("ABC", "DEF", "GHI")]
    r.oms.deadline = None
    r.b.slow_cancel = True
    r.b.refuse_stop_types.add("limit")
    positions, open_orders = r.b.positions, r.b.open_orders
    bud, _ = _metered(r)
    asked: dict[str, int] = {}

    def land(n: int) -> None:
        for oid in sorted(r.b.pending_cancel):
            asked.setdefault(oid, n)
            if n - asked[oid] >= 40 * (1 + sorted(asked).index(oid) % 3):
                rest = r.b.pending_cancel - {oid}
                r.b.pending_cancel = {oid}
                r.b.settle()
                r.b.pending_cancel = rest

    def lots(t: Trade) -> tuple[int, bool]:
        stops = r.b.resting_stops(t.symbol)
        going = any(x.id in r.b.pending_cancel for x in stops)
        return sum(x.qty - x.filled for x in stops if x.id not in r.b.pending_cancel), going

    for n in range(420):
        _saturate(bud)
        land(n)
        r.clock.sleep(1.0)
        pos, oo = {p.symbol: p for p in positions()}, open_orders()
        r.oms.s.snapshot(oo)
        for t in trades:
            if n < 300:
                r.oms.exit(t, 4, None, "TARGET", pos, oo)
            if t.state == "open":
                r.oms.protect(t, pos, oo)
        for t in trades:
            covered, going = lots(t)
            held = bud.held(t.trade_id)
            assert t.held == 10
            assert covered == 10 or held >= (2 if going else 1 if covered == 0 else 3), (n, t.symbol, covered, held)
    assert [lots(t) for t in trades] == [(10, False)] * 3 and [bud.held(t.trade_id) for t in trades] == [0, 0, 0]
    assert not any("PROTECT_GIVEN_UP" in [x[1] for x in t.notes] for t in trades)


def test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it(tmp_path: Path) -> None:
    r, t, bud, _ = _tight(tmp_path, 10**9, drained=False)
    s, sid, real = r.oms.s, t.stop_broker_id, r.b.cancel
    assert s.cancel_asked == set() and bud.reserve(t.trade_id, RESIZE_CALLS)  # a stop goes only with its calls held

    def refuse(exc: Exception) -> None:
        def cancel(broker_order_id: str, *, protective: bool = True) -> None:
            raise exc

        r.b.cancel = cancel  # type: ignore[method-assign]

    refuse(RateLimited("cancel"))  # answered and not taken: nothing is on its way
    assert s.cancel(sid) is False and s.cancel_asked == set()
    r.lease_store.rows["live-main"] = ["execution-2", 7, r.clock() + dt.timedelta(minutes=5)]
    r.b.cancel = real  # type: ignore[method-assign]
    r.gw.lease.acquire()
    assert s.cancel(sid) is False and s.cancel_asked == set() and not r.b.pending_cancel  # not the writer: not sent
    del r.lease_store.rows["live-main"]
    r.gw.lease.acquire()
    refuse(TransportError("HTTP 503"))  # the answer was lost: it may still land
    assert s.cancel(sid) is False and s.cancel_asked == {sid}
    s.cancel_asked.clear()
    r.b.cancel = real  # type: ignore[method-assign]
    assert s.cancel(sid) is True and s.cancel_asked == {sid} and r.b.pending_cancel == {sid}
    assert r.oms._cancel_asked(sid) and not r.oms._cancel_asked("another")


@pytest.mark.parametrize("fills", [True, False])
def test_pbud_what_a_trade_still_holds_goes_back_once_every_lot_is_under_a_stop_it_never_asked_to_cancel(
    tmp_path: Path, fills: bool
) -> None:
    r, t, bud, _ = _tight(tmp_path, 1, drained=False)
    positions, open_orders = _RAW[id(r)]
    if fills:  # a partial that sells: three of the seven calls it held were for a refusal that did not come
        r.b.refuse_stop_types.clear()
        r.fill_sells_when_sleeping("ABC")
        r.oms.exit(t, 4, None, "TARGET", {p.symbol: p for p in positions()}, open_orders())
        assert t.held == 6 and _under_a_stop(r, t) == 6 and bud.held(t.trade_id) == 0
    else:  # an exit that held its calls and stopped before its cancel: the stop was never touched
        assert bud.reserve(t.trade_id, 4)
        _poll(r, t, exit_qty=None)
        assert _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0
    used = bud.used("protect")
    _poll(r, t, exit_qty=None)
    assert bud.used("protect") == used and bud.held(t.trade_id) == 0


def test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost(
    tmp_path: Path,
) -> None:
    r, t, bud, log = _tight(tmp_path, 10**9, drained=False)
    positions, open_orders = _RAW[id(r)]
    assert r.oms.exit(t, 10, None, "TARGET", {p.symbol: p for p in positions()}, open_orders()) is False
    assert bud.held(t.trade_id) == 4 and r.b.pending_cancel  # what follows, and the cancel's read-back (LO-4)
    sid = t.stop_broker_id
    for _ in range(int(CANCEL_OVERDUE_S)):  # three minutes: the broker still shows the stop; nobody asks again
        _saturate(bud)
        _poll(r, t, exit_qty=None)
        assert bud.held(t.trade_id) == 4 and r.oms._cancel_asked(sid)
    r.b.pending_cancel.clear()  # the cancel never reached the broker: the stop simply rests
    r.clock.sleep(61)  # a minute on there is room for one fresh read
    n = len(log)
    _poll(r, t, exit_qty=None)
    assert log[n:] == [("get", "priority")]  # one fresh read of the stop, and no second cancel on a guess
    assert [x[1] for x in t.notes][-1] == "STOP_CANCEL_NOT_LANDED" and not r.oms._cancel_asked(sid)
    assert t.stop_broker_id == sid and _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0


def test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back(
    tmp_path: Path,
) -> None:
    r, t, bud, _ = _tight(tmp_path, 10**9, drained=False)
    positions, open_orders = _RAW[id(r)]
    assert r.oms.exit(t, 10, None, "TARGET", {p.symbol: p for p in positions()}, open_orders()) is False
    sid = t.stop_broker_id
    _poll(r, t, exit_qty=None)  # the wait is counted from this poll
    r.clock.sleep(CANCEL_OVERDUE_S - 2)
    assert r.oms.s.cancel(sid) and r.oms.s.cancel_asks[sid] == 2  # asked again
    _poll(r, t, exit_qty=None)
    r.clock.sleep(CANCEL_OVERDUE_S - 2)
    _poll(r, t, exit_qty=None)
    assert bud.held(t.trade_id) == 4 and r.oms._cancel_asked(sid)  # 179 s after the second ask: still held
    get = r.b.get

    def down(broker_order_id: str, *, priority: bool = False) -> Any:
        raise TransportError("HTTP 503")

    r.b.get = down  # type: ignore[method-assign]
    r.clock.sleep(1)
    _poll(r, t, exit_qty=None)  # overdue now, but the fresh read fails: nothing is decided without it
    assert bud.held(t.trade_id) == 4 and r.oms._cancel_asked(sid)
    r.b.get = get  # type: ignore[method-assign]
    r.b.settle()  # and when the cancel did land after all, the stop goes back with the call still held for it
    r.clock.sleep(61)
    _saturate(bud)
    _poll(r, t, exit_qty=None)
    assert _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0 and "PROTECT_MISSING" not in [x[1] for x in t.notes]


@pytest.mark.parametrize("apart", [40, 90, 200])  # 200: the first lands past CANCEL_OVERDUE_S with no ask in between
def test_pbud_a_cancel_is_not_taken_as_lost_while_the_exit_still_asks_and_its_repeats_are_refused(
    tmp_path: Path, apart: int
) -> None:
    """Three trades at once, each a partial of 4 in 10 asked again at every poll to the end. Every window is full
    at every poll, so after the first ten seconds no repeat of a cancel reaches the broker, and the three cancels land
    `apart`, twice and three times `apart` seconds after they were asked: with 90, the last after 270 s, past
    CANCEL_OVERDUE_S. No trade is ever found with its cancel in flight and fewer than the two calls that read that
    it landed and rest the stop again."""
    r = Rig(tmp_path)
    r.arm()
    trades = [r.entered(symbol=s)[1] for s in ("ABC", "DEF", "GHI")]
    r.oms.deadline = None
    r.b.slow_cancel = True
    r.b.refuse_stop_types.add("limit")
    positions, open_orders = r.b.positions, r.b.open_orders
    bud, log = _metered(r)
    first = {t.stop_broker_id: n for n, t in enumerate(trades)}
    last = 3 * apart + 5
    assert last > CANCEL_OVERDUE_S or apart == 40
    for n in range(last + 1):
        r.clock.sleep(1.0)
        if n:
            _saturate(bud)  # after the second has passed: nothing a minute old comes free before the calls below
        for oid in sorted(r.b.pending_cancel):
            if oid in first and n >= apart * (1 + first[oid]):
                rest = r.b.pending_cancel - {oid}
                r.b.pending_cancel = {oid}
                r.b.settle()
                r.b.pending_cancel = rest
        pos, oo = {p.symbol: p for p in positions()}, open_orders()
        r.oms.s.snapshot(oo)
        seen = len(log)
        for t in trades:
            r.oms.exit(t, 4, None, "TARGET", pos, oo)
            if t.state == "open":
                r.oms.protect(t, pos, oo)
        if n == 0:
            assert log.count(("cancel", "cancel")) == 3 and len(r.b.pending_cancel) == 3  # each asked once
        for t in trades:
            sid = t.stop_broker_id
            if sid in first and sid in r.b.pending_cancel:
                # the first repeats go out on calls the trade holds above its two; from then on none reaches the
                # broker but in the second in which another trade's stop rests again and gives its calls back
                assert ("cancel", "cancel") not in log[seen:] or n < 10 or ("place", "stop") in log[seen:], n
                assert r.oms._cancel_asked(sid) and bud.held(t.trade_id) >= 2, (n, t.symbol, bud.held(t.trade_id))
            assert t.held == 10
    assert not any(oid in r.b.pending_cancel for oid in first)  # the three landed
    assert not any("STOP_CANCEL_NOT_LANDED" in [x[1] for x in t.notes] for t in trades)


def test_pbud_three_trades_whose_cancels_never_land_give_their_held_calls_back(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    trades = [r.entered(symbol=s)[1] for s in ("ABC", "DEF", "GHI")]
    r.oms.deadline = None
    r.b.slow_cancel = True
    r.b.refuse_stop_types.add("limit")
    positions, open_orders = r.b.positions, r.b.open_orders
    bud, _ = _metered(r)
    for t in trades:
        assert r.oms.exit(t, 10, None, "TARGET", {p.symbol: p for p in positions()}, open_orders()) is False
    assert [bud.held(t.trade_id) for t in trades] == [4, 4, 4] and len(r.b.pending_cancel) == 3
    r.b.pending_cancel.clear()  # none of the three cancels reached the broker

    def poll() -> None:
        r.clock.sleep(1.0)
        pos, oo = {p.symbol: p for p in positions()}, open_orders()
        r.oms.s.snapshot(oo)
        for t in trades:
            r.oms.protect(t, pos, oo)

    poll()
    r.clock.sleep(CANCEL_OVERDUE_S - 2)
    poll()
    assert [bud.held(t.trade_id) for t in trades] == [4, 4, 4]  # twelve calls no other traffic can use
    poll()
    assert [bud.held(t.trade_id) for t in trades] == [0, 0, 0] and r.oms.s.cancel_asked == set()
    assert all(_under_a_stop(r, t) == 10 for t in trades)
    r.clock.sleep(61)
    r.gw.poll()
    assert r.gw.view_fresh()


def test_pbud_a_partial_goes_on_only_while_the_trade_holds_all_that_follows_and_else_the_whole_stop_goes_back(
    tmp_path: Path,
) -> None:
    r, t, bud, log = _tight(tmp_path, 10**9, drained=False)
    positions, open_orders = _RAW[id(r)]
    assert r.oms.exit(t, 4, None, "TARGET", {p.symbol: p for p in positions()}, open_orders()) is False
    assert bud.held(t.trade_id) == 7
    _saturate(bud)
    _poll(r, t, exit_qty=4)  # asked again with the windows full: its reads and the cancel sent again use held calls
    assert bud.held(t.trade_id) == 4 and r.b.pending_cancel
    r.b.settle()
    r.clock.sleep(61)  # a minute on the windows are empty; what the trade holds is still held
    while bud.room(4):
        bud.take("protect")  # other traffic leaves three calls: enough for this poll's reads, not for the top-up
    n = len(log)
    _poll(r, t, exit_qty=4)
    # the cancel has landed, and the remainder's stop, the sell and the three calls after a refusal are not all held
    assert log[n:] == [
        ("position", "protect"),
        ("get", "priority"),  # the stop: its cancel has landed
        ("position", "protect"),  # the fresh read; then no remainder's stop and no sell
        ("place", "stop"),  # the whole stop again, with the call held for it
        ("get", "priority"),  # and read once by the poll's own protect
    ]
    notes = [x[1] for x in t.notes]
    assert notes[-2:] == ["EXIT_DEFERRED_BUDGET", "PROTECTED"] and t.state == "open"
    assert _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0


# ---- re-review: no stop is cancelled without the calls that rest it again -------------------------------------------
def _few_left(tmp_path: Path, free: int) -> tuple[Rig, Trade, RateBudget, list[tuple[str, str]]]:
    """One open trade of 10 with its stop resting, and the windows used up but for `free` protective calls."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.oms.deadline = None
    _RAW[id(r)] = (r.b.positions, r.b.open_orders)
    _TICK[id(r)] = lambda: None
    bud, log = _metered(r)
    bud.set_floor(protective_floor(1))
    for pool in ("routine", "lookup"):
        while not _refused(bud, pool):
            pass
    while bud.room(free + 1, protective=True):
        bud.take("protect")
    bud.refused = 0
    assert bud.room(free, protective=True) and not bud.room(free + 1, protective=True)
    return r, t, bud, log


@pytest.mark.parametrize("free", [0, 2, 3, 5, 6, 7])
def test_pbud_a_stop_is_moved_only_with_its_cancel_the_read_and_the_new_stop_held(tmp_path: Path, free: int) -> None:
    """The engine raises the stop with `free` protective calls left in the minute and every window full from then
    on. The stop is touched only when the whole move fits (seven calls, as for an exit: the reads before the cancel
    and its confirmation too), and its cancel is sent with the cancel, the read and the new stop held. With less
    room the stop rests on at its old price, nothing stays held, and at no poll is a lot without its stop; with
    seven the stop is moved at once."""
    r, t, bud, log = _few_left(tmp_path, free)
    positions, open_orders = _RAW[id(r)]
    old, held_at_cancel, raw = t.stop_price, [], r.b.cancel

    def cancel(*a: Any, **k: Any) -> Any:
        held_at_cancel.append(bud.held(t.trade_id))
        return raw(*a, **k)

    r.b.cancel = cancel  # type: ignore[method-assign]
    n = len(log)
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert held_at_cancel == ([RESIZE_CALLS] if free >= EXIT_CALLS else []), (free, held_at_cancel)
    assert (code == "") is (free >= EXIT_CALLS) and _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0
    if free < EXIT_CALLS:
        assert code == "STOP_MOVE_DEFERRED" and log[n:] == [] and t.notes[-1][1] == "STOP_MOVE_DEFERRED_BUDGET"
        assert [x.stop for x in r.b.resting_stops("ABC")] == [old]
    for k in range(70):
        _saturate(bud)
        _poll(r, t, exit_qty=None)
        assert t.held == 10 and _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0, (k, code)
    assert len(held_at_cancel) == (free >= EXIT_CALLS)
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50") if free >= EXIT_CALLS else old]


def _deferred_move(tmp_path: Path) -> tuple[Rig, Trade, RateBudget, list[tuple[str, str]], Decimal, list[int]]:
    """A stop raised by 0.50 with six protective calls left: held back for the budget. Returns the old price and
    the list that counts the cancels sent from here on."""
    r, t, bud, log = _few_left(tmp_path, 6)
    positions, open_orders = _RAW[id(r)]
    old, cancels, raw = t.stop_price, [], r.b.cancel

    def cancel(*a: Any, **k: Any) -> Any:
        cancels.append(bud.held(t.trade_id))
        return raw(*a, **k)

    r.b.cancel = cancel  # type: ignore[method-assign]
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and t.stop_deferred == old + Decimal("0.50") and t.stop_price == old
    return r, t, bud, log, old, cancels


def _sync(r: Rig, t: Trade, wait: float = 1.0) -> None:
    """One later poll of the trade, as the gateway makes it."""
    r.clock.sleep(wait)
    positions, open_orders = _RAW[id(r)]
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)
    r.oms.sync(t, pos, oo)


def test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again(
    tmp_path: Path,
) -> None:
    """`STOP_MOVE_DEFERRED` tells the engine not to post again: the higher level is remembered. While the budget
    has no room for the whole move the stop rests on at its old price, no call is made for it and nothing is held;
    the first poll with room (seven calls) moves it to the remembered level, with its three calls held at the
    cancel."""
    r, t, bud, log, old, cancels = _deferred_move(tmp_path)
    n = len(log)
    for _ in range(2):
        _sync(r, t)
        assert cancels == [] and t.stop_deferred == old + Decimal("0.50") and bud.held(t.trade_id) == 0
        assert [x.stop for x in r.b.resting_stops("ABC")] == [old] and _under_a_stop(r, t) == 10
        assert [x for x in log[n:] if x[0] == "cancel"] == []
    assert [x[1] for x in t.notes].count("STOP_MOVE_DEFERRED_BUDGET") == 1  # noted when asked, not at every poll
    _sync(r, t, wait=61.0)  # the minute has passed: there is room again
    assert cancels == [RESIZE_CALLS]
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")] and _under_a_stop(r, t) == 10
    assert t.stop_price == old + Decimal("0.50") and t.stop_deferred is None and bud.held(t.trade_id) == 0
    _sync(r, t)
    assert cancels == [RESIZE_CALLS]  # once


@pytest.mark.parametrize(("second", "wins"), [("0.75", "0.75"), ("0.25", "0.50")])
def test_pbud_of_two_stop_levels_asked_while_the_move_is_held_back_the_higher_is_the_one_rested(
    tmp_path: Path, second: str, wins: str
) -> None:
    """A second protect arrives while the first is held back for the budget. The stop only goes up: a higher
    level takes the place of the remembered one, a lower one changes nothing, and the poll with room rests the
    stop once, at the higher of the two."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    positions, open_orders = _RAW[id(r)]
    _sync(r, t)
    code = r.oms.move_stop(t, old + Decimal(second), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and t.stop_deferred == old + Decimal(wins) and cancels == []
    _sync(r, t, wait=61.0)
    assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal(wins)]
    assert t.stop_price == old + Decimal(wins) and t.stop_deferred is None


@pytest.mark.parametrize("how", ["exit", "flatten", "stop_filled"])
def test_pbud_a_stop_move_held_back_is_dropped_when_the_trade_is_closed(tmp_path: Path, how: str) -> None:
    """The trade is exited, flattened or stopped out while a move of its stop is held back. A closed trade has no
    level remembered, and no stop is cancelled or rested for it afterwards."""
    r, t, bud, _log, _old, cancels = _deferred_move(tmp_path)
    positions, open_orders = _RAW[id(r)]
    r.clock.sleep(61.0)  # room for everything from here on
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)
    if how == "stop_filled":
        r.b.fill(t.stop_broker_id, "19.00")
    else:
        r.fill_sells_when_sleeping("ABC")
        done = r.oms.flatten(t, "KILL", pos, oo) if how == "flatten" else r.oms.exit(t, 10, None, "TARGET", pos, oo)
        assert done is True
    sent = len(cancels)
    for _ in range(3):
        _sync(r, t)
    assert t.state == "closed" and t.stop_deferred is None and bud.held(t.trade_id) == 0
    assert len(cancels) == sent and not r.b.resting_stops("ABC")


def test_pbud_a_stop_put_back_after_an_exit_that_did_not_fill_rests_at_the_remembered_level_once(
    tmp_path: Path,
) -> None:
    """An exit is asked while a move of the stop is held back, and its sell is left working. When the sell has
    ended unfilled the stop goes back once, at the remembered level, and the move is not made a second time."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    positions, open_orders = _RAW[id(r)]
    r.clock.sleep(61.0)
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)
    r.oms.deadline = r.clock()  # the poll's time is spent: the sell is left working
    assert r.oms.exit(t, 10, None, "TARGET", pos, oo) is False and t.state == "exiting"
    assert t.stop_deferred == old + Decimal("0.50") and not r.b.resting_stops("ABC")
    r.oms.deadline = None
    _sync(r, t)  # the sell is ended unfilled; the stop goes back
    assert t.state == "open" and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]
    assert t.stop_price == old + Decimal("0.50") and t.stop_deferred is None
    sent = len(cancels)
    for _ in range(3):
        _sync(r, t)
    assert len(cancels) == sent and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def test_pbud_a_remembered_stop_move_waits_while_the_trade_is_exiting(tmp_path: Path) -> None:
    """A trade that is exiting with its stop still resting (the exit could not go yet): the stop is not cancelled
    for the remembered move, whatever room there is. Open again, it is moved."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    t.state = "exiting"
    _sync(r, t, wait=61.0)
    assert cancels == [] and [x.stop for x in r.b.resting_stops("ABC")] == [old]
    t.state = "open"
    _sync(r, t)
    assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def test_pbud_a_remembered_stop_move_whose_cancel_is_out_is_not_asked_again_and_rests_when_it_lands(
    tmp_path: Path,
) -> None:
    """The cancel of the old stop is out and not confirmed. No poll cancels it a second time for the remembered
    level; when the cancel lands the stop rests once, at that level."""
    r, t, bud, _log = _few_left(tmp_path, 7)
    positions, open_orders = _RAW[id(r)]
    old, cancels, raw = t.stop_price, [], r.b.cancel

    def cancel(*a: Any, **k: Any) -> Any:
        cancels.append(bud.held(t.trade_id))
        return raw(*a, **k)

    r.b.cancel = cancel  # type: ignore[method-assign]
    r.b.slow_cancel = True
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and t.stop_deferred == old + Decimal("0.50") and cancels == [RESIZE_CALLS]
    for _ in range(3):
        _sync(r, t, wait=61.0)  # room at every poll
        assert cancels == [RESIZE_CALLS] and t.stop_deferred == old + Decimal("0.50")
    r.b.slow_cancel = False
    r.b.settle()
    _sync(r, t, wait=61.0)
    assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]
    assert t.stop_price == old + Decimal("0.50") and t.stop_deferred is None and bud.held(t.trade_id) == 0


def _missing(r: Rig, t: Trade) -> tuple[int, int]:
    """How often the trade's stop was noted, and paged, as missing."""
    return [x[1] for x in t.notes].count("PROTECT_MISSING"), r.pages.count("PROTECT_MISSING")


def test_pbud_a_stop_the_broker_removed_while_its_move_waits_for_the_budget_is_missing(tmp_path: Path) -> None:
    """A move of the stop is held back for the budget: this gateway asked no cancel. The stop then ends at the
    broker. That is a missing stop: noted, counted and paged once, and the stop rests again at the remembered
    higher level."""
    r, t, bud, _log, old, cancels = _deferred_move(tmp_path)
    assert t.stop_move_cancel == ""
    r.b.orders[t.stop_broker_id].status = "canceled"  # the broker's doing
    _sync(r, t, wait=61.0)
    assert _missing(r, t) == (1, 1) and t.rerests == 1 and cancels == []
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")] and _under_a_stop(r, t) == 10
    assert t.stop_price == old + Decimal("0.50") and t.stop_deferred is None and bud.held(t.trade_id) == 0
    for _ in range(3):
        _sync(r, t)
    assert _missing(r, t) == (1, 1) and t.rerests == 1 and cancels == []


def test_pbud_a_stop_the_broker_removed_after_a_move_whose_read_failed_is_missing(tmp_path: Path) -> None:
    """The read of the stop before the move's cancel fails at the broker: no cancel is asked. When the stop then
    ends at the broker it is a missing stop, noted, counted and paged, and rested at the remembered level."""
    r, t, _bud, log = _tight(tmp_path, 10**9, drained=False)
    positions, open_orders = _RAW[id(r)]
    old, raw = t.stop_price, r.b.get

    def get(*a: Any, **k: Any) -> Any:
        raise TransportError("HTTP 503")

    r.b.get = get  # type: ignore[method-assign]
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and ("cancel", "cancel") not in log
    assert t.stop_deferred == old + Decimal("0.50") and t.stop_move_cancel == ""
    r.b.get = raw  # type: ignore[method-assign]
    r.b.orders[t.stop_broker_id].status = "canceled"  # the broker's doing
    _sync(r, t)
    assert _missing(r, t) == (1, 1) and t.rerests == 1 and ("cancel", "cancel") not in log
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def _move_with_its_cancel_out(tmp_path: Path) -> tuple[Rig, Trade, RateBudget, Decimal, str]:
    """A move whose cancel went out and is not confirmed: the level is remembered and the stop marked."""
    r, t, bud, _log = _few_left(tmp_path, 7)
    positions, open_orders = _RAW[id(r)]
    old, stop_id = t.stop_price, t.stop_broker_id
    r.b.slow_cancel = True
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and t.stop_move_cancel == stop_id and stop_id in r.b.pending_cancel
    return r, t, bud, old, stop_id


def _on_disk(r: Rig, t: Trade) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(r.oms.store.path(t.trade_id).read_text())
    return doc


@pytest.mark.parametrize("at_the_180s_poll", [False, True])
def test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends(
    tmp_path: Path, at_the_180s_poll: bool
) -> None:
    """The move's cancel went out and was not confirmed. When the stop ends, it is this gateway's own cancel
    landing: nothing is noted, counted or paged as missing, and the stop rests at the remembered level. The same
    when it lands just after the poll that took the cancel as lost (180 s, the windows full throughout so that it
    is not asked again): the mark is still on the trade then."""
    r, t, bud, old, stop_id = _move_with_its_cancel_out(tmp_path)
    if at_the_180s_poll:
        while "STOP_CANCEL_NOT_LANDED" not in [x[1] for x in t.notes]:
            _saturate(bud)
            _sync(r, t)
        assert stop_id not in r.oms.s.cancel_asked
        assert t.stop_move_cancel == stop_id and t.stop_deferred == old + Decimal("0.50")
    r.b.slow_cancel = False
    r.b.settle()
    _sync(r, t, wait=61.0)
    assert _missing(r, t) == (0, 0) and t.rerests == 0
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]
    assert t.stop_price == old + Decimal("0.50") and t.stop_deferred is None and t.stop_move_cancel == ""


def test_pbud_the_mark_of_a_lost_cancel_goes_when_the_stop_is_read_resting_again(tmp_path: Path) -> None:
    """The move's cancel was taken as lost at 180 s. The poll after it reads the stop still resting with no cancel
    asked: the mark is taken off the trade (and its file). A stop that ends after that is a missing stop."""
    r, t, bud, old, stop_id = _move_with_its_cancel_out(tmp_path)
    while "STOP_CANCEL_NOT_LANDED" not in [x[1] for x in t.notes]:
        _saturate(bud)
        _sync(r, t)
    assert t.stop_move_cancel == stop_id and _on_disk(r, t)["stop_move_cancel"] == stop_id
    _saturate(bud)
    _sync(r, t)
    assert t.stop_move_cancel == "" and _on_disk(r, t)["stop_move_cancel"] == ""
    assert t.stop_deferred == old + Decimal("0.50")  # the level is still wanted
    r.b.pending_cancel.clear()
    r.b.orders[stop_id].status = "canceled"
    _sync(r, t, wait=61.0)
    assert _missing(r, t) == (1, 1) and t.rerests == 1
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def test_pbud_the_mark_set_by_a_remembered_move_is_on_disk_and_holds_through_a_restart(tmp_path: Path) -> None:
    """The cancel is asked by a poll's own retry of a remembered move, and does not land. The mark is in the
    trade's file at once. A new process then sees that cancel land: no missing stop, no rerest, and the stop rests
    at the remembered level."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    r.b.slow_cancel = True
    _sync(r, t, wait=61.0)
    assert len(cancels) == 1 and t.stop_move_cancel == t.stop_broker_id != ""
    assert _on_disk(r, t)["stop_move_cancel"] == t.stop_move_cancel
    r.restart()
    (again,) = r.oms.active()
    r.b.slow_cancel = False
    r.b.settle()
    r.clock.sleep(61.0)
    r.beat()
    r.gw.poll()
    assert _missing(r, again) == (0, 0) and again.rerests == 0
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")] and again.stop_move_cancel == ""


def test_pbud_a_new_process_keeps_the_mark_of_a_cancel_that_is_out_while_the_stop_reads_as_resting(
    tmp_path: Path,
) -> None:
    """A process started while a move's cancel is out did not take that cancel as lost: it keeps the mark through
    polls that read the stop resting (the windows full, so nothing is asked again), and the cancel landing later
    is no missing stop."""
    r, _t, bud, old, stop_id = _move_with_its_cancel_out(tmp_path)
    r.restart()
    assert r.lease.acquire()
    (again,) = r.oms.active()
    for _ in range(3):
        _saturate(bud)
        _sync(r, again)
        assert again.stop_move_cancel == stop_id and stop_id not in r.oms.s.cancel_asked
    r.b.slow_cancel = False
    r.b.settle()
    _sync(r, again, wait=61.0)
    assert _missing(r, again) == (0, 0) and again.rerests == 0
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def test_pbud_with_no_bid_a_remembered_level_is_held_against_the_last_price_known(tmp_path: Path) -> None:
    """No quote now, and the last price this gateway had for the trade is under the remembered level: the stop is
    not cancelled for it and the level is dropped. With no price known at all the move is made."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    r.quotes.q.pop("ABC", None)
    r.oms.marks[t.trade_id] = (Decimal("19.40"), r.clock())
    _sync(r, t, wait=61.0)
    assert cancels == [] and t.stop_deferred is None and [x.stop for x in r.b.resting_stops("ABC")] == [old]
    assert [x[1] for x in t.notes].count("STOP_MOVE_REFUSED") == 1
    r.oms.marks.pop(t.trade_id)
    positions, open_orders = _RAW[id(r)]
    assert r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders()) == ""
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def test_pbud_a_quote_with_no_bid_says_nothing_of_whether_the_market_has_reached_the_level(tmp_path: Path) -> None:
    """The quote has no bid (0 bid, an ask). Its middle is no price: the last price from a quote WITH a bid is
    what the remembered level is held against, and here that is above the level. The move is made."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    r.clock.sleep(61.0)
    assert r.oms._quote(t) is not None and r.oms.marks[t.trade_id][0] == Decimal("20.00")
    r.quotes.set("ABC", "0", "20.01")
    for _ in range(2):  # the second poll finds whatever the first one's read left as the last price
        assert r.oms._quote(t) is not None and r.oms.marks[t.trade_id][0] == Decimal("20.00")
    _sync(r, t, wait=0.0)
    assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]
    assert "STOP_MOVE_REFUSED" not in [x[1] for x in t.notes]


def test_pbud_a_remembered_stop_move_waits_through_an_exit_s_hold_and_is_made_after_it(tmp_path: Path) -> None:
    """An exit could not read its stop and holds it back (15 s). Through the hold the remembered move cancels
    nothing: the stop rests on over every lot and the level is kept. The first poll after the hold moves it."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    positions, open_orders = _RAW[id(r)]
    r.clock.sleep(61.0)
    raw = r.b.get

    def get(*a: Any, **k: Any) -> Any:
        raise TransportError("HTTP 503")

    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)
    r.b.get = get  # type: ignore[method-assign]
    assert r.oms.exit(t, 10, None, "TARGET", pos, oo) is False and t.exit_hold_until != ""
    r.b.get = raw  # type: ignore[method-assign]
    for _ in range(14):
        _sync(r, t)
        assert cancels == [] and _under_a_stop(r, t) == 10 and [x.stop for x in r.b.resting_stops("ABC")] == [old]
        assert t.stop_deferred == old + Decimal("0.50")
    assert "STOP_MOVE_REFUSED" not in [x[1] for x in t.notes]
    _sync(r, t, wait=2.0)  # the hold is over
    assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]
    assert t.stop_deferred is None and _under_a_stop(r, t) == 10


@pytest.mark.parametrize(("bid", "moved"), [("19.40", False), ("19.50", False), ("19.51", True)])
def test_pbud_a_remembered_level_at_or_above_the_bid_is_dropped_without_a_cancel(
    tmp_path: Path, bid: str, moved: bool
) -> None:
    """The market has come down to the remembered level (19.50) by the time there is room. A stop there would be
    refused, so the stop is not cancelled for it: the level is dropped with a STOP_MOVE_REFUSED note and the stop
    rests on at its old price. Just above it, the move is made."""
    r, t, _bud, _log, old, cancels = _deferred_move(tmp_path)
    assert old + Decimal("0.50") == Decimal("19.50")
    r.quotes.set("ABC", bid, "20.01")
    _sync(r, t, wait=61.0)
    notes = [x[1] for x in t.notes]
    if moved:
        assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [Decimal("19.50")]
        assert "STOP_MOVE_REFUSED" not in notes
        return
    assert cancels == [] and [x.stop for x in r.b.resting_stops("ABC")] == [old] and _under_a_stop(r, t) == 10
    assert t.stop_deferred is None and t.stop_price == old and notes.count("STOP_MOVE_REFUSED") == 1
    assert _on_disk(r, t)["stop_deferred"] is None
    for _ in range(3):
        _sync(r, t)
    assert cancels == [] and [x[1] for x in t.notes].count("STOP_MOVE_REFUSED") == 1 and t.rerests == 0


@pytest.mark.parametrize("quote", ["bid_below", "none_and_refused"])
def test_pbud_a_stop_put_back_after_its_cancel_landed_is_not_rested_at_a_level_the_market_has_passed(
    tmp_path: Path, quote: str
) -> None:
    """The move's cancel lands after the market has come down to the remembered level. With the bid known, the
    stop is rested at its old price and the level dropped (STOP_MOVE_REFUSED). With no price known the level is
    tried once; the broker refuses it, the level is dropped and the old price rested in the same poll. Either way
    one stop rests over every lot, nothing is counted towards giving up and nothing is paged."""
    r, t, _bud, old, _stop_id = _move_with_its_cancel_out(tmp_path)
    if quote == "bid_below":
        r.quotes.set("ABC", "19.40", "19.42")
    else:
        r.quotes.q.pop("ABC", None)
        r.oms.marks.pop(t.trade_id, None)

        def too_high(req: Any) -> None:
            if req.side == "sell" and req.stop_price is not None and req.stop_price >= Decimal("19.50"):
                raise BrokerRejected(422, "stop price above the market")

        r.b.on_place.append(too_high)
    r.b.slow_cancel = False
    r.b.settle()
    _sync(r, t, wait=61.0)
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old] and _under_a_stop(r, t) == 10
    assert t.stop_price == old and t.stop_deferred is None and t.rerests == 0 and not t.protect_given_up
    assert [x[1] for x in t.notes].count("STOP_MOVE_REFUSED") == 1 and r.pages == []
    for _ in range(3):
        _sync(r, t)
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old] and t.rerests == 0


def test_pbud_a_stop_move_held_back_is_still_made_after_a_restart(tmp_path: Path) -> None:
    """The engine was told not to post again, so the level is on disk with the trade: a new process finds it and
    its first poll with room moves the stop."""
    r, t, _bud, _log, old, _cancels = _deferred_move(tmp_path)
    tid = t.trade_id
    r.clock.sleep(61.0)
    r.restart()
    (again,) = r.oms.active()
    assert again is not t and again.trade_id == tid
    assert again.stop_deferred == old + Decimal("0.50") and again.stop_price == old
    r.beat()
    r.gw.poll()
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]
    assert again.stop_price == old + Decimal("0.50") and again.stop_deferred is None


def _refuse_cancels(r: Rig) -> tuple[list[str], Callable[[], None]]:
    """The broker answers every cancel 429. Returns the cancels it was asked, and what ends the refusals."""
    asked: list[str] = []
    raw = r.b.cancel

    def cancel(broker_id: str, *a: Any, **k: Any) -> Any:
        try:
            r.b.budget.take("cancel")  # type: ignore[attr-defined]  # a call made, as the adapter counts it
        except BudgetExhausted:
            raise RateLimited("local budget") from None
        asked.append(broker_id)
        raise BrokerRejected(429, "too many requests")

    def mend() -> None:
        r.b.cancel = raw  # type: ignore[method-assign]

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    return asked, mend


def test_pbud_a_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads(tmp_path: Path) -> None:
    """The broker answers the cancel of the stop 429: no cancel of ours is on its way, so nothing is read to
    confirm one. The move is held back, its level remembered, what it held goes back and the stop rests on."""
    r, t, bud, log = _few_left(tmp_path, 7)
    positions, open_orders = _RAW[id(r)]
    old = t.stop_price
    asked, _mend = _refuse_cancels(r)
    n = len(log)
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and asked == [t.stop_broker_id] and t.stop_move_cancel == ""
    assert log[n:] == [("get", "priority")]  # the read before the cancel, and none after it
    assert t.stop_deferred == old + Decimal("0.50") and bud.held(t.trade_id) == 0 and _under_a_stop(r, t) == 10


def test_pbud_a_remembered_stop_move_whose_cancel_is_not_taken_waits_longer_each_time(tmp_path: Path) -> None:
    """The broker answers every cancel 429 for a minute of polls. The remembered move is tried at 0, 5, 15 and
    35 s (the wait doubles from 5 s, 60 s at most), each try one read and one cancel; the wait is in the trade's
    file. When the broker takes cancels again, the next try moves the stop and the wait is gone."""
    r, t, _bud, log, old, _cancels = _deferred_move(tmp_path)
    asked, mend = _refuse_cancels(r)
    r.clock.sleep(60.0)
    n, tried_at = len(log), []
    for k in range(60):
        before = len(asked)
        _sync(r, t)
        if len(asked) > before:
            tried_at.append(k)
        assert _under_a_stop(r, t) == 10 and t.stop_deferred == old + Decimal("0.50")
    assert tried_at == [0, 5, 15, 35] and t.stop_move_tries == 4
    assert log[n:] == [("get", "priority")] * 4 and len(asked) == 4  # one read and one cancel a try
    assert _on_disk(r, t)["stop_move_tries"] == 4 and _on_disk(r, t)["stop_move_retry_at"] == t.stop_move_retry_at
    mend()
    for _ in range(15):
        _sync(r, t)
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old]  # not yet due: 40 s after the try at 35 s
    _sync(r, t)
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]
    assert t.stop_move_tries == 0 and t.stop_move_retry_at == "" and t.stop_deferred is None


def test_pbud_the_wait_of_a_remembered_stop_move_is_sixty_seconds_at_most(tmp_path: Path) -> None:
    r, t, _bud, _log, _old, _cancels = _deferred_move(tmp_path)
    asked, _mend = _refuse_cancels(r)
    t.stop_move_tries = 6  # 5 s doubled six times would be 320 s
    _sync(r, t, wait=61.0)
    assert len(asked) == 1 and t.stop_move_tries == 7
    assert dt.datetime.fromisoformat(t.stop_move_retry_at) == r.clock() + dt.timedelta(seconds=60)


def test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_stop_cancels(tmp_path: Path) -> None:
    """The broker answers the remembered move's cancel 429 at every try. A kill flatten asked at any of the sixty
    polls is never held back for the budget, and closes the trade once the broker takes its cancel."""
    for k in range(60):
        r, t, bud, log, _old, _cancels = _deferred_move(tmp_path / str(k))
        asked, mend = _refuse_cancels(r)
        r.clock.sleep(60.0)
        n = len(log)
        for _ in range(k):
            _sync(r, t)
        assert len(asked) <= 4 and len(log[n:]) <= 4, (k, len(asked), log[n:])  # at most 0, 5, 15 and 35 s
        assert bud.room(EXIT_CALLS, protective=True), k
        mend()
        r.fill_sells_when_sleeping("ABC")
        positions, open_orders = _RAW[id(r)]
        pos, oo = {p.symbol: p for p in positions()}, open_orders()
        r.oms.s.snapshot(oo)
        assert r.oms.flatten_isolated(t, "KILL_3", pos, oo) is True and t.state == "closed", (k, t.notes[-3:])
        assert "EXIT_DEFERRED_BUDGET" not in [x[1] for x in t.notes]


@pytest.mark.parametrize(("free", "tried"), [(2 * EXIT_CALLS - 1, False), (2 * EXIT_CALLS, True)])
def test_pbud_a_remembered_stop_move_is_tried_only_with_room_left_for_a_flatten_of_every_trade(
    tmp_path: Path, free: int, tried: bool
) -> None:
    """A poll's own try of a remembered move wants room for the move and, after it, for the close of each active
    trade (seven calls each). One call short of that, nothing is read or cancelled for it."""
    r, t, bud, log, old, cancels = _deferred_move(tmp_path)
    r.clock.sleep(61.0)
    while bud.room(free + 1, protective=True):
        bud.take("protect")
    assert bud.room(free, protective=True) and len(r.oms.active()) == 1
    n = len(log)
    _sync(r, t, wait=0.0)
    assert cancels == ([RESIZE_CALLS] if tried else []) and (log[n:] != []) is tried, log[n:]
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50") if tried else old]


def test_pbud_no_remembered_stop_move_is_tried_for_a_minute_after_a_flatten_was_asked(tmp_path: Path) -> None:
    """A flatten is asked and cannot go (the symbol has no quote). While flattens are being asked, and for sixty
    seconds after the last, the remembered move reads and cancels nothing; then it is made."""
    r, t, _bud, log, old, cancels = _deferred_move(tmp_path)
    positions, open_orders = _RAW[id(r)]
    r.clock.sleep(61.0)
    r.quotes.q.pop("ABC", None)
    r.oms.marks.pop(t.trade_id, None)
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)
    assert r.oms.flatten_isolated(t, "KILL_3", pos, oo) is False and t.state == "open" and _under_a_stop(r, t) == 10
    n = len(log)
    for _ in range(59):
        _sync(r, t)
    assert cancels == [] and [x for x in log[n:] if x[0] == "cancel"] == [] and t.stop_deferred is not None
    _sync(r, t)
    assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def test_pbud_a_remembered_stop_move_reads_and_cancels_nothing_while_another_writer_has_the_lease(
    tmp_path: Path,
) -> None:
    r, t, _bud, log, old, cancels = _deferred_move(tmp_path)
    r.clock.sleep(61.0)
    mine = r.lease_store.rows["live-main"]
    r.lease_store.rows["live-main"] = ["execution-2", 7, r.clock() + dt.timedelta(minutes=5)]
    n = len(log)
    for _ in range(5):
        _sync(r, t)
    assert cancels == [] and log[n:] == [] and t.stop_move_tries == 0 and t.stop_deferred == old + Decimal("0.50")
    r.lease_store.rows["live-main"] = [mine[0], mine[1], r.clock() + dt.timedelta(minutes=5)]
    _sync(r, t)
    assert cancels == [RESIZE_CALLS] and [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")]


def test_pbud_a_move_s_cancel_goes_out_on_a_call_the_trade_holds_when_the_windows_fill_after_its_read(
    tmp_path: Path,
) -> None:
    """Other traffic fills every window between the read of the stop and its cancel. The cancel still goes out, on
    the first of the three calls the trade holds; the other two read that it landed and rest the stop again."""
    r, t, bud, log = _few_left(tmp_path, 7)
    positions, open_orders = _RAW[id(r)]
    old, raw_get, raw_cancel, held_at_cancel = t.stop_price, r.b.get, r.b.cancel, []

    def get(*a: Any, **k: Any) -> Any:
        out = raw_get(*a, **k)
        with bud.spending(None, 0):  # type: ignore[arg-type]  # other work's calls, not this trade's
            _saturate(bud)
        return out

    def cancel(*a: Any, **k: Any) -> Any:
        held_at_cancel.append(bud.held(t.trade_id))
        return raw_cancel(*a, **k)

    r.b.get, r.b.cancel = get, cancel  # type: ignore[method-assign]
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and held_at_cancel == [RESIZE_CALLS] and log.count(("cancel", "cancel")) == 1
    assert bud.held(t.trade_id) == RESIZE_CALLS - 1
    for _ in range(2):
        _saturate(bud)
        _poll(r, t, exit_qty=None)
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")] and bud.held(t.trade_id) == 0


@pytest.mark.parametrize(("held", "sent"), [(0, False), (RESIZE_CALLS - 1, False), (RESIZE_CALLS, True)])
def test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again(
    tmp_path: Path, held: int, sent: bool
) -> None:
    """The last guard, in the sender, whoever asks: the stop of an active trade goes only while the trade holds its
    cancel, the read and the stop that rests again. A stop whose cancel is already out, and an order that is no
    active trade's stop, are not held back."""
    r, t, bud, log = _tight(tmp_path, 10**9, drained=False)
    s, sid = r.oms.s, t.stop_broker_id
    assert s.stop_owner(sid) == t.trade_id and s.stop_owner("b-none") is None
    assert held == 0 or bud.reserve(t.trade_id, held)
    assert s.cancel(sid) is sent
    assert (sid in s.cancel_asked) is sent and (sid in r.b.pending_cancel) is sent
    assert (("cancel", "cancel") in log) is sent and r.b.orders[sid].status == "new"
    if sent:
        bud.release(t.trade_id)
        assert s.cancel(sid) is True and log.count(("cancel", "cancel")) == 2  # asked before: never held back
        return
    t.state = "closed"  # no active trade's stop any more: an order like any other
    assert s.stop_owner(sid) is None and s.cancel(sid) is True and sid in r.b.pending_cancel


@pytest.mark.parametrize(("free", "taken"), [(4, True), (5, True), (5, False), (6, True)])
def test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held(
    tmp_path: Path, free: int, taken: bool
) -> None:
    """Reconcile has seen the trade's own stop of 10 resting beyond a position of 4 twice, with `free` protective
    calls left; its two fresh reads use two. With three left the stop's cancel goes out on the first of the three
    the trade then holds (the read and the stop that rests again stay held). With fewer the stop is not touched;
    and when the broker does not take the cancel, what was held for it goes back."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    sid = t.stop_broker_id
    bud, log = _metered(r)
    r.b.slow_cancel = True
    held_at_cancel, raw = [], r.b.cancel

    def cancel(*a: Any, **k: Any) -> Any:
        held_at_cancel.append(bud.held(t.trade_id))
        if not taken:
            raise RateLimited("cancel")
        return raw(*a, **k)

    r.b.cancel = cancel  # type: ignore[method-assign]
    orders = r.b.open_orders()
    r.b.pos["ABC"][0] = 4
    while bud.room(free + 1, protective=True):
        bud.take("protect")
    n, goes = len(log), free >= 5 and taken
    rep = reconcile(r.oms, {"ABC": Position("ABC", 4, 0, Decimal("20.00"), AssetClass.STOCK)}, orders, {"ABC"}, None)
    assert log[n : n + 2] == [("position", "protect"), ("open_orders", "routine")]
    assert rep.cancelled == ([sid] if goes else []) and ("EXCESS_SELLS_CANCELLED" in rep.codes) is goes
    assert held_at_cancel == ([RESIZE_CALLS] if free >= 5 else [])  # asked with the three held, on the first
    assert log[n + 2 :] == ([("cancel", "cancel")] if goes else [])
    assert (sid in r.b.pending_cancel) is goes and (sid in r.oms.s.cancel_asked) is goes
    assert bud.held(t.trade_id) == (RESIZE_CALLS - 1 if goes else 0) and r.b.orders[sid].status == "new"


@pytest.mark.parametrize("answer", ["refused", "lost"])
def test_pbud_reconcile_gives_back_only_calls_it_held_itself_for_a_cancel_that_was_not_asked(
    tmp_path: Path, answer: str
) -> None:
    """A trade that already held calls keeps them when reconcile's cancel of its stop is not taken; and a cancel
    whose answer was lost may still land, so the three held for it stay held."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    sid = t.stop_broker_id
    bud, _ = _metered(r)
    before = RESIZE_CALLS + 1 if answer == "refused" else 0
    assert before == 0 or bud.reserve(t.trade_id, before)

    def cancel(*a: Any, **k: Any) -> Any:
        raise RateLimited("cancel") if answer == "refused" else TransportError("HTTP 503")

    r.b.cancel = cancel  # type: ignore[method-assign]
    orders = r.b.open_orders()
    r.b.pos["ABC"][0] = 4
    rep = reconcile(r.oms, {"ABC": Position("ABC", 4, 0, Decimal("20.00"), AssetClass.STOCK)}, orders, {"ABC"}, None)
    assert rep.cancelled == [] and (sid in r.oms.s.cancel_asked) is (answer == "lost")
    assert bud.held(t.trade_id) == (before if answer == "refused" else RESIZE_CALLS)


@pytest.mark.parametrize("before", [0, RESIZE_CALLS + 1])
def test_pbud_a_move_that_sent_no_cancel_gives_back_only_the_calls_it_held_itself(tmp_path: Path, before: int) -> None:
    """The read of the stop before its cancel fails at the broker: no cancel goes out and the stop rests on. What
    the move held for it goes back; calls the trade held before the move stay held."""
    r, t, bud, log = _tight(tmp_path, 10**9, drained=False)
    positions, open_orders = _RAW[id(r)]
    assert before == 0 or bud.reserve(t.trade_id, before)
    old = t.stop_price

    def get(*a: Any, **k: Any) -> Any:
        raise TransportError("HTTP 503")

    r.b.get = get  # type: ignore[method-assign]
    code = r.oms.move_stop(t, old + Decimal("0.50"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and ("cancel", "cancel") not in log and not r.b.pending_cancel
    assert bud.held(t.trade_id) == before and [x.stop for x in r.b.resting_stops("ABC")] == [old]


@pytest.mark.parametrize("stopped_by", ["halt", "read", "shortfall"])
def test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held(
    tmp_path: Path, stopped_by: str
) -> None:
    """The stop's cancel was asked and never reached the broker, and the engine asks for the exit at every poll;
    the exit cannot go on (the symbol halted, the position read failing at the broker, or the account showing none
    of the lots). Such an exit starts no wait again: the cancel is taken as lost in its time, once, the stop is
    the trade's stop again and what the trade held goes back."""
    r, t, bud, log = _tight(tmp_path, 10**9, drained=False)
    positions, open_orders = _RAW[id(r)]
    assert r.oms.exit(t, 10, None, "TARGET", {p.symbol: p for p in positions()}, open_orders()) is False
    sid = t.stop_broker_id
    assert bud.held(t.trade_id) == 4 and r.b.pending_cancel == {sid}
    r.b.pending_cancel.clear()  # the cancel never reached the broker: the stop simply rests
    if stopped_by == "halt":
        r.quotes.set("ABC", "19.99", "20.01", halted=True)
    elif stopped_by == "read":

        def position(symbol: str) -> Any:
            raise TransportError("HTTP 503")

        r.b.position = position  # type: ignore[method-assign]
    else:
        r.b.pos["ABC"][0] = 0
    deferred = {"halt": "EXIT_DEFERRED_HALT", "read": "EXIT_DEFERRED_NO_FRESH_POSITION"}.get(
        stopped_by, "EXIT_POSITION_SHORTFALL"
    )
    for n in range(int(CANCEL_OVERDUE_S) + 70):
        _poll(r, t, exit_qty=10)
        # (the shortfall's own reads can use up the minute: some of its polls are stopped by the budget instead)
        assert stopped_by == "shortfall" or t.notes[-1][1] in (deferred, "STOP_CANCEL_NOT_LANDED"), (n, t.notes[-1])
        if n < int(CANCEL_OVERDUE_S) - 1:
            assert bud.held(t.trade_id) >= 2 and r.oms._cancel_asked(sid), n
    notes = [x[1] for x in t.notes]
    assert deferred in notes and notes.count("STOP_CANCEL_NOT_LANDED") == 1 and not r.oms._cancel_asked(sid)
    assert t.stop_broker_id == sid and _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0
    assert log.count(("cancel", "cancel")) == 1  # never cancelled again on a guess


def test_pbud_an_exit_whose_position_read_finds_no_call_left_starts_its_cancel_s_wait_again(tmp_path: Path) -> None:
    """A call is free when the exit looks, and other traffic has taken it when the position is read: only the budget
    holds the exit from asking its stop's cancel again, so that cancel is not taken as lost meanwhile."""
    r, t, bud, log = _tight(tmp_path, 10**9, drained=False)
    positions, open_orders = _RAW[id(r)]
    assert r.oms.exit(t, 10, None, "TARGET", {p.symbol: p for p in positions()}, open_orders()) is False
    sid, reads = t.stop_broker_id, []

    def position(symbol: str) -> Any:
        reads.append(symbol)
        raise TransportError("RATE_BUDGET")

    r.b.position = position  # type: ignore[method-assign]
    polls = int(CANCEL_OVERDUE_S) + 70
    for n in range(polls):
        _poll(r, t, exit_qty=10)
        assert t.notes[-1][1] == "EXIT_DEFERRED_NO_FRESH_POSITION", (n, t.notes[-1])
        assert r.oms._cancel_asked(sid) and bud.held(t.trade_id) >= 2, n
    assert len(reads) == polls and log.count(("cancel", "cancel")) == 1


def test_pbud_an_exit_with_one_call_free_reads_nothing_out_of_the_calls_held_for_a_stop_that_rests(
    tmp_path: Path,
) -> None:
    """The trade holds the three calls that put every lot back under one stop, its stop rests with no cancel asked,
    and the windows have one call left: too few for the exit, which waits and leaves the three alone."""
    r, t, bud, log = _few_left(tmp_path, RESIZE_CALLS + 1)
    positions, open_orders = _RAW[id(r)]
    assert bud.reserve(t.trade_id, RESIZE_CALLS) and bud.room(1) and not bud.room(2)
    n = len(log)
    assert r.oms.exit(t, 4, None, "TARGET", {p.symbol: p for p in positions()}, open_orders()) is False
    assert t.notes[-1][1] == "EXIT_DEFERRED_BUDGET" and log[n:] == []
    assert bud.held(t.trade_id) == RESIZE_CALLS and _under_a_stop(r, t) == 10


def _short_stop(tmp_path: Path) -> tuple[Rig, Trade, RateBudget, list[tuple[str, str]]]:
    """An open trade of 10 in a fresh minute whose stop at the broker rests for 6 only: the wrong size."""
    r, t, bud, log = _few_left(tmp_path, 7)
    r.clock.sleep(61.0)
    (stop,) = r.b.resting_stops("ABC")
    stop.qty = 6
    return r, t, bud, log


def test_pbud_a_resize_whose_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads(
    tmp_path: Path,
) -> None:
    """The stop is the wrong size and the broker answers its cancel 429: no cancel of ours is on its way, so
    nothing is read to confirm one. The stop rests on, noted once, and the resize is made when cancels are taken."""
    r, t, bud, log = _short_stop(tmp_path)
    asked, mend = _refuse_cancels(r)
    n = len(log)
    _sync(r, t)
    assert asked == [t.stop_broker_id] and [x for x in log[n:] if x[0] == "get"] == [], log[n:]
    assert _under_a_stop(r, t) == 6 and t.notes[-1][1] == "STOP_RESIZE_DEFERRED"
    assert bud.held(t.trade_id) == 0  # what was held for the resize went back
    mend()
    _sync(r, t, wait=61.0)
    assert _under_a_stop(r, t) == 10 and bud.held(t.trade_id) == 0
    assert [x[1] for x in t.notes].count("STOP_RESIZE_DEFERRED") == 1


def test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_resize_cancels(tmp_path: Path) -> None:
    """The broker answers the cancel of a wrong-size stop 429 at every try. A kill flatten asked at any of the
    sixty polls is never held back for the budget, and closes the trade once the broker takes its cancel."""
    for k in range(60):
        r, t, bud, log = _short_stop(tmp_path / str(k))
        asked, mend = _refuse_cancels(r)
        n = len(log)
        for _ in range(k):
            _sync(r, t)
        assert len(asked) <= 5 and [x for x in log[n:] if x[0] == "get"] == [], (k, len(asked), log[n:])
        assert bud.room(EXIT_CALLS, protective=True), k
        mend()
        r.fill_sells_when_sleeping("ABC")
        positions, open_orders = _RAW[id(r)]
        pos, oo = {p.symbol: p for p in positions()}, open_orders()
        r.oms.s.snapshot(oo)
        assert r.oms.flatten_isolated(t, "KILL_3", pos, oo) is True and t.state == "closed", (k, t.notes[-3:])
        assert "EXIT_DEFERRED_BUDGET" not in [x[1] for x in t.notes]


def _waits_for_room(r: Rig, t: Trade, bud: RateBudget, wait: float) -> tuple[int, int]:
    """One poll `wait` seconds on with every window full. Returns how often the wait for the budget is noted and
    how often it is paged."""
    r.clock.sleep(wait)
    _saturate(bud)
    _sync(r, t, wait=0.0)
    return [x[1] for x in t.notes].count("STOP_MOVE_DEFERRED_BUDGET"), r.pages.count("STOP_MOVE_WAITING")


def test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes(tmp_path: Path) -> None:
    """The windows stay full, so the remembered move is not made. The trade's notes say so again every five
    minutes, with the level, and not at the polls between."""
    r, t, bud, _log, old, cancels = _deferred_move(tmp_path)
    assert _waits_for_room(r, t, bud, 299.0)[0] == 1  # the one of the move itself
    assert _waits_for_room(r, t, bud, 1.0)[0] == 2 and t.notes[-1][2] == str(old + Decimal("0.50"))
    assert _waits_for_room(r, t, bud, 299.0)[0] == 2
    assert _waits_for_room(r, t, bud, 1.0)[0] == 3
    assert cancels == [] and [x.stop for x in r.b.resting_stops("ABC")] == [old]


def test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once(tmp_path: Path) -> None:
    """Ten minutes on the move still waits and the trade is open: paged once, under the trade's number, and
    noted. Not at ten minutes exactly, not again at later polls, and not again by a new process (the start of
    the wait and the page are in the trade's file)."""
    r, t, bud, _log, _old, _cancels = _deferred_move(tmp_path)
    assert _on_disk(r, t)["stop_move_since"] == to_utc_iso(r.clock())
    assert _waits_for_room(r, t, bud, 300.0)[1] == 0
    r.restart()
    assert r.lease.acquire()
    (t,) = r.oms.active()
    assert _waits_for_room(r, t, bud, 300.0)[1] == 0  # ten minutes exactly, counted from before the restart
    assert _waits_for_room(r, t, bud, 1.0)[1] == 1 and "STOP_MOVE_WAITING_T1" in r.pages
    assert [x[1] for x in t.notes].count("STOP_MOVE_WAITING") == 1 and _on_disk(r, t)["stop_move_paged"] is True
    assert _waits_for_room(r, t, bud, 600.0)[1] == 1
    r.restart()
    assert r.lease.acquire()
    (t,) = r.oms.active()
    assert _waits_for_room(r, t, bud, 601.0)[1] == 1


def test_pbud_a_remembered_stop_move_is_not_paged_as_waiting_while_its_trade_is_not_open(tmp_path: Path) -> None:
    r, t, bud, _log, _old, _cancels = _deferred_move(tmp_path)
    t.state = "exiting"
    r.clock.sleep(601.0)
    _saturate(bud)
    positions, open_orders = _RAW[id(r)]
    r.oms._move_remembered(t, {p.symbol: p for p in positions()}, open_orders())
    assert r.pages.count("STOP_MOVE_WAITING") == 0 and t.stop_move_paged is False


def test_pbud_a_second_wait_of_a_remembered_stop_move_starts_its_ten_minutes_anew(tmp_path: Path) -> None:
    """A move that was paged as waiting is made; a later move of the same trade that waits is paged after its own
    ten minutes, counted from when it was held back."""
    r, t, bud, _log, old, _cancels = _deferred_move(tmp_path)
    assert _waits_for_room(r, t, bud, 601.0)[1] == 1
    _sync(r, t, wait=61.0)  # the windows have moved on: the move is made
    assert [x.stop for x in r.b.resting_stops("ABC")] == [old + Decimal("0.50")] and t.stop_deferred is None
    _saturate(bud)
    positions, open_orders = _RAW[id(r)]
    code = r.oms.move_stop(t, old + Decimal("0.75"), {p.symbol: p for p in positions()}, open_orders())
    assert code == "STOP_MOVE_DEFERRED" and t.stop_move_paged is False
    assert _waits_for_room(r, t, bud, 600.0)[1] == 1
    assert _waits_for_room(r, t, bud, 1.0)[1] == 2


def test_pbud_a_trade_file_with_a_remembered_level_and_no_start_of_its_wait_counts_from_first_sight(
    tmp_path: Path,
) -> None:
    r, t, bud, _log, _old, _cancels = _deferred_move(tmp_path)
    t.stop_move_since = ""  # a file written before the start was kept
    assert _waits_for_room(r, t, bud, 900.0)[1] == 0 and t.stop_move_since == to_utc_iso(r.clock())
    assert _waits_for_room(r, t, bud, 600.0)[1] == 0
    assert _waits_for_room(r, t, bud, 1.0)[1] == 1


def _resize_tries(r: Rig, t: Trade, asked: list[str], polls: int = 60) -> list[int]:
    """The polls (a second apart) at which the resize's cancel was asked."""
    at = []
    for k in range(polls):
        before = len(asked)
        _sync(r, t)
        if len(asked) > before:
            at.append(k)
    return at


def test_pbud_a_stop_for_fewer_lots_than_held_is_resized_again_within_fifteen_seconds(tmp_path: Path) -> None:
    """The stop covers 6 of 10 lots and the broker answers its cancel 429: the resize is tried at 0, 5 and 15 s,
    then every 15 s (the lots without a stop do not wait a minute)."""
    r, t, _bud, _log = _short_stop(tmp_path)
    asked, _mend = _refuse_cancels(r)
    assert _resize_tries(r, t, asked) == [0, 5, 15, 30, 45]


def test_pbud_a_stop_for_more_lots_than_held_waits_up_to_a_minute_between_resizes(tmp_path: Path) -> None:
    r, t, _bud, _log = _short_stop(tmp_path)
    (stop,) = r.b.resting_stops("ABC")
    stop.qty = 14
    asked, _mend = _refuse_cancels(r)
    r.oms.resolve = lambda code: None
    assert _resize_tries(r, t, asked, 120) == [0, 5, 15, 35, 75]
    assert r.pages.count("STOP_UNDERSIZED") == 0  # every lot is under a stop


def test_pbud_the_wait_of_a_resize_starts_again_once_the_stop_is_read_at_the_right_size(tmp_path: Path) -> None:
    r, t, _bud, _log = _short_stop(tmp_path)
    asked, mend = _refuse_cancels(r)
    assert _resize_tries(r, t, asked, 20) == [0, 5, 15]
    mend()
    _sync(r, t, wait=61.0)
    _sync(r, t)
    assert _under_a_stop(r, t) == 10 and t.trade_id not in r.oms._resize_wait
    (stop,) = r.b.resting_stops("ABC")
    stop.qty = 6
    asked, _mend = _refuse_cancels(r)
    assert _resize_tries(r, t, asked, 10) == [0, 5]  # five seconds again, not thirty


def test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized(
    tmp_path: Path,
) -> None:
    """While the resize of a stop that covers fewer lots than held waits, STOP_UNDERSIZED is paged under the
    trade's number: once however many tries, resolved by the poll that reads the stop at the right size, and paged
    again by a later episode."""
    r, t, _bud, _log = _short_stop(tmp_path)
    resolved: list[str] = []
    r.oms.resolve = resolved.append
    for episode in (1, 2):
        asked, mend = _refuse_cancels(r)
        _resize_tries(r, t, asked)
        assert r.pages.count("STOP_UNDERSIZED") == episode and len(resolved) == episode - 1
        assert "STOP_UNDERSIZED_T1" in r.pages
        mend()
        _sync(r, t, wait=61.0)
        assert _under_a_stop(r, t) == 10 and len(resolved) == episode - 1
        _sync(r, t)
        assert resolved == ["STOP_UNDERSIZED_T1"] * episode
        _sync(r, t)
        assert len(resolved) == episode
        (stop,) = r.b.resting_stops("ABC")
        stop.qty = 6


def test_pbud_a_trade_closed_while_its_short_stop_waited_has_that_page_resolved(tmp_path: Path) -> None:
    r, t, _bud, _log = _short_stop(tmp_path)
    resolved: list[str] = []
    r.oms.resolve = resolved.append
    asked, mend = _refuse_cancels(r)
    _resize_tries(r, t, asked, 3)
    mend()
    r.fill_sells_when_sleeping("ABC")
    positions, open_orders = _RAW[id(r)]
    pos, oo = {p.symbol: p for p in positions()}, open_orders()
    r.oms.s.snapshot(oo)
    assert r.oms.flatten_isolated(t, "KILL_3", pos, oo) is True and t.state == "closed"
    assert resolved == ["STOP_UNDERSIZED_T1"]


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("held", ["cancel-not-confirmed", "halt"])
@pytest.mark.parametrize("poll_s", [POLL_STREAM_UP_S, 5.0])
def test_pbud_an_exit_posted_again_while_held_never_costs_the_next_one_more_than_a_post(
    tmp_path: Path, poll_s: float, kind: str, held: str
) -> None:
    """T1: a held exit is posted again every 10 s for three minutes, between the polls. No sell, stop or cancel is
    refused for the budget. Then its cause passes and another trade's exit comes: both are flat within two posts at the
    service's own pace, and at the first post when the polls leave the routine window some room."""
    r = Rig(tmp_path)
    r.arm()
    _, first = r.entered(symbol="AAA")
    _, second = r.entered(symbol="BBB")
    r.oms.deadline = None
    bud, log = _metered(r)
    bud.set_floor(protective_floor(4))
    if held == "halt":
        r.quotes.set("AAA", "19.99", "20.01", halt_state="halted")
    r.b.slow_cancel = held != "halt"

    def leaves(symbol: str) -> dict[str, Any]:
        return r.intent(kind, symbol=symbol, limit=19.5, stop=None, reason="TIME")

    def ten_seconds() -> None:
        for _ in range(int(10 / poll_s)):
            r.clock.sleep(poll_s)
            for symbol in ("AAA", "BBB"):
                r.quotes.q[symbol]["ts"] = None
            r.beat()
            r.gw.poll()

    held_exit = leaves("AAA")
    for _ in range(18):
        r.submit(dict(held_exit))
        ten_seconds()
    assert first.held == 10
    r.b.slow_cancel = False
    r.b.settle()
    r.quotes.set("AAA", "19.99", "20.01")
    for symbol in ("AAA", "BBB"):
        r.fill_sells_when_sleeping(symbol)
    next_exit, posts = leaves("BBB"), 0
    while first.held or second.held:
        posts += 1
        assert posts <= (2 if poll_s == POLL_STREAM_UP_S else 1)
        r.submit(dict(next_exit))
        r.submit(dict(held_exit))
        ten_seconds()
    assert {name for name, pool in log if pool == "refused"}.isdisjoint({"place", "cancel"})
