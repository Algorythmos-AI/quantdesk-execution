"""LO-22, in the order list: the broker's row for one of our own orders does not say `filled_qty`. Read as it was, a buy that had filled
was "filled, 0 lots": when the lookups by id said as little, or nothing, the trade was given up, its lot was held with no stop
for good, and neither kill 3 nor the session's end sold it. Such a row says nothing about ITS order. It says nothing about
the others either, so the list stays read for them: one old row must not hide the end of a sell (docs/reconcile.md, "A row
of the order list with `filled_qty` missing"). A row without a status is taken as it was."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.night import slow_broker
from doubles.real_reads import RealReads
from doubles.rig import OCC
from quantdesk_execution.broker.alpaca import parse_order
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.resolver import Resolver
from unit.test_answer_wrong_shape import _start
from unit.test_exit_saves_unwritten import LOTS, SYM, opened, polls, sold
from unit.test_order_half_told import HALF
from unit.test_orders_given_back import UNREAD, _full_disk_exit, _more_lots, _restarted
from unit.test_t1_t2_exit_and_restart import ENGINE

UNTOLD = ["filled missing", "filled null", "filled a text"]


class Night:
    """One contract. The buy fills a second after it is sent and the stream does not say so; a sell finds its buyer after a
    second. Bare: seconds in a row held under no sell order at the broker. `spoil(read, body)`: the answer as it is sent."""

    def __init__(self, tmp: Path) -> None:
        self.r, self.net = _start(tmp, lax=False)
        self.t0, self.bare, self.longest, self.over = self.now(), 0.0, 0.0, 0
        self.last, self.first = self.t0, dict[str, float]()
        self.spoil: Callable[[str, Any], Any] = lambda read, body: body
        self.net.change = lambda read, _key, body: self.spoil(read, body)
        self.r.clock.on_sleep.insert(0, self._step)
        slow_broker(self.r, read=0.1, cancel=1.0)
        doc = self.r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=600, ttl=600)
        self.enter: Callable[[], Any] = lambda: self.r.submit(doc)
        self.doc = doc

    def now(self) -> float:
        return self.r.clock().timestamp()

    @property
    def at(self) -> float:
        return self.now() - self.t0

    @property
    def t(self) -> Any:
        return self.r.trade(self.doc)

    def _step(self) -> None:
        b, now = self.r.b, self.now()
        sells, held = [x for x in b.working(OCC) if x.side == "sell"], b.held_qty(OCC)
        self.bare = 0.0 if sells or held <= 0 else self.bare + now - self.last
        self.longest, self.last = max(self.longest, self.bare), now
        self.over = max(self.over, sum(x.qty - x.filled for x in sells) - max(held, 0))
        for x in [*b.working_buys(OCC), *[x for x in sells if x.type == "limit"]]:
            if now - self.first.setdefault(x.id, now) >= 1.0:
                b.fill(x.id, "2.00" if x.side == "buy" else "1.95")

    def run(self, till: float) -> None:
        while self.at < till:
            self.r.clock.sleep(2.0)
            self.r.beat()
            self.r.quotes.set(OCC, "1.95", "2.05")
            self.r.gw.poll()

    def sold(self) -> int:
        return sum(x.filled for x in self.r.b.orders.values() if x.side == "sell")

    def close(self, who: str) -> None:
        if who == "kill":
            self.r.kill(3)
        else:
            end = self.r.clock.t.astimezone(ET).replace(hour=15, minute=49, second=58)
            self.t0 += (end - self.r.clock.t).total_seconds()
            self.last += (end - self.r.clock.t).total_seconds()
            self.r.clock.t = end


def _rows(half: str, body: Any, which: Callable[[dict[str, Any]], bool] = lambda o: True) -> Any:
    return [HALF[half](o) if which(o) else o for o in body]


def _untold(n: Night, half: str, lookups: str, frm: float, till: float) -> None:
    """From `frm` to `till` our rows in the list are half told, and the lookups by id fail ("none") or say as little ("half")."""

    def spoil(read: str, body: Any) -> Any:
        if not frm <= n.at < till or body is None:
            return body
        if read == "list":
            return _rows(half, body)
        return HALF[half](body) if read in ("id", "cid") and lookups == "half" else body

    n.spoil = spoil
    n.net.dead = lambda read, key: read in ("id", "cid") and lookups == "none" and frm <= n.at < till


@pytest.mark.parametrize("half", UNTOLD)
@pytest.mark.parametrize("lookups", ["none", "half"])
@pytest.mark.parametrize("frm, till", [(0.5, 10.5), (2.0, 32.0), (4.9, 7.5), (5.0, 35.0)])
@pytest.mark.parametrize("who", ["kill", "end"])
def test_lo22_a_buy_whose_row_does_not_say_what_filled_is_not_forgotten(
    tmp_path: Path, half: str, lookups: str, frm: float, till: float, who: str
) -> None:
    n = Night(tmp_path)
    _untold(n, half, lookups, frm, till)
    n.enter()
    n.run(75)
    assert (n.t.state, n.t.held, n.r.b.held_qty(OCC)) == ("open", 1, 1)
    assert len([x for x in n.r.b.working(OCC) if x.type == "stop"]) == 1 and n.longest <= 40.0
    n.close(who)
    n.run(100)
    assert (n.t.state, n.t.held, n.r.b.held_qty(OCC), n.sold(), n.over) == ("closed", 0, 0, 1, 0)


@pytest.mark.parametrize("lookups", ["none", "half"])
def test_lo22_while_nothing_says_what_filled_the_trade_is_unknown_and_paged_and_never_given_up(
    tmp_path: Path, lookups: str
) -> None:
    """While it lasts nobody can know: nothing is sold, and the owner is paged. Then the first whole answer is enough."""
    n = Night(tmp_path)
    _untold(n, "filled missing", lookups, 0.5, 600.0)
    n.enter()
    n.run(60)
    n.close("kill")
    n.run(590)
    assert n.t.state == "entering" and n.sold() == 0 and n.r.b.held_qty(OCC) == 1
    assert any(p.startswith(("NO_KNOWN_STOP", "NO_STOP_ORDER_UNKNOWN")) for p in n.r.pages)
    n.run(700)
    assert (n.t.held, n.r.b.held_qty(OCC), n.sold(), n.over) == (0, 0, 1, 0)


def test_lo22_a_restart_while_nothing_says_what_filled_forgets_nothing(tmp_path: Path) -> None:
    n = Night(tmp_path)
    _untold(n, "filled missing", "none", 0.5, 60.0)
    n.enter()
    n.run(20)
    n.r.restart()
    n.run(200)
    assert (n.t.held, n.r.b.held_qty(OCC), n.sold()) in ((1, 1, 0), (0, 0, 1)) and n.over == 0
    if n.t.held:
        assert len([x for x in n.r.b.working(OCC) if x.type == "stop"]) == 1


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("half", UNTOLD)
def test_lo22_an_older_row_that_does_not_say_what_filled_hides_no_other_order(
    tmp_path: Path, half: str, restart: bool
) -> None:
    """The buy's row stays half told all night. Kill 3 sells; from there every lookup by id fails: the list says the sell's
    end, as it does when every row is whole, and nothing is paged or disarmed for it."""
    n = Night(tmp_path)
    n.enter()
    n.run(10)
    n.spoil = lambda read, body: _rows(half, body, lambda o: o["side"] == "buy") if read == "list" else body
    n.net.dead = lambda read, key: (
        read in ("id", "cid") and any(x.type == "limit" and x.side == "sell" for x in list(n.r.b.orders.values()))
    )
    n.close("kill")
    n.run(18)
    if restart:
        n.r.restart()
    n.run(45)
    assert (n.t.state, n.t.held, n.r.b.held_qty(OCC), n.sold(), n.over) == ("closed", 0, 0, 1, 0)
    assert not [p for p in n.r.pages if p.startswith(("POSITION_SHORTFALL", "NO_", "ORDER_LIST", "DISARMED_REC"))]


def test_lo22_a_row_without_a_status_still_says_what_filled(tmp_path: Path) -> None:
    """Only `filled_qty` decides: a row that says its lots filled and not its status is what gives the lot its stop."""
    n = Night(tmp_path)
    _untold(n, "status missing", "none", 0.5, 30.5)
    n.enter()
    n.run(28)
    assert n.t.held == 1 and n.longest <= 25.0


@pytest.mark.parametrize("half", UNTOLD)
def test_lo22_a_lost_sell_whose_row_does_not_say_what_filled_is_not_sold_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, half: str
) -> None:
    """FF-1 with such a row: a sell that only the broker knows had filled. Taken back as it was it had sold nothing, and
    the account's other lots were sold for it. Its row says nothing: no lot is sold and it is paged, until a whole one."""
    r, _, disk = opened(tmp_path, monkeypatch)
    doc = _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    net, orders = RealReads(r), set(r.b.orders)
    net.change = lambda read, _key, body: _rows(half, body, lambda o: o["id"] == first.id) if read == "list" else body
    t = _restarted(r, disk)
    r.kill(3)
    for _ in range(10):
        r.submit(dict(doc))
        polls(r, 1)
    assert sold(r) == LOTS and set(r.b.orders) == orders and UNREAD in r.pages
    assert r.oms._list_due == {t.trade_id}  # it is asked about again, not "not there"
    net.change = lambda read, _key, body: body
    for _ in range(20):
        polls(r, 1)
    assert sold(r) == LOTS and set(r.b.orders) == orders
    assert t.state == "closed" and t.held == 0 and t.exit_cids == [first.cid]


