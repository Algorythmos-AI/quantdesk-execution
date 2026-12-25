"""F6: an engine that goes silent while a trade of its own is open.

Today (kill/controller.py, risk/limits.py `heartbeat_max_s`): 30 s without a heartbeat turns that engine's entries off
and cancels its working entry orders. Nothing is closed, nobody is paged and nothing is disarmed: the trade stays open
on its stop until the session-end flatten. Heartbeats are kept in memory only, so a restarted gateway has none.

Required: when an engine has sent no heartbeat for 10 minutes during the session while a trade of its own is open,
the gateway

  (a) flattens that engine's own trades with the collared flatten it already has (`OMS.flatten`: one collared limit
      sell a poll, never a market order on an option),
  (b) pages once, at the priority that wakes the owner,
  (c) disarms with a reason code that names the cause.

The 10 minutes run from the engine's last heartbeat, or from the gateway's own start when it has seen none since it
started.

The reason code asserted here, ENGINE_SILENT, is a proposal: it is in no contract yet.

The tests named `test_guard_...` pass today and must still pass with the rule in place.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

from quantdesk_core.clock import ET

from doubles.night import NightRig, disarm_codes, option_trade, run_until, sells, wakes, working_sells
from doubles.rig import OCC
from quantdesk_execution import jobs
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass

SILENT = "options_clone"  # the engine that stops beating
OTHER = "gap_hunter"  # the engine that keeps beating
REASON = "ENGINE_SILENT"  # proposed
PAGE = f"DISARMED_{REASON}"
NINE_MIN = dt.timedelta(minutes=9)
TEN_MIN = dt.timedelta(minutes=10)
A_FEW_POLLS = dt.timedelta(seconds=15)


def _armed_with_a_trade(tmp_path: Path) -> tuple[NightRig, Trade, dt.datetime]:
    """Armed in session, the options engine holding one contract under its stop. Returns the time of its last
    heartbeat."""
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=SILENT)
    r.beat()
    return r, t, r.clock()


def _silence(r: NightRig, until: dt.datetime) -> None:
    """Poll every 5 s to `until`; only the other engine beats."""
    run_until(r, until, beat=(OTHER,))


# ---- required: red today ---------------------------------------------------------------------------------------
def test_f6_an_engine_silent_for_ten_minutes_with_its_trade_open_has_that_trade_flattened(tmp_path: Path) -> None:
    r, t, last = _armed_with_a_trade(tmp_path)
    r.fill_sells_when_sleeping(OCC)  # the market takes a collared sell
    _silence(r, last + NINE_MIN)
    assert t.state == "open" and not sells(r, OCC)  # nothing yet
    _silence(r, last + TEN_MIN + A_FEW_POLLS)
    sent = sells(r, OCC)
    assert sent, "ten minutes of silence with a trade open: no sell was sent for it"
    assert all(x.type == "limit" for x in sent)
    assert all(r.outbox.legs[x.cid].kind == "flatten" for x in sent)  # the flatten the gateway already has
    assert t.state == "closed" and t.held == 0 and r.b.held_qty(OCC) == 0


def test_f6_the_silent_close_is_one_collared_limit_sell_at_a_time_never_a_market_order(tmp_path: Path) -> None:
    r, t, last = _armed_with_a_trade(tmp_path)  # nobody takes the sells: the close has to be tried again
    _silence(r, last + TEN_MIN)
    end = r.clock() + dt.timedelta(minutes=2)
    while r.clock() < end:
        before = len(sells(r, OCC))
        _silence(r, r.clock() + dt.timedelta(seconds=5))
        assert len(sells(r, OCC)) - before <= 1  # one sell a poll at most
        assert len(working_sells(r, OCC)) <= 1  # and never two working at once
    sent = sells(r, OCC)
    assert sent, "ten minutes of silence with a trade open: no sell was sent for it"
    assert all(x.type == "limit" and x.qty == 1 for x in sent)  # an option is never sold at market
    assert all(x.limit is not None and x.limit < Decimal("1.95") for x in sent)  # collared: under the bid
    assert t.held == 1 and r.b.held_qty(OCC) == 1  # never oversold


def test_f6_a_silent_engine_with_a_trade_open_disarms_with_a_reason_code_that_names_the_cause(tmp_path: Path) -> None:
    r, _, last = _armed_with_a_trade(tmp_path)
    before = disarm_codes(r)
    _silence(r, last + NINE_MIN)
    assert disarm_codes(r) == before and r.gw.armed()
    _silence(r, last + TEN_MIN + A_FEW_POLLS)
    assert disarm_codes(r) == [*before, REASON]  # the journal's disarm row names the cause
    assert [d["reason_code"] for d in r.disarm_reports] == [REASON]  # and the api is told
    assert not r.gw.armed()
    r.quotes.set("QRS", "19.99", "20.01")
    refused = r.submit(r.intent(engine=OTHER, symbol="QRS"))  # an engine that still beats gets no entry either
    assert refused.status == "refused" and PAGE in refused.codes


def test_f6_a_silent_engine_with_a_trade_open_is_paged_once_at_the_priority_that_wakes(tmp_path: Path) -> None:
    r, t, last = _armed_with_a_trade(tmp_path)  # nobody takes the sells: the condition lasts
    _silence(r, last + NINE_MIN)
    assert PAGE not in r.pages
    _silence(r, last + TEN_MIN + dt.timedelta(minutes=10))  # ten more minutes of the same silence, a poll every 5 s
    assert t.held == 1
    assert r.pages.count(PAGE) == 1  # once, not once a poll
    assert wakes(PAGE)


def test_f6_after_a_restart_the_ten_minutes_run_from_the_gateways_own_start(tmp_path: Path) -> None:
    r, t, _ = _armed_with_a_trade(tmp_path)
    r.restart()  # a new process: it has seen no heartbeat
    start, before = r.clock(), disarm_codes(r)
    t = r.oms.trades[t.trade_id]
    r.fill_sells_when_sleeping(OCC)
    _silence(r, start + NINE_MIN)
    assert t.state == "open" and not sells(r, OCC) and disarm_codes(r) == before
    _silence(r, start + TEN_MIN + A_FEW_POLLS)
    assert REASON in disarm_codes(r), "no heartbeat since the start, ten minutes on, a trade open: no disarm"
    assert t.state == "closed" and r.b.held_qty(OCC) == 0 and all(x.type == "limit" for x in sells(r, OCC))


def test_f6_a_heartbeat_after_a_restart_is_what_the_ten_minutes_run_from(tmp_path: Path) -> None:
    r, t, _ = _armed_with_a_trade(tmp_path)
    r.restart()
    start, before = r.clock(), disarm_codes(r)
    t = r.oms.trades[t.trade_id]
    r.fill_sells_when_sleeping(OCC)
    _silence(r, start + dt.timedelta(minutes=4))
    r.gw.heartbeat(SILENT)  # one heartbeat, four minutes after the start, and then silence
    beat = r.clock()
    _silence(r, beat + NINE_MIN)  # thirteen minutes after the start, nine after the heartbeat
    assert t.state == "open" and not sells(r, OCC) and disarm_codes(r) == before
    _silence(r, beat + TEN_MIN + A_FEW_POLLS)
    assert REASON in disarm_codes(r), "ten minutes after the engine's last heartbeat, a trade open: no disarm"
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


# ---- guards: green today, and still green with the rule ---------------------------------------------------------
def test_guard_f6_nine_minutes_of_silence_does_nothing_more_than_today(tmp_path: Path) -> None:
    r, t, last = _armed_with_a_trade(tmp_path)
    stop, before, placed = t.stop_broker_id, disarm_codes(r), list(r.b.placed)
    _silence(r, last + NINE_MIN)
    assert (r.clock() - last) == NINE_MIN
    assert t.state == "open" and t.held == 1 and not t.exit_cids
    assert t.stop_broker_id == stop and [x.id for x in r.b.resting_stops(OCC)] == [stop]  # the stop was not touched
    assert r.b.placed == placed  # nothing was sent
    assert disarm_codes(r) == before and r.gw.armed() and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)
    # what 30 s of silence does today, and nothing else: that engine's entries are refused
    r.quotes.set(OCC, "1.95", "2.05")
    refused = r.submit(r.intent(engine=SILENT, option=True, qty=1, limit=2.0, stop=1.4, max_loss=300))
    assert refused.status == "refused" and "ENGINE_HEARTBEAT_LOST" in refused.codes


def test_guard_f6_a_silent_engine_with_no_trade_open_is_not_flattened_or_disarmed(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    _, other = r.entered(symbol="XYZ")  # the engine that beats holds a trade; the silent one holds none
    r.beat()
    last, before, placed = r.clock(), disarm_codes(r), list(r.b.placed)
    _silence(r, last + dt.timedelta(minutes=15))
    assert not r.oms.active(SILENT)
    assert disarm_codes(r) == before and r.gw.armed() and not r.disarm_reports
    assert not any(p.startswith("DISARMED_") for p in r.pages)
    assert other.state == "open" and not other.exit_cids and r.b.placed == placed


def test_guard_f6_another_engines_trades_are_untouched(tmp_path: Path) -> None:
    r, _, last = _armed_with_a_trade(tmp_path)
    r.clock.sleep(1)
    _, other = r.entered(symbol="XYZ")  # the beating engine's own trade, under its stop
    stop = other.stop_broker_id
    r.fill_sells_when_sleeping(OCC)
    r.fill_sells_when_sleeping("XYZ")  # a sell of the other engine's shares would fill, and show
    _silence(r, last + TEN_MIN + dt.timedelta(minutes=5))
    assert other.state == "open" and other.held == 10 and not other.exit_cids
    assert other.stop_broker_id == stop and [x.id for x in r.b.resting_stops("XYZ")] == [stop]
    assert not sells(r, "XYZ") and r.b.held_qty("XYZ") == 10


def test_guard_f6_a_delivery_which_is_no_engines_trade_is_never_sold_for_silence(tmp_path: Path) -> None:
    r = NightRig(tmp_path, now=dt.datetime(2026, 12, 4, 16, 45, tzinfo=ET))
    r.b.nta = [{"type": "OPEXC", "symbol": OCC, "qty": "-1"}, {"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]
    jobs.eod_reconcile(r.gw, r.b, r.data)  # shares delivered by an exercise: the gateway's own trade from here on
    r.clock.t = dt.datetime(2026, 12, 7, 10, 0, tzinfo=ET)  # the next session
    r.arm()
    r.quotes.set("ABC", "19.00", "19.02")
    r.fill_sells_when_sleeping("ABC")  # a sell would fill, and show
    r.gw.poll()
    (delivery,) = r.oms.active("execution")  # its engine is the gateway itself, which sends no heartbeat
    run_until(r, r.clock() + dt.timedelta(minutes=15))  # both engines beat throughout
    assert delivery.state == "open" and r.b.held_qty("ABC") == 100 and not sells(r, "ABC")
    assert [(x.type, x.qty) for x in r.b.resting_stops("ABC")] == [("stop", 100)]
    assert REASON not in disarm_codes(r)


def test_guard_f6_outside_the_session_nothing_is_sent(tmp_path: Path) -> None:
    r, t, _ = _armed_with_a_trade(tmp_path)
    stop, placed = t.stop_broker_id, list(r.b.placed)
    r.clock.t = dt.datetime(2026, 12, 2, 8, 0, tzinfo=ET)  # the next morning, ninety minutes before the open
    r.gw.poll()
    assert not r.gw._in_session() and t.state == "open"
    _silence(r, r.clock() + dt.timedelta(minutes=30))  # silent since yesterday, and for thirty minutes more
    assert not r.gw._in_session()
    assert r.b.placed == placed and not sells(r, OCC)  # no order of any kind
    assert t.state == "open" and t.stop_broker_id == stop and r.b.orders[stop].status == "new"  # and no cancel
    assert REASON not in disarm_codes(r) and PAGE not in r.pages  # the ten minutes are counted in the session only


def test_guard_f6_a_heartbeat_that_returns_before_ten_minutes_cancels_the_count(tmp_path: Path) -> None:
    r, t, last = _armed_with_a_trade(tmp_path)
    stop, before, placed = t.stop_broker_id, disarm_codes(r), list(r.b.placed)
    for _ in range(3):  # nine minutes of silence, one heartbeat, three times over: 27 minutes in all
        _silence(r, last + NINE_MIN)
        r.gw.heartbeat(SILENT)
        last = r.clock()
    assert t.state == "open" and not t.exit_cids and t.stop_broker_id == stop and r.b.placed == placed
    assert disarm_codes(r) == before and r.gw.armed()
    assert not any(p.startswith("DISARMED_") for p in r.pages)


def test_guard_f6_after_a_restart_nine_minutes_from_the_start_do_nothing(tmp_path: Path) -> None:
    r, t, _ = _armed_with_a_trade(tmp_path)
    r.restart()
    start, before = r.clock(), disarm_codes(r)
    t = r.oms.trades[t.trade_id]
    stop = t.stop_broker_id
    _silence(r, start + NINE_MIN)
    assert r.gw.hb.age_s(SILENT) is None  # no heartbeat of that engine in this process
    assert t.state == "open" and not t.exit_cids and not sells(r, OCC)
    assert [x.id for x in r.b.resting_stops(OCC)] == [stop]
    assert disarm_codes(r) == before and not any(p.startswith("DISARMED_") for p in r.pages)
