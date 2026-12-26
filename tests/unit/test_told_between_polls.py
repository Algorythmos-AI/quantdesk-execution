"""DB-8: what the outbox knows a trade's orders sold is booked before a sell or a stop of the trade is decided. The stream,
a lookup or a send's own answer reaches the outbox at once; the trade had it from the next poll on. An engine's intent that
came first (a flatten after its own exit, an exit under a new id, a stop raise), or an exit whose own lookup found that the
stop had filled, worked on lots already sold: with positions that still showed them a second sell or a new stop went out."""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import quantdesk_execution
from doubles.fake_broker import Rec
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.risk.database_lost import FAILED_RENEWALS, START_S
from unit.test_database_lost import Sim
from unit.test_entry_price_shown import _rig
from unit.test_t1_t2_exit_and_restart import polls

LAX = pytest.mark.parametrize("lax", [True, False])
LATE = pytest.mark.parametrize("late", [0, 2, 5, 30])
PRICED = pytest.mark.parametrize("priced", [True, False])
FIRST = pytest.mark.parametrize("first", ["exit", "stop"])
THEN = pytest.mark.parametrize("then", ["exit", "flatten", "raise"])


def late_positions(r: Rig, late: float) -> None:
    """For `late` seconds the broker's positions stay as they are now, every lot of them free."""
    b, till = r.b, r.clock().timestamp() + late
    old = [dataclasses.replace(p, qty_available=p.qty) for p in b.positions()]
    one, every = b.position, b.positions

    def position(symbol: str) -> Any:
        now = r.clock().timestamp()
        return next((p for p in old if p.symbol == symbol), None) if now < till else one(symbol)

    b.position = position  # type: ignore[method-assign]
    b.positions = lambda: old if r.clock().timestamp() < till else every()  # type: ignore[method-assign]


class Told(Sim):
    """A trade of `held` lots. Its engine's exit works, or its stop rests, and fills after the poll. The positions show it
    `late` seconds afterwards, the lots free until then."""

    def __init__(
        self, tmp: Path, first: str, *, lax: bool, late: float = 30, held: int = 1, other: bool = False
    ) -> None:
        super().__init__(tmp, lots=held)
        self.r.b.holds_lots_back = not lax
        self.other: Trade | None = self._another() if other else None
        self.poll()
        self.first, self.late = first, late
        self.price: Decimal | None = None
        self.doc = self.wants("exit", reason="TARGET", qty=held)
        if first == "exit":
            assert self.r.submit(self.doc).status == "accepted"
        mine = [*self.t.exit_cids, *self.t.protect_cids]
        (self.order,) = [x for x in self.working("limit" if first == "exit" else "stop") if x.cid in mine]

    def _another(self) -> Trade:
        doc = self.r.intent(engine="gap_hunter", option=True, qty=1, limit=2.0, stop=1.5, max_loss=500)
        seen = self.r.b.pos.pop(OCC)  # both entries were taken before the fill of either was seen
        res = self.r.submit(doc)
        self.r.b.pos[OCC] = seen
        assert res.status == "accepted", res.codes
        other = self.r.trade(doc)
        self.r.b.fill(other.entry_cid, "2.00")
        self.poll()
        return other

    def wants(self, kind: str, *, reason: str = "EOD", qty: int = 1) -> dict[str, Any]:
        opt: dict[str, Any] = {"engine": "options_clone", "option": True, "qty": qty}
        if kind == "raise":
            return self.r.intent("protect", stop=1.7, **opt)
        if kind == "flatten":
            return self.r.intent("flatten", limit=None, stop=None, reason=reason, otype="market", **opt)
        return self.r.intent("exit", limit=1.8 if reason == "EOD" else 1.9, stop=None, reason=reason, **opt)

    def fill(self, rec: Rec, lots: int, *, priced: bool = True, ends: bool = False) -> TradeUpdate:
        """The broker fills it; what the stream says of it."""
        b = self.r.b
        late_positions(self.r, self.late)
        b.fill(rec.id, "1.90", lots)
        self.price, self.order = rec.avg, rec
        rec.status = "canceled" if ends else rec.status
        rec.avg = rec.avg if priced else None
        self.log.clear()
        self.r.pages.clear()
        return TradeUpdate("fill", b.view(rec), rec.avg, lots, 0, "x", "")

    def told(self, lots: int, *, priced: bool = True, ends: bool = False) -> None:
        self.r.gw.on_trade_update(self.fill(self.order, lots, priced=priced, ends=ends))

    @property
    def placed(self) -> list[str]:
        return [how for _, what, how in self.log if what == "place"]

    @property
    def fill_rows(self) -> list[str]:
        cid = self.order.cid
        rows = [x for x in self.r.journal.records() if x.get("client_order_id") == cid]
        return [str(x["event"]) for x in rows if "fill" in str(x.get("event"))]

    @property
    def false_pages(self) -> list[str]:
        """The page of a price that is missing, and of a view that is late for longer than a poll, are true."""
        true = ("UNKNOWN_POSITION", "DISARMED_", "FILL_PRICE_MISSING", "POSITION_")
        return [p for p in self.r.pages if not p.startswith(true)]


