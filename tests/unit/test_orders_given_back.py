"""FF-1: a sell that neither the trade's file nor the journal has is found again, at the broker, before anything is sold.

The whole disk was full: a sell or a stop went out (an exit is never held for the disk) and nothing on it says so.
The process ends and a new one starts with room. It does not know the order, so it could sell the same lots again when
the account shows others of the same symbol free, or leave an unfilled sell working with nobody following it and no
stop to come back.

Required: before the new process sends any exit, flatten or stop, it reads the broker's own list of the day's orders
and gives back to its trade every order that carries an active trade's own client order id and that the outbox lacks.
The evidence is that id with the trade's contract and the side its kind has, never a position. While the list cannot be
read nothing is sold or cancelled for the trades this process started with, their stops stay as they are, the owner is
paged, and it is asked again. A healthy restart makes that one read and is otherwise as it was.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core import ledger
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.fake_broker import FakeBroker
from doubles.rig import OCC, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.manager import OmsConfig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest
from unit.test_exit_saves_unwritten import (
    LOTS,
    SYM,
    ProcessDied,
    exit_doc,
    next_process,
    opened,
    polls,
    sells,
    sold,
)
from unit.test_exits_under_faults import Disk, always, covered

UNREAD = "ORDER_LIST_UNREADABLE"
LEASE_RUNS_OUT_S = 120.0


def _no_space(*a: object, **k: object) -> None:
    raise ledger.LedgerWriteError("no space left on device")


def _full_disk_exit(
    r: Rig, disk: Disk, qty: int = LOTS, *, dies_at: str = "limit", limit: float = 19.98
) -> dict[str, Any]:
    """An exit of `qty` lots while neither the trade's file nor the journal can be written. The process ends once the
    order of type `dies_at` is out ("" for never)."""
    disk.full = always
    send, doc = r.sender.send, r.intent("exit", qty=qty, limit=limit, stop=None)

    def sends(kind: str, intent_id: str, engine: str, req: OrderRequest, **kw: Any) -> Any:
        leg = send(kind, intent_id, engine, req, **kw)
        if req.side == "sell" and req.type == dies_at:
            raise ProcessDied
        return leg

    r.sender.send = sends  # type: ignore[method-assign]
    with pytest.MonkeyPatch.context() as full:
        full.setattr(ledger, "append", _no_space)
        if dies_at:
            with pytest.raises(ProcessDied):
                r.submit(doc)
        else:
            assert r.submit(doc).status == "accepted"
    return doc


def _next(r: Rig, disk: Disk) -> Trade:
    """A new process, the disk with room again, once the lease of the one before has run out."""
    disk.full = None
    r.clock.sleep(LEASE_RUNS_OUT_S)
    return next_process(r)


def _restarted(r: Rig, disk: Disk) -> Trade:
    t = _next(r, disk)
    assert r.journal.healthy and t.state == "open" and t.exit_cids == []  # what is on the disk says nothing of it
    return t


def _more_lots(r: Rig, n: int = LOTS) -> None:
    """Other lots of the symbol in the account, held by no order: the owner's, a delivery, another trade's."""
    r.b.pos[SYM][0] += n


def _one_at_a_time(r: Rig, most: int = LOTS) -> Callable[[], None]:
    """Whenever the gateway waits: at most one sell of the trade works, and never more was sold than it had."""

    def check() -> None:
        assert len([x for x in r.b.working(SYM) if x.type in ("limit", "market")]) <= 1
        assert sum(x.qty - x.filled for x in r.b.working(SYM) if x.status != "held") + sold(r) <= most

    r.clock.on_sleep.append(check)
    return check


def _list_reads(r: Rig) -> list[dt.datetime]:
    """From here on, the starts asked of the broker's order list."""
    real, asked = r.b.orders_since, []

    def orders_since(after: dt.datetime, **_kw: object) -> list[BrokerOrder]:
        asked.append(after)
        return real(after)

    r.b.orders_since = orders_since  # type: ignore[method-assign]
    return asked


