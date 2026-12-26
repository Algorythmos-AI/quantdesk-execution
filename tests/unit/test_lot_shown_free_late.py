"""LF-1: the broker shows a lot as free only some seconds after it has confirmed the cancel of the stop that held it.

A close cancels the stop, reads the position and sells what the broker calls free. With the lot not free yet, the stop
went back at once and took the lot again, so no close ever sold. Now a close whose stop is known to have ended by its
own order's answer reads the position again: for 3 s, and for 8 s at the two tries after its first, with calls nobody
holds. The sell still waits for the broker to call the lot free."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.night import ENGINES, Lots, PatientRig, Uncovered, sells, wakes
from quantdesk_execution import quiet
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import place_pool
from quantdesk_execution.broker.base import BrokerRejected, RateLimited, TransportError
from quantdesk_execution.broker.budget import BudgetExhausted, RateBudget
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from unit.test_database_lost import Sim

ENGINE = "options_clone"
OCC = "ABC261231C00020000"
OTHER = "ABC261231C00021000"
PAGE = "EXIT_LOTS_NOT_FREE"
EVER = 1e9
READS = ("account", "positions", "open_orders", "get", "get_by_client_id")
WHO = ["exit", "kill", "session"]


class Scene:
    """One option trade under its stop, at a broker that calls a lot free `late` seconds after it became so. Every call
    takes `call_s` and counts in the real call budget; a cancel lands `land` seconds after it was asked. `strict`: a sell
    for more than is free is refused; `shown`: more than it calls free, too. A sell fills a moment after it was sent."""

    def __init__(
        self,
        tmp: Path,
        *,
        late: float,
        land: float = 0.0,
        who: str = "exit",
        broker: str = "strict",
        call_s: float = 0.1,
        qty: int = 1,
        fills: bool = True,
        others: int = 0,
    ) -> None:
        at = dt.time(15, 40) if who == "session" else dt.time(10, 30)
        self.r = r = PatientRig(tmp, now=dt.datetime.combine(dt.date(2026, 12, 22), at, tzinfo=ET))
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
        self.who, self.late, self.land, self.call_s = who, late, land, call_s
        self.t = self.buy(OCC, qty)
        self.others = [self.buy(f"ABC261231C000{22 + i}000", 1) for i in range(others)]
        r.b.holds_lots_back = broker != "lax"
        self.shown = broker == "shown"
        self.budget = RateBudget(monotonic=lambda: r.clock().timestamp())
        r.b.budget = self.budget  # type: ignore[attr-defined]
        self.free: dict[str, list[tuple[float, int]]] = {}  # a symbol -> (since when, lots free)
        self.due: list[tuple[float, str]] = []
        self.calls: list[tuple[float, str, str, bool]] = []  # when, what, of which symbol, sent (or refused by us)
        self.on_call: Callable[[str], None] = lambda what: None
        self.on_position: Callable[[str], None] = lambda symbol: None
        real = r.b.positions
        r.b.positions = lambda: [self._as_shown(p) for p in real()]  # type: ignore[method-assign]
        rows = r.b.positions
        r.b.position = self._call(  # type: ignore[method-assign]
            "position", lambda s: next((p for p in rows() if p.symbol == s), None)
        )
        for n in (*READS, "place", "cancel"):
            setattr(r.b, n, self._call(n, getattr(r.b, n)))
        r.clock.on_sleep.append(self.tick)
        if fills:
            r.fill_sells_when_sleeping(OCC)
        self.lots, self.bare = Lots(r), Uncovered(r, OCC)
        self.start = r.clock()
        self.polls: list[float] = []  # how long each took
        self.answers: list[Any] = []

    def buy(self, occ: str, qty: int) -> Trade:
        r = self.r
        r.clock.sleep(1)
        r.quotes.set(occ, "1.95", "2.05")
        doc = r.intent(engine=ENGINE, option=True, occ=occ, qty=qty, limit=2.0, stop=1.5, max_loss=1000, ttl=120)
        res = r.submit(doc)
        assert res.status == "accepted", res.codes
        t = r.trade(doc)
        r.b.fill(t.entry_cid, "2.00")
        r.gw.poll()
        assert t.held == qty and len(r.b.resting_stops(occ)) == 1
        return t

    @property
    def at(self) -> float:
        return (self.r.clock() - self.start).total_seconds()

    # ---- the broker
    def _really_free(self, symbol: str) -> int:
        held = self.r.b.held_qty(symbol)
        return max(held - sum(x.qty - x.filled for x in self.r.b.working(symbol) if x.status != "held"), 0)

    def tick(self) -> None:
        """What has landed by now, and what is free since when."""
        now = self.r.clock().timestamp()
        for x in [x for x in self.due if x[0] <= now]:
            self.due.remove(x)
            self.r.b._cancel_now(self.r.b.orders[x[1]])
        for symbol in self.r.b.pos:
            log, n = self.free.setdefault(symbol, []), self._really_free(symbol)
            if not log or log[-1][1] != n:
                log.append((now, n))

    def shown_free(self, symbol: str) -> int:
        """The fewest lots that were free at any moment of the last `late` seconds."""
        self.tick()
        since, log = self.r.clock().timestamp() - self.late, self.free.get(symbol, [])
        before = [n for at, n in log if at <= since][-1:]
        return min([*before, *(n for at, n in log if at > since)], default=0)

    def _as_shown(self, p: Any) -> Any:
        return dataclasses.replace(p, qty_available=min(self.shown_free(p.symbol), p.qty))

    def _call(self, name: str, real: Any) -> Any:
        def call(*a: Any, **k: Any) -> Any:
            rec = self.r.b.orders.get(a[0]) if name in ("cancel", "get") else None
            pool: Any = "routine"
            what, symbol = name, rec.symbol if rec is not None else ""
            if name == "place":
                what, symbol, pool = f"place {a[0].type}", a[0].symbol, place_pool(a[0])
            elif name == "cancel":
                pool = "cancel" if k.get("protective", True) else "entry_cancel"
            elif name.startswith("get"):
                pool = "priority" if k.get("priority") else "lookup"
            elif name == "position":
                symbol, pool = a[0], "protect"
            try:
                self.budget.take(pool)
            except BudgetExhausted as e:
                self.calls.append((self.at, what, symbol, False))
                if name in ("place", "cancel"):
                    raise RateLimited("local budget") from e
                raise TransportError("RATE_BUDGET") from e
            self.r.clock.sleep(self.call_s)
            self.tick()
            self.calls.append((self.at, what, symbol, True))
            self.on_call(what)
            if name == "position":
                self.on_position(symbol)
            if name == "cancel" and self.land and rec is not None and statuses.can_fill(rec.status):
                self.due.append((self.r.clock().timestamp() + self.land, a[0]))
                return None
            if name == "place" and a[0].side == "sell" and self.shown and a[0].qty > self.shown_free(symbol):
                raise BrokerRejected(403, "insufficient qty available for order (requested: 1, available: 0)")
            out = real(*a, **k)
            self.tick()
            return out

        return call

    # ---- the closers
    def ask(self, qty: int = 1, occ: str = OCC) -> Any:
        doc = self.r.intent("exit", engine=ENGINE, option=True, occ=occ, qty=qty, limit=1.9, stop=None, reason="TARGET")
        self.answers.append(self.r.submit(doc))
        return self.answers[-1]

    def begin(self) -> None:
        if self.who == "kill":
            self.r.kill(3, ENGINE)
        elif self.who == "session":
            self.r.clock.t = self.r.clock.t.astimezone(ET).replace(hour=15, minute=49, second=59)
            self.start = self.r.clock()

    def poll(self) -> None:
        for e in ENGINES:
            self.r.gw.heartbeat(e)
        for occ in [OCC, *(t.symbol for t in self.others)]:
            self.r.quotes.set(occ, "1.95", "2.05")
        at = self.at
        self.r.gw.poll()
        self.polls.append(self.at - at)
        self.r.clock.sleep(2)

    def run(self, seconds: float, *, until_sold: bool = True) -> None:
        """An engine's exit is posted again every 10 s while the trade is open; the gateway's own closers go by the poll."""
        end, again = self.at + seconds, self.at
        while self.at < end and not (until_sold and not self.t.active):
            if self.who == "exit" and self.at >= again and self.t.state == "open":
                self.ask(self.t.held)
                again = self.at + 10
            self.poll()

    # ---- what was seen
    def sent(self, what: str, symbol: str = OCC) -> list[float]:
        return [at for at, w, s, ok in self.calls if ok and w == what and s == symbol]

    @property
    def tries(self) -> int:
        """How often its stop was taken away."""
        return len(
            {x.id for x in self.r.b.orders.values() if x.symbol == OCC and x.status == "canceled" and "stop" in x.type}
        )

    @property
    def looked(self) -> float:
        """The longest time from the start of the first to the end of the last of the reads that sized one sell."""
        longest, first = 0.0, None
        for at, what, symbol, _ in self.calls:
            if symbol != OCC or what != "position":
                first = None
                continue
            first = at - self.call_s if first is None else first
            longest = max(longest, at - first)
        return longest

    def pages(self, code: str) -> int:
        return self.r.pages.count(f"{code}_T{self.t.page_no}")

    def codes(self) -> list[str]:
        return [str(n[1]) for n in self.t.notes]


def _of_lots(t: Trade) -> list[tuple[Any, int]]:
    return [(took, looks) for _, took, looks in t.lot_waits]


@pytest.mark.parametrize("broker", ["strict", "lax", "shown"])
@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("land", [0.0, 1.0, 8.0])
@pytest.mark.parametrize("late", [0.0, 0.05, 0.5, 1.0, 2.0, 3.0, 5.0])
def test_lf1_a_lot_shown_free_up_to_5_s_late_is_sold_at_the_second_try_at_the_latest(
    tmp_path: Path, late: float, land: float, who: str, broker: str
) -> None:
    s = Scene(tmp_path, late=late, land=land, who=who, broker=broker)
    s.begin()
    s.run(120)
    assert s.t.held == 0 and len(sells(s.r, OCC)) == 1
    assert s.tries <= 2 and not s.lots.oversold
    assert s.looked <= 8.0
    waits = _of_lots(s.t)
    assert len(waits) == s.tries and isinstance(waits[-1][0], float)
    if late <= 0.05:  # free at the first read: nothing is done that was not done before
        assert waits == [(pytest.approx(0.1), 0)]
    assert PAGE not in s.r.pages


@pytest.mark.parametrize("broker", ["strict", "lax", "shown"])
@pytest.mark.parametrize("who", WHO)
@pytest.mark.parametrize("land", [0.0, 1.0, 8.0])
@pytest.mark.parametrize("late", [20.0, EVER])
def test_lf1_a_lot_that_stays_held_is_paged_once_and_covered_as_before(
    tmp_path: Path, late: float, land: float, who: str, broker: str
) -> None:
    s = Scene(tmp_path, late=late, land=land, who=who, broker=broker)
    s.begin()
    s.run(150)
    assert s.pages(PAGE) == 1 and s.codes().count(PAGE) == 1
    assert s.looked <= 8.0 and not s.lots.oversold
    seen = _of_lots(s.t)
    assert [took for took, _ in seen[:2]] == ["not free", "not free"]
    if broker != "shown":  # the stop that went back is taken away again: only then it looks again
        long = [i for i, (_, looks) in enumerate(seen) if looks > 6]
        assert long in ([1, 2], [1])  # the third may find the minute's calls used up
        assert s.t.rerests == 0 and "LATCH_UNPROTECTED" not in s.r.pages
        assert s.bare.longest <= (10.0 if land < 8.0 else 16.0)  # with 8 s an engine's exit has its 15 s hold before
    if late == EVER:
        assert sells(s.r, OCC) == [] and s.t.held == 1


# ---- the edges of the looking ------------------------------------------------------------------------------------
@pytest.mark.parametrize("call_s", [0.1, 1.0, 3.0])
@pytest.mark.parametrize("land", [0.0, 1.0, 8.0])
@pytest.mark.parametrize("who", WHO)
def test_lf1_no_try_looks_for_more_than_8_s_however_slow_the_broker(
    tmp_path: Path, who: str, land: float, call_s: float
) -> None:
    s = Scene(tmp_path, late=EVER, land=land, who=who, call_s=call_s)
    s.begin()
    s.run(200)
    before = call_s if land else 0.0  # a stop that ended between two polls: its close first asks what is held
    assert s.tries >= 2 and s.looked <= 8.0 + before and sells(s.r, OCC) == []
    assert not s.lots.oversold


@pytest.mark.parametrize("call_s", [1.0, 3.0])
@pytest.mark.parametrize("who", WHO)
def test_lf1_a_slow_broker_sells_at_the_second_try_too(tmp_path: Path, who: str, call_s: float) -> None:
    s = Scene(tmp_path, late=5.0, who=who, call_s=call_s)
    s.begin()
    s.run(200)
    assert s.t.held == 0 and s.tries <= 2 and s.looked <= 8.0


def _no_lot(s: Scene, tries: int = 1) -> None:
    """So many tries in a row that found no lot free."""
    for _ in range(tries):
        before = s.t.lot_tries
        s.ask()
        assert s.t.lot_tries == before + 1 and s.t.state == "open"


def test_lf1_the_first_try_ends_with_the_polls_time(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=EVER)
    s.on_call = lambda what: s.r.clock.sleep(3.2) if what == "cancel" else None
    _no_lot(s)
    assert 0 < s.t.lot_waits[-1][2] < 4  # with a cancel that is answered at once it is 4 looks


def test_lf1_a_clock_set_back_does_not_make_it_look_for_ever(tmp_path: Path) -> None:
    """The count of looks ends it, too: 6, then 16 at two tries, then 6 again."""
    s = Scene(tmp_path, late=EVER)
    at = s.r.clock.t

    def back(_: str) -> None:
        s.r.clock.t = at

    s.on_position = back
    for n in range(5):
        at += dt.timedelta(minutes=n)
        s.r.clock.t = at
        s.ask()
    assert [looks for _, _, looks in s.t.lot_waits] == [6, 16, 16, 6, 6]


@pytest.mark.parametrize(("leave", "looks"), [(0, 0), (2, 0), (3, 1), (5, 3)])
def test_lf1_a_look_takes_no_call_that_is_held_and_leaves_two(tmp_path: Path, leave: int, looks: int) -> None:
    s = Scene(tmp_path, late=EVER)
    asked: list[int] = []

    def use_up(symbol: str) -> None:
        if len(asked) == 1:  # the read that sizes the sell: other traffic has taken the calls meanwhile
            now = s.budget._t()
            for w, keep in ((s.budget._w["routine"], 0), (s.budget._w["protect"], leave)):
                w.calls = [now] * max(w.limit - w.held - keep, 0)
        asked.append(1)

    s.on_position = use_up
    s.ask()
    assert s.t.lot_waits[-1][1:] == ["not free", looks]
    assert len(s.r.b.resting_stops(OCC)) == 1  # with the call held for it
    assert "SELL_NO_FRESH_POSITION" not in s.r.pages


def _during(s: Scene, what: Callable[[], None], look: int = 2) -> None:
    """`what` happens right before the answer of a try's `look`-th look."""
    reads: list[int] = []

    def seen(symbol: str) -> None:
        reads.append(1)
        if len(reads) == 2 + look:  # the read before the cancel, the one after it, and the looks
            what()

    s.on_position = seen


