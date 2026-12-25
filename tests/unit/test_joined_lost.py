"""Joined: what the lost and unread orders (a second stop, one lookup a round, the order list) meet in the other branches."""

from __future__ import annotations

import contextlib
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import Rec
from doubles.night import NightRig, option_trade, run
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, RateLimited, TransportError
from quantdesk_execution.broker.budget import protective_floor
from quantdesk_execution.oms.manager import OMS
from quantdesk_execution.oms.sender import SELL_CALLS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.oms.turns import LookupTurns
from quantdesk_execution.protect.orders import stop_request
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest
from unit.test_budget_floor import _metered
from unit.test_database_lost import Sim, Store
from unit.test_exit_saves_unwritten import LOTS, SYM, opened, polls
from unit.test_exits_under_faults import Disk
from unit.test_joined_full_windows import _other_traffic
from unit.test_orders_given_back import _full_disk_exit, _more_lots, _restarted
from unit.test_orders_shown_late import (
    _hidden_stop,
    _loses_a_cancel,
    _loses_cancels,
    _on_sale,
    _reads_of,
    _restart_production,
    _restarted_again,
    _shown,
)
from unit.test_t1_t2_exit_and_restart import next_process, option_entry
from unit.test_two_stops import resting, two_stops


def _fails(*_a: object, **_k: object) -> object:
    raise TransportError("ReadTimeout")


# ---- an exit carried out inside a poll (the lost lease store) is a round inside a round -------------------------------------
def test_joined_a_poll_goes_on_under_its_one_lookup_after_an_exit_it_carried_out_itself() -> None:
    turns = LookupTurns()
    with turns.one("poll"):
        n = turns.round
        with turns.one("intent"):
            assert turns.may("a", True)
            turns.had("a", False)
            assert not turns.may("b", True)
        assert turns.round == n and not turns.may("b", True)
    with turns.one("poll"):
        turns.had("a", False)
        with turns.one("intent"):
            assert turns.may("b", True)  # an intent has a lookup of its own
            turns.had("b", True)
        assert not turns.may("c", True)  # the poll has spent its own
    assert turns.may("a", True)  # outside every round nothing is held back


# ---- how long a cancel takes (the closers' `_fits`) --------------------------------------------------------------------------
def test_joined_a_wait_for_a_cancel_that_was_broken_off_says_nothing_of_how_long_one_takes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    s = r.oms.s
    s.cancel_took.clear()
    real, r.b.get = r.b.get, _fails  # type: ignore[method-assign,assignment]
    with s.turns.one("poll"):
        assert s.confirm_terminal(t.stop_broker_id, priority=True) == (False, None)
    assert list(s.cancel_took) == []
    r.b.get = real  # type: ignore[method-assign]
    with s.turns.one("poll"):
        s.confirm_terminal(t.stop_broker_id, priority=True)  # waited out: it takes at least that long
    assert len(s.cancel_took) == 1 and s.cancel_took[0] > 0


