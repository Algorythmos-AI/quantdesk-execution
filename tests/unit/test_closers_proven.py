"""F7, the first-fill closers, shown by test. No new closer is planned: these are the ones the gateway has.

(a) After more than three failed tries to rest a trade's stop again (`OmsConfig.max_rerest`), the gateway closes the
    trade itself (`OMS._give_up`: PROTECT_FAILED_CLOSING, the collared flatten) and disarms.
    Today: it closes. It disarms only when the unprotected latch happens to trip on the way (the broker refuses the
    new stop); a stop that is lost and rested again each time ends in the close with the gateway still armed.
(b) The unprotected latch trips at the second fresh poll in a row with no stop working, and disarms.
    Today: all of it holds (the disarm's reason code is LATCH).
(c) A stop that was sent and never acknowledged by the broker.
    Today, inside 60 s of the fill: a stop leg whose outcome is not known counts as a working stop
    (`Gateway._stop_working`), so the latch does not count the trade and nothing is closed. When every send is lost
    the trade is bare for about two minutes before the close of (a), and nothing disarms; while the lookups get no
    answer it is bare for as long as that lasts.
    Required: a position whose stop the broker has not confirmed as resting within 60 seconds of the fill is treated
    as unprotected: closed by the closer of (a), and a disarm.
(d) The time from the fill to the resting stop is measured with the broker's own timestamps (the fill's `filled_at`,
    the stop's `submitted_at`), not with the times of the polls that saw them. One test here fails when the time of
    the poll that saw the fill is used, another when the time of the poll that saw the stop resting is used.

No reason code is proposed for (a) to (c): the tests ask for a disarm row, whatever its code.

The tests named `test_guard_...` pass today and must still pass.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.night import NightRig, disarm_codes, option_trade, run, run_until, sells, wakes
from doubles.rig import OCC
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.manager import OmsConfig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest

ENGINE = "options_clone"
OCC_2 = "ABC261204C00021000"
SIXTY = dt.timedelta(seconds=60)
A_FEW_POLLS = dt.timedelta(seconds=15)
LATCH_PAGE = "LATCH_UNPROTECTED"
CLOSER_PAGE = "PROTECT_FAILED_CLOSING"


def _latched(r: NightRig) -> bool:
    return "unprotected" in r.gw.latches.active(r.gw.ny_date())


def _poll(r: NightRig, seconds: float = 2.0) -> None:
    r.clock.sleep(seconds)
    r.beat()
    r.gw.poll()


def _filled(r: NightRig) -> tuple[Trade, dt.datetime]:
    """One option contract bought and filled at the broker now. No poll has seen the fill yet: no stop is out."""
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    filled_at = r.b.rec(t.entry_cid).filled_at
    assert filled_at is not None and filled_at == r.clock() and not r.b.resting_stops(OCC)
    return t, filled_at


def _closed_by_the_closer(r: NightRig, t: Trade) -> None:
    """The trade was closed by the gateway's own flatten: collared limit sells only, and flat at the broker."""
    sent = sells(r, OCC)
    assert sent and all(x.type == "limit" for x in sent)  # never a market order on an option
    assert all(r.outbox.legs[x.cid].kind == "flatten" for x in sent)
    assert t.state == "closed" and t.held == 0 and r.b.held_qty(OCC) == 0


# ---- (a) more than three failed tries to rest the stop again ----------------------------------------------------
def _lost_and_rested_again_until_given_up(r: NightRig, t: Trade) -> None:
    """The broker ends the trade's stop four times. Three times the gateway rests it again; the fourth is one more
    than `max_rerest`."""
    assert r.cfg.max_rerest == OmsConfig().max_rerest == 3
    for _ in range(3):
        r.b.cancel(t.stop_broker_id)
        _poll(r)
        assert t.state == "open" and len(r.b.resting_stops(OCC)) == 1 and not sells(r, OCC)  # rested again
    r.b.cancel(t.stop_broker_id)
    _poll(r)