def test_lf1_the_stop_that_filled_after_all_is_booked_and_nothing_is_sold(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=5.0)
    stop = s.r.b.orders[s.t.stop_broker_id]

    def filled() -> None:
        stop.status = "accepted"
        s.r.b.fill(stop.id, "1.50")
        s.r.gw.on_trade_update(TradeUpdate("fill", s.r.b.view(stop), stop.avg, 1, 0, "x", ""))

    _during(s, filled)
    s.ask()
    assert sells(s.r, OCC) == [] and s.pages("EXIT_POSITION_SHORTFALL") == 1
    s.run(60, until_sold=False)
    assert s.t.held == 0 and s.t.state == "closed" and sells(s.r, OCC) == [] and s.r.b.held_qty(OCC) == 0


def test_lf1_a_lot_taken_by_hand_while_it_looks_is_the_shortfall_as_before(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=5.0)

    def taken() -> None:
        s.r.b.pos[OCC][0] = 0

    _during(s, taken)
    s.ask()
    assert s.pages("EXIT_POSITION_SHORTFALL") == 1 and "EXIT_NOTHING_AVAILABLE" not in s.codes()
    s.run(30)
    assert sells(s.r, OCC) == [] and not s.r.b.resting_stops(OCC)


def test_lf1_a_look_that_gets_no_answer_ends_it_as_the_first_read_does(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=5.0)

    def dead() -> None:
        raise TransportError("read timeout")

    _during(s, dead)
    s.ask()
    assert s.pages("SELL_NO_FRESH_POSITION") == 1 and sells(s.r, OCC) == []
    assert len(s.r.b.resting_stops(OCC)) == 1