def test_joined_one_look_for_an_order_a_closed_trade_left_says_nothing_of_how_long_a_cancel_takes(
    tmp_path: Path,
) -> None:
    """Five such looks would push the times of the real waits out, and a stop would go too late for its sell to follow."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    s = r.oms.s
    s.cancel_took.clear()
    s.cancel_took.append(4.0)
    for ends in (False, True):
        if ends:
            r.b.cancel(t.stop_broker_id)
        for _ in range(5):
            assert s.confirm_terminal(t.stop_broker_id, priority=True, looks=1)[0] is ends
    assert list(s.cancel_took) == [4.0]


# ---- two stops in an outage of the lease store --------------------------------------------------------------------------------
def test_joined_a_trade_under_two_stops_is_kept_under_them_in_an_outage_and_not_paged_as_bare(tmp_path: Path) -> None:
    r, t, _, _, _ = two_stops(tmp_path)
    store = Store(r.clock)
    store.rows = r.lease_store.rows
    r.gw.lease.store = store
    r.quotes.q.pop(OCC)  # no price, so no close for the outage: the stops are all there is
    r.beat()
    r.gw.poll()
    store.down = True
    for _ in range(60):
        r.clock.sleep(2)
        r.beat()
        r.gw.poll()
    assert resting(r) == [1, 2] and t.held == 3
    assert "DATABASE_LOST_STOP_KEPT" in r.pages and "DATABASE_LOST_NO_STOP" not in r.pages, r.pages


def test_joined_the_time_an_exit_needs_in_an_outage_counts_every_stop_it_cancels(tmp_path: Path) -> None:
    r, t, _, _, extra = two_stops(tmp_path)
    assert r.oms.sell_calls(t) == SELL_CALLS + 3
    r.b.fill(extra, "1.50")
    run_plain(r, 10)
    assert r.oms.sell_calls(t) == SELL_CALLS


def run_plain(r: Rig, seconds: float) -> None:
    for _ in range(int(seconds / 2)):
        r.clock.sleep(2)
        r.beat()
        r.gw.poll()


# ---- a trade held because the order list was never read -----------------------------------------------------------------------
@pytest.mark.parametrize("stop", ["rests", "gone"])
def test_joined_a_trade_s_own_stop_does_not_end_the_hold_for_an_order_nobody_knows(tmp_path: Path, stop: str) -> None:
    """The two views that end the hold must show every lot free. A stop of the trade that rests for them hides whatever
    else may hold or have asked for them: the trade stays held, under that stop. With none, the hold ends."""
    r = NightRig(tmp_path)
    r.arm()
    option_trade(r)
    r.clock.sleep(120)
    r.restart()
    r.b.orders_since = _fails  # type: ignore[method-assign,assignment]
    if stop == "gone":
        r.b._cancel_now(r.b.resting_stops(OCC)[0])
    run(r, 300)
    (t,) = r.oms.trades.values()
    assert (t.trade_id in r.oms.unread) is (stop == "rests")
    assert len(r.b.resting_stops(OCC)) == 1


# ---- a sell the broker shows late, beside two stops ------------------------------------------------------------------------------
def test_joined_a_sell_shown_late_beside_two_stops_is_left_beside_neither(tmp_path: Path) -> None:
    """A partial sell and one smaller stop are left alone when they are for different lots. Here a second stop has the lots
    the first one leaves: every stop of the trade is counted, not its own alone."""
    r, t, _, _, _ = two_stops(tmp_path)
    r.b.pos[OCC][0] += 3  # other free lots of the contract: the broker takes the sell beside both stops
    cid = r.oms._cid(t, "exit")
    r.b.place(OrderRequest(cid, OCC, "sell", 1, "limit", "day", AssetClass.OPTION, limit_price=Decimal("9.00")))
    settle, after = r.oms.adopt_shown, []

    def settles(open_orders: list[BrokerOrder]) -> None:
        settle(open_orders)
        after.append(sorted((x.type, x.qty - x.filled) for x in r.b.working(OCC)))

    r.oms.adopt_shown = settles  # type: ignore[method-assign]
    run_plain(r, 2)
    assert cid in t.exit_cids and t.held == 3
    assert after == [[("stop", 1), ("stop", 2)]]


def test_joined_a_sell_shown_late_that_closes_the_trade_leaves_neither_of_two_stops(tmp_path: Path) -> None:
    r, t, _, _, _ = two_stops(tmp_path)
    r.b.pos[OCC][0] += 3
    cid = r.oms._cid(t, "exit")
    r.b.place(OrderRequest(cid, OCC, "sell", 3, "limit", "day", AssetClass.OPTION, limit_price=Decimal("1.90")))
    cancel = r.b.cancel

    def filled_first(broker_order_id: str, *, protective: bool = True) -> None:
        o = r.b.orders[broker_order_id]
        if o.cid == cid and not o.filled:
            r.b.fill(o.id, "1.90")
        cancel(broker_order_id, protective=protective)

    r.b.cancel = filled_first  # type: ignore[method-assign]
    run_plain(r, 30)
    assert not t.active and r.b.working(OCC) == [] and r.b.held_qty(OCC) == 3


def test_joined_a_stop_shown_late_is_asked_to_end_again_when_the_trade_has_closed_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the trade is open a stop too many is ended with its own second stops (`_part_stops`). A closed trade has no
    such look, and other lots of the symbol would be sold by what rests on: the ask that never landed is made again."""
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    lost = _loses_cancels(r, old)
    _shown(old)
    polls(r, 2)
    r.b.fill(new.id, "19.50")
    polls(r, 3)
    assert not t.active and old.status == "new"
    lost.clear()
    polls(r, 100)  # past the time after which a cancel counts as lost
    assert old.status == "canceled" and r.b.working(SYM) == []