@LAX
@LATE
@PRICED
@THEN
@FIRST
def test_db8_an_intent_after_a_sale_the_stream_told_sends_nothing(
    tmp_path: Path, first: str, then: str, priced: bool, late: int, lax: bool
) -> None:
    s = Told(tmp_path, first, lax=lax, late=late)
    s.told(1, priced=priced)
    doc = s.wants(then)
    res = s.r.submit(doc)
    assert s.placed == [] and s.r.pages == [] and s.t.held == s.r.b.held_qty(OCC) == 0
    if then == "raise":
        assert (res.status, res.codes) == ("refused", ["NOT_OPEN"])
    else:
        assert (res.status, res.codes, res.detail) == ("accepted", [], {"flat": True, "state": "closed"})
    if first == "exit":
        assert s.r.submit(s.doc).status == "duplicate"
    if then != "raise":
        assert s.r.submit(doc).codes == ["NO_TRADE"] and s.placed == []  # it sent no sell, and its trade is over
    assert s.t.state == "closed" and s.t.exit_reason == ("TARGET" if first == "exit" else "stop")
    assert bool(s.t.unpriced) == (not priced)
    s.order.avg = s.price
    s.run_for(late + 14)
    assert s.placed == [] and not s.false_pages and s.fill_rows == ["fill"] and s.t.sells and not s.t.unpriced


@LAX
@LATE
@PRICED
@THEN
@FIRST
def test_db8_an_intent_after_a_part_the_stream_told_works_on_the_rest_alone(
    tmp_path: Path, first: str, then: str, priced: bool, late: int, lax: bool
) -> None:
    s = Told(tmp_path, first, lax=lax, late=late, held=2)
    s.told(1, priced=priced, ends=True)
    s.r.submit(s.wants(then, qty=2))
    assert set(s.placed) <= {"limit 1", "stop 1"} and s.t.active and s.t.held == s.r.b.held_qty(OCC) == 1
    s.run_for(late + 14)
    assert set(s.placed) <= {"limit 1", "stop 1"} and s.t.active and s.t.held == s.r.b.held_qty(OCC) == 1
    assert s.stop_rests(1) or [x.qty for x in s.working("limit")] == [1]


@LAX
@LATE
@pytest.mark.parametrize("who", ["kill", "end", "stop"])
@FIRST
def test_db8_a_closer_or_a_new_stop_of_this_service_knows_what_was_told(
    tmp_path: Path, first: str, who: str, late: int, lax: bool
) -> None:
    s = Told(tmp_path, first, lax=lax, late=late)
    s.told(1)
    gw, oms = s.r.gw, s.r.oms
    if who == "stop":
        oms.protect(s.t, gw.positions, [])
    else:
        oms.flatten_isolated(s.t, "KILL_3" if who == "kill" else "SESSION_END", gw.positions, [])
    assert s.placed == [] and s.r.pages == [] and s.t.state == "closed"
    assert s.t.exit_reason == ("TARGET" if first == "exit" else "stop")