@pytest.mark.parametrize("hidden", [False, True])
@pytest.mark.parametrize("who", WHO)
def test_lf1_another_order_really_holds_the_lot(tmp_path: Path, who: str, hidden: bool) -> None:
    """An order that is not ours takes the lot the moment our stop is gone, and our stop cannot rest then. Whether the
    broker lists it or not: nothing is sold beside it, and it is said."""
    s = Scene(tmp_path, late=0.0, who=who, fills=False)
    b, real = s.r.b, s.r.b._cancel_now

    def grab(r: Any) -> None:
        real(r)
        if "x-1" not in b.orders:
            b.orders["x-1"] = dataclasses.replace(
                r, id="x-1", cid="by-hand", type="limit", limit=Decimal("9"), status="new", hidden=hidden
            )

    b._cancel_now = grab  # type: ignore[method-assign]
    s.begin()
    s.run(60)
    assert [x.id for x in sells(s.r, OCC)] == ["x-1"] and not s.lots.oversold and s.t.held == 1
    assert s.pages(PAGE) == 1


def test_lf1_an_order_known_to_work_on_the_symbol_is_not_waited_for(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=EVER)
    s.r.b.orders["x-1"] = dataclasses.replace(
        s.r.b.orders[s.t.stop_broker_id], id="x-1", cid="by-hand", type="limit", side="buy"
    )
    s.poll()  # it is in the view now
    s.ask()
    assert s.t.lot_waits[-1][1:] == ["not free", 0]


