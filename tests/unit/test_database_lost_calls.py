"""DB-3 with several trades: the way back needs broker calls, and the minute's calls are limited (broker/budget.py).

A stop is taken away in an outage only while the calls that put it back are held. The real budget stands in front of
the broker's double here; everything else is as in `test_database_lost`."""

from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.broker.alpaca import place_pool
from quantdesk_execution.broker.base import BrokerRejected, RateLimited, TransportError
from quantdesk_execution.broker.budget import BudgetExhausted, RateBudget, protective_floor
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.risk.database_lost import CUT_OFF_S, START_S
from unit.test_database_lost import CALLS, WINDOW_S, Sim
from unit.test_database_lost_age import _lock_held

NAMES = ("ABC", "DEF", "GHI", "JKL")
OCCS = tuple(f"{n}261204C000{i}000" for i, n in enumerate(NAMES, 20))


class Many(Sim):
    """`lots` contracts in each of up to four trades, behind the real call budget. `calls`: (age, what, symbol) of
    every call that the budget let through; `refused`: the same of those it did not."""

    def __init__(self, tmp: Path, lots: tuple[int, ...], *, call_s: float = 0.1) -> None:
        super().__init__(tmp, trade=False, call_s=0.0)
        r = self.r
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
        self.lots, self.trades = lots, []
        for name, occ, qty in zip(NAMES, OCCS, lots, strict=False):
            r.quotes.set(occ, "1.95", "2.05")
            doc = r.intent(
                engine="options_clone", symbol=name, occ=occ, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=1000
            )
            res = r.submit(doc)
            assert res.status == "accepted", res.codes
            t = r.trade(doc)
            r.b.fill(t.entry_cid, "2.00")
            r.gw.poll()
            self.trades.append(t)
        assert self.under_stops()
        self.calls: list[tuple[float, str, str]] = []
        self.refused: list[tuple[float, str, str]] = []
        self.bud = RateBudget(monotonic=lambda: r.clock().timestamp())
        r.b.budget = self.bud  # type: ignore[attr-defined]
        r.b.position = self._position  # type: ignore[method-assign]
        for name in CALLS:
            self._meter(name)
        self.call_s = lambda _age, _name: call_s

    def _position(self, symbol: str) -> Any:
        """One call, as at the broker (the double makes it out of a second one)."""
        self.r.clock.t += dt.timedelta(seconds=self.call_s(self.age, "position"))
        return next((p for p in type(self.r.b).positions(self.r.b) if p.symbol == symbol), None)

    def _meter(self, name: str) -> None:
        real = getattr(self.r.b, name)

        def call(*a: Any, **k: Any) -> Any:
            what, sym = name, ""
            if name == "place":
                pool, what, sym = place_pool(a[0]), f"place {a[0].type}", a[0].symbol
            elif name in ("cancel", "get"):
                rec = self.r.b.orders.get(a[0])
                sym = rec.symbol if rec is not None else ""
                what = f"{name} {rec.type}" if rec is not None else name
                pool = (
                    ("priority" if k.get("priority") else "lookup")
                    if name == "get"
                    else ("cancel" if k.get("protective", True) else "entry_cancel")
                )
            elif name == "get_by_client_id":
                pool = "priority" if k.get("priority") else "lookup"
            else:
                pool = "protect" if name == "position" else "routine"
            try:
                self.bud.take(pool)
            except BudgetExhausted as e:
                self.refused.append((self.age, what, sym))
                if name in ("place", "cancel"):
                    raise RateLimited("local budget") from e
                raise TransportError("RATE_BUDGET") from e
            self.calls.append((self.age, what, sym))
            return real(*a, **k)

        setattr(self.r.b, name, call)

    def use_up(self, leave: int = 0) -> None:
        """Every call of the next minute is used up, but for `leave` of them (what a trade holds stays held)."""
        now = self.bud._t()
        for w in (self.bud._w["routine"], self.bud._w["protect"]):
            keep = min(leave, w.limit - w.held)
            w.calls, leave = [now] * (w.limit - w.held - keep), leave - keep

    def stop_of(self, i: int) -> int:
        return sum(x.qty - x.filled for x in self.r.b.working(OCCS[i]) if x.type == "stop")

    def sells(self, i: int) -> list[Any]:
        return [x for x in self.r.b.working(OCCS[i]) if x.type != "stop"]

    def under_stops(self) -> bool:
        """Every lot held is under a stop, and no sell works beside one."""
        return all(self.stop_of(i) == self.r.b.held_qty(OCCS[i]) and not self.sells(i) for i in range(len(self.lots)))

    def ask(self, kind: str, i: int, qty: int) -> Any:
        """An engine's exit or flatten of trade `i`."""
        doc = self.r.intent(
            kind,
            engine="options_clone",
            symbol=NAMES[i],
            occ=OCCS[i],
            option=True,
            qty=qty,
            limit=1.9,
            stop=None,
            reason="TARGET",
        )
        return self.r.submit(doc)

    def seen(self, what: str, i: int | None = None) -> list[float]:
        return [a for a, w, s in self.calls if w == what and (i is None or s == OCCS[i])]


