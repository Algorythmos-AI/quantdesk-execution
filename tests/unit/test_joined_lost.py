"""Joined: what the lost and unread orders (a second stop, one lookup a round, the order list) meet in the other branches."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import Rec
from doubles.night import NightRig, option_trade, run
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.budget import protective_floor
from quantdesk_execution.oms.sender import SELL_CALLS
from quantdesk_execution.oms.turns import LookupTurns
from quantdesk_execution.protect.orders import stop_request
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest
from unit.test_budget_floor import _metered
from unit.test_database_lost import Sim, Store
from unit.test_exit_saves_unwritten import SYM, polls
from unit.test_orders_shown_late import _hidden_stop, _loses_a_cancel, _loses_cancels, _shown
from unit.test_t1_t2_exit_and_restart import next_process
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


@pytest.mark.parametrize("cancel", ["lands", "is_lost"])
def test_joined_a_stop_shown_late_beside_the_two_stops_of_a_trade_ends_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: str
) -> None:
    """Both stops of the trade are its own (a sell of a part was lost); a third one, which no list showed, turns up.
    Only that one goes: the lots of the second stop are never without one."""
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
    mine = {t.stop_broker_id, extra}
    if cancel == "is_lost":
        _loses_a_cancel(r, late[0])
    _shown(late[0])
    for _ in range(12):
        polls(r, 1)
        assert mine <= {x.id for x in r.b.resting_stops(OCC)}
    if cancel == "lands":
        assert late[0].status == "canceled" and resting(r) == [1, 2]