def test_lf1_a_stop_gone_by_the_views_alone_is_not_waited_for(tmp_path: Path) -> None:
    """No lookup of the stop answers after its cancel. The lists no longer show it and call the lot free: that ends it,
    but not by its own word, and the read of the one position says that the lot is held."""
    s = Scene(tmp_path, late=EVER, who="kill")
    real, rows, own = s.r.b.get, s.r.b.positions, s.t.stop_broker_id

    def get(oid: str, **k: Any) -> Any:
        if oid == own and s.r.b.orders[own].status == "canceled":
            raise TransportError("lookup timeout")
        return real(oid, **k)

    s.r.b.get = get  # type: ignore[method-assign,assignment]
    s.r.b.positions = lambda: [  # type: ignore[method-assign]
        dataclasses.replace(p, qty_available=s._really_free(p.symbol)) for p in rows()
    ]
    s.begin()
    for _ in range(40):
        s.poll()
        if s.t.lot_waits:
            break
    assert s.t.lot_waits[0][1:] == ["not free", 0]


def test_lf1_of_two_lots_one_free_nothing_is_waited_for(tmp_path: Path) -> None:
    """As before: what is free is sold, the rest follows."""
    s = Scene(tmp_path, late=0.0, qty=2)
    s.shown_free = lambda symbol: min(s._really_free(symbol), 1)  # type: ignore[method-assign]
    s.ask(2)
    assert s.t.lot_waits[0][2] == 0 and sells(s.r, OCC)[0].qty == 1 and s.t.lot_tries == 0
    called = [w for _, w, symbol, _ in s.calls if symbol == OCC]
    assert called[: called.index("place limit")].count("position") == 2  # one before the cancel, one after it


