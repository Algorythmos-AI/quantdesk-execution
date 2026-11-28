"""The red/green proof for every named audit and PR-rule test (docs/red-green.md).

For each entry, the guard the test pins is broken in the source (a small edit), the named test is run and MUST fail,
the edit is undone, and the test MUST pass again. The source is restored in a `finally`, and the script ends by
checking that `git diff` of src/ is empty, so a run can never leave a broken guard behind.

    python scripts/red_green.py [--write docs/red-green.md] [FILTER]
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "quantdesk_execution"
PY = sys.executable


@dataclass(frozen=True)
class Break:
    item: str
    test: str  # path::name under tests/
    file: str  # under src/quantdesk_execution
    edits: tuple[tuple[str, str], ...]
    what: str


def b(item: str, test: str, file: str, what: str, *edits: tuple[str, str]) -> Break:
    return Break(item, test, file, edits, what)


C, H, M, P = "unit/test_c_items.py", "unit/test_h_items.py", "unit/test_m_items.py", "unit/test_pr_rules.py"
BREAKS: list[Break] = [
    b(
        "C1",
        f"{C}::test_c1_timeout_404_late_fill_resolves_once",
        "outbox/resolver.py",
        "one 404 marks the leg absent",
        ("            self.ob.pending(leg)\n", "            self.ob.pending(leg)\n            self.ob.absent(leg)\n"),
    ),
    b(
        "C1",
        f"{C}::test_c1_one_404_after_a_timeout_keeps_the_leg_pending_and_blocks_more_entries",
        "risk/guard.py",
        "entries ignore unresolved legs",
        ('(ctx.engine_unresolved == 0, "OUTCOME_UNKNOWN")', '(True, "OUTCOME_UNKNOWN")'),
    ),
    b(
        "C1",
        f"{C}::test_c1_the_history_search_resolves_an_order_the_lookup_still_misses",
        "outbox/resolver.py",
        "no order-history search",
        ("        if self._search_history(leg):", "        if False:"),
    ),
    b(
        "C1",
        f"{C}::test_c1_a_404_while_cancelling_is_never_a_confirmation",
        "oms/sender.py",
        "a 404 confirms a cancel",
        (
            "            if o is not None:\n                last = o",
            "            if o is None:\n                return True, None\n            if o is not None:\n                last = o",
        ),
    ),
    b(
        "C2",
        f"{C}::test_c2_an_option_fill_gets_a_resting_single_leg_stop",
        "oms/manager.py",
        "options get no stop",
        (
            '        if t.held <= 0:\n            self._closed(t, "stop")\n            return\n        if cur is not None and statuses.is_resting_protection(cur) and cur.remaining == t.held:',
            '        if t.option:\n            return\n        if t.held <= 0:\n            self._closed(t, "stop")\n            return\n        if cur is not None and statuses.is_resting_protection(cur) and cur.remaining == t.held:',
        ),
    ),
    b(
        "C2",
        f"{C}::test_c2_an_option_stop_that_cannot_rest_pages_and_closes",
        "oms/manager.py",
        "giving up does not close",
        ('        self.flatten(t, "PROTECT_FAILED", positions, open_orders)', "        pass"),
    ),
    b(
        "C3",
        f"{C}::test_c3_a_stock_entry_is_an_oto_whose_stop_leg_goes_live_on_the_full_fill",
        "protect/stocks.py",
        "entries sent without the stop leg",
        ("        stop_loss=StopLoss(", "        stop_loss=None and StopLoss("),
    ),
    b(
        "C3",
        f"{C}::test_c3_a_held_leg_never_counts_as_protection",
        "broker/statuses.py",
        "a held leg counts as protection",
        ('RESTING: Final = frozenset({"new",', 'RESTING: Final = frozenset({"held", "new",'),
    ),
    b(
        "C4",
        f"{C}::test_c4_kill_1_refuses_entries_and_cancels_working_entries",
        "kill/controller.py",
        "kill 1 leaves working entries",
        ('                self._cancel(e, open_orders, {"entry"})', "                pass"),
        ("                            self.oms.s.cancel(leg.broker_id)", "                            pass"),
    ),
    b(
        "C4",
        f"{C}::test_c4_kill_2_cancels_working_orders_but_keeps_the_stops",
        "kill/controller.py",
        "kill 2 cancels the stops too",
        (
            "            if leg is None or leg.engine != engine or leg.kind not in kinds:",
            "            if leg is not None and (leg.engine != engine or leg.kind not in kinds):",
        ),
    ),
    b(
        "C4",
        f"{C}::test_c4_kill_3_flattens_with_a_collared_marketable_limit",
        "protect/orders.py",
        "the collar is wrong",
        ("q.bid * (1 - collar_pct / 100)", "q.bid * (1 - collar_pct / 10)"),
    ),
    b(
        "C4",
        f"{C}::test_c4_kill_3_never_sells_into_a_halt",
        "oms/manager.py",
        "flatten sells into a halt",
        ("        if q is not None and q.halted:\n", "        if False:\n"),
        ("            if q is None or q.halted:\n", "            if q is None:\n"),
    ),
    b(
        "C4",
        f"{C}::test_c4_kill_3_uses_a_market_order_only_as_the_last_resort",
        "oms/manager.py",
        "no last resort",
        (
            '        return self.exit(t, t.held, None, reason, positions, open_orders, kind="flatten", market=True)',
            "        return False",
        ),
    ),
    b(
        "C5",
        f"{C}::test_c5_an_unknown_position_turns_entries_off_pages_and_is_never_sold",
        "reconcile/poll.py",
        "unknown positions pass",
        ('            rep.codes.append("UNKNOWN_POSITION")', "            pass"),
    ),
    b(
        "C5",
        f"{C}::test_c5_our_oto_leg_is_linked_by_group_id_not_mistaken_for_a_foreign_order",
        "reconcile/poll.py",
        "legs matched by id prefix only",
        (
            "        ours = is_ours(o.client_order_id) or (o.group_id is not None and o.group_id in groups) or o.id in leg_ids",
            "        ours = is_ours(o.client_order_id)",
        ),
    ),
    b(
        "C5",
        f"{C}::test_c5_a_foreign_order_is_reported_and_left_alone",
        "reconcile/poll.py",
        "foreign orders pass",
        ('            rep.codes.append("UNKNOWN_ORDER")', "            pass"),
    ),
    b(
        "C6",
        f"{C}::test_c6_size_is_the_least_of_budget_equity_fraction_and_buying_power",
        "risk/sizing.py",
        "buying power ignored",
        ('        "buying_power": _floor(s.buying_power / unit),\n', ""),
    ),
    b(
        "C6",
        f"{C}::test_c6_the_account_is_read_fresh_for_every_entry",
        "gateway.py",
        "the account is cached",
        (
            "        account = self._view()  # read fresh for this order (C6)",
            '        account = getattr(self, "_acct", None) or self._view()\n        self._acct = account',
        ),
    ),
    b(
        "C6",
        f"{C}::test_c6_the_per_trade_loss_assumes_the_stop_gaps_through",
        "risk/sizing.py",
        "no gap-through",
        (
            "    return max(dist, Decimal(0)) * s.gap_through_factor * s.multiplier",
            "    return max(dist, Decimal(0)) * s.multiplier",
        ),
    ),
    b(
        "C6",
        f"{C}::test_c6_an_engine_without_a_budget_cannot_enter",
        "risk/sizing.py",
        "budget ignored",
        ('        "budget": _floor(s.budget_left / unit),\n', ""),
    ),
    b(
        "H1",
        f"{H}::test_h1_partial_fill_cancels_the_rest_waits_for_the_cancel_then_stops_the_filled_qty",
        "oms/manager.py",
        "the parent is never cancelled",
        ("                self.s.cancel(entry_broker_id)\n", "                pass\n"),
    ),
    b(
        "H1",
        f"{H}::test_h1_no_stop_is_sent_while_the_cancel_of_the_buy_is_unconfirmed",
        "oms/manager.py",
        "a stop goes out before the cancel is confirmed",
        (
            "            if not ok:\n                self._h1_timer(t)\n                return\n            if parent",
            "            if parent",
        ),
        (
            "                    if not ok2:\n                        self._h1_timer(t)\n                        return",
            "                    pass",
        ),
    ),
    b(
        "H1",
        f"{H}::test_h1_when_the_timer_runs_out_it_pages_and_closes_the_filled_shares_with_a_collared_limit",
        "oms/manager.py",
        "no timer",
        ("        if self.now() - started >= dt.timedelta(seconds=self.cfg.h1_timer_s):", "        if False:"),
    ),
    b(
        "H2",
        f"{H}::test_h2_a_second_lease_holder_is_refused",
        "lease/lease.py",
        "a refused acquire counts as held",
        (
            "        if h is None:\n            self.token = None\n            return False",
            "        if h is None:\n            return True",
        ),
    ),
    b(
        "H2",
        f"{H}::test_h2_a_gateway_whose_fencing_token_is_stale_sends_nothing",
        "lease/lease.py",
        "no fencing check",
        ("        if holder != self.holder or token != self.token:", "        if False:"),
    ),
    b(
        "H3",
        f"{H}::test_h3_a_duplicate_intent_id_with_different_terms_is_refused",
        "gateway.py",
        "ids not verified and duplicates not compared",
        ("            verify_intent_id(intent)\n", "            pass\n"),
        ("            if diff:", "            if False:"),
    ),
    b(
        "H3",
        f"{H}::test_h3_the_same_intent_twice_is_one_order",
        "gateway.py",
        "a duplicate is entered again",
        ('            return Result("duplicate", [], {"intent_id": intent["intent_id"]})', "            pass"),
    ),
    b(
        "H3",
        f"{H}::test_h3_a_taken_client_order_id_with_other_terms_is_never_taken_as_ours",
        "oms/sender.py",
        "a taken id is ours whatever its terms",
        ("        if found is not None and leg.request.same_terms(found):", "        if found is not None:"),
    ),
    b(
        "H4",
        f"{H}::test_h4_a_journal_failure_refuses_entries_and_disarms",
        "gateway.py",
        "entries pass a dead journal",
        (
            '            if entry:\n                return Result("refused", ["JOURNAL_FAILURE"])',
            "            if False:\n                pass",
        ),
    ),
    b(
        "H4",
        f"{H}::test_h4_exits_still_go_out_while_the_journal_is_down",
        "gateway.py",
        "exits stop with the journal",
        (
            '            if entry:\n                return Result("refused", ["JOURNAL_FAILURE"])',
            '            return Result("refused", ["JOURNAL_FAILURE"])',
        ),
    ),
    b(
        "H5",
        f"{H}::test_h5_with_the_stream_down_fills_are_found_by_polling",
        "oms/manager.py",
        "no poll fallback",
        (
            "            parent = self.s.read_id(leg.broker_id) if leg.broker_id else self.s.read(leg)",
            "            parent = None",
        ),
    ),
    b(
        "H5",
        f"{H}::test_h5_a_broker_that_cannot_be_read_turns_entries_off",
        "risk/guard.py",
        "an unreadable account passes",
        ('        codes.append("ACCOUNT_UNREADABLE")', "        pass"),
    ),
    b(
        "H6",
        f"{H}::test_h6_nothing_exits_into_a_halt",
        "oms/manager.py",
        "exits ignore halts",
        ("        if q is not None and q.halted:\n", "        if False:\n"),
    ),
    b(
        "H6",
        f"{H}::test_h6_a_market_wide_circuit_breaker_is_kill_1",
        "kill/controller.py",
        "breakers are not kill 1",
        (
            "floor = KillState.NO_ENTRIES if (market_halt or not self.hb.ok(engine)) else None",
            "floor = KillState.NO_ENTRIES if (not self.hb.ok(engine)) else None",
        ),
    ),
    b(
        "H6",
        f"{H}::test_h6_no_entry_into_a_halted_symbol",
        "risk/guard.py",
        "halted symbols pass",
        ('        out.append("HALTED")', "        pass"),
    ),
    b(
        "H7",
        f"{H}::test_h7_a_stale_quote_blocks_the_entry",
        "risk/guard.py",
        "quote age not blocking",
        ("    elif age > lim.max_quote_age_s(ask.option):", "    elif False:"),
    ),
    b(
        "H7",
        f"{H}::test_h7_a_wide_spread_blocks_the_entry",
        "risk/guard.py",
        "spread not blocking",
        ("    if (q.ask - q.bid) / mid * 100 > lim.max_spread_pct(ask.option):", "    if False:"),
    ),
    b(
        "H7",
        f"{H}::test_h7_the_fat_finger_collar_blocks_the_entry",
        "risk/guard.py",
        "collar not blocking",
        ("    if abs(ask.limit_price / mid - 1) * 100 > lim.collar_pct(ask.option):", "    if False:"),
    ),
    b(
        "H8",
        f"{H}::test_h8_no_option_openings_after_15_00_on_the_expiry_day",
        "risk/guard.py",
        "no expiry cut-off",
        (
            "    if ask.option and ctx.expiry_day and s is not None and ctx.now >= et(s.date, lim.option_last_open_et):",
            "    if False:",
        ),
    ),
    b(
        "H8",
        f"{H}::test_h8_options_expiring_today_are_flat_by_15_10",
        "gateway.py",
        "no 15:10 flatten",
        (
            '                self.oms.flatten(t, "EXPIRY_FLAT", self.positions, self.open_orders)',
            "                pass",
        ),
    ),
    b(
        "H8",
        f"{H}::test_h8_the_sweep_sends_do_not_exercise_for_anything_still_held",
        "gateway.py",
        "no DNE",
        ("                    self.b.do_not_exercise(p.symbol)\n", "                    pass\n"),
    ),
    b(
        "M1",
        f"{M}::test_m1_no_paper_host_anywhere_in_source_or_docs",
        "broker/alpaca.py",
        "a paper host in source",
        ("TIMEOUT: Final = ", "# https://paper-api.alpaca.markets\nTIMEOUT: Final = "),
    ),
    b(
        "M1",
        f"{M}::test_m1_the_adapter_and_stream_take_their_hosts_from_core_live_only",
        "broker/alpaca.py",
        "a host of the adapter's own",
        ("        self.base = base_url_for(env, Host.TRADING)", '        self.base = "https://example.test"'),
    ),
    b(
        "M2",
        f"{M}::test_m2_the_status_sets_cover_the_api_enum_exactly",
        "broker/statuses.py",
        "a status missing",
        ('        "held",\n', ""),
    ),
    b(
        "M2",
        f"{M}::test_m2_an_unknown_status_is_working_never_terminal",
        "broker/statuses.py",
        "unknown is terminal",
        ("    return Kind.UNKNOWN", "    return Kind.TERMINAL"),
    ),
    b(
        "M2",
        f"{M}::test_m2_the_journal_keeps_the_broker_status_as_given",
        "outbox/journal.py",
        "status dropped",
        (
            '        "broker_status": status if status is None or len(status) <= 32 else None,',
            '        "broker_status": None,',
        ),
    ),
    b(
        "M3",
        f"{M}::test_m3_prices_go_out_on_the_tick_grid_in_the_safe_direction",
        "broker/ticks.py",
        "no tick rounding",
        ('    q = price.quantize(inc, rounding=ROUND_CEILING if direction == "up" else ROUND_FLOOR)', "    q = price"),
    ),
    b(
        "M3",
        f"{M}::test_m3_orders_are_paged_to_the_end",
        "broker/alpaca.py",
        "one page only",
        ("            if len(raw) < PAGE:\n                return out", "            return out"),
    ),
    b(
        "M3",
        f"{M}::test_m3_fill_activities_are_paged_to_the_end",
        "broker/alpaca.py",
        "one page only",
        ("            if len(raw) < ACTIVITY_PAGE:", "            if True:"),
    ),
    b(
        "M4",
        f"{M}::test_m4_a_date_the_calendar_does_not_cover_refuses_entries",
        "risk/guard.py",
        "coverage ignored",
        ('(ctx.calendar_ok, "CALENDAR_NOT_COVERED")', '(True, "CALENDAR_NOT_COVERED")'),
    ),
    b(
        "M5",
        f"{M}::test_m5_the_pdt_fields_are_never_read",
        "broker/alpaca.py",
        "a PDT field read",
        (
            '            status=str(a.get("status", "")),',
            '            status=str(a.get("status", "") or a.get("pattern_day_trader")),',
        ),
    ),
    b(
        "M6",
        f"{M}::test_m6_a_redirect_is_refused_on_reads_and_sends",
        "broker/alpaca.py",
        "redirects followed",
        ("            follow_redirects=False,", "            follow_redirects=True,"),
    ),
    b(
        "M7",
        f"{M}::test_m7_an_entry_priced_on_a_quote_from_before_the_open_is_refused",
        "risk/guard.py",
        "pre-open quotes pass",
        ('        out.append("QUOTE_BEFORE_OPEN")', "        pass"),
    ),
    b(
        "M7",
        f"{M}::test_m7_no_market_order_in_the_opening_minute",
        "oms/manager.py",
        "market in the opening minute",
        ("        if market and (q is None or self.opening_minute()):", "        if market and q is None:"),
    ),
    b(
        "#709",
        f"{P}::test_pr709_the_root_kill_stops_every_engine",
        "risk/guard.py",
        "the root kill is ignored",
        (
            "    if not ctx.kill.entries_allowed:",
            '    if ctx.kill.source not in ("root", "root+engine") and not ctx.kill.entries_allowed:',
        ),
    ),
    b(
        "#712",
        f"{P}::test_pr712_caps_latches_kills_and_disarming_never_block_an_exit",
        "gateway.py",
        "a disarm blocks exits",
        (
            '        t = self.oms.find(intent["engine"], symbol)\n        if t is None:',
            '        if self.disarmed:\n            return Result("refused", ["DISARMED"])\n        t = self.oms.find(intent["engine"], symbol)\n        if t is None:',
        ),
    ),
    b(
        "#713",
        f"{P}::test_pr713_an_entry_never_goes_out_without_the_guard",
        "gateway.py",
        "the guard's answer ignored",
        (
            '        if not d.ok or d.size is None:\n            return Result("refused", list(d.codes) or ["SIZE_ZERO"])\n        qty = d.size.qty',
            '        qty = d.size.qty if d.size is not None else int(intent["qty"])',
        ),
    ),
    b(
        "#713",
        f"{P}::test_pr713_a_flat_read_while_our_fills_say_we_hold_is_not_a_close",
        "oms/manager.py",
        "a lagging flat read closes the trade",
        (
            '            self.note(t, "FLAT_READ_LAGGING")  # our fills say we hold: a lagging read, not a close (#713/#717)\n            return',
            '            self._closed(t, "flat")\n            return',
        ),
    ),
    b(
        "#715",
        f"{P}::test_pr715_a_live_flag_that_is_not_plainly_off_refuses_to_start",
        "runtime.py",
        "the flag unread",
        ('    live_flag_from(environ, "QD_LIVE")', "    pass"),
    ),
    b(
        "#716",
        f"{P}::test_pr716_a_missing_protective_sell_is_rested_again",
        "oms/manager.py",
        "no re-rest",
        (
            '        t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False\n        if t.protect_given_up:',
            "        return\n        if t.protect_given_up:",
        ),
    ),
    b(
        "#717",
        f"{P}::test_pr717_a_broken_journal_chain_refuses_arming",
        "gateway.py",
        "the chain unchecked",
        ("        if ledger.verify_chain(self.j.path):", "        if False:"),
    ),
    b(
        "#714",
        f"{P}::test_pr714_after_the_close_the_account_is_still_read_and_positions_managed",
        "gateway.py",
        "nothing managed after the close",
        (
            "            if account is not None:\n                for t in",
            "            s0 = self._session()\n            if account is not None and s0 is not None and self.now() < s0.close:\n                for t in",
        ),
    ),
    b(
        "#725",
        f"{P}::test_pr725_a_future_dated_quote_fails_closed",
        "risk/guard.py",
        "future quotes pass",
        ("    if age < -lim.future_tolerance_s:", "    if False:"),
    ),
    b(
        "#724",
        f"{P}::test_pr724_exit_codes_tell_the_truth",
        "__main__.py",
        "a future-stamped health is OK",
        ('    if age > max_age_s or age < -5 or doc.get("status") == "down":', '    if doc.get("status") == "down":'),
    ),
    b(
        "#718/#720",
        f"{P}::test_pr718_pr720_a_quote_from_a_feed_other_than_sip_or_opra_is_refused",
        "risk/guard.py",
        "any feed passes",
        ('    if q.feed != ("opra" if ask.option else "sip"):', "    if False:"),
    ),
    b(
        "#680",
        f"{P}::test_pr680_one_key_from_secret_files_with_no_fallback",
        "config.py",
        "secrets not from files only",
        (
            "class ExecutionSecrets(FileSecrets):",
            "from pydantic_settings import BaseSettings as _B\n\n\nclass ExecutionSecrets(_B):",
        ),
    ),
    b(
        "#635",
        f"{P}::test_pr635_a_trade_whose_protection_failed_is_still_managed",
        "oms/manager.py",
        "a given-up trade is abandoned",
        (
            "        if t.protect_given_up:\n            self._give_up(t, positions, open_orders)\n            return",
            "        if t.protect_given_up:\n            return",
        ),
    ),
    b(
        "#665",
        f"{P}::test_pr665_the_account_is_checked_before_any_rollback_cancel",
        "broker/cancel_only.py",
        "no account check",
        ("    if v:\n        raise AccountCheckError", "    if False:\n        raise AccountCheckError"),
    ),
    b(
        "#636",
        f"{P}::test_pr636_the_health_file_is_what_the_off_host_watchdog_and_healthcheck_read",
        "jobs.py",
        "the health file is empty",
        ("    durable_write(path, json.dumps(gw.health_doc(version)))", "    durable_write(path, json.dumps({}))"),
    ),
    b(
        "#637",
        f"{P}::test_pr637_pages_carry_no_symbol_price_or_account",
        "gateway.py",
        "pages carry symbols",
        (
            "                for c in rep.codes:\n                    self._page_once(c)",
            '                for c in rep.codes:\n                    self._page_once(c + " " + ",".join(self.positions))',
        ),
    ),
]


def run(test: str) -> bool:
    r = subprocess.run(
        [PY, "-m", "pytest", "-q", "-x", "-o", "addopts=", f"tests/{test}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return r.returncode == 0


def main(argv: list[str]) -> int:
    out_path = None
    if argv[:1] == ["--write"]:
        out_path, argv = Path(argv[1]), argv[2:]
    rows, bad = [], 0
    for brk in BREAKS:
        if argv and not any(a in brk.test or a == brk.item for a in argv):
            continue
        f = SRC / brk.file
        orig = f.read_text(encoding="utf-8")
        new = orig
        for old, rep in brk.edits:
            if old not in new:
                print(f"MISSING edit for {brk.test}: {old[:60]!r}", file=sys.stderr)
                bad += 1
                break
            new = new.replace(old, rep, 1)
        else:
            try:
                f.write_text(new, encoding="utf-8")
                red = not run(brk.test)
            finally:
                f.write_text(orig, encoding="utf-8")
            green = run(brk.test)
            ok = red and green
            bad += 0 if ok else 1
            rows.append((brk, red, green))
            print(f"{'ok ' if ok else 'BAD'} {brk.item:10} red={red} green={green} {brk.test}")
    diff = subprocess.run(["git", "diff", "--quiet", "--", "src"], cwd=ROOT, check=False).returncode
    if diff:
        print("src/ differs from git after the run", file=sys.stderr)
        bad += 1
    if out_path is not None:
        lines = [
            "# Red/green proof",
            "",
            "Produced by `make red-green` (`scripts/red_green.py --write docs/red-green.md`). For each named test the",
            "guard it pins was broken in the source, the test was run and failed (red), the source was restored, and the",
            "test passed (green). The edits are in `scripts/red_green.py`; `git diff -- src` was empty afterwards.",
            "",
            "| Item | Test | Guard broken | Red | Green |",
            "|---|---|---|---|---|",
        ]
        for brk, red, green in rows:
            name = brk.test.split("::")[1]
            lines.append(
                f"| {brk.item} | `{name}` | {brk.what} (`{brk.file}`) | {'yes' if red else 'NO'} | {'yes' if green else 'NO'} |"
            )
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
