"""Live-path loopholes review, 2026-12-06 (F1-F5): each finding's named test, red before the fix and green after."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import AssetClass, OrderRequest, Position

OCC2 = "XYZ261204C00020000"  # a second contract, also expiring Friday 2026-12-04


def _alpaca(acct: dict[str, object]) -> AlpacaBroker:
    key = SecretStr("k")
    return verified_adapter(
        key,
        key,
        Environment.LIVE,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=acct)),
        sleep=lambda s: None,
    )


_ACCT: dict[str, object] = {
    "account_number": "LV12345678",
    "equity": "500",
    "last_equity": "500",
    "buying_power": "500",
    "options_buying_power": "480",
    "status": "ACTIVE",
}


# ---- F5: account facts at arming and on every entry ---------------------------------------------------------------
def test_f5_account_facts_are_parsed_by_their_alpaca_names_and_missing_ones_stay_none() -> None:
    a = _alpaca(
        {
            **_ACCT,
            "multiplier": "1",
            "shorting_enabled": False,
            "options_approved_level": 2,
            "options_trading_level": 2,
        }
    ).account()
    assert (a.multiplier, a.shorting_enabled, a.options_approved_level, a.options_trading_level) == ("1", False, 2, 2)
    b = _alpaca({**_ACCT, "shorting_enabled": "false", "options_trading_level": "x"}).account()
    assert (b.multiplier, b.shorting_enabled, b.options_approved_level, b.options_trading_level) == (
        None,
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("multiplier", "2"),
        ("multiplier", None),
        ("shorting_enabled", True),
        ("shorting_enabled", None),
        ("options_approved_level", 1),
        ("options_approved_level", None),
        ("options_trading_level", 1),
        ("options_trading_level", 3),
        ("options_trading_level", None),
    ],
)
def test_f5_arming_is_refused_unless_the_account_facts_hold(tmp_path: Path, field: str, value: object) -> None:
    r = Rig(tmp_path)
    setattr(r.b, field, value)
    r.arm()
    assert not r.gw.armed()
    assert "ACCOUNT_FACTS_MISMATCH" in r.gw.arm_refused


def test_f5_arming_passes_with_the_expected_account_facts(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed(), r.gw.arm_refused


def test_f5_an_entry_is_refused_once_the_account_facts_change(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed()
    r.b.shorting_enabled = True  # turned on in the broker's dashboard mid-session
    r.quotes.set("ABC", "19.99", "20.01")
    res = r.submit(r.intent(qty=10))
    assert res.status == "refused" and "ACCOUNT_FACTS_MISMATCH" in res.codes


def test_f5_readiness_names_the_account_facts_mismatch(tmp_path: Path) -> None:
    from quantdesk_execution import jobs

    r = Rig(tmp_path)
    r.gw.poll()
    r.b.multiplier = "4"
    assert "ACCOUNT_FACTS_MISMATCH" in jobs.readiness_codes(r.gw)


# ---- O1: a long option's stop rests below its entry limit, or the entry is refused ---------------------------------
@pytest.mark.parametrize("stop", [1.0, 1.04, 1.5, 0.96])
def test_o1_an_option_entry_whose_stop_is_not_below_its_limit_is_refused_and_nothing_is_sent(
    tmp_path: Path, stop: float
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.03", "1.05")
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=1.04, stop=stop, max_loss=300)
    res = r.submit(doc)
    assert res.status == "refused" and res.codes == ["ENTRY_STOP_NOT_BELOW"]
    assert r.b.placed == [] and doc["intent_id"] not in r.oms.trades
    assert r.submit(doc).codes == ["ENTRY_STOP_NOT_BELOW"]  # a re-post gets the same answer


def test_o1_an_option_entry_whose_stop_is_below_its_limit_is_still_accepted(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.03", "1.05")
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=1.04, stop=0.95, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    assert r.trade(doc).entry_limit == Decimal("1.00") and r.trade(doc).stop_price == Decimal("0.95")


# ---- G-D5: a long option's stop rests below the bid, or the entry is refused ----------------------------------------
def test_g_d5_an_option_entry_whose_stop_is_at_or_above_the_bid_is_refused_and_nothing_is_sent(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "0.92", "1.04")
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=1.04, stop=0.93, max_loss=300)
    res = r.submit(doc)
    assert res.status == "refused" and res.codes == ["ENTRY_STOP_AT_BID"]
    assert r.b.placed == [] and doc["intent_id"] not in r.oms.trades
    ok = r.intent(engine="options_clone", option=True, qty=1, limit=1.04, stop=0.90, max_loss=300)
    assert r.submit(ok).status == "accepted"


@pytest.mark.parametrize("stop_limit", [5.0, 1.0])
def test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent(
    tmp_path: Path, stop_limit: float
) -> None:
    # stop 0.95 with a stop limit of 5.00: the stop-limit sell would trigger and then rest far above the market
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.03", "1.05")
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(
        engine="options_clone", option=True, qty=1, limit=1.04, stop=0.95, stop_limit=stop_limit, max_loss=300
    )
    res = r.submit(doc)
    assert res.status == "refused" and res.codes == ["ENTRY_STOP_LIMIT_ABOVE_STOP"]
    assert r.b.placed == [] and doc["intent_id"] not in r.oms.trades
    assert r.submit(doc).codes == ["ENTRY_STOP_LIMIT_ABOVE_STOP"]  # a re-post gets the same answer


@pytest.mark.parametrize("stop_limit", [0.95, 0.90, 0.91, 0.96])  # 0.96 is sent as 0.95: on the grid, down
def test_o1_an_option_entry_whose_stop_limit_is_at_or_below_its_stop_is_still_accepted(
    tmp_path: Path, stop_limit: float
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.03", "1.05")
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(
        engine="options_clone", option=True, qty=1, limit=1.04, stop=0.95, stop_limit=stop_limit, max_loss=300
    )
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    assert r.trade(doc).stop_limit == Decimal(str(stop_limit))


# ---- F2: a zero bid never raises inside a flatten, and one trade's failure never stops the poll ---------------------
def _option_trade(r: Rig, occ: str = OCC) -> Trade:
    r.quotes.set(occ, "1.95", "2.05")
    r.quotes.set(occ[:3], "19.99", "20.01")
    doc = r.intent(
        engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300, occ=occ, symbol=occ[:3]
    )
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    return t


def test_f2_flatten_no_bid_is_no_quote_never_sold_and_paged_once(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    t = _option_trade(r)
    r.quotes.set(OCC, "0", "0.05")  # no bid
    r.kill(3)
    for _ in range(4):  # 3 minutes: inside the no-quote bound, every poll reaches the guard (nothing is working)
        r.beat()
        r.gw.poll()  # must not raise
        r.clock.t += dt.timedelta(minutes=1)
    assert not _sells(r), "a bid of zero is no quote: nothing is sold off it"
    assert r.pages.count("FLATTEN_NO_BID") == 1, "paged once a trade, not once a poll"
    assert sum(1 for n in t.notes if n[1] == "FLATTEN_NO_BID") == 1, "journalled once, not every poll"


def test_f2_an_engine_exit_without_a_limit_on_a_zero_bid_is_refused_exit_no_bid(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    t = _option_trade(r)
    r.quotes.set(OCC, "0", "0.05")
    for limit_note in ("TARGET", "TIME"):
        r.beat()
        doc = r.intent(
            "exit",
            engine="options_clone",
            option=True,
            qty=1,
            limit=None,
            otype="market",
            stop=None,
            reason=limit_note,
            symbol="ABC",
        )
        r.submit(doc)
    assert not _sells(r)
    assert any(n[1] == "EXIT_NO_BID" for n in t.notes)
    assert r.pages.count("EXIT_NO_BID") == 1


def test_f2_a_delivery_close_on_a_zero_bid_is_refused_exit_no_bid(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 7, 10, 0, tzinfo=ET))
    (r.data / "deliveries.json").write_text(
        json.dumps({"dlv-20261204-0001": {"symbol": "ABC", "qty": 100, "date": "2026-12-04", "closed": False}})
    )
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]
    r.quotes.set("ABC", "0", "20.01")
    r.arm()
    r.close_requests = [{"seq": 7, "hash": "h", "engine": "execution", "symbol_ref": "dlv-20261204-0001", "qty": 100}]
    r.gw.poll()
    r.gw.poll()
    assert not [o for o in r.b.orders.values() if o.side == "sell" and o.type == "limit"]
    assert r.pages.count("EXIT_NO_BID") == 1


def test_f2_one_trades_flatten_failure_never_stops_the_poll(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    r.arm()
    bad = _option_trade(r)
    good = _option_trade(r, OCC2)
    real = r.oms._flatten

    def boom(t: Trade, *a: object, **k: object) -> bool:
        if t.trade_id == bad.trade_id:
            raise ValueError("a price must be a positive Decimal")
        return real(t, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(r.oms, "_flatten", boom)
    r.quotes.set(OCC, "1.95", "2.05")
    r.quotes.set(OCC2, "1.95", "2.05")
    r.kill(3)
    r.beat()
    reconciled: list[bool] = []
    real_reconcile = r.gw._reconcile

    def reconcile() -> None:
        reconciled.append(True)
        real_reconcile()

    monkeypatch.setattr(r.gw, "_reconcile", reconcile)
    r.gw.poll()  # must not raise
    assert [x for x in r.b.orders.values() if x.side == "sell" and x.symbol == OCC2], "the next trade still closes"
    assert "FLATTEN_FAILED" in r.pages
    assert any(n[1] == "FLATTEN_FAILED" for n in bad.notes)
    assert reconciled, "reconcile, latches and health still run"
    assert good.trade_id != bad.trade_id


# ---- F1: an unknown halt state with a quote is bounded at 5 minutes; a confirmed halt still waits --------------------
def _sells(r: Rig, occ: str = OCC) -> list[Any]:
    return [x for x in r.b.orders.values() if x.side == "sell" and x.symbol == occ and x.type in ("limit", "market")]


def _wait(r: Rig, minutes: float) -> None:
    r.clock.t += dt.timedelta(minutes=minutes)
    r.beat()
    r.gw.poll()


def test_f1_flatten_unknown_halt_bounded_five_minutes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    t = _option_trade(r)
    r.quotes.set(OCC, "1.95", "2.05", halt_state="unknown")  # the halt feed dropped; OPRA quotes still flow
    r.kill(3)
    r.beat()
    r.gw.poll()
    assert not _sells(r) and "FLATTEN_DEFERRED" in r.pages
    _wait(r, 4)
    assert not _sells(r), "inside the bound it waits"
    _wait(r, 1.5)
    sells = _sells(r)
    assert sells, "after 5 minutes the collared limit goes out"
    assert all(x.type == "limit" for x in sells)  # an option is never sent a market order (E10)
    assert any(n[1] == "FLATTEN_HALT_UNKNOWN_EXPIRED" for n in t.notes)


def test_f1_a_confirmed_halt_still_blocks_the_flatten_past_the_bound(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _option_trade(r)
    r.quotes.set(OCC, "1.95", "2.05", halted=True)  # positively halted
    r.kill(3)
    r.beat()
    r.gw.poll()
    _wait(r, 10)
    assert not _sells(r)


def test_f1_an_engine_exit_on_an_unknown_halt_state_still_defers(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    t = _option_trade(r)
    r.quotes.set(OCC, "1.95", "2.05", halt_state="unknown")
    r.clock.t += dt.timedelta(minutes=10)
    r.beat()
    doc = r.intent(
        "exit", engine="options_clone", option=True, qty=1, limit=1.95, stop=None, reason="TARGET", symbol="ABC"
    )
    r.submit(doc)
    assert not _sells(r)
    assert any(n[1] == "EXIT_DEFERRED_HALT" for n in t.notes)


# ---- F3: the DNE sweep retries a failed positions read, and pages DNE_SWEEP_FAILED when it never gets one ----------
EXPIRY_DNE = dt.datetime(2026, 12, 4, 14, 55, tzinfo=ET)  # OCC expires today; the DNE time (close - 65 min)


def _flaky_positions(r: Rig, monkeypatch: pytest.MonkeyPatch, fails: int) -> list[int]:
    """The broker's positions read fails `fails` times, then answers. Returns the call counter."""
    real = r.b.positions
    calls = [0]

    def positions() -> list[Position]:
        calls[0] += 1
        if calls[0] <= fails:
            raise TransportError("HTTP 429")
        return real()

    monkeypatch.setattr(r.b, "positions", positions)
    return calls