# ---- the way back is held before a stop goes ---------------------------------------------------------------------
@pytest.mark.parametrize("fail_s", [0.0, 2.0])
@pytest.mark.parametrize("call_s", [0.1, 0.5, 2.0])
@pytest.mark.parametrize("n", [3, 4])
def test_db3_every_trade_is_back_under_its_stop_with_the_calls_of_one_minute(
    tmp_path: Path, n: int, call_s: float, fail_s: float
) -> None:
    s = Many(tmp_path, (1,) * n, call_s=call_s)
    s.store.fail_s = fail_s
    s.lose()
    s.at = [(49.0, lambda: s.ask("flatten", 1, 1)), (73.0, lambda: s.ask("flatten", 2, 1))]
    s.run(WINDOW_S - 5)
    assert s.under_stops() and s.latched
    s.run(WINDOW_S + 30)
    assert s.under_stops()
    assert max(s.seen("place stop"), default=0.0) <= WINDOW_S - 10
    assert not [p for p in s.r.pages if "NO_STOP" in p]


def test_db3_parts_asked_for_in_an_outage_end_whole_under_their_stops(tmp_path: Path) -> None:
    s = Many(tmp_path, (1, 2, 1), call_s=0.05)
    s.store.fail_s = 0.0
    s.lose()
    s.at = [
        (22.0, lambda: s.ask("exit", 0, 1)),
        (23.0, lambda: s.ask("exit", 2, 1)),
        (27.0, lambda: s.ask("exit", 0, 1)),
        (42.0, lambda: s.ask("exit", 1, 1)),
    ]
    s.run(WINDOW_S - 5)
    assert s.under_stops()


@pytest.mark.parametrize("who", ["rule", "engine", "kill"])
def test_db3_a_stop_stays_when_the_calls_of_its_way_back_cannot_be_held(tmp_path: Path, who: str) -> None:
    s = Many(tmp_path, (1, 1))
    s.lose()
    s.run(40)
    s.r.gw.oms.deadline = None
    # a close's own seven, and not the three of its way back (an engine's post reads the account first: three more)
    s.use_up(leave=12 if who == "engine" else 9)
    if who == "engine":
        s.ask("flatten", 0, 1)
    elif who == "kill":
        t = s.trades[0]
        s.r.oms.flatten_isolated(t, "KILL", s.r.gw.positions, s.r.gw.open_orders)
    else:
        s.r.clock.t += dt.timedelta(seconds=46 - s.age)
        s.r.gw.database_lost._failed, s.r.gw.database_lost._started = 3, True
        s.r.gw.database_lost._poll()
    assert s.seen("cancel stop") == [] and s.under_stops()
    assert s.trades[0].notes[-1][1:2] == ["EXIT_DEFERRED_BUDGET"]