def _list_fails(r: Rig) -> Callable[[], None]:
    """The order list alone cannot be read, until the returned function is called."""
    real = r.b.orders_since

    def orders_since(after: dt.datetime, **_kw: object) -> list[BrokerOrder]:
        raise TransportError("ReadTimeout")

    r.b.orders_since = orders_since  # type: ignore[method-assign]

    def answers() -> None:
        r.b.orders_since = real  # type: ignore[method-assign]

    return answers


# ---- no lot is sold twice ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("drive", ["kill3", "new_exit", "repost"])
def test_ff1_a_sell_the_disk_never_took_that_filled_is_not_sold_again_from_other_lots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    doc = _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    orders = set(r.b.orders)
    t = _restarted(r, disk)
    if drive == "kill3":
        r.kill(3)
    for _ in range(20):
        if drive == "new_exit":
            r.submit(exit_doc(r, 19.97))
        elif drive == "repost":
            r.submit(dict(doc))
        polls(r, 1)
    assert sold(r) == LOTS and r.b.held_qty(SYM) == LOTS  # the trade's ten; the others are untouched
    assert not [o for i, o in r.b.orders.items() if i not in orders]
    assert t.state == "closed" and t.held == 0 and t.exit_cids == [first.cid]


@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_ff1_an_exit_asked_before_the_first_poll_finds_the_sell_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    t = _restarted(r, disk)
    r.fill_sells_when_sleeping(SYM)
    assert r.lease.acquire() and r.gw.last_view is None  # held, and no poll yet
    orders = set(r.b.orders)
    flatten = r.intent("flatten", qty=LOTS, limit=None, stop=None, otype="market", reason="KILL")
    res = r.submit(flatten if kind == "flatten" else exit_doc(r, 19.97))
    assert res.status == "accepted" and res.detail["flat"] is True
    assert sold(r) == LOTS and set(r.b.orders) == orders and t.state == "closed" and t.held == 0


# ---- an unfilled sell is followed, and its lots get their stop back ------------------------------------------------------
def test_ff1_an_unfilled_sell_the_disk_never_took_is_followed_to_its_end_and_the_stop_rests_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    t, check = _restarted(r, disk), _one_at_a_time(r)
    polls(r, 1, check)
    assert t.exit_cids == [first.cid]
    polls(r, 5, check)  # past the sell's own time
    assert r.b.orders[first.id].status == "canceled" and sold(r) == 0
    assert [x.qty for x in r.b.resting_stops(SYM)] == [LOTS] and t.state == "open"
    assert "UNPROTECTED_NO_ROOM" not in r.pages


def test_ff1_the_time_an_adopted_sell_has_worked_runs_from_when_the_broker_took_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.cfg = OmsConfig()  # production's times: a sell may work for longer than one poll waits
    _restarted(r, disk)  # the process was down for longer than that
    r.beat()
    r.gw.poll()
    assert r.b.orders[first.id].status == "canceled"
    assert [x.qty for x in r.b.resting_stops(SYM)] == [LOTS]


def test_ff1_what_an_adopted_sell_filled_in_part_is_booked_and_only_the_rest_is_sold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98", qty=3)
    _more_lots(r)
    t, check = _restarted(r, disk), _one_at_a_time(r)
    r.kill(3)
    r.clock.sleep(5)
    r.fill_sells_when_sleeping(SYM)
    polls(r, 20, check)
    assert t.state == "closed" and sold(r) == LOTS and r.b.held_qty(SYM) == LOTS