@pytest.mark.parametrize("broker", ["strict", "shown"])
def test_lf1_an_exit_a_second_after_the_buy_filled_sells_once_the_lot_is_free(tmp_path: Path, broker: str) -> None:
    """The broker calls the bought lot free 5 s after the buy filled, whatever is asked meanwhile."""
    s = Scene(tmp_path, late=0.0, broker=broker)
    bought = s.at - 1.0
    s.shown_free = lambda symbol: s._really_free(symbol) if s.at - bought >= 5.0 else 0  # type: ignore[method-assign]
    s.run(60)
    assert s.t.held == 0 and s.tries <= 2 and len(sells(s.r, OCC)) == 1 and s.sent("place limit")[0] <= 20.0


# ---- the count of tries, the page and the figure -----------------------------------------------------------------
@pytest.mark.parametrize("restart", [False, True])
def test_lf1_the_stop_that_goes_back_and_a_restart_keep_the_count(tmp_path: Path, restart: bool) -> None:
    s = Scene(tmp_path, late=EVER)

    def again() -> None:
        if restart:
            s.r.restart()
            s.t = s.r.oms.trades[s.t.trade_id]

    _no_lot(s)
    s.poll()
    assert len(s.r.b.resting_stops(OCC)) == 1
    again()
    s.poll()
    assert s.t.lot_tries == 1 and s.pages(PAGE) == 0
    _no_lot(s)
    assert s.t.lot_waits[-1][2] > 6 and s.pages(PAGE) == 1
    again()
    s.poll()
    _no_lot(s, 2)
    assert [looks > 6 for _, _, looks in s.t.lot_waits] == [False, True, True, False]
    assert s.pages(PAGE) == 1  # once a trade


def test_lf1_a_sell_the_broker_took_ends_the_count_and_a_refused_one_does_not(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=EVER, fills=False)
    _no_lot(s)
    s.late = 0.0

    def refuse(what: str) -> None:
        if what == "place limit":
            raise BrokerRejected(422, "no")

    s.on_call = refuse
    s.ask()
    assert "EXIT_REFUSED_BY_BROKER" in s.codes() and s.t.lot_tries == 1
    s.on_call = lambda what: None
    s.poll()
    s.ask()  # taken, not filled: called back after its 10 s, and the stop rests again
    assert s.t.lot_tries == 0
    s.run(20, until_sold=False)
    while s.t.state != "open" or not s.r.b.resting_stops(OCC):
        s.poll()
    s.late = EVER
    _no_lot(s)
    assert s.t.lot_waits[-1][2] <= 6 and s.pages(PAGE) == 0


def test_lf1_a_broker_that_gets_quicker_after_three_tries_is_still_sold_to(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=EVER)
    _no_lot(s, 3)
    s.late = 1.0
    s.ask()
    assert s.t.held == 0 and s.tries == 4 and s.t.lot_waits[-1][1:] == [pytest.approx(1.3), 2]