def test_db3_with_the_store_there_a_close_needs_no_more_calls_than_before(tmp_path: Path) -> None:
    s = Many(tmp_path, (1, 1))
    s.r.gw.poll()
    s.use_up(leave=10)  # the post's own view, and the close's seven
    s.ask("flatten", 0, 1)
    assert s.seen("cancel stop", 0) and s.seen("place limit", 0)


def test_db3_the_way_back_goes_out_with_every_other_call_of_the_minute_used(tmp_path: Path) -> None:
    s = Many(tmp_path, (1,))
    s.lose()
    s.run(40)
    s.ask("flatten", 0, 1)
    assert s.sells(0) and not s.stop_of(0)
    s.use_up()
    s.r.clock.t += dt.timedelta(seconds=max(70.5 - s.age, 0))
    s.use_up()
    s.calls.clear()
    s.poll()
    assert s.under_stops()
    ours = [w for _, w, y in s.calls if y == OCCS[0]]
    assert ours == ["cancel limit", "get limit", "place stop", "get stop"]
    assert "DATABASE_LOST_STOP_KEPT_T1" in s.r.pages


# ---- a cancel that our own budget refused ------------------------------------------------------------------------
def _sell_out(s: Many, *which: int) -> None:
    """The stops of these trades are gone and their sells work, with no call held and none free."""
    for i in which:
        s.ask("flatten", i, 1)
        assert s.sells(i)
    for t in s.trades:
        s.r.sender.release(t.trade_id)


def _no_store(s: Many) -> None:
    """The store is lost, and one renewal has failed; no poll."""
    s.store.down = True
    s.r.gw.lease.acquire()
    assert s.r.gw.database_lost.way_back()


def test_db3_a_cancel_our_own_budget_refused_is_read_once_and_the_next_trade_follows(tmp_path: Path) -> None:
    s = Many(tmp_path, (1, 1))
    _sell_out(s, 0, 1)
    s.r.clock.t += dt.timedelta(seconds=11)  # their time is over
    _no_store(s)
    s.use_up()
    s.refused.clear()
    began = s.r.clock()
    s.r.gw.oms.deadline = None
    for t in s.trades:
        s.r.oms.sync(t, s.r.gw.positions, s.r.gw.open_orders)
    assert [w for _, w, _ in s.refused].count("cancel limit") == 2  # asked for each of them
    assert (s.r.clock() - began).total_seconds() < 1  # and not waited for
    assert all(s.sells(i) and not s.stop_of(i) for i in (0, 1))


def test_db3_a_fill_is_seen_although_our_own_budget_refused_the_cancel(tmp_path: Path) -> None:
    s = Many(tmp_path, (1,))
    _sell_out(s, 0)
    s.r.clock.t += dt.timedelta(seconds=11)
    _no_store(s)
    s.refused.clear()
    real = s.r.b.cancel

    def cancel(oid: str, *, protective: bool = True) -> None:
        s.r.b.fill(s.trades[0].exit_cids[-1], "1.95")  # just now, after the read before it
        raise RateLimited("local budget")

    s.r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    s.r.oms._resume_exit(s.trades[0], s.r.gw.positions, s.r.gw.open_orders)
    s.r.b.cancel = real  # type: ignore[method-assign]
    assert s.trades[0].state == "closed"


def test_db3_a_cancel_the_broker_itself_refused_is_followed_as_before(tmp_path: Path) -> None:
    s = Many(tmp_path, (1,))
    _sell_out(s, 0)
    s.r.clock.t += dt.timedelta(seconds=11)
    _no_store(s)

    def cancel(oid: str, *, protective: bool = True) -> None:
        raise RateLimited("cancel")

    s.r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    s.calls.clear()
    s.r.gw.oms.deadline = None
    s.r.oms._resume_exit(s.trades[0], s.r.gw.positions, s.r.gw.open_orders)
    assert len(s.seen("get limit", 0)) == 21  # one before it, and up to twenty after


