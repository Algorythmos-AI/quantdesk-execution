"""Rules carried from production PRs #628-#727 that touch execution. #723 (scoped ingest) is quantdesk-api's and
#718/#720 at the source are quantdesk-market-data's; the gateway's side of #718/#720 is tested here."""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger
from quantdesk_core.clock import ET
from quantdesk_core.config import ConfigError, Environment
from quantdesk_core.safety import AccountPolicy, DisarmReason, LiveFlagError
from quantdesk_core.sanitise import is_page_safe, render

from doubles.rig import OCC, Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution import jobs, runtime
from quantdesk_execution.broker.cancel_only import AccountCheckError, connect
from quantdesk_execution.config import ExecutionSecrets, Settings
from quantdesk_execution.risk import guard


def test_pr709_the_root_kill_stops_every_engine(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.kill(1)  # root
    r.quotes.set("ABC", "19.99", "20.01")
    r.quotes.set(OCC, "1.95", "2.05")
    a = r.submit(r.intent())
    b = r.submit(r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300))
    assert "KILL_1" in a.codes and "KILL_1" in b.codes


def test_pr712_caps_latches_kills_and_disarming_never_block_an_exit(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.kill(3)
    r.gw.disarm(DisarmReason.LATCH)
    assert guard.exit_codes("sell", 10, 10, 0) == []
    r.fill_sells_when_sleeping("ABC")
    res = r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    assert res.status == "accepted" and t.state == "closed"


def test_pr713_an_entry_never_goes_out_without_the_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    monkeypatch.setattr(guard, "entry", lambda ask, ctx, lim: guard.Decision(("TEST_REFUSAL",), None))
    assert r.submit(r.intent()).codes == ["TEST_REFUSAL"] and not r.b.placed


def test_pr713_a_flat_read_while_our_fills_say_we_hold_is_not_a_close(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00", qty=4)
    real = r.b.positions
    r.b.positions = lambda: []  # type: ignore[method-assign]  # the position read lags the fill
    r.gw.poll()
    r.b.positions = real  # type: ignore[method-assign]
    assert t.state == "open" and t.held == 4 and any(n[1] == "FLAT_READ_LAGGING" for n in t.notes)
    r.gw.poll()
    assert [s.qty for s in r.b.resting_stops("ABC")] == [4]
    assert r.gw.armed() and r.gw.reconcile_clean  # a lagging read never disarmed the session


def test_pr717_a_fill_landing_between_the_reads_of_one_poll_does_not_disarm(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    real = r.b.open_orders

    def orders_then_fill() -> list[Any]:
        out = real()
        if t.filled_qty == 0 and r.b.rec(t.entry_cid).status != "filled":
            r.b.fill(t.entry_cid, "20.00")  # fills after the orders read, before the positions read
        return out

    r.b.open_orders = orders_then_fill  # type: ignore[method-assign]
    r.gw.poll()
    assert r.gw.armed()  # 10 shares the orders list did not explain yet: entries off, nothing disarmed
    r.b.open_orders = real  # type: ignore[method-assign]
    r.gw.poll()
    assert r.gw.armed() and r.gw.reconcile_clean and t.state == "open" and t.filled_qty == 10


def test_pr715_a_live_flag_that_is_not_plainly_off_refuses_to_start(tmp_path: Path) -> None:
    s = Settings.from_environ({"QD_DATA": str(tmp_path), "QD_CONTROL": str(tmp_path), "QD_ACCOUNT_REF": "live-main"})
    with pytest.raises(LiveFlagError):
        runtime.build(s, {"QD_LIVE": "true"})


def test_pr716_a_missing_protective_sell_is_rested_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)  # the leg is gone at the broker (cancelled by hand, or by the broker)
    r.gw.poll()
    stops = r.b.resting_stops("ABC")
    assert [s.qty for s in stops] == [10] and t.stop_cid.endswith("-p0") and "PROTECT_MISSING" in r.pages


def test_pr717_a_broken_journal_chain_refuses_arming(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    p = r.journal.path
    lines = p.read_bytes().splitlines(keepends=True)
    i = next(n for n, x in enumerate(lines) if n and b'"gap_hunter"' in x)  # line 1 may be serve's lease record
    lines[i] = lines[i].replace(b'"gap_hunter"', b'"gap_huntex"', 1)
    p.write_bytes(b"".join(lines))
    assert ledger.verify_chain(p)
    rec = r.gw.arming
    assert rec is not None
    assert "JOURNAL_CHAIN_BROKEN" in r.gw.pre_arm_codes(rec, r.b.account())


def test_pr714_after_the_close_the_account_is_still_read_and_positions_managed(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.clock.t = dt.datetime(2026, 12, 1, 16, 5, tzinfo=ET)
    r.beat()
    r.b.cancel(t.stop_broker_id)
    r.gw.poll()
    assert r.gw.view_fresh() and r.b.resting_stops("ABC")
    r.quotes.set("XYZ", "9.99", "10.01")
    assert "OUTSIDE_ENTRY_WINDOW" in r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).codes


def test_pr725_a_future_dated_quote_fails_closed(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01", ts=r.clock() + dt.timedelta(seconds=5))
    assert "QUOTE_FUTURE_DATED" in r.submit(r.intent()).codes


def test_pr724_exit_codes_tell_the_truth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli.main([]) == cli.USAGE and cli.main(["dry-run"]) == cli.USAGE
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    assert cli.main(["health"]) == cli.FAILED  # no health file: not healthy
    r = Rig(tmp_path / "r")
    r.arm()
    jobs.write_health(r.gw, tmp_path / "health.json", "0.1.0")
    assert cli._health(tmp_path / "health.json", now=r.clock()) == cli.OK
    assert cli.main(["health"]) == cli.FAILED  # stamped by a clock days away from the host's: not believed
    r.entered()
    r.b.fill_log.append(r.b.fill_log[-1].__class__("b-99999", "ABC", "buy", 1, Decimal(20), r.clock(), "x"))
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED


def test_pr718_pr720_a_quote_from_a_feed_other_than_sip_or_opra_is_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    for feed in ("iex", "indicative"):
        r.quotes.set("ABC", "19.99", "20.01", feed=feed)
        assert "QUOTE_FEED_NOT_ALLOWED" in r.submit(r.intent(reason=f"F{feed.upper()}"[:10])).codes
    assert not r.b.placed


def test_pr680_one_key_from_secret_files_with_no_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("qd_alpaca_live_key_id", "from-env")
    monkeypatch.setenv("APCA_API_KEY_ID", "from-env")
    with pytest.raises(ConfigError):
        ExecutionSecrets.load(tmp_path)  # an empty secrets folder: no key, whatever the environment says


def test_pr635_a_trade_whose_protection_failed_is_still_managed(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    t.protect_given_up = True
    r.quotes.set("ABC", "19.99", "20.01", halted=True)  # the close cannot happen yet
    r.b.cancel(t.stop_broker_id)
    r.gw.poll()
    assert t.state == "open"
    r.quotes.set("ABC", "19.99", "20.01")
    r.clock.sleep(61)
    r.beat()
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert t.state == "closed"


def test_pr665_the_account_is_checked_before_any_rollback_cancel(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    good = AccountPolicy(
        env=Environment.LIVE, account_ref="live-main", account_number=r.b.account_number, deny=frozenset({"PA3VG00001"})
    )
    c = connect(lambda: r.b, good, "live-main")
    assert {n for n in dir(c) if not n.startswith("_")} == {"account", "positions", "open_orders", "cancel"}
    with pytest.raises(AccountCheckError):
        connect(
            lambda: r.b,
            AccountPolicy(
                env=Environment.LIVE,
                account_ref="live-main",
                account_number="LV00000001",
                deny=frozenset({"PA3VG00001"}),
            ),
            "live-main",
        )


def test_pr636_the_health_file_is_what_the_off_host_watchdog_and_healthcheck_read(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    jobs.write_health(r.gw, tmp_path / "h.json", "0.1.0")
    doc = json.loads((tmp_path / "h.json").read_text())
    from quantdesk_core import contracts

    assert contracts.errors("health", doc) == [] and doc["service"] == "execution"
    assert cli._health(tmp_path / "h.json", now=r.clock()) == cli.OK
    assert cli._health(tmp_path / "h.json", now=r.clock() + dt.timedelta(minutes=5)) == cli.FAILED  # stale is down


def test_pr637_pages_carry_no_symbol_price_or_account(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.b.pos["XYZ"] = [5, Decimal(10), r.b.pos["ABC"][2]]
    r.gw.poll()
    r.gw.poll()
    assert r.pages
    for code in r.pages:  # a page is a fixed reason code, never text built from orders or positions
        assert re.fullmatch(r"[A-Z0-9_]{2,40}", code), code
        title, msg = render("QD execution", f"execution: {code.lower()}")
        assert is_page_safe(title) and is_page_safe(msg)