@pytest.mark.parametrize("half", UNTOLD)
def test_lo22_such_a_row_answers_for_the_others_and_not_for_its_order(tmp_path: Path, half: str) -> None:
    n = Night(tmp_path)
    n.enter()
    n.run(4)
    r, legs = n.r, n.r.sender.ob.legs
    entry, stop = legs[n.t.entry_cid], legs[n.t.stop_cid]
    n.spoil = lambda read, body: _rows(half, body, lambda o: o["side"] == "buy") if read == "list" else body
    look = Resolver(r.b, r.sender.ob)._search_history
    assert (look(entry), look(stop)) == (None, True)  # not "it is not there"
    rows = r.b.orders_since(r.clock() - dt.timedelta(hours=1))
    assert len(rows) == 2 and not r.sender.from_list(entry, rows) and r.sender.from_list(stop, rows)
    n.spoil = lambda read, body: body
    assert look(entry) and r.sender.from_list(entry, r.b.orders_since(r.clock() - dt.timedelta(hours=1)))


# ---- "it says nothing" is not "it is not there" ----------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["buy limit", "sell limit", "sell stop"])
def test_lo22_a_send_with_no_answer_whose_row_does_not_say_what_filled_never_counts_as_not_there(
    tmp_path: Path, kind: str
) -> None:
    """The send gets no answer, the lookups say 404 and the open orders leave it out for five minutes, and the order list
    shows it without `filled_qty`. The order is there: called absent, a sell that filled is sold a second time, and a stop
    that rests gets a second one beside it."""
    n = Night(tmp_path)
    if kind == "sell limit":
        n.enter()
    n.run(10)
    hits: list[str] = []
    till = n.at + 300

    def spoil(read: str, body: Any) -> Any:
        def ours(o: Any) -> bool:
            return bool(o) and f"{o['side']} {o['type']}" == kind

        if n.at >= till or not any(ours(o) for o in (body if isinstance(body, list) else [body])):
            return body
        hits.append(read)
        if read == "open":
            return [o for o in body if not ours(o)]
        return _rows("filled missing", body, ours) if read == "list" else None

    n.spoil, n.net.kind, n.net.shape = spoil, kind, lambda body: []
    if kind == "sell limit":
        n.r.kill(3)
    else:
        n.enter()
    states = set()
    while n.at < till:
        n.run(n.at + 2)
        states |= {x.state for x in n.r.sender.ob.legs.values()}
    assert hits.count("cid") >= 3 and hits.count("list") >= 3 and n.net.spoilt == 1
    assert S.ABSENT not in states and n.over == 0
    n.run(till + 90)  # a lot that was held so long without a stop is closed at once: sold, and once
    assert (n.t.held, n.r.b.held_qty(OCC), n.sold(), n.over) == (0, 0, 1, 0)


