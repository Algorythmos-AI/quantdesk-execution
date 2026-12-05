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
L = "unit/test_live_path_loopholes.py"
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
            "        pos_now = positions.get(t.symbol)\n",
            "        if t.option:\n            return\n        pos_now = positions.get(t.symbol)\n",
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
        (
            '        if q is not None and q.halted:\n            self.note(t, "EXIT_DEFERRED_HALT")',
            '        if False:\n            self.note(t, "EXIT_DEFERRED_HALT")',
        ),
        ("        if q is None or q.halted:\n            # E6", "        if q is None:\n            # E6"),
    ),
    b(
        "C4",
        f"{C}::test_c4_kill_3_uses_a_market_order_only_as_the_last_resort",
        "oms/manager.py",
        "no last resort",
        (
            '            t, t.held, None, reason, positions, open_orders, kind="flatten", market=True, requester=requester\n',
            '            t, t.held, None, reason, positions, open_orders, kind="flatten", market=False, requester=requester\n',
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
        ("            verify_intent_id(intent, session_date=self.ny_date())\n", "            pass\n"),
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
        (
            '        if found is not None and leg.request.same_terms(found):\n            self.ob.evidence(leg.cid, found, "DUPLICATE")\n            return',
            '        if found is not None:\n            self.ob.evidence(leg.cid, found, "DUPLICATE")\n            return',
        ),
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
            "            parent = self.s.view(leg.broker_id) if leg.broker_id else self.s.read(leg)",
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
        (
            '        if q is not None and q.halted:\n            self.note(t, "EXIT_DEFERRED_HALT")',
            '        if False:\n            self.note(t, "EXIT_DEFERRED_HALT")',
        ),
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
        f"{H}::test_h8_no_option_openings_after_14_30_on_the_expiry_day",
        "risk/guard.py",
        "no expiry cut-off",
        (
            "    if ask.option and ctx.expiry_day and s is not None and ctx.now >= s.close - lim.option_no_open_before_close:",
            "    if False:",
        ),
    ),
    b(
        "H8",
        f"{H}::test_h8_options_expiring_today_are_flat_by_14_45",
        "gateway.py",
        "no 14:45 flatten",
        (
            '                self.oms.flatten_isolated(t, "EXPIRY_FLAT", self.positions, self.open_orders)',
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
        (
            '    q = (price / inc).to_integral_value(rounding=ROUND_CEILING if direction == "up" else ROUND_FLOOR) * inc',
            "    q = price",
        ),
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
        ('q.halt_state != "trading" or self.opening_minute()):', 'q.halt_state != "trading"):'),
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
        ("        chain = ledger.verify_chain(self.j.path)", "        chain: list[str] = []"),
    ),
    b(
        "#714",
        f"{P}::test_pr714_after_the_close_the_account_is_still_read_and_positions_managed",
        "gateway.py",
        "nothing managed after the close",
        (
            "            if account is not None or self._snapshot_usable():\n                for t in",
            "            s0 = self._session()\n            if (account is not None or self._snapshot_usable()) and s0 is not None and self.now() < s0.close:\n                for t in",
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
            "        for c in codes:\n            self._condition(c)",
            '        for c in codes:\n            self._condition(c + " " + ",".join(self.positions))',
        ),
    ),
]


# ---- the adversarial review (E1-E22) and the guards it found untested (G1-G15) ---------------------------------
R = "unit/test_review_fixes.py"
BREAKS += [
    b(
        "E1",
        f"{R}::test_e1_an_exit_that_fills_after_its_cancel_went_unconfirmed_reduces_the_trade_and_the_rest_is_protected",
        "oms/manager.py",
        "sell legs not followed",
        ("        for cid in [*t.exit_cids, *t.protect_cids]:", "        for cid in []:"),
        (
            "            t.book_sell(broker_id, leg.filled_qty, leg.avg_price)\n            self.save(t)",
            "            pass",
        ),
    ),
    b(
        "E2",
        f"{R}::test_e2_a_persistent_condition_pages_again_the_next_day_and_is_resolved_when_it_clears",
        "gateway.py",
        "pages latched for ever",
        ("            self._paged.clear()", "            pass"),
        ("            if self.resolve is not None:\n                self.resolve(code)", "            pass"),
    ),
    b(
        "E3",
        f"{R}::test_e3_one_poll_reads_open_orders_and_positions_once_and_looks_up_nothing_unchanged",
        "gateway.py",
        "orders and positions read twice",
        (
            "        self.open_orders, self.positions = open_orders, positions",
            "        self.open_orders, self.positions = self.b.open_orders(), {p.symbol: p for p in self.b.positions()}",
        ),
    ),
    b(
        "E3",
        f"{R}::test_e3_a_poll_whose_view_fails_still_runs_the_kill_and_protective_paths",
        "gateway.py",
        "a failed view skips the kill",
        ("            if account is not None or self._snapshot_usable():", "            if account is not None:"),
    ),
    b(
        "E4",
        f"{R}::test_e4_an_excess_sell_seen_on_one_read_only_is_never_cancelled",
        "gateway.py",
        "excess on one read",
        ("confirmed_excess=self._excess_prev,", "confirmed_excess=None,"),
    ),
    b(
        "E5",
        f"{R}::test_e5_an_entry_answered_429_that_was_placed_is_found_and_protected",
        "oms/sender.py",
        "a 429 is a refusal",
        (
            "            self.ob.unknown(leg)\n            self.resolver.resolve(leg)",
            '            self.ob.refused(leg, "HTTP_429")',
        ),
    ),
    b(
        "E6",
        f"{R}::test_e6_a_flatten_without_market_data_pages_at_once_and_closes_on_the_broker_mark_after_5_minutes",
        "oms/manager.py",
        "the deferral has no bound",
        (
            "            late = since is not None and (",
            "            late = False and (",
        ),
    ),
    b(
        "E6",
        f"{R}::test_e6_a_positive_halt_is_waited_out_whatever_the_time",
        "oms/manager.py",
        "a halt is sold into",
        (
            "            since = dt.datetime.fromisoformat(t.halt_unknown_since) if unknown else None",
            "            since = dt.datetime.fromisoformat(t.flatten_deferred_since)",
        ),
        (
            '        if q is not None and q.halted:\n            self.note(t, "EXIT_DEFERRED_HALT")',
            '        if False:\n            self.note(t, "EXIT_DEFERRED_HALT")',
        ),
    ),
    b(
        "E7",
        f"{R}::test_e7_the_opening_minute_guard_is_wired_in_every_gateway",
        "gateway.py",
        "the guard not wired",
        ("        oms.opening_minute = self.in_opening_minute", "        pass"),
    ),
    b(
        "E9",
        f"{R}::test_e9_expiry_day_times_are_14_30_14_45_14_55_and_follow_a_half_day",
        "risk/limits.py",
        "openings until 15:00",
        (
            "option_no_open_before_close: dt.timedelta = dt.timedelta(minutes=90)",
            "option_no_open_before_close: dt.timedelta = dt.timedelta(minutes=60)",
        ),
    ),
    b(
        "E10",
        f"{R}::test_e10_option_prices_go_out_on_a_valid_grid_and_an_option_is_never_sold_at_market",
        "broker/ticks.py",
        "options priced in cents",
        ("        return NICKEL if price < THREE else DIME", "        return CENT"),
    ),
    b(
        "E11",
        f"{R}::test_e11_with_the_lease_store_down_exits_and_stops_still_go_out_but_entries_do_not",
        "lease/lease.py",
        "no close-only mode",
        (
            '            if self.token is not None and self._mono() < self._held_until:\n                return\n            raise LeaseError("LEASE_STORE_UNREACHABLE") from None',
            '            raise LeaseError("LEASE_STORE_UNREACHABLE") from None',
        ),
    ),
    b(
        "E11",
        f"{R}::test_e11_every_process_has_its_own_holder_and_a_takeover_gets_a_new_token",
        "lease/lease.py",
        "one holder name for every process",
        ('    return f"{base}.{host}.{os.getpid()}.{secrets.token_hex(3)}"[:64]', "    return base"),
    ),
    b(
        "E12",
        f"{R}::test_e12_without_a_journal_nothing_arms_and_init_creates_one_once",
        "gateway.py",
        "a missing journal arms",
        (
            '        if chain == ["missing"]:\n            codes.append("JOURNAL_MISSING")',
            "        if False:\n            pass",
        ),
    ),
    b(
        "E16",
        f"{R}::test_e16_a_parent_that_fills_after_the_h1_timer_has_its_oto_leg_adopted",
        "oms/manager.py",
        "a late OTO leg orphaned",
        ("        if leg.state is S.FILLED and not t.option and not t.stop_broker_id:", "        if False:"),
    ),
    b(
        "E17",
        f"{R}::test_e17_arming_needs_the_calendar_to_cover_today",
        "gateway.py",
        "coverage unchecked at arming",
        ("        if not self._calendar_ok():  # E17", "        if self.calendar is None:  # E17"),
    ),
    b(
        "E22",
        f"{R}::test_e22_a_cancel_intent_withdraws_the_entry_and_never_exits",
        "gateway.py",
        "a cancel reaches a filled entry",
        (
            '        elif leg is None or leg.terminal or not leg.broker_id or t.state not in ("entering", "absent"):',
            "        elif leg is None or not leg.broker_id:",
        ),
    ),
    b(
        "G1",
        f"{R}::test_g1_a_gateway_fenced_out_cannot_cancel",
        "oms/sender.py",
        "cancel without the lease",
        (
            "            self.lease.assert_may_reduce()\n        except Exception:  # noqa: BLE001 — another writer holds the account: no write",
            "            pass\n        except Exception:  # noqa: BLE001 — another writer holds the account: no write",
        ),
    ),
    b(
        "G3",
        f"{R}::test_g3_no_second_stop_while_the_last_one_is_unresolved",
        "oms/manager.py",
        "a second stop on an unresolved one",
        ("            elif sleg is not None and sleg.unresolved:", "            elif False:"),
    ),
    b(
        "G4",
        f"{R}::test_g4_an_exit_never_sells_into_shares_already_committed_to_resting_sells",
        "risk/guard.py",
        "resting sells ignored",
        ("        elif qty > position_qty - resting_sells:", "        elif qty > position_qty:"),
    ),
    b(
        "G5",
        f"{R}::test_g5_a_restart_keeps_the_sessions_disarms",
        "gateway.py",
        "a restart forgets disarms",
        (
            "            self.disarmed = {**self._journal_disarms, **self._saved_disarms(raw)}",
            "            self.disarmed = {}",
        ),
    ),
    b(
        "G6",
        f"{R}::test_g6_a_jobs_journal_never_writes",
        "outbox/journal.py",
        "a job's journal writes",
        ("        if self.read_only:\n            return self.seq\n", ""),
    ),
    b(
        "G8",
        f"{R}::test_g8_an_untradable_account_cannot_enter",
        "risk/guard.py",
        "an untradable account passes",
        ('        if not acct.tradable:\n            codes.append("ACCOUNT_NOT_TRADABLE")', "        pass"),
    ),
    b(
        "G10",
        f"{R}::test_g10_every_trade_is_flat_by_the_close_minus_10_minutes",
        "gateway.py",
        "no session-end flatten",
        (
            '                self.oms.flatten_isolated(t, "SESSION_END", self.positions, self.open_orders)',
            "                pass",
        ),
    ),
    b(
        "G11",
        f"{R}::test_g11_arming_needs_the_lease",
        "gateway.py",
        "arming without the lease",
        (
            '        if not self.lease.acquire():\n            codes.append("LEASE_NOT_HELD")',
            "        if False:\n            pass",
        ),
    ),
    b(
        "G12",
        f"{R}::test_g12_a_restored_arming_is_checked_again",
        "gateway.py",
        "a restore skips the checks",
        (
            "            codes = self.pre_arm_codes(rec, account)\n            if codes:\n                if codes != self.arm_refused:",
            "            codes: list[str] = []\n            if codes:\n                if codes != self.arm_refused:",
        ),
    ),
    b(
        "G13",
        f"{R}::test_g13_an_exit_never_sells_more_than_the_account_holds",
        "oms/manager.py",
        "no shortfall check",
        ("        if pre is None or pre.qty < t.held:", "        if pre is None:"),
        ("        if fresh is None or fresh.qty < t.held:", "        if fresh is None:"),
    ),
    b(
        "G15",
        f"{R}::test_g15_a_contract_mismatch_disarms",
        "gateway.py",
        "a mismatch never disarms",
        (
            "            if not self.contracts_ok():\n                self.disarm(DisarmReason.CONTRACT_MISMATCH)",
            "            pass",
        ),
    ),
]


# ---- the re-review (engine contract, behaviours, partial fixes, D5) and the guards it found untested ----------
BREAKS += [
    b(
        "A1",
        "unit/test_rereview.py::test_a1_an_exit_intent_shows_its_own_legs_and_fills",
        "gateway.py",
        "legs filed under the entry only",
        ("or (not entry and x.requested_by == intent_id)", "or False"),
    ),
    b(
        "A1",
        "unit/test_rereview.py::test_a1_the_entry_record_names_its_protective_stop",
        "gateway.py",
        "the OTO stop unlisted",
        ("if t is not None and t.stop_is_leg and t.stop_broker_id:", "if False:"),
        ('"stop_order_id": (t.stop_broker_id or None) if t is not None else None,', '"stop_order_id": None,'),
    ),
    b(
        "A2",
        "unit/test_rereview.py::test_a2_a_refused_intent_reposted_is_refused_again_with_the_same_reason",
        "gateway.py",
        "a refused re-post is a duplicate",
        ('            if done is not None and done.status == "refused" and not retry:', "            if False:"),
    ),
    b(
        "A3",
        "unit/test_rereview.py::test_a3_protect_at_an_unchanged_level_is_already_protected",
        "gateway.py",
        "an unchanged protect refused",
        ("                if new == t.stop_price:", "                if False:"),
    ),
    b(
        "A4",
        "unit/test_rereview.py::test_a4_an_exit_with_reason_dne_expiry_sends_do_not_exercise",
        "gateway.py",
        "DNE_EXPIRY ignored",
        ('            if intent["reason_code"] == "DNE_EXPIRY" and t.option:', "            if False:"),
    ),
    b(
        "A5",
        "unit/test_rereview.py::test_a5_kill_state_is_an_integer",
        "gateway.py",
        "kill_state null",
        (
            '"kill_state": int(kill.state) if kill.state is not None else 0,',
            '"kill_state": int(kill.state) if kill.state is not None else None,',
        ),
    ),
    b(
        "E5",
        "unit/test_rereview.py::test_e5_an_entry_refused_403_but_placed_is_resolved_by_id_and_the_engine_hears_503_until_known",
        "oms/sender.py",
        "a 403 entry is final",
        (
            "            elif entry:\n                # E5 (re-review)",
            "            elif False:\n                # E5 (re-review)",
        ),
    ),
    b(
        "E5",
        "unit/test_rereview.py::test_e5_a_lookup_that_finds_other_terms_is_not_evidence",
        "oms/sender.py",
        "other terms taken as ours",
        (
            '        if found is not None and leg.request.same_terms(found):\n            self.ob.evidence(leg.cid, found, "DUPLICATE")\n            return',
            '        if found is not None:\n            self.ob.evidence(leg.cid, found, "DUPLICATE")\n            return',
        ),
    ),
    b(
        "B-b",
        "unit/test_rereview.py::test_bb_no_market_order_while_the_halt_state_is_only_unknown",
        "oms/manager.py",
        "unknown halt treated as trading",
        (
            'if market and (q is None or q.halt_state != "trading" or self.opening_minute()):',
            "if market and (q is None or self.opening_minute()):",
        ),
        (
            '        if q is not None and q.halted:\n            self.note(t, "EXIT_DEFERRED_HALT")',
            '        if q is not None and q.halt_state == "halted":\n            self.note(t, "EXIT_DEFERRED_HALT")',
        ),
        (
            "        if q is None or q.halted:\n            # E6",
            '        if q is None or q.halt_state == "halted":\n            # E6',
        ),
    ),
    b(
        "B-b",
        "unit/test_rereview.py::test_bb_repeated_sell_refusals_page_once_and_stop",
        "oms/manager.py",
        "refusals loop",
        ("            if t.sell_refusals >= MAX_SELL_REFUSALS and not t.sell_blocked:", "            if False:"),
    ),
    b(
        "B-c",
        "unit/test_rereview.py::test_bc_the_close_only_window_ends_10_s_before_the_row_can_be_taken",
        "lease/lease.py",
        "no margin",
        (
            "self._held_until = started + self.ttl.total_seconds() - SAFETY_MARGIN_S",
            "self._held_until = started + self.ttl.total_seconds()",
        ),
    ),
    b(
        "B-c",
        "unit/test_rereview.py::test_bc_the_lease_holder_cannot_be_set_from_the_environment",
        "config.py",
        "holder from the environment",
        ("            holder=holder_id(),", '            holder=environ.get("QD_HOLDER") or holder_id(),'),
    ),
    b(
        "B-d",
        "unit/test_rereview.py::test_bd_a_stale_view_never_sells_what_a_fresh_read_says_is_gone",
        "oms/manager.py",
        "sells sized on the stale view",
        (
            "            pre = self.s.b.position(t.symbol)  # review B d: the account still holds the lots before the stop goes",
            "            pre = positions.get(t.symbol)  # review B d: the account still holds the lots before the stop goes",
        ),
    ),
    b(
        "B-e",
        "unit/test_rereview.py::test_be_a_stop_limit_with_only_a_bid_through_its_stop_is_left_alone",
        "oms/manager.py",
        "a bid counts as a trade",
        (
            "crossed = q is not None and not q.halted and q.last_trade is not None and q.last_trade <= cur.stop_price",
            "crossed = q is not None and not q.halted and q.bid <= cur.stop_price",
        ),
    ),
    b(
        "B-f",
        "unit/test_rereview.py::test_bf_reads_can_never_use_the_protective_window_and_relays_have_their_own",
        "broker/budget.py",
        "reads borrow the protective window",
        ('            "routine": ("routine",),', '            "routine": ("routine", "protect"),'),
    ),
    b(
        "B-f",
        "unit/test_rereview.py::test_bf_a_poll_never_holds_the_lock_across_broker_calls_for_more_than_5_s",
        "gateway.py",
        "no lock budget",
        (
            "        with self.lock:\n            self.oms.deadline = self.now() + dt.timedelta(seconds=LOCK_BUDGET_S)",
            "        with self.lock:\n            self.oms.deadline = None",
        ),
    ),
    b(
        "E2",
        "unit/test_rereview.py::test_e2_page_keys_carry_the_new_york_date",
        "runtime.py",
        "page key without the date",
        ('    return f"{code.lower()}:{now.astimezone(ET).date().isoformat()}"', "    return code.lower()"),
    ),
    b(
        "E4",
        "unit/test_rereview.py::test_e4_the_oto_leg_of_a_live_entry_is_never_cancelled_as_excess",
        "reconcile/poll.py",
        "a live entry's leg cancelled",
        (
            "            if o.group_id and o.group_id in live_groups:\n                continue",
            "            if False:\n                continue",
        ),
    ),
    b(
        "E8",
        "unit/test_review_fixes.py::test_e8_three_failed_entitlement_reads_turn_entries_off_and_a_good_read_turns_them_on",
        "gateway.py",
        "entitlement never pauses entries",
        ("            self._ent_fails >= ENTITLEMENT_FAILS\n", "            False\n"),
    ),
    b(
        "E13",
        "unit/test_review_fixes.py::test_e13_a_stop_limit_traded_through_and_unfilled_for_10_s_is_replaced_by_a_plain_stop",
        "oms/manager.py",
        "a gapped stop-limit kept",
        (
            "        if self.now() - dt.datetime.fromisoformat(t.stop_crossed_at) >= STOP_LIMIT_GRACE:",
            "        if False:",
        ),
    ),
    b(
        "E13",
        "unit/test_review_fixes.py::test_e13_stocks_protect_with_a_plain_stop_by_default",
        "gateway.py",
        "stock stop-limits by default",
        ("        if not option and not self.lim.stock_stop_limit:", "        if False:"),
    ),
    b(
        "E14",
        "unit/test_review_fixes.py::test_e14_a_delivery_is_protected_and_closed_only_on_the_owners_request",
        "gateway.py",
        "requests acted on twice",
        (
            '            if seq <= self._close_seq or r.get("engine") != "execution":',
            '            if r.get("engine") != "execution":',
        ),
    ),
    b(
        "E14",
        "unit/test_review_fixes.py::test_e14_the_0700_read_finds_the_previous_sessions_deliveries",
        "jobs.py",
        "the morning read uses today",
        (
            "    if deliveries.record(data_dir, prev, deliveries.from_events(events), deliveries.kinds(events)):",
            "    if deliveries.record(data_dir, gw.ny_date(), deliveries.from_events(events), deliveries.kinds(events)):",
        ),
    ),
    b(
        "E24",
        "unit/test_rereview.py::test_e24_a_deposit_before_arming_does_not_mask_a_loss",
        "gateway.py",
        "deposits count as P&L",
        (
            "                last_equity=account.last_equity + self.cash_flows,",
            "                last_equity=account.last_equity,",
        ),
    ),
    b(
        "D5",
        "unit/test_rereview.py::test_d5_reads_back_off_when_the_broker_is_unreachable_and_page_after_60_s",
        "broker/alpaca.py",
        "no back-off",
        (
            '        if now < self._next_try.get(ep, 0.0):\n            raise TransportError("BACKING_OFF")',
            '        if False:\n            raise TransportError("BACKING_OFF")',
        ),
    ),
    b(
        "D5",
        "unit/test_rereview.py::test_d5_the_gateway_pages_a_broker_outage_past_60_s",
        "gateway.py",
        "no outage page",
        ("            if outage is not None and outage() > BROKER_OUTAGE_PAGE_S:", "            if False:"),
    ),
    b(
        "G-E1",
        "unit/test_rereview.py::test_g_e1_the_stop_is_sized_to_what_is_actually_held",
        "oms/manager.py",
        "stop sized to t.held",
        ("        qty = min(t.held, room)", "        qty = t.held"),
    ),
    b(
        "G-E3",
        "unit/test_rereview.py::test_g_e3_a_view_older_than_30_s_is_never_used",
        "gateway.py",
        "snapshot age unbounded",
        (
            "        return self.last_view is not None and (self.now() - self.last_view).total_seconds() <= SNAPSHOT_MAX_AGE_S",
            "        return self.last_view is not None",
        ),
    ),
    b(
        "G-E3",
        "unit/test_rereview.py::test_g_e3_the_resolver_looks_up_at_most_5_legs_a_minute",
        "outbox/resolver.py",
        "resolver cap removed",
        ("        return len(self._recent) < MAX_PER_MIN", "        return True"),
    ),
    b(
        "G-E8",
        "unit/test_rereview.py::test_g_e8_an_unreadable_entitlement_is_not_ok",
        "quotes.py",
        "unreadable = ok",
        (
            '            return self._get("/entitlement").get("ok") is True\n        except (httpx.HTTPError, AttributeError, TypeError, ValueError):\n            return False',
            '            return self._get("/entitlement").get("ok") is True\n        except (httpx.HTTPError, AttributeError, TypeError, ValueError):\n            return True',
        ),
    ),
    b(
        "G-E10",
        "unit/test_rereview.py::test_g_e10_a_given_up_trade_tries_one_close_a_minute",
        "oms/manager.py",
        "give-up unbounded",
        (
            "        if last is not None and self.now() - last < GIVE_UP_EVERY:\n            return",
            "        if False:\n            return",
        ),
    ),
    b(
        "G-E12",
        "unit/test_rereview.py::test_g_e12_a_torn_journal_starts_close_only",
        "outbox/journal.py",
        "a torn journal is healthy",
        (
            "            # owner and the gateway runs close-only: no entries, no arming, exits and protection still go out\n            self.healthy = False",
            "            # owner and the gateway runs close-only: no entries, no arming, exits and protection still go out\n            pass",
        ),
    ),
    b(
        "G-E13",
        "unit/test_rereview.py::test_g_e13_a_halted_quote_never_replaces_a_stop_limit",
        "oms/manager.py",
        "a halted quote counts",
        (
            "crossed = q is not None and not q.halted and q.last_trade is not None",
            "crossed = q is not None and q.last_trade is not None",
        ),
    ),
    b(
        "G-E14",
        "unit/test_rereview.py::test_g_e14_a_short_delivery_is_never_touched",
        "gateway.py",
        "short deliveries handled",
        ('                self._condition("SHORT_DELIVERY")\n                continue', "                continue"),
    ),
    b(
        "G-E16",
        "unit/test_rereview.py::test_g_e16_a_late_leg_is_adopted_only_while_it_can_fill",
        "oms/manager.py",
        "dead legs adopted",
        ("            if sl is not None and statuses.can_fill(sl.status):", "            if sl is not None:"),
    ),
    b(
        "G-E18",
        "unit/test_rereview.py::test_g_e18_a_disarm_is_written_to_its_own_file",
        "gateway.py",
        "disarm file never written",
        ("            self._persist_disarms()", "            pass"),
    ),
    b(
        "G-E19",
        "unit/test_rereview.py::test_g_e19_protective_stop_limits_round_their_limit_down",
        "protect/stocks.py",
        "OTO limit rounded up",
        (
            'to_tick(stop_limit, AssetClass.STOCK, "down"),  # E19: room to fill',
            'to_tick(stop_limit, AssetClass.STOCK, "up"),  # E19: room to fill',
        ),
    ),
    b(
        "B-d",
        "unit/test_rereview.py::test_bd_an_exit_racing_a_stop_fill_closes_the_trade_and_pages_no_shortfall",
        "oms/manager.py",
        "a filled stop judged a shortfall",
        ("        if (pre is None or pre.qty < t.held) and t.stop_broker_id:", "        if False:"),
    ),
    b(
        "A3",
        "unit/test_rereview.py::test_a_an_exit_refused_for_a_passing_reason_goes_out_when_re_posted",
        "gateway.py",
        "a passing refusal blocks the exit all day",
        ("                and bool(RETRY_ON_REPOST & set(done.codes))", "                and False"),
    ),
    b(
        "G-E5",
        "unit/test_rereview.py::test_g_e5_a_lookup_never_takes_an_order_with_other_terms_as_evidence",
        "outbox/resolver.py",
        "lookup accepts other terms",
        (
            "            if o.client_order_id != leg.cid or not leg.request.same_terms(o):",
            "            if o.client_order_id != leg.cid:",
        ),
    ),
    b(
        "PAGER",
        "unit/test_rereview.py::test_pager_check_a_lost_page_turns_entries_off_and_a_good_check_turns_them_on",
        "gateway.py",
        "a lost page leaves entries on",
        ('            self.entries_off.add("PAGE_LOST")\n', "            pass\n"),
    ),
    b(
        "G-E19",
        "unit/test_rereview.py::test_g_e19_protective_stop_limits_round_their_limit_down",
        "protect/orders.py",
        "standalone stop-limit rounded up",
        ('        limit_price=to_tick(stop_limit, ac, "down"),', '        limit_price=to_tick(stop_limit, ac, "up"),'),
    ),
    b(
        "G-E20",
        "unit/test_rereview.py::test_g_e20_qty_available_bounds_a_sell",
        "oms/manager.py",
        "qty_available ignored",
        ("        qty = min(qty, t.held, fresh.qty_available)", "        qty = min(qty, t.held)"),
    ),
    b(
        "G-E21",
        "unit/test_rereview.py::test_g_e21_a_refused_send_is_looked_up_once_by_id",
        "oms/sender.py",
        "no lookup after a refusal",
        (
            "                found = self.b.get_by_client_id(leg.cid)\n            except TransportError:\n                found = None",
            "                found = None\n            except TransportError:\n                found = None",
        ),
    ),
    b(
        "G-E22",
        "unit/test_rereview.py::test_g_e22_a_cancel_from_another_engine_is_refused",
        "gateway.py",
        "another engine's cancel accepted",
        ('        if t is None or t.engine != intent["engine"]:', "        if t is None:"),
    ),
    b(
        "G-E23",
        "unit/test_rereview.py::test_g_e23_the_internal_engine_never_trips_the_correlated_latch",
        "gateway.py",
        "the internal engine latches",
        ("            if t.date == today and t.engine in self.engines:", "            if t.date == today:"),
    ),
    b(
        "G-E25",
        "unit/test_rereview.py::test_g_e25_the_live_key_client_trusts_nothing_from_the_environment",
        "broker/alpaca.py",
        "environment trusted",
        ("            trust_env=False,", "            trust_env=True,"),
    ),
    b(
        "G-E26",
        "unit/test_rereview.py::test_g_e26_lease_queries_carry_a_statement_timeout",
        "lease/lease.py",
        "no statement timeout",
        ('        c.execute("SET statement_timeout = 2000")', "        pass"),
    ),
    b(
        "MAX_POSITIONS",
        "unit/test_readiness.py::test_max_positions_refuses_an_entry_once_the_position_count_is_reached",
        "risk/guard.py",
        "the position count is never checked",
        ("        if ctx.open_positions >= arm.max_positions:", "        if False:"),
    ),
    b(
        "CONCENTRATION",
        "unit/test_readiness.py::test_concentration_refuses_an_entry_above_half_of_max_gross_in_one_symbol",
        "risk/guard.py",
        "one symbol may take all of max gross",
        ("        if sz.qty > 0 and sz.qty * ask.limit_price * mult > conc_left:", "        if False:"),
    ),
    b(
        "ORDER_RATE",
        "unit/test_readiness.py::test_order_rate_refuses_an_entry_once_the_minute_is_full",
        "risk/guard.py",
        "the order rate is never checked",
        ("    if ctx.orders_last_minute >= lim.max_orders_per_minute:", "    if False:"),
    ),
    b(
        "HEARTBEAT",
        "unit/test_readiness.py::test_engine_heartbeat_lost_refuses_entries_and_cancels_only_that_engines_working_entries",
        "risk/guard.py",
        "the guard ignores a lost heartbeat",
        ('(ctx.heartbeat_ok, "ENGINE_HEARTBEAT_LOST")', '(True, "ENGINE_HEARTBEAT_LOST")'),
    ),
    b(
        "HEARTBEAT",
        "unit/test_readiness.py::test_engine_heartbeat_lost_refuses_entries_and_cancels_only_that_engines_working_entries",
        "kill/controller.py",
        "a lost heartbeat cancels nothing",
        (
            "        floor = KillState.NO_ENTRIES if (market_halt or not self.hb.ok(engine)) else None",
            "        floor = KillState.NO_ENTRIES if market_halt else None",
        ),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_deficit_refuses_a_stock_entry_that_would_take_the_maintenance_excess_below_zero",
        "risk/margin.py",
        "the order's added requirement is ignored",
        (
            "    if excess < 0 or acct.equity < last or excess - added < 0 or cost + reserved_cost > bp:",
            "    if excess < 0 or acct.equity < last or cost + reserved_cost > bp:",
        ),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_deficit_sizes_options_against_options_buying_power_and_refuses_an_option_deficit",
        "risk/guard.py",
        "entries never meet the margin check",
        ("            codes += margin_codes(", "            codes += [] and margin_codes("),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_deficit_sizes_options_against_options_buying_power_and_refuses_an_option_deficit",
        "risk/guard.py",
        "options sized on stock buying power",
        (
            "                buying_power=acct.options_buying_power if ask.option else acct.buying_power,",
            "                buying_power=acct.buying_power,",
        ),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_deficit_refuses_while_the_account_is_already_in_deficit_or_below_last_closes_requirement",
        "risk/margin.py",
        "the previous close's requirement is ignored",
        ("    if excess < 0 or acct.equity < last or", "    if excess < 0 or"),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_deficit_refuses_while_the_account_is_already_in_deficit_or_below_last_closes_requirement",
        "risk/margin.py",
        "a missing margin field reads as zero",
        ('        return ["MARGIN_UNREADABLE"]', "        mm, last = Decimal(0), Decimal(0)"),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_fields_are_read_from_the_account_as_the_broker_names_them",
        "broker/alpaca.py",
        "maintenance margin never read",
        ('            maintenance_margin=_dec(a.get("maintenance_margin")),', "            maintenance_margin=None,"),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null",
        "gateway.py",
        "the snapshot publishes null SLOs",
        (
            '                    "slo": self.slo(e),',
            '                    "slo": dict.fromkeys(("order_ack_p95_ms", "journal_lag_ms", "quote_age_ms", "heartbeat_age_s")),',
        ),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null",
        "outbox/store.py",
        "the broker's answer is never timed",
        ("            leg.acked_at = leg.acked_at or self.now()\n            self._write(", "            self._write("),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null",
        "gateway.py",
        "the entry's quote age is not kept",
        ('            self._quote_age[intent["engine"]] = ', "            _ = "),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_the_ack_time_survives_a_restart",
        "outbox/store.py",
        "the ack time is lost on a restart",
        ('                leg.acked_at = parse_ts(r["ts"])', "                pass"),
    ),
    b(
        "CANARY",
        "unit/test_readiness.py::test_canary_arming_values_accept_the_one_contract_entry",
        "risk/limits.py",
        "one symbol may hold less than half of max gross",
        (
            '    concentration_fraction: Decimal = Decimal("0.5")',
            '    concentration_fraction: Decimal = Decimal("0.4")',
        ),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_deficit_reserves_working_entries_so_two_back_to_back_entries_cannot_both_pass",
        "gateway.py",
        "working entries are not reserved",
        (
            "        reserved_req, reserved_cost = self._working_entries()",
            "        reserved_req, reserved_cost = Decimal(0), Decimal(0)",
        ),
    ),
    b(
        "MARGIN",
        "unit/test_readiness.py::test_margin_deficit_never_blocks_an_exit",
        "oms/manager.py",
        "an exit is refused as if margin-checked",
        (
            '        if t.state not in ("open", "exiting"):\n            return t.state == "closed"\n        if self._working_sell(t) is not None:',
            '        if t.state not in ("open", "exiting"):\n            return t.state == "closed"\n        if kind == "exit":\n            return False\n        if self._working_sell(t) is not None:',
        ),
    ),
    b(
        "ACCT_FIELDS",
        "unit/test_readiness.py::test_account_fields_prints_the_six_margin_fields_as_numbers_only",
        "jobs.py",
        "an unreadable account reported as done",
        (
            "    except BrokerError:\n        return FAILED\n    vals",
            "    except BrokerError:\n        return OK\n    vals",
        ),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_an_ack_that_straddles_a_restart_is_not_counted",
        "outbox/store.py",
        "a replayed SENT leg is not marked",
        ("                leg.ack_unmeasured = True", "                pass"),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_an_ack_that_straddles_a_restart_is_not_counted",
        "gateway.py",
        "unmeasured acks are counted",
        ("            and not leg.ack_unmeasured\n", ""),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_a_quote_stamped_ahead_of_the_clock_is_clamped_to_zero",
        "gateway.py",
        "no clamp at zero",
        ("round(min(max(x, 0.0), 1e9), 3)", "round(min(x, 1e9), 3)"),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_a_broker_refusal_is_an_answer_and_is_timed",
        "outbox/store.py",
        "a refusal is not an answer",
        (
            "            leg.acked_at = leg.acked_at or self.now()  # a refusal is the broker's answer too",
            "            pass",
        ),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_journal_lag_is_the_age_of_the_oldest_backlogged_record",
        "outbox/journal.py",
        "the backlog is not aged",
        ("        if waiting:", "        if False:"),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_journal_lag_is_the_age_of_the_oldest_backlogged_record",
        "outbox/journal.py",
        "backlogged intents not aged",
        ('d.get("ts") or d.get("created_at")', 'd.get("ts")'),
    ),
    b(
        "SLO",
        "unit/test_readiness.py::test_slo_quote_age_goes_null_two_minutes_after_the_last_entry_check",
        "gateway.py",
        "a frozen quote age stays live",
        (
            "        if got is None or (self.now() - got[1]).total_seconds() > QUOTE_AGE_HOLD_S:",
            "        if got is None:",
        ),
    ),
    # ---- live-path loopholes review 2026-12-06 (F1-F5) -----------------------------------------------------------
    b(
        "F1",
        f"{L}::test_f1_flatten_unknown_halt_bounded_five_minutes",
        "oms/manager.py",
        "an unknown halt state with a quote waits forever",
        ('        unknown = q is None or q.halt_state == "unknown"', "        unknown = q is None"),
    ),
    b(
        "F1",
        f"{L}::test_f1_flatten_unknown_halt_bounded_five_minutes",
        "oms/manager.py",
        "the exit re-check blocks the bounded flatten",
        ("            q = replace(q, halted=False)", "            pass"),
    ),
    b(
        "F1",
        f"{L}::test_f1_a_confirmed_halt_still_blocks_the_flatten_past_the_bound",
        "oms/manager.py",
        "a positive halt is bounded too",
        (
            "            since = dt.datetime.fromisoformat(t.halt_unknown_since) if unknown else None",
            "            since = dt.datetime.fromisoformat(t.flatten_deferred_since)",
        ),
        (
            '        if halt_unknown_ok and q is not None and q.halt_state == "unknown":',
            "        if halt_unknown_ok and q is not None:",
        ),
    ),
    b(
        "F1",
        f"{L}::test_f1_an_engine_exit_on_an_unknown_halt_state_still_defers",
        "oms/manager.py",
        "an engine exit passes an unknown halt state",
        (
            '        if halt_unknown_ok and q is not None and q.halt_state == "unknown":',
            '        if q is not None and q.halt_state == "unknown":',
        ),
    ),
    b(
        "F1",
        f"{L}::test_f1_a_confirmed_halt_never_counts_toward_the_unknown_bound",
        "oms/manager.py",
        "the bound runs from the first deferral of any kind",
        (
            "            since = dt.datetime.fromisoformat(t.halt_unknown_since) if unknown else None",
            "            since = dt.datetime.fromisoformat(t.flatten_deferred_since) if unknown else None",
        ),
    ),
    b(
        "F1",
        f"{L}::test_f1_stock_flatten_past_the_collars_stays_on_limits_while_unknown",
        "oms/manager.py",
        "the ladder escalates to a market order while unknown",
        ("        if n < len(collars) or t.option or halt_unknown_ok:", "        if n < len(collars) or t.option:"),
    ),
    b(
        "F1",
        f"{L}::test_f1_stock_flatten_past_the_collars_stays_on_limits_while_unknown",
        "oms/manager.py",
        "no page when the ladder runs out",
        ('            self.note_once(t, "FLATTEN_LADDER_EXHAUSTED", note_every=True)', "            pass"),
    ),
    b(
        "F1",
        f"{L}::test_f1_a_confirmed_halt_with_a_zero_bid_never_counts_toward_the_unknown_bound",
        "oms/manager.py",
        "a halted zero bid counts as unknown",
        (
            '        if q is not None and q.halt_state != "halted" and (not q.bid.is_finite() or q.bid <= 0):',
            "        if q is not None and (not q.bid.is_finite() or q.bid <= 0):",
        ),
    ),
    b(
        "F1",
        f"{L}::test_f1_unknown_halt_with_a_zero_bid_closes_on_the_broker_mark_after_the_bound",
        "oms/manager.py",
        "the broker-mark close defers on an unknown state forever",
        (
            "                halt_unknown_ok=True,\n            )",
            "                halt_unknown_ok=False,\n            )",
        ),
    ),
    b(
        "F2",
        f"{L}::test_f2_flatten_no_bid_is_no_quote_never_sold_and_paged_once",
        "oms/manager.py",
        "a zero bid is sold off",
        (
            '        if q is not None and q.halt_state != "halted" and (not q.bid.is_finite() or q.bid <= 0):',
            "        if False:",
        ),
    ),
    b(
        "F2",
        f"{L}::test_f2_flatten_no_bid_is_no_quote_never_sold_and_paged_once",
        "oms/manager.py",
        "no bid is paged and journalled every poll",
        ("        first = not any(n[1:2] == [code] for n in t.notes)", "        first = True"),
    ),
    b(
        "F2",
        f"{L}::test_f2_an_engine_exit_without_a_limit_on_a_zero_bid_is_refused_exit_no_bid",
        "oms/manager.py",
        "an exit is priced off a zero bid",
        (
            '                self.note_once(t, "EXIT_NO_BID", note_every=True)  # no bid: nothing to collar off, nothing is sent\n                return False\n',
            "",
        ),
    ),
    b(
        "F2",
        f"{L}::test_f2_a_delivery_close_on_a_zero_bid_is_refused_exit_no_bid",
        "gateway.py",
        "a delivery is closed off a zero bid",
        ('                self.oms.note_once(t, "EXIT_NO_BID", note_every=True)', "                pass"),
        ("                return\n            qty = min(", "                qty = 0\n            qty = min("),
    ),
    b(
        "F2",
        f"{L}::test_f2_a_flatten_failure_pages_its_own_code_when_it_has_one",
        "oms/manager.py",
        "the failure's cause is hidden",
        (
            '            code = c if isinstance(c, str) and c else "FLATTEN_FAILED"',
            '            code = "FLATTEN_FAILED"',
        ),
    ),
    b(
        "F2",
        f"{L}::test_f2_one_trades_flatten_failure_never_stops_the_poll",
        "kill/controller.py",
        "one trade's failure aborts the poll",
        ('self.oms.flatten_isolated(t, "KILL_3"', 'self.oms.flatten(t, "KILL_3"'),
    ),
    b(
        "F3",
        f"{L}::test_f3_dne_sweep_retries_a_failed_positions_read",
        "gateway.py",
        "the sweep is done after one failed read",
        (
            "        elif (self.now() - self._dne_first[1]).total_seconds() >= DNE_RETRY_WINDOW_S:",
            "        else:",
        ),
    ),
    b(
        "F3",
        f"{L}::test_f3_a_stale_broker_view_never_skips_the_dne_sweep",
        "gateway.py",
        "a stale view skips the sweep",
        ("            self._dne_rules()  # F3", "            pass  # F3"),
        (
            "                self._expiry_rules()\n",
            "                self._expiry_rules()\n                self._dne_rules()\n",
        ),
    ),
    b(
        "F3",
        f"{L}::test_f3_dne_sweep_failed_pages_after_the_bound",
        "gateway.py",
        "no page when the retries run out",
        ('            self._page_once("DNE_SWEEP_FAILED")', "            pass"),
    ),
    b(
        "F3",
        f"{L}::test_f3_the_backstop_job_retries_with_backoff_then_sends",
        "jobs.py",
        "the job tries once",
        ("    for wait in DNE_RETRY_S:", "    for wait in ():"),
    ),
    b(
        "F3",
        f"{L}::test_f3_the_backstop_job_fails_loudly_when_every_try_fails",
        "jobs.py",
        "the job exits quietly",
        ('        gw.page("DNE_SWEEP_FAILED")\n        return FAILED', "        return OK"),
    ),
    b(
        "F4",
        f"{L}::test_f4_broker_rejected_entry_is_coded_counted_and_paged_once_per_class",
        "gateway.py",
        "a broker refusal of an entry is neither coded, counted nor paged",
        ('            if leg is not None and codes[0].startswith("BROKER_REJECTED_"):', "            if False:"),
    ),
    b(
        "F4",
        f"{L}::test_f4_broker_rejected_entry_is_coded_counted_and_paged_once_per_class",
        "oms/sender.py",
        "the refusal's class is lost",
        ('    if e.status == 403 and "buying power" in str(e).lower():', "    if False:"),
    ),
    b(
        "F5",
        f"{L}::test_f5_arming_is_refused_unless_the_account_facts_hold",
        "gateway.py",
        "arming ignores the account facts",
        ("        codes += guard.account_fact_codes(account, self.lim)  # F5", "        pass"),
    ),
    b(
        "F5",
        f"{L}::test_f5_an_entry_is_refused_once_the_account_facts_change",
        "risk/guard.py",
        "an entry ignores the account facts",
        ("        codes += account_fact_codes(acct, lim)", "        pass"),
    ),
    b(
        "F5",
        f"{L}::test_f5_account_facts_are_parsed_by_their_alpaca_names_and_missing_ones_stay_none",
        "broker/alpaca.py",
        "a missing shorting flag reads as off",
        (
            '            shorting_enabled=a["shorting_enabled"] if isinstance(a.get("shorting_enabled"), bool) else None,',
            '            shorting_enabled=bool(a.get("shorting_enabled")),',
        ),
    ),
    b(
        "F5",
        f"{L}::test_f5_readiness_names_the_account_facts_mismatch",
        "jobs.py",
        "readiness ignores the account facts",
        ("    codes += account_fact_codes(acct, gw.lim)  # F5", "    pass"),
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