def test_f3_dne_sweep_retries_a_failed_positions_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path, now=EXPIRY_DNE - dt.timedelta(minutes=1))
    r.gw.poll()  # the calendar is read before the DNE time
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    calls = _flaky_positions(r, monkeypatch, fails=10**6)
    r.clock.t = EXPIRY_DNE
    for _ in range(6):  # Alpaca blips for ~40 s: every poll's reads fail, the view goes stale
        r.gw.poll()
        r.clock.t += dt.timedelta(seconds=7)
    assert r.b.dne == []
    calls[0] = 10**7  # past the failures: the broker answers again
    r.gw.poll()
    assert r.b.dne == [OCC], "the sweep is tried again until a read succeeds"
    assert "DNE_SENT" in r.pages and "DNE_SWEEP_FAILED" not in r.pages


def test_f3_dne_sweep_failed_pages_after_the_bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path, now=EXPIRY_DNE - dt.timedelta(minutes=1))
    r.gw.poll()
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    _flaky_positions(r, monkeypatch, fails=10**6)
    r.clock.t = EXPIRY_DNE
    for _ in range(14):  # 2 min 10 s of failed reads
        r.gw.poll()
        r.clock.t += dt.timedelta(seconds=10)
    assert r.pages.count("DNE_SWEEP_FAILED") == 1 and r.b.dne == []


