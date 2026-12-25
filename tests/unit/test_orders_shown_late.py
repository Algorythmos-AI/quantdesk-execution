"""FX-3 and FX-4: the broker's order list is late, or cannot be read for a long time.

FX-3. An order an earlier process sent and could write down nowhere is looked for once, in the broker's own list
(`test_orders_given_back.py`). A list that does not show it yet leaves it unknown: its lots get a stop beside it, and
with other free lots of the symbol, or a broker that does not hold the lots of a working sell back, they can be sold
twice. So every poll's open orders are looked at too: a sell or a stop there that carries an active trade's own client
order id, for its contract, and that the outbox lacks is given back to the trade. The stop that rests stays; what was
found late beside it is cancelled. An order of this process whose answer is still out is in the outbox before it is
sent, so it is never taken for a lost one.

FX-4. While the list cannot be read the trades of the process before are held, and lots without a stop get none. That
hold is bounded: after the window an order the broker never showed has (120 s), two fresh views in a row that show
every lot held and free and no sell working on it end it. Without that evidence the hold goes on, and a trade with no
stop resting is paged.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger

from doubles.fake_broker import Rec
from doubles.rig import Rig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import OrderRequest
from unit.test_exit_saves_unwritten import LOTS, SYM, exit_doc, opened, polls, sells
from unit.test_orders_given_back import LEASE_RUNS_OUT_S, _full_disk_exit, _more_lots, _no_space, _restarted

FOUND = "ORDER_FOUND_AT_BROKER"


def _notes(t: Trade, code: str) -> list[list[Any]]:
    return [n[1:] for n in t.notes if n[1] == code]


def _trade_sold(r: Rig) -> int:
    """What the trade's own orders sold (not the other lots)."""
    return sum(o.filled for o in r.b.orders.values() if o.side == "sell")


def _on_sale(r: Rig) -> list[Rec]:
    return [o for o in r.b.working(SYM) if o.status != "held"]


def _hidden_sell(tmp: Path, mp: pytest.MonkeyPatch, *, lax: bool, others: int) -> tuple[Rig, Trade, Rec]:
    """A sell of the ten lots that no record has works at the broker, and no list shows it. The next process has read
    the list and put a stop beside it, where the broker takes one."""
    r, _, disk = opened(tmp, mp)
    r.b.holds_lots_back = not lax
    _full_disk_exit(r, disk)
    (sell,) = [x for x in r.b.working(SYM) if x.type == "limit"]
    sell.hidden, sell.lag = True, 10**6
    if others:
        _more_lots(r, others)
    t = _restarted(r, disk)
    polls(r, 3)
    assert t.exit_cids == [] and not r.oms.unread
    return r, t, sell


def _shown(o: Rec) -> None:
    o.hidden, o.lag = False, 0


def _restarted_again(r: Rig) -> Trade:
    r.clock.sleep(LEASE_RUNS_OUT_S)
    r.holder = "execution.serve.3"
    r.restart()
    (t,) = r.oms.trades.values()
    return t


BROKERS = pytest.mark.parametrize(
    ("lax", "others"), [(True, 0), (False, LOTS), (True, LOTS)], ids=["lax", "other_lots", "lax-other_lots"]
)


@BROKERS
@pytest.mark.parametrize("filled", [0, 4], ids=["unfilled", "part_filled"])
def test_fx3_a_sell_the_open_orders_show_later_is_the_trade_s_and_no_lot_is_sold_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filled: int, lax: bool, others: int
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=lax, others=others)
    (stop,) = r.b.resting_stops(SYM)  # beside the sell: the limit that stays while nothing shows it
    if filled:
        r.b.fill(sell.id, "19.98", qty=filled)
    _shown(sell)
    polls(r, 1)
    assert _notes(t, FOUND) == [[FOUND, "exit", sell.cid]] and t.exit_cids == [sell.cid]
    assert r.b.orders[sell.id].status == "canceled" and t.held == LOTS - filled
    polls(r, 2)
    assert [(x.type, x.qty) for x in _on_sale(r)] == [("stop", LOTS - filled)]
    assert filled or r.b.resting_stops(SYM)[0].id == stop.id  # the stop that rests is not touched for it
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 10)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


def test_fx3_with_no_other_lots_the_sell_shown_later_is_followed_and_the_stop_goes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The broker refuses every stop beside it. Once it is shown it ends in its time and the lots are the trade's."""
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=0)
    assert r.b.resting_stops(SYM) == []
    _shown(sell)
    polls(r, 1)
    assert t.exit_cids == [sell.cid] and r.b.orders[sell.id].status == "canceled"
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 40)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


def test_fx3_a_sell_that_fills_while_its_cancel_is_out_takes_the_stop_with_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    r.b.slow_cancel = True
    _shown(sell)
    polls(r, 2)
    assert len(r.b.resting_stops(SYM)) == 1 and r.b.orders[sell.id].status == "new"  # asked, and not landed
    r.b.fill(sell.id, "19.98")
    r.b.slow_cancel = False
    polls(r, 3)
    assert t.state == "closed" and t.held == 0 and _trade_sold(r) == LOTS and _on_sale(r) == []


