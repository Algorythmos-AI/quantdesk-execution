"""Scenes of the general review of the faults part (57d58fb..154a745). Each says what SHOULD hold.
On 154a745 the reviewer expects (from reading, not run): a, b, c, d, h FAIL; e, f, g pass. A failure confirms
the finding only when it is this one: a and h: `BrokerRejected` out of `gw.poll`; b: the last assert (no stop of DEF);
c: the last assert (the old stop is still on sale); d: the last assert (closed, or no stop). Any earlier assert is a
fault of the scene."""
import datetime as dt

import pytest

from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.broker.budget import protective_floor
from doubles.rig import Rig
from unit.test_budget_floor import _metered
from unit.test_exit_saves_unwritten import LOTS, SYM, exit_doc, opened, polls
from unit.test_exits_under_faults import Disk
from unit.test_orders_given_back import _full_disk_exit, _more_lots, _restarted
from unit.test_orders_shown_late import (
    _hidden_stop, _loses_a_cancel, _on_sale, _restart_production, _restarted_again, _shown,
)
from unit.test_own_stop_after_restart import World, _own, _rest_goes, part_sold


def _entry_read(w, answer):
    """The broker's answer to a read of the entry, from here on. Everything else answers as before."""
    real, parent = w.r.b.get, _own(w).parent

    def get(broker_id, *, priority=False):
        return answer() if broker_id == parent else real(broker_id, priority=priority)

    w.r.b.get = get


def _refuses():
    raise BrokerRejected(403, "read refused")  # as `AlpacaBroker._read` does for every 4xx but 404 and 429


def test_a_a_refused_read_of_the_entry_does_not_end_the_poll(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, others=LOTS)
    part_sold(w)
    _rest_goes(w, "raise")
    w.restart()
    _entry_read(w, _refuses)
    w.polls(3)
    assert w.r.gw.last_view == w.r.clock()


def test_b_another_trade_gets_its_stop_while_that_read_is_refused(tmp_path, monkeypatch):
    r = Rig(tmp_path)
    r.arm(max_positions=4)
    r.entered()
    r.entered(symbol="DEF", qty=LOTS)
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status == "accepted"
    parent = next(o.parent for o in r.b.orders.values() if o.symbol == SYM and o.parent)
    r.clock.sleep(120)
    r.holder = "execution.serve.2"
    r.restart()
    real = r.b.get

    def get(broker_id, *, priority=False):
        return _refuses() if broker_id == parent else real(broker_id, priority=priority)

    r.b.get = get
    r.b._cancel_now(r.b.resting_stops("DEF")[0])
    raised = 0
    for _ in range(30):
        try:
            polls(r, 1)
        except BrokerRejected:  # `serve_loop` logs it and polls again
            raised += 1
    print("polls that ended with the refused read:", raised, "of 30")
    assert len(r.b.resting_stops("DEF")) == 1


def test_h_a_restart_with_a_refused_key_still_pages(tmp_path, monkeypatch):
    """Every read answers 401 (`_view`: "the poll goes on"). The stop was raised, so the entry is asked for."""
    w = World(tmp_path, monkeypatch, others=LOTS)
    part_sold(w)
    _rest_goes(w, "raise")
    w.restart()
    for name in ("account", "open_orders", "positions", "position", "orders_since", "get", "get_by_client_id"):
        monkeypatch.setattr(w.r.b, name, lambda *a, **k: _refuses(), raising=True)
    w.polls(30)
    assert "BROKER_VIEW_STALE" in w.r.pages and "ORDER_LIST_UNREADABLE" in w.r.pages


@pytest.mark.parametrize("then", ["rests", "closed"])
def test_c_a_stop_shown_late_is_still_ended_after_one_more_restart(tmp_path, monkeypatch, then):
    """The cancel of the late stop never lands, and the process starts again before it is asked anew."""
    r, t, old, new = _hidden_stop(tmp_path, monkeypatch)
    _loses_a_cancel(r, old)
    _shown(old)
    polls(r, 2)
    assert old.status == "new" and t.stop_broker_id == new.id
    t = _restarted_again(r)
    if then == "closed":
        polls(r, 3)
        r.fill_sells_when_sleeping(SYM)
        r.submit(exit_doc(r))
    polls(r, 150)  # 300 s: past the time of a lost cancel
    print("state", t.state, "on sale", [(x.type, x.qty, x.id == old.id) for x in _on_sale(r)])
    assert [x.id for x in _on_sale(r)] == ([] if t.state == "closed" else [new.id])