def test_db3_past_the_cut_off_a_refused_cancel_is_asked_again_in_the_same_poll_once_calls_are_free(
    tmp_path: Path,
) -> None:
    s = Many(tmp_path, (1,))
    s.lose()
    s.run(40)
    _sell_out(s, 0)
    s.r.clock.t += dt.timedelta(seconds=71 - s.age)
    s.use_up()
    s.calls.clear()
    real = s.r.b.account

    def account() -> Any:
        s.bud._w["protect"].calls.clear()  # a minute has passed for them
        s.bud._w["routine"].calls.clear()
        return real()

    s.r.b.account = account  # type: ignore[method-assign]
    s.poll()
    assert s.under_stops() and len(s.seen("cancel limit", 0)) == 1
    order = [w for _, w, _ in s.calls]
    assert order.index("cancel limit") == order.index("account") + 1  # before the rest of the poll's reads


# ---- the order ---------------------------------------------------------------------------------------------------
def test_db3_on_the_way_back_the_trades_without_any_stop_come_first(tmp_path: Path) -> None:
    s = Many(tmp_path, (2, 1))
    s.lose()
    s.run(5)
    s.ask("exit", 0, 1)  # a part: the rest keeps a stop of its own
    s.ask("flatten", 1, 1)
    assert (s.stop_of(0), s.stop_of(1)) == (1, 0) and s.sells(0) and s.sells(1)
    s.r.clock.t += dt.timedelta(seconds=71 - s.age)
    s.calls.clear()
    s.poll()
    assert s.seen("place stop", 1)[0] < s.seen("cancel limit", 0)[0]
    # past the cut-off no stop is cancelled, a part's short one neither: those lots stay under it
    assert (s.stop_of(0), s.stop_of(1)) == (1, 1) and not s.sells(0) and not s.sells(1)


# ---- the outage found by the exit itself ---------------------------------------------------------------------------
def _old_renewal(s: Many, age_s: float) -> None:
    """The last good renewal is `age_s` old, none was asked since, and the next one meets an old session's lock."""
    s.poll()
    s.r.gw.poll()
    s.r.clock.t += dt.timedelta(seconds=age_s - s.age)
    _lock_held(s)
    assert s.r.gw.lease.unrenewed_s() is None


def test_db3_an_exit_that_finds_the_outage_itself_holds_the_way_back_before_the_stop_goes(tmp_path: Path) -> None:
    s = Many(tmp_path / "a", (1, 1))
    _old_renewal(s, 46)
    s.use_up(leave=12)  # enough on an ordinary day
    s.ask("flatten", 0, 1)
    assert s.seen("cancel stop") == [] and s.under_stops()
    s = Many(tmp_path / "b", (1, 1))
    _old_renewal(s, 46)
    s.ask("flatten", 0, 1)
    # the sell's cancel, its read, the stop, its read; and the two reads round the stop's cancel, which the windows paid
    assert s.sells(0) and s.bud.held(s.trades[0].trade_id) == 6
    s.run(WINDOW_S - 5)
    assert s.under_stops()


@pytest.mark.parametrize("leave", range(8, 20))
def test_db3_a_renewal_that_grows_old_inside_an_exit_leaves_no_sell_without_its_way_back(
    tmp_path: Path, leave: int
) -> None:
    s = Many(tmp_path, (1, 1))
    _old_renewal(s, 44)
    s.use_up(leave=leave)
    real = s.r.b.position

    def position(symbol: str) -> Any:
        s.r.clock.t += dt.timedelta(seconds=max(46 - s.age, 0))  # a slow read: past 45 s now
        return real(symbol)

    s.r.b.position = position  # type: ignore[method-assign]
    s.ask("flatten", 0, 1)
    assert s.under_stops() or (s.sells(0) and s.bud.held(s.trades[0].trade_id) == 4)
    s.run(WINDOW_S - 5)
    assert s.under_stops()


# ---- a second stop -----------------------------------------------------------------------------------------------
def _second_stop(s: Many, i: int) -> str:
    """One more stop of trade `i` in its records, its end not known: what the lost sell of a part can leave."""
    t, legs = s.trades[i], s.r.sender.ob.legs
    own = next(x for x in legs.values() if x.broker_id == t.stop_broker_id)
    legs["second"] = dataclasses.replace(own, cid="second", broker_id="b-second")
    t.protect_cids.append("second")
    return "b-second"