# ---- a part of the lots ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("fate", ["filled", "working"])
@pytest.mark.parametrize("free", [0, LOTS], ids=["no_other_lots", "other_lots"])
def test_ff1_after_a_partial_exit_the_disk_never_took_kill_3_sells_the_rest_and_no_more(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fate: str, free: int
) -> None:
    """Four of ten: the stop of the other six and the sell of the four are both unknown to the new process."""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk, qty=4)
    (part,) = [x for x in r.b.working(SYM) if x.type == "limit"]
    (rest,) = r.b.resting_stops(SYM)
    assert (part.qty, rest.qty) == (4, 6)
    if fate == "filled":
        r.b.fill(part.id, "19.98")
    _more_lots(r, free)
    t, known, check = _restarted(r, disk), set(r.b.orders), _one_at_a_time(r)
    polls(r, 1, check)
    assert rest.cid in t.protect_cids and t.exit_cids == [part.cid]
    if fate == "filled":
        assert t.held == 6 and [x.id for x in r.b.resting_stops(SYM)] == [rest.id]
    r.kill(3)
    r.fill_sells_when_sleeping(SYM)
    polls(r, 40, check)
    assert t.state == "closed" and t.held == 0 and sold(r) == LOTS and r.b.held_qty(SYM) == free
    new = [o for i, o in r.b.orders.items() if i not in known and o.type in ("limit", "market")]
    if fate == "filled":
        assert [o.qty for o in new] == [6]  # one sell, of what was left


def test_ff1_a_process_that_died_with_only_the_rest_s_stop_out_keeps_that_stop_and_covers_every_lot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk, qty=4, dies_at="stop")
    assert [x.qty for x in r.b.resting_stops(SYM)] == [6] and sells(r) == []
    _restarted(r, disk)
    polls(r, 10)
    assert sum(x.qty for x in r.b.resting_stops(SYM)) == LOTS and covered(r) and sold(r) == 0


def test_ff1_a_stop_that_went_back_while_the_disk_was_full_is_the_trade_s_one_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk, dies_at="")  # it did not fill: the sell was cancelled and a new stop rests
    (stop,) = r.b.resting_stops(SYM)
    pages = len(r.pages)
    t = _next(r, disk)
    known = set(r.b.orders)
    polls(r, 10)
    assert t.stop_broker_id == stop.id and [x.id for x in r.b.resting_stops(SYM)] == [stop.id]
    assert set(r.b.orders) == known
    assert not {"PROTECT_MISSING", "UNPROTECTED_NO_ROOM"} & set(r.pages[pages:])


@pytest.mark.parametrize("drive", ["exit", "kill3"])
def test_ff6_lots_whose_stop_went_back_while_the_disk_was_full_can_still_be_sold_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str
) -> None:
    """The resting stop holds every lot at the broker. A process that does not know it can neither cancel it nor sell
    under it: it is the trade's again once the list has been read, and then an exit and kill 3 both go through."""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk, dies_at="")
    (stop,) = r.b.resting_stops(SYM)
    t, check = _next(r, disk), _one_at_a_time(r)
    known = set(r.b.orders)
    polls(r, 2, check)
    r.fill_sells_when_sleeping(SYM)
    if drive == "kill3":
        r.kill(3)
    else:
        r.submit(exit_doc(r, 19.97))
    polls(r, 5, check)
    assert t.state == "closed" and sold(r) == LOTS and r.b.held_qty(SYM) == 0
    assert [o.qty for i, o in r.b.orders.items() if i not in known] == [LOTS]  # one sell, and no other stop
    assert r.b.orders[stop.id].status == "canceled" and "LATCH_UNPROTECTED" not in r.pages


def test_ff1_a_stop_sent_on_an_earlier_day_is_found_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stop rests until it is cancelled: one the disk never took can be from the day before."""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk, dies_at="")
    (stop,) = r.b.resting_stops(SYM)
    r.clock.sleep(24 * 3600)
    t = _next(r, disk)
    polls(r, 3)
    assert t.stop_broker_id == stop.id and [x.id for x in r.b.resting_stops(SYM)] == [stop.id]


def test_ff1_a_sell_of_an_earlier_day_that_filled_is_booked_and_its_lots_are_not_sold_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The open orders do not show it: only the list does, read from the start of the day the trade is from."""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    orders = set(r.b.orders)
    r.clock.sleep(24 * 3600)
    t = _next(r, disk)
    r.kill(3)
    polls(r, 10)
    assert t.state == "closed" and t.sold_qty == LOTS and sold(r) == LOTS
    assert set(r.b.orders) == orders and r.b.held_qty(SYM) == LOTS  # nothing more is sent: the others are untouched