def test_f3_the_backstop_job_retries_with_backoff_then_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from quantdesk_execution import jobs

    r = Rig(tmp_path, now=EXPIRY_DNE)
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    calls = _flaky_positions(r, monkeypatch, fails=3)
    start = r.clock()
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.REFUSED  # REFUSED: something was instructed
    assert r.b.dne == [OCC] and calls[0] == 4
    assert r.clock() - start <= dt.timedelta(minutes=2)


def test_f3_the_backstop_job_fails_loudly_when_every_try_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from quantdesk_execution import jobs

    r = Rig(tmp_path, now=EXPIRY_DNE)
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]
    calls = _flaky_positions(r, monkeypatch, fails=10**6)
    start = r.clock()
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep) == jobs.FAILED
    assert calls[0] == 5 and "DNE_SWEEP_FAILED" in r.pages
    assert r.clock() - start <= dt.timedelta(minutes=2, seconds=5)


# ---- F4: a broker refusal of an entry is coded, counted once per order and paged once per class a session ----------
def _refuse_buys(r: Rig, status: int, detail: str) -> None:
    def hook(req: OrderRequest) -> None:
        if req.side == "buy":
            raise BrokerRejected(status, detail)

    r.b.on_place.append(hook)


def _entry_after_refusal(r: Rig, n: int) -> object:
    sym = ("ABC", "DEF", "GHI")[n - 1]  # a new idea in a new symbol each time
    r.quotes.set(sym, "19.99", "20.01")
    doc = r.intent(qty=1, symbol=sym)
    res = r.submit(doc)
    for _ in range(40):  # an entry refused with a 4xx is resolved by id first (E5): follow it to its answer
        if res.status != "unknown":
            break
        r.clock.t += dt.timedelta(seconds=5)  # the 404 window (resolver.WINDOW) is 2 minutes
        r.beat()
        r.gw.poll()
        res = r.submit(doc)
    return res