def test_guard_f7_after_more_than_three_failed_tries_to_rest_the_stop_the_gateway_closes_the_trade_itself(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    r.fill_sells_when_sleeping(OCC)
    _lost_and_rested_again_until_given_up(r, t)
    assert t.protect_given_up and CLOSER_PAGE in r.pages and wakes(f"{CLOSER_PAGE}_T1")
    _closed_by_the_closer(r, t)


def test_f7_a_trade_closed_because_its_stop_could_not_be_kept_resting_disarms(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    before = disarm_codes(r)
    r.fill_sells_when_sleeping(OCC)
    _lost_and_rested_again_until_given_up(r, t)
    assert t.state == "closed" and CLOSER_PAGE in r.pages  # the closer ran
    run(r, 30)
    assert len(disarm_codes(r)) > len(before), "the gateway closed a trade it could not protect and stays armed"
    assert not r.gw.armed() and r.disarm_reports


def test_guard_f7_a_stop_the_broker_refuses_again_and_again_is_closed_and_disarmed(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    before = disarm_codes(r)
    r.fill_sells_when_sleeping(OCC)
    r.b.refuse_stop_types = {"stop"}  # the broker will not take a new stop
    r.b.cancel(t.stop_broker_id)  # and the one that rested is gone
    for _ in range(4):
        _poll(r)
    assert t.protect_given_up and CLOSER_PAGE in r.pages and wakes(f"{CLOSER_PAGE}_T1")
    _closed_by_the_closer(r, t)
    assert "LATCH" in disarm_codes(r)[len(before) :] and not r.gw.armed()  # today's disarm here: the latch's


# ---- (b) the unprotected latch --------------------------------------------------------------------------------
def test_guard_f7_the_unprotected_latch_trips_at_the_second_fresh_poll_and_disarms(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    before = disarm_codes(r)
    assert r.gw.lim.unprotected_polls_latch == 2
    r.b.refuse_stop_types = {"stop"}
    r.b.cancel(t.stop_broker_id)
    _poll(r)  # the first fresh poll with no stop working
    assert not _latched(r) and r.gw.armed() and LATCH_PAGE not in r.pages and disarm_codes(r) == before
    _poll(r)  # the second
    assert _latched(r)
    assert r.pages.count(LATCH_PAGE) == 1 and wakes(LATCH_PAGE)
    assert disarm_codes(r) == [*before, "LATCH"] and not r.gw.armed()
    assert r.pages.count("DISARMED_LATCH") == 1 and wakes("DISARMED_LATCH")
    assert [d["reason_code"] for d in r.disarm_reports] == ["LATCH"]
    r.quotes.set("QRS", "19.99", "20.01")
    refused = r.submit(r.intent(symbol="QRS"))
    assert refused.status == "refused" and "DISARMED_LATCH" in refused.codes


def test_guard_f7_a_poll_whose_view_of_the_broker_is_not_fresh_does_not_count_toward_the_latch(tmp_path: Path) -> None:
    # the manager's own give-up trips the latch too, on any view (the next test): out of reach here, so that only the
    # count of fresh polls can trip it
    r = NightRig(tmp_path, cfg=OmsConfig(sell_timeout_s=2.0, poll_s=0.5, h1_timer_s=600.0, max_rerest=1000))
    r.arm()
    t = option_trade(r, engine=ENGINE)
    r.b.refuse_stop_types = {"stop"}
    r.b.cancel(t.stop_broker_id)
    _poll(r)  # one fresh poll with no stop working
    assert not _latched(r)
    for _ in range(3):
        r.b.fail_reads = 1  # this poll's account read fails: it works on the last view
        _poll(r)
        assert not _latched(r) and LATCH_PAGE not in r.pages
    _poll(r)  # the second fresh one
    assert _latched(r) and not r.gw.armed()
    assert not t.protect_given_up and CLOSER_PAGE not in r.pages  # it was the count, and nothing else


def test_f7_a_trade_given_up_at_a_poll_whose_view_is_not_fresh_latches_and_no_engine_gets_an_entry_before_the_disarm(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    before = disarm_codes(r)
    r.b.refuse_stop_types = {"stop"}
    r.b.cancel(t.stop_broker_id)
    _poll(r)  # one fresh poll with no stop working: the count alone does not reach the latch
    assert not _latched(r)
    for _ in range(3):
        r.b.fail_reads = 1
        _poll(r)
        if t.protect_given_up:
            break
        assert not _latched(r)
    assert t.protect_given_up and _latched(r)  # the give-up trips it, on a view that was not read
    assert r.pages.count(LATCH_PAGE) == 1 and wakes(LATCH_PAGE)
    # the gateway disarms on a latch at a fresh poll only; until then the latch itself refuses every entry
    for _ in range(2):
        assert r.gw.armed() and disarm_codes(r) == before
        sent = len(r.b.placed)
        r.clock.sleep(1)
        r.beat()
        r.quotes.set("QRS", "19.99", "20.01")
        r.quotes.set(OCC_2, "1.95", "2.05")
        entries = [r.intent(engine=e, symbol="QRS") for e in r.engines if e != ENGINE]
        entries.append(r.intent(engine=ENGINE, option=True, occ=OCC_2, qty=1, limit=2.0, stop=1.5, max_loss=300))
        assert {x["engine"] for x in entries} == set(r.engines)
        for doc in entries:
            res = r.submit(doc)
            assert res.status == "refused" and res.codes == [LATCH_PAGE]  # for the latch, and for nothing else
        assert len(r.b.placed) == sent
        r.b.fail_reads = 1
        _poll(r)
    _poll(r)  # the first fresh one
    assert not r.gw.armed() and disarm_codes(r) == [*before, "LATCH"]
    assert r.pages.count("DISARMED_LATCH") == 1 and [d["reason_code"] for d in r.disarm_reports] == ["LATCH"]


def test_guard_f7_a_stop_put_back_at_the_next_poll_never_trips_the_latch(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r, engine=ENGINE)
    before = disarm_codes(r)
    for _ in range(2):
        r.b.cancel(t.stop_broker_id)
        _poll(r)
        _poll(r)
    assert len(r.b.resting_stops(OCC)) == 1 and not _latched(r) and r.gw.armed() and disarm_codes(r) == before


# ---- (c) a stop that was sent and never acknowledged ------------------------------------------------------------
def _every_stop_send_is_lost(r: NightRig) -> list[OrderRequest]:
    """Every stop the gateway sends times out and never reaches the broker; its lookups answer 'no such order'."""
    real, lost = r.b.place, []

    def place(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type in ("stop", "stop_limit"):
            lost.append(req)
            raise TransportError("timeout")
        return real(req)

    r.b.place = place  # type: ignore[method-assign]
    return lost


def _stop_lookups_get_no_answer(r: NightRig, lost: str = "never_arrived") -> list[bool]:
    """The first stop's send is lost (`never_arrived`: the broker has no such order; `lost_response`: it has, and
    its answer never came), and every lookup of a stop by its client id times out until the returned switch is set."""
    real, answered = r.b.get_by_client_id, [False]

    def lookup(cid: str, **kw: Any) -> Any:
        if not answered[0] and cid.rsplit("-", maxsplit=1)[-1].startswith("p"):
            raise TransportError("ReadTimeout")
        return real(cid, **kw)

    r.b.get_by_client_id = lookup  # type: ignore[method-assign,assignment]
    r.b.fail_next_place = lost
    return answered


def test_guard_f7_today_a_stop_sent_and_never_acknowledged_counts_as_working_inside_sixty_seconds(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    before = disarm_codes(r)
    lost = _every_stop_send_is_lost(r)
    t, filled_at = _filled(r)
    run_until(r, filled_at + dt.timedelta(seconds=58), every=2)
    assert lost and not r.b.resting_stops(OCC)  # a stop was sent; the broker has none
    assert t.state == "open" and t.held == 1 and not sells(r, OCC)  # nothing is closed
    assert not _latched(r) and LATCH_PAGE not in r.pages  # the latch does not count the trade
    assert disarm_codes(r) == before and r.gw.armed()


def test_f7_a_stop_never_acknowledged_within_sixty_seconds_of_the_fill_is_closed_and_disarmed(tmp_path: Path) -> None:
    r = NightRig(tmp_path)
    r.arm()
    before = disarm_codes(r)
    lost = _every_stop_send_is_lost(r)
    t, filled_at = _filled(r)
    r.fill_sells_when_sleeping(OCC)
    run_until(r, filled_at + SIXTY + A_FEW_POLLS, every=2)
    assert lost and not r.b.resting_stops(OCC)
    assert t.state == "closed", "sixty seconds after the fill with no stop the broker confirmed: the trade is open"
    _closed_by_the_closer(r, t)
    assert len(disarm_codes(r)) > len(before) and not r.gw.armed()


def test_f7_a_stop_whose_outcome_stays_unknown_for_sixty_seconds_after_the_fill_is_closed_and_disarmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its lookups are not answered and the order history cannot be read, so nothing proves that it never arrived."""
    r = NightRig(tmp_path)
    r.arm()
    before = disarm_codes(r)
    t, filled_at = _filled(r)
    _stop_lookups_get_no_answer(r)

    def unread(*_a: object, **_kw: object) -> Any:
        raise TransportError("ReadTimeout")

    monkeypatch.setattr(r.b, "orders_since", unread)
    r.fill_sells_when_sleeping(OCC)
    run_until(r, filled_at + SIXTY + A_FEW_POLLS, every=2)
    assert len(t.protect_cids) == 1 and not r.b.resting_stops(OCC)  # one stop sent; the broker has none
    assert t.state == "closed", "sixty seconds after the fill with no stop the broker confirmed: the trade is open"
    _closed_by_the_closer(r, t)
    assert len(disarm_codes(r)) > len(before) and not r.gw.armed()


def test_f7_a_stop_the_order_history_shows_never_arrived_is_sent_again_and_its_trade_is_kept(tmp_path: Path) -> None:
    """The same loss with an order history that answers: two whole views show no stop, and the history has none (LO-3)."""
    r = NightRig(tmp_path)
    r.arm()
    before = disarm_codes(r)
    t, filled_at = _filled(r)
    _stop_lookups_get_no_answer(r)
    r.fill_sells_when_sleeping(OCC)
    most = 0
    for s in range(2, 121, 2):
        run_until(r, filled_at + dt.timedelta(seconds=s), every=2)
        most = max(most, len(r.b.resting_stops(OCC)))
        assert s < 30 or len(r.b.resting_stops(OCC)) == 1
    assert most == 1 and len(t.protect_cids) == 2  # the one that was lost, and the one that rests
    assert t.state == "open" and t.held == 1 and not sells(r, OCC)
    assert disarm_codes(r) == before and r.gw.armed()


# ---- (d) the broker's own timestamps, not the polls' -------------------------------------------------------------
def test_f7_the_sixty_seconds_run_from_the_brokers_fill_time_not_from_the_poll_that_saw_the_fill(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    before = disarm_codes(r)
    t, filled_at = _filled(r)
    r.clock.sleep(65)  # no poll for 65 s: the gateway learns of the fill 65 s after the broker made it
    r.beat()
    r.fill_sells_when_sleeping(OCC)
    r.gw.poll()
    # by the broker's own times no stop was out until 65 s after the fill; by the poll's, a stop followed at once
    stops = [x for x in r.b.orders.values() if x.symbol == OCC and x.type == "stop" and x.submitted_at is not None]
    assert all(x.submitted_at - filled_at > SIXTY for x in stops if x.submitted_at is not None)
    run(r, A_FEW_POLLS.total_seconds(), every=2)
    assert t.state == "closed", "the stop came 65 s after the broker's fill time and the trade was kept"
    _closed_by_the_closer(r, t)
    assert len(disarm_codes(r)) > len(before) and not r.gw.armed()


def test_guard_f7_a_stop_the_broker_took_inside_sixty_seconds_is_in_time_however_late_a_poll_sees_it_resting(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    before = disarm_codes(r)
    t, filled_at = _filled(r)
    answered = _stop_lookups_get_no_answer(r, "lost_response")  # the broker takes the stop; no answer comes back
    _poll(r, 20)  # the poll that sees the fill, 20 s on: the stop goes out
    (stop,) = r.b.resting_stops(OCC)
    assert stop.submitted_at is not None and stop.submitted_at - filled_at < SIXTY  # resting, by the broker's time
    assert not t.stop_broker_id  # and the gateway does not know it yet
    r.clock.sleep(70)  # no poll for 70 s: the first poll to learn that the stop rests comes 90 s after the fill
    answered[0] = True
    r.beat()
    r.fill_sells_when_sleeping(OCC)  # a close would fill, and show
    r.gw.poll()
    run(r, 120, every=2)
    assert t.state == "open" and t.held == 1 and not sells(r, OCC)
    assert [x.id for x in r.b.resting_stops(OCC)] == [stop.id] and t.stop_broker_id == stop.id
    assert not _latched(r) and disarm_codes(r) == before and r.gw.armed()


def test_guard_f7_a_stock_whose_stop_leg_went_live_with_the_fill_is_in_time_however_late_the_first_poll(
    tmp_path: Path,
) -> None:
    r = NightRig(tmp_path)
    r.arm()
    before = disarm_codes(r)
    _, t = r.entered(fill=False)  # a stock entry: its stop is the broker's own leg of the order
    r.b.fill(t.entry_cid, "20.00")
    leg = r.b.stop_leg(t.entry_cid)
    assert leg.status == "new" and leg.stop == Decimal("19.00")  # live at the broker from the fill
    r.clock.sleep(100)  # no poll for 100 s
    r.beat()
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    run(r, 120, every=2)
    assert t.state == "open" and t.held == 10 and not sells(r, "ABC")
    assert [x.id for x in r.b.resting_stops("ABC")] == [leg.id] and t.stop_broker_id == leg.id
    assert not _latched(r) and disarm_codes(r) == before and r.gw.armed()