# ---- the ids of what is sent next ------------------------------------------------------------------------------------------
def test_ff1_the_next_sell_never_takes_an_id_the_broker_has(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first sell of the full disk was refused by the broker, so only the second is on its list: the one after
    them is the third, not another second."""
    r, _, disk = opened(tmp_path, monkeypatch)
    place: Callable[[OrderRequest], BrokerOrder] = r.b.place
    refused: list[str] = []

    def refuses_the_first(req: OrderRequest) -> BrokerOrder:
        if req.type == "limit" and not refused:
            refused.append(req.client_order_id)
            raise BrokerRejected(403, "refused")
        return place(req)

    r.b.place = refuses_the_first  # type: ignore[method-assign]
    _full_disk_exit(r, disk, dies_at="")
    _full_disk_exit(r, disk, limit=19.97)
    r.b.place = place  # type: ignore[method-assign, assignment]
    (second,) = [x for x in r.b.working(SYM) if x.type == "limit"]
    assert refused and second.cid.endswith("-x1")
    t, check = _restarted(r, disk), _one_at_a_time(r)
    polls(r, 3, check)  # it did not fill: it is cancelled and the stop rests again
    r.fill_sells_when_sleeping(SYM)
    r.submit(exit_doc(r, 19.96))
    polls(r, 1, check)
    assert (
        t.exit_cids[-1].endswith("-x2")
        and t.state == "closed"
        and sold(r) == LOTS
        and len(set(r.b.placed)) == len(r.b.placed)
    )


# ---- what is not evidence ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("wrong", ["contract", "side", "trade", "id"])
def test_ff1_an_order_that_is_not_the_trade_s_own_by_id_contract_and_side_is_never_booked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong: str
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    rec = r.b.orders[first.id]
    del r.b.by_cid[rec.cid]
    if wrong == "contract":
        rec.symbol = "XYZ"
    elif wrong == "side":
        rec.side = "buy"
    elif wrong == "trade":
        rec.cid = rec.cid.replace(rec.cid.split("-")[-2], "0" * 16)
    else:
        rec.cid = "made-by-hand"
    r.b.by_cid[rec.cid] = rec.id
    t = _restarted(r, disk)
    polls(r, 3)
    assert t.exit_cids == [] and t.held == LOTS and rec.cid not in r.outbox.legs


# ---- the list cannot be read -----------------------------------------------------------------------------------------------
def test_ff1_while_the_list_cannot_be_read_nothing_is_sold_or_cancelled_and_it_is_asked_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    t, orders = _restarted(r, disk), dict(r.b.orders)
    answers, pages = _list_fails(r), len(r.pages)
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    for _ in range(20):
        polls(r, 1)
        assert r.submit(exit_doc(r, 19.97)).detail.get("flat") is not True
    assert set(r.b.orders) == set(orders) and sold(r) == LOTS
    assert r.pages[pages:].count(UNREAD) == 1  # paged once while it lasts
    assert t.state == "open" and any("ORDER_LIST" in str(n[1]) for n in t.notes)
    answers()
    polls(r, 5)
    assert t.state == "closed" and t.held == 0 and set(r.b.orders) == set(orders) and sold(r) == LOTS


def test_ff1_what_the_process_before_sent_while_it_still_held_the_lease_is_found_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new process is up and polls while the lease is still the other one's, which can send until it has run out.
    A list read then would say nothing of that order, and it is read once: it waits for the lease."""
    r, _, _ = opened(tmp_path, monkeypatch)
    t, asked = next_process(r), _list_reads(r)
    polls(r, 2)
    assert not r.lease.ok() and asked == []
    assert UNREAD not in r.pages  # nothing is wrong with the list: it was not asked for
    assert "LEASE_NOT_HELD" in r.submit(exit_doc(r)).codes  # as any sell of a process without the lease, before too
    (stop,) = r.b.resting_stops(SYM)
    r.b.cancel(stop.id)
    lost = OrderRequest(f"{t.trade_id}-x0", SYM, "sell", LOTS, "limit", "day", AssetClass.STOCK, Decimal("19.98"))
    r.b.fill(r.b.place(lost).id, "19.98")
    _more_lots(r)
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 10)
    assert r.lease.ok() and len(asked) == 1
    assert t.state == "closed" and sold(r) == LOTS and r.b.held_qty(SYM) == LOTS