def test_db3_a_second_stop_of_a_trade_counts_three_calls_more_wherever_its_way_back_is_counted(
    tmp_path: Path,
) -> None:
    s = Many(tmp_path, (2, 1), call_s=1.0)
    oms, dl, (t, other) = s.r.gw.oms, s.r.gw.database_lost, s.trades
    s.lose()
    assert (oms.sell_calls(t), oms._calls_after(t), oms._calls_after(t, True)) == (5, 3, 6)
    s.poll()  # the first renewal that failed
    whole, part, cut_off = oms._calls_after(t), oms._calls_after(t, True), dl.cut_off_s()
    assert (whole, part, cut_off) == (6, 9, 70)
    slow, dl._call_s = 6.0, lambda: 6.0  # type: ignore[method-assign]
    before = dl.cut_off_s()
    second = _second_stop(s, 0)
    assert (oms.sell_calls(t), oms._calls_after(t), oms._calls_after(t, True)) == (8, whole + 3, part + 3)
    assert dl.cut_off_s() == before - 3 * slow
    assert (oms.sell_calls(other), oms._calls_after(other)) == (5, whole)
    asked: list[int] = []
    dl.late = lambda ahead=0, *_a, **_k: asked.append(ahead) or True  # type: ignore[func-returns-value,method-assign]
    assert not s.r.sender._may_cancel(t.stop_broker_id) and not s.r.sender._may_cancel(other.stop_broker_id)
    assert asked == [6, 3]  # the first of two: the second one's end comes before the sell as well
    s.r.sender.ob.legs[second.removeprefix("b-")].state = S.CANCELED
    assert (oms.sell_calls(t), oms._calls_after(t), dl.cut_off_s()) == (5, whole, before)


def test_db3_the_way_back_of_a_trade_with_a_second_stop_is_held_whole(tmp_path: Path) -> None:
    s = Many(tmp_path, (2,))
    t = s.trades[0]
    s.lose()
    s.poll()
    _second_stop(s, 0)
    next(x for x in s.r.sender.ob.legs.values() if x.broker_id == t.stop_broker_id).state = S.CANCELED
    t.stop_broker_id, t.stop_cid = "", ""  # its own has ended, the second one has not
    s.r.gw.database_lost._hold_calls()
    assert s.bud.held(t.trade_id) == 2 + 3


# ---- one trade, and other traffic uses every call it may --------------------------------------------------------------
def _full(s: Many) -> None:
    """What a night with one position allowed leaves at the worst: the routine window is used up, and of the protective
    one what routine lookups never take (`protective_floor`)."""
    now, protect = s.bud._t(), s.bud._w["protect"]
    s.bud._w["routine"].calls = [now] * s.bud._w["routine"].limit
    protect.calls = [now] * (protect.limit - protective_floor(1))


def _bare_s(s: Many, until: float) -> float:
    """The longest time the first trade had neither a stop nor a sell, polled until `until`."""
    worst, since = 0.0, None

    def look() -> None:
        nonlocal worst, since
        now = s.r.clock().timestamp()
        ok = s.r.b.held_qty(OCCS[0]) == 0 or s.stop_of(0) or s.sells(0)
        since = None if ok else (now if since is None else since)
        worst = max(worst, 0.0 if since is None else now - since)

    s.r.clock.on_sleep.append(look)
    while s.age < until:
        s.poll()
        look()
    return worst


@pytest.mark.parametrize("fills", [True, False], ids=["sells fill", "sells rest"])
@pytest.mark.parametrize("call_s", [0.05, 0.3, 1.0])
def test_db3_one_trade_with_every_window_used_up_is_not_left_without_a_stop_or_a_sell(
    tmp_path: Path, call_s: float, fills: bool
) -> None:
    """Between the cancel of its stop and the sell stands the read that confirms the cancel: it is held too."""
    s = Many(tmp_path, (1,), call_s=call_s)
    s.sells_fill, s.store.fail_s = fills, 0.0
    s.lose()
    s.at = [(START_S - 2, lambda: _full(s))]
    assert _bare_s(s, WINDOW_S - 5) < 10
    assert s.seen("cancel stop") and (s.r.b.held_qty(OCCS[0]) == 0 or s.under_stops())