def test_joined_stops_refused_in_an_outage_give_no_try_back_when_a_sell_is_shown_late(tmp_path: Path) -> None:
    """From the outage's cut-off on a refused stop uses up no try (`Outage.keeps_trying`), so there is none to give back
    for it: the tries the trade had used up before stay used up."""
    s = Sim(tmp_path)
    s.t.rerests = 2
    s.lose()
    real = s.r.b.place
    refused: list[float] = []

    def place(req: Any) -> Any:
        if req.type == "stop" and s.age >= 70 and len(refused) < 3:
            refused.append(s.age)
            raise BrokerRejected(403, "insufficient qty")
        return real(req)

    s.r.b.place = place  # type: ignore[method-assign]
    s.run(95)
    s.store.down = False
    s.run_for(10)
    assert len(refused) == 3 and s.stop_rests() and s.t.rerests == 2
    s.r.b.pos[OCC][0] += 1  # another free lot of the contract
    cid = s.r.oms._cid(s.t, "exit")
    real(OrderRequest(cid, OCC, "sell", 1, "limit", "day", AssetClass.OPTION, limit_price=Decimal("9.00")))
    s.run_for(4)
    assert cid in s.t.exit_cids and s.t.rerests == 2


@pytest.mark.parametrize("held", [0, 2, 3])
def test_joined_the_cancel_of_a_stop_shown_late_takes_none_of_the_calls_the_trade_holds_for_its_own_way_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: int
) -> None:
    """The budget (P-BUD) and an order given back (FX-3): every stop of a trade is cancelled with a held call, and what
    the trade held before, for a stop of its own that is on its way out, it still holds afterwards."""
    r, t, old, _ = _hidden_stop(tmp_path, monkeypatch)
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    assert r.oms.s.reserve(t.trade_id, held)
    _shown(old)
    r.beat()
    r.oms.adopt_shown(r.b.open_orders())
    assert old.status == "canceled"
    assert [x.id for x in r.b.resting_stops(SYM)] == [t.stop_broker_id]
    assert bud.held(t.trade_id) == held


def _hidden_third(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Rig, Trade, str, Rec]:
    """Two stops of a trade, for 2 lots and for 1, and a third one between them that no list shows."""
    late: list[Rec] = []
    starts = next_process

    def hides_one_first(r: Rig) -> Any:
        (t,) = r.oms.active()
        r.b.pos[OCC][0] += 5  # other lots of the account, so the broker takes all three
        n = len(t.protect_cids)  # the next start's second stop finds this id taken, and uses the one after it
        o = r.b.place(stop_request(f"{t.trade_id}-p{n}", OCC, 2, AssetClass.OPTION, t.stop_price, None))
        late.append(r.b.orders[o.id])
        late[0].hidden, late[0].lag = True, 10**6
        rests = r.b.resting_stops
        monkeypatch.setattr(r.b, "resting_stops", lambda s: [x for x in rests(s) if not x.hidden])
        return starts(r)

    monkeypatch.setattr("unit.test_two_stops.next_process", hides_one_first)
    r, t, _, _, extra = two_stops(tmp_path)
    return r, t, extra, late[0]


@pytest.mark.parametrize("cancel", ["lands", "is_lost"])
def test_joined_a_stop_shown_late_beside_the_two_stops_of_a_trade_ends_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: str
) -> None:
    """Both stops of the trade are its own (a sell of a part was lost); a third one, which no list showed, turns up.
    Only that one goes: the lots of the second stop are never without one."""
    r, t, extra, late = _hidden_third(tmp_path, monkeypatch)
    mine = {t.stop_broker_id, extra}
    if cancel == "is_lost":
        _loses_a_cancel(r, late)
    _shown(late)
    for _ in range(12):
        polls(r, 1)
        assert mine <= {x.id for x in r.b.resting_stops(OCC)}
    assert late.status == "canceled" and resting(r) == [1, 2]


def _lots_bare(r: Rig, seconds: float) -> float:
    """Polls on. How long a lot had no stop, by the stops that rest whenever the gateway waits."""
    bare, last = 0.0, r.clock()

    def look() -> None:
        nonlocal bare, last
        now = r.clock()
        if sum(resting(r)) < r.b.held_qty(OCC) - 5:  # five lots are the account's other ones
            bare += (now - last).total_seconds()
        last = now

    r.clock.on_sleep.append(look)
    run_plain(r, seconds)
    r.clock.on_sleep.remove(look)
    return bare