@LAX
@THEN
@FIRST
def test_db8_a_sale_the_stream_told_while_the_gateway_was_busy_is_not_sold_again(
    tmp_path: Path, first: str, then: str, lax: bool
) -> None:
    s = Told(tmp_path, first, lax=lax)
    s.r.gw._stream_q.append(s.fill(s.order, 1))  # as `on_trade_update` keeps it when the lock is held
    s.r.submit(s.wants(then))  # the orders it works on are read by their id
    s.poll()
    assert s.placed == [] and s.t.state == "closed" and s.r.pages == []


@LAX
@THEN
@FIRST
def test_db8_an_intent_after_a_told_sale_leaves_another_trade_its_lot_and_its_stop(
    tmp_path: Path, first: str, then: str, lax: bool
) -> None:
    s = Told(tmp_path, first, lax=lax, late=5, other=True)
    other = s.other
    assert other is not None
    stop = other.stop_broker_id
    s.told(1)
    s.r.submit(s.wants(then))
    s.run_for(20)
    assert s.placed == [] and s.t.state == "closed"
    assert other.state == "open" and other.held == 1 and other.stop_broker_id == stop and s.stop_rests(1)


@LAX
@FIRST
def test_db8_a_flatten_with_no_quote_after_a_told_sale_pages_nothing(tmp_path: Path, first: str, lax: bool) -> None:
    s = Told(tmp_path, first, lax=lax)
    s.told(1)
    s.r.quotes.q.pop(OCC)
    res = s.r.submit(s.wants("flatten"))
    assert res.detail == {"flat": True, "state": "closed"} and s.r.pages == [] and s.placed == []


@LAX
@THEN
@FIRST
def test_db8_an_intent_before_the_first_poll_of_a_new_start_knows_what_was_told(
    tmp_path: Path, first: str, then: str, lax: bool
) -> None:
    s = Told(tmp_path, first, lax=lax)
    s.told(1)
    s.r.restart()
    s.t = s.r.oms.trades[s.t.trade_id]
    s.r.submit(s.wants(then))
    assert s.placed == [] and s.t.state == "closed" and not [p for p in s.r.pages if "SHORTFALL" in p]


@FIRST
def test_db8_an_intent_whose_booking_fails_sends_nothing_and_is_answered(tmp_path: Path, first: str) -> None:
    s = Told(tmp_path, first, lax=True)
    s.told(1)
    real = s.r.oms.sold_out

    def fails(t: Trade) -> bool:
        raise OSError("no space left")

    s.r.oms.sold_out = fails  # type: ignore[method-assign]
    res = s.r.submit(s.wants("flatten"))
    assert (res.status, res.codes) == ("refused", ["EXIT_FAILED"]) and s.placed == []
    s.r.oms.sold_out = real  # type: ignore[method-assign]
    assert s.r.submit(s.wants("flatten")).detail == {"flat": True, "state": "closed"} and s.placed == []


@LAX
@THEN
def test_db8_shares_the_stop_of_their_own_entry_sold_are_not_sold_again(tmp_path: Path, then: str, lax: bool) -> None:
    r, _ = _rig(tmp_path)
    r.b.holds_lots_back = not lax
    r.quotes.set("GHI", "19.99", "20.01")
    doc = r.intent(symbol="GHI", qty=10)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "20.00")
    polls(r, 3, every=2.0)
    stop = r.b.orders[t.stop_broker_id]
    late_positions(r, 30)
    r.b.fill(stop.id, "18.90")
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(stop), stop.avg, 10, 0, "x", ""))
    orders = len(r.b.orders)
    if then == "raise":
        assert r.submit(r.intent("protect", symbol="GHI", qty=10, stop=19.5)).codes == ["NOT_OPEN"]
    else:
        market = then == "flatten"
        limit, reason = (None, "EOD") if market else (20.5, "TARGET")
        res = r.submit(
            r.intent(
                then, symbol="GHI", qty=10, limit=limit, stop=None, reason=reason, otype="market" if market else "limit"
            )
        )
        assert (res.codes, res.detail) == ([], {"flat": True, "state": "closed"})
    assert len(r.b.orders) == orders and t.state == "closed" and t.exit_reason == "stop"