@pytest.mark.parametrize("found_by", ["open_orders", "next_start"])
def test_fx3_a_sell_whose_id_the_next_exit_was_refused_for_is_found_all_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, found_by: str
) -> None:
    """An exit asked before the hidden sell is shown takes its number: the broker refuses the id. The refused leg is in
    the outbox under that id, and is not the order the broker has."""
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    r.submit(exit_doc(r, 19.97))
    assert r.outbox.legs[sell.cid].state is S.REFUSED and "DUPLICATE_TERMS_DIFFER" in r.pages
    _shown(sell)
    if found_by == "next_start":
        t = _restarted_again(r)
    polls(r, 2)
    assert len(_notes(t, FOUND)) == 1 and t.exit_cids == [sell.cid]
    assert r.b.orders[sell.id].status == "canceled" and [x.type for x in _on_sale(r)] == ["stop"]
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    polls(r, 10)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


def _hidden_stop(tmp: Path, mp: pytest.MonkeyPatch) -> tuple[Rig, Trade, Rec, Rec]:
    """The exit's sell was refused and the stop went back, all on a full disk; no list shows that stop, and with other
    lots free the next process rests one of its own."""
    r, _, disk = opened(tmp, mp)
    _full_disk_exit(r, disk, dies_at="")
    (old,) = r.b.resting_stops(SYM)
    old.hidden, old.lag = True, 10**6
    _more_lots(r)
    t = _restarted(r, disk)
    polls(r, 3)
    # the id of the hidden one is taken: the broker refuses it, and the next is used
    (new,) = [x for x in r.b.resting_stops(SYM) if x.id != old.id]
    assert t.stop_broker_id == new.id
    return r, t, old, new


def test_fx3_an_older_stop_shown_later_never_takes_the_place_of_the_one_that_rests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    _shown(old)
    polls(r, 1)
    assert t.stop_broker_id == new.id and [x.id for x in r.b.resting_stops(SYM)] == [new.id]
    assert "PROTECT_MISSING_T1" not in r.pages[-3:]
    r.fill_sells_when_sleeping(SYM)
    assert r.submit(exit_doc(r)).status == "accepted"
    polls(r, 2)
    assert t.state == "closed" and _trade_sold(r) == LOTS and _on_sale(r) == []


@pytest.mark.parametrize("journal", ["written", "full"])
def test_fx3_an_order_of_this_process_whose_answer_is_still_out_is_never_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal: str
) -> None:
    """The open orders show the order before its own answer is in. The outbox had it before it was sent, whatever the
    disk took, so there is nothing to give back."""
    r, t, _ = opened(tmp_path, monkeypatch)
    place, seen = r.b.place, []

    def places(req: OrderRequest) -> Any:
        o = place(req)
        view = r.b.open_orders()
        assert req.client_order_id in [x.client_order_id for x in view]
        legs, named = dict(r.outbox.legs), (list(t.exit_cids), list(t.protect_cids), t.stop_cid)
        r.oms.adopt_shown(view)
        assert r.outbox.legs == legs and named == (list(t.exit_cids), list(t.protect_cids), t.stop_cid)
        seen.append(req.type)
        return o

    r.b.place = places  # type: ignore[method-assign]
    if journal == "full":
        monkeypatch.setattr(ledger, "append", _no_space)
    r.submit(r.intent("exit", qty=4, limit=19.98, stop=None))  # the rest's stop, the sell, and the stop that goes back
    polls(r, 3)
    assert seen[:2] == ["stop", "limit"] and _notes(t, FOUND) == []
    assert [(x.type, x.qty) for x in _on_sale(r)] == [("stop", LOTS)] and len(sells(r)) == 1


def test_fx3_a_send_that_timed_out_is_settled_by_its_own_leg_and_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, _ = opened(tmp_path, monkeypatch)
    r.b.lookup_lag = 50  # no lookup by id finds it; the open orders do

    def times_out(req: OrderRequest) -> None:
        if req.type == "limit":
            r.b.fail_next_place = "lost_response"

    r.b.on_place.append(times_out)
    r.submit(exit_doc(r))
    legs = set(r.outbox.legs)
    polls(r, 1)
    assert set(r.outbox.legs) == legs and _notes(t, FOUND) == [] and len(sells(r)) == 1


def test_fx3_an_order_shown_while_another_process_has_the_lease_is_not_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    _shown(sell)
    r.lease_store.rows["live-main"] = ["execution.other", 99, r.clock() + dt.timedelta(seconds=60)]
    polls(r, 5)
    assert _notes(t, FOUND) == [] and r.b.orders[sell.id].status == "new"
    r.clock.sleep(60)
    polls(r, 2)
    assert len(_notes(t, FOUND)) == 1 and r.b.orders[sell.id].status == "canceled"


@pytest.mark.parametrize("wrong", ["contract", "side", "id"])
def test_fx3_an_order_shown_that_is_not_the_trade_s_by_id_contract_and_side_is_not_adopted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong: str
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    _shown(sell)
    if wrong == "contract":
        sell.symbol = "XYZ"
    elif wrong == "side":
        sell.side = "buy"
    else:
        sell.cid = "somebody-else-1"
    polls(r, 2)
    assert _notes(t, FOUND) == [] and t.exit_cids == []


def test_fx3_an_order_that_cannot_be_given_back_does_not_stop_the_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, t, sell = _hidden_sell(tmp_path, monkeypatch, lax=False, others=LOTS)
    _shown(sell)
    adopt = r.outbox.adopt

    def fails(*a: Any, **k: Any) -> Any:
        raise ValueError("not understood")

    r.outbox.adopt = fails  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(SYM, "market")
    polls(r, 2)
    assert r.gw.last_view == r.clock() and len(r.b.resting_stops(SYM)) == 1 and _notes(t, FOUND) == []
    r.outbox.adopt = adopt  # type: ignore[method-assign]
    polls(r, 1)
    assert len(_notes(t, FOUND)) == 1