def test_lo22_a_sell_whose_row_does_not_say_what_filled_is_not_paged_as_one_the_list_does_not_show(
    tmp_path: Path,
) -> None:
    """One look at such a row is no reason to say that the lots have no known stop. The second is, as for a row that
    shows no end."""
    n = Night(tmp_path)
    n.enter()
    n.run(10)
    looks: list[float] = []

    def sell(o: dict[str, Any]) -> bool:
        return bool(o["side"] == "sell" and o["type"] == "limit")

    def spoil(read: str, body: Any) -> Any:
        if read != "list" or not any(sell(o) for o in body):
            return body
        looks.append(n.at)
        return _rows("filled missing", body, sell)

    n.spoil = spoil
    n.net.dead = lambda read, key: (
        read in ("id", "cid") and any(x.type == "limit" and x.side == "sell" for x in n.r.b.orders.values())
    )
    n.close("kill")
    while not looks and n.at < 60:
        n.run(n.at + 2)
    assert len(looks) == 1 and not [p for p in n.r.pages if p.startswith("NO_")]
    while len(looks) < 2 and n.at < 90:
        n.run(n.at + 2)
    assert len(looks) == 2 and [p for p in n.r.pages if p.startswith("NO_")]


@pytest.mark.parametrize("whole_first", [True, False])
def test_lo22_of_two_rows_of_one_order_the_one_that_says_what_filled_is_taken(
    tmp_path: Path, whole_first: bool
) -> None:
    n = Night(tmp_path)
    n.spoil = lambda read, body: _twice(body, whole_first) if read == "list" else body
    n.enter()
    n.run(4)
    r = n.r
    entry = r.sender.ob.legs[n.t.entry_cid]
    rows = r.b.orders_since(r.clock() - dt.timedelta(hours=1))
    assert len(rows) == 4 and r.sender.from_list(entry, rows)
    assert Resolver(r.b, r.sender.ob)._search_history(entry) is True


def _twice(body: Any, whole_first: bool) -> list[Any]:
    pairs = [[o, HALF["filled missing"](o)] for o in body]
    return [x for pair in pairs for x in (pair if whole_first else pair[::-1])]


@pytest.mark.parametrize("whole_first", [True, False])
def test_lo22_of_two_rows_of_a_lost_sell_the_one_that_says_what_filled_is_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, whole_first: bool
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    net, orders = RealReads(r), set(r.b.orders)
    net.change = lambda read, _key, body: _twice(body, whole_first) if read == "list" else body
    t = _restarted(r, disk)
    r.kill(3)
    for _ in range(10):
        polls(r, 1)
    assert sold(r) == LOTS and set(r.b.orders) == orders and UNREAD not in r.pages
    assert t.state == "closed" and t.exit_cids == [first.cid]


@pytest.mark.parametrize(
    "value, says", [("0", True), ("1", True), (1, True), ("-1", False), ("some", False), (None, False)]
)
def test_lo22_an_order_says_whether_it_told_what_filled(value: Any, says: bool) -> None:
    assert parse_order({"id": "b1", "status": "new", "qty": "1", "filled_qty": value}).says_filled is says
    assert not parse_order({"id": "b1", "status": "new", "qty": "1"}).says_filled
