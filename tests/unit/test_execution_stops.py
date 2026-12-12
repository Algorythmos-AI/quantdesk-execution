"""The standing latches (risk/latches.py STANDING): execution faults that hold across sessions until the owner
clears them. Entries off and disarmed; exits and protection carry on."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade


def _option(r: Rig, stop: float = 1.5) -> tuple[dict[str, Any], Trade]:
    r.clock.sleep(1)  # a later decision: a new intent id
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=stop, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    return doc, t


def test_x3_a_stop_that_cannot_be_put_back_latches_every_engine_until_cleared(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _option(r)
    r.b.refuse_stop_types = {"stop"}  # the broker will not take a new stop
    r.b.cancel(t.stop_broker_id)  # and the one that rested is gone
    r.gw.poll()
    assert "unprotected" not in r.gw.latches.active(r.gw.ny_date())  # one poll: it is being put back
    r.beat()
    r.gw.poll()
    assert "unprotected" in r.gw.latches.active(r.gw.ny_date())
    assert not r.gw.armed() and "LATCH_UNPROTECTED" in r.pages
    # it has no date: a new arming is refused until the owner removes the file
    r.arm()
    assert not r.gw.armed()


def test_x3_a_stop_put_back_at_once_never_latches(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _option(r)
    for _ in range(3):
        r.b.cancel(t.stop_broker_id)  # lost again and again, and put back each poll
        r.gw.poll()
        r.beat()
        r.gw.poll()
    assert "unprotected" not in r.gw.latches.active(r.gw.ny_date()) and r.gw.armed()


def test_x5_two_stops_that_slip_past_half_an_r_latch_and_one_that_holds_does_not(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    # R = 2.00 - 1.50 = 0.50; the limit is the larger of 0.5 R (0.25) and 0.10
    _, a = _option(r)
    r.b.fill(a.stop_broker_id, "1.30")  # 0.20 past the stop: within the limit
    r.gw.poll()
    assert a.state == "closed" and a.slip_checked and r.gw.latches.stop_slips() == []
    for _ in range(2):
        r.beat()
        _, t = _option(r)
        r.b.fill(t.stop_broker_id, "1.20")  # 0.30 past the stop: slipped
        r.gw.poll()
    assert "stop_slippage" in r.gw.latches.active(r.gw.ny_date())
    assert not r.gw.armed() and "LATCH_STOP_SLIPPAGE" in r.pages
    assert r.gw.latches.stop_slips() == []  # the count starts again once the owner clears the latch


def test_x5_an_exit_that_was_not_the_stop_is_never_counted(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _option(r)
    r.kill(3)
    r.quotes.set(OCC, "1.00", "1.05")  # a flatten far under the stop is a sell, not a slipped stop

    def fill_sells() -> None:
        for x in r.b.working(OCC):
            if x.type == "limit" and x.side == "sell":
                r.b.fill(x.id, "1.00")

    r.clock.on_sleep.append(fill_sells)
    r.gw.poll()
    r.gw.poll()
    assert t.state == "closed" and t.slip_checked and r.gw.latches.stop_slips() == []


def test_x3_the_latch_has_no_date_and_holds_into_the_next_session(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.latches.trip("unprotected", "2026-01-02", "UNPROTECTED", r.clock())
    later = r.clock().date().replace(year=r.clock().year + 1)
    assert "unprotected" in r.gw.latches.active(later)  # unlike the day latch, it never ends with its key
    r.gw.latches.trip("day", r.clock().date().isoformat(), "DAY_LOSS", r.clock())
    assert "day" not in r.gw.latches.active(later)


def test_x3_a_429_storm_on_the_stop_send_is_not_a_standing_fault(tmp_path: Path) -> None:
    # the sends' outcomes are unknown until resolved and then sent again: paged as ORDER_OUTCOME_UNKNOWN and
    # BROKER_RATE_LIMITED, never a latch that outlives the session
    r = Rig(tmp_path)
    r.arm()
    _, t = _option(r)
    r.b.cancel(t.stop_broker_id)
    r.b.rate_limit_places = 3
    for _ in range(24):
        r.clock.sleep(30)
        r.beat()
        r.gw.poll()
        if r.b.resting_stops(OCC):
            break
    assert r.b.resting_stops(OCC)
    assert "unprotected" not in r.gw.latches.active(r.gw.ny_date())


def test_x3_an_undersized_stop_is_a_shortfall_not_unprotected(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.rec(t.stop_broker_id).qty = 6  # rests for fewer than the trade holds: paged as PROTECTED_SHORTFALL
    r.gw._view()  # this poll's read of the open orders
    assert r.gw._stop_working(t)


def test_x3_a_stop_whose_cancel_was_asked_is_still_working(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()  # a stock: its stop is the OTO leg, with no protect leg of its own in the outbox
    assert t.stop_is_leg
    r.b.slow_cancel = True
    r.gw.oms.s.cancel(t.stop_broker_id)  # a resize or a move asked for it
    r.b.rec(t.stop_broker_id).status = "pending_cancel"  # what the broker shows until the cancel lands
    r.gw._view()
    assert r.gw._stop_working(t)


def test_x5_a_corrupt_slip_record_pages_and_disarms_and_the_trade_is_judged_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _option(r)
    r.gw.latches.root.mkdir(parents=True, exist_ok=True)
    (r.gw.latches.root / "stop_slips.json").write_text('{"x": 1}', encoding="utf-8")  # the wrong shape
    r.b.fill(t.stop_broker_id, "1.20")
    r.gw.poll()  # never raises out of the poll
    assert "LATCH_UNREADABLE" in r.pages and not r.gw.armed() and not t.slip_checked


def test_x5_trades_closed_on_an_earlier_day_are_not_judged(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = _option(r)
    r.b.fill(t.stop_broker_id, "1.20")
    t.date = "2000-01-03"  # closed before this rule existed
    r.gw.poll()
    assert not t.slip_checked and r.gw.latches.stop_slips() == []