def test_joined_a_restart_whose_first_open_orders_fail_ends_the_stop_shown_late_and_neither_of_the_trade_s_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next start reads the order list, with the third stop in it, before any open orders: nothing says yet that the
    trade's newest stop rests. Its leg does: it is newer, at the broker, and not ended."""
    r, t, extra, late = _hidden_third(tmp_path, monkeypatch)
    mine = {t.stop_broker_id, extra}
    _shown(late)
    lists, failed = r.b.open_orders, list[float]()

    def first_fails() -> list[BrokerOrder]:
        if not failed:
            failed.append(1)
            raise TransportError("open orders")
        return lists()

    r.clock.sleep(121)
    r.holder = "execution.serve.3"
    r.b.open_orders = first_fails  # type: ignore[method-assign]
    r.restart()
    assert _lots_bare(r, 60) == 0
    assert failed and late.status == "canceled" and mine == {x.id for x in r.b.resting_stops(OCC)}
    assert not [x for x in r.pages if x.startswith(("NO_STOP", "PROTECT_MISSING"))]


def test_joined_a_stop_shown_late_beside_a_working_sell_of_a_part_is_one_too_many(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Six lots under the trade's stop, four under the sell that works: a stop for four, shown now, has none of its own."""
    r, t, disk = opened(tmp_path, monkeypatch)
    ids = r.outbox.next_seq
    cid = f"{t.trade_id}-p{ids(t.trade_id, 'protect')}"  # an id used before, by a stop that no record has any more
    monkeypatch.setattr(r.outbox, "next_seq", lambda i, kind: ids(i, kind) + (kind == "protect"))
    _full_disk_exit(r, disk, 4)
    t = _restarted(r, disk)
    assert sorted((x.type, x.qty) for x in _on_sale(r)) == [("limit", 4), ("stop", LOTS - 4)]
    _more_lots(r)  # so the broker takes the third order
    late = r.b.orders[r.b.place(stop_request(cid, SYM, 4, AssetClass.STOCK, t.stop_price, None)).id]
    settles, after = r.oms.adopt_shown, list[str]()

    def then_looks(open_orders: list[BrokerOrder]) -> None:
        settles(open_orders)
        after.append(late.status)

    monkeypatch.setattr(r.oms, "adopt_shown", then_looks)
    polls(r, 1)
    assert after == ["canceled"] and t.held == LOTS


def _two_given_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raised: str = "0"
) -> tuple[Rig, Trade, Rec, Rec, Decimal]:
    """An earlier start gave the trade's stop for 2 lots back (its note). The process ended when the journal had the
    second stop, for the third lot and at a level `raised` by so much, and the trade's file had not. The next start
    has made that one the trade's stop; nothing was polled yet."""
    starts = next_process

    def raises_first(r: Rig) -> None:
        starts(r)
        (t,) = r.oms.active()
        t.stop_price += Decimal(raised)

    monkeypatch.setattr("unit.test_two_stops.next_process", raises_first)
    r, t, _, _, extra = two_stops(tmp_path)
    r.b.pos[OCC][0] += 5
    old, second = r.b.orders[t.stop_broker_id], t.protect_cids.pop()
    assert r.outbox.legs[second].broker_id == extra
    level, t.stop_price = t.stop_price, old.stop or Decimal(0)
    t.notes = [n for n in t.notes if n[1] != "PART_STOP_RESTED"]
    r.oms.note(t, "ORDER_FOUND_AT_BROKER", "protect", t.stop_cid)
    r.clock.sleep(121)
    r.holder = "execution.serve.3"
    r.restart()
    (t,) = r.oms.trades.values()
    assert t.stop_broker_id == extra and t.stop_price == level
    return r, t, old, r.b.orders[extra], level


def test_joined_a_stop_given_back_at_an_earlier_start_is_kept_when_the_next_finds_a_newer_one_for_other_lots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stop for 2 lots covers lots of its own, at the trade's level, and is not one too many."""
    r, _, old, second, _ = _two_given_back(tmp_path, monkeypatch)
    assert _lots_bare(r, 60) == 0
    assert {old.id, second.id} == {x.id for x in r.b.resting_stops(OCC)}
    assert not [x for x in r.pages if x.startswith(("NO_STOP", "PROTECT_MISSING"))]