@pytest.mark.parametrize("taken", [1, 2, 3])
def test_db3_room_taken_between_the_first_check_and_the_hold_leaves_the_stop_untouched(
    tmp_path: Path, taken: int
) -> None:
    s = Many(tmp_path, (1,))
    s.store.fail_s = 0.0
    s.lose()
    s.at = [(START_S - 2, lambda: _full(s))]
    real = s.r.b.position

    def position(symbol: str) -> Any:
        out = real(symbol)
        s.bud._w["protect"].calls += [s.bud._t()] * taken  # other protective traffic, right after the early check
        s.r.b.position = real  # type: ignore[method-assign]
        return out

    s.r.b.position = position  # type: ignore[method-assign]
    s.run(CUT_OFF_S - 5)
    assert s.r.b.position is real  # the exit had passed its first check
    assert s.seen("cancel stop") == [] and s.under_stops() and s.bud.held(s.trades[0].trade_id) == 0


@pytest.mark.parametrize("lost", [False, True], ids=["lease renews", "store lost"])
def test_db3_the_number_a_close_holds_changes_only_while_the_lease_store_is_lost(tmp_path: Path, lost: bool) -> None:
    s = Many(tmp_path, (1,))
    s.store.fail_s = 0.0
    s.r.gw.poll()
    if lost:
        s.lose()
        s.run(20)
    asked: list[int] = []
    real = s.bud.reserve
    s.bud.reserve = lambda key, n: asked.append(n) or real(key, n)  # type: ignore[func-returns-value, method-assign]
    s.ask("flatten", 0, 1)
    assert s.sells(0) and max(asked) == (9 if lost else 6)


# ---- the store is back while a sell of the outage still works -----------------------------------------------------------
def _sold_then_back(tmp: Path, back: float, *, call_s: float = 0.3, n: int = 1, land_s: float = 0.0) -> Many:
    """Every window is used up, this rule's sells are out and do not fill, and at `back` the store answers again."""
    s = Many(tmp, (1,) * n, call_s=call_s)
    s.store.fail_s = 0.0
    s.lose()
    s.at = [(START_S - 2, lambda: _full(s))] if n == 1 else []
    s.run(back)
    assert all(s.sells(i) for i in range(n)) and s.r.oms.s.outage.way_back() == 3
    s.store.down, s.land_s = False, land_s
    return s


def _open(s: Many) -> bool:
    return s.r.oms.s.outage.way_back() > 0


@pytest.mark.parametrize("call_s", [0.05, 0.3, 1.0])
@pytest.mark.parametrize("back", [47.0, 52.0])
def test_db3_a_sell_still_out_when_the_store_is_back_is_taken_back_with_the_calls_it_holds(
    tmp_path: Path, back: float, call_s: float
) -> None:
    s = _sold_then_back(tmp_path, back, call_s=call_s)
    sent = s.seen("place limit")
    assert len(sent) == 1
    at = s.r.clock().timestamp()
    since, worst = None, 0.0
    while s.r.clock().timestamp() - at < 45:
        s.poll()
        now = s.r.clock().timestamp()
        since = None if s.stop_of(0) or s.sells(0) else (since or now)
        worst = max(worst, now - since if since else 0.0)
    assert s.under_stops() and worst < 10 and not _open(s)
    assert len(s.seen("place limit")) == 1  # no second sell of the rule once the store is back


def test_db3_the_store_back_a_sell_keeps_its_ordinary_time(tmp_path: Path) -> None:
    s = _sold_then_back(tmp_path, 47.0)
    sent = s.r.clock().timestamp() - (s.age - s.seen("place limit")[0])
    asked: list[float] = []
    real = s.r.b.cancel
    s.r.b.cancel = lambda *a, **k: asked.append(s.r.clock().timestamp()) or real(*a, **k)  # type: ignore[method-assign, func-returns-value]
    s.poll_until(lambda: not s.sells(0))
    assert not s.r.oms.s.outage.late() and asked[0] - sent >= s.r.oms.cfg.sell_timeout_s


