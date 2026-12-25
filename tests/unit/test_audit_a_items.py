"""Audit of 2026-12-17, A1, A2 and A4: one named test (or more) per finding. Each is in scripts/red_green.py: the guard
broken, the test red, restored, green.

A1: a trade whose sells were refused three times still closes on a flatten (kill 3, session end, expiry), one collared
    limit a BLOCKED_SELL_EVERY at most, and a sell the broker takes ends the block.
A2: a stop whose send was lost is settled ABSENT in about 30 s, not 120 s, so a filled option is protected again well
    inside the 60-s rule.
A4: a stop leg settled ABSENT is not a working stop: the unprotected latch counts the trade.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.manager import BLOCKED_SELL_EVERY, MAX_SELL_REFUSALS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import OrderRequest


def _refusing_limit_sells(r: Rig) -> tuple[dict[str, bool], list[OrderRequest]]:
    """The broker refuses every limit and market sell while `refuse["on"]`; every sell asked is kept in `asked`."""
    real, refuse, asked = r.b.place, {"on": True}, []

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type in ("limit", "market"):
            asked.append(req)
            if refuse["on"]:
                raise BrokerRejected(403, "no")
        return real(req)

    r.b.place = place  # type: ignore[method-assign]
    return refuse, asked


def _blocked(r: Rig) -> tuple[Trade, dict[str, bool], list[OrderRequest]]:
    r.arm()
    _, t = r.entered()
    refuse, asked = _refusing_limit_sells(r)
    for i in range(MAX_SELL_REFUSALS):
        r.submit(r.intent("exit", qty=10, limit=19.9 - i / 100, stop=None, reason=f"X{i}"))
    assert t.sell_blocked and t.sell_refusals == MAX_SELL_REFUSALS and len(asked) == MAX_SELL_REFUSALS
    assert r.pages.count("SELL_REFUSED_REPEATEDLY") == 1 and r.b.resting_stops("ABC")
    return t, refuse, asked


def _polls(r: Rig, seconds: float, every: float = 2.0) -> None:
    for _ in range(int(seconds / every)):
        r.clock.sleep(every)
        r.beat()
        r.gw.poll()


def test_a1_kill_3_still_sells_a_blocked_trade_once_the_broker_takes_sells(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t, refuse, asked = _blocked(r)
    refuse["on"] = False  # the broker takes sells again
    r.clock.sleep(BLOCKED_SELL_EVERY.total_seconds() + 1)
    r.submit(r.intent("exit", qty=10, limit=19.8, stop=None, reason="AGAIN"))
    assert len(asked) == MAX_SELL_REFUSALS and t.notes[-1][1] == "SELL_BLOCKED"  # an engine's exit stays blocked
    r.fill_sells_when_sleeping("ABC")
    r.kill(3)
    _polls(r, 4)
    assert t.state == "closed" and t.held == 0 and not t.sell_blocked and t.sell_refusals == 0
    forced = asked[MAX_SELL_REFUSALS:]
    assert [(q.type, q.qty) for q in forced] == [("limit", 10)]  # one collared limit, never a market order
    assert forced[0].limit_price is not None and forced[0].limit_price < 20
    assert any(n[1] == "SELL_UNBLOCKED" for n in t.notes)


def test_a1_a_blocked_trade_under_kill_3_sends_one_collared_limit_an_interval_never_a_market(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t, _, asked = _blocked(r)
    r.kill(3)
    every = BLOCKED_SELL_EVERY.total_seconds()
    _polls(r, every - 2)  # inside the interval from the last refusal: nothing
    assert len(asked) == MAX_SELL_REFUSALS
    _polls(r, 2 * every)  # two intervals more, a poll every 2 s: one try in each
    forced = asked[MAX_SELL_REFUSALS:]
    assert [q.type for q in forced] == ["limit", "limit"]  # past the collar ladder, still a limit
    assert t.sell_blocked and r.pages.count("SELL_REFUSED_REPEATEDLY") == 1  # paged once, whatever the tries
    assert t.state == "open" and r.b.resting_stops("ABC")  # the stop rests between the tries


def test_a1_a_blocked_trade_sends_nothing_after_the_close_and_its_stop_rests(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t, _, asked = _blocked(r)
    close = r.gw._close_at()
    assert close is not None
    r.clock.sleep((close - r.clock()).total_seconds() + 60)  # a minute after the close
    stop = t.stop_broker_id
    r.kill(3)
    _polls(r, 120)
    assert len(asked) == MAX_SELL_REFUSALS and t.notes[-1][1] == "SELL_BLOCKED"
    assert t.stop_broker_id == stop and [x.id for x in r.b.resting_stops("ABC")] == [stop]


def test_a1_a_blocked_try_that_stops_short_of_the_sell_still_waits_its_interval(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t, _, asked = _blocked(r)
    real, n = r.b.position, {"calls": 0}

    def position(symbol: str) -> Any:
        n["calls"] += 1
        if n["calls"] % 2 == 0:  # the fresh read after the stop's cancel fails: no sell goes out
            raise TransportError("ReadTimeout")
        return real(symbol)

    r.b.position = position  # type: ignore[method-assign]
    stops_before = len([x for x in r.b.orders.values() if x.type == "stop"])
    r.kill(3)
    every = BLOCKED_SELL_EVERY.total_seconds()
    _polls(r, 3 * every)
    stops = len([x for x in r.b.orders.values() if x.type == "stop"]) - stops_before
    assert len(asked) == MAX_SELL_REFUSALS and "SELL_NO_FRESH_POSITION" in r.pages
    assert 1 <= stops <= 3, stops  # a stop cancelled and rested again once an interval, not once a poll
    assert t.blocked_try_at and r.b.resting_stops("ABC")


def test_a1_a_sell_the_broker_takes_resets_the_refusal_count(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    refuse, asked = _refusing_limit_sells(r)
    for i in range(MAX_SELL_REFUSALS - 1):
        r.submit(r.intent("exit", qty=10, limit=19.9 - i / 100, stop=None, reason=f"X{i}"))
    assert t.sell_refusals == MAX_SELL_REFUSALS - 1 and not t.sell_blocked
    refuse["on"] = False
    r.oms.deadline = r.clock()  # the sell is left working at the poll's deadline
    r.submit(r.intent("exit", qty=10, limit=19.5, stop=None, reason="TAKEN"))
    assert len(asked) == MAX_SELL_REFUSALS and r.b.working("ABC")
    assert t.sell_refusals == 0 and not t.sell_blocked
    assert not any(n[1] == "SELL_UNBLOCKED" for n in t.notes)  # it was never blocked


def _option_with_lost_stop(r: Rig) -> Trade:
    """An option entry that fills; the send of its first stop times out and never reached the broker."""
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.b.fail_next_place = "never_arrived"
    r.gw.poll()
    assert t.state == "open" and len(t.protect_cids) == 1 and not r.b.resting_stops(OCC)
    assert r.oms.s.ob.legs[t.protect_cids[0]].unresolved
    return t


def test_a2_a_lost_stop_send_is_settled_and_the_stop_rests_well_inside_60_s(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _option_with_lost_stop(r)
    filled_at = r.clock()
    while not r.b.resting_stops(OCC) and (r.clock() - filled_at).total_seconds() < 120:
        _polls(r, 2)
    took = (r.clock() - filled_at).total_seconds()
    assert r.b.resting_stops(OCC) and took <= 40, took
    assert r.oms.s.ob.legs[t.protect_cids[0]].state is S.ABSENT and "PROTECT_MISSING" in r.pages


def test_a2_absent_legs_watched_for_late_fills_never_hold_a_lost_stop_past_60_s(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    for sym in ("XYZ", "DEF"):  # two entries whose sends were lost: ABSENT, looked for once a minute for 8 h
        r.quotes.set(sym, "9.99", "10.01")
        r.b.fail_next_place = "never_arrived"
        r.submit(r.intent(symbol=sym, limit=10.0, stop=9.5, qty=1))
        _polls(r, 140)
    assert sum(1 for x in r.oms.s.ob.legs.values() if x.state is S.ABSENT) == 2
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.b.fail_next_place = "never_arrived"
    r.gw.poll()
    filled_at = r.clock()
    while not r.b.resting_stops(OCC) and (r.clock() - filled_at).total_seconds() < 120:
        _polls(r, 2)
    took = (r.clock() - filled_at).total_seconds()
    assert r.b.resting_stops(OCC) and took <= 40, took


def test_a2_a_stop_the_broker_reports_after_absent_is_the_trades_stop_and_kill_3_sells_through_it(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.b.fail_next_place = "lost_response"  # the stop was placed, but no lookup finds it for a minute
    r.b.hide_new, r.b.lookup_lag = True, 10**6
    r.gw.poll()
    r.b.hide_new, r.b.lookup_lag = False, 0
    first = r.b.orders[r.b.by_cid[t.protect_cids[0]]]
    _polls(r, 60)
    assert r.oms.s.ob.legs[t.protect_cids[0]].state is S.ABSENT and t.stop_broker_id != first.id
    first.hidden, first.lag = False, 0  # the broker shows it at last
    _polls(r, 70)
    assert t.stop_broker_id == first.id and any(n[1] == "STOP_FOUND_LATE" for n in t.notes)
    assert [x.id for x in r.b.resting_stops(OCC)] == [first.id]  # one stop, never a second beside it
    r.fill_sells_when_sleeping(OCC)
    r.kill(3)
    _polls(r, 4)
    assert t.state == "closed" and first.status == "canceled"


def test_a2_a_stop_whose_lookups_answer_429_is_looked_up_no_faster_than_the_cap(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    real, looked, throttled = r.b.get_by_client_id, [], {"on": True}

    def lookup(cid: str, **kw: Any) -> Any:
        if cid.rsplit("-", maxsplit=1)[-1].startswith("p"):  # a stop's lookup
            looked.append(r.clock())
            if throttled["on"]:
                raise TransportError("HTTP 429")
        return real(cid, **kw)

    history = r.b.orders_since

    def orders_since(*a: Any, **kw: Any) -> Any:  # the same 429: with the history read the stop is settled by it (LO-3)
        if throttled["on"]:
            raise TransportError("HTTP 429")
        return history(*a, **kw)

    r.b.get_by_client_id = lookup  # type: ignore[method-assign,assignment]
    r.b.orders_since = orders_since  # type: ignore[method-assign]
    t = _option_with_lost_stop(r)
    _polls(r, 120)
    assert 2 <= len(looked) <= 10, len(looked)  # two minutes: no more than the cap's five a minute
    assert r.oms.s.ob.legs[t.protect_cids[0]].unresolved and "ORDER_OUTCOME_UNKNOWN" in r.pages
    throttled["on"] = False
    start = r.clock()
    lost = r.oms.s.ob.legs[t.protect_cids[0]]
    # another stop can rest already: after a minute without a first one the gateway tried to close the trade
    while not (r.b.resting_stops(OCC) and lost.state is S.ABSENT) and (r.clock() - start).total_seconds() < 180:
        _polls(r, 2)
    assert r.b.resting_stops(OCC) and lost.state is S.ABSENT


def test_a2_an_entry_leg_keeps_the_120_s_window(tmp_path: Path) -> None:
    from quantdesk_execution.outbox.resolver import PROTECT_WINDOW, WINDOW, Resolver

    assert PROTECT_WINDOW.total_seconds() <= 30 and WINDOW.total_seconds() == 120
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place = "never_arrived"
    doc = r.intent()
    r.submit(doc)
    leg = r.oms.s.ob.legs[r.trade(doc).entry_cid]
    res = Resolver(r.b, r.outbox)
    for _ in range(3):
        r.clock.sleep(30)
        res.resolve(leg)
    assert leg.state is S.PENDING_UNRESOLVED  # 90 s and four lookups: an entry still waits for its window


def test_a4_an_absent_stop_is_not_working_and_the_unprotected_latch_trips(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _option_with_lost_stop(r)
    r.b.refuse_stop_types = {"stop"}  # and the broker will not take the stop again
    for _ in range(65):  # past the longest window there is (120 s), a poll every 2 s
        _polls(r, 2)
        if "unprotected" in r.gw.latches.active(r.gw.ny_date()):
            break
    assert r.oms.s.ob.legs[t.protect_cids[0]].state is S.ABSENT
    assert not t.protect_given_up  # by the count of bare polls, not by the latch of a stop that was given up
    assert "unprotected" in r.gw.latches.active(r.gw.ny_date()) and "LATCH_UNPROTECTED" in r.pages
    assert not r.gw.armed()