def _bare_in_a_raise(tmp_path: Path) -> float:
    """How long the lots of a trade have no stop while an engine raises it."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    t = option_entry(r, 3)
    r.b.pos[OCC][0] += 5
    polls(r, 1)
    bare, last = 0.0, r.clock()

    def look() -> None:
        nonlocal bare, last
        bare += 0.0 if sum(resting(r)) >= 3 else (r.clock() - last).total_seconds()
        last = r.clock()

    r.b.slow_cancel = True
    r.clock.on_sleep += [r.b.settle, look]
    level = t.stop_price + Decimal("0.10")
    assert r.oms.move_stop(t, level, {p.symbol: p for p in r.b.positions()}, r.b.open_orders()) == ""
    run_plain(r, 10)
    return bare


def test_joined_a_stop_from_before_a_raise_that_is_shown_late_is_not_kept_under_the_trade_s_level(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same with the trade raised after the stop for 2 lots was sent (FF-5: a stop is never lowered). Kept, it would
    leave those lots at the old level until a higher raise: the same one again is refused. It ends, and they get their
    stop at the trade's level, without one for no longer than in an ordinary raise."""
    r, t, old, second, level = _two_given_back(tmp_path, monkeypatch, "0.10")
    r.b.slow_cancel = True
    r.clock.on_sleep.append(r.b.settle)
    assert old.stop is not None and old.stop < level
    bare = _lots_bare(r, 60)
    assert old.status == "canceled" and second.status == "new" and resting(r) == [1, 2]
    assert {x.stop for x in r.b.resting_stops(OCC)} == {level} and t.stop_price == level
    assert 0 < bare <= _bare_in_a_raise(tmp_path / "raise") <= 2
    assert not [x for x in r.pages if x.startswith(("NO_STOP", "PROTECT_MISSING"))]


def _asks(r: Rig, o: Rec, answers: list[Exception | None] | None = None) -> list[float]:
    """When the cancel of `o` is asked, in seconds from now. None of them is carried out; `answers`: what they raise."""
    real, start, asked = r.b.cancel, r.clock(), list[float]()

    def cancels(broker_order_id: str, *, protective: bool = True) -> None:
        if broker_order_id != o.id:
            real(broker_order_id, protective=protective)
            return
        asked.append((r.clock() - start).total_seconds())
        if answers and (e := answers.pop(0)) is not None:
            raise e

    r.b.cancel = cancels  # type: ignore[method-assign]
    return asked


@pytest.mark.parametrize("second", ["is_lost", "is_refused", "gets_no_answer", "ends_the_poll"])
def test_joined_a_lost_cancel_of_a_stop_shown_late_is_asked_again_once_in_seconds_and_then_after_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second: str
) -> None:
    """Two rules see the same stop too many: the one for orders given back late reads it once (FX-8) and takes its
    cancel as lost after three minutes, the one for a second stop asks and reads every ten seconds. It is asked again
    after ten seconds once, whatever comes of that, and without a read; then the first rule holds. More often it would
    take the calls another trade's close needs. NAMED LIMIT: with the second cancel lost too, two stops rest over the
    same lots for about 195 s."""
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    how = {
        "is_lost": None,
        "is_refused": RateLimited("cancel"),
        "gets_no_answer": TransportError("no answer"),
        "ends_the_poll": RuntimeError("no answer anybody expects"),
    }[second]
    asked = _asks(r, old, [None, how, None])
    _shown(old)
    polls(r, 1)
    assert len(asked) == 1
    reads = _reads_of(r, old)
    for _ in range(80):
        with contextlib.suppress(RuntimeError):
            polls(r, 1)
    assert reads == [] and len(asked) == 2 and 10 <= asked[1] - asked[0] <= 14
    polls(r, 25)
    assert len(asked) == 3 and 180 <= asked[2] - asked[0] <= 200
    assert t.stop_broker_id == new.id and new in r.b.resting_stops(SYM) and t.held == 10


@pytest.mark.parametrize("before", [1, 2])
def test_joined_a_restart_asks_the_cancel_of_a_stop_shown_late_once_more_and_not_every_ten_seconds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: int
) -> None:
    """The process ends after the first ask, or after the second. The next one knows the stop for one shown late (its
    note) and that its cancel was asked (the journal)."""
    r, _, old, new = _hidden_stop(tmp_path, monkeypatch)
    asked = _asks(r, old)
    _shown(old)
    polls(r, 1 if before == 1 else 10)
    assert len(asked) == before
    asked.clear()
    t = _restarted_again(r)
    reads = _reads_of(r, old)
    polls(r, 80)
    assert len(asked) == 1 and len(reads) <= r.oms.s.confirm_polls + 1
    assert t.stop_broker_id == new.id and new in r.b.resting_stops(SYM)
    polls(r, 15)
    assert len(asked) == 2  # taken as lost, as any