def test_ff1_kill_3_set_while_the_lease_is_awaited_goes_on_as_in_any_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A healthy restart, kill 3 set at once: no page for a stop that rests, and the polls that could send nothing
    count as its tries, so that the lots are sold at the market as soon as the lease is this process's."""
    r, _, _ = opened(tmp_path, monkeypatch)
    t, pages = next_process(r), len(r.pages)
    r.kill(3)
    polls(r, 6)
    assert not r.lease.ok() and t.flatten_attempts == 6 and covered(r) and sells(r) == []
    assert not [p for p in r.pages[pages:] if p.startswith(("LEASE_NOT_HELD", "FLATTEN", "LATCH"))]
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.fill_sells_when_sleeping(SYM, "market", "19.98")
    polls(r, 3)
    assert [x.type for x in sells(r)] == ["market"] and t.state == "closed" and sold(r) == LOTS


def test_ff1_while_the_list_cannot_be_read_a_resting_stop_stays_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing was lost here, but the new process cannot know: the stop rests on under kill 3, an exit and a move,
    and each of them is carried out once the list has been read."""
    r, _, disk = opened(tmp_path, monkeypatch)
    (stop,) = r.b.resting_stops(SYM)
    t = _restarted(r, disk)
    answers, asked = _list_fails(r), len(r.b.placed)
    r.gw.poll()
    moved = r.submit(r.intent("protect", stop=19.5, reason="TRAIL"))
    assert moved.codes == ["STOP_MOVE_DEFERRED"]
    r.submit(r.intent("exit", qty=4, limit=19.98, stop=None))
    polls(r, 10)
    assert [x.id for x in r.b.resting_stops(SYM)] == [stop.id] and len(r.b.placed) == asked
    answers()
    polls(r, 5)
    assert [(x.qty, str(x.stop)) for x in r.b.resting_stops(SYM)] == [(LOTS, "19.50")] and t.stop_price == 19.5
    answers = _list_fails(r)
    r.kill(3)
    r.fill_sells_when_sleeping(SYM)
    polls(r, 10)
    assert t.state == "closed" and sold(r) == LOTS  # read once: nothing is held for a list that fails later
    answers()


def test_ff1_while_the_list_cannot_be_read_a_known_sell_is_neither_cancelled_nor_doubled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journal has the sell. Cancelling it would leave the lots with no order at all, since no stop may be sent
    yet: it works on, under kill 3 too, and its fill is booked."""
    r, _, disk = opened(tmp_path, monkeypatch)
    send = r.sender.send

    def sends(kind: str, intent_id: str, engine: str, req: OrderRequest, **kw: Any) -> Any:
        leg = send(kind, intent_id, engine, req, **kw)
        if req.type == "limit":
            raise ProcessDied
        return leg

    r.sender.send = sends  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(exit_doc(r))
    (first,) = [x for x in r.b.working(SYM) if x.type == "limit"]
    t = _next(r, disk)
    _list_fails(r)
    r.kill(3)
    polls(r, 10)
    assert r.b.orders[first.id].status == "new" and len(sells(r)) == 1 and covered(r)
    r.b.fill(first.id, "19.98")
    polls(r, 2)
    assert t.state == "closed" and sold(r) == LOTS and len(sells(r)) == 1


def test_ff1_a_trade_opened_by_this_process_is_not_held_for_the_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, old, _ = opened(tmp_path, monkeypatch)
    r.restart()
    _list_fails(r)
    polls(r, 3)
    assert r.gw.armed()
    r.quotes.set("NEW", "9.99", "10.01")
    doc = r.intent(symbol="NEW", qty=5, limit=10.0, stop=9.5)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "10.00")
    polls(r, 1)
    r.fill_sells_when_sleeping("NEW")
    r.submit(r.intent("exit", symbol="NEW", qty=5, limit=9.98, stop=None))
    polls(r, 1)
    assert t.state == "closed" and r.oms.trades[old.trade_id].state == "open"