def test_db3_the_way_back_of_a_sell_ends_with_its_fill(tmp_path: Path) -> None:
    s = _sold_then_back(tmp_path, 47.0)
    _renew(s)
    assert _open(s)
    s.r.b.fill(s.sells(0)[0].cid, "1.90")
    s.run_for(80)
    assert s.r.b.held_qty(OCCS[0]) == 0 and not _open(s)


def test_db3_a_sell_whose_end_is_never_known_keeps_the_way_back_open_for_one_window_only(tmp_path: Path) -> None:
    s = _sold_then_back(tmp_path, 47.0, land_s=10_000.0)
    s.run_for(WINDOW_S - 15)
    assert s.sells(0) and _open(s) and not s.stop_of(0)  # never a stop beside a sell not known to have ended
    s.run_for(30)
    assert s.sells(0) and not _open(s) and not s.stop_of(0)


def test_db3_a_refused_lease_ends_the_way_back_and_nothing_is_sent(tmp_path: Path) -> None:
    s = _sold_then_back(tmp_path, 47.0)
    s.store.rows["live-main"] = ["execution.other", 9, s.r.clock() + dt.timedelta(hours=1)]
    s.log.clear()
    s.poll()
    assert s.r.gw.lease.token is None and not _open(s)
    s.run_for(60)
    assert s.log == [] and not _open(s)


def test_db3_a_refused_lease_ends_a_way_back_that_was_open(tmp_path: Path) -> None:
    s = _sold_then_back(tmp_path, 47.0, land_s=10_000.0)
    s.poll()
    assert _open(s)
    s.store.rows["live-main"] = ["execution.other", 9, s.r.clock() + dt.timedelta(hours=1)]
    s.poll()
    s.log.clear()
    s.run_for(30)
    assert s.log == [] and not _open(s)


def test_db3_a_new_outage_on_top_is_undone_by_its_own_cut_off(tmp_path: Path) -> None:
    s = _sold_then_back(tmp_path, 47.0)
    s.poll()
    s.store.down = True
    s.run(WINDOW_S - 5)
    assert s.under_stops()
    s.store.down = False
    s.poll()
    assert not _open(s) and len(s.seen("place limit")) <= 2


def test_db3_of_two_sells_the_last_one_ends_the_way_back(tmp_path: Path) -> None:
    s = _sold_then_back(tmp_path, 47.0, n=2)
    _renew(s)
    s.r.b.fill(s.sells(0)[0].cid, "1.90")
    s.r.oms.sync(s.trades[0], s.r.gw.positions, s.r.gw.open_orders)
    assert not s.trades[0].active and s.sells(1) and _open(s)
    s.run_for(45)
    assert s.stop_of(1) == 1 and not s.sells(1) and not _open(s)


def test_db3_an_engines_sell_from_before_the_outage_is_undone_the_same_way(tmp_path: Path) -> None:
    """Its calls are held from the first poll that could not renew: the store back, they belong to it as well."""
    s = Many(tmp_path, (1,))
    s.store.fail_s = 0.0
    s.lose()
    s.store.down = False
    s.ask("exit", 0, 1)
    assert s.sells(0)
    s.store.down = True
    _renew(s)  # not renewed: its calls are held
    assert _held(s, 0) >= 4
    s.store.down = False
    _renew(s)
    assert _open(s)
    s.run_for(20)
    assert s.under_stops() and not _open(s)


def test_db3_with_no_outage_no_exit_ever_opens_a_way_back(tmp_path: Path) -> None:
    s = Many(tmp_path, (1,))
    s.r.gw.poll()
    s.ask("exit", 0, 1)
    assert s.sells(0) and _held(s, 0) > 0
    for _ in range(12):
        s.r.beat()
        s.r.gw.poll()
        s.r.clock.t += dt.timedelta(seconds=2)
        assert not _open(s)