def test_lf1_a_long_try_that_only_waited_for_its_turn_is_not_used_up(tmp_path: Path) -> None:
    """Another trade had this poll's long look, at every one of its tries so far: the next one still looks for 8 s."""
    s = Scene(tmp_path, late=5.0)
    s.r.oms._look_turns["another"] = s.r.clock() + dt.timedelta(minutes=5)
    _no_lot(s, 2)
    s.ask()
    s.ask()
    assert s.t.lot_tries == 2 and [looks > 6 for _, _, looks in s.t.lot_waits] == [False] * 4
    assert s.pages(PAGE) == 1
    del s.r.oms._look_turns["another"]
    s.ask()
    assert s.t.held == 0


def test_lf1_the_page_rings_in_the_quiet_hours() -> None:
    assert PAGE in quiet.NOT_CLOSED and {PAGE} <= quiet.RINGS and wakes(PAGE)


@pytest.mark.parametrize("who", ["exit", "kill"])
def test_lf1_the_later_alarms_still_come(tmp_path: Path, who: str) -> None:
    s = Scene(tmp_path, late=EVER, who=who)
    told: dict[str, float] = {}

    def heard(what: str) -> None:
        for p in s.r.pages:
            told.setdefault(p, s.at)

    s.on_call = heard
    s.begin()
    s.run(330)
    assert told[PAGE] < 40
    assert 295 <= told["LATCH_EXIT_NOT_FLAT" if who == "exit" else "FLATTEN_NOT_FLAT"] <= 320


def test_lf1_every_exit_leaves_its_figure_on_the_trades_file_and_in_the_log(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=0.0)
    s.ask()
    doc = json.loads((s.r.data / "trades" / f"{s.t.trade_id}.json").read_text(encoding="utf-8"))
    ((at, took, looks),) = doc["lot_waits"]
    assert dt.datetime.fromisoformat(at).tzinfo is not None and (took, looks) == (0.1, 0)
    assert ("exit_lots_free", {"trade_id": s.t.trade_id, "seconds": 0.1, "looks": 0}) in s.r.logs


def test_lf1_the_figure_is_no_write_of_its_own_and_no_log_or_full_disk_stops_the_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writes, calls = [], []
    for n, plain in enumerate((False, True)):
        s = Scene(tmp_path / str(n), late=0.0)
        if plain:
            monkeypatch.setattr(s.r.oms, "_lots_waited_for", lambda t, fresh, *a: fresh)
        real, count = s.r.oms.store.save, [0]

        def save(t: Trade, real: Any = real, count: list[int] = count) -> None:
            count[0] += 1
            real(t)

        monkeypatch.setattr(s.r.oms.store, "save", save)
        s.ask()
        assert len(sells(s.r, OCC)) == 1
        writes.append(count[0])
        calls.append([*s.calls, s.at, [(x.type, x.qty, x.status) for x in s.r.b.orders.values()], s.t.notes])
    assert writes[0] == writes[1]
    assert calls[0] == calls[1]  # a lot free at the first read: the same calls, orders, notes and times as without it

    def broken(*a: Any, **k: Any) -> None:
        raise OSError("no space left")

    s = Scene(tmp_path / "full", late=1.0)
    monkeypatch.setattr(s.r.oms.store, "save", broken)
    monkeypatch.setattr(s.r.oms, "log", broken)
    s.ask()
    assert len(sells(s.r, OCC)) == 1


@pytest.mark.parametrize("value", [None, "x", 3, {}, [1, None, "x"], [["a"]]])
def test_lf1_a_trade_file_without_the_figure_or_with_a_damaged_one_loads_and_closes(tmp_path: Path, value: Any) -> None:
    s = Scene(tmp_path, late=0.0)
    f = s.r.data / "trades" / f"{s.t.trade_id}.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    del doc["lot_waits"], doc["lot_tries"]
    if value is not None:
        doc |= {"lot_waits": value, "lot_tries": value}
    f.write_text(json.dumps(doc), encoding="utf-8")
    s.r.restart()
    s.t = s.r.oms.trades[s.t.trade_id]
    s.poll()
    assert len(s.r.b.resting_stops(OCC)) == 1 and s.t.lot_tries == (value if value == 3 else 0)
    s.ask()
    assert len(sells(s.r, OCC)) == 1


# The fields of a trade's file in the version before (06194b5). Its loader keeps these and drops every other one; its
# next save writes these alone. docs/tests.md says how the same is run on that version itself.
FIELDS_BEFORE = """
    trade_id engine asset_class symbol underlying date qty entry_cid entry_limit stop_price stop_limit ttl_s
    entry_sent_at state filled_qty avg_entry sells stop_cid stop_broker_id stop_is_leg group_id exit_cids
    protect_cids rerests protect_given_up h1_started_at exit_hold_stop exit_hold_until stop_deferred
    stop_move_cancel stop_move_tries stop_move_retry_at stop_move_since stop_move_paged stop_moves exit_reason
    flatten_deferred_since halt_unknown_since give_up_at stop_crossed_at flatten_attempts exit_sent_at sell_refusals
    sell_blocked blocked_try_at page_no slip_checked protected_at rerest_due notes
"""
BEFORE = FIELDS_BEFORE.split()