def test_d_a_stop_shown_late_gives_the_tries_back_as_a_sell_does(tmp_path, monkeypatch):
    """No other lots: the hidden stop holds all ten, so ours are refused (403) and protection is given up. Once it is
    shown and is the trade's stop, an ordinary raise must raise it, not close the trade."""
    r, _, disk = opened(tmp_path, monkeypatch)
    _full_disk_exit(r, disk, dies_at="")
    (old,) = r.b.resting_stops(SYM)
    old.hidden, old.lag = True, 10**6
    t = _restarted(r, disk)
    for _ in range(12):
        polls(r, 1)
        if t.protect_given_up:
            break
    print("given up", t.protect_given_up, "tries", t.rerests, "refused 403", dict(r.oms._stops_refused))
    assert t.protect_given_up
    _shown(old)
    polls(r, 3)
    assert t.stop_broker_id == old.id
    r.clock.sleep(61)  # past the one close a minute
    polls(r, 1)
    r.fill_sells_when_sleeping(SYM)
    r.submit(r.intent("protect", stop=19.5, reason="TRAIL"))
    polls(r, 3)
    print("state", t.state, "given up", t.protect_given_up, "on sale", [(x.type, x.qty, x.stop) for x in _on_sale(r)])
    assert t.state == "open" and [x.type for x in _on_sale(r)] == ["stop"]


@pytest.mark.parametrize("need", ["stop", "kill3"])
def test_e_a_422_as_the_adapter_gives_it(tmp_path, monkeypatch, need):
    """`AlpacaBroker.cancel` returns on a 422: the cancel counts as taken. How often is it asked, and does the other
    trade get its calls?"""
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
    cancel, asked = r.b.cancel, []

    def cancels(broker_order_id, *, protective=True):
        if broker_order_id == old.id:
            asked.append(r.clock())  # 422: no error, and nothing happens
            return
        cancel(broker_order_id, protective=protective)

    r.b.cancel = cancels
    bud, _ = _metered(r)
    bud.set_floor(protective_floor(4))
    _shown(old)
    polls(r, 200)
    (other,) = [x for x in r.oms.trades.values() if x.symbol == "DEF"]
    r.fill_sells_when_sleeping("DEF")
    start = r.clock()
    if need == "stop":
        r.b._cancel_now(r.b.resting_stops("DEF")[0])
    else:
        r.kill(3)
    while not (r.b.resting_stops("DEF") if need == "stop" else other.state == "closed"):
        polls(r, 1)
        assert (r.clock() - start).total_seconds() <= {"stop": 4, "kill3": 15}[need]
    gaps = [(b - a).total_seconds() for a, b in zip(asked, asked[1:])]
    print("asked", len(asked), "times, seconds apart", gaps)
    assert len(asked) > 1 and min(gaps) >= dt.timedelta(minutes=3).total_seconds()


def test_f_an_entry_shown_without_its_stop_holds_the_trade_for_good(tmp_path, monkeypatch):
    """Shows what happens now, not what should: the broker answers for the entry and shows no stop leg."""
    from dataclasses import replace

    w = World(tmp_path, monkeypatch, others=LOTS)
    part_sold(w)
    _rest_goes(w, "raise")
    t = w.restart()
    real, parent = w.r.b.get, _own(w).parent
    _entry_read(w, lambda: replace(real(parent), legs=()))
    w.r.kill(3)
    w.polls(300)
    print("state", t.state, "pages", sorted(set(w.r.pages)))
    assert t.state != "closed" and t.trade_id in w.r.oms.unread


def test_g_an_ordinary_restart_with_an_option_reads_the_list_once(tmp_path, monkeypatch):
    from doubles.rig import OCC

    w = World(tmp_path, monkeypatch)
    r = w.r
    r.arm()
    r.quotes.set(OCC, "1.99", "2.01")
    doc = r.intent(engine="options_clone", option=True, qty=2, limit=2.0, stop=1.5)
    r.submit(doc)
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    w.polls(2)
    w.restart()
    asked, real, before, sent = [], r.b.orders_since, dict(r.b.calls), len(r.b.placed)

    def orders_since(after):
        asked.append(after)
        return real(after)

    r.b.orders_since = orders_since
    w.polls(300)
    print("calls", {k: v - before.get(k, 0) for k, v in r.b.calls.items()}, "lists", len(asked))
    assert len(asked) == 1 and len(r.b.placed) == sent