def _renew(s: Many) -> None:
    """What a poll begins with, and nothing after it."""
    s.r.gw.lease.acquire()
    s.r.gw.database_lost.renewed()


def _held(s: Many, i: int) -> int:
    return s.bud.held(s.trades[i].trade_id)


@pytest.mark.parametrize("back", [None, 52.0], ids=["store away", "store back"])
@pytest.mark.parametrize("sell", ["rests", "fills", "refused"])
@pytest.mark.parametrize("full_from", ["cancel", "sell"])
def test_db3_with_every_window_used_up_from_one_call_on_the_trade_ends_flat_or_under_its_stop(
    tmp_path: Path, full_from: str, sell: str, back: float | None
) -> None:
    """Other traffic takes all that is left at the worst moment: once the stop's cancel, or the sell, has gone out."""
    s = Many(tmp_path, (1,), call_s=0.2)
    s.store.fail_s = 0.0
    full = False

    def after(name: str, real: Any) -> Any:
        def call(*a: Any, **k: Any) -> Any:
            nonlocal full
            if full:
                s.use_up()
            a_sell = name == "place" and a[0].type == "limit"
            if a_sell and sell == "refused":
                full = True
                raise BrokerRejected(422, "refused")
            out = real(*a, **k)
            full = full or (a_sell if full_from == "sell" else name == "cancel")
            if a_sell and sell == "fills":
                s.r.b.fill(a[0].client_order_id, str(a[0].limit_price))
            return out

        return call

    s.lose()
    for name in ("cancel", "place", "position", "get"):
        setattr(s.r.b, name, after(name, getattr(s.r.b, name)))
    if back is not None:
        s.at = [(back, lambda: setattr(s.store, "down", False))]
    since, bare = None, 0.0
    end = s.r.clock().timestamp() + CUT_OFF_S + 10
    while s.r.clock().timestamp() < end:
        s.poll()
        now = s.r.clock().timestamp()
        covered = s.r.b.held_qty(OCCS[0]) == 0 or s.stop_of(0) or s.sells(0)
        since = None if covered else (since or now)
        bare = max(bare, now - since if since else 0.0)
    assert bare < 10 and full
    assert s.r.b.held_qty(OCCS[0]) == 0 if sell == "fills" else s.under_stops()
    s.run_for(WINDOW_S)
    assert s.r.b.held_qty(OCCS[0]) == 0 or s.under_stops()


@pytest.mark.parametrize("free", [0, 10, 12, 13, 14, 40])
def test_db3_the_store_back_another_trades_exit_waits_under_its_stop_or_holds_every_call(
    tmp_path: Path, free: int
) -> None:
    """The first trade's sell of the outage still works, and the second one gets its engine's exit with `free` calls
    left. It holds the way back too: with room for all of it the exit goes, without it the stop stays, and the exit goes
    out as the minute's calls come back. With 10 to 12 calls free it waits where it would not on an ordinary day."""
    s = Many(tmp_path, (1, 1), call_s=0.2)
    s.store.fail_s = 0.0
    s.lose()
    s.store.down = False
    s.ask("exit", 0, 1)
    s.store.down = True
    _renew(s)
    s.store.down = False
    _renew(s)
    assert s.sells(0) and _open(s)
    s.use_up(free)
    held: list[int] = []
    real, stop = s.r.b.cancel, s.trades[1].stop_broker_id
    s.r.b.cancel = lambda i, *a, **k: held.append(_held(s, 1)) or real(i, *a, **k) if i == stop else real(i, *a, **k)  # type: ignore[method-assign, func-returns-value]
    start = s.r.clock().timestamp()
    s.ask("exit", 1, 1)
    if free >= 13:
        assert s.sells(1) and held and held[0] >= 8  # the cancel's own call is taken: the other eight are held
        return
    while not s.sells(1):
        assert s.stop_of(1) == 1 and not held
        assert s.r.clock().timestamp() - start < 80
        s.poll()
        s.ask("exit", 1, 1)
    assert held[0] >= 4  # by now the first sell has ended, and the exit is that of an ordinary day