def test_lf1_the_version_before_reads_the_trades_file_and_this_one_reads_its_file_again(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=EVER)
    s.ask()  # one try, no lot free: the count and the figure are on the file, and the stop rests again
    f = s.r.data / "trades" / f"{s.t.trade_id}.json"
    text = f.read_text(encoding="utf-8")
    doc = json.loads(text)
    assert text == json.dumps(doc, indent=1, sort_keys=True)
    ((at, took, looks),) = doc["lot_waits"]
    assert type(doc["lot_tries"]) is int and doc["lot_tries"] == 1
    assert dt.datetime.fromisoformat(at).tzinfo is not None and took == "not free" and type(looks) is int
    # there: every field it knows is in the file, in the form it writes itself, and the new ones are dropped
    assert not {"lot_tries", "lot_waits"} & set(BEFORE) and set(BEFORE) <= set(doc)
    kinds = {k: type(doc[k]).__name__ for k in BEFORE}
    prices = ("entry_limit", "stop_price", "stop_limit", "avg_entry", "stop_deferred")
    assert all(kinds[k] in ("str", "NoneType") for k in prices)
    assert {k for k in BEFORE if kinds[k] == "list"} == {"exit_cids", "protect_cids", "notes"}
    assert {k for k in BEFORE if kinds[k] == "dict"} == {"sells", "stop_moves"}
    f.write_text(json.dumps({k: doc[k] for k in BEFORE}, indent=1, sort_keys=True), encoding="utf-8")
    # and back: nothing it kept is changed, the count starts again, the stop still rests, and a lot now free is sold
    (back,) = s.r.oms.store.load_all()
    assert {k: getattr(back, k) for k in BEFORE} == {k: getattr(s.t, k) for k in BEFORE}
    assert (back.lot_tries, back.lot_waits) == (0, [])
    s.r.restart()
    s.t, s.late = s.r.oms.trades[s.t.trade_id], 0.0
    s.poll()
    assert s.t.held == 1 and [x.id for x in s.r.b.resting_stops(OCC)] == [s.t.stop_broker_id]
    s.ask()
    assert len(sells(s.r, OCC)) == 1


def test_lf1_a_trades_file_keeps_the_last_twenty(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=0.0)
    s.t.lot_waits = [["", 0.0, i] for i in range(20)]
    s.ask()
    assert len(s.t.lot_waits) == 20 and s.t.lot_waits[0][2] == 1


# ---- a poll that looks for 8 s -----------------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["kill", "session"])
def test_lf1_one_trade_a_poll_looks_past_its_time_and_the_others_have_their_turn(tmp_path: Path, who: str) -> None:
    s = Scene(tmp_path, late=5.0, who=who, others=2)
    for t in s.others:
        s.r.fill_sells_when_sleeping(t.symbol)
    s.begin()
    s.run(60, until_sold=False)
    assert [t.held for t in [s.t, *s.others]] == [0, 0, 0]
    assert max(s.polls) <= 10.0  # with every one of them at its long look it would be 17 s


def test_lf1_one_that_waits_for_its_turn_and_does_not_come_again_is_passed_over(tmp_path: Path) -> None:
    s = Scene(tmp_path, late=EVER, others=1)
    oms, t, other = s.r.oms, s.t, s.others[0]
    oms.deadline = s.r.clock()
    assert oms._looks_past_the_poll(t) and not oms._looks_past_the_poll(other)
    oms.deadline = s.r.clock() + dt.timedelta(seconds=1)  # the next poll: it is the other's turn
    assert not oms._looks_past_the_poll(t) and oms._looks_past_the_poll(other)
    oms.deadline = s.r.clock() + dt.timedelta(seconds=2)
    assert not oms._looks_past_the_poll(other)  # now the first one's
    s.r.clock.sleep(31)
    assert oms._looks_past_the_poll(other)