# ---- a healthy restart ------------------------------------------------------------------------------------------------------
def test_ff1_a_healthy_restart_reads_the_list_once_and_sends_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, _ = opened(tmp_path, monkeypatch)
    r.restart()
    (t,) = r.oms.trades.values()
    asked, orders, legs, notes = _list_reads(r), set(r.b.orders), set(r.outbox.legs), len(t.notes)
    calls = dict(r.b.calls)
    polls(r, 10)
    assert len(asked) == 1 and asked[0].astimezone(dt.UTC) == dt.datetime(2026, 12, 1, 5, tzinfo=dt.UTC)
    assert set(r.b.orders) == orders and set(r.outbox.legs) == legs and len(t.notes) == notes
    assert r.b.calls["positions"] - calls["positions"] == 10  # one a poll, as before
    assert UNREAD not in r.pages


def test_ff1_a_start_with_no_trade_open_reads_no_list(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    asked = _list_reads(r)
    r.arm()
    r.entered()
    polls(r, 5)
    assert asked == []


def test_ff1_what_was_found_is_in_the_journal_for_the_process_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98", qty=3)
    _restarted(r, disk)
    polls(r, 1)
    r.restart()
    leg = r.outbox.legs[first.cid]
    assert leg.broker_id == first.id and leg.filled_qty == 3 and leg.kind == "exit" and leg.request.qty == LOTS


def test_ff1_an_order_found_while_the_journal_still_takes_nothing_is_the_trade_s_all_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    t = _next(r, disk)
    disk.full = always
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    with pytest.MonkeyPatch.context() as full:
        full.setattr(ledger, "append", _no_space)
        polls(r, 10)
    assert t.state == "closed" and sold(r) == LOTS and len(sells(r)) == 1


def test_ff1_an_option_s_lost_sell_is_found_the_same_way(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.99", "2.01")
    doc = r.intent(engine="options_clone", option=True, qty=2, limit=2.0, stop=1.5)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 1)
    held = t.held
    disk, send = Disk(monkeypatch, r), r.sender.send
    disk.full = always

    def sends(kind: str, intent_id: str, engine: str, req: OrderRequest, **kw: Any) -> Any:
        leg = send(kind, intent_id, engine, req, **kw)
        if req.side == "sell" and req.type == "limit":
            raise ProcessDied
        return leg

    r.sender.send = sends  # type: ignore[method-assign]
    ask = r.intent("exit", engine="options_clone", option=True, qty=held, limit=1.98, stop=None)
    with pytest.MonkeyPatch.context() as full, pytest.raises(ProcessDied):
        full.setattr(ledger, "append", _no_space)
        r.submit(ask)
    (first,) = [x for x in r.b.working(OCC) if x.type == "limit"]
    r.b.fill(first.id, "1.98")
    r.b.pos[OCC][0] += held
    t = _next(r, disk)
    r.kill(3)
    r.fill_sells_when_sleeping(OCC)
    polls(r, 10)
    assert t.state == "closed" and sum(f.qty for f in r.b.fill_log if f.side == "sell") == held


def test_ff1_a_filled_buy_the_list_gives_back_is_never_settled_as_a_late_sell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journal's file is gone, so the list gives back the buy, too. Its fill is what the trade holds: booked as a
    sale it would close the trade and end its stop, with every lot unsold."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.99", "2.01")
    doc = r.intent(engine="options_clone", option=True, qty=2, limit=2.0, stop=1.5)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    polls(r, 2)
    held, (stop,) = r.trade(doc).held, r.b.resting_stops(OCC)
    assert held == stop.qty > 0
    r.clock.sleep(LEASE_RUNS_OUT_S)
    (r.data / "journal" / "execution.jsonl").unlink()
    t = next_process(r)
    assert t.entry_cid not in r.outbox.legs
    polls(r, 3)
    assert t.entry_cid in r.outbox.legs and t.state == "open" and t.held == held and t.sells == {}
    assert r.b.resting_stops(OCC) == [stop] and r.b.held_qty(OCC) == held