@pytest.mark.parametrize(("since", "free"), [(3, 0), (3, 1), (3, 2), (3, 3), (3, 6), (40, None)])
def test_joined_the_second_ask_for_a_stop_shown_late_never_delays_a_close_of_kill_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, since: int, free: int | None
) -> None:
    """Kill 3 comes `since` polls after the first ask: as the second falls due, with `free` calls left in the windows,
    and later, with what the polls themselves have used. The other trade is closed as soon as with no second ask."""

    def closed_after(tmp: Path) -> float:
        with monkeypatch.context() as mp:
            r = Rig(tmp)
            r.arm(max_positions=4)
            r.entered()
            r.entered(symbol="DEF", qty=LOTS)
            disk = Disk(mp, r)
            _full_disk_exit(r, disk, dies_at="")
            (old,) = r.b.resting_stops(SYM)
            old.hidden, old.lag = True, 10**6
            _more_lots(r)
            disk.full = None
            _restart_production(r)
            polls(r, 5)
            asked = _asks(r, old)
            bud, _ = _metered(r)
            bud.set_floor(protective_floor(4))
            _shown(old)
            while not asked:
                polls(r, 1)
            polls(r, since)
            if free is not None:
                key = "what stays free"
                while bud.reserve(key, bud.held(key) + 1):
                    pass
                bud.release(key, min(free, bud.held(key)))
                _other_traffic(bud)
                bud.release(key)
            (other,) = [x for x in r.oms.trades.values() if x.symbol == "DEF"]
            r.fill_sells_when_sleeping("DEF")
            r.fill_sells_when_sleeping("DEF", "market", "19.98")
            start = r.clock()
            r.kill(3)
            while other.state != "closed":
                polls(r, 1)
                assert (r.clock() - start).total_seconds() < 120
            return (r.clock() - start).total_seconds()

    with_it = closed_after(tmp_path / "with")
    monkeypatch.setattr(OMS, "_ask_once_more", lambda *_: None)
    assert with_it <= closed_after(tmp_path / "without")