@pytest.mark.parametrize("call_s", [0.1, 1.0, 3.0])
@pytest.mark.parametrize("who", ["exit", "kill"])
def test_lf1_the_long_look_trips_nothing_and_a_kill_is_taken_up_after_it(
    tmp_path: Path, who: str, call_s: float
) -> None:
    """What the looking does to the rest of the service: the age of the broker's view, the lease, the clock's reading,
    and a kill that is written while it looks."""
    s = Scene(tmp_path, late=5.0, who=who, call_s=call_s, others=1)
    other = s.others[0]
    leases, killed = [0.0], list[float]()

    def look(symbol: str) -> None:
        leases.append(s.r.gw.lease.renewal_age_s() or 0.0)
        if who == "exit" and s.tries == 1 and not killed:
            s.r.kill(3, ENGINE)
            killed.append(s.at)

    s.on_position = look
    s.begin()
    s.run(120)
    assert s.t.held == 0
    s.run(60, until_sold=False)
    said = " ".join(s.r.pages)
    for code in ("BROKER_VIEW_STALE", "BLIND_EXITS", "CLOCK_SKEW", "LEASE", "BROKER_CLOCK"):
        assert code not in said
    assert max(leases) <= 60.0  # of the 110 s for which it may close without the store
    if who == "exit":
        first = min(at for at, w, symbol, _ in s.calls if w == "cancel" and symbol == other.symbol)
        assert killed and first - killed[0] <= 8.0 + 2.0 + 20 * call_s


# ---- the lease store is lost (DB-3) ------------------------------------------------------------------------------
def _slow_to_free(s: Sim, late: float) -> list[float]:
    """The one-position read calls the lot free `late` seconds after the last stop that held it. Returned: when each
    such read was made."""
    real, held, asked = s.r.b.position, [s.age], list[float]()

    def position(symbol: str) -> Any:
        p = real(symbol)
        asked.append(s.age)
        return p if p is None or s.age - held[0] >= late else dataclasses.replace(p, qty_available=0)

    ended = s.r.b._cancel_now

    def cancel_now(r: Any) -> None:
        held[0] = s.age
        ended(r)

    s.r.b.position = position  # type: ignore[method-assign]
    s.r.b._cancel_now = cancel_now  # type: ignore[method-assign]
    return asked


@pytest.mark.parametrize("ask_at", [None, 30.0, 44.0, 58.0, 60.0, 62.0, 64.0, 66.0, 68.0])
@pytest.mark.parametrize("late", [3.0, 5.0, EVER])
def test_lf1_with_the_database_lost_it_looks_only_while_a_sell_could_be_undone(
    tmp_path: Path, late: float, ask_at: float | None
) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    asked = _slow_to_free(s, late)
    s.lose()
    asked.clear()
    if ask_at is not None:
        doc = s.r.intent("exit", engine=ENGINE, option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
        s.t.lot_tries = 1  # its next look is the long one
        s.at.append((ask_at, lambda: s.r.submit(doc)))
    cut = s.r.gw.database_lost.cut_off_s()
    s.run(108)
    assert asked and max(asked) <= cut  # after that no sell may go out: it would only leave the lot without its stop
    assert s.t.held == 0 or s.stop_rests()
    assert s.t.held == 0 or max(s.sent("place", "stop")) <= cut + 1.0
    assert sum(x.qty for x in s.r.b.orders.values() if x.type == "limit" and x.side == "sell") <= 1


def test_lf1_a_flattens_looks_leave_it_every_call_it_holds(tmp_path: Path) -> None:
    """Kill 3 closes with the calls it holds, more of them while the lease store is lost. Its looks use none."""
    s = Scene(tmp_path, late=EVER, who="kill")
    held: list[int] = []

    def seen(symbol: str) -> None:
        if len(held) == 1:  # the read that sizes the sell
            s.budget.reserve(s.t.trade_id, 9)
        held.append(s.budget.held(s.t.trade_id))

    s.on_position = seen
    s.begin()
    s.poll()
    assert s.t.lot_waits[0][2] >= 3 and set(held[1:5]) == {9}


@pytest.mark.parametrize("ago", [0.0, 30.0, 50.0])
@pytest.mark.parametrize("late", [5.0, EVER])
def test_lf1_the_database_lost_while_it_looks(tmp_path: Path, late: float, ago: float) -> None:
    """The store goes during a long look, `ago` seconds after its last good renewal."""
    s = Sim(tmp_path)
    s.sells_fill = True
    asked, real = _slow_to_free(s, late), s.r.b.position
    s.r.gw.poll()
    s.t.lot_tries = 1
    start = len(asked)

    def position(symbol: str) -> Any:
        if len(asked) == start + 3:
            s.store.down = True
        return real(symbol)

    s.r.b.position = position  # type: ignore[method-assign]
    s.r.clock.t += dt.timedelta(seconds=ago)
    s.r.submit(s.r.intent("exit", engine=ENGINE, option=True, qty=1, limit=1.9, stop=None, reason="TARGET"))
    assert s.store.down
    cut = s.r.gw.database_lost.cut_off_s()
    s.run(108)
    assert max(asked) >= 0 and all(at <= cut for at in asked[start:])
    assert s.t.held == 0 or s.stop_rests()
    assert s.t.held == (0 if late == 5.0 else 1)
    assert sum(x.qty for x in s.r.b.orders.values() if x.type == "limit" and x.side == "sell") <= 1
