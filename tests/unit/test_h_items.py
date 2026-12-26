"""Audit H1-H8: one named test (or more) per finding (docs/red-green.md shows each red, then green)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest
from quantdesk_core import ledger
from quantdesk_core.clock import ET

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.lease.lease import Lease
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import AssetClass, OrderRequest
from unit.test_t1_t2_exit_and_restart import polls


# ---- H1: a partial fill against the wash-trade 403 -------------------------------------------------------------
def test_h1_partial_fill_cancels_the_rest_waits_for_the_cancel_then_stops_the_filled_qty(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.gw.poll()
    parent, leg = r.b.rec(t.entry_cid), r.b.stop_leg(t.entry_cid)
    assert parent.status == "canceled" and leg.status == "canceled"
    stops = r.b.resting_stops("ABC")
    assert [(s.qty, s.stop) for s in stops] == [(4, Decimal("19.00"))] and t.state == "open" and t.filled_qty == 4


def test_h1_no_stop_is_sent_while_the_cancel_of_the_buy_is_unconfirmed(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.slow_cancel = True
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.gw.poll()
    assert not [c for c in r.outbox.legs if "-p" in c]  # a stop now would be refused as a wash trade (403)
    assert r.b.rec(t.entry_cid).status == "partially_filled"
    r.b.settle()
    r.gw.poll()
    assert [s.qty for s in r.b.resting_stops("ABC")] == [4]


def test_h1_when_the_timer_runs_out_it_pages_and_closes_the_filled_shares_with_a_collared_limit(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.slow_cancel = True
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.gw.poll()
    r.clock.sleep(11)
    sells: list[str] = []

    def take() -> None:
        for x in r.b.working("ABC"):
            if x.type == "limit" and x.side == "sell":
                sells.append(str(x.limit))
                r.b.fill(x.id, str(x.limit))

    r.clock.on_sleep.append(take)
    r.gw.poll()  # the buy may still work: a sell against it is a wash trade (403); it is paged, not forced
    assert "H1_PROTECTION_TIMEOUT" in r.pages and t.held == 4 and not sells
    r.b.settle()  # the cancel lands
    r.clock.sleep(61)  # one collared close a minute, never a loop of sends
    r.beat()
    r.gw.poll()
    assert sells and t.held == 0 and t.state == "closed"


def test_h1_lots_the_stream_shows_filled_after_the_timer_are_the_trades_and_are_sold_with_the_rest(
    tmp_path: Path,
) -> None:
    """Three contracts, one filled, the cancel of the rest lost, no lookup answered: the timer runs out. The other two
    fill, and only the stream says so."""
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=500)
    r.quotes.set(OCC, "0.98", "1.00")
    doc = r.intent(engine="options_clone", option=True, qty=3, limit=1.0, stop=0.5, max_loss=400)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "1.00", qty=1)
    r.b.slow_cancel, r.b.fail_gets = True, 10**6
    polls(r, 14)
    assert "H1_PROTECTION_TIMEOUT" in r.pages and t.held == 1
    r.b.fill(t.entry_cid, "1.00", qty=2)
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(r.b.rec(t.entry_cid)), None, 2, 3, "x2", ""))
    polls(r, 2)
    assert t.held == 3
    r.b.slow_cancel, r.b.fail_gets = False, 0
    r.fill_sells_when_sleeping(OCC)
    polls(r, 200, until=lambda: not t.active)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


@pytest.mark.parametrize("unread", [0, 3])
def test_h1_a_stock_whose_last_shares_the_stream_shows_filled_after_the_timer_has_its_entrys_own_stop_alone(
    tmp_path: Path, unread: int
) -> None:
    """Ten bought, four at the timer, the rest over the stream: the stop of ten the broker made is the trade's, also when
    the buy cannot be read for `unread` polls, and no second one is sent beside it."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.b.slow_cancel, r.b.fail_gets = True, 10**6
    r.b.refuse_stop_types.add("limit")  # what the timer sells is not taken: the four are still held
    polls(r, 14)
    assert "H1_PROTECTION_TIMEOUT" in r.pages and t.held == 4
    r.b.fill(t.entry_cid, "20.00", qty=6)
    own = r.b.stop_leg(t.entry_cid)
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(r.b.rec(t.entry_cid)), None, 6, 10, "x2", ""))
    if unread:
        polls(r, 2 * unread)
        assert t.protect_cids == []
    r.b.slow_cancel, r.b.fail_gets = False, 0
    polls(r, 6)
    assert t.held == 10 and (t.stop_broker_id, t.stop_is_leg) == (own.id, True)
    assert [(s.id, s.qty) for s in r.b.resting_stops("ABC")] == [(own.id, 10)] and t.protect_cids == []


# ---- H2: one writer per account --------------------------------------------------------------------------------
def test_h2_a_second_lease_holder_is_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    other = Lease(r.lease_store, "live-main", "execution-2")
    assert other.acquire() is False