# ---- the stop whose send had no answer ---------------------------------------------------------------------------
def unanswered(tmp: Path, *, lax: bool, late: float, held: int = 1) -> tuple[Told, Rec]:
    """The trade's stop is lost and the one put in its place rests, but neither its send nor any lookup is answered."""
    s = Told(tmp, "stop", lax=lax, late=late, held=held)
    b = s.r.b
    real = b.place

    def place(req: Any) -> Any:
        b.fail_next_place, b.fail_gets, b.hide_new = "lost_response", 40, True
        return real(req)

    b.place = place  # type: ignore[method-assign]
    s.order.status = "canceled"
    s.poll()
    b.place = real  # type: ignore[method-assign]
    (rec,) = [x for x in b.orders.values() if x.type == "stop" and x.id != s.order.id and x.side == "sell"]
    leg = s.r.oms.s.ob.legs[s.t.protect_cids[-1]]
    assert leg.unresolved and not leg.broker_id
    return s, rec


@LAX
@LATE
@PRICED
@pytest.mark.parametrize("who", ["exit", "flatten", "raise", "kill", "end"])
def test_db8_a_stop_the_exit_itself_finds_filled_is_booked_before_the_sell_is_sized(
    tmp_path: Path, who: str, priced: bool, late: int, lax: bool
) -> None:
    s, rec = unanswered(tmp_path, lax=lax, late=late)
    s.fill(rec, 1, priced=priced)
    s.r.b.fail_gets, s.r.b.hide_new, rec.hidden = 0, False, False
    if who in ("kill", "end"):
        s.r.oms.flatten_isolated(s.t, "KILL_3" if who == "kill" else "SESSION_END", s.r.gw.positions, [])
    else:
        res = s.r.submit(s.wants(who))
        if who == "raise":
            assert (res.status, res.codes, s.t.state) == ("refused", ["NOT_OPEN"], "closed")
        elif late:
            assert (res.status, res.codes, res.detail["flat"]) == ("accepted", [], True)
    assert s.placed == []
    if late:  # with positions that show it gone at once, an exit stops at them, before anything told what the stop did
        assert s.t.held == 0 and not [p for p in s.r.pages if "SHORTFALL" in p]
    s.run_for(late + 14)
    assert s.placed == [] and s.t.state == "closed" and (not late or s.t.exit_reason == "stop")


@LAX
@LATE
@pytest.mark.parametrize("who", ["exit", "flatten", "raise"])
def test_db8_a_stop_the_exit_itself_finds_filled_in_part_leaves_the_rest_to_it(
    tmp_path: Path, who: str, late: int, lax: bool
) -> None:
    s, rec = unanswered(tmp_path, lax=lax, late=late, held=2)
    s.fill(rec, 1, ends=True)
    s.r.b.fail_gets, s.r.b.hide_new, rec.hidden = 0, False, False
    s.r.submit(s.wants(who, qty=2))
    s.run_for(late + 14)
    assert s.placed and set(s.placed) <= {"limit 1", "stop 1"} and s.t.held == s.r.b.held_qty(OCC) == 1
    assert s.stop_rests(1) or [x.qty for x in s.working("limit")] == [1]


# ---- no other way to send ------------------------------------------------------------------------------------------
def test_db8_every_function_that_sends_a_sell_or_a_stop_books_first() -> None:
    """A new way to send one must begin with the rule (`_book_told`), or be called only by one that does. A send through
    another name (`x = self.s.send; x(...)`) is not seen."""
    root = Path(quantdesk_execution.__file__).parent
    calls: dict[str, set[str]] = {}
    books: dict[str, int] = {}
    first_send: dict[str, int] = {}
    for path in root.rglob("*.py"):
        for fn in ast.walk(ast.parse(path.read_text())):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for c in ast.walk(fn):
                if not (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)):
                    continue
                on, name = ast.unparse(c.func.value), c.func.attr
                if name in ("_book_told", "sold_out"):
                    books[fn.name] = min(books.get(fn.name, c.lineno), c.lineno)
                elif name == "send" and on.endswith(".s") and ast.unparse(c.args[0]) != "'entry'":
                    first_send[fn.name] = min(first_send.get(fn.name, c.lineno), c.lineno)
                calls.setdefault(name, set()).add(fn.name)
    assert set(first_send) == {"_exit", "_protect", "_part_stops"}
    assert all(books.get(x, first_send[x]) < first_send[x] for x in ("_exit", "_protect")) and "_cancel_stop" in books
    assert calls["_part_stops"] == {"_protect"}
    assert calls["place"] == {"send"}  # the broker is asked for an order in one place