def test_f4_broker_rejected_entry_is_coded_counted_and_paged_once_per_class(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _refuse_buys(r, 403, "insufficient buying power")
    a = _entry_after_refusal(r, 1)
    assert a.status == "refused"  # type: ignore[attr-defined]
    assert {"BROKER_REJECTED_403", "BROKER_REJECTED_ENTRY", "BROKER_REJECTED_ENTRY_FUNDS"} <= set(a.codes)  # type: ignore[attr-defined]
    b = _entry_after_refusal(r, 2)
    assert "BROKER_REJECTED_ENTRY_FUNDS" in b.codes  # type: ignore[attr-defined]
    assert r.gw.engine_state("gap_hunter")["broker_rejected_entries"] == {"FUNDS": 2}
    assert r.pages.count("BROKER_REJECTED_ENTRY_FUNDS") == 1, "paged once a session per class, not per order"
    r.b.on_place.clear()
    _refuse_buys(r, 422, "order type refused")
    c = _entry_after_refusal(r, 3)
    assert "BROKER_REJECTED_ENTRY_422" in c.codes  # type: ignore[attr-defined]
    assert r.pages.count("BROKER_REJECTED_ENTRY_422") == 1
    assert r.gw.armed(), "no new latch: entries go on unless the existing latches say otherwise"


def test_f4_a_re_post_of_a_rejected_entry_is_counted_once(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _refuse_buys(r, 403, "insufficient options buying power")
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(qty=1)
    for _ in range(40):
        r.submit(doc)
        r.clock.t += dt.timedelta(seconds=5)  # the 404 window (resolver.WINDOW) is 2 minutes
        r.beat()
        r.gw.poll()
    assert "BROKER_REJECTED_ENTRY" in r.submit(doc).codes
    assert r.gw.engine_state("gap_hunter")["broker_rejected_entries"] == {"FUNDS": 1}


def test_f3_a_stale_broker_view_never_skips_the_dne_sweep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path, now=EXPIRY_DNE - dt.timedelta(minutes=1))
    r.gw.poll()
    r.b.pos[OCC] = [1, Decimal(2), AssetClass.OPTION]

    def account() -> object:
        raise TransportError("HTTP 503")

    monkeypatch.setattr(r.b, "account", account)  # the account read fails: the poll's view goes stale
    for _ in range(9):  # 14:54:00 to 14:55:04
        r.clock.t += dt.timedelta(seconds=8)
        r.gw.poll()
    assert r.b.dne == [OCC], "the sweep runs on its own read, not on the poll's view"


def test_f1_a_confirmed_halt_never_counts_toward_the_unknown_bound(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _option_trade(r)
    r.quotes.set(OCC, "1.95", "2.05", halted=True)
    r.kill(3)
    r.beat()
    r.gw.poll()
    for _ in range(6):  # confirmed halt for 6 minutes
        _wait(r, 1)
    r.quotes.set(OCC, "1.95", "2.05", halt_state="unknown")  # the halt feed drops while the symbol may still be halted
    _wait(r, 0.1)
    _wait(r, 4)
    assert not _sells(r), "the bound starts at the first unknown reading, not at the halt"
    _wait(r, 1.5)
    assert _sells(r), "5 minutes of unknown: the collared limit goes out"


def test_f1_stock_flatten_past_the_collars_stays_on_limits_while_unknown(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.99", "20.01", halt_state="unknown")
    r.kill(3)
    for _ in range(16):
        r.clock.sleep(61)
        r.beat()
        r.gw.poll()
    limits = [o for o in r.b.orders.values() if o.type == "limit" and o.side == "sell"]
    assert len(limits) > len(r.cfg.flatten_collars_pct), "re-priced collared limits go on past the ladder"
    assert not [o for o in r.b.orders.values() if o.type == "market"]
    assert not any(n[1] == "MARKET_REFUSED" for n in t.notes), "the market step is never even tried while unknown"
    assert r.pages.count("FLATTEN_LADDER_EXHAUSTED") == 1


def test_f2_a_flatten_failure_pages_its_own_code_when_it_has_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    t = _option_trade(r)

    class LeaseLost(Exception):
        code = "LEASE_NOT_HELD"

    def boom(*a: object, **k: object) -> bool:
        raise LeaseLost()

    monkeypatch.setattr(r.oms, "_flatten", boom)
    r.kill(3)
    r.beat()
    r.gw.poll()
    assert "LEASE_NOT_HELD" in r.pages and "FLATTEN_FAILED" not in r.pages
    assert any(n[1:] == ["FLATTEN_FAILED", "LEASE_NOT_HELD"] for n in t.notes)


def test_f5_a_non_ascii_digit_level_is_none_not_a_raise() -> None:
    a = _alpaca({**_ACCT, "options_approved_level": "²", "options_trading_level": "٣"}).account()
    assert (a.options_approved_level, a.options_trading_level) == (None, None)


def test_f3_no_calendar_is_a_failed_sweep_not_a_done_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path, now=EXPIRY_DNE)
    r.gw.calendar = None
    monkeypatch.setattr(r.gw.market, "calendar", lambda: None)
    assert r.gw.dne_sweep() is None


def test_f1_a_confirmed_halt_with_a_zero_bid_never_counts_toward_the_unknown_bound(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _option_trade(r)
    r.quotes.set(OCC, "0", "0.05", halted=True)  # OPRA often shows no bid during a halt
    r.kill(3)
    r.beat()
    r.gw.poll()
    for _ in range(6):
        _wait(r, 1)
    r.quotes.set(OCC, "1.95", "2.05", halt_state="unknown")
    _wait(r, 0.1)
    _wait(r, 4)
    assert not _sells(r), "the 6 halted minutes did not count: the bound starts at the first unknown reading"
    _wait(r, 1.5)
    assert _sells(r)


def test_f1_unknown_halt_with_a_zero_bid_closes_on_the_broker_mark_after_the_bound(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    t = _option_trade(r)
    r.b.marks[OCC] = Decimal("1.80")
    r.quotes.set(OCC, "0", "0.05", halt_state="unknown")  # F1's expiry-day case, with no bid
    r.kill(3)
    r.beat()
    r.gw.poll()
    for _ in range(6):
        _wait(r, 1)
    sells = _sells(r)
    assert sells and all(x.type == "limit" for x in sells), "a collared limit on the broker's mark, never market"
    assert any(n[1] == "FLATTEN_ON_BROKER_MARK" for n in t.notes)