def test_h2_a_gateway_whose_fencing_token_is_stale_sends_nothing(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    _, token, exp = r.lease_store.rows["live-main"]
    r.lease_store.rows["live-main"] = ["execution-2", token + 1, exp]  # another gateway took over
    res = r.submit(r.intent())
    assert res.status == "refused" and not r.b.placed


# ---- H3: a duplicate's terms are always compared ---------------------------------------------------------------
def test_h3_a_duplicate_intent_id_with_different_terms_is_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent()
    assert r.submit(doc).status == "accepted"
    bad = {**doc, "qty": 11}
    bad["intent_id"] = doc["intent_id"]
    res = r.submit(bad)
    assert res.status == "refused" and res.codes in (["ID_TERMS_MISMATCH"], ["DUPLICATE_TERMS_DIFFER"])
    assert len(r.b.placed) == 1


def test_h3_the_same_intent_twice_is_one_order(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent()
    r.submit(doc)
    again = {**doc, "created_at": (r.clock() + dt.timedelta(seconds=3)).isoformat()}
    assert r.submit(again).status == "duplicate" and len(r.b.placed) == 1


def test_h3_a_taken_client_order_id_with_other_terms_is_never_taken_as_ours(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent()
    cid = doc["intent_id"] + "-e0"
    r.b.place(OrderRequest(cid, "ABC", "buy", 99, "limit", "day", AssetClass.STOCK, limit_price=Decimal("1.00")))
    r.submit(doc)
    leg = r.outbox.legs[cid]
    assert leg.state is S.REFUSED and "DUPLICATE_TERMS_DIFFER" in r.pages


# ---- H4: the journal fails closed -----------------------------------------------------------------------------
def _break_journal(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(path: Path, rec: object) -> str:
        raise ledger.LedgerWriteError("write failed (OSError)")

    monkeypatch.setattr(ledger, "append", boom)


def test_h4_a_journal_failure_refuses_entries_and_disarms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    _break_journal(monkeypatch)
    res = r.submit(r.intent())
    assert res.status == "refused" and "JOURNAL_FAILURE" in res.codes
    assert "JOURNAL_FAILURE" in r.gw.disarmed and not r.b.placed and "DISARMED_JOURNAL_FAILURE" in r.pages


def test_h4_exits_still_go_out_while_the_journal_is_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    _break_journal(monkeypatch)
    r.fill_sells_when_sleeping("ABC")
    res = r.submit(r.intent("exit", qty=10, limit=19.95, stop=None))
    assert res.status == "accepted" and t.state == "closed" and r.journal.backlog


# ---- H5: an outage is not only a page --------------------------------------------------------------------------
def test_h5_with_the_stream_down_fills_are_found_by_polling(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.on_stream_state(False)
    _, t = r.entered()
    assert t.state == "open" and r.gw.health_doc("0.1.0")["status"] == "degraded"


def test_h5_a_broker_that_cannot_be_read_turns_entries_off(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_reads = 100
    res = r.submit(r.intent())
    assert res.status == "refused" and "ACCOUNT_UNREADABLE" in res.codes and not r.b.placed


# ---- H6: halts and circuit breakers ----------------------------------------------------------------------------
def test_h6_nothing_exits_into_a_halt(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.00", "19.02", halted=True)
    res = r.submit(r.intent("exit", qty=10, limit=None, otype="market", stop=None))
    assert res.detail["flat"] is False and r.b.orders[t.stop_broker_id].status == "new"
    assert not [x for x in r.b.orders.values() if x.side == "sell" and x.type in ("limit", "market")]


def test_h6_a_market_wide_circuit_breaker_is_kill_1(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.market.halt = True
    r.gw.poll()
    res = r.submit(r.intent())
    assert res.status == "refused" and "MARKET_WIDE_HALT" in res.codes and "KILL_1" in res.codes


def test_h6_no_entry_into_a_halted_symbol(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01", halted=True)
    assert "HALTED" in r.submit(r.intent()).codes


# ---- H7: quote checks block ------------------------------------------------------------------------------------
def test_h7_a_stale_quote_blocks_the_entry(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01", age_s=3.0)
    assert "QUOTE_STALE" in r.submit(r.intent()).codes and not r.b.placed


def test_h7_a_wide_spread_blocks_the_entry(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.80", "20.20")
    assert "SPREAD_TOO_WIDE" in r.submit(r.intent()).codes


def test_h7_the_fat_finger_collar_blocks_the_entry(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    assert "PRICE_COLLAR" in r.submit(r.intent(limit=20.5, stop=19.5)).codes


# ---- H8: expiry day ---------------------------------------------------------------------------------------------
EXPIRY = dt.datetime(2026, 12, 4, 14, 31, tzinfo=ET)


def test_h8_no_option_openings_after_14_30_on_the_expiry_day(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=EXPIRY)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    res = r.submit(r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300))
    assert "EXPIRY_NO_OPENINGS" in res.codes


def test_h8_options_expiring_today_are_flat_by_14_45(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 14, 0, tzinfo=ET))
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    r.clock.t = dt.datetime(2026, 12, 4, 14, 45, tzinfo=ET)
    r.beat()
    r.quotes.set(OCC, "1.95", "2.05")
    r.fill_sells_when_sleeping(OCC)
    r.gw.poll()
    assert t.state == "closed" and t.exit_reason == "EXPIRY_FLAT" and r.b.held_qty(OCC) == 0


def test_h8_the_sweep_sends_do_not_exercise_for_anything_still_held(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 15, 12, tzinfo=ET))
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    r.b.pos["ABC261218C00020000"] = [1, Decimal(2), AssetClass.OPTION]  # not expiring today
    assert r.gw.dne_sweep() == [OCC] and r.b.dne == [OCC]