# ---- the rule for a lost database -------------------------------------------------------------------------------------
UNSOLD = ("DATABASE_LOST_STOP_KEPT", "DATABASE_LOST_NO_STOP", "DATABASE_LOST_CHECK_FAILED", "CANNOT_CLOSE")


def rule_runs(s: Told, before: Callable[[], None] = lambda: None) -> list[tuple[bool, int]]:
    """What the books say each time the rule comes to close: (the trade is active, its lots). `before` runs right before
    the first of them."""
    rule, seen = s.r.gw.database_lost, list[tuple[bool, int]]()
    real = rule._poll

    def poll() -> None:
        lost_s = s.r.gw.lease.outage_s()
        if lost_s is not None and lost_s >= START_S and rule._failed >= FAILED_RENEWALS:
            if not seen:
                before()
            seen.append((s.t.active, s.t.held))
        real()

    rule._poll = poll  # type: ignore[method-assign]
    return seen


def not_sold_again(s: Told) -> None:
    assert s.placed == [] and s.r.b.held_qty(OCC) == s.t.held == 0 and s.t.state == "closed"
    assert not [p for p in s.r.pages if p.startswith(UNSOLD) or "SHORTFALL" in p]


@pytest.mark.parametrize("view", [True, False], ids=["view", "no view"])
@pytest.mark.parametrize("late", [5, 30])
@FIRST
def test_db8_a_sale_told_before_the_database_was_lost_is_booked_long_before_its_rule_comes(
    tmp_path: Path, first: str, late: int, view: bool
) -> None:
    """The rule needs three failed renewals and 45 s. Each poll before that books what is told, with a view of the account
    in `sync` and without one at its end (`_rest_all`), so the rule never finds this trade open."""
    s = Told(tmp_path, first, lax=True, late=late)
    s.r.beat()
    s.r.gw.poll()
    s.told(1)
    assert s.t.active and s.t.held == 1  # told, and not booked
    s.store.down = True
    if not view:

        def dead(*_a: Any, **_k: Any) -> Any:
            raise TransportError("HTTP 503")

        for name in ("account", "positions", "open_orders"):
            setattr(s.r.b, name, dead)
        s.r.gw._view_at = s.r.gw._closing_at = None  # nor one of before that could be used
    seen = rule_runs(s)
    s.poll()
    assert s.r.gw._may_close() == view and s.r.gw.database_lost._failed == 1
    not_sold_again(s)  # after the first poll of the outage
    s.run(80)
    assert seen and set(seen) == {(False, 0)}
    not_sold_again(s)


@pytest.mark.parametrize("late", [5, 30])
@FIRST
def test_db8_the_rule_for_a_lost_database_sells_no_lot_told_as_sold_after_the_poll_booked(
    tmp_path: Path, first: str, late: int
) -> None:
    """The nearest that can be: the sale is told in the poll of the rule itself, after `sync` and before its close."""
    s = Told(tmp_path, "stop", lax=True, late=late)
    s.r.beat()
    s.r.gw.poll()
    s.store.down = True
    s.run(43)
    if first == "exit":
        assert s.r.submit(s.doc).status == "accepted"
        (s.order,) = s.working("limit")
    seen, asked = rule_runs(s, lambda: s.told(1)), list[tuple[str, bool, int]]()
    close = s.r.oms.flatten_isolated

    def flatten(t: Trade, reason: str, *a: Any, **k: Any) -> Any:
        asked.append((reason, t.active, t.held))
        return close(t, reason, *a, **k)

    s.r.oms.flatten_isolated = flatten  # type: ignore[method-assign]
    s.poll_until(lambda: bool(seen))
    assert seen[0] == (True, 1)  # the rule came to its time with the trade open on its books
    assert asked[0] == ("DATABASE_LOST", True, 1)  # and went to close it
    not_sold_again(s)
    s.run(80)
    not_sold_again(s)
    assert s.t.exit_reason == ("TARGET" if first == "exit" else "stop")