# ---- the read through the real adapter --------------------------------------------------------------------------------------
class Wired:
    """The broker double, with the reads named in `real` made by the real adapter over a mock transport that serves
    the double's own orders as the broker's JSON. The order paths answer 503 while `down` says so."""

    def __init__(self, b: FakeBroker, real: tuple[str, ...]) -> None:
        self.__dict__.update(b=b, real=real, down=set(), asked=[])
        key = SecretStr("k")
        self.__dict__["adapter"] = verified_adapter(
            key,
            key,
            Environment.PAPER,
            transport=httpx.MockTransport(self._answer),
            monotonic=lambda: b.now().timestamp(),
            sleep=lambda _s: None,
        )

    adapter: AlpacaBroker
    asked: list[str]
    down: set[str]

    def __getattr__(self, name: str) -> Any:
        return getattr(self.adapter if name in self.__dict__["real"] else self.__dict__["b"], name)

    def _answer(self, q: httpx.Request) -> httpx.Response:
        path, b = q.url.path, self.__dict__["b"]
        what = "list" if path == "/v2/orders" else "by_id"
        self.asked.append(what)
        if what in self.down:
            return httpx.Response(503)
        if what == "by_id":
            rec = b.orders.get(path.rsplit("/", 1)[1])
            return httpx.Response(404) if rec is None else httpx.Response(200, json=b.wire(rec))
        recs = list(b.orders.values())
        if q.url.params["status"] == "open":
            recs = [x for x in recs if statuses.can_fill(x.status) or x.status in statuses.DORMANT]
        if "after" in q.url.params:
            after = dt.datetime.fromisoformat(q.url.params["after"])
            recs = [x for x in recs if x.submitted_at > after]
        return httpx.Response(200, json=[b.wire(x) for x in recs])


@pytest.mark.parametrize(
    "real",
    [("orders_since", "get", "open_orders"), ("orders_since", "get")],
    ids=["one_pause_for_every_order_read", "the_view_s_own_read_is_not_paused"],
)
def test_ff1_a_failed_read_that_pauses_the_order_list_holds_the_exits_until_the_list_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: tuple[str, ...]
) -> None:
    """The real adapter backs off by endpoint: a list asked right after a read of it that failed fails at once, with no
    request made. That is a list that was not read, not an empty one. (A lookup by id has a pause of its own.)"""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk)
    (first,) = r.b.working(SYM)
    r.b.fill(first.id, "19.98")
    _more_lots(r)
    orders = set(r.b.orders)
    w = Wired(r.b, real)
    r.b = w  # type: ignore[assignment]
    t = _restarted(r, disk)
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    w.down.update({"by_id", "list"})
    with pytest.raises(TransportError):
        w.adapter.get(first.id)
    for why in ("503|HTTP", "BACKING_OFF"):  # the lookup has paused nothing: the first one is sent, the second is not
        with pytest.raises(TransportError, match=why):
            w.adapter.orders_since(r.clock())
    assert w.asked == ["by_id", "list"]
    r.beat()
    r.gw.poll()  # inside the pause: the list is refused here, and no request for it leaves
    assert w.asked.count("list") == 1 and t.state == "open" and t.held == LOTS
    r.submit(exit_doc(r, 19.97))
    assert set(r.b.orders) == orders and sold(r) == LOTS and UNREAD in r.pages
    polls(r, 10)  # the pause is over and the list fails again: still held, still asked
    assert w.asked.count("list") > 1 and set(r.b.orders) == orders and t.held == LOTS
    w.down.clear()
    polls(r, 40)  # the last pause runs out (60 s at most) and the list answers
    assert t.state == "closed" and t.exit_cids == [first.cid]
    assert set(r.b.orders) == orders and sold(r) == LOTS and r.b.held_qty(SYM) == LOTS