def test_joined_the_second_ask_for_a_stop_shown_late_waits_for_calls_that_no_trade_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every call that is left is held for the closes of other trades (`RateBudget.reserve`): none of them is taken, and
    the one ask is not used up by the wait."""
    r, _, old, _ = _hidden_stop(tmp_path, monkeypatch)
    asked = _asks(r, old)
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    _shown(old)
    polls(r, 1)
    assert len(asked) == 1
    settles, key = r.oms.adopt_shown, "another trade's close"

    def held_first(open_orders: list[BrokerOrder]) -> None:
        while bud.reserve(key, bud.held(key) + 1):  # the poll has read its lists: what is left now is held
            pass
        settles(open_orders)

    monkeypatch.setattr(r.oms, "adopt_shown", held_first)
    for _ in range(15):
        polls(r, 1)
        assert len(asked) == 1 and bud.held(key) > 0
        bud.release(key)
    monkeypatch.setattr(r.oms, "adopt_shown", settles)
    polls(r, 1)
    assert len(asked) == 2 and asked[1] - asked[0] > 25
    polls(r, 40)
    assert len(asked) == 2


CLOSED_LATE = pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="stuck cancel of a stop, close-in-turn part 3"
)  # what these cases do show: `test_joined_the_trade_that_waits_for_a_stuck_cancel_keeps_its_stop_and_is_closed_after_it`
LATER = [175, 182, 186, 215, 400]


def _stuck_beside_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answers: list[Exception | None], *, being_cancelled: bool = False
) -> tuple[Rig, Rec, Trade, list[float]]:
    """Two trades. A stop of the first is shown late; its cancel is never carried out, and answered with `answers`.
    `being_cancelled`: the broker shows it so from then on."""
    r = Rig(tmp_path)
    r.arm(max_positions=4)
    r.entered()
    r.entered(symbol="DEF", qty=LOTS)
    disk = Disk(monkeypatch, r)
    _full_disk_exit(r, disk, dies_at="")
    (old,) = r.b.resting_stops(SYM)
    old.hidden, old.lag = True, 10**6
    _more_lots(r)
    disk.full = None
    _restart_production(r)
    polls(r, 5)
    asked = _asks(r, old, answers)
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    if being_cancelled:
        cancel = r.b.cancel

        def shows_it(broker_order_id: str, *, protective: bool = True) -> None:
            cancel(broker_order_id, protective=protective)
            if broker_order_id == old.id:
                old.status = "pending_cancel"

        r.b.cancel = shows_it  # type: ignore[method-assign]
    _shown(old)
    (other,) = [x for x in r.oms.trades.values() if x.symbol == "DEF"]
    r.fill_sells_when_sleeping("DEF")
    r.fill_sells_when_sleeping("DEF", "market", "19.98")
    return r, old, other, asked


def _refusals(n: int = 400) -> list[Exception | None]:
    return [BrokerRejected(422, "order is not cancelable") for _ in range(n)]


@pytest.mark.parametrize("since_s", [5, 9, *(pytest.param(x, marks=CLOSED_LATE) for x in LATER)])
def test_joined_a_cancel_of_a_stop_shown_late_that_is_refused_from_the_second_ask_on_leaves_kill_3_its_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, since_s: int
) -> None:
    """The first cancel is taken and never carried out; the one more after ten seconds is refused, and so is every one
    after the three minutes (FX-8). Whenever kill 3 comes, the other trade is closed in seconds."""
    r, _, other, asked = _stuck_beside_another(tmp_path, monkeypatch, [None, *_refusals()])
    first = r.clock()
    while (r.clock() - first).total_seconds() < since_s:
        polls(r, 1)
    start = r.clock()
    r.kill(3)
    while other.state != "closed":
        polls(r, 1)
        assert (r.clock() - start).total_seconds() <= 15
    assert len([x for x in asked if x < 170]) <= 2


@pytest.mark.parametrize(
    ("since_s", "case"),
    [
        *((x, "refused_the_second_time") for x in LATER),
        *((400, x) for x in ("refused_every_time", "being_cancelled", "never_refused")),
    ],
)
def test_joined_the_trade_that_waits_for_a_stuck_cancel_keeps_its_stop_and_is_closed_after_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, since_s: int, case: str
) -> None:
    """The cases of CLOSED_LATE, and all they may show: the other trade is closed late, soon after the stuck cancel has
    ended. Until then a stop or a sell of its own is out for all its lots, never for more; without one is it at most
    from one poll to the next, when no call is left to confirm the stop's cancel in the same one (nothing of the stuck
    stop: any close with nearly full windows). The first trade sends no sell while its stop can still fill, and
    nothing is sold twice."""
    answers = {"refused_every_time": _refusals(), "never_refused": []}.get(case, [None, *_refusals()])
    r, old, other, _ = _stuck_beside_another(tmp_path, monkeypatch, answers, being_cancelled=case == "being_cancelled")
    r.fill_sells_when_sleeping(SYM)
    r.fill_sells_when_sleeping(SYM, "market", "19.98")
    start = r.clock()
    while (r.clock() - start).total_seconds() < since_s:
        polls(r, 1)
    bare, last = 0.0, r.clock()

    def look() -> None:
        nonlocal bare, last
        now, held = r.clock(), r.b.held_qty("DEF")
        out = sum(x.qty - x.filled for x in r.b.working("DEF") if x.side == "sell")
        assert out <= held
        bare += (now - last).total_seconds() if out < held else 0
        last = now

    def sent(symbol: str) -> int:
        return len([x for x in r.b.orders.values() if (x.symbol, x.side) == (symbol, "sell") and x.type != "stop"])

    def sold(symbol: str) -> int:
        return sum(f.qty for f in r.b.fill_log if (f.symbol, f.side) == (symbol, "sell"))

    r.clock.on_sleep.append(look)
    before = sent(SYM)
    r.pages.clear()
    r.kill(3)
    start = r.clock()
    while (r.clock() - start).total_seconds() < 300:
        polls(r, 1)
    assert sent(SYM) == before  # its stop can still fill
    r.b._cancel_now(old)
    ended = r.clock()
    while other.state != "closed":
        polls(r, 1)
        assert (r.clock() - ended).total_seconds() <= 30
    assert bare <= 2.5 and not [x for x in r.pages if x.startswith(("PROTECT_MISSING", "UNPROTECTED", "NO_STOP"))]
    polls(r, 60)
    assert {t.state for t in r.oms.trades.values()} == {"closed"} and (sold(SYM), sold("DEF")) == (LOTS, LOTS)
