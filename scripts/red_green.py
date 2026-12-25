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
PC = "unit/test_pager_check.py"
CS = "unit/test_calendar_stale.py"
PI = "unit/test_position_intent.py"
CR = "unit/test_core_roles.py"
JT = "unit/test_job_timeouts.py"
LU = "unit/test_latch_unreadable.py"
DL = "unit/test_db_lease_limit.py"
LD = "unit/test_database_lost.py"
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
        ("                    self.b.do_not_exercise(contract)\n", "                    pass\n"),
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
        ("    q = (price / inc).to_integral_value(rounding=_ROUNDING[direction]) * inc", "    q = price"),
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
        "N",
        f"{M}::test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds",
        "gateway.py",
        "a failed re-fetch replaces the held calendar with nothing",
        (
            "        if fresh is not None:\n            self.calendar, self._calendar_day = fresh, today\n",
            "        self.calendar, self._calendar_day = fresh, today\n",
        ),
    ),
    b(
        "N",
        f"{M}::test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds",
        "gateway.py",
        "a failed re-fetch is not paged",
        ('            self._condition("CALENDAR_REFETCH_FAILED")', "            pass"),
    ),
    b(
        "N",
        f"{M}::test_n_a_kept_calendar_never_stands_in_for_a_day_it_does_not_cover",
        "gateway.py",
        "a calendar that does not cover today answers the expiry question",
        (
            "        if cal is None or not self._days_ok():\n            return True\n",
            "        if cal is None:\n            return True\n",
        ),
    ),
    b(
        "N",
        f"{M}::test_n_a_dne_sweep_on_a_kept_calendar_that_does_not_cover_today_is_a_failed_try",
        "gateway.py",
        "the sweep reads a calendar that does not cover today",
        (
            '            elif self.calendar is None or not self._days_ok():\n                self._page_once("DNE_SWEEP_NO_CALENDAR")',
            '            elif self.calendar is None:\n                self._page_once("DNE_SWEEP_NO_CALENDAR")',
        ),
    ),
    b(
        "N",
        f"{M}::test_n_no_calendar_is_invented_when_none_was_ever_fetched",
        "gateway.py",
        "a failed first fetch is reported as a failed re-fetch",
        (
            "        self._calendar_failed = fresh is None and self.calendar is not None\n",
            "        self._calendar_failed = fresh is None\n",
        ),
    ),
    b(
        "N",
        f"{M}::test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds",
        "gateway.py",
        "a poll between two tries reports the calendar as fetched",
        ("            return not self._calendar_failed\n", "            return True\n"),
    ),
    b(
        "N",
        f"{M}::test_n_a_fetched_calendar_that_does_not_cover_today_is_not_paged_as_a_failed_fetch",
        "gateway.py",
        "a poll between two tries reports a fetch that succeeded as failed",
        ("            return not self._calendar_failed\n", "            return self.calendar is None\n"),
    ),
    b(
        "N",
        f"{M}::test_n_a_fetch_that_left_today_uncovered_is_tried_again_only_after_its_wait",
        "gateway.py",
        "the calendar is fetched again on every poll",
        (
            "        if self._calendar_tried is not None and self.monotonic() - self._calendar_tried < wait:",
            "        if False:",
        ),
    ),
    b(
        "N",
        f"{M}::test_n_a_minute_of_polls_on_a_kept_calendar_fetches_once_and_refuses_no_read",
        "gateway.py",
        "the calendar is fetched again on every poll",
        (
            "        if self._calendar_tried is not None and self.monotonic() - self._calendar_tried < wait:",
            "        if False:",
        ),
    ),
    b(
        "N",
        f"{M}::test_n_a_minute_of_polls_on_a_kept_calendar_fetches_once_and_refuses_no_read",
        "gateway.py",
        "a kept calendar is fetched again every 2 s",
        ("CALENDAR_RETRY_KEPT_S = 60.0", "CALENDAR_RETRY_KEPT_S = 2.0"),
    ),
    b(
        "N",
        f"{M}::test_n_a_fetch_that_left_today_uncovered_is_tried_again_only_after_its_wait",
        "gateway.py",
        "with no calendar held the wait is the kept calendar's",
        (
            "        wait = CALENDAR_RETRY_NONE_S if self.calendar is None else CALENDAR_RETRY_KEPT_S",
            "        wait = CALENDAR_RETRY_KEPT_S",
        ),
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
            '        t = self._exit_trade(intent["intent_id"]) or self.oms.find(intent["engine"], symbol)\n        if t is None:',
            '        if self.disarmed:\n            return Result("refused", ["DISARMED"])\n        t = self._exit_trade(intent["intent_id"]) or self.oms.find(intent["engine"], symbol)\n        if t is None:',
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
        ("    durable_write(path, json.dumps(doc))\n", "    durable_write(path, json.dumps({}))\n"),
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
        "unit/test_armed_marker.py::test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_source_has_no_arming",
        "gateway.py",
        "a poll that leaves the gateway unarmed leaves the armed marker as it found it",
        (
            "        elif not self._restore_waits():\n            self._marker(False)",
            "        elif False:\n            self._marker(False)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_marker_with_no_gateway_behind_it_at_all_is_gone_after_one_poll",
        "gateway.py",
        "a poll that leaves the gateway unarmed leaves the armed marker as it found it",
        (
            "        elif not self._restore_waits():\n            self._marker(False)",
            "        elif False:\n            self._marker(False)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_marker_left_from_before_a_restart_stays_while_the_arm_source_or_the_account_cannot_be_read",
        "gateway.py",
        "a source that cannot be read takes away the marker of an arming that still stands",
        (
            "        if not self.arm_source_ok:\n            return True\n",
            "        if not self.arm_source_ok:\n            return False\n",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_marker_left_from_before_a_restart_stays_when_the_pre_arm_checks_refuse_a_restore_that_still_stands",
        "gateway.py",
        "a restore refused for a calendar that could not be read takes the marker away",
        (
            "        return bool(self.arm_refused)",
            '        return self.arm_refused in (["RECONCILE_UNCLEAN"], ["ACCOUNT_UNREADABLE"])',
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_marker_left_from_before_a_restart_stays_while_the_arm_source_or_the_account_cannot_be_read",
        "gateway.py",
        "an account that cannot be read at the restore takes the marker away",
        (
            "        return bool(self.arm_refused)",
            '        return self.arm_refused == ["RECONCILE_UNCLEAN"]',
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_an_unreadable_source_keeps_no_marker_for_an_arming_that_expired_or_was_disarmed",
        "gateway.py",
        "an arming that has expired keeps the marker while the source cannot be read",
        (
            "expires_at <= self.now():\n                return False",
            "expires_at <= self.now():\n                pass",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_an_unreadable_source_keeps_no_marker_for_an_arming_that_expired_or_was_disarmed",
        "gateway.py",
        "an arming that was disarmed keeps the marker while the source cannot be read",
        (
            "        if self._journal_disarms or self._saved_disarms(raw):\n            return False\n",
            "",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_restore_that_waits_for_the_first_reconcile_keeps_the_marker_only_for_the_journal_s_own_arming",
        "gateway.py",
        "another arming refused for an unreconciled view keeps the marker",
        (
            "        self._journal_arm_gone = raw != self._journal_arm\n",
            "",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_restore_that_waited_and_whose_arming_is_then_withdrawn_loses_the_marker",
        "gateway.py",
        "an arming the source withdrew still counts as standing",
        (
            "        if doc is None:\n            self._journal_arm_gone = True\n",
            "        if doc is None:\n",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_restore_that_waited_and_whose_arming_is_then_withdrawn_loses_the_marker",
        "gateway.py",
        "an arming the source withdrew keeps the marker on the refusal of an earlier poll",
        (
            "raw is None or self._journal_arm_gone:",
            "raw is None:",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_an_arming_taken_while_the_lease_store_blips_has_its_marker_at_the_next_poll",
        "gateway.py",
        "an armed gateway whose marker is missing does not write it at the next poll",
        (
            '            if not (self.data_dir / "armed").exists():\n                self._marker(True)',
            "            pass",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_record_is_invalid",
        "gateway.py",
        "a poll that leaves the gateway unarmed leaves the armed marker as it found it",
        (
            "        elif not self._restore_waits():\n            self._marker(False)",
            "        elif False:\n            self._marker(False)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_new_arming_the_pre_arm_checks_refuse_leaves_no_marker",
        "gateway.py",
        "a poll that leaves the gateway unarmed leaves the armed marker as it found it",
        (
            "        elif not self._restore_waits():\n            self._marker(False)",
            "        elif False:\n            self._marker(False)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_an_arming_that_ends_at_its_expiry_takes_the_marker_with_it",
        "gateway.py",
        "a poll that leaves the gateway unarmed leaves the armed marker as it found it",
        (
            "        elif not self._restore_waits():\n            self._marker(False)",
            "        elif False:\n            self._marker(False)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_restore_that_passes_keeps_the_marker_on_and_an_armed_gateway_keeps_it_poll_after_poll",
        "gateway.py",
        "the marker is taken away while a restore waits for the first reconcile",
        ("        elif not self._restore_waits():", "        else:"),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_restore_that_passes_keeps_the_marker_on_and_an_armed_gateway_keeps_it_poll_after_poll",
        "gateway.py",
        "the marker is taken away at every poll, armed or not",
        (
            "        elif not self._restore_waits():\n            self._marker(False)",
            "        if not self._restore_waits():\n            self._marker(False)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_marker_left_from_before_a_restart_stays_while_a_trade_is_open",
        "gateway.py",
        "the marker is taken away with a trade open",
        (
            "        if not on and self.oms.active():\n            return  #",
            "        if False:\n            return  #",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_gateway_that_disarms_with_a_trade_open_keeps_the_marker_until_the_trade_is_closed",
        "gateway.py",
        "the marker is taken away with a trade open",
        (
            "        if not on and self.oms.active():\n            return  #",
            "        if False:\n            return  #",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_an_arming_that_expires_with_a_trade_open_keeps_the_marker",
        "gateway.py",
        "the marker is taken away with a trade open",
        (
            "        if not on and self.oms.active():\n            return  #",
            "        if False:\n            return  #",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_gateway_that_does_not_hold_the_lease_never_takes_the_marker_away",
        "gateway.py",
        "a gateway without the lease takes the marker away",
        (
            "        if self.j.read_only or not self.lease.ok():\n            return\n        if not on",
            "        if self.j.read_only:\n            return\n        if not on",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_gateway_on_a_read_only_journal_never_takes_the_marker_away",
        "gateway.py",
        "a gateway on a read-only journal takes the marker away",
        (
            "        if self.j.read_only or not self.lease.ok():\n            return\n        if not on",
            "        if not self.lease.ok():\n            return\n        if not on",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_second_gateway_that_disarms_never_takes_the_serving_one_s_marker",
        "gateway.py",
        "the marker writer has no guard of its own",
        (
            "        if self.j.read_only or not self.lease.ok():\n            return\n        if not on",
            "        if False:\n            return\n        if not on",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_the_gateway_that_holds_the_lease_takes_the_marker_away_when_it_disarms",
        "gateway.py",
        "the marker writer never writes or removes",
        (
            "        if self.j.read_only or not self.lease.ok():\n            return\n        if not on",
            "        if True:\n            return\n        if not on",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_an_armed_gateway_whose_marker_is_missing_writes_it_again_and_does_not_rewrite_one_that_is_there",
        "gateway.py",
        "an armed gateway does not write a missing marker again",
        (
            '            if not (self.data_dir / "armed").exists():\n                self._marker(True)',
            "            if False:\n                self._marker(True)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_an_armed_gateway_whose_marker_is_missing_writes_it_again_and_does_not_rewrite_one_that_is_there",
        "gateway.py",
        "an armed gateway rewrites its marker at every poll",
        (
            '            if not (self.data_dir / "armed").exists():\n                self._marker(True)',
            "            if True:\n                self._marker(True)",
        ),
    ),
    b(
        "E5",
        "unit/test_armed_marker.py::test_e5_a_restore_with_the_session_s_disarm_leaves_no_marker",
        "gateway.py",
        "an arming restored with its disarms writes the marker",
        (
            "            self._marker(self.armed())\n            return",
            "            self._marker(True)\n            return",
        ),
        (
            "        elif not self._restore_waits():\n            self._marker(False)",
            "        elif False:\n            self._marker(False)",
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
        (
            "        common = self.common_arm_codes(account, calendar_covered=self._calendar_ok())",
            "        common = self.common_arm_codes(account, calendar_covered=self.calendar is not None)",
        ),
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
            '        if not self.lease.acquire():\n            own.append("LEASE_NOT_HELD")',
            "        if False:\n            pass",
        ),
    ),
    b(
        "G12",
        f"{R}::test_g12_a_restored_arming_is_checked_again",
        "gateway.py",
        "a restore skips the checks",
        (
            "            codes = self.pre_arm_codes(rec, account)\n            if codes:\n                # a poll reads the arming",
            "            codes: list[str] = []\n            if codes:\n                # a poll reads the arming",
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
    b(
        "L1",
        f"{R}::test_l1_a_minute_of_polls_fits_the_routine_read_pool_stream_up_or_down",
        "__main__.py",
        "the stream-down wait is 1 s",
        ("POLL_STREAM_DOWN_S: Final = 2.0", "POLL_STREAM_DOWN_S: Final = 1.0"),
    ),
    b(
        "L1",
        f"{R}::test_l1_the_stream_down_wait_is_never_shorter_than_the_stream_up_wait",
        "__main__.py",
        "the stream-down wait is 1 s",
        ("POLL_STREAM_DOWN_S: Final = 2.0", "POLL_STREAM_DOWN_S: Final = 1.0"),
    ),
    b(
        "L1",
        f"{R}::test_l1_a_minute_of_the_serve_loop_waits_the_poll_wait_after_every_poll_and_no_read_is_refused",
        "__main__.py",
        "the serve loop waits 1 s with the stream down, whatever the constant says",
        ("        wait(poll_wait_s(stream_healthy()))", "        wait(2.0 if stream_healthy() else 1.0)"),
    ),
    b(
        "L1",
        f"{R}::test_l1_a_minute_of_the_serve_loop_waits_the_poll_wait_after_every_poll_and_no_read_is_refused",
        "__main__.py",
        "the serve loop does not wait between polls",
        ("        wait(poll_wait_s(stream_healthy()))", "        wait(0)"),
    ),
    b(
        "L1",
        f"{R}::test_l1_the_serve_loop_waits_on_stop_itself_so_one_poll_runs_before_a_stop_half_a_second_later",
        "__main__.py",
        "the default wait returns at once",
        ("    wait = stop.wait if wait is None else wait", "    wait = (lambda _s: None) if wait is None else wait"),
    ),
    b(
        "L1",
        f"{R}::test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health",
        "__main__.py",
        "serve gives the loop a wait that does not end when stop is set",
        ("serve_loop(stop, poll=poll", "serve_loop(stop, time.sleep, poll=poll"),
    ),
    b(
        "L1",
        f"{R}::test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health",
        "__main__.py",
        "serve gives the loop a wait of its own length",
        ("serve_loop(stop, poll=poll", "serve_loop(stop, lambda _s: stop.wait(1.0), poll=poll"),
    ),
    b(
        "L1",
        f"{R}::test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health",
        "__main__.py",
        "serve tells the loop the stream is always up",
        ("stream_healthy=lambda: gw.stream_healthy", "stream_healthy=lambda: True"),
    ),
    b(
        "L1",
        f"{R}::test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health",
        "__main__.py",
        "serve's poll writes health without polling",
        ("            gw.poll()\n            jobs.write_health", "            jobs.write_health"),
    ),
    b(
        "L1",
        f"{R}::test_l1_the_serve_loop_ticks_first_and_then_once_a_minute_and_outlives_a_failing_poll",
        "__main__.py",
        "the once-a-minute work runs every ten minutes",
        ("TICK_S: Final = 60.0", "TICK_S: Final = 600.0"),
    ),
    b(
        "L1",
        f"{R}::test_l1_the_serve_loop_ticks_first_and_then_once_a_minute_and_outlives_a_failing_poll",
        "__main__.py",
        "a failing poll ends the loop",
        ('            log("poll_failed", error=e.__class__.__name__)', "            raise"),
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
        (
            '            if intent["reason_code"] == "DNE_EXPIRY" and t.option and not t.dne_asked:',
            "            if False:",
        ),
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
            "self._held_until = began + self.window_s",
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
        ("        if self._ent_fails >= ENTITLEMENT_FAILS and not 0 <=", "        if False and not 0 <="),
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
        "unit/test_review_fixes.py::test_e14_the_0700_read_after_a_friday_holiday_reads_every_date_since_the_previous_session",
        "jobs.py",
        "the morning read takes only the previous session and today",
        ("for n in range((today - prev).days + 1)", "for n in (0, (today - prev).days)"),
    ),
    b(
        "E14",
        "unit/test_review_fixes.py::test_e14_the_0700_read_refuses_a_previous_session_too_far_back",
        "jobs.py",
        "the morning read's span is unbounded",
        ("not 0 < (today - prev).days < DELIVERIES_MAX_DAYS", "False"),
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
            '        elif now < self._next_try.get(ep, 0.0):\n            raise TransportError("BACKING_OFF")',
            '        elif False:\n            raise TransportError("BACKING_OFF")',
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
            "        return self._within(self._view_at, SNAPSHOT_MAX_AGE_S)",
            "        return self._view_at is not None",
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
        ("            retry = closing or (\n", "            retry = (\n"),  # T1: every closing intent is run again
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
        "unit/test_rereview.py::test_pager_check_a_lost_page_turns_entries_off_and_a_good_check_does_not_turn_them_on",
        "gateway.py",
        "a lost page leaves entries on",
        (
            '            self.entries_off.discard("PAGER_UNAVAILABLE")\n            self._page_lost()\n',
            "            pass\n",
        ),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_page_lost_stays_until_the_next_new_york_day",
        "gateway.py",
        "a held PAGE_LOST ends at the next clean check",
        ("        if self.ny_date() > day:\n            return True\n", "        if True:\n            return True\n"),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_page_lost_stays_until_the_next_new_york_day",
        "gateway.py",
        "a held PAGE_LOST never ends",
        ("        if self.ny_date() > day:\n            return True\n", "        if False:\n            return True\n"),
        # the rig writes a passing pager check at the next day's arming: that A9 rule is broken too, so only the date
        # can end the loss here
        ("        return checked is not None and lost_at < checked <= now\n", "        return False\n"),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_page_lost_stays_until_the_next_new_york_day",
        "gateway.py",
        "the poll never reads the pager (only an entry does)",
        ("            self._pages_ok()\n            if account is not None:", "            if account is not None:"),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_a_clock_set_back_keeps_the_loss",
        "gateway.py",
        "a loss dated after today clears",
        ("        if self.ny_date() > day:\n", "        if self.ny_date() != day:\n"),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_a_clock_set_back_keeps_the_loss",
        "gateway.py",
        "a new loss writes today over a later held day",
        (
            "        self._lost_day = today if self._lost_day is None else max(self._lost_day, today)\n",
            "        self._lost_day = today\n",
        ),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_a_forward_clock_step_then_correction_holds_again",
        "gateway.py",
        "a loss cleared by date removes the file",
        (
            "        if day is not None and self._page_lost_clears(day, at):\n            day, self._lost_at = None, None\n",
            "        if day is not None and self._page_lost_clears(day, at):\n            day, self._lost_at = None, None\n"
            "            (self.data_dir / PAGE_LOST_FILE).unlink(missing_ok=True)\n",
        ),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_a_job_never_writes_page_lost_json",
        "gateway.py",
        "a scheduled job writes page-lost.json",
        ("        if self.j.read_only:\n            return\n        doc = {", "        doc = {"),
    ),
    b(
        "W3",
        "unit/test_page_lost_latch.py::test_no_pager_means_no_entries_and_exits_still_run",
        "gateway.py",
        "PagerUnavailable from the production check turns nothing off",
        (
            '        except PagerUnavailable:\n            self.entries_off.add("PAGER_UNAVAILABLE")\n',
            "        except PagerUnavailable:\n            pass\n",
        ),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_page_lost_survives_a_gateway_restart",
        "gateway.py",
        "page-lost.json is not read",
        (
            "            if not p.exists():\n                return None\n",
            "            if True:\n                return None\n",
        ),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_a_corrupt_page_lost_file_keeps_entries_off",
        "gateway.py",
        "an unreadable page-lost.json counts as no loss",
        ("            kept, unreadable = None, True\n", "            kept, unreadable = None, False\n"),
    ),
    b(
        "W3",
        "unit/test_page_lost_latch.py::test_no_pager_means_no_entries_and_exits_still_run",
        "gateway.py",
        "no pager is no check (entries on)",
        (
            "            if self.pager_check is None:\n                raise PagerUnavailable\n",
            "            if self.pager_check is None:\n                return\n",
        ),
        (
            '            self.entries_off.add("PAGER_UNAVAILABLE")\n        self._pages_ok(check=False)',
            "            pass\n        self._pages_ok(check=False)",
        ),
    ),
    b(
        "W3",
        "unit/test_page_lost_latch.py::test_no_pager_means_no_entries_and_exits_still_run",
        "runtime.py",
        "Pages without a pager checks nothing",
        (
            "        if self.pager is None:\n            raise PagerUnavailable\n",
            "        if self.pager is None:\n            return\n",
        ),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_page_lost_never_blocks_an_exit",
        "gateway.py",
        "an entries-off pause refuses exits too",
        (
            "        else:\n            res = self._manage(intent)\n",
            '        else:\n            res = Result("refused", sorted(self.entries_off)) if self.entries_off else self._manage(intent)\n',
        ),
    ),
    b(
        "W2",
        "unit/test_page_lost_latch.py::test_page_lost_never_blocks_an_exit",
        "gateway.py",
        "an unreadable page-lost.json breaks the poll",
        (
            "        except Exception as e:  # OSError, bad JSON",
            "        except (KeyError, TypeError, ValueError) as e:  # OSError, bad JSON",
        ),
        (
            "        except Exception:  # noqa: BLE001 — never in front of a stop",
            "        except ZeroDivisionError:  # noqa: BLE001 — never in front of a stop",
        ),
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
            "                found = self.b.get_by_client_id(leg.cid, priority=not entry)\n            except TransportError:\n                found = None",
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
        ('                c.execute("SET statement_timeout = 2000")\n', ""),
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
        "O2",
        "unit/test_event_publish.py::test_o2_an_order_event_triggers_a_publish_within_a_second",
        "jobs.py",
        "a grown journal publishes nothing",
        (
            "                if now == seen and not self._owed:\n                    continue",
            "                if True:\n                    continue",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_each_order_step_grows_the_journal_the_publisher_watches",
        "outbox/journal.py",
        "a written record does not grow the journal's length",
        ("        self.seq += 1\n        return self.seq - 1", "        return self.seq"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_burst_of_events_is_a_bounded_number_of_publishes_and_the_last_event_is_covered",
        "jobs.py",
        "no wait after a publish",
        (
            "                    stop.wait(max(self.min_interval_s, self._last_sends * self.send_spacing_s))",
            "                    pass",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_wait_after_a_publish_is_a_second_per_signed_send",
        "jobs.py",
        "the wait ignores how many sends the publish made",
        (
            "stop.wait(max(self.min_interval_s, self._last_sends * self.send_spacing_s))",
            "stop.wait(self.min_interval_s)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_publish_counts_its_sends_and_marks_events_only_when_the_api_took_them",
        "jobs.py",
        "events are marked published whatever the api answered",
        (
            "        if ans.taken:\n            gw.mark_published(events)",
            "        if True:\n            gw.mark_published(events)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock",
        "jobs.py",
        "the journal is read under the gateway lock",
        (
            "        events = gw.new_order_events(size)",
            "        with gw.lock:\n            events = gw.new_order_events(size)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock",
        "jobs.py",
        "the snapshot is sent under the gateway lock",
        (
            '        ok = bool(api.ingest("snapshot", snap)) and ok',
            '        with gw.lock:\n            ok = bool(api.ingest("snapshot", snap)) and ok',
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock",
        "jobs.py",
        "the snapshot and the health document are built without the gateway lock",
        (
            '        if not gw.lock.acquire(timeout=PUBLISH_LOCK_S):\n            if not feed.lock_busy:  # one line when it becomes busy and one when it clears, not one a beat\n                feed.lock_busy = True\n                log("publish_lock_busy")\n            return Published(0, False, False, again=True)\n        try:\n            snap, health = gw.snapshot_doc(), gw.health_doc(version)\n        finally:\n            gw.lock.release()\n',
            "        snap, health = gw.snapshot_doc(), gw.health_doc(version)\n",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_hung_api_never_delays_a_submit_or_a_poll_and_holds_one_thread",
        "jobs.py",
        "a second publish waits behind the one in flight",
        ("            got = self._busy.acquire(blocking=False)", "            got = self._busy.acquire(timeout=30)"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_hung_api_never_delays_a_submit_or_a_poll_and_holds_one_thread",
        "jobs.py",
        "the sends are made under the gateway lock",
        (
            '        ok = bool(api.ingest("snapshot", snap)) and ok',
            '        with gw.lock:\n            ok = bool(api.ingest("snapshot", snap)) and ok',
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_failed_publish_is_not_retried_in_a_loop",
        "jobs.py",
        "the journal length is never remembered",
        ("                    seen = now  # read", "                    pass  # read"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_order_step_while_the_journal_is_down_still_triggers_a_publish",
        "jobs.py",
        "the journal's backlog is not watched",
        ("lambda: (gw.j.seq, len(gw.j.backlog))", "lambda: gw.j.seq"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_publish_that_raises_never_ends_the_publisher",
        "jobs.py",
        "an error in a publish ends the thread",
        (
            "        except Exception:  # noqa: BLE001 — publishing never takes anything else down",
            "        except KeyError:",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_shutdown_ends_the_thread_and_a_publish_stuck_in_the_api_is_only_a_daemon_thread",
        "jobs.py",
        "the thread ignores the stop",
        ("        while not stop.wait(self.check_s):", "        while not time.sleep(self.check_s):"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_serve_loop_s_first_tick_starts_the_watcher_and_an_event_is_published_with_no_further_tick",
        "jobs.py",
        "the tick does not start the watching thread",
        ("            self.start(stop)\n", "            pass\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_serve_loop_s_first_tick_starts_the_watcher_and_an_event_is_published_with_no_further_tick",
        "jobs.py",
        "the tick makes no publish",
        (
            '        threading.Thread(target=self.publish_now, args=("tick",), name="tick-publish", daemon=True).start()',
            "        pass",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_tick_pings_only_while_the_journal_is_healthy_and_does_nothing_after_the_stop",
        "jobs.py",
        "the off-host ping goes out with the journal down",
        ("        if hc is not None and healthy:", "        if hc is not None:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_tick_pings_only_while_the_journal_is_healthy_and_does_nothing_after_the_stop",
        "jobs.py",
        "a tick after the stop starts threads",
        (
            "        if stop.is_set():\n            return\n        if self.thread is None",
            "        if self.thread is None",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_1200_pending_order_events_all_reach_the_api_in_one_publish_and_a_fresh_one_right_after",
        "jobs.py",
        "a full batch is not followed by the next",
        ("            while res.more and self._drain is not None:", "            while False:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches",
        "jobs.py",
        "no spacing between the batches of a drain",
        (
            "                if self._stop.wait(res.sends * self.send_spacing_s):",
            "                if self._stop.wait(0):",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches",
        "jobs.py",
        "a drain goes on after the stop",
        (
            "                        stopped = True\n                        break",
            "                        pass",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_tick_that_falls_in_a_drain_makes_the_drain_s_next_step_a_whole_publish",
        "jobs.py",
        "a tick skipped by a drain is forgotten",
        (
            "                    res = self._once(self._publish if self._take_missed() else self._drain)",
            "                    res = self._once(self._drain)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches",
        "jobs.py",
        "the stop is not known to the publisher",
        ("        self._stop = stop  # before any thread runs", "        pass  # before any thread runs"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_publish_events_says_more_only_for_a_full_batch_the_api_took",
        "jobs.py",
        "a short batch is followed by another send",
        ("            return Published(1, len(events) >= size, True)", "            return Published(1, True, True)"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_that_cannot_be_read_still_lets_the_snapshot_and_the_health_document_out",
        "jobs.py",
        "the journal is read before the snapshot and the health document are sent",
        (
            "    sends, ok = 0, True\n    try:\n",
            "    sends, ok = 0, True\n    gw.new_order_events()\n    try:\n",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_that_cannot_be_read_still_lets_the_snapshot_and_the_health_document_out",
        "jobs.py",
        "a journal that cannot be read counts as a good publish",
        (
            "        return Published(0, False, False)\n    feed.unreadable = False",
            "        return Published(0)\n    feed.unreadable = False",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_event_seen_while_a_publish_is_in_flight_is_published_when_that_one_ends",
        "jobs.py",
        "an event is marked seen though its publish did not run",
        (
            "                if self.publish_now() and not self._owed:  # an owed beat is not debounced\n                    seen = now",
            "                if self.publish_now() or True:\n                    seen = now",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count",
        "jobs.py",
        "a failing publish leaves no log line",
        ('                self._log("publish_failed")', "                pass"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count",
        "jobs.py",
        "a skipped tick is not counted",
        ("                self.skipped += 1", "                pass"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count",
        "jobs.py",
        "an ended watching thread is not started again",
        ("        if self.thread is None or not self.thread.is_alive():", "        if self.thread is None:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_error_in_the_watcher_s_own_loop_is_logged_and_the_watcher_goes_on",
        "jobs.py",
        "an error in the watching loop ends the thread",
        (
            "            except Exception as e:  # noqa: BLE001 — the watching thread goes on",
            "            except KeyError as e:  # noqa: BLE001",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_tick_that_falls_in_the_last_step_of_a_drain_gets_one_whole_publish_after_it",
        "jobs.py",
        "a tick in the last step of a drain is lost",
        ("            if self._tick_missed and not self._stop.is_set():", "            if False:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_tick_that_falls_in_the_last_step_of_a_drain_gets_one_whole_publish_after_it",
        "jobs.py",
        "the catch-up publish does not wait a second per send just made",
        ("                if done or self._stop.wait(res.sends * self.send_spacing_s):", "                if done:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_tick_at_the_very_end_of_a_flight_is_noted_before_the_release_or_runs_itself",
        "jobs.py",
        "a tick is noted without the lock the release is made under",
        (
            "        with self._flag:  # the flight is taken, or the tick is noted, in one step (see `_finish`)",
            "        if True:",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held",
        "jobs.py",
        "a 409 on order events is counted as delivered",
        (
            "        if ans.taken:\n            gw.mark_published(events)",
            "        if ans.taken or ans.status == 409:\n            gw.mark_published(events)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held",
        "jobs.py",
        "a 409 on order events is a plain failed send: no page, no narrowing",
        ("        if status in (409, 413, 422):", "        if status in (413, 422):"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held",
        "jobs.py",
        "a conflict is passed over like an invalid event",
        (
            '    if status == 422 and code == "INVALID" and feed.tries >= EVENT_SKIP_AFTER:',
            "    if feed.tries >= EVENT_SKIP_AFTER:",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged",
        "jobs.py",
        "a refused batch is not narrowed",
        ("        feed.limit = len(events) // 2\n", "        feed.limit = len(events)\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged",
        "jobs.py",
        "an invalid event is never passed over",
        ('    if status == 422 and code == "INVALID" and feed.tries >= EVENT_SKIP_AFTER:', "    if False:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged",
        "jobs.py",
        "an invalid event is passed over at its first refusal",
        (
            '    if status == 422 and code == "INVALID" and feed.tries >= EVENT_SKIP_AFTER:',
            '    if status == 422 and code == "INVALID":',
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_refusal_that_is_not_about_the_event_itself_is_never_passed_over",
        "jobs.py",
        "any 422 is passed over",
        (
            '    if status == 422 and code == "INVALID" and feed.tries >= EVENT_SKIP_AFTER:',
            "    if status == 422 and feed.tries >= EVENT_SKIP_AFTER:",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_event_ahead_of_the_api_s_clock_is_set_aside_paged_and_sent_again_until_taken",
        "jobs.py",
        "an event ahead of the api's clock is not set aside",
        ("    if len(events) == 1 and ahead and len(feed.aside) < EVENT_ASIDE_MAX:", "    if False:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_event_ahead_of_the_api_s_clock_is_set_aside_paged_and_sent_again_until_taken",
        "jobs.py",
        "an event set aside is never sent again",
        ("    late = _send_aside(gw, api, log)\n", "    late = 0\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_event_set_aside_that_is_then_refused_for_another_reason_is_held_and_paged_never_dropped",
        "jobs.py",
        "an event set aside and refused for another reason is neither paged nor logged",
        (
            '        elif ans.status == 409 or (ans.status == 422 and ans.code != "AHEAD_OF_CLOCK"):',
            "        elif False:",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_with_the_set_aside_full_an_event_ahead_of_the_clock_is_held_and_paged",
        "jobs.py",
        "the set-aside has no limit",
        (
            "    if len(events) == 1 and ahead and len(feed.aside) < EVENT_ASIDE_MAX:",
            "    if len(events) == 1 and ahead:",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_publish_that_cannot_have_the_gateway_lock_in_half_a_second_skips_the_beat",
        "jobs.py",
        "the publish waits for the gateway lock as long as it takes",
        ("        if not gw.lock.acquire(timeout=PUBLISH_LOCK_S):", "        if not gw.lock.acquire():"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_after_a_refusal_the_batch_grows_back_as_batches_are_taken",
        "jobs.py",
        "a batch taken after a refusal brings back the full size at once",
        (
            "            feed.limit = None if feed.limit is None or size * 2 >= limit else size * 2",
            "            feed.limit = None",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_api_client_reports_a_409_and_a_422_on_order_events_and_still_counts_a_409_on_a_snapshot",
        "api_client.py",
        "the client reports a 409 on order events as taken",
        (
            "        return EventsAnswer(r.status_code, code)",
            "        return EventsAnswer(200 if r.status_code == 409 else r.status_code, code)",
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_the_health_document_reads_no_lease_store",
        "gateway.py",
        "the health document reads the lease store under the lock",
        (
            '                ("lease", self.lease.held(), "LEASE_NOT_HELD"),',
            '                ("lease", self.lease.ok(), "LEASE_NOT_HELD"),',
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_the_lease_is_held_up_to_the_end_of_its_local_window_and_not_after",
        "lease/lease.py",
        "a lease is held a second past its local window",
        (
            "        return self._renewed and self.token is not None and self._mono() < self._held_until",
            "        return self._renewed and self.token is not None and self._mono() < self._held_until + 1",
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_a_lease_taken_by_another_writer_shows_not_held_once_a_store_check_or_a_poll_finds_it",
        "lease/lease.py",
        "a lease is held by the clock alone, whatever the store said",
        (
            "        return self._renewed and self.token is not None and self._mono() < self._held_until",
            "        return self._renewed and self._mono() < self._held_until",
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_the_health_document_shows_a_lease_run_out_by_its_own_clock_as_not_held",
        "lease/lease.py",
        "a lease is held while a token is, however long ago it was renewed",
        (
            "        return self._renewed and self.token is not None and self._mono() < self._held_until",
            "        return self._renewed and self.token is not None",
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_the_health_document_shows_the_lease_not_held_once_a_renewal_fails_and_held_again_after_one_is_granted",
        "lease/lease.py",
        "a lease whose renewal failed is still held in the health document",
        (
            "        return self._renewed and self.token is not None and self._mono() < self._held_until",
            "        return self.token is not None and self._mono() < self._held_until",
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_a_lease_read_on_a_new_connection_carries_the_statement_timeout",
        "lease/lease.py",
        "a new connection runs its first lease read with no statement timeout",
        (
            '                c.execute("SET statement_timeout = 2000")\n                c.execute(SCHEMA_SQL)',
            "                c.execute(SCHEMA_SQL)",
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_a_lease_read_on_a_new_connection_carries_the_statement_timeout",
        "lease/lease.py",
        "the statement timeout is set after the schema query",
        (
            '                c.execute("SET statement_timeout = 2000")\n                c.execute(SCHEMA_SQL)',
            '                c.execute(SCHEMA_SQL)\n                c.execute("SET statement_timeout = 2000")',
        ),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_a_connection_whose_setup_failed_is_not_kept",
        "lease/lease.py",
        "a connection is kept before its setup has succeeded",
        (
            "            c = self._connect()\n            try:",
            "            c = self._conn = self._connect()\n            try:",
        ),
        ("                    c.close()", "                    pass"),
    ),
    b(
        "O2",
        "unit/test_o2_lease_health.py::test_o2_a_held_page_is_only_logged_even_with_a_pager",
        "runtime.py",
        "a held page is fired",
        (
            '        self.log("page_held", code=code)',
            '        self.log("page_held", code=code)\n        if self.pager is not None:\n            fire(self.pager, self.key(code), code)',
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_feed_pages_go_out_at_four_between_the_warnings_and_every_other_page",
        "gateway.py",
        "a feed page goes out at priority 5",
        ("    return 4 if code in FEED_PAGES else 5", "    return 5"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick",
        "jobs.py",
        "an owed beat waits out the debounce before it is run again",
        ("                if self.publish_now() and not self._owed:", "                if self.publish_now():"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick",
        "jobs.py",
        "a beat skipped for a busy lock is not owed",
        ("            self._owed = res.again\n", "            self._owed = False\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick",
        "jobs.py",
        "an owed beat is not run until the journal grows",
        ("                if now == seen and not self._owed:", "                if now == seen:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_publish_reads_only_the_journal_s_new_lines_and_does_not_open_it_when_it_has_not_grown",
        "gateway.py",
        "the journal file is opened at every publish",
        ("(seq == self._tail_seq and not self.j.read_only)", "False"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_publish_reads_only_the_journal_s_new_lines_and_does_not_open_it_when_it_has_not_grown",
        "outbox/journal.py",
        "every read starts at the journal's first byte again",
        (
            "            fh.seek(self.offset)\n            data = fh.read(self.cap)\n        recs, used, prev = chained(data, self.prev)",
            "            data = fh.read()\n        recs, used, prev = chained(data, ledger.GENESIS)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_drain_in_many_batches_reads_the_journal_once",
        "gateway.py",
        "each batch of a drain reads the journal file",
        ("(seq == self._tail_seq and not self.j.read_only)", "False"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_after_a_restart_the_journal_is_read_in_parts_no_longer_than_the_cap",
        "gateway.py",
        "the first read after a restart goes on to the end of the file",
        ("            while len(self._events) < limit:", "            while True:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_after_a_restart_the_journal_is_read_in_parts_no_longer_than_the_cap",
        "outbox/journal.py",
        "a read has no cap",
        ("            data = fh.read(self.cap)", "            data = fh.read()"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_order_events_that_share_one_seq_in_the_journal_are_each_sent_and_none_is_passed_by_the_mark",
        "gateway.py",
        "an event is marked published by its seq",
        ("        gone = {id(e) for e in events}", '        gone = {e["seq"] for e in events}'),
        ("if id(x[1]) not in gone", 'if x[1]["seq"] not in gone'),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_order_events_of_a_journal_outage_reach_the_api_each_under_its_own_key",
        "outbox/journal.py",
        "a backlogged order event is written with the seq it was built with",
        ('                    doc = {**doc, "seq": self.seq}', "                    pass"),
    ),
    b(
        "O2",
        "unit/test_mutants_outbox_journal.py::test_try_recover_gives_each_backlogged_order_event_the_seq_of_the_line_it_is_written_as",
        "outbox/journal.py",
        "a backlogged order event is written with the seq it was built with",
        ('                    doc = {**doc, "seq": self.seq}', "                    pass"),
    ),
    b(
        "O2",
        "unit/test_mutants_outbox_journal.py::test_try_recover_gives_each_backlogged_order_event_the_seq_of_the_line_it_is_written_as",
        "outbox/journal.py",
        "every backlogged record is given a seq",
        (
            '                if doc.get("schema") == "quantdesk/order_event@1":\n                    # built',
            "                if True:\n                    # built",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_whose_new_part_breaks_the_chain_stops_the_feed_and_not_the_heartbeat",
        "outbox/journal.py",
        "the chain of the new lines is not checked",
        (
            "        if not isinstance(rec, dict) or rec.get(ledger.CHAIN_KEY) != prev:",
            "        if not isinstance(rec, dict):",
        ),
    ),
    b(
        "O2",
        "unit/test_mutants_outbox_journal.py::test_chained_refuses_a_part_that_starts_after_another_line_or_has_a_line_cut_out",
        "outbox/journal.py",
        "the chain of the new lines is not checked",
        (
            "        if not isinstance(rec, dict) or rec.get(ledger.CHAIN_KEY) != prev:",
            "        if not isinstance(rec, dict):",
        ),
    ),
    b(
        "O2",
        "unit/test_mutants_outbox_journal.py::test_tail_refuses_a_line_longer_than_one_read_a_shorter_file_and_a_broken_chain_and_keeps_its_place",
        "outbox/journal.py",
        "a journal shorter than what was read is read on",
        ("            if os.fstat(fh.fileno()).st_size < self.offset:", "            if False:"),
    ),
    b(
        "O2",
        "unit/test_mutants_outbox_journal.py::test_tail_reads_under_the_ledger_s_shared_lock",
        "outbox/journal.py",
        "the journal is read without the ledger's lock",
        ("            fcntl.flock(fh, fcntl.LOCK_SH)\n", "            pass\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_event_set_aside_and_refused_goes_behind_the_others_set_aside",
        "jobs.py",
        "an event set aside and refused keeps the others waiting behind it",
        ("            feed.aside.append(feed.aside.pop(0))\n", "            pass\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_event_set_aside_that_is_then_refused_for_another_reason_is_held_and_paged_never_dropped",
        "jobs.py",
        "an event set aside and refused for another reason is dropped",
        ("            feed.aside.append(feed.aside.pop(0))\n", "            feed.aside.pop(0)\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_when_the_api_calls_every_order_event_invalid_none_is_passed_over",
        "jobs.py",
        "an invalid event is passed over though the api did not take the one after it",
        (
            "    if not taken:\n        return Published(2, False, False)",
            "    if False:\n        return Published(2, False, False)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_invalid_order_event_with_none_after_it_is_held_until_a_later_one_is_taken",
        "jobs.py",
        "an invalid event with none after it is passed over",
        (
            "    if len(two) < 2 or two[0] is not ev:\n        return Published(1, False, False)",
            "    if len(two) < 2 or two[0] is not ev:\n        two = [ev, ev]\n    if False:\n        return Published(1, False, False)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_batch_the_api_calls_too_large_is_halved_without_a_page",
        "jobs.py",
        "a 413 on order events is a plain failed send: the batch is not made smaller",
        ("        if status in (409, 413, 422):", "        if status in (409, 422):"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_batch_the_api_calls_too_large_is_halved_without_a_page",
        "jobs.py",
        "a batch too large is paged at once",
        ("        if not ahead and status != 413:", "        if not ahead:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_an_api_that_refuses_the_key_is_paged_at_once",
        "jobs.py",
        "a 401 and a 403 are paged only after the hold time",
        ("    if status in NO_ACCESS or waited >= EVENT_HOLD_PAGE_S:", "    if waited >= EVENT_HOLD_PAGE_S:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_order_events_held_for_ten_minutes_are_paged",
        "jobs.py",
        "a 503, which an api that is restarting answers for a moment, is paged at once",
        ("NO_ACCESS: Final = frozenset({401, 403})", "NO_ACCESS: Final = frozenset({401, 403, 503})"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes",
        "jobs.py",
        "a journal the feed cannot read is not paged, and its wait never starts",
        ("        with contextlib.suppress(Exception):\n            _unreadable(gw, log)\n", ""),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes",
        "jobs.py",
        "a journal the feed cannot read is paged, and the wait of its events is not counted",
        (
            '        log("order_events_journal_unreadable")\n    _not_taken(gw, None, log)',
            '        log("order_events_journal_unreadable")',
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes",
        "jobs.py",
        "a journal the feed cannot read is logged at every publish",
        (
            '    if first:\n        log("order_events_journal_unreadable")',
            '    if True:\n        log("order_events_journal_unreadable")',
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes",
        "gateway.py",
        "the page for a journal the feed cannot read goes out at the priority that can turn entries off",
        ('        "ORDER_EVENTS_JOURNAL_UNREADABLE",\n', ""),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_first_read_of_the_journal_s_length_that_fails_does_not_end_the_watcher",
        "jobs.py",
        "the watcher's first read is made outside any try: a raise there ends the watching thread",
        (
            "        try:\n            seen = self._seq()  # where",
            "        if True:\n            seen = self._seq()  # where",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_first_read_of_the_journal_s_length_that_fails_does_not_end_the_watcher",
        "jobs.py",
        "after a first read that failed the first good read is taken as nothing new",
        (
            "                if now == seen and not self._owed:",
            "                seen = now if seen is None else seen\n                if now == seen and not self._owed:",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_marking_events_published_does_not_take_the_gateway_lock",
        "jobs.py",
        "the events of a batch taken are marked under the gateway lock",
        (
            "        if ans.taken:\n            gw.mark_published(events)",
            "        if ans.taken:\n            with gw.lock:\n                gw.mark_published(events)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_marking_events_published_does_not_take_the_gateway_lock",
        "jobs.py",
        "an event set aside is marked under the gateway lock",
        (
            "        gw.mark_published(events)\n        feed.aside.append(events[0])",
            "        with gw.lock:\n            gw.mark_published(events)\n        feed.aside.append(events[0])",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_marking_events_published_does_not_take_the_gateway_lock",
        "jobs.py",
        "an event passed over and the one after it are marked under the gateway lock",
        ("    gw.mark_published(two)\n", "    with gw.lock:\n        gw.mark_published(two)\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails",
        "jobs.py",
        "the wait of an unreadable journal starts only after its page was sent",
        (
            "    if feed.since is None:\n        feed.since = gw.now()  # before the page: the wait is counted even when the page cannot be sent\n    first",
            "    first",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails",
        "jobs.py",
        "a journal that turns unreadable a second time is not logged again",
        (
            "        return Published(0, False, False)\n    feed.unreadable = False\n",
            "        return Published(0, False, False)\n",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails",
        "jobs.py",
        "a journal that turns unreadable while events already wait is not logged",
        ("    first, feed.unreadable = not feed.unreadable, True", "    first, feed.unreadable = False, True"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_order_events_held_for_ten_minutes_are_paged",
        "jobs.py",
        "order events held for any length of time are not paged",
        ("    if status in NO_ACCESS or waited >= EVENT_HOLD_PAGE_S:", "    if status in NO_ACCESS:"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_order_events_held_for_ten_minutes_are_paged",
        "jobs.py",
        "the hold is counted from the first hold ever, not from the last batch taken",
        (
            "            feed.held, feed.tries, feed.since, feed.told = None, 0, None, False\n            return Published(1, len(events) >= size, True)",
            "            feed.held, feed.tries = None, 0\n            return Published(1, len(events) >= size, True)",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_busy_gateway_lock_is_logged_when_it_becomes_busy_and_when_it_clears",
        "jobs.py",
        "a busy lock is logged at every beat",
        ("            if not feed.lock_busy:  # one line", "            if True:  # one line"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_busy_gateway_lock_is_logged_when_it_becomes_busy_and_when_it_clears",
        "jobs.py",
        "the lock clearing is not logged",
        ('            log("publish_lock_free")', "            pass"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_lost_page_still_turns_entries_off_when_another_page_was_fired_after_it",
        "runtime.py",
        "the loss of a page handed to a page or a resolve is only logged",
        ("        self._lost = e\n", "        pass\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path",
        "api_client.py",
        "the signature is not over the bytes sent",
        ("content=raw, headers={**self._headers(raw),", 'content=raw, headers={**self._headers(b""),'),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path",
        "api_client.py",
        "the body is not sent in its canonical form",
        (
            "        raw = canonical_json(body).encode()\n        try:\n            return self._c.post(",
            "        import json as _j\n\n        raw = _j.dumps(body).encode()\n        try:\n            return self._c.post(",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path",
        "api_client.py",
        "a send that gets no answer raises",
        (
            '                f"/ingest/{doc}", content=raw, headers={**self._headers(raw), "Content-Type": "application/json"}\n            )\n        except httpx.HTTPError:',
            '                f"/ingest/{doc}", content=raw, headers={**self._headers(raw), "Content-Type": "application/json"}\n            )\n        except KeyError:',
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits",
        "jobs.py",
        "the publish does not carry the service's version",
        ("        lambda: publish(gw, api, version, log),", '        lambda: publish(gw, api, "", log),'),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits",
        "jobs.py",
        "the publish does not log",
        ("        lambda: publish(gw, api, version, log),", "        lambda: publish(gw, api, version),"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits",
        "jobs.py",
        "the drain does not log",
        ("        drain=lambda: publish_events(gw, api, log=log),", "        drain=lambda: publish_events(gw, api),"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits",
        "jobs.py",
        "the drain is a whole publish",
        (
            "        drain=lambda: publish_events(gw, api, log=log),",
            "        drain=lambda: publish(gw, api, version, log),",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick",
        "jobs.py",
        "a restart of the watching thread is not counted",
        ("                self.restarts += 1\n", "                pass\n"),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick",
        "jobs.py",
        "the first start of the watching thread is counted as a restart",
        (
            "            if self.thread is not None:\n                self.restarts += 1",
            "            if True:\n                self.restarts += 1",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick",
        "jobs.py",
        "a tick after the stop starts threads",
        (
            "        if stop.is_set():\n            return\n        if self.thread is None",
            "        if self.thread is None",
        ),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_pages_say_a_lapsed_end_and_a_held_page_and_send_warnings_at_three_feed_pages_at_four",
        "runtime.py",
        "the feed pages go out at the urgent priority",
        ("    if code in FEED_PAGES:\n        return feed_priority(code)\n", ""),
    ),
    b(
        "O2",
        "unit/test_event_publish.py::test_o2_pages_say_a_lapsed_end_and_a_held_page_and_send_warnings_at_three_feed_pages_at_four",
        "runtime.py",
        "a page that no longer applies is resolved as cleared",
        (
            "resolve_text(code, lapsed=True)))\n            except Exception as e:",
            "resolve_text(code)))\n            except Exception as e:",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again",
        "oms/manager.py",
        "a stop is cancelled for an exit with nothing held for what follows",
        (
            "        if not self.s.reserve(t.trade_id, need) and not (asked_before and self.s.holding(t.trade_id) >= 2):",
            "        if False:",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_close_holds_its_tail_before_the_cancel_and_gives_back_what_it_did_not_use",
        "oms/manager.py",
        "an exit's calls are not the trade's own: what it holds is never used",
        (
            "        with self.s.spending(t.trade_id, TAIL_CALLS):\n            return self._exit(",
            "        with contextlib.nullcontext():\n            return self._exit(",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_reserve_is_all_or_nothing_is_debited_at_once_and_tops_up_to_the_number_asked",
        "broker/budget.py",
        "a held call takes no room in its window",
        ("                self._w[name].held += take", "                self._w[name].held += 0"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used",
        "broker/budget.py",
        "the windows give out the room that trades hold",
        ("        return self.limit - len(self.calls) - self.held", "        return self.limit - len(self.calls)"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used",
        "broker/budget.py",
        "a held call that is used is counted nowhere",
        ("        w.held -= 1\n        w.calls.append(now)", "        w.held -= 1"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used",
        "broker/budget.py",
        "a held call that is used still takes held room",
        ("        w.held -= 1\n        w.calls.append(now)", "        w.calls.append(now)"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used",
        "broker/budget.py",
        "what is given back still takes room",
        (
            "            for name in self._holds.pop(key, ()):\n                self._w[name].held -= 1",
            "            for name in self._holds.pop(key, ()):\n                self._w[name].held -= 0",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_of_the_wrong_size_is_kept_when_its_cancel_and_the_new_stop_cannot_be_held",
        "oms/manager.py",
        "a stop of the wrong size is cancelled with nothing held for the new one",
        (
            "            if not self.s.reserve(t.trade_id, RESIZE_CALLS):\n                if self._cancel_asked(cur.id)",
            "            if False:\n                if self._cancel_asked(cur.id)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls",
        "oms/manager.py",
        "what the trade holds is given back while its stop's cancel may still land",
        ("            if not self._cancel_asked(cur.id):\n", "            if True:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost",
        "oms/manager.py",
        "what the trade holds is given back while its stop's cancel may still land",
        ("            if not self._cancel_asked(cur.id):\n", "            if True:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_what_a_trade_still_holds_goes_back_once_every_lot_is_under_a_stop_it_never_asked_to_cancel",
        "oms/manager.py",
        "what a trade holds is kept after every lot is under its stop",
        ("            if not self._cancel_asked(cur.id):\n", "            if False:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls",
        "oms/manager.py",
        "a remainder's stop being cancelled is cancelled again, or noted as deferred, at every poll",
        (
            "                if self._cancel_asked(cur.id) and self.s.holding(t.trade_id) >= RESIZE_CALLS - 1:",
            "                if False:",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_goes_on_only_while_the_trade_holds_all_that_follows_and_else_the_whole_stop_goes_back",
        "oms/manager.py",
        "a partial goes on without the calls that put every lot back under one stop",
        (
            "        if qty < t.held and not self.s.reserve(t.trade_id, TAIL_CALLS - 1 + PARTIAL_CALLS):",
            "        if qty < t.held and not partial and not self.s.reserve(t.trade_id, TAIL_CALLS - 1 + PARTIAL_CALLS):",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls",
        "oms/manager.py",
        "a partial goes on without the calls that put every lot back under one stop",
        (
            "        if qty < t.held and not self.s.reserve(t.trade_id, TAIL_CALLS - 1 + PARTIAL_CALLS):",
            "        if qty < t.held and not partial and not self.s.reserve(t.trade_id, TAIL_CALLS - 1 + PARTIAL_CALLS):",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not",
        "oms/sender.py",
        "an order just read is looked up again in the same poll",
        (
            "        elif o is not None:\n            self._open[o.id] = o",
            "        elif False:\n            self._open[o.id] = o",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-40]",
        "oms/manager.py",
        "a stop this gateway cancelled is counted as missing, and after four the position is given up",
        (
            "            and not self._cancel_asked(t.stop_broker_id)  # a stop this gateway cancelled is gone, not missing\n",
            "",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-58]",
        "oms/manager.py",
        "the read-back of a stop that still rests eats into the three calls a resize needs",
        (
            "        with self.s.spending(t.trade_id, 1 if gone else RESIZE_CALLS):",
            "        with self.s.spending(t.trade_id, 1):",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-60]",
        "oms/manager.py",
        "an exit asked again reads out of the calls held for putting every lot back under one stop",
        (
            "            if not topped and t.stop_broker_id and not self._cancel_asked(t.stop_broker_id):",
            "            if False:",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost",
        "oms/manager.py",
        "a cancel that never lands keeps the trade's held calls until the trade closes",
        (
            "        return (now - seen[1]).total_seconds() >= CANCEL_OVERDUE_S",
            "        return False",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_three_trades_whose_cancels_never_land_give_their_held_calls_back",
        "oms/manager.py",
        "three cancels that never land keep nine calls out of the windows",
        (
            "        return (now - seen[1]).total_seconds() >= CANCEL_OVERDUE_S",
            "        return False",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost",
        "oms/manager.py",
        "a cancel is taken as lost on the snapshot, with no fresh read of the stop",
        (
            "                cur = self.s.read_id(cur.id, priority=True)  # not the snapshot: the broker's answer now",
            "                pass",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost",
        "oms/manager.py",
        "a cancel is taken as lost before its time",
        (
            "        return (now - seen[1]).total_seconds() >= CANCEL_OVERDUE_S",
            "        return (now - seen[1]).total_seconds() >= CANCEL_OVERDUE_S - 2",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back",
        "oms/manager.py",
        "a cancel asked again does not start its wait again",
        (
            "        if seen is None or seen[0] != asks:",
            "        if seen is None:",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back",
        "oms/manager.py",
        "a fresh read that fails counts as the stop still resting",
        (
            "            except TransportError:\n                return\n            if cur is not None and statuses.is_resting_protection(cur):\n                # asked",
            "            except TransportError:\n                pass\n            if cur is not None and statuses.is_resting_protection(cur):\n                # asked",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back",
        "oms/sender.py",
        "a second ask of the same cancel is not counted",
        (
            "        self.cancel_asks[broker_id] = self.cancel_asks.get(broker_id, 0) + 1",
            "        self.cancel_asks[broker_id] = 1",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_three_partials_at_once_with_cancels_landing_forty_seconds_apart_keep_the_read_and_the_stop_held",
        "broker/budget.py",
        "a cancel asked again takes the call held for the read that learns the cancel landed",
        ('"cancel": 2, "sell": 1', '"cancel": 1, "sell": 1'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_only_the_trade_s_own_calls_use_what_it_holds_and_each_kind_leaves_what_comes_after_it",
        "broker/budget.py",
        "a cancel leaves only the stop's call",
        ('"cancel": 2, "sell": 1', '"cancel": 1, "sell": 1'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it",
        "oms/sender.py",
        "a cancel the broker took is not remembered",
        ("        self._asked(broker_id)\n        return True", "        return True"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it",
        "oms/sender.py",
        "a cancel whose answer was lost is not remembered",
        ("            self._asked(broker_id)  # the answer was lost: the cancel may still land\n", ""),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it",
        "oms/sender.py",
        "a cancel the broker refused is remembered as asked",
        (
            "        except BrokerRejected:\n            return False  #",
            "        except BrokerRejected:\n            self.cancel_asked.add(broker_id)\n            return False  #",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again",
        "broker/budget.py",
        "a read or a cancel may take the stop's held call",
        (
            'HELD_KEEP: Final = {"protect": 2, "cancel": 2, "sell": 1, "stop": 0}',
            'HELD_KEEP: Final = {"protect": 0, "cancel": 0, "sell": 0, "stop": 0}',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_whose_sell_is_refused_ends_with_every_lot_under_a_stop",
        "oms/sender.py",
        "a cancel's confirmation is read out of the calls the trade holds",
        (
            '        with nullcontext() if budget is None else cast("AbstractContextManager[None]", budget.polling()):\n            return self._confirm(broker_id, priority)',
            "        return self._confirm(broker_id, priority)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again",
        "oms/manager.py",
        "the stop's own upkeep cannot read its stop out of a held call",
        (
            "        with self.s.spending(t.trade_id, 1 if gone else RESIZE_CALLS):",
            "        with self.s.spending(t.trade_id, 99):",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_of_the_wrong_size_is_kept_when_its_cancel_and_the_new_stop_cannot_be_held",
        "oms/manager.py",
        "a stop rested again leaves the trade's unused calls held",
        (
            "        self.s.release(t.trade_id)  # the stop rests again: what the trade still held goes back to the window\n",
            "",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first",
        "oms/manager.py",
        "a closed trade keeps the calls it held",
        (
            "    def _closed(self, t: Trade, reason: str) -> None:\n        self.s.release(t.trade_id)\n",
            "    def _closed(self, t: Trade, reason: str) -> None:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_whose_sell_is_refused_ends_with_every_lot_under_a_stop",
        "oms/manager.py",
        "a partial holds no more than a whole close",
        (
            "        need = (1 if stop_id else 0) + TAIL_CALLS + (PARTIAL_CALLS if partial else 0)",
            "        need = (1 if stop_id else 0) + TAIL_CALLS",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_entries_that_run_out_of_time_leave_the_next_exit_its_room",
        "oms/manager.py",
        "an entry's cancel at its TTL is a protective call",
        (
            "                self.s.cancel(leg.broker_id, protective=False)  # an entry's cancel and its lookups are routine",
            "                self.s.cancel(leg.broker_id)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not",
        "oms/sender.py",
        "a lookup is a protective path's own unless its caller says otherwise",
        (
            "    def read_id(self, broker_id: str, *, priority: bool = False)",
            "    def read_id(self, broker_id: str, *, priority: bool = True)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_entries_that_run_out_of_time_leave_the_next_exit_its_room",
        "broker/budget.py",
        "an entry's cancel borrows below the floor",
        (
            'keep = {"lookup": floor, "entry_cancel": floor, "priority": SEND_RESERVE}.get(pool, 0)',
            'keep = {"lookup": floor, "priority": SEND_RESERVE}.get(pool, 0)',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_an_engine_s_cancel_of_its_entry_is_routine_traffic_and_a_kill_s_is_protective",
        "gateway.py",
        "an engine's cancel of its entry is a protective call",
        (
            "        if not self.oms.s.cancel(leg.broker_id, protective=False):  # an entry's cancel is routine traffic",
            "        if not self.oms.s.cancel(leg.broker_id):",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_protect_reads_a_stop_that_left_the_open_orders_and_rests_it_again_with_the_routine_window_full",
        "oms/manager.py",
        "protect reads its stop as a routine lookup",
        (
            "                cur = self.s.view(t.stop_broker_id, priority=True)",
            "                cur = self.s.view(t.stop_broker_id)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_protect_reads_a_stop_that_left_the_open_orders_and_rests_it_again_with_the_routine_window_full",
        "oms/manager.py",
        "a sell leg that left the list is read as a routine lookup",
        (
            "                    self.s.view(leg.broker_id, priority=True)",
            "                    self.s.view(leg.broker_id)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_reserve_is_all_or_nothing_is_debited_at_once_and_tops_up_to_the_number_asked",
        "broker/budget.py",
        "a reserve that does not fit holds what does",
        (
            "            if sum(free.values()) < missing:\n                return False",
            "            if False:\n                return False",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_adapter_counts_each_call_in_its_window",
        "broker/alpaca.py",
        "a stop's send is counted as a sell's",
        (
            '    return "stop" if req.type in ("stop", "stop_limit") else "sell"',
            '    return "sell"',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_an_entry_s_cancel_is_routine_traffic_that_a_cool_down_does_not_hold_back",
        "broker/budget.py",
        "an entry's cancel uses the protective window first",
        (
            '            "entry_cancel": ("routine", "protect"),',
            '            "entry_cancel": protective,',
        ),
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
        (
            "        if n < len(collars) or t.option or halt_unknown_ok or t.sell_blocked:",
            "        if n < len(collars) or t.option or t.sell_blocked:",
        ),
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
            "        elif not 0 <= self.monotonic() - first[1] < DNE_RETRY_WINDOW_S:",
            "        elif True:",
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
        "gateway.py",
        "the shared refusal list (readiness and arming) ignores the account facts",
        ("        codes += guard.account_fact_codes(account, self.lim)  # F5", "        pass"),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_passes_with_a_live_gateway_holding_the_lease",
        "jobs.py",
        "the job compares the lease's holder with its own",
        (
            '(cur[0], cur[1]) != (last.get("holder"), last.get("token"))',
            "cur[0] != gw.lease.holder",
        ),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_passes_with_a_live_gateway_holding_the_lease",
        "gateway.py",
        "serve never journals its lease",
        (
            "        try:\n            self.j.append(rec)\n        except (JournalError, ValueError):",
            "        try:\n            pass\n        except (JournalError, ValueError):",
        ),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals",
        "gateway.py",
        "a new fencing token is not journalled",
        ("        if key == self._lease_journalled:", "        if self._lease_journalled is not None:"),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_refuses_when_the_lease_is_expired",
        "jobs.py",
        "an expired lease row counts as running",
        ("        if cur is None or last is None or not cur[2]:", "        if cur is None or last is None:"),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_refuses_when_serves_health_is_stale_or_down",
        "jobs.py",
        "serve's health is not read",
        ("        if _health(path, now=gw.now()) != HEALTH_OK:", "        if False:"),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_refuses_when_lease_token_disagrees_with_journal",
        "jobs.py",
        "only the holder is matched with the journal, not the token",
        (
            '(cur[0], cur[1]) != (last.get("holder"), last.get("token"))',
            'cur[0] != last.get("holder")',
        ),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_reports_serves_own_reconcile_and_calendar_checks",
        "jobs.py",
        "serve's own checks are not reported",
        (
            '        return [code for name, code in SERVE_CHECKS.items() if status.get(name) != "ok"]',
            "        return []",
        ),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_refuses_when_health_comes_from_a_process_without_the_lease",
        "jobs.py",
        "health from a process that does not hold the lease counts",
        ('        if (writer["holder"], writer["token"]) != (cur[0], cur[1]):', "        if False:"),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_arm_window_check_refuses_when_lease_token_disagrees_with_journal",
        "jobs.py",
        "the journal's lease record may be another account's",
        (
            '        if last.get("account_ref") != gw.account_ref or (cur[0], cur[1])',
            "        if (cur[0], cur[1])",
        ),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals",
        "jobs.py",
        "the first lease record counts, not the last",
        ("    for r in reversed(records):", "    for r in records:"),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals",
        "gateway.py",
        "a read-only process appends lease records",
        (
            "        if rec is None or self.j.read_only or not self.j.healthy",
            "        if rec is None or not self.j.healthy",
        ),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_a_lease_record_is_written_only_when_the_lease_was_just_granted",
        "gateway.py",
        "a lease record is written without a granted renewal",
        (
            "            if lease_ok:  # W1: after the protective work",
            "            if True:  # W1: after the protective work",
        ),
    ),
    b(
        "W1",
        "unit/test_arm_window_lease.py::test_a_failed_lease_record_never_runs_before_the_protective_work",
        "gateway.py",
        "the lease record is appended before the stops, kills and flattens",
        (
            "            if lease_ok:  # W1: after the protective work (a failed append disarms, as any journal failure does)\n"
            "                self._journal_lease()\n",
            "",
        ),
        (
            "            lease_ok = self.lease.acquire()\n",
            "            lease_ok = self.lease.acquire()\n            if lease_ok:\n                self._journal_lease()\n",
        ),
    ),
    b(
        "W6",
        "unit/test_arm_window_lease.py::test_one_refusal_list_for_09_20_and_arming",
        "gateway.py",
        "a latch store that cannot be listed is no latch",
        (
            '        except (OSError, ValueError):\n            codes.append("LATCHED")\n',
            "        except (OSError, ValueError):\n            pass\n",
        ),
    ),
    b(
        "W6",
        "unit/test_arm_window_lease.py::test_one_refusal_list_for_09_20_and_arming",
        "gateway.py",
        "a chain that cannot be checked is a good chain",
        ('            chain = ["unreadable"]\n', "            chain = []\n"),
    ),
    b(
        "W6",
        "unit/test_arm_window_lease.py::test_one_refusal_list_for_09_20_and_arming",
        "gateway.py",
        "arming skips the shared refusal list",
        (
            "        common = self.common_arm_codes(account, calendar_covered=self._calendar_ok())",
            "        common: list[str] = []",
        ),
    ),
    b(
        "W6",
        "unit/test_arm_window_lease.py::test_one_refusal_list_for_09_20_and_arming",
        "jobs.py",
        "the 09:20 check skips the shared refusal list",
        ("    codes = gw.common_arm_codes(acct, calendar_covered=covered)", "    codes: list[str] = []"),
    ),
    b(
        "O1",
        f"{L}::test_o1_an_option_entry_whose_stop_is_not_below_its_limit_is_refused_and_nothing_is_sent",
        "risk/guard.py",
        "an option stop at or above the entry limit passes",
        ("        if not option_stop_below_entry(ask.stop_price, ask.limit_price):", "        if False:"),
    ),
    b(
        "O1",
        "unit/test_mutants_risk_guard.py::test_o1_an_option_entry_stop_at_or_above_the_entry_limit_is_refused",
        "risk/guard.py",
        "the stop and the limit are compared as asked, not as sent",
        (
            '        return to_tick(stop, AssetClass.OPTION, "up") < to_tick(limit, AssetClass.OPTION, "down")',
            "        return stop < limit",
        ),
    ),
    b(
        "O1",
        "unit/test_mutants_risk_guard.py::test_o1_an_option_entry_with_no_stop_is_refused_with_one_code",
        "risk/guard.py",
        "an absent stop is also measured against the limit",
        ("    elif ask.option:", "    if ask.option:"),
    ),
    b(
        "O1",
        f"{L}::test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent",
        "risk/guard.py",
        "an option stop limit above its stop passes",
        (
            "        if ask.stop_limit_price is not None and not option_stop_limit_fills(ask.stop_limit_price, ask.stop_price):",
            "        if False:",
        ),
    ),
    b(
        "O1",
        f"{L}::test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent",
        "gateway.py",
        "the entry guard is never shown the stop limit",
        ("            stop_limit_price=stop_limit,\n", ""),
    ),
    b(
        "O1",
        "unit/test_mutants_risk_guard.py::test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused",
        "risk/guard.py",
        "the stop limit and the stop are compared as asked, not as sent",
        (
            '        return to_tick(stop_limit, AssetClass.OPTION, "down") <= to_tick(stop, AssetClass.OPTION, "up")',
            "        return stop_limit <= stop",
        ),
    ),
    b(
        "O1",
        "unit/test_mutants_risk_guard.py::test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused",
        "risk/guard.py",
        "a stop limit at its stop is refused",
        (
            '        return to_tick(stop_limit, AssetClass.OPTION, "down") <= to_tick(stop, AssetClass.OPTION, "up")',
            '        return to_tick(stop_limit, AssetClass.OPTION, "down") < to_tick(stop, AssetClass.OPTION, "up")',
        ),
    ),
    b(
        "O1",
        "unit/test_mutants_risk_guard.py::test_o1_a_stop_limit_is_measured_only_with_a_stop_and_only_for_an_option",
        "risk/guard.py",
        "a stock entry's stop limit is measured on the option grid",
        ("    elif ask.option:", "    elif True:"),
    ),
    b(
        "O1",
        "unit/test_mutants_pure.py::test_to_tick_refuses_a_direction_that_is_not_up_or_down",
        "broker/ticks.py",
        "an unknown direction rounds down",
        ("    if direction not in _ROUNDING:", "    if False:"),
        ("rounding=_ROUNDING[direction]", "rounding=_ROUNDING.get(direction, ROUND_FLOOR)"),
    ),
    b(
        "G-D5",
        f"{L}::test_g_d5_an_option_entry_whose_stop_is_at_or_above_the_bid_is_refused_and_nothing_is_sent",
        "risk/guard.py",
        "an option stop at or above the bid passes",
        (
            '            codes.append("ENTRY_STOP_AT_BID")  # G-D5: a stop that would trigger as soon as the entry fills',
            "            pass",
        ),
    ),
    b(
        "G-D5",
        "unit/test_mutants_risk_guard.py::test_g_d5_an_option_entry_stop_at_or_above_the_bid_is_refused",
        "risk/guard.py",
        "the stop and the bid are compared as asked, not as sent",
        (
            '        return bid > 0 and to_tick(stop, AssetClass.OPTION, "up") < bid',
            "        return bid > 0 and stop < bid",
        ),
    ),
    b(
        "G-D5",
        "unit/test_mutants_risk_guard.py::test_g_d5_a_bid_that_is_not_a_price_never_proves_the_stop_is_below_it",
        "risk/guard.py",
        "a bid of zero or less proves the stop below it",
        (
            '        return bid > 0 and to_tick(stop, AssetClass.OPTION, "up") < bid',
            '        return bid <= 0 or to_tick(stop, AssetClass.OPTION, "up") < bid',
        ),
    ),
]


# Mutation survivors (run 47608762640): every new test fails on the one-line mutant its map names, which is the
# same edit mutmut makes; each file's constant is the test module under tests/.
MT_PURE = "unit/test_mutants_pure.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_PURE}::test_the_increment_changes_exactly_at_three_dollars_for_options_and_one_dollar_for_stocks",
        "broker/ticks.py",
        "`return NICKEL if price < THREE else DIME` -> `return NICKEL if price <= THREE else DIME`",
        ("        return NICKEL if price < THREE else DIME\n", "        return NICKEL if price <= THREE else DIME\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_to_tick_refuses_anything_but_a_positive_finite_decimal_with_one_message",
        "broker/ticks.py",
        "`if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:` -> `if not isinstance(price, De...`",
        (
            "    if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:\n",
            "    if not isinstance(price, Decimal) or not price.is_finite() or price < 0:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_to_tick_never_returns_zero_and_rounds_in_the_named_direction",
        "broker/ticks.py",
        "`if q <= 0:` -> `if q < 0:`",
        ("    if q <= 0:\n", "    if q < 0:\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_on_tick_is_the_remainder_against_the_price_s_own_grid",
        "broker/ticks.py",
        "`return price % increment(price, asset_class) == 0` -> `return price % increment(price, asset_class) != 0`",
        (
            "    return price % increment(price, asset_class) == 0\n",
            "    return price % increment(price, asset_class) != 0\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_a_resting_stop_needs_a_remaining_quantity_of_at_least_one",
        "broker/statuses.py",
        '`return o.side == "sell" and o.type in ("stop", "stop_limit") and o.status in RESTING and o.remaining > 0` ...`',
        (
            '    return o.side == "sell" and o.type in ("stop", "stop_limit") and o.status in RESTING and o.remaining > 0\n',
            '    return o.side == "sell" and o.type in ("stop", "stop_limit") and o.status in RESTING and o.remaining > 1\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_expiring_today_takes_only_long_option_positions_of_today_s_expiry",
        "reconcile/expiry.py",
        "`if p.asset_class is AssetClass.OPTION and p.qty > 0 and expires_today(p.symbol):` -> `... p.qty >= 0 ...`",
        (
            "        if p.asset_class is AssetClass.OPTION and p.qty > 0 and expires_today(p.symbol):\n",
            "        if p.asset_class is AssetClass.OPTION and p.qty >= 0 and expires_today(p.symbol):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_past_compares_against_the_new_york_date_of_the_instant",
        "reconcile/expiry.py",
        "`return ny >= et(ny.date(), hhmm)` -> `return ny > et(ny.date(), hhmm)`",
        ("    return ny >= et(ny.date(), hhmm)\n", "    return ny > et(ny.date(), hhmm)\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_the_option_and_stock_limits_are_picked_by_the_option_flag",
        "risk/limits.py",
        "`return self.max_quote_age_option_s if option else self.max_quote_age_stock_s` -> `return self.max_quote_ag...`",
        (
            "        return self.max_quote_age_option_s if option else self.max_quote_age_stock_s\n",
            "        return self.max_quote_age_option_s if (option) and False else self.max_quote_age_stock_s\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_a_missing_or_negative_margin_field_is_unreadable_not_a_deficit",
        "risk/margin.py",
        "`if mm is None or last is None or mm < 0 or last < 0 or bp < 0:` -> `if mm is None or last is None or mm < ...`",
        (
            "    if mm is None or last is None or mm < 0 or last < 0 or bp < 0:\n",
            "    if mm is None or last is None or mm < 0 or last < 0 and bp < 0:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_a_negative_field_on_the_other_asset_class_s_buying_power_is_not_read",
        "risk/margin.py",
        "`bp = acct.options_buying_power if option else acct.buying_power` -> `bp = acct.options_buying_power if (op...`",
        (
            "    bp = acct.options_buying_power if option else acct.buying_power\n",
            "    bp = acct.options_buying_power if (option) or True else acct.buying_power\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_zero_buying_power_is_readable_and_a_deficit_once_there_is_a_cost",
        "risk/margin.py",
        "`if mm is None or last is None or mm < 0 or last < 0 or bp < 0:` -> `if mm is None or last is None or mm < ...`",
        (
            "    if mm is None or last is None or mm < 0 or last < 0 or bp < 0:\n",
            "    if mm is None or last is None or mm < 0 or last < 0 or bp < 1:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_the_margin_deficit_boundaries",
        "risk/margin.py",
        "`if excess < 0 or acct.equity < last or excess - added < 0 or cost + reserved_cost > bp:` -> `if excess <= ...`",
        (
            "    if excess < 0 or acct.equity < last or excess - added < 0 or cost + reserved_cost > bp:\n",
            "    if excess <= 0 or acct.equity < last or excess - added < 0 or cost + reserved_cost > bp:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_loss_per_unit",
        "risk/sizing.py",
        "`return s.price * s.multiplier` -> `return s.price / s.multiplier`",
        ("        return s.price * s.multiplier\n", "        return s.price / s.multiplier\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_the_refusals_name_their_reason_with_a_zero_size",
        "risk/sizing.py",
        "`if unit <= 0 or s.asked <= 0:` -> `if unit < 0 or s.asked <= 0:`",
        ("    if unit <= 0 or s.asked <= 0:\n", "    if unit < 0 or s.asked <= 0:\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_the_smallest_cap_binds_and_is_named",
        "risk/sizing.py",
        '`"gross": _floor(s.gross_left / unit),` -> `"gross": _floor(s.gross_left * unit),`',
        ('        "gross": _floor(s.gross_left / unit),\n', '        "gross": _floor(s.gross_left * unit),\n'),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_a_stock_stop_rests_gtc_and_an_option_stop_rests_for_the_day",
        "protect/orders.py",
        '`cid, symbol, "sell", qty, "stop", "gtc" if ac is AssetClass.STOCK else "day", ac, stop_price=st` -> `cid, ...`',
        (
            '            cid, symbol, "sell", qty, "stop", "gtc" if ac is AssetClass.STOCK else "day", ac, stop_price=st\n',
            '            cid, symbol, "sell", qty, "stop", "gtc" if ac is not AssetClass.STOCK else "day", ac, stop_price=st\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_the_collared_sell_price",
        "protect/orders.py",
        "`if not q.bid.is_finite() or q.bid <= 0:` -> `if not q.bid.is_finite() or q.bid <= 1:`",
        ("    if not q.bid.is_finite() or q.bid <= 0:\n", "    if not q.bid.is_finite() or q.bid <= 1:\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_sell_requests_are_day_orders_on_the_asset_s_grid",
        "protect/orders.py",
        '`return OrderRequest(cid, symbol, "sell", qty, "market", "day", ac)` -> `return OrderRequest(cid, symbol, "...`',
        (
            '        return OrderRequest(cid, symbol, "sell", qty, "market", "day", ac)\n',
            '        return OrderRequest(cid, symbol, "sell", qty, "market", "XXdayXX", ac)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_a_limit_entry_is_an_oto_buy_with_the_stop_leg_rounded_in_the_safe_directions",
        "protect/stocks.py",
        '`to_tick(stop, AssetClass.STOCK, "up"),` -> `to_tick(stop, AssetClass.STOCK, "XXupXX"),`',
        (
            '            to_tick(stop, AssetClass.STOCK, "up"),\n',
            '            to_tick(stop, AssetClass.STOCK, "XXupXX"),\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_a_stop_limit_entry_carries_its_trigger_and_a_limit_entry_never_does",
        "protect/stocks.py",
        '`stop_price=to_tick(trigger, AssetClass.STOCK, "down") if t == "stop_limit" and trigger is not None else No...`',
        (
            '        stop_price=to_tick(trigger, AssetClass.STOCK, "down") if t == "stop_limit" and trigger is not None else None,\n',
            '        stop_price=to_tick(trigger, AssetClass.STOCK, "down") if t == "stop_limit" or trigger is not None else None,\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_only_an_exact_gtc_is_gtc",
        "protect/stocks.py",
        '`return "gtc" if x == "gtc" else "day"` -> `return "gtc" if x != "gtc" else "day"`',
        ('    return "gtc" if x == "gtc" else "day"\n', '    return "gtc" if x != "gtc" else "day"\n'),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_the_stop_leg_is_found_by_role_or_by_a_sell_stop",
        "protect/stocks.py",
        '`if leg.group_role == "stop_loss" or (leg.side == "sell" and leg.type in ("stop", "stop_limit")):` -> `if l...`',
        (
            '        if leg.group_role == "stop_loss" or (leg.side == "sell" and leg.type in ("stop", "stop_limit")):\n',
            '        if leg.group_role == "stop_loss" and (leg.side == "sell" and leg.type in ("stop", "stop_limit")):\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_an_illegal_transition_names_both_states",
        "outbox/machine.py",
        '`raise IllegalTransition(f"{cur} -> {nxt}")` -> `raise IllegalTransition(None)`',
        ('        raise IllegalTransition(f"{cur} -> {nxt}")\n', "        raise IllegalTransition(None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_from_broker_maps_each_status_word_exactly",
        "outbox/machine.py",
        '`if o.filled_qty > 0 or st == "partially_filled":` -> `if o.filled_qty > 0 and st == "partially_filled":`',
        (
            '    if o.filled_qty > 0 or st == "partially_filled":\n',
            '    if o.filled_qty > 0 and st == "partially_filled":\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_book_sell_books_only_a_growing_cumulative_fill_with_a_price_and_an_id",
        "oms/trades.py",
        "`return filled_qty - before` -> `return filled_qty + before`",
        ("        return filled_qty - before\n", "        return filled_qty + before\n"),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_realised_is_exit_value_less_entry_cost_times_the_multiplier",
        "oms/trades.py",
        "`return (self.exit_value - self.avg_entry * self.sold_qty) * self.multiplier` -> `return (self.exit_value +...`",
        (
            "        return (self.exit_value - self.avg_entry * self.sold_qty) * self.multiplier\n",
            "        return (self.exit_value + self.avg_entry * self.sold_qty) * self.multiplier\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_PURE}::test_a_trade_file_is_sorted_one_space_json_with_exactly_the_record_s_fields",
        "oms/trades.py",
        "`fh.write(json.dumps(_encode(t), indent=1, sort_keys=True))` -> `fh.write(json.dumps(_encode(t), indent=2, ...`",
        (
            "            fh.write(json.dumps(_encode(t), indent=1, sort_keys=True))\n",
            "            fh.write(json.dumps(_encode(t), indent=2, sort_keys=True))\n",
        ),
    ),
]
MT_RECONCILE_KILL = "unit/test_mutants_reconcile_kill.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_a_lookup_that_finds_the_order_journals_it_as_found_by_lookup",
        "outbox/resolver.py",
        '`self.ob.evidence(leg.cid, o, "LOOKUP")` -> `self.ob.evidence(leg.cid, o, "XXLOOKUPXX")`',
        (
            '            self.ob.evidence(leg.cid, o, "LOOKUP")\n',
            '            self.ob.evidence(leg.cid, o, "XXLOOKUPXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_each_404_counts_one_lookup_and_absent_needs_the_window_and_exactly_three",
        "outbox/resolver.py",
        "`if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= window and leg.lookups >= MIN_LOOKUPS:` ...`",
        (
            "        if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= window and leg.lookups >= MIN_LOOKUPS:\n",
            "        if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= window and leg.lookups > MIN_LOOKUPS:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_the_window_runs_from_pending_not_from_the_send",
        "outbox/resolver.py",
        "`since = leg.pending_since or leg.sent_at` -> `since = leg.pending_since and leg.sent_at`",
        ("        since = leg.pending_since or leg.sent_at\n", "        since = leg.pending_since and leg.sent_at\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_a_history_search_that_fails_does_not_stop_the_absent_decision",
        "outbox/resolver.py",
        "`return False` -> `return True`",
        (
            "        except TransportError:\n            return False\n",
            "        except TransportError:\n            return True\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_the_history_search_takes_only_our_id_with_our_terms",
        "outbox/resolver.py",
        "`if o.client_order_id == leg.cid and leg.request.same_terms(o):` -> `if o.client_order_id == leg.cid or leg...`",
        (
            "            if o.client_order_id == leg.cid and leg.request.same_terms(o):\n",
            "            if o.client_order_id == leg.cid or leg.request.same_terms(o):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_due_at_exactly_the_next_time_and_the_minute_s_budget_drops_entries_a_minute_old",
        "outbox/resolver.py",
        "`if nxt is not None and now < nxt:` -> `if nxt is not None and now <= nxt:`",
        ("        if nxt is not None and now < nxt:\n", "        if nxt is not None and now <= nxt:\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_the_back_off_doubles_per_lookup_capped_at_a_minute_and_absent_legs_wait_a_minute",
        "outbox/resolver.py",
        "`step = 60.0 if leg.state is S.ABSENT else min(2.0 ** max(tries, 1), 60.0)` -> `step = 61.0 if leg.st...`",
        (
            "        step = 60.0 if leg.state is S.ABSENT else min(2.0 ** max(tries, 1), 60.0)\n",
            "        step = 61.0 if leg.state is S.ABSENT else min(2.0 ** max(tries, 1), 60.0)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_the_sweep_takes_unresolved_legs_and_absent_legs_inside_eight_hours_only",
        "outbox/resolver.py",
        "`if (leg.unresolved or (leg.state is S.ABSENT and now - leg.sent_at < LATE_WATCH)) and self.due(leg):` -> `...`",
        (
            "            if (leg.unresolved or (leg.state is S.ABSENT and now - leg.sent_at < LATE_WATCH)) and self.due(leg):\n",
            "            if (leg.unresolved or (leg.state is S.ABSENT and now - leg.sent_at <= LATE_WATCH)) and self.due(leg):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_journal_fills_sums_the_day_s_legs_and_trade_sells_per_broker_id",
        "reconcile/eod.py",
        '`if leg.broker_id and leg.filled_qty and f"-{day}-" in leg.intent_id:` -> `if leg.broker_id and leg.filled_...`',
        (
            '        if leg.broker_id and leg.filled_qty and f"-{day}-" in leg.intent_id:\n',
            '        if leg.broker_id and leg.filled_qty and f"-{day}-" not in leg.intent_id:\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_compare_sums_the_broker_s_fills_per_order_and_lists_every_difference_either_way",
        "reconcile/eod.py",
        "`got[f.order_id] += f.qty` -> `got[f.order_id] = f.qty`",
        ("        got[f.order_id] += f.qty\n", "        got[f.order_id] = f.qty\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_the_reconcile_block_file_names_the_date_the_count_and_the_code",
        "reconcile/eod.py",
        '`json.dumps({"date": res.date.isoformat(), "mismatches": len(res.mismatches), "code": "RECONCILE_MISMATCH"}...`',
        (
            '        json.dumps({"date": res.date.isoformat(), "mismatches": len(res.mismatches), "code": "RECONCILE_MISMATCH"}),\n',
            '        json.dumps({"date": res.date.isoformat(), "mismatches": len(res.mismatches), "code": "XXRECONCILE_MISMATCHXX"}),\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_from_events_sums_optrd_shares_per_symbol_and_skips_what_it_cannot_read",
        "reconcile/deliveries.py",
        "`if sym and q:` -> `if sym or q:`",
        ("        if sym and q:\n", "        if sym or q:\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_kinds_needs_both_an_exercise_or_assignment_row_and_an_occ_symbol",
        "reconcile/deliveries.py",
        "`if kind is not None and m is not None:` -> `if kind is not None or m is not None:`",
        ("        if kind is not None and m is not None:\n", "        if kind is not None or m is not None:\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_a_deliveries_file_that_is_not_an_object_reads_as_empty",
        "reconcile/deliveries.py",
        "`return {str(k): dict(v) for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}` -> `...`",
        (
            "    return {str(k): dict(v) for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}\n",
            "    return {str(k): dict(v) for k, v in d.items() if isinstance(v, dict)} if (isinstance(d, dict)) or True else {}\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_by_symbol_sums_the_open_deliveries_of_a_symbol",
        "reconcile/deliveries.py",
        '`out[str(v["symbol"])] = out.get(str(v["symbol"]), 0) + int(v["qty"])` -> `out[str(v["symbol"])] = out.get(...`',
        (
            '        out[str(v["symbol"])] = out.get(str(v["symbol"]), 0) + int(v["qty"])\n',
            '        out[str(v["symbol"])] = out.get(str(v["symbol"]), 0) - int(v["qty"])\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_prune_drops_closed_deliveries_only_once_they_are_older_than_thirty_days",
        "reconcile/deliveries.py",
        '`if v.get("closed") and (today - dt.date.fromisoformat(str(v["date"]))).days > KEEP_CLOSED_DAYS` -> `if v.g...`',
        (
            '        if v.get("closed") and (today - dt.date.fromisoformat(str(v["date"]))).days > KEEP_CLOSED_DAYS\n',
            '        if v.get("closed") and (today - dt.date.fromisoformat(str(v["date"]))).days >= KEEP_CLOSED_DAYS\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_public_keeps_only_the_two_known_kinds_and_the_last_64_entries",
        "reconcile/deliveries.py",
        "`return out[-64:]` -> `return out[-65:]`",
        ("    return out[-64:]\n", "    return out[-65:]\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_record_numbers_the_day_s_deliveries_in_order_skipping_what_is_already_recorded",
        "reconcile/deliveries.py",
        "`n += 1` -> `n += 2`",
        ("        n += 1\n", "        n += 2\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_save_writes_sorted_json",
        "reconcile/deliveries.py",
        "`durable_write(data_dir / FILE, json.dumps(known, sort_keys=True))` -> `durable_write(data_dir / FILE, json...`",
        (
            "    durable_write(data_dir / FILE, json.dumps(known, sort_keys=True))\n",
            "    durable_write(data_dir / FILE, json.dumps(known, sort_keys=False))\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_a_heartbeat_is_fresh_up_to_and_including_its_maximum_age",
        "kill/controller.py",
        "`return t is not None and self.monotonic() - t <= self.max_age_s` -> `return t is not None and self.monoton...`",
        (
            "        return t is not None and self.monotonic() - t <= self.max_age_s\n",
            "        return t is not None and self.monotonic() - t < self.max_age_s\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_the_reading_floors_at_no_entries_from_the_gateway_on_a_lost_heartbeat_or_a_halt",
        "kill/controller.py",
        '`return KillReading(floor, r.source if r.state is not None else "gateway", r.unreadable)` -> `return KillRe...`',
        (
            '            return KillReading(floor, r.source if r.state is not None else "gateway", r.unreadable)\n',
            '            return KillReading(floor, r.source if r.state is not None else "XXgatewayXX", r.unreadable)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_cancel_counts_the_engine_s_working_orders_of_the_kinds_asked_for",
        "kill/controller.py",
        "`n += 1` -> `n += 2`",
        ("                n += 1\n", "                n += 2\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_state_one_cancels_the_engine_s_entries_through_the_open_orders_or_the_trade_s_own_leg",
        "kill/controller.py",
        '`if t.state == "entering" and t.filled_qty == 0:` -> `if t.state == "entering" and t.filled_qty != 0:`',
        (
            '                    if t.state == "entering" and t.filled_qty == 0:\n',
            '                    if t.state == "entering" and t.filled_qty != 0:\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_a_trade_whose_entry_leg_is_gone_from_the_outbox_is_skipped_not_an_error",
        "kill/controller.py",
        "`if leg is not None and leg.broker_id and not leg.terminal:` -> `if leg is not None or leg.broker_id and no...`",
        (
            "                        if leg is not None and leg.broker_id and not leg.terminal:\n",
            "                        if leg is not None or leg.broker_id and not leg.terminal:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_an_unreadable_kill_file_pages_once_per_engine_and_every_engine_is_still_read",
        "kill/controller.py",
        '`self.page("KILL_FILE_UNREADABLE")` -> `self.page("XXKILL_FILE_UNREADABLEXX")`',
        (
            '                self.page("KILL_FILE_UNREADABLE")\n',
            '                self.page("XXKILL_FILE_UNREADABLEXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_state_two_cancels_the_engine_s_working_exits_and_state_one_does_not",
        "kill/controller.py",
        "`if r.state >= KillState.CANCEL_ALL:` -> `if r.state > KillState.CANCEL_ALL:`",
        ("            if r.state >= KillState.CANCEL_ALL:\n", "            if r.state > KillState.CANCEL_ALL:\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_state_three_flattens_every_trade_of_the_engine_with_the_kill_reason",
        "kill/controller.py",
        '`self.oms.flatten_isolated(t, "KILL_3", positions, open_orders)` -> `self.oms.flatten_isolated(t, "XXKILL_3...`',
        (
            '                    self.oms.flatten_isolated(t, "KILL_3", positions, open_orders)\n',
            '                    self.oms.flatten_isolated(t, "XXKILL_3XX", positions, open_orders)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_an_engine_without_a_kill_state_does_not_stop_the_other_engines_from_being_read",
        "kill/controller.py",
        "`continue` -> `break`",
        (
            "            if r.state is None:\n                continue\n",
            "            if r.state is None:\n                break\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_KILL}::test_a_state_three_sell_that_never_fills_is_cancelled_and_the_stop_goes_back_without_a_page",
        "kill/controller.py",
        '`self.oms.flatten_isolated(t, "KILL_3", positions, open_orders)` -> `self.oms.flatten_isolated(t, "KILL_3",...`',
        (
            '                    self.oms.flatten_isolated(t, "KILL_3", positions, open_orders)\n',
            '                    self.oms.flatten_isolated(t, "KILL_3", None, open_orders)\n',
        ),
    ),
]
MT_RISK_GUARD = "unit/test_mutants_risk_guard.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_RISK_GUARD}::test_quote_codes_at_each_boundary",
        "risk/guard.py",
        "`if age < -lim.future_tolerance_s:` -> `if age <= -lim.future_tolerance_s:`",
        ("    if age < -lim.future_tolerance_s:\n", "    if age <= -lim.future_tolerance_s:\n"),
    ),
    b(
        "Mutation",
        f"{MT_RISK_GUARD}::test_each_entry_check_alone_gives_its_exact_code",
        "risk/guard.py",
        '`codes += [f"DISARMED_{c}"[:32] for c in ctx.disarmed_codes]` -> `codes += [f"DISARMED_{c}"[:33] for c in c...`',
        (
            '    codes += [f"DISARMED_{c}"[:32] for c in ctx.disarmed_codes]\n',
            '    codes += [f"DISARMED_{c}"[:33] for c in ctx.disarmed_codes]\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RISK_GUARD}::test_an_option_on_its_expiry_day_opens_nothing_from_90_minutes_before_the_close",
        "risk/guard.py",
        "`if ask.option and ctx.expiry_day and s is not None and ctx.now >= s.close - lim.option_no_open_before_clos...`",
        (
            "    if ask.option and ctx.expiry_day and s is not None and ctx.now >= s.close - lim.option_no_open_before_close:\n",
            "    if ask.option and ctx.expiry_day and s is not None and ctx.now > s.close - lim.option_no_open_before_close:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RISK_GUARD}::test_no_size_is_reported_when_the_session_is_not_armed",
        "risk/guard.py",
        '`sz: Size \\| None = None` -> `sz: Size \\| None = ""`',
        ("    sz: Size | None = None\n", '    sz: Size | None = ""\n'),
    ),
    b(
        "Mutation",
        f"{MT_RISK_GUARD}::test_sizing_concentration_and_margin_inputs",
        "risk/guard.py",
        "`conc_left = arm.max_gross_usd * lim.concentration_fraction - ctx.symbol_usd` -> `conc_left = arm.max_gross...`",
        (
            "        conc_left = arm.max_gross_usd * lim.concentration_fraction - ctx.symbol_usd\n",
            "        conc_left = arm.max_gross_usd * lim.concentration_fraction + ctx.symbol_usd\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RISK_GUARD}::test_exit_codes_for_every_position_sign",
        "risk/guard.py",
        "`if position_qty > 0:` -> `if position_qty >= 0:`",
        ("    if position_qty > 0:\n", "    if position_qty >= 0:\n"),
    ),
]
MT_RISK_LATCHES = "unit/test_mutants_risk_latches.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_a_tripped_latch_is_one_exact_json_file_in_a_new_nested_folder",
        "risk/latches.py",
        "`path.parent.mkdir(parents=True, exist_ok=True)` -> `path.parent.mkdir(parents=False, exist_ok=True)`",
        (
            "    path.parent.mkdir(parents=True, exist_ok=True)\n",
            "    path.parent.mkdir(parents=False, exist_ok=True)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_key_live_compares_a_week_latch_to_the_iso_week_and_any_other_to_the_date",
        "risk/latches.py",
        "`return key == week_key(day)` -> `return key != week_key(day)`",
        ("            return key == week_key(day)\n", "            return key != week_key(day)\n"),
    ),
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_active_lists_the_latches_in_force_today",
        "risk/latches.py",
        '`names = [*KINDS, *STANDING, *([f"engine:{engine}"] if engine else [])]` -> `... if (engine) and False ...`',
        (
            '        names = [*KINDS, *STANDING, *([f"engine:{engine}"] if engine else [])]\n',
            '        names = [*KINDS, *STANDING, *([f"engine:{engine}"] if (engine) and False else [])]\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_an_unlistable_latch_folder_is_a_latch_in_force",
        "risk/latches.py",
        '`out.append("folder:unreadable")` -> `out.append("FOLDER:UNREADABLE")`',
        ('            out.append("folder:unreadable")\n', '            out.append("FOLDER:UNREADABLE")\n'),
    ),
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_closed_days_reads_every_key_and_value_as_text",
        "risk/latches.py",
        "`return {str(k): str(v) for k, v in data.items()}` -> `return {str(k): str(None) for k, v in data.items()}`",
        (
            "        return {str(k): str(v) for k, v in data.items()}\n",
            "        return {str(k): str(None) for k, v in data.items()}\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_record_day_keeps_13_days_back_drops_14_and_writes_sorted_keys",
        "risk/latches.py",
        "`keep = {k: v for k, v in days.items() if (day - dt.date.fromisoformat(k)).days < 14}` -> `keep = {k: v for...`",
        (
            "        keep = {k: v for k, v in days.items() if (day - dt.date.fromisoformat(k)).days < 14}\n",
            "        keep = {k: v for k, v in days.items() if (day - dt.date.fromisoformat(k)).days < 15}\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_week_pnl_sums_the_iso_weeks_closed_days_plus_today",
        "risk/latches.py",
        "`return past + today_pnl` -> `return past - today_pnl`",
        ("        return past + today_pnl\n", "        return past - today_pnl\n"),
    ),
    b(
        "Mutation",
        f"{MT_RISK_LATCHES}::test_check_trips_each_latch_at_its_exact_edge",
        "risk/latches.py",
        "`if today <= -per_day:` -> `if today < -per_day:`",
        ("        if today <= -per_day:\n", "        if today < -per_day:\n"),
    ),
]
MT_OUTBOX_STORE = "unit/test_mutants_outbox_store.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_a_request_round_trips_through_its_json_exactly",
        "outbox/store.py",
        '`stop_loss = StopLoss(sp, dec(sl["limit_price"]))` -> `stop_loss = None`',
        ('        stop_loss = StopLoss(sp, dec(sl["limit_price"]))\n', "        stop_loss = None\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_cid_parts_gives_the_intent_and_the_leg_kind",
        "outbox/store.py",
        "`return m.group(1), LEG_KINDS[m.group(2)]` -> `return m.group(2), LEG_KINDS[m.group(2)]`",
        ("    return m.group(1), LEG_KINDS[m.group(2)]\n", "    return m.group(2), LEG_KINDS[m.group(2)]\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_cid_parts_refuses_anything_that_is_not_a_quantdesk_id",
        "outbox/store.py",
        '`raise ValueError("not a QuantDesk client order id")` -> `raise ValueError("not a quantdesk client order id")`',
        (
            '        raise ValueError("not a QuantDesk client order id")\n',
            '        raise ValueError("not a quantdesk client order id")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_sent_writes_the_request_and_refuses_a_second_send_of_the_same_id",
        "outbox/store.py",
        '`raise ValueError("a client order id is sent once")` -> `raise ValueError("XXa client order id is sent once...`',
        (
            '            raise ValueError("a client order id is sent once")\n',
            '            raise ValueError("XXa client order id is sent onceXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_a_send_the_journal_cannot_record_is_dropped_only_when_it_must_be_journalled",
        "outbox/store.py",
        '`self._write(leg, "sent", must=True, raw=request_json(kind, req, requested_by))` -> `self._write(leg, "sent...`',
        (
            '            self._write(leg, "sent", must=True, raw=request_json(kind, req, requested_by))\n',
            '            self._write(leg, "sent", must=False, raw=request_json(kind, req, requested_by))\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_each_outbox_step_writes_its_exact_record",
        "outbox/store.py",
        '`self._write(leg, "pending_unresolved", reason_code="NOT_FOUND_AFTER_TIMEOUT")` -> `self._write(leg, "pendi...`',
        (
            '            self._write(leg, "pending_unresolved", reason_code="NOT_FOUND_AFTER_TIMEOUT")\n',
            '            self._write(leg, "pending_unresolved", reason_code="XXNOT_FOUND_AFTER_TIMEOUTXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_evidence_books_partial_fills_then_the_fill_with_the_last_known_price",
        "outbox/store.py",
        "`self._write(leg, ev, order=o, avg_price=float(leg.avg_price), qty_filled=leg.filled_qty, raw=wire)` -> `self._write(...`",
        (
            "            self._write(leg, ev, order=o, avg_price=float(leg.avg_price), qty_filled=leg.filled_qty, raw=wire)\n",
            "            self._write(leg, ev, order=o, avg_price=None, qty_filled=leg.filled_qty, raw=wire)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_evidence_calls_a_full_quantity_a_fill_even_before_the_status_says_filled",
        "outbox/store.py",
        '`ev = "fill" if leg.state is S.FILLED or leg.filled_qty >= leg.request.qty else "partial_fill"` -> `ev = "f...`',
        (
            '            ev = "fill" if leg.state is S.FILLED or leg.filled_qty >= leg.request.qty else "partial_fill"\n',
            '            ev = "fill" if leg.state is S.FILLED or leg.filled_qty > leg.request.qty else "partial_fill"\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_evidence_journals_an_end_once",
        "outbox/store.py",
        '`self._write(leg, "rejected", order=o, reason_code="BROKER_" + leg.state.value.upper())` -> `self._write(le...`',
        (
            '            self._write(leg, "rejected", order=o, reason_code="BROKER_" + leg.state.value.upper(), raw=wire)\n',
            '            self._write(leg, "rejected", order=o, reason_code="XXBROKER_XX" + leg.state.value.upper(), raw=wire)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_evidence_journals_a_status_change_no_other_record_explains",
        "outbox/store.py",
        "`was_unresolved = leg.state in UNRESOLVED or leg.state is S.ABSENT` -> `was_unresolved = leg.state in UNRES...`",
        (
            "        was_unresolved = leg.state in UNRESOLVED or leg.state is S.ABSENT\n",
            "        was_unresolved = leg.state in UNRESOLVED or leg.state is not S.ABSENT\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_evidence_resolves_an_unknown_leg_naming_its_source",
        "outbox/store.py",
        '`self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:20])` ...`',
        (
            '            self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:20])\n',
            '            self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:21])\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_evidence_after_absent_reopens_the_leg_as_a_late_find",
        "outbox/store.py",
        '`self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:20])` ...`',
        (
            '            self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:20])\n',
            '            self._write(leg, "resolved", order=o, reason_code=("XXLATE_XX" if leg.reopened else "FOUND_") + source[:20])\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_for_intent_and_next_seq_count_only_the_intents_own_legs",
        "outbox/store.py",
        "`default=-1) + 1` -> `default=-1) + 2`",
        (
            "        return max((leg_seq(c) for c in used), default=-1) + 1\n",
            "        return max((leg_seq(c) for c in used), default=-1) + 2\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_replay_rebuilds_every_leg_from_the_journal",
        "outbox/store.py",
        '`leg.pending_since = parse_ts(r["ts"])` -> `leg.pending_since = None`',
        ('                leg.pending_since = parse_ts(r["ts"])\n', "                leg.pending_since = None\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_replayed_maps_each_record_to_its_state",
        "outbox/store.py",
        "`return merge(cur, target)` -> `return merge(cur, None)`",
        ("            return merge(cur, target)\n", "            return merge(cur, None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_STORE}::test_replayed_evidence_after_absent_reopens_the_leg",
        "outbox/store.py",
        "`if cur is S.ABSENT and target is not S.ABSENT:` -> `if cur is S.ABSENT and target is S.ABSENT:`",
        (
            "        if cur is S.ABSENT and target is not S.ABSENT:\n",
            "        if cur is S.ABSENT and target is S.ABSENT:\n",
        ),
    ),
]
MT_OUTBOX_JOURNAL = "unit/test_mutants_outbox_journal.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_create_writes_one_exact_disarm_genesis_record",
        "outbox/journal.py",
        '`"reason_code": "OWNER",` -> `"reason_code": "XXOWNERXX",`',
        ('                "reason_code": "OWNER",\n', '                "reason_code": "XXOWNERXX",\n'),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_a_journal_is_missing_only_when_its_path_holds_nothing",
        "outbox/journal.py",
        '`self.missing = self.problems == ["missing"] or not path.exists()` -> `self.missing = self.problems == ["mi...`',
        (
            '        self.missing = self.problems == ["missing"] or not path.exists()\n',
            '        self.missing = self.problems == ["missing"] and not path.exists()\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_a_broken_journal_is_read_leniently_line_by_line",
        "outbox/journal.py",
        "`for raw in lines[:-1]:  # the part after the last newline is torn (or empty)` -> `for raw in lines[:-2]:  ...`",
        (
            "        for raw in lines[:-1]:  # the part after the last newline is torn (or empty)\n",
            "        for raw in lines[:-2]:  # the part after the last newline is torn (or empty)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_a_failed_write_fails_closed_once_and_keeps_every_record_in_the_backlog",
        "outbox/journal.py",
        "`self._on_failure(why)` -> `self._on_failure(None)`",
        ("            self._on_failure(why)\n", "            self._on_failure(None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_append_refuses_an_invalid_document_with_its_contract_name",
        "outbox/journal.py",
        "`if name is None or contracts.errors(name, dict(doc)):` -> `if name is None and contracts.errors(name, dict...`",
        (
            "        if name is None or contracts.errors(name, dict(doc)):\n",
            "        if name is None and contracts.errors(name, dict(doc)):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_append_returns_the_seq_of_each_record_and_counts_one_per_record",
        "outbox/journal.py",
        "`return self.seq - 1` -> `return self.seq + 1`",
        ("        return self.seq - 1\n", "        return self.seq + 1\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_append_records_the_write_time_in_milliseconds_and_keeps_the_last_100",
        "outbox/journal.py",
        "`q = self.write_ms.setdefault(engine, collections.deque(maxlen=100))` -> `q = self.write_ms.setdefault(engi...`",
        (
            "            q = self.write_ms.setdefault(engine, collections.deque(maxlen=100))\n",
            "            q = self.write_ms.setdefault(engine, collections.deque(maxlen=101))\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_lag_ms_is_the_age_of_the_engines_oldest_waiting_record",
        "outbox/journal.py",
        "`return max((now - oldest).total_seconds() * 1000, 0.0)` -> `return max((now - oldest).total_seconds() * 10...`",
        (
            "            return max((now - oldest).total_seconds() * 1000, 0.0)\n",
            "            return max((now - oldest).total_seconds() * 1000, 1.0)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_try_recover_writes_the_backlog_in_order_and_turns_healthy",
        "outbox/journal.py",
        "`return False` -> `return True`",
        ("            return False\n", "            return True\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_try_recover_never_writes_over_a_broken_chain",
        "outbox/journal.py",
        "`return False  # a missing or broken chain is the owner's to look at, never written over` -> `return True  ...`",
        (
            "            return False  # a missing or broken chain is the owner's to look at, never written over\n",
            "            return True  # a missing or broken chain is the owner's to look at, never written over\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_p95_is_the_nearest_rank_value",
        "outbox/journal.py",
        "`return s[max(-(-len(s) * 95 // 100) - 1, 0)]` -> `return s[max(-(-len(s) * 96 // 100) - 1, 0)]`",
        ("    return s[max(-(-len(s) * 95 // 100) - 1, 0)]\n", "    return s[max(-(-len(s) * 96 // 100) - 1, 0)]\n"),
    ),
    b(
        "Mutation",
        f"{MT_OUTBOX_JOURNAL}::test_order_event_takes_broker_fields_from_the_order_and_bounds_them",
        "outbox/journal.py",
        '`"broker_status": status if status is None or len(status) <= 32 else None,` -> `"broker_status": status if ...`',
        (
            '        "broker_status": status if status is None or len(status) <= 32 else None,\n',
            '        "broker_status": status if status is None or len(status) <= 33 else None,\n',
        ),
    ),
]
MT_OMS_SENDER = "unit/test_mutants_oms_sender.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_reject_class_is_funds_only_for_a_403_on_buying_power_else_the_status_or_other",
        "oms/sender.py",
        '`if e.status == 403 and "buying power" in str(e).lower():` -> `if e.status == 403 or "buying power" in str(...`',
        (
            '    if e.status == 403 and "buying power" in str(e).lower():\n',
            '    if e.status == 403 or "buying power" in str(e).lower():\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_default_sender_polls_twenty_times_a_quarter_second_apart_with_no_deadline_and_empty_caches",
        "oms/sender.py",
        "`confirm_polls: int = 20,` -> `confirm_polls: int = 21,`",
        ("        confirm_polls: int = 20,\n", "        confirm_polls: int = 21,\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_confirm_terminal_reads_every_poll_and_sleeps_only_between_reads",
        "oms/sender.py",
        "`if i < self.confirm_polls - 1:` -> `if i <= self.confirm_polls - 1:`",
        ("            if i < self.confirm_polls - 1:\n", "            if i <= self.confirm_polls - 1:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_confirm_terminal_stops_at_the_deadline_unconfirmed_with_the_last_read",
        "oms/sender.py",
        "`break  # not confirmed in this poll: the caller treats it as unconfirmed and the next poll goes on` -> `re...`",
        (
            "                    break  # not confirmed in this poll: the caller treats it as unconfirmed and the next poll goes on\n",
            "                    return  # not confirmed in this poll: the caller treats it as unconfirmed and the next poll goes on\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_404_or_a_failed_read_is_never_a_confirmation_and_leaves_no_last_order",
        "oms/sender.py",
        '`o = None` -> `o = ""`',
        ("                o = None\n", '                o = ""\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_an_entry_is_refused_when_its_sent_record_cannot_be_journalled_but_an_exit_still_goes",
        "oms/sender.py",
        "`leg = self.ob.sent(kind, intent_id, engine, req, must_journal=entry, requested_by=requested_by)` -> `leg =...`",
        (
            "            leg = self.ob.sent(kind, intent_id, engine, req, must_journal=entry, requested_by=requested_by)\n",
            "            leg = self.ob.sent(kind, intent_id, engine, req, must_journal=None, requested_by=requested_by)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_plain_ack_with_our_terms_makes_the_leg_working_found_by_ack",
        "oms/sender.py",
        '`self.ob.evidence(leg.cid, o, "ACK")` -> `self.ob.evidence(leg.cid, o, "XXACKXX")`',
        (
            '                self.ob.evidence(leg.cid, o, "ACK")\n',
            '                self.ob.evidence(leg.cid, o, "XXACKXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_an_ack_with_other_terms_is_no_answer_the_leg_is_unknown_and_paged",
        "oms/sender.py",
        '`self.page("BROKER_ACK_TERMS_DIFFER")` -> `self.page("XXBROKER_ACK_TERMS_DIFFERXX")`',
        (
            '                self.page("BROKER_ACK_TERMS_DIFFER")\n',
            '                self.page("XXBROKER_ACK_TERMS_DIFFERXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_local_rate_limit_refuses_the_leg_with_broker_rate_limited",
        "oms/sender.py",
        '`self.ob.refused(leg, "BROKER_RATE_LIMITED")` -> `self.ob.refused(leg, "XXBROKER_RATE_LIMITEDXX")`',
        (
            '            self.ob.refused(leg, "BROKER_RATE_LIMITED")\n',
            '            self.ob.refused(leg, "XXBROKER_RATE_LIMITEDXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_4xx_on_an_order_that_was_placed_with_our_terms_is_the_duplicate_not_a_refusal",
        "oms/sender.py",
        "`found = self.b.get_by_client_id(leg.cid)` -> `found = self.b.get_by_client_id(None)`",
        (
            "                found = self.b.get_by_client_id(leg.cid, priority=not entry)\n",
            "                found = self.b.get_by_client_id(None, priority=not entry)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_an_entry_refused_with_a_4xx_and_not_found_is_resolved_by_id_and_classed",
        "oms/sender.py",
        '`leg.reason = f"BROKER_REJECTED_{e.status or 0}"` -> `leg.reason = f"BROKER_REJECTED_{e.status or 1}"`',
        (
            '                leg.reason = f"BROKER_REJECTED_{e.status or 0}"\n',
            '                leg.reason = f"BROKER_REJECTED_{e.status or 1}"\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_an_entry_refused_while_the_duplicate_lookup_fails_is_still_resolved_by_id",
        "oms/sender.py",
        '`found = None` -> `found = ""`',
        ("                found = None\n", '                found = ""\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_an_exit_refused_with_a_4xx_is_refused_with_the_status_in_its_reason",
        "oms/sender.py",
        '`self.ob.refused(leg, f"BROKER_REJECTED_{e.status or 0}")` -> `self.ob.refused(leg, f"BROKER_REJECTED_{e.st...`',
        (
            '                self.ob.refused(leg, f"BROKER_REJECTED_{e.status or 0}")\n',
            '                self.ob.refused(leg, f"BROKER_REJECTED_{e.status and 0}")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_transport_error_keeps_the_first_32_characters_of_its_text_as_the_reason",
        "oms/sender.py",
        '`leg.reason = str(e)[:32]  # "HTTP 429", "ReadTimeout", ...: why the outcome is unknown` -> `leg.reason = s...`',
        (
            '            leg.reason = str(e)[:32]  # "HTTP 429", "ReadTimeout", ...: why the outcome is unknown\n',
            '            leg.reason = str(e)[:33]  # "HTTP 429", "ReadTimeout", ...: why the outcome is unknown\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_duplicate_id_with_our_terms_is_our_order",
        "oms/sender.py",
        "`if found is not None and leg.request.same_terms(found):` -> `if found is None and leg.request.same_terms(f...`",
        (
            "            return\n        if found is not None and leg.request.same_terms(found):\n",
            "            return\n        if found is None and leg.request.same_terms(found):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_duplicate_id_with_other_terms_is_refused_and_paged",
        "oms/sender.py",
        '`self.ob.refused(leg, "DUPLICATE_TERMS_DIFFER")` -> `self.ob.refused(leg, "XXDUPLICATE_TERMS_DIFFERXX")`',
        (
            '        self.ob.refused(leg, "DUPLICATE_TERMS_DIFFER")\n',
            '        self.ob.refused(leg, "XXDUPLICATE_TERMS_DIFFERXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_duplicate_id_whose_lookup_fails_leaves_the_leg_unknown",
        "oms/sender.py",
        "`found = self.b.get_by_client_id(leg.cid)` -> `found = None`",
        (
            '        try:\n            found = self.b.get_by_client_id(leg.cid, priority=leg.kind != "entry")\n',
            "        try:\n            found = None\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_budget_room_asks_the_brokers_budget_for_protective_room",
        "oms/sender.py",
        "`return True if budget is None else bool(budget.room(n, protective=True))` -> `return True if budget is Non...`",
        (
            "        return True if budget is None else bool(budget.room(n, protective=True))\n",
            "        return True if budget is None else bool(budget.room(n, protective=False))\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_orders_last_minute_counts_sends_at_or_after_sixty_seconds_ago",
        "oms/sender.py",
        "`cut = time.monotonic() - 60` -> `cut = time.monotonic() - 61`",
        ("        cut = time.monotonic() - 60\n", "        cut = time.monotonic() - 61\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_read_applies_the_order_with_our_terms_as_poll_evidence_and_marks_a_terminal_one_gone",
        "oms/sender.py",
        '`self.ob.evidence(leg.cid, o, "POLL")` -> `self.ob.evidence(leg.cid, o, "poll")`',
        ('            self.ob.evidence(leg.cid, o, "POLL")\n', '            self.ob.evidence(leg.cid, o, "poll")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_read_of_an_order_with_other_terms_is_not_evidence",
        "oms/sender.py",
        "`if o is not None and leg.request.same_terms(o):` -> `if o is not None or leg.request.same_terms(o):`",
        (
            "        if o is not None and leg.request.same_terms(o):\n",
            "        if o is not None or leg.request.same_terms(o):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_streamed_order_is_the_view_until_terminal_then_kept_after_the_next_snapshot",
        "oms/sender.py",
        "`self._done[o.id] = o` -> `self._done[o.id] = None`",
        ("                self._done[o.id] = o\n", "                self._done[o.id] = None\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_snapshot_applies_an_order_by_its_client_id_to_a_leg_with_no_broker_id_yet",
        "oms/sender.py",
        "`if cid is None and o.client_order_id in self.ob.legs:` -> `if cid is not None and o.client_order_id in sel...`",
        (
            "        if cid is None and o.client_order_id in self.ob.legs:\n",
            "        if cid is not None and o.client_order_id in self.ob.legs:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_an_order_under_one_legs_broker_id_with_another_legs_client_id_is_not_evidence",
        "oms/sender.py",
        "`cid = self.ob.by_broker_id.get(o.id)` -> `cid = None`",
        (
            "    def _apply(self, o: BrokerOrder) -> None:\n        cid = self.ob.by_broker_id.get(o.id)\n",
            "    def _apply(self, o: BrokerOrder) -> None:\n        cid = None\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_a_streamed_terminal_order_nobody_knows_is_gone_by_its_id",
        "oms/sender.py",
        "`self.gone.add(o.id)` -> `self.gone.add(None)`",
        (
            "        if statuses.is_terminal(o.status):\n            self.gone.add(o.id)\n",
            "        if statuses.is_terminal(o.status):\n            self.gone.add(None)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_read_id_keeps_a_terminal_order_and_marks_it_and_its_terminal_legs_gone",
        "oms/sender.py",
        "`if statuses.is_terminal(leg.status):` -> `if statuses.is_terminal(None):`",
        ("                if statuses.is_terminal(leg.status):\n", "                if statuses.is_terminal(None):\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_read_id_applies_poll_evidence_to_the_leg_mapped_to_the_broker_id",
        "oms/sender.py",
        '`self.ob.evidence(cid, o, "POLL")` -> `self.ob.evidence(cid, o, "XXPOLLXX")`',
        (
            '                self.ob.evidence(cid, o, "POLL")\n',
            '                self.ob.evidence(cid, o, "XXPOLLXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_SENDER}::test_cancel_marks_the_mapped_leg_cancel_requested_and_reports_whether_the_request_went",
        "oms/sender.py",
        "`cid = self.ob.by_broker_id.get(broker_id)` -> `cid = None`",
        ("        cid = self.ob.by_broker_id.get(broker_id)\n", "        cid = None\n"),
    ),
]
MT_RECONCILE_POLL = "unit/test_mutants_reconcile_poll.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_working_orders_that_are_not_ours_are_unknown_and_our_stray_buys_are_cancelled",
        "reconcile/poll.py",
        "`if not statuses.can_fill(o.status):` -> `if not statuses.can_fill(None):`",
        ("        if not statuses.can_fill(o.status):\n", "        if not statuses.can_fill(None):\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_a_stray_buy_is_cancelled_at_the_broker",
        "reconcile/poll.py",
        '`if is_ours(o.client_order_id) and o.side == "buy":` -> `if is_ours(None) and o.side == "buy":`',
        (
            '        if is_ours(o.client_order_id) and o.side == "buy":\n',
            '        if is_ours(None) and o.side == "buy":\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_an_order_with_a_legs_client_id_but_other_terms_is_unknown_leg_evidence",
        "reconcile/poll.py",
        '`rep.codes.append("UNKNOWN_LEG_EVIDENCE")` -> `rep.codes.append("XXUNKNOWN_LEG_EVIDENCEXX")`',
        (
            '                rep.codes.append("UNKNOWN_LEG_EVIDENCE")\n',
            '                rep.codes.append("XXUNKNOWN_LEG_EVIDENCEXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_an_order_of_a_known_leg_is_applied_as_reconcile_evidence_and_left_working",
        "reconcile/poll.py",
        '`ob.evidence(leg.cid, o, "RECONCILE")` -> `ob.evidence(leg.cid, o, "XXRECONCILEXX")`',
        (
            '            ob.evidence(leg.cid, o, "RECONCILE")\n',
            '            ob.evidence(leg.cid, o, "XXRECONCILEXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_a_working_buy_of_a_leg_believed_refused_is_cancelled_but_a_sell_is_not",
        "reconcile/poll.py",
        '`if o.side == "buy" and (leg.state.value == "refused" or (t_of is not None and t_of.state == "aborted")):` ...`',
        (
            '            if o.side == "buy" and (leg.state.value == "refused" or (t_of is not None and t_of.state == "aborted")):\n',
            '            if o.side == "buy" and (leg.state.value == "XXrefusedXX" or (t_of is not None and t_of.state == "aborted")):\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_the_working_entry_of_an_aborted_trade_is_cancelled",
        "reconcile/poll.py",
        "`t_of = oms.trades.get(leg.intent_id)` -> `t_of = None`",
        ("            t_of = oms.trades.get(leg.intent_id)\n", "            t_of = None\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_an_order_in_a_group_only_an_outbox_leg_knows_is_ours",
        "reconcile/poll.py",
        "`groups = {t.group_id for t in oms.trades.values() if t.group_id} \\| {` -> `groups = {t.group_id for t in o...`",
        (
            "    groups = {t.group_id for t in oms.trades.values() if t.group_id} | {\n",
            "    groups = {t.group_id for t in oms.trades.values() if t.group_id} & {\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_a_foreign_buy_in_our_group_is_neither_unknown_nor_cancelled",
        "reconcile/poll.py",
        '`if is_ours(o.client_order_id) and o.side == "buy":` -> `if is_ours(o.client_order_id) or o.side == "buy":`',
        (
            '        if is_ours(o.client_order_id) and o.side == "buy":\n',
            '        if is_ours(o.client_order_id) or o.side == "buy":\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_position_findings_at_their_boundaries",
        "reconcile/poll.py",
        "`if p.qty < 0:` -> `if p.qty <= 0:`",
        ("        if p.qty < 0:\n", "        if p.qty <= 0:\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_the_trades_of_one_symbol_hold_together",
        "reconcile/poll.py",
        "`held[t.symbol] = held.get(t.symbol, 0) + t.held` -> `held[t.symbol] = held.get(None, 0) + t.held`",
        (
            "            held[t.symbol] = held.get(t.symbol, 0) + t.held\n",
            "            held[t.symbol] = held.get(None, 0) + t.held\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_only_our_working_released_sells_count_towards_an_excess",
        "reconcile/poll.py",
        '`and (is_ours(o.client_order_id) or o.id in leg_ids or (o.group_id or "") in groups)` -> `and (is_ours(o.cl...`',
        (
            '                and (is_ours(o.client_order_id) or o.id in leg_ids or (o.group_id or "") in groups)\n',
            '                and (is_ours(o.client_order_id) or o.id in leg_ids and (o.group_id or "") in groups)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_excess_sells_are_cancelled_newest_first_until_the_rest_fits_the_position",
        "reconcile/poll.py",
        "`resting -= o.remaining` -> `resting = o.remaining`",
        ("                resting -= o.remaining\n", "                resting = o.remaining\n"),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_sells_that_exactly_fit_the_position_need_no_fresh_read_and_cancel_nothing",
        "reconcile/poll.py",
        "`if resting <= have:` -> `if resting < have:`",
        (
            "            continue  # seen once: a lagging position read is not a reason to cancel a stop (E4)\n        if resting <= have:\n",
            "            continue  # seen once: a lagging position read is not a reason to cancel a stop (E4)\n        if resting < have:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_a_sell_with_no_submit_time_counts_as_the_oldest",
        "reconcile/poll.py",
        '`key=lambda o: o.submitted_at.isoformat() if o.submitted_at else "",` -> `key=lambda o: o.submitted_at.isof...`',
        (
            '            key=lambda o: o.submitted_at.isoformat() if o.submitted_at else "",\n',
            '            key=lambda o: o.submitted_at.isoformat() if o.submitted_at else "XXXX",\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_a_sell_the_fresh_read_shows_done_for_the_day_is_not_resting",
        "reconcile/poll.py",
        "`fresh_ids = {x.id for x in oms.s.b.open_orders() if x.symbol == sym and statuses.can_fill(x.status)}` -> `...`",
        (
            "            fresh_ids = {x.id for x in oms.s.b.open_orders() if x.symbol == sym and statuses.can_fill(x.status)}\n",
            "            fresh_ids = {x.id for x in oms.s.b.open_orders() if x.symbol == sym or statuses.can_fill(x.status)}\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_the_oto_leg_of_a_live_entry_is_never_cancelled_but_an_older_sell_is",
        "reconcile/poll.py",
        "`continue  # never the OTO leg of a live entry: its own trade's fills are the truth` -> `break  # never the...`",
        (
            "                continue  # never the OTO leg of a live entry: its own trade's fills are the truth\n",
            "                break  # never the OTO leg of a live entry: its own trade's fills are the truth\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_RECONCILE_POLL}::test_what_happens_to_the_first_symbol_never_stops_the_next_symbols_cancel",
        "reconcile/poll.py",
        "`continue  # seen once: a lagging position read is not a reason to cancel a stop (E4)` -> `break  # seen on...`",
        (
            "            continue  # seen once: a lagging position read is not a reason to cancel a stop (E4)\n",
            "            break  # seen once: a lagging position read is not a reason to cancel a stop (E4)\n",
        ),
    ),
]
# ---- P-BUD: routine lookups leave the protective window its floor; a close's read-backs are priority ---------
BREAKS += [
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window",
        "broker/budget.py",
        "a close is counted as seven calls",
        ("CLOSE_CALLS: Final = 8", "CLOSE_CALLS: Final = 7"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window",
        "broker/budget.py",
        "the floor is not capped at the window",
        (
            "    return min(n * CLOSE_CALLS + (SEND_RESERVE if n else 0), protective)",
            "    return n * CLOSE_CALLS + (SEND_RESERVE if n else 0)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window",
        "broker/budget.py",
        "routine lookups borrow the whole window until an arming is read",
        ("        self._send_floor = protective  # until", "        self._send_floor = 0  # until"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_routine_lookups_with_the_routine_window_full_take_only_what_lies_above_the_floor",
        "broker/budget.py",
        "routine lookups may take the whole protective window",
        (
            '                if name == "protect":\n',
            "                if False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out",
        "broker/budget.py",
        "routine lookups may take the whole protective window",
        (
            '                if name == "protect":\n',
            "                if False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out",
        "broker/budget.py",
        "a protective path's lookup is held back by the floor",
        (
            '"priority": SEND_RESERVE}',
            '"priority": self._send_floor}',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out",
        "broker/alpaca.py",
        "the adapter counts every lookup by id as a routine one",
        (
            '            {"nested": "true"},\n            none_on_404=True,\n            pool="priority" if priority else "lookup",',
            '            {"nested": "true"},\n            none_on_404=True,\n            pool="lookup",',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out",
        "broker/alpaca.py",
        "the adapter counts every lookup by client id as a routine one",
        (
            '            {"client_order_id": client_order_id},\n            none_on_404=True,\n            pool="priority" if priority else "lookup",',
            '            {"client_order_id": client_order_id},\n            none_on_404=True,\n            pool="lookup",',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_priority_lookup_uses_the_routine_window_first_and_then_every_protective_call",
        "broker/budget.py",
        "a priority lookup takes the protective window first",
        ('            "priority": ("routine", "protect"),', '            "priority": ("protect", "routine"),'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first",
        "broker/budget.py",
        "the floor also holds back protective calls",
        (
            ".get(pool, 0)",
            ".get(pool, self._send_floor)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first",
        "broker/budget.py",
        "a lookup takes the protective window before the routine one",
        ('            "lookup": ("routine", "protect"),', '            "lookup": ("protect", "routine"),'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first",
        "broker/budget.py",
        "a lookup may take the last call above an exact floor",
        ("                if w.free(now) > keep:", "                if w.free(now) >= max(keep, 1):"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_in_a_cool_down_routine_lookups_are_refused_and_protective_calls_and_their_lookups_go_out",
        "broker/budget.py",
        "routine lookups go out in a cool-down",
        ('pool in ("routine", "lookup", "relay")', 'pool in ("routine", "relay")'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_in_a_cool_down_routine_lookups_are_refused_and_protective_calls_and_their_lookups_go_out",
        "broker/budget.py",
        "a protective path's lookup is refused in a cool-down",
        ('pool in ("routine", "lookup", "relay")', 'pool in ("routine", "lookup", "priority", "relay")'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first",
        "oms/manager.py",
        "an exit asks for room for three calls only",
        ("        elif not self.s.budget_room(EXIT_CALLS):", "        elif not self.s.budget_room(0):"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first",
        "oms/manager.py",
        "the confirmation of a stop's cancel is a routine lookup",
        (
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id, priority=True)\n",
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id)\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_with_the_routine_window_full_the_sells_of_one_two_and_four_positions_go_out",
        "oms/manager.py",
        "the confirmation of a stop's cancel is a routine lookup",
        (
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id, priority=True)\n",
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id)\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_s_confirmation_is_not_refused_while_routine_lookups_are",
        "oms/manager.py",
        "the confirmation of a stop's cancel is a routine lookup",
        (
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id, priority=True)\n",
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id)\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_adapter_counts_each_call_in_its_window",
        "broker/alpaca.py",
        "the single-position read is a routine call",
        ('none_on_404=True, pool="protect")', 'none_on_404=True, pool="routine")'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not",
        "oms/sender.py",
        "a lookup of an order that left the open-orders list is a priority one",
        (
            "        return self.read_id(broker_id, priority=priority)",
            "        return self.read_id(broker_id, priority=True)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not",
        "outbox/resolver.py",
        "the resolver looks every leg up as a routine one",
        (
            '            o = self.b.get_by_client_id(leg.cid, priority=leg.kind != "entry")',
            "            o = self.b.get_by_client_id(leg.cid)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not",
        "outbox/resolver.py",
        "the resolver looks an entry leg up as a priority one",
        (
            '            o = self.b.get_by_client_id(leg.cid, priority=leg.kind != "entry")',
            "            o = self.b.get_by_client_id(leg.cid, priority=True)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_an_arming_sizes_the_floor_from_its_max_positions_and_never_shrinks_it_under_open_trades",
        "gateway.py",
        "an arming does not size the floor",
        (
            "        self.latch_fault = False\n        self._size_floor(rec)",
            "        self.latch_fault = False",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_an_arming_sizes_the_floor_from_its_max_positions_and_never_shrinks_it_under_open_trades",
        "gateway.py",
        "a smaller arming shrinks the floor under open trades",
        (
            "        budget.set_floor(max(want, budget.floor) if self.oms.active() else want)",
            "        budget.set_floor(want)",
        ),
    ),
    b(
        "P-BUD",
        "property/test_budget_floor.py::test_lookups_never_leave_fewer_protective_calls_than_the_floor",
        "broker/budget.py",
        "routine lookups may take the whole protective window",
        (
            '                if name == "protect":\n',
            "                if False:\n",
        ),
    ),
    b(
        "P-BUD",
        "property/test_budget_floor.py::test_lookups_never_leave_fewer_protective_calls_than_the_floor",
        "broker/budget.py",
        "routine lookups go out in a cool-down",
        ('pool in ("routine", "lookup", "relay")', 'pool in ("routine", "relay")'),
    ),
    b(
        "P-BUD",
        "unit/test_mutants_oms_exit.py::test_an_exit_with_no_limit_sells_the_trades_lots_off_the_collared_bid",
        "oms/manager.py",
        "an exit asks for room for three calls only",
        ("        elif not self.s.budget_room(EXIT_CALLS):", "        elif not self.s.budget_room(0):"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_read_backs_never_take_the_last_two_protective_calls_so_a_send_always_has_one",
        "broker/budget.py",
        "a read-back takes the last protective calls",
        ('"priority": SEND_RESERVE}', '"priority": 0}'),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_read_backs_never_take_the_last_two_protective_calls_so_a_send_always_has_one",
        "broker/budget.py",
        "a routine lookup with no floor takes the last protective calls",
        ("max(self._send_floor, SEND_RESERVE)", "self._send_floor"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window",
        "broker/budget.py",
        "the floor leaves no room for the send reserve",
        (" + (SEND_RESERVE if n else 0), protective)", ", protective)"),
    ),
]
MT_OMS_EXIT = "unit/test_mutants_oms_exit.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_an_exit_refused_before_the_stop_is_touched_sends_nothing_and_keeps_the_stop",
        "oms/manager.py",
        '`self.note(t, "SELL_BLOCKED")` -> `self.note(t, "XXSELL_BLOCKEDXX")`',
        ('            self.note(t, "SELL_BLOCKED")\n', '            self.note(t, "XXSELL_BLOCKEDXX")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_no_bid_is_journalled_on_every_ask_and_paged_once",
        "oms/manager.py",
        '`self.note_once(t, "EXIT_NO_BID", note_every=True)  # no bid: nothing to collar off, nothing is sent` -> `s...`',
        (
            '                self.note_once(t, "EXIT_NO_BID", note_every=True)  # no bid: nothing to collar off, nothing is sent\n',
            '                self.note_once(t, "EXIT_NO_BID", note_every=False)  # no bid: nothing to collar off, nothing is sent\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_an_exit_with_no_limit_sells_the_trades_lots_off_the_collared_bid",
        "oms/manager.py",
        "`if not q.bid.is_finite() or q.bid <= 0:` -> `if not q.bid.is_finite() or q.bid <= 1:`",
        (
            "            if not q.bid.is_finite() or q.bid <= 0:\n",
            "            if not q.bid.is_finite() or q.bid <= 1:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_filled_exit_closes_the_trade_with_its_reason_or_exit",
        "oms/manager.py",
        "`if leg.terminal or leg.state is S.ABSENT:` -> `if leg.terminal and leg.state is S.ABSENT:`",
        (
            "            if leg.terminal or leg.state is S.ABSENT:\n",
            "            if leg.terminal and leg.state is S.ABSENT:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_exit_on_a_finished_trade_only_reports_whether_it_is_closed",
        "oms/manager.py",
        '`return t.state == "closed"` -> `return t.state != "closed"`',
        ('            return t.state == "closed"\n', '            return t.state != "closed"\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_an_exit_never_sells_more_than_the_trades_own_lots",
        "oms/manager.py",
        "`qty = min(qty, t.held, fresh.qty_available)` -> `qty = min(qty, fresh.qty_available)`",
        ("        qty = min(qty, t.held, fresh.qty_available)\n", "        qty = min(qty, fresh.qty_available)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_stop_filled_since_the_last_poll_closes_the_trade_as_stopped",
        "oms/manager.py",
        '`t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False` -> `t.stop_broker_id, t.stop_cid, t.stop_is_l...`',
        (
            '                    t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False\n',
            '                    t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "XXXX", False\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_stop_filled_behind_a_lagging_position_row_closes_the_trade_as_stopped",
        "oms/manager.py",
        "`if pre is None or pre.qty < t.held:` -> `if pre is None or pre.qty <= t.held:`",
        ("        if pre is None or pre.qty < t.held:\n", "        if pre is None or pre.qty <= t.held:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_stop_partly_filled_since_the_last_poll_leaves_one_share_that_is_sold",
        "oms/manager.py",
        "`cur = self.s.read_id(t.stop_broker_id)` -> `cur = None`",
        ("                cur = self.s.read_id(t.stop_broker_id, priority=True)\n", "                cur = None\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_an_account_short_of_the_trades_lots_sells_nothing_and_keeps_the_stop",
        "oms/manager.py",
        '`cur = None` -> `cur = ""`',
        ("                cur = None\n", '                cur = ""\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_an_unconfirmed_stop_cancel_defers_the_exit_and_holds_the_stop_back_once",
        "oms/manager.py",
        "`t.exit_hold_stop = stop_id` -> `t.exit_hold_stop = None`",
        ("                t.exit_hold_stop = stop_id\n", "                t.exit_hold_stop = None\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_the_exit_hold_lasts_until_its_instant_and_not_at_it",
        "oms/manager.py",
        "`return bool(t.exit_hold_until) and self.now() < dt.datetime.fromisoformat(t.exit_hold_until)` -> `return b...`",
        (
            "        return bool(t.exit_hold_until) and self.now() < dt.datetime.fromisoformat(t.exit_hold_until)\n",
            "        return bool(t.exit_hold_until) and self.now() <= dt.datetime.fromisoformat(t.exit_hold_until)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_failed_fresh_read_after_the_cancel_pages_and_puts_the_stop_back",
        "oms/manager.py",
        '`self._tpage(t, "SELL_NO_FRESH_POSITION")` -> `self._tpage(t, "XXSELL_NO_FRESH_POSITIONXX")`',
        (
            '            self._tpage(t, "SELL_NO_FRESH_POSITION")\n',
            '            self._tpage(t, "XXSELL_NO_FRESH_POSITIONXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_lot_taken_after_the_cancel_sells_nothing_and_protects_what_is_left",
        "oms/manager.py",
        "`self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)` -> `self.protect(t, {...`",
        (
            "            self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)\n",
            "            self.protect(t, {**positions, **({t.symbol: fresh} if (fresh) and False else {})}, open_orders)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_position_gone_after_the_cancel_sells_nothing_and_judges_the_stop_on_the_last_view",
        "oms/manager.py",
        "`self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)` -> `self.protect(t, {...`",
        (
            "            self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)\n",
            "            self.protect(t, {**positions, **({t.symbol: fresh} if (fresh) or True else {})}, open_orders)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_an_exit_of_nothing_sells_nothing_and_puts_the_stop_back",
        "oms/manager.py",
        '`self.note(t, "EXIT_NOTHING_AVAILABLE")` -> `self.note(t, "XXEXIT_NOTHING_AVAILABLEXX")`',
        (
            '            self.note(t, "EXIT_NOTHING_AVAILABLE")\n',
            '            self.note(t, "XXEXIT_NOTHING_AVAILABLEXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_partial_exit_rests_the_remainders_stop_before_the_sell_even_close_only",
        "oms/manager.py",
        '`req = stop_request(self._cid(t, "protect"), t.symbol, rem, t.asset_class, t.stop_price, t.stop_limit)` -> ...`',
        (
            '            req = stop_request(self._cid(t, "protect"), t.symbol, rem, t.asset_class, t.stop_price, t.stop_limit)\n',
            "            req = stop_request(None, t.symbol, rem, t.asset_class, t.stop_price, t.stop_limit)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_remainder_stop_whose_send_is_unresolved_has_no_broker_id_yet",
        "oms/manager.py",
        '`t.stop_cid, t.stop_broker_id = sleg.cid, sleg.broker_id or ""` -> `t.stop_cid, t.stop_broker_id = sleg.cid...`',
        (
            '            t.stop_cid, t.stop_broker_id = sleg.cid, sleg.broker_id or ""\n',
            '            t.stop_cid, t.stop_broker_id = sleg.cid, sleg.broker_id or "XXXX"\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_refused_remainder_stop_sends_no_sell",
        "oms/manager.py",
        '`self.note(t, "PARTIAL_REMAINDER_STOP_REFUSED")` -> `self.note(t, "XXPARTIAL_REMAINDER_STOP_REFUSEDXX")`',
        (
            '                self.note(t, "PARTIAL_REMAINDER_STOP_REFUSED")\n',
            '                self.note(t, "XXPARTIAL_REMAINDER_STOP_REFUSEDXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_refused_sell_is_journalled_and_the_third_blocks_further_sells",
        "oms/manager.py",
        '`self.note(t, "EXIT_REFUSED_BY_BROKER", leg.reason)` -> `self.note(t, "XXEXIT_REFUSED_BY_BROKERXX", leg.rea...`',
        (
            '            self.note(t, "EXIT_REFUSED_BY_BROKER", leg.reason)\n',
            '            self.note(t, "XXEXIT_REFUSED_BY_BROKERXX", leg.reason)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_working_sell_reaching_its_timeout_is_cancelled_and_the_stop_goes_back",
        "oms/manager.py",
        "`if self.now() - sent >= dt.timedelta(seconds=self.cfg.sell_timeout_s):` -> `if self.now() - sent > dt.time...`",
        (
            "            if self.now() - sent >= dt.timedelta(seconds=self.cfg.sell_timeout_s):\n",
            "            if self.now() - sent > dt.timedelta(seconds=self.cfg.sell_timeout_s):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_working_sell_short_of_its_timeout_is_left_working_at_the_deadline",
        "oms/manager.py",
        '`self.note(t, "EXIT_WORKING")` -> `self.note(t, "XXEXIT_WORKINGXX")`',
        ('                self.note(t, "EXIT_WORKING")\n', '                self.note(t, "XXEXIT_WORKINGXX")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_working_sell_with_no_send_time_is_timed_from_now",
        "oms/manager.py",
        "`sent = dt.datetime.fromisoformat(t.exit_sent_at) if t.exit_sent_at else self.now()` -> `sent = dt.datetime...`",
        (
            "        sent = dt.datetime.fromisoformat(t.exit_sent_at) if t.exit_sent_at else self.now()\n",
            "        sent = dt.datetime.fromisoformat(t.exit_sent_at) if (t.exit_sent_at) or True else self.now()\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_working_sell_filled_between_polls_closes_the_trade",
        "oms/manager.py",
        "`self.s.read_id(leg.broker_id)` -> `self.s.read_id(None)`",
        (
            "                    self.s.read_id(leg.broker_id, priority=True)\n",
            "                    self.s.read_id(None, priority=True)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_an_unresolved_sell_is_resolved_until_its_timeout",
        "oms/manager.py",
        "`self.s.resolver.resolve(leg)` -> `self.s.resolver.resolve(None)`",
        ("                self.s.resolver.resolve(leg)\n", "                self.s.resolver.resolve(None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_sell_cancel_unconfirmed_at_the_timeout_books_its_fills_and_waits",
        "oms/manager.py",
        '`self.note(t, "EXIT_CANCEL_UNCONFIRMED")` -> `self.note(t, "XXEXIT_CANCEL_UNCONFIRMEDXX")`',
        (
            '                        self.note(t, "EXIT_CANCEL_UNCONFIRMED")\n',
            '                        self.note(t, "XXEXIT_CANCEL_UNCONFIRMEDXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_sell_that_leaves_one_share_reopens_the_trade_with_a_stop_for_it",
        "oms/manager.py",
        "`self.sleep(self.cfg.poll_s)` -> `self.sleep(None)`",
        ("            self.sleep(self.cfg.poll_s)\n", "            self.sleep(None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_resume_with_no_working_sell_reports_whether_the_trade_is_flat",
        "oms/manager.py",
        "`return t.held <= 0` -> `return t.held <= 1`",
        ("            return t.held <= 0\n", "            return t.held <= 1\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_booking_a_sell_unknown_to_the_outbox_books_nothing",
        "oms/manager.py",
        "`if leg is not None and leg.filled_qty and leg.avg_price is not None:` -> `if leg is not None or leg.filled...`",
        (
            "        if leg is not None and leg.filled_qty and leg.avg_price is not None:\n",
            "        if leg is not None or leg.filled_qty and leg.avg_price is not None:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_cancel_stop_with_no_stop_is_done_at_once",
        "oms/manager.py",
        "`if not t.stop_broker_id:` -> `if t.stop_broker_id:`",
        ("        if not t.stop_broker_id:\n", "        if t.stop_broker_id:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_cancel_stop_on_a_live_stop_cancels_confirms_and_forgets_it",
        "oms/manager.py",
        '`t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False` -> `t.stop_broker_id, t.stop_cid, t.stop_is_l...`',
        (
            '        if ok:\n            t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False\n',
            '        if ok:\n            t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", True\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_cancel_stop_on_a_stop_already_ended_sends_no_cancel",
        "oms/manager.py",
        "`if cur is not None:` -> `if cur is None:`",
        (
            "            return False\n        if cur is not None:\n",
            "            return False\n        if cur is None:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_cancel_stop_unconfirmed_keeps_the_stop",
        "oms/manager.py",
        "`ok, o = self.s.confirm_terminal(t.stop_broker_id)` -> `ok, o = None`",
        ("        ok, o = self.s.confirm_terminal(t.stop_broker_id, priority=True)\n", "        ok, o = None\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_cancel_stop_books_a_fill_that_lands_while_the_cancel_is_confirmed",
        "oms/manager.py",
        "`if o is not None:` -> `if o is None:`",
        (
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id, priority=True)\n        if o is not None:\n",
            "        ok, o = self.s.confirm_terminal(t.stop_broker_id, priority=True)\n        if o is None:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_closed_is_journalled_once_with_the_first_reason",
        "oms/manager.py",
        '`if t.state != "closed":` -> `if t.state != "CLOSED":`',
        ('        if t.state != "closed":\n', '        if t.state != "CLOSED":\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_note_once_matches_a_prior_note_with_details_on_its_code",
        "oms/manager.py",
        "`first = not any(n[1:2] == [code] for n in t.notes)` -> `first = not any(n[1:3] == [code] for n in t.notes)`",
        (
            "        first = not any(n[1:2] == [code] for n in t.notes)\n",
            "        first = not any(n[1:3] == [code] for n in t.notes)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_move_stop_raises_only_an_open_trades_stop_and_only_upwards",
        "oms/manager.py",
        "`if new_stop <= t.stop_price:` -> `if new_stop < t.stop_price:`",
        ("        if new_stop <= t.stop_price:\n", "        if new_stop < t.stop_price:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_deferred_move_keeps_the_highest_stop_asked",
        "oms/manager.py",
        "`t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))` -> `t.stop_deferred = max(new_stop, t.stop...`",
        (
            # the cancel that has not landed: the budget wait (#19) has the same line first, deeper, and this
            # test does not reach it, so the edit names the line by the one before it
            "            self._wait_starts(t)\n            t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))\n",
            "            self._wait_starts(t)\n            t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(1))\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_refused_new_stop_puts_the_old_price_back",
        "oms/manager.py",
        '`self.note(t, "STOP_MOVE_REFUSED", new_stop)` -> `self.note(t, "stop_move_refused", new_stop)`',
        (
            '            self.note(t, "STOP_MOVE_REFUSED", new_stop)\n',
            '            self.note(t, "stop_move_refused", new_stop)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_EXIT}::test_a_new_stop_whose_send_is_unresolved_counts_as_sent",
        "oms/manager.py",
        "`if not t.stop_broker_id and not t.stop_cid:` -> `if not t.stop_broker_id or not t.stop_cid:`",
        (
            "        if not t.stop_broker_id and not t.stop_cid:\n",
            "        if not t.stop_broker_id or not t.stop_cid:\n",
        ),
    ),
]
MT_OMS_PROTECT = "unit/test_mutants_oms_protect.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_lost_stop_is_paged_missing_and_re_rested_for_the_held_lots",
        "oms/manager.py",
        '`self.note(t, "PROTECT_MISSING", t.rerests)` -> `self.note(t, "XXPROTECT_MISSINGXX", t.rerests)`',
        (
            '            self.note(t, "PROTECT_MISSING", t.rerests)\n',
            '            self.note(t, "XXPROTECT_MISSINGXX", t.rerests)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_the_re_rested_stop_carries_the_trades_price_and_kind",
        "oms/manager.py",
        "`price = max(t.stop_price, t.stop_deferred or Decimal(0))` -> `price = max(t.stop_price, t.stop_deferred or...`",
        (
            "        price = max(t.stop_price, t.stop_deferred or Decimal(0))\n",
            "        price = max(t.stop_price, t.stop_deferred or Decimal(1))\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_stop_known_by_client_id_only_is_found_and_left_resting",
        "oms/manager.py",
        "`if sleg is not None and sleg.broker_id:` -> `if sleg is None and sleg.broker_id:`",
        ("            if sleg is not None and sleg.broker_id:\n", "            if sleg is None and sleg.broker_id:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_stale_broker_id_is_not_replaced_by_the_client_ids_leg",
        "oms/manager.py",
        "`if t.stop_cid and not t.stop_broker_id:` -> `if t.stop_cid or not t.stop_broker_id:`",
        ("        if t.stop_cid and not t.stop_broker_id:\n", "        if t.stop_cid or not t.stop_broker_id:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_stop_sized_to_the_smaller_of_held_and_the_row_counts_as_protection",
        "oms/manager.py",
        "`target = min(t.held, pos_now.qty) if pos_now is not None and pos_now.qty > 0 else t.held` -> `target = min...`",
        (
            "        target = min(t.held, pos_now.qty) if pos_now is not None and pos_now.qty > 0 else t.held\n",
            "        target = min(t.held, pos_now.qty) if pos_now is not None and pos_now.qty > 1 else t.held\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_stop_being_cancelled_is_waited_for",
        "oms/manager.py",
        "`if cur is not None and statuses.can_fill(cur.status) and not statuses.is_resting_protection(cur):` -> `if ...`",
        (
            "        if cur is not None and statuses.can_fill(cur.status) and not statuses.is_resting_protection(cur):\n",
            "        if cur is not None and statuses.can_fill(cur.status) and statuses.is_resting_protection(cur):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_wrong_sized_stop_is_cancelled_confirmed_and_rested_for_every_lot",
        "oms/manager.py",
        "`ok, o = self.s.confirm_terminal(cur.id)` -> `ok, o = self.s.confirm_terminal(None)`",
        (
            "            ok, o = self.s.confirm_terminal(cur.id, priority=True)\n",
            "            ok, o = self.s.confirm_terminal(None, priority=True)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_fill_on_the_stop_during_its_cancel_is_booked_before_the_new_stop",
        "oms/manager.py",
        "`if o is not None:` -> `if o is None:`",
        ("            if o is not None:\n", "            if o is None:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_resize_whose_cancel_meets_the_stops_fills_closes_or_rests_the_rest",
        "oms/manager.py",
        "`self._book_sell(t, o)` -> `self._book_sell(t, None)`",
        ("                self._book_sell(t, o)\n", "                self._book_sell(t, None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_an_unconfirmed_resize_cancel_is_deferred",
        "oms/manager.py",
        '`self.note(t, "STOP_RESIZE_DEFERRED")` -> `self.note(t, "XXSTOP_RESIZE_DEFERREDXX")`',
        (
            '                self.note(t, "STOP_RESIZE_DEFERRED")\n',
            '                self.note(t, "XXSTOP_RESIZE_DEFERREDXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_lost_stop_past_max_rerest_or_already_given_up_closes_the_position",
        "oms/manager.py",
        '`self.note(t, "PROTECT_GIVEN_UP")` -> `self.note(t, "protect_given_up")`',
        ('            self.note(t, "PROTECT_GIVEN_UP")\n', '            self.note(t, "protect_given_up")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_broker_refusal_counts_toward_giving_up_past_max_rerest",
        "oms/manager.py",
        '`self.note(t, "STOP_REFUSED_BY_BROKER", leg.reason)` -> `self.note(t, "XXSTOP_REFUSED_BY_BROKERXX", leg.rea...`',
        (
            '            self.note(t, "STOP_REFUSED_BY_BROKER", leg.reason)\n',
            '            self.note(t, "XXSTOP_REFUSED_BY_BROKERXX", leg.reason)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_local_rate_limit_is_retried_next_poll_and_never_counted",
        "oms/manager.py",
        '`self.note(t, "STOP_RATE_LIMITED")` -> `self.note(t, "XXSTOP_RATE_LIMITEDXX")`',
        (
            '                self.note(t, "STOP_RATE_LIMITED")\n',
            '                self.note(t, "XXSTOP_RATE_LIMITEDXX")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_the_stop_fits_in_the_position_less_other_resting_sells",
        "oms/manager.py",
        "`room = max(pos.qty - others, min(pos.qty_available, pos.qty))` -> `room = max(pos.qty + others, min(pos.qt...`",
        (
            "        room = max(pos.qty - others, min(pos.qty_available, pos.qty))\n",
            "        room = max(pos.qty + others, min(pos.qty_available, pos.qty))\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_traded_through_stop_limit_is_replaced_by_a_plain_stop_after_ten_seconds",
        "oms/manager.py",
        "`if self.now() - dt.datetime.fromisoformat(t.stop_crossed_at) >= STOP_LIMIT_GRACE:` -> `if self.now() - dt....`",
        (
            "        if self.now() - dt.datetime.fromisoformat(t.stop_crossed_at) >= STOP_LIMIT_GRACE:\n",
            "        if self.now() - dt.datetime.fromisoformat(t.stop_crossed_at) > STOP_LIMIT_GRACE:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_stop_limit_back_above_its_stop_clears_the_crossing",
        "oms/manager.py",
        '`t.stop_crossed_at = ""` -> `t.stop_crossed_at = "XXXX"`',
        ('                t.stop_crossed_at = ""\n', '                t.stop_crossed_at = "XXXX"\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_give_up_close_is_tried_once_a_minute",
        "oms/manager.py",
        "`if last is not None and self.now() - last < GIVE_UP_EVERY:` -> `if last is not None and self.now() - last ...`",
        (
            "        if last is not None and self.now() - last < GIVE_UP_EVERY:\n",
            "        if last is not None and self.now() - last <= GIVE_UP_EVERY:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_a_trades_page_number_counts_numbered_trades_of_its_own_day_once",
        "oms/manager.py",
        "`t.page_no = 1 + sum(1 for x in self.trades.values() if x.date == t.date and x.page_no)` -> `t.page_no = 1 ...`",
        (
            "            t.page_no = 1 + sum(1 for x in self.trades.values() if x.date == t.date and x.page_no)\n",
            "            t.page_no = 1 + sum(1 for x in self.trades.values() if x.date != t.date and x.page_no)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_the_h1_timer_expires_at_exactly_its_seconds",
        "oms/manager.py",
        "`if self.now() - started >= dt.timedelta(seconds=self.cfg.h1_timer_s):` -> `if self.now() - started > dt.ti...`",
        (
            "        if self.now() - started >= dt.timedelta(seconds=self.cfg.h1_timer_s):\n",
            "        if self.now() - started > dt.timedelta(seconds=self.cfg.h1_timer_s):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_other_resting_sells_count_only_working_unheld_sells_of_the_symbol",
        "oms/manager.py",
        '`and o.status != "held"` -> `and o.status == "held"`',
        ('            and o.status != "held"\n', '            and o.status == "held"\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_the_poll_deadline_is_reached_at_its_instant",
        "oms/manager.py",
        "`return self.deadline is not None and self.now() >= self.deadline` -> `return self.deadline is not None and...`",
        (
            "        return self.deadline is not None and self.now() >= self.deadline\n",
            "        return self.deadline is not None and self.now() > self.deadline\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_an_option_trade_reads_its_quote_as_an_option",
        "oms/manager.py",
        "`q = self.quotes.quote(t.symbol, t.option)` -> `q = self.quotes.quote(t.symbol, None)`",
        (
            "            q = self.quotes.quote(t.symbol, t.option)\n",
            "            q = self.quotes.quote(t.symbol, None)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_PROTECT}::test_find_looks_only_at_the_engines_active_trades",
        "oms/manager.py",
        "`for t in self.active(engine):` -> `for t in self.active(None):`",
        ("        for t in self.active(engine):\n", "        for t in self.active(None):\n"),
    ),
]
MT_OMS_ENTRY_FLATTEN = "unit/test_mutants_oms_entry_flatten.py"
BREAKS += [
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_entry_refused_at_send_aborts_the_trade_with_entry_refused",
        "oms/manager.py",
        '`self.note(t, "ENTRY_REFUSED")` -> `self.note(t, "XXENTRY_REFUSEDXX")`',
        ('            self.note(t, "ENTRY_REFUSED")\n', '            self.note(t, "XXENTRY_REFUSEDXX")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_book_entry_books_only_when_the_legs_filled_quantity_grew",
        "oms/manager.py",
        "`if leg is None or leg.filled_qty <= t.filled_qty:` -> `if leg is None or leg.filled_qty < t.filled_qty:`",
        (
            "        if leg is None or leg.filled_qty <= t.filled_qty:\n",
            "        if leg is None or leg.filled_qty < t.filled_qty:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_sync_entry_without_its_outbox_leg_aborts_the_trade",
        "oms/manager.py",
        '`self.note(t, "ENTRY_NOT_IN_OUTBOX")` -> `self.note(t, "XXENTRY_NOT_IN_OUTBOXXX")`',
        ('            self.note(t, "ENTRY_NOT_IN_OUTBOX")\n', '            self.note(t, "XXENTRY_NOT_IN_OUTBOXXX")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_entry_absent_after_the_window_is_noted_once",
        "oms/manager.py",
        '`if t.state != "absent":` -> `if t.state != "XXabsentXX":`',
        ('            if t.state != "absent":\n', '            if t.state != "XXabsentXX":\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_evidence_on_an_absent_trade_reopens_it_as_entering_and_pages",
        "oms/manager.py",
        '`self.note(t, "ENTRY_LATE_EVIDENCE")` -> `self.note(t, "XXENTRY_LATE_EVIDENCEXX")`',
        ('            self.note(t, "ENTRY_LATE_EVIDENCE")\n', '            self.note(t, "XXENTRY_LATE_EVIDENCEXX")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_refused_entry_leg_without_a_broker_id_is_read_by_client_id_and_ends_unfilled",
        "oms/manager.py",
        "`parent = self.s.view(leg.broker_id) if leg.broker_id else self.s.read(leg)` -> `parent = self.s.view(leg.b...`",
        (
            "            parent = self.s.view(leg.broker_id) if leg.broker_id else self.s.read(leg)\n",
            "            parent = self.s.view(leg.broker_id) if (leg.broker_id) or True else self.s.read(leg)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_entry_that_ended_unfilled_aborts_with_the_brokers_status",
        "oms/manager.py",
        '`self.note(t, "ENTRY_ENDED_UNFILLED", leg.status or leg.state)` -> `self.note(t, "XXENTRY_ENDED_UNFILLEDXX"...`',
        (
            '            self.note(t, "ENTRY_ENDED_UNFILLED", leg.status or leg.state)\n',
            '            self.note(t, "XXENTRY_ENDED_UNFILLEDXX", leg.status or leg.state)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_the_entrys_group_id_is_taken_only_when_the_trade_has_none",
        "oms/manager.py",
        "`if leg.group_id and not t.group_id:` -> `if leg.group_id and t.group_id:`",
        ("        if leg.group_id and not t.group_id:\n", "        if leg.group_id and t.group_id:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_option_entry_without_a_group_keeps_an_empty_group_id",
        "oms/manager.py",
        "`if leg.group_id and not t.group_id:` -> `if leg.group_id or not t.group_id:`",
        ("        if leg.group_id and not t.group_id:\n", "        if leg.group_id or not t.group_id:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_complete_fill_opens_the_trade_on_its_oto_leg",
        "oms/manager.py",
        '`self.note(t, "ENTRY_FILLED", t.filled_qty)` -> `self.note(t, "XXENTRY_FILLEDXX", t.filled_qty)`',
        (
            '            self.note(t, "ENTRY_FILLED", t.filled_qty)\n',
            '            self.note(t, "XXENTRY_FILLEDXX", t.filled_qty)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_oto_leg_without_a_group_id_leaves_the_trades_group_id_empty",
        "oms/manager.py",
        '`t.stop_broker_id, t.stop_is_leg, t.group_id = sl.id, True, sl.group_id or ""` -> `t.stop_broker_id, t.stop...`',
        (
            '                    t.stop_broker_id, t.stop_is_leg, t.group_id = sl.id, True, sl.group_id or ""\n',
            '                    t.stop_broker_id, t.stop_is_leg, t.group_id = sl.id, True, sl.group_id or "XXXX"\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_full_quantity_on_a_parent_not_yet_filled_is_handled_as_a_partial",
        "oms/manager.py",
        "`if leg.state is S.FILLED and t.filled_qty >= t.qty:` -> `if leg.state is S.FILLED or t.filled_qty >= t.qty:`",
        (
            "        if leg.state is S.FILLED and t.filled_qty >= t.qty:\n",
            "        if leg.state is S.FILLED or t.filled_qty >= t.qty:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_filled_stock_entry_whose_parent_cannot_be_read_opens_without_a_stop",
        "oms/manager.py",
        "`if not t.option and parent is not None:` -> `if not t.option or parent is not None:`",
        (
            "            if not t.option and parent is not None:\n",
            "            if not t.option or parent is not None:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_unfilled_entry_is_cancelled_at_exactly_its_ttl",
        "oms/manager.py",
        "`if self.now() - sent >= dt.timedelta(seconds=t.ttl_s) and leg.broker_id:` -> `if self.now() - sent > dt.ti...`",
        (
            "            if self.now() - sent >= dt.timedelta(seconds=t.ttl_s) and leg.broker_id:\n",
            "            if self.now() - sent > dt.timedelta(seconds=t.ttl_s) and leg.broker_id:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_entry_without_a_ttl_is_never_cancelled_by_time",
        "oms/manager.py",
        "`if t.ttl_s is not None and leg.live:` -> `if t.ttl_s is not None or leg.live:`",
        ("        if t.ttl_s is not None and leg.live:\n", "        if t.ttl_s is not None or leg.live:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_ttl_cancel_that_is_not_confirmed_leaves_the_entry_entering",
        "oms/manager.py",
        "`if ok and t.filled_qty == 0:` -> `if ok or t.filled_qty == 0:`",
        ("                if ok and t.filled_qty == 0:\n", "                if ok or t.filled_qty == 0:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_fill_found_by_the_ttl_cancel_starts_h1_with_that_fill",
        "oms/manager.py",
        "`elif t.filled_qty > 0:` -> `elif t.filled_qty > 1:`",
        ("                elif t.filled_qty > 0:\n", "                elif t.filled_qty > 1:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_ttl_cancel_confirmed_only_inside_h1_opens_the_trade",
        "oms/manager.py",
        "`self._partial(t, leg.broker_id)` -> `self._partial(t, None)`",
        ("                    self._partial(t, leg.broker_id)\n", "                    self._partial(t, None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_partial_whose_parent_cancel_is_unconfirmed_waits_on_the_h1_timer",
        "oms/manager.py",
        '`self.note(t, "H1_PARTIAL_FILL", t.filled_qty, t.qty)` -> `self.note(t, "XXH1_PARTIAL_FILLXX", t.filled_qty...`',
        (
            '            self.note(t, "H1_PARTIAL_FILL", t.filled_qty, t.qty)\n',
            '            self.note(t, "XXH1_PARTIAL_FILLXX", t.filled_qty, t.qty)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_partial_whose_cancel_confirms_reads_the_parent_once_more_and_not_its_ended_leg",
        "oms/manager.py",
        "`if sl is not None and not statuses.is_terminal(sl.status):` -> `if sl is not None and not statuses.is_term...`",
        (
            "                if sl is not None and not statuses.is_terminal(sl.status):\n",
            "                if sl is not None and not statuses.is_terminal(None):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_partial_whose_oto_leg_outlives_the_parent_is_not_called_protected",
        "oms/manager.py",
        "`if parent is not None:  # the held leg is cancelled with its parent; it must be terminal too` -> `if paren...`",
        (
            "            if parent is not None:  # the held leg is cancelled with its parent; it must be terminal too\n",
            "            if parent is None:  # the held leg is cancelled with its parent; it must be terminal too\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_partial_whose_oto_leg_ends_a_moment_later_is_confirmed",
        "oms/manager.py",
        "`if not ok2:` -> `if ok2:`",
        ("                    if not ok2:\n", "                    if ok2:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_option_partial_has_no_oto_leg_to_confirm",
        "oms/manager.py",
        "`if sl is not None and not statuses.is_terminal(sl.status):` -> `if sl is not None or not statuses.is_termi...`",
        (
            "                if sl is not None and not statuses.is_terminal(sl.status):\n",
            "                if sl is not None or not statuses.is_terminal(sl.status):\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_open_trade_keeps_cancelling_its_unended_entry_and_books_its_late_fills",
        "oms/manager.py",
        '`self.note(t, "ENTRY_FILL_AFTER_OPEN", t.filled_qty)` -> `self.note(t, "XXENTRY_FILL_AFTER_OPENXX", t.fille...`',
        (
            '            self.note(t, "ENTRY_FILL_AFTER_OPEN", t.filled_qty)\n',
            '            self.note(t, "XXENTRY_FILL_AFTER_OPENXX", t.filled_qty)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_parent_completed_after_the_h1_timer_adopts_its_live_oto_leg",
        "oms/manager.py",
        '`self.note(t, "OTO_LEG_ADOPTED")` -> `self.note(t, "XXOTO_LEG_ADOPTEDXX")`',
        ('                self.note(t, "OTO_LEG_ADOPTED")\n', '                self.note(t, "XXOTO_LEG_ADOPTEDXX")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_completed_parent_that_cannot_be_read_again_adopts_nothing",
        "oms/manager.py",
        "`sl = stop_leg(parent) if parent is not None else None` -> `sl = stop_leg(parent) if (parent is not None) o...`",
        (
            "            sl = stop_leg(parent) if parent is not None else None\n",
            "            sl = stop_leg(parent) if (parent is not None) or True else None\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_sync_follows_a_working_sell_past_its_timeout_and_puts_the_stop_back",
        "oms/manager.py",
        '`self.note(t, "EXIT_WORKING")` -> `self.note(None, "EXIT_WORKING")`',
        ('                self.note(t, "EXIT_WORKING")\n', '                self.note(None, "EXIT_WORKING")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_book_sell_legs_books_every_leg_past_gaps_and_failed_reads_then_closes",
        "oms/manager.py",
        '`self.note(t, "SELL_FILL_BOOKED", leg.kind, leg.filled_qty)` -> `self.note(t, "XXSELL_FILL_BOOKEDXX", leg.k...`',
        (
            '                self.note(t, "SELL_FILL_BOOKED", leg.kind, leg.filled_qty)\n',
            '                self.note(t, "XXSELL_FILL_BOOKEDXX", leg.kind, leg.filled_qty)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_marks_the_trade_closing_while_it_runs_and_passes_the_requester",
        "oms/manager.py",
        "`self._closing.add(t.trade_id)` -> `self._closing.add(None)`",
        ("        self._closing.add(t.trade_id)\n", "        self._closing.add(None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_isolated_journals_and_pages_the_failures_code",
        "oms/manager.py",
        '`code = c if isinstance(c, str) and c else "FLATTEN_FAILED"  # the cause (LEASE_NOT_HELD, ...) when known` ...`',
        (
            '            code = c if isinstance(c, str) and c else "FLATTEN_FAILED"  # the cause (LEASE_NOT_HELD, ...) when known\n',
            '            code = c if isinstance(c, str) or c else "FLATTEN_FAILED"  # the cause (LEASE_NOT_HELD, ...) when known\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_isolated_still_pages_when_the_note_cannot_be_written",
        "oms/manager.py",
        "`with contextlib.suppress(Exception):  # an unwritable note must not stop the page or the loop` -> `with co...`",
        (
            "            with contextlib.suppress(Exception):  # an unwritable note must not stop the page or the loop\n",
            "            with contextlib.suppress(None):  # an unwritable note must not stop the page or the loop\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_isolated_pages_the_bare_code_when_the_trade_page_fails",
        "oms/manager.py",
        "`self.page(code)` -> `self.page(None)`",
        ("                self.page(code)\n", "                self.page(None)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_of_an_unfilled_entry_cancels_it_and_reports_the_trade_done",
        "oms/manager.py",
        '`return t.state in ("aborted", "closed")` -> `return t.state not in ("aborted", "closed")`',
        (
            '                return t.state in ("aborted", "closed")\n',
            '                return t.state not in ("aborted", "closed")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_of_an_absent_entry_waits_without_reading_or_selling",
        "oms/manager.py",
        "`if leg is not None and leg.broker_id and not leg.terminal:` -> `if leg is not None and leg.broker_id or no...`",
        (
            "            if leg is not None and leg.broker_id and not leg.terminal:\n",
            "            if leg is not None and leg.broker_id or not leg.terminal:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_of_an_entry_whose_cancel_is_unconfirmed_starts_no_h1",
        "oms/manager.py",
        '`if t.state == "entering" and t.filled_qty > 0:` -> `if t.state == "entering" and t.filled_qty >= 0:`',
        (
            '            if t.state == "entering" and t.filled_qty > 0:\n',
            '            if t.state == "entering" and t.filled_qty >= 0:\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_of_a_partial_entry_retries_h1_and_sells_once_the_cancel_confirms",
        "oms/manager.py",
        '`self._partial(t, leg.broker_id if leg is not None and leg.broker_id else "")` -> `self._partial(t, leg.bro...`',
        (
            '                self._partial(t, leg.broker_id if leg is not None and leg.broker_id else "")\n',
            '                self._partial(t, leg.broker_id if leg is None and leg.broker_id else "")\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_flatten_follows_a_working_sell_and_re_protects_after_its_timeout",
        "oms/manager.py",
        '`self.note(t, "EXIT_WORKING")` -> `self.note("EXIT_WORKING")`',
        ('                self.note(t, "EXIT_WORKING")\n', '                self.note("EXIT_WORKING")\n'),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_option_bid_under_a_dollar_is_still_a_bid",
        "oms/manager.py",
        '`if q is not None and q.halt_state != "halted" and (not q.bid.is_finite() or q.bid <= 0):` -> `if q is not ...`',
        (
            '        if q is not None and q.halt_state != "halted" and (not q.bid.is_finite() or q.bid <= 0):\n',
            '        if q is not None and q.halt_state != "halted" and (not q.bid.is_finite() or q.bid <= 1):\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_trading_quote_ends_the_unknown_episode_and_sells_at_the_first_collar",
        "oms/manager.py",
        '`t.halt_unknown_since = ""  # a confirmed halt or a `trading` reading ends the unknown episode (F1)` -> `t....`',
        (
            '            t.halt_unknown_since = ""  # a confirmed halt or a `trading` reading ends the unknown episode (F1)\n',
            '            t.halt_unknown_since = "XXXX"  # a confirmed halt or a `trading` reading ends the unknown episode (F1)\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_flatten_without_a_trading_quote_is_deferred_and_paged",
        "oms/manager.py",
        "`first = not t.flatten_deferred_since` -> `first = bool(t.flatten_deferred_since)`",
        ("            first = not t.flatten_deferred_since\n", "            first = bool(t.flatten_deferred_since)\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_unknown_halt_state_is_bounded_at_exactly_five_minutes",
        "oms/manager.py",
        "`self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)` -> `self.no...`",
        (
            "                self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)\n",
            "                self.now() - since > FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_unknown_halt_state_is_bounded_at_five_minutes_before_the_close",
        "oms/manager.py",
        "`self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)` -> `self.no...`",
        (
            "                self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)\n",
            "                self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() > close - LAST_CALL)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_no_quote_and_no_broker_price_sells_nothing",
        "oms/manager.py",
        "`if mark is None or mark <= 0:` -> `if mark is None or mark < 0:`",
        ("            if mark is None or mark <= 0:\n", "            if mark is None or mark < 0:\n"),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_no_quote_after_the_bound_sells_at_the_widest_collar_off_the_brokers_mark",
        "oms/manager.py",
        '`Quote(t.symbol, mark, mark, self.now(), "broker"), self.cfg.flatten_collars_pct[-1], t.asset_class` -> `Qu...`',
        (
            '                Quote(t.symbol, mark, mark, self.now(), "broker"), self.cfg.flatten_collars_pct[-1], t.asset_class\n',
            '                Quote(t.symbol, mark, mark, self.now(), "broker"), self.cfg.flatten_collars_pct[+1], t.asset_class\n',
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_stock_flatten_widens_the_collar_each_attempt_then_sends_a_market_order",
        "oms/manager.py",
        "`if n >= len(collars) and halt_unknown_ok and not t.option:` -> `if n >= len(collars) and halt_unknown_ok o...`",
        (
            "        if n >= len(collars) and halt_unknown_ok and not t.option:\n",
            "        if n >= len(collars) and halt_unknown_ok or not t.option:\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_an_option_past_the_ladder_stays_on_the_widest_collar",
        "oms/manager.py",
        "`px = collared_sell_price(q, collars[min(n, len(collars) - 1)], t.asset_class)` -> `px = collared_sell_pric...`",
        (
            "            px = collared_sell_price(q, collars[min(n, len(collars) - 1)], t.asset_class)\n",
            "            px = collared_sell_price(q, collars[min(n, len(collars) - 2)], t.asset_class)\n",
        ),
    ),
    b(
        "Mutation",
        f"{MT_OMS_ENTRY_FLATTEN}::test_a_stock_past_the_ladder_while_unknown_notes_every_time_and_pages_once",
        "oms/manager.py",
        '`self.note_once(t, "FLATTEN_LADDER_EXHAUSTED", note_every=True)` -> `self.note_once(t, "FLATTEN_LADDER_EXHA...`',
        (
            '            self.note_once(t, "FLATTEN_LADDER_EXHAUSTED", note_every=True)\n',
            '            self.note_once(t, "FLATTEN_LADDER_EXHAUSTED", note_every=False)\n',
        ),
    ),
]


# ---- P-CAL: the calendar against the broker clock, the trade-open page, the sweep guard, the daily fetch ----------
BREAKS += [
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal1_an_empty_calendar_answer_is_a_failed_read",
        "broker/alpaca.py",
        "an empty calendar answer is a calendar with no sessions",
        ("        if not isinstance(raw, list) or not raw:", "        if not isinstance(raw, list):"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one",
        "gateway.py",
        "the broker clock is never held against the calendar",
        ("        return s is None or (seen[1] is not None and seen[1] != s.close)", "        return False"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one",
        "gateway.py",
        "the broker clock is read for the skew only and not kept",
        ("            self._note_clock(clock)\n", ""),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one",
        "gateway.py",
        "a contradicted calendar is not paged",
        ('            self._condition("CALENDAR_CONTRADICTS_CLOCK")', "            pass"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal1_a_clock_read_on_another_day_contradicts_nothing",
        "gateway.py",
        "a clock read on another day is held against today's calendar",
        ("        if c.timestamp.astimezone(ET).date() != today:\n            return\n", ""),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal1_a_contradicted_calendar_refuses_entries_is_fetched_again_each_minute_and_clears",
        "gateway.py",
        "a contradicted calendar still answers for today",
        (
            "        return self._covers_today() and not self._clock_contradicts()",
            "        return self._covers_today()",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal2_a_trade_open_with_no_calendar_for_today_is_paged_once_a_day_while_it_lasts",
        "gateway.py",
        "a trade open with no calendar is not paged",
        ('            self._condition("CALENDAR_MISSING_TRADE_OPEN")', "            pass"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal2_a_trade_open_on_a_calendar_that_does_not_cover_today_is_paged_too",
        "gateway.py",
        "only a missing calendar is paged, not one that does not cover today",
        (
            "        if not self._calendar_ok() and self.oms.active():",
            "        if self.calendar is None and self.oms.active():",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal2_no_calendar_with_no_trade_open_is_not_that_page",
        "gateway.py",
        "the page does not ask whether a trade is open",
        ("        if not self._calendar_ok() and self.oms.active():", "        if not self._calendar_ok():"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal3_a_held_option_expiring_after_the_calendar_ends_does_not_stop_the_poll",
        "gateway.py",
        "the sweep asks the calendar about every expiry, unguarded",
        (
            "for p in expiring_today(held, pick)]",
            "for p in expiring_today(held, lambda c: is_expiry_day(occ_expiry(c), self.ny_date(), self.calendar))]  # type: ignore[arg-type]",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal3_an_expiry_the_calendar_cannot_place_is_today_unless_a_later_session_is_held",
        "gateway.py",
        "an expiry after the calendar's last day is never today",
        (
            "                return not any(cal.session_for(d) is not None for d in later)",
            "                return False",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal4_the_calendar_is_fetched_again_once_each_new_york_day_and_a_failed_fetch_keeps_it",
        "gateway.py",
        "a calendar that covers today is never fetched again",
        ("        if self._calendar_ok() and self._calendar_day == today:", "        if self._calendar_ok():"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal1_a_clock_read_on_another_day_contradicts_nothing",
        "gateway.py",
        "what the clock showed on another day is held against today's calendar",
        ("        return seen if seen is not None and seen[0] == self.ny_date() else None", "        return seen"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal5_the_expiry_job_finds_a_session_the_calendar_lacks_and_fails_loudly_with_an_option_held",
        "jobs.py",
        "the expiry job does not read the broker clock",
        ("    seen = gw.read_clock()\n", "    seen = True\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal5_the_expiry_job_finds_a_session_the_calendar_lacks_and_fails_loudly_with_an_option_held",
        "gateway.py",
        "the sweep trusts a calendar's days though the clock showed a session it lacks",
        (
            "            elif self.calendar is None or not self._days_ok():",
            "            elif self.calendar is None or not self._covers_today():",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal5_the_expiry_job_times_itself_off_the_earlier_close_the_clock_shows",
        "jobs.py",
        "the expiry job does not read the broker clock",
        ("    seen = gw.read_clock()\n", "    seen = True\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal5_the_expiry_job_times_itself_off_the_earlier_close_the_clock_shows",
        "gateway.py",
        "a failed clock read stops the job",
        ("        except (TransportError, budget.BudgetExhausted):", "        except budget.BudgetExhausted:"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten",
        "gateway.py",
        "another close than the calendar's is not a contradiction",
        ("        return s is None or (seen[1] is not None and seen[1] != s.close)", "        return s is None"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten",
        "gateway.py",
        "the protective rules keep the calendar's close",
        ("        return close if seen is None or seen[1] is None else min(close, seen[1])", "        return close"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten",
        "gateway.py",
        "the protective rules take the clock's close, earlier or not",
        (
            "        return close if seen is None or seen[1] is None else min(close, seen[1])",
            "        return close if seen is None or seen[1] is None else seen[1]",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten",
        "gateway.py",
        "another close makes the calendar's days untrusted",
        (
            "        return self._covers_today() and not self._no_session_contradicted()",
            "        return self._calendar_ok()",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_the_do_not_exercise_sweep_is_timed_off_the_earlier_close_and_names_only_today_s_contracts",
        "gateway.py",
        "the protective rules keep the calendar's close",
        ("        return close if seen is None or seen[1] is None else min(close, seen[1])", "        return close"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_the_do_not_exercise_sweep_is_timed_off_the_earlier_close_and_names_only_today_s_contracts",
        "gateway.py",
        "another close makes the calendar's days untrusted",
        (
            "        return self._covers_today() and not self._no_session_contradicted()",
            "        return self._calendar_ok()",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_of_two_closes_shown_on_one_day_the_earlier_is_kept_and_a_close_not_today_is_none",
        "gateway.py",
        "the latest close shown replaces an earlier one",
        (
            "            close = prev[1] if close is None else min(close, prev[1])",
            "            close = prev[1] if close is None else close",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal6_of_two_closes_shown_on_one_day_the_earlier_is_kept_and_a_close_not_today_is_none",
        "gateway.py",
        "a close not after the reading is kept",
        (" and c.next_close > c.timestamp else None", " else None"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal7_a_contradiction_is_not_cleared_after_the_close_while_the_calendar_is_still_wrong",
        "gateway.py",
        "a reading after the close takes back what the clock showed",
        (
            "        if not (c.is_open or close is not None or c.next_open.astimezone(ET).date() == today):\n            return",
            "        if not (c.is_open or close is not None or c.next_open.astimezone(ET).date() == today):\n            self._clock_seen = None\n            return",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal8_a_held_calendar_is_fetched_after_the_protective_work_and_a_first_one_before_it",
        "gateway.py",
        "a held calendar is fetched before the protective work",
        ("            late_fetch = self.calendar is not None", "            late_fetch = False"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal8_a_held_calendar_is_fetched_after_the_protective_work_and_a_first_one_before_it",
        "gateway.py",
        "a first calendar is fetched after the protective work",
        ("            late_fetch = self.calendar is not None", "            late_fetch = True"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal8_the_calendar_read_has_three_seconds_in_all_and_other_reads_keep_their_own",
        "broker/alpaca.py",
        "the calendar read waits as long as any read",
        (
            '{"start": start.isoformat(), "end": end.isoformat()}, timeout=CALENDAR_TIMEOUT',
            '{"start": start.isoformat(), "end": end.isoformat()}',
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal9_the_expiry_rules_and_the_sweep_give_one_answer_when_the_only_later_session_is_the_last_day",
        "gateway.py",
        "the calendar's last day is not looked at",
        ("range(1, (cal.end - today).days + 1)", "range(1, (cal.end - today).days)"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal9_the_expiry_rules_and_the_sweep_give_one_answer_when_the_only_later_session_is_the_last_day",
        "gateway.py",
        "the expiry rules take any expiry after the calendar's last day as today",
        (
            "        return self._expires_today(contract)\n",
            "        return occ_expiry(contract) > self.calendar.end or self._expires_today(contract)\n",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal10_no_calendar_since_the_start_is_paged_at_the_first_failed_fetch_and_resolved_by_a_good_one",
        "gateway.py",
        "no calendar since the start is not paged",
        ('            self._condition("CALENDAR_UNAVAILABLE")', "            pass"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal5_a_calendar_with_no_session_today_is_not_believed_by_the_expiry_job_until_the_clock_is_read",
        "jobs.py",
        "a calendar with no session today is believed without a clock read",
        (
            "    done = gw.dne_sweep(in_time=in_time) if seen or close is not None else None\n",
            "    done = gw.dne_sweep(in_time=in_time)\n",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal5_a_calendar_with_no_session_today_is_not_believed_by_the_expiry_job_until_the_clock_is_read",
        "jobs.py",
        "the clock is not read again at a retry",
        ("        seen = seen or gw.read_clock()\n", ""),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten",
        "gateway.py",
        "a clock that cannot be read throws away the view",
        (
            "            except TransportError:\n                self._clock_failed = True\n",
            "            except TransportError:\n                return None\n",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten",
        "gateway.py",
        "a failed clock read is tried again at every poll",
        (
            "            self._clock_at = self.monotonic()\n            try:\n                clock = self.b.clock()\n",
            "            try:\n                clock = self.b.clock()\n                self._clock_at = self.monotonic()\n",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten",
        "gateway.py",
        "a clock that cannot be read is not paged",
        ('            self._condition("BROKER_CLOCK_UNREADABLE")', "            pass"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten",
        "gateway.py",
        "a clock still down is called cleared on a poll whose account read fails",
        (
            "        if self._clock_failed:  # here, not in `_view`: it holds on a poll whose account read failed too\n",
            "        if self._clock_failed and self.view_fresh() and self.last_view == self.now():\n",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go",
        "gateway.py",
        "an entry is accepted while the broker clock cannot be read",
        (
            '        if not self._clock_fresh():\n            off.append("BROKER_CLOCK_STALE")',
            '        if False:\n            off.append("BROKER_CLOCK_STALE")',
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go",
        "gateway.py",
        "a good read of the broker clock is not kept as one",
        (
            "                self._clock_failed, self._clock_good_at = False, self._clock_at + took",
            "                self._clock_failed, self._clock_good_at = False, self._clock_good_at",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_the_last_good_reading_of_the_broker_clock_is_good_for_ninety_seconds",
        "gateway.py",
        "a good reading of the broker clock never grows old",
        (
            "self._within(self._clock_good_at, CLOCK_STALE_S)",
            "self._clock_good_at is not None",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_after_this_host_s_wall_clock_is_set_back_the_broker_clock_is_read_again_within_thirty_seconds",
        "gateway.py",
        "the thirty seconds between reads of the broker clock run on the wall clock",
        (
            "not 0 <= self.monotonic() - self._clock_at < CLOCK_EVERY_S",
            "self.now().timestamp() - self._clock_at >= CLOCK_EVERY_S",
        ),
        ("            self._clock_at = self.monotonic()\n", "            self._clock_at = self.now().timestamp()\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_a_wall_clock_set_back_is_met_by_the_skew_check_at_the_next_read_and_no_entry_is_accepted",
        "gateway.py",
        "a wall clock set back puts off the read that would find the skew",
        (
            "not 0 <= self.monotonic() - self._clock_at < CLOCK_EVERY_S",
            "self.now().timestamp() - self._clock_at >= CLOCK_EVERY_S",
        ),
        ("            self._clock_at = self.monotonic()\n", "            self._clock_at = self.now().timestamp()\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_a_reading_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says[92-True]",
        "gateway.py",
        "the age of the last good reading runs on the wall clock",
        (
            "self._within(self._clock_good_at, CLOCK_STALE_S)",
            "self._clock_good_at is not None and self.now().timestamp() - self._clock_good_at <= CLOCK_STALE_S",
        ),
        (
            "                self._clock_failed, self._clock_good_at = False, self._clock_at + took",
            "                self._clock_failed, self._clock_good_at = False, self.now().timestamp()",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_an_age_that_reads_as_negative_is_stale_and_the_broker_clock_is_read_at_the_next_poll",
        "gateway.py",
        "an age that reads as negative counts as a young one",
        ("0 <= self.monotonic() - at <= limit", "self.monotonic() - at <= limit"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_an_age_that_reads_as_negative_is_stale_and_the_broker_clock_is_read_at_the_next_poll",
        "gateway.py",
        "a negative time since the last read of the broker clock puts the next read off",
        (
            "not 0 <= self.monotonic() - self._clock_at < CLOCK_EVERY_S",
            "self.monotonic() - self._clock_at >= CLOCK_EVERY_S",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_the_view_of_the_account_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says[12-False-True]",
        "gateway.py",
        "the age of the view runs on the wall clock",
        (
            "self._within(self._view_at, STALE_VIEW_S)",
            "self._view_at is not None and self.now().timestamp() - self._view_at <= STALE_VIEW_S",
        ),
        ("self.now(), self.monotonic()", "self.now(), self.now().timestamp()"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_the_view_of_the_account_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says[32-False-False]",
        "gateway.py",
        "the age of the last snapshot runs on the wall clock",
        (
            "self._within(self._view_at, SNAPSHOT_MAX_AGE_S)",
            "self._view_at is not None and self.now().timestamp() - self._view_at <= SNAPSHOT_MAX_AGE_S",
        ),
        ("self.now(), self.monotonic()", "self.now(), self.now().timestamp()"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_the_last_good_reading_of_the_broker_clock_is_good_for_ninety_seconds",
        "gateway.py",
        "a reading of the broker clock is old at ninety seconds",
        (
            "self._within(self._clock_good_at, CLOCK_STALE_S)",
            "self._within(self._clock_good_at, CLOCK_STALE_S - 0.001)",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go",
        "gateway.py",
        "a failed read of the broker clock leaves entries on",
        ("        return not self._clock_failed and self._within(", "        return self._within("),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed",
        "gateway.py",
        "a reading that finds the market shut is not kept",
        ("        self._note_shut(today, c)\n", ""),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed",
        "gateway.py",
        "a market found shut inside the calendar's session contradicts nothing",
        (
            "        if self._shut_in_session() is not None:\n            return True",
            "        if self._shut_in_session() is not None:\n            pass",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed",
        "gateway.py",
        "a market found shut does not bring the close forward",
        ("            close = min(close, shut)\n", "            pass\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session",
        "gateway.py",
        "a shut reading before the open or after the close contradicts the calendar",
        ("        return shut[1] if s.open <= shut[1] < s.close else None", "        return shut[1]"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session",
        "gateway.py",
        "a shut reading at the calendar's close contradicts it",
        ("s.open <= shut[1] < s.close", "s.open <= shut[1] <= s.close"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session",
        "gateway.py",
        "a shut reading at the calendar's open does not contradict it",
        ("s.open <= shut[1] < s.close", "s.open < shut[1] < s.close"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session",
        "gateway.py",
        "a later reading of an open market does not take a shut one back",
        (
            "        if c.is_open:\n            self._clock_shut = None\n",
            "        if c.is_open:\n",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_clock_down_from_before_the_open_until_after_an_unknown_early_close",
        "gateway.py",
        "a reading that finds the market shut is not kept",
        ("        self._note_shut(today, c)\n", ""),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one",
        "gateway.py",
        "one shut reading inside the session moves the close, and the book is sold on it",
        ("self._clock_today(), self._shut_in_session(confirmed=True)", "self._clock_today(), self._shut_in_session()"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one",
        "gateway.py",
        "a shut reading is confirmed at once",
        (
            "            self._clock_shut = (today, c.timestamp, self.monotonic(), False)",
            "            self._clock_shut = (today, c.timestamp, self.now(), True)",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_two_shut_readings_thirty_seconds_apart_flatten",
        "gateway.py",
        "a shut reading is never confirmed",
        (
            "            self._clock_shut = (today, prev[1], prev[2], True)",
            "            self._clock_shut = (today, prev[1], prev[2], False)",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed",
        "gateway.py",
        "a shut reading is never confirmed",
        (
            "            self._clock_shut = (today, prev[1], prev[2], True)",
            "            self._clock_shut = (today, prev[1], prev[2], False)",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_two_shut_readings_thirty_seconds_apart_flatten",
        "gateway.py",
        "the confirmed close is the second reading's time",
        (
            "            self._clock_shut = (today, prev[1], prev[2], True)",
            "            self._clock_shut = (today, c.timestamp, prev[2], True)",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock",
        "gateway.py",
        "the same answer read again confirms itself",
        (
            "        elif min((c.timestamp - prev[1]).total_seconds(), self.monotonic() - prev[2]) >= SHUT_CONFIRM_S:",
            "        elif self.monotonic() - prev[2] >= SHUT_CONFIRM_S:",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock",
        "gateway.py",
        "a second reading confirms however soon it comes",
        (
            "        elif min((c.timestamp - prev[1]).total_seconds(), self.monotonic() - prev[2]) >= SHUT_CONFIRM_S:",
            "        elif (c.timestamp - prev[1]).total_seconds() >= SHUT_CONFIRM_S:",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock",
        "gateway.py",
        "the thirty seconds count from the latest shut reading",
        (
            "            self._clock_shut = (today, prev[1], prev[2], True)",
            "            self._clock_shut = (today, prev[1], prev[2], True)\n        else:\n            self._clock_shut = (today, prev[1], self.monotonic(), False)",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_jump_of_this_host_s_clock_with_broker_stamps_close_together_confirms_nothing",
        "gateway.py",
        "a later stamp, however close, confirms once this host's clock is thirty seconds on",
        (
            "        elif min((c.timestamp - prev[1]).total_seconds(), self.monotonic() - prev[2]) >= SHUT_CONFIRM_S:",
            "        elif c.timestamp > prev[1] and self.monotonic() - prev[2] >= SHUT_CONFIRM_S:",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_host_clock_that_steps_back_does_not_delay_the_confirmation",
        "gateway.py",
        "the host half of the thirty seconds is measured on the wall clock",
        (
            "            self._clock_shut = (today, c.timestamp, self.monotonic(), False)",
            "            self._clock_shut = (today, c.timestamp, self.now().timestamp(), False)",
        ),
        (
            "self.monotonic() - prev[2]) >= SHUT_CONFIRM_S:",
            "self.now().timestamp() - prev[2]) >= SHUT_CONFIRM_S:",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_sweep_opened_again_by_an_open_reading_has_its_whole_retry_window",
        "gateway.py",
        "a sweep opened again keeps the retry window of the sweep done off the capped close",
        (
            "                self._dne_done = self._dne_capped = self._dne_first = None",
            "                self._dne_done = self._dne_capped = None",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one",
        "gateway.py",
        "a shut reading of an earlier run of them is confirmed by one after an open reading",
        ("        if c.is_open:\n            self._clock_shut = None\n", "        if c.is_open:\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading",
        "gateway.py",
        "a sweep done off a shut-capped close stays done after an open reading",
        (
            "                self._dne_done = self._dne_capped = self._dne_first = None",
            "                self._dne_capped = self._dne_first = None",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading",
        "gateway.py",
        "a sweep done off a shut-capped close is not remembered as such",
        (
            "            self._dne_capped = day if early and self._shut_in_session(confirmed=True) is not None else None",
            "            self._dne_capped = None",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading",
        "gateway.py",
        "a sweep done at its own time is opened again by an open reading",
        (
            "            self._dne_capped = day if early and self._shut_in_session(confirmed=True) is not None else None",
            "            self._dne_capped = day",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_a_stale_broker_clock_is_among_the_codes_an_engine_and_the_health_document_show",
        "gateway.py",
        "an engine is not shown that the broker clock is stale",
        ('*(() if self._clock_fresh() else ("BROKER_CLOCK_STALE",))', "*()"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_a_stale_broker_clock_is_among_the_codes_an_engine_and_the_health_document_show",
        "gateway.py",
        "the health document has no check of the broker clock",
        ('                ("broker_clock", self._clock_fresh(), "BROKER_CLOCK_STALE"),\n', ""),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal14_a_later_fetch_with_a_later_close_for_today_does_not_move_the_close",
        "gateway.py",
        "a later fetch moves today's close later",
        ("        return s if s.close <= kept.close else dataclasses.replace(s, close=kept.close)", "        return s"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal14_a_later_fetch_with_a_later_close_for_today_does_not_move_the_close",
        "gateway.py",
        "a session kept for one day answers for the next",
        (
            "        return kept[1] if kept is not None and kept[0] == self.ny_date() else None",
            "        return kept[1] if kept is not None else None",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal14_a_later_fetch_with_an_earlier_close_for_today_is_learned",
        "gateway.py",
        "an earlier close in a later fetch is not learned",
        (
            "        return s if s.close <= kept.close else dataclasses.replace(s, close=kept.close)",
            "        return kept",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal14_a_later_fetch_without_today_s_session_keeps_the_close_and_allows_no_entry",
        "gateway.py",
        "a later fetch takes today's session away",
        ("            return s if kept is None else kept\n", "            return s\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal14_a_later_fetch_without_today_s_session_keeps_the_close_and_allows_no_entry",
        "gateway.py",
        "two calendars that do not agree about today still allow an entry",
        (" and not self._session_withdrawn()", ""),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal14_a_fetch_that_does_not_cover_today_never_replaces_a_calendar_that_does",
        "gateway.py",
        "a fetch that does not cover today replaces a calendar that does",
        (
            "            fresh = None  # P-CAL 14: a calendar that covers today is never replaced by one that does not",
            "            pass",
        ),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal15_the_clock_read_has_the_calendar_s_three_seconds",
        "broker/alpaca.py",
        "the clock read waits as long as any other read",
        ('        c = self._read("/v2/clock", timeout=CALENDAR_TIMEOUT)', '        c = self._read("/v2/clock")'),
    ),
]
# ---- P-N2: the broker clock's close for the protective rules when no calendar has a session today ---------------
BREAKS += [
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_with_no_calendar_every_trade_is_flat_by_the_broker_clocks_close_minus_10_minutes",
        "gateway.py",
        "with no calendar there is no close",
        ("            return self._clock_close()\n", "            return None\n"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_with_no_calendar_every_option_is_flat_75_minutes_before_the_broker_clocks_close",
        "gateway.py",
        "with no calendar there is no close",
        ("            return self._clock_close()\n", "            return None\n"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close",
        "gateway.py",
        "the poll's sweep never goes by the date",
        ("        done = self.dne_sweep(by_date=self._session() is None)", "        done = self.dne_sweep()"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close",
        "gateway.py",
        "on the clock's close every option held is instructed",
        (
            "            if by_date and self._session() is None:\n                pick = self._expires_on_this_date\n",
            "            if by_date and self._session() is None:\n                pick = bool\n",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close",
        "gateway.py",
        "a symbol whose expiry cannot be read is passed over",
        (
            "            expiry = occ_expiry(contract)\n        except FailClosedError:\n            return True",
            "            expiry = occ_expiry(contract)\n        except FailClosedError:\n            return False",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again",
        "gateway.py",
        "every refused instruction of a sweep is a page of its own",
        ('                    self._page_once("DNE_REFUSED")', '                    self.page("DNE_REFUSED")'),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_job_s_sweep_with_no_calendar_is_still_a_failed_try",
        "gateway.py",
        "any sweep with no calendar goes by the date",
        ("            if by_date and self._session() is None:", "            if self._session() is None:"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_job_s_sweep_with_no_calendar_is_still_a_failed_try",
        "gateway.py",
        "a sweep asked to go by the date does so even with today's session in the calendar",
        ("            if by_date and self._session() is None:", "            if by_date:"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_broker_clocks_close_never_allows_an_entry",
        "gateway.py",
        "a broker clock reading stands in for the calendar",
        (
            "        return self._covers_today() and not self._clock_contradicts()",
            "        return (self._covers_today() and not self._clock_contradicts()) or self._clock is not None",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day",
        "gateway.py",
        "a shut market's next close is kept",
        ("        if c.is_open and own is not None:", "        if own is not None:"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day",
        "gateway.py",
        "of two closes the later reading's is kept",
        ("own if was is None else min(own, was)", "own"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day",
        "gateway.py",
        "the kept close outlives the New York day",
        (
            "        kept = self._clock_open\n        return kept[1] if kept is not None and kept[0] == self.ny_date() else None",
            "        kept = self._clock_open\n        return kept[1] if kept is not None else None",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_clock_that_stops_answering_at_15_40_does_not_cancel_the_session_end_flatten",
        "gateway.py",
        "with no calendar there is no close",
        ("            return self._clock_close()\n", "            return None\n"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_clock_that_stops_answering_at_15_40_does_not_cancel_the_session_end_flatten",
        "gateway.py",
        "a clock that can no longer be read takes the kept close back",
        (
            "        kept = self._clock_open\n",
            "        kept = self._clock_open if not self._clock_failed else None\n",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_calendar_with_today_s_session_is_never_replaced_by_the_clock_and_a_calendar_that_answers_ends_it",
        "gateway.py",
        "the kept close is read even when the calendar has today's session",
        (
            "        if s is None:\n            return self._clock_close()\n",
            "        if s is None or self._clock_close() is not None:\n            return self._clock_close()\n",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_on_the_clock_s_close_a_contract_dated_before_the_next_open_expires_today",
        "gateway.py",
        "on the clock's close only a contract dated today expires today",
        (
            "        return bool(expiry == today or (nxt is not None and today < expiry < nxt))",
            "        return bool(expiry == today)",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_on_the_clock_s_close_a_contract_dated_before_the_next_open_expires_today",
        "gateway.py",
        "a contract dated on the next open's day expires today",
        ("today < expiry < nxt", "today < expiry <= nxt"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_on_the_clock_s_close_a_contract_dated_before_the_next_open_expires_today",
        "gateway.py",
        "the next open a reading gave outlives the New York day",
        (
            "        return kept[2] if kept is not None and kept[0] == self.ny_date() else None",
            "        return kept[2] if kept is not None else None",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again",
        "gateway.py",
        "a sweep with a refused instruction is done for the day",
        ("            return None if refused else due  #", "            return due  #"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again",
        "gateway.py",
        "a later try instructs again what was already instructed",
        ("                if contract in told:\n                    continue\n", ""),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again",
        "gateway.py",
        "nothing is paged as sent until the whole sweep has succeeded",
        (
            '        if self._told_today():\n            self._page_once("DNE_SENT")\n        if done is not None:\n            self._dne_done = day\n',
            '        if done is not None:\n            self._dne_done = day\n            if done:\n                self._page_once("DNE_SENT")\n',
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_do_not_exercise_refused_for_the_whole_retry_window_is_paged_as_a_failed_sweep",
        "gateway.py",
        "a sweep with a refused instruction is done for the day",
        ("            return None if refused else due  #", "            return due  #"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_with_no_reading_of_an_open_market_nothing_is_flattened_on_the_clock",
        "gateway.py",
        "a shut market's next close is kept",
        ("        if c.is_open and own is not None:", "        if own is not None:"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_reading_before_the_open_gives_no_close_to_act_on",
        "gateway.py",
        "a shut market's next close is kept",
        ("        if c.is_open and own is not None:", "        if own is not None:"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_expiry_job_answers_ok_once_the_poll_s_own_sweep_has_succeeded_today",
        "jobs.py",
        "the job fails although the poll's own sweep has succeeded",
        ("        if gw.swept_today():\n            return OK", "        if False:\n            return OK"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_expiry_job_answers_ok_once_the_poll_s_own_sweep_has_succeeded_today",
        "gateway.py",
        "a finished sweep is not marked for the job",
        ("                self._mark_swept(day)\n", "                pass\n"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_swept_mark_is_written_whole_or_not_at_all",
        "gateway.py",
        "the swept mark is written in place, a piece at a time",
        (
            '            tmp.write_text(day.isoformat() + "\\n", encoding="utf-8")\n            tmp.replace(self.data_dir / "dne_swept")',
            '            (self.data_dir / "dne_swept").write_text(day.isoformat() + "\\n", encoding="utf-8")',
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_sweep_done_off_a_close_only_shut_readings_gave_is_not_marked_as_the_day_s",
        "gateway.py",
        "a sweep done off a close only shut readings gave is marked for the job as the day's",
        ("            if self._dne_capped is None:\n", "            if True:\n"),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_expiry_job_answers_ok_once_the_poll_s_own_sweep_has_succeeded_today",
        "gateway.py",
        "another day's finished sweep counts for today",
        (".strip() == self.ny_date().isoformat()", '.strip() != ""'),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_do_not_exercise_refused_for_the_whole_retry_window_is_paged_as_a_failed_sweep",
        "gateway.py",
        "a sweep given up after the retry window is marked as finished",
        (
            '            self._dne_done = day\n            self._page_once("DNE_SWEEP_FAILED")',
            '            self._dne_done = day\n            self._mark_swept(day)\n            self._page_once("DNE_SWEEP_FAILED")',
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_the_job_s_clock_read_is_made_under_the_gateway_lock",
        "gateway.py",
        "the job's clock read is made without the gateway lock",
        (
            "        with self.lock:\n            try:\n                self._note_clock(self.b.clock())",
            "        with contextlib.nullcontext():\n            try:\n                self._note_clock(self.b.clock())",
        ),
    ),
    b(
        "P-N2",
        "unit/test_broker_close.py::test_pn2_a_flatten_waiting_on_an_unknown_halt_state_has_its_last_call_five_minutes_before_the_clock_s_close",
        "gateway.py",
        "with no calendar there is no close",
        ("            return self._clock_close()\n", "            return None\n"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_failed_sweep_is_paged_two_minutes_after_its_first_try_wherever_the_wall_clock_is_set[step0]",
        "gateway.py",
        "the sweep's retry window runs on the wall clock: set back, the page is late",
        (
            "not 0 <= self.monotonic() - first[1] < DNE_RETRY_WINDOW_S",
            "(self.now() - first[2]).total_seconds() >= DNE_RETRY_WINDOW_S",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_failed_sweep_is_paged_two_minutes_after_its_first_try_wherever_the_wall_clock_is_set[step2]",
        "gateway.py",
        "the sweep's retry window runs on the wall clock: set forward, the tries end early",
        (
            "not 0 <= self.monotonic() - first[1] < DNE_RETRY_WINDOW_S",
            "(self.now() - first[2]).total_seconds() >= DNE_RETRY_WINDOW_S",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_sweep_begun_is_tried_again_and_sent_after_the_wall_clock_is_set_back_before_its_time",
        "gateway.py",
        "a wall clock set back before the sweep's time stops the tries it began",
        (" and not (first is not None and self.now() < first[2]):", ":"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_time_since_the_first_try_that_reads_as_negative_ends_the_tries_and_pages",
        "gateway.py",
        "a negative time since the first try keeps the sweep trying with no page",
        (
            "not 0 <= self.monotonic() - first[1] < DNE_RETRY_WINDOW_S",
            "self.monotonic() - first[1] >= DNE_RETRY_WINDOW_S",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_before_its_time_no_sweep_is_begun_whatever_the_monotonic_clock_reads",
        "gateway.py",
        "the sweep is begun before its time",
        ("        if self.now() < close - self.lim.option_dne_before_close and not (", "        if False and not ("),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_failed_entitlement_reads_turn_entries_off_ninety_seconds_on_wherever_the_wall_clock_is_set[step1-90-True]",
        "gateway.py",
        "the entitlement window runs on the wall clock: set back, entries stay on",
        ("            self._ent_first = self.monotonic()\n", "            self._ent_first = self.now().timestamp()\n"),
        (
            "not 0 <= self.monotonic() - self._ent_first < ENTITLEMENT_WINDOW_S",
            "self.now().timestamp() - self._ent_first >= ENTITLEMENT_WINDOW_S",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_failed_entitlement_reads_turn_entries_off_ninety_seconds_on_wherever_the_wall_clock_is_set[step4-60-False]",
        "gateway.py",
        "the entitlement window runs on the wall clock: set forward, entries go off early",
        ("            self._ent_first = self.monotonic()\n", "            self._ent_first = self.now().timestamp()\n"),
        (
            "not 0 <= self.monotonic() - self._ent_first < ENTITLEMENT_WINDOW_S",
            "self.now().timestamp() - self._ent_first >= ENTITLEMENT_WINDOW_S",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_time_since_the_first_failed_entitlement_read_that_reads_as_negative_turns_entries_off",
        "gateway.py",
        "a negative time since the first failed entitlement read leaves entries on",
        (
            "not 0 <= self.monotonic() - self._ent_first < ENTITLEMENT_WINDOW_S",
            "self.monotonic() - self._ent_first >= ENTITLEMENT_WINDOW_S",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_is_not_taken_as_lost_while_the_exit_still_asks_and_its_repeats_are_refused[90]",
        "oms/manager.py",
        "a cancel is taken as lost while the exit still asks and its repeats are refused",
        ("            self._asked_at.pop(t.stop_broker_id, None)\n", "            pass\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-40]",
        "oms/manager.py",
        "a later exit asks for a new stop's cancel without holding its calls",
        (
            "        if not self.s.reserve(t.trade_id, need) and not (asked_before and self.s.holding(t.trade_id) >= 2):",
            "        if not t.exit_hold_stop and not self.s.reserve(t.trade_id, need):",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_move_s_cancel_goes_out_on_a_call_the_trade_holds_when_the_windows_fill_after_its_read",
        "oms/manager.py",
        "the stop's cancel in a move is not made on the calls the trade holds",
        (
            "        with self.s.spending(t.trade_id, RESIZE_CALLS):  # the read before the cancel never uses those three\n",
            "        with contextlib.nullcontext():\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[0-False]",
        "oms/sender.py",
        "the sender cancels a trade's stop with nothing held",
        ("        return int(budget.held(owner)) >= RESIZE_CALLS\n", "        return True\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[2-False]",
        "oms/sender.py",
        "the sender cancels a trade's stop with one call short of the three",
        (
            "        return int(budget.held(owner)) >= RESIZE_CALLS\n",
            "        return int(budget.held(owner)) >= RESIZE_CALLS - 1\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[3-True]",
        "oms/sender.py",
        "the sender holds back a stop whose trade holds exactly the three",
        (
            "        return int(budget.held(owner)) >= RESIZE_CALLS\n",
            "        return int(budget.held(owner)) > RESIZE_CALLS\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[3-True]",
        "oms/sender.py",
        "a stop whose cancel is already out is held back when asked again",
        (
            "        if budget is None or owner is None or broker_id in self.cancel_asked:\n",
            "        if budget is None or owner is None:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[0-False]",
        "oms/manager.py",
        "a closed trade still counts as the owner of its old stop",
        ("if t.active and t.stop_broker_id == broker_id), None)", "if t.stop_broker_id == broker_id), None)"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held[5-True]",
        "reconcile/poll.py",
        "reconcile cancels a trade's stop without holding the calls that rest it again",
        ("            if owner is not None and not oms.s.reserve(owner, RESIZE_CALLS):\n", "            if False:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held[5-False]",
        "reconcile/poll.py",
        "a cancel reconcile could not send keeps the calls held for it",
        (
            "            elif owner is not None and not had and o.id not in oms.s.cancel_asked:\n",
            "            elif False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held[5-True]",
        "reconcile/poll.py",
        "reconcile's cancel of a trade's stop is not made on the calls the trade holds",
        (
            "            with oms.s.spending(owner, RESIZE_CALLS) if owner is not None else nullcontext():\n",
            "            with nullcontext():\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held[halt]",
        "oms/manager.py",
        "an exit asked into a halt starts the wait of a lost cancel again at every poll",
        (
            "        q = self._quote(t)\n        if halt_unknown_ok and q is not None",
            "        self._still_asks(t)\n        q = self._quote(t)\n        if halt_unknown_ok and q is not None",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held[read]",
        "oms/manager.py",
        "a position read that failed at the broker starts the wait of a lost cancel again",
        ('            if e.args[:1] == ("RATE_BUDGET",):\n', "            if True:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held[shortfall]",
        "oms/manager.py",
        "an exit for lots the account does not show starts the wait of a lost cancel again",
        (
            '            self._tpage(t, "EXIT_POSITION_SHORTFALL")\n            self.note(t, "EXIT_POSITION_SHORTFALL")\n            return False\n        stop_id = t.stop_broker_id\n',
            '            self._still_asks(t)\n            self._tpage(t, "EXIT_POSITION_SHORTFALL")\n            self.note(t, "EXIT_POSITION_SHORTFALL")\n            return False\n        stop_id = t.stop_broker_id\n',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_cancel_is_not_taken_as_lost_while_the_exit_still_asks_and_its_repeats_are_refused[90]",
        "oms/manager.py",
        "an exit held from its cancel by the rate budget does not start the cancel's wait again",
        ('            if e.args[:1] == ("RATE_BUDGET",):\n', "            if False:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_reconcile_gives_back_only_calls_it_held_itself_for_a_cancel_that_was_not_asked[refused]",
        "reconcile/poll.py",
        "reconcile gives back calls the trade held before it",
        (
            "            elif owner is not None and not had and o.id not in oms.s.cancel_asked:\n",
            "            elif owner is not None and o.id not in oms.s.cancel_asked:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_reconcile_gives_back_only_calls_it_held_itself_for_a_cancel_that_was_not_asked[lost]",
        "reconcile/poll.py",
        "reconcile gives back the calls held for a cancel whose answer was lost",
        (
            "            elif owner is not None and not had and o.id not in oms.s.cancel_asked:\n",
            "            elif owner is not None and not had:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_move_that_sent_no_cancel_gives_back_only_the_calls_it_held_itself[0]",
        "oms/manager.py",
        "a move that sent no cancel keeps the calls it held",
        ("        if not cancelled and not had and not self._cancel_asked(stop_id):\n", "        if False:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_move_that_sent_no_cancel_gives_back_only_the_calls_it_held_itself[4]",
        "oms/manager.py",
        "a move that sent no cancel gives back calls the trade held before it",
        (
            "        if not cancelled and not had and not self._cancel_asked(stop_id):\n",
            "        if not cancelled and not self._cancel_asked(stop_id):\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_move_s_cancel_goes_out_on_a_call_the_trade_holds_when_the_windows_fill_after_its_read",
        "oms/manager.py",
        "a move gives back the calls held for a cancel that is out",
        (
            "        if not cancelled and not had and not self._cancel_asked(stop_id):\n",
            "        if not cancelled and not had:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_is_moved_only_with_its_cancel_the_read_and_the_new_stop_held[6]",
        "oms/manager.py",
        "a stop is moved with room for its cancel but not for the reads around it",
        (
            "        if fresh and not (self.s.budget_room(room) and self.s.reserve(t.trade_id, RESIZE_CALLS)):\n",
            "        if fresh and not self.s.reserve(t.trade_id, RESIZE_CALLS):\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_is_moved_only_with_its_cancel_the_read_and_the_new_stop_held[7]",
        "oms/manager.py",
        "a stop is moved without holding its cancel, the read and the new stop first",
        (
            "        if fresh and not (self.s.budget_room(room) and self.s.reserve(t.trade_id, RESIZE_CALLS)):\n",
            "        if fresh and not self.s.budget_room(room):\n",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[110.0-exit]",
        "gateway.py",
        "an exit with no lease held is answered accepted with the lots still held",
        (
            '            self.lease.assert_may_reduce()\n            if intent["reason_code"] == "DNE_EXPIRY"',
            '            if intent["reason_code"] == "DNE_EXPIRY"',
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[2.0-exit]",
        "lease/lease.py",
        "a renewal the store could not be reached for ends the lease this gateway holds",
        ("            if started >= self._held_until:\n", "            if True:\n"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[40.0-flatten]",
        "lease/lease.py",
        "a renewal the store could not be reached for ends the lease this gateway holds",
        ("            if started >= self._held_until:\n", "            if True:\n"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[110.0-exit]",
        "lease/lease.py",
        "a lease that has run out with the store down is still shown as held",
        ("            if started >= self._held_until:\n", "            if started > self._held_until:\n"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_lease_the_store_refuses_ends_this_gateway_s_own_at_once[holder-down]",
        "lease/lease.py",
        "a lease the store refused still allows risk reduction while the store is down",
        (
            "        if h is None:\n            self.token = None\n            return False",
            "        if h is None:\n            return False",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_entries_stay_off_while_the_lease_store_cannot_be_reached",
        "lease/lease.py",
        "an entry is sent on a lease the store does not show",
        ('            raise LeaseError("LEASE_STORE_UNREACHABLE") from e\n', "            return\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again",
        "oms/manager.py",
        "a stop move held back for the budget is forgotten",
        (
            '                t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))\n                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", new_stop)\n',
            '                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", new_stop)\n',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again",
        "oms/manager.py",
        "no poll makes a stop move that was held back",
        ("            self._move_remembered(t, positions, open_orders)\n", ""),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again",
        "oms/manager.py",
        "a held-back stop move is noted again at every poll",
        (
            "            if not again:\n                self._wait_starts(t)\n                t.stop_deferred = max(new_stop",
            "            if True:\n                self._wait_starts(t)\n                t.stop_deferred = max(new_stop",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_of_two_stop_levels_asked_while_the_move_is_held_back_the_higher_is_the_one_rested[0.75-0.75]",
        "oms/manager.py",
        "a higher stop level asked while a move is held back is not taken",
        (
            '                t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))\n                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", new_stop)\n',
            '                t.stop_deferred = t.stop_deferred or new_stop\n                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", new_stop)\n',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_of_two_stop_levels_asked_while_the_move_is_held_back_the_higher_is_the_one_rested[0.25-0.50]",
        "oms/manager.py",
        "a lower stop level asked later takes the place of the remembered one",
        (
            '                t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))\n                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", new_stop)\n',
            '                t.stop_deferred = new_stop\n                self.note(t, "STOP_MOVE_DEFERRED_BUDGET", new_stop)\n',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_move_held_back_is_dropped_when_the_trade_is_closed[stop_filled]",
        "oms/manager.py",
        "a closed trade keeps a stop level remembered",
        (
            '        t.stop_deferred, t.stop_move_cancel = None, ""  # a closed trade has no stop to raise\n',
            '        t.stop_move_cancel = ""\n',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_waits_while_the_trade_is_exiting",
        "oms/manager.py",
        "a remembered stop move cancels the stop of a trade that is exiting",
        ('        if t.state != "open":\n            return "NOT_OPEN"\n', ""),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_whose_cancel_is_out_is_not_asked_again_and_rests_when_it_lands",
        "oms/manager.py",
        "a stop whose cancel is out is cancelled again at every poll for the remembered level",
        (
            "        if not t.stop_broker_id or self._cancel_asked(t.stop_broker_id):\n            return\n        now = self.now()\n",
            "        if not t.stop_broker_id:\n            return\n        now = self.now()\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_the_broker_removed_while_its_move_waits_for_the_budget_is_missing",
        "oms/manager.py",
        "a stop the broker ended while a move was held back is not paged as missing",
        (
            "            and not (t.stop_move_cancel and t.stop_move_cancel == t.stop_broker_id)\n",
            "            and t.stop_deferred is None\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends[True]",
        "oms/manager.py",
        "a move's cancel that lands after it was taken as lost is paged as a missing stop",
        (
            "            and not (t.stop_move_cancel and t.stop_move_cancel == t.stop_broker_id)\n",
            "            and not self._cancel_asked(t.stop_move_cancel)\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends[False]",
        "oms/manager.py",
        "the stop a move asked to cancel is not kept with the trade",
        (
            "            if self._cancel_asked(stop_id):\n                t.stop_move_cancel = stop_id",
            "            if False:\n                t.stop_move_cancel = stop_id",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_the_broker_removed_after_a_move_whose_read_failed_is_missing",
        "oms/manager.py",
        "a move that asked no cancel marks the stop as cancelled by this gateway",
        (
            "            if self._cancel_asked(stop_id):\n                t.stop_move_cancel = stop_id",
            "            if True:\n                t.stop_move_cancel = stop_id",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends[False]",
        "oms/manager.py",
        "the mark of a cancelled stop outlives the stop that rests again",
        (
            '        t.stop_move_cancel = ""\n        t.stop_move_tries, t.stop_move_retry_at = 0, ""\n',
            '        t.stop_move_tries, t.stop_move_retry_at = 0, ""\n',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_move_held_back_is_still_made_after_a_restart",
        "oms/manager.py",
        "a stop move held back is forgotten by a new process",
        ("            self._move_remembered(t, positions, open_orders)\n", ""),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_waits_through_an_exit_s_hold_and_is_made_after_it",
        "oms/manager.py",
        "a remembered stop move cancels the stop an exit holds back",
        ("        if t.stop_deferred is None or self._hold_active(t):\n", "        if t.stop_deferred is None:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_mark_set_by_a_remembered_move_is_on_disk_and_holds_through_a_restart",
        "oms/manager.py",
        "the mark a remembered move sets is not written to the trade's file",
        (
            "            self._waits(t, requester)\n            self.save(t)\n",
            "            self._waits(t, requester)\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_mark_of_a_lost_cancel_goes_when_the_stop_is_read_resting_again",
        "oms/manager.py",
        "the mark of a lost cancel stays on a stop that is read resting again",
        ("                self._lost_cancels.add(cur.id)\n", ""),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_mark_of_a_lost_cancel_goes_when_the_stop_is_read_resting_again",
        "oms/manager.py",
        "the mark taken off is left in the trade's file",
        (
            '            t.stop_move_cancel = ""\n            self.save(t)\n        if cur is not None and statuses.is_resting_protection(cur) and self._cancel_overdue(cur.id):\n',
            '            t.stop_move_cancel = ""\n        if cur is not None and statuses.is_resting_protection(cur) and self._cancel_overdue(cur.id):\n',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_new_process_keeps_the_mark_of_a_cancel_that_is_out_while_the_stop_reads_as_resting",
        "oms/manager.py",
        "a new process takes the mark off a stop whose cancel is still out",
        ("            and cur.id in self._lost_cancels\n", ""),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_level_at_or_above_the_bid_is_dropped_without_a_cancel[19.40-False]",
        "oms/manager.py",
        "a stop is cancelled for a remembered level the market has passed",
        (
            "        if self._passed(t, t.stop_deferred):\n            self._drop_level(t)  # a stop there would be refused",
            "        if False:\n            self._drop_level(t)  # a stop there would be refused",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_level_at_or_above_the_bid_is_dropped_without_a_cancel[19.50-False]",
        "oms/manager.py",
        "a remembered level equal to the bid is still tried",
        ("            return level >= q.bid\n", "            return level > q.bid\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_with_no_bid_a_remembered_level_is_held_against_the_last_price_known",
        "oms/manager.py",
        "with no bid the last price known is not looked at",
        ("        return last is not None and level >= last[0]\n", "        return False\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_put_back_after_its_cancel_landed_is_not_rested_at_a_level_the_market_has_passed[bid_below]",
        "oms/manager.py",
        "a stop put back after its cancel rests at a level the market has passed",
        ("        if t.stop_deferred is not None and self._passed(t, t.stop_deferred):\n", "        if False:\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_put_back_after_its_cancel_landed_is_not_rested_at_a_level_the_market_has_passed[none_and_refused]",
        "oms/manager.py",
        "a remembered level the broker refuses is tried again and counts towards giving up",
        (
            "            if t.stop_deferred is not None:\n                # a remembered level the broker",
            "            if False:\n                # a remembered level the broker",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads",
        "oms/manager.py",
        "a cancel the broker did not take is followed by its confirmation reads",
        (
            "        if not self.s.cancel(t.stop_broker_id) and not self._cancel_asked(t.stop_broker_id):\n            return False",
            "        self.s.cancel(t.stop_broker_id)\n        if False:\n            return False",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_whose_cancel_is_not_taken_waits_longer_each_time",
        "oms/manager.py",
        "a remembered stop move is tried at every poll",
        (
            "        if t.stop_move_retry_at and now < dt.datetime.fromisoformat(t.stop_move_retry_at):\n",
            "        if False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_whose_cancel_is_not_taken_waits_longer_each_time",
        "oms/manager.py",
        "the wait of a remembered stop move does not grow",
        ("2 ** (t.stop_move_tries - 1)", "1"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_wait_of_a_remembered_stop_move_is_sixty_seconds_at_most",
        "oms/manager.py",
        "the wait of a remembered stop move has no upper end",
        (
            "                wait = min(MOVE_BACKOFF_S * 2 ** (t.stop_move_tries - 1), MOVE_BACKOFF_MAX_S)\n",
            "                wait = MOVE_BACKOFF_S * 2 ** (t.stop_move_tries - 1)\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_stop_cancels",
        "oms/manager.py",
        "refused stop cancels and their reads leave a kill flatten no room",
        (
            "        if not self.s.cancel(t.stop_broker_id) and not self._cancel_asked(t.stop_broker_id):\n            return False",
            "        self.s.cancel(t.stop_broker_id)\n        if False:\n            return False",
        ),
        (
            "        if t.stop_move_retry_at and now < dt.datetime.fromisoformat(t.stop_move_retry_at):\n",
            "        if False:\n",
        ),
        (
            "        room = EXIT_CALLS * (1 + len(self.active())) if again else EXIT_CALLS\n",
            "        room = EXIT_CALLS\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_is_tried_only_with_room_left_for_a_flatten_of_every_trade[13-False]",
        "oms/manager.py",
        "a remembered stop move is tried with no room left for a flatten",
        (
            "        room = EXIT_CALLS * (1 + len(self.active())) if again else EXIT_CALLS\n",
            "        room = EXIT_CALLS\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_no_remembered_stop_move_is_tried_for_a_minute_after_a_flatten_was_asked",
        "oms/manager.py",
        "a remembered stop move is tried while flattens are asked",
        ("        self._flatten_at = self.now()\n", ""),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_reads_and_cancels_nothing_while_another_writer_has_the_lease",
        "oms/manager.py",
        "a remembered stop move reads for a cancel the lease would refuse",
        (
            "            self.s.lease.assert_may_reduce()\n        except Exception:  # noqa: BLE001 — no writer's right",
            "            pass\n        except Exception:  # noqa: BLE001 — no writer's right",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]",
        "oms/manager.py",
        "a protect answered deferred is not kept with the trade",
        ("            self._waits(t, requester)\n            self.save(t)\n", "            self.save(t)\n"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]",
        "oms/manager.py",
        "a remembered level that is dropped leaves its intent waiting",
        (
            '        self._moves_ended(t, "STOP_MOVE_REFUSED")\n        self.note(t, "STOP_MOVE_REFUSED", level)\n',
            '        self.note(t, "STOP_MOVE_REFUSED", level)\n',
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.99-accepted-codes0]",
        "oms/manager.py",
        "a stop rested at the remembered level leaves its intent waiting",
        (
            '            t.stop_price, t.stop_deferred = price, None\n            self._moves_ended(t, "MOVED")\n',
            "            t.stop_price, t.stop_deferred = price, None\n",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]",
        "gateway.py",
        "the intent does not show that its stop move was refused later",
        ('        return Result("refused", [end]) if end else None\n', "        return None\n"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.99-accepted-codes0]",
        "gateway.py",
        "the intent does not show that its stop move was made later",
        ('        if end == "MOVED":\n', "        if False:\n"),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]",
        "gateway.py",
        "a protect posted again after its move ended is answered as still held back",
        (
            "            if end is not None:\n                return end  # a stop move that was held back",
            "            if False:\n                return end  # a stop move that was held back",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.99-accepted-codes0]",
        "gateway.py",
        "the intent's view does not show how its move ended",
        ("                res = self._move_end(intent_id) or res\n", "                pass\n"),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_quote_with_no_bid_says_nothing_of_whether_the_market_has_reached_the_level",
        "oms/manager.py",
        "the middle of a quote with no bid is kept as the last price",
        (
            "        if q is not None and q.bid.is_finite() and q.bid > 0:  # with no bid",
            "        if q is not None:  # with no bid",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_resize_whose_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads",
        "oms/manager.py",
        "a resize reads for the end of a stop whose cancel the broker did not take",
        (
            "            if not self.s.cancel(cur.id) and not self._cancel_asked(cur.id):\n",
            "            if not self.s.cancel(cur.id) and False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_resize_whose_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads",
        "oms/manager.py",
        "a resize whose cancel was not taken keeps its calls held",
        (
            "                if not had:\n                    self.s.release(t.trade_id)\n                return\n            ok, o = self.s.confirm_terminal(cur.id",
            "                return\n            ok, o = self.s.confirm_terminal(cur.id",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_resize_cancels",
        "oms/manager.py",
        "a resize whose cancel was not taken is tried again at every poll",
        (
            "            if wait is not None and self.now() < wait[1] and not self._cancel_asked(cur.id):\n",
            "            if False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes",
        "oms/manager.py",
        "a remembered stop move that waits for the budget is noted once only",
        (
            '            elif self._noted_ago(t, "STOP_MOVE_DEFERRED_BUDGET") >= MOVE_NOTE_EVERY_S:\n',
            "            elif False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes",
        "oms/manager.py",
        "the wait is noted again only after more than five minutes",
        (
            '"STOP_MOVE_DEFERRED_BUDGET") >= MOVE_NOTE_EVERY_S:',
            '"STOP_MOVE_DEFERRED_BUDGET") > MOVE_NOTE_EVERY_S:',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes",
        "oms/manager.py",
        "the wait is noted at every poll",
        (
            '            elif self._noted_ago(t, "STOP_MOVE_DEFERRED_BUDGET") >= MOVE_NOTE_EVERY_S:\n',
            "            elif True:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once",
        "oms/manager.py",
        "a remembered stop move that waits is never paged",
        (
            "        if not t.stop_move_paged and waited > MOVE_PAGE_AFTER_S:\n",
            "        if False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once",
        "oms/manager.py",
        "the wait is paged at ten minutes exactly",
        (
            "and waited > MOVE_PAGE_AFTER_S:",
            "and waited >= MOVE_PAGE_AFTER_S:",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once",
        "oms/manager.py",
        "the wait is paged at every poll after ten minutes",
        (
            "        if not t.stop_move_paged and waited > MOVE_PAGE_AFTER_S:\n",
            "        if waited > MOVE_PAGE_AFTER_S:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once",
        "oms/manager.py",
        "the start of a remembered move's wait is not kept",
        (
            "            t.stop_move_since, t.stop_move_paged = to_utc_iso(self.now()), False\n",
            "            pass\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_remembered_stop_move_is_not_paged_as_waiting_while_its_trade_is_not_open",
        "oms/manager.py",
        "a move that waits is paged whatever the trade's state",
        (
            'again=True) == "STOP_MOVE_DEFERRED":',
            'again=True) != "":',
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_second_wait_of_a_remembered_stop_move_starts_its_ten_minutes_anew",
        "oms/manager.py",
        "a second wait keeps the first one's start and page",
        (
            "            t.stop_move_since, t.stop_move_paged = to_utc_iso(self.now()), False\n",
            "            t.stop_move_since = t.stop_move_since or to_utc_iso(self.now())\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_trade_file_with_a_remembered_level_and_no_start_of_its_wait_counts_from_first_sight",
        "oms/manager.py",
        "a remembered level with no start of its wait is not given one",
        (
            "        if not t.stop_move_since:  # a file from before",
            "        if False:  # a file from before",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_stop_move_that_still_waits_shows_its_level_on_its_intent",
        "gateway.py",
        "the intent's view does not show the level that waits",
        (
            '                "stop_pending": self._move_pending(intent_id),\n',
            '                "stop_pending": None,\n',
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[STOP_MOVE_WAITING-3]",
        "runtime.py",
        "every page is urgent",
        (
            '    return 3 if re.sub(r"_T\\d+$", "", code) in WARN_PAGES else 5\n',
            "    return 5\n",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[STOP_MOVE_WAITING_T12-3]",
        "runtime.py",
        "a warning about one trade is paged as urgent",
        (
            're.sub(r"_T\\d+$", "", code) in WARN_PAGES',
            "code in WARN_PAGES",
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[LEASE_LOST-5]",
        "runtime.py",
        "every page is a warning",
        (
            '    return 3 if re.sub(r"_T\\d+$", "", code) in WARN_PAGES else 5\n',
            "    return 3\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_for_fewer_lots_than_held_is_resized_again_within_fifteen_seconds",
        "oms/manager.py",
        "a stop for fewer lots than held waits up to a minute for its resize",
        (
            "RESIZE_SHORT_MAX_S if short else MOVE_BACKOFF_MAX_S)",
            "MOVE_BACKOFF_MAX_S)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_for_more_lots_than_held_waits_up_to_a_minute_between_resizes",
        "oms/manager.py",
        "every wrong-size stop is resized within fifteen seconds",
        (
            "RESIZE_SHORT_MAX_S if short else MOVE_BACKOFF_MAX_S)",
            "RESIZE_SHORT_MAX_S)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_for_more_lots_than_held_waits_up_to_a_minute_between_resizes",
        "oms/manager.py",
        "a stop for more lots than held is taken as one for fewer",
        (
            "short=cur.remaining < target)",
            "short=True)",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_the_wait_of_a_resize_starts_again_once_the_stop_is_read_at_the_right_size",
        "oms/manager.py",
        "the tries of a resize are kept when the stop reads at the right size",
        (
            "            self._resized(t)\n            if not self._cancel_asked(cur.id):\n",
            "            if not self._cancel_asked(cur.id):\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized",
        "oms/manager.py",
        "a stop for fewer lots than held that waits is not paged",
        (
            "        if short and t.trade_id not in self._undersized:\n",
            "        if False:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized",
        "oms/manager.py",
        "it is paged at every try",
        (
            "        if short and t.trade_id not in self._undersized:\n",
            "        if short:\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized",
        "oms/manager.py",
        "its page is not resolved when the stop is the right size again",
        (
            '                self.resolve(f"STOP_UNDERSIZED_T{t.page_no}")\n',
            "                pass\n",
        ),
    ),
    b(
        "P-BUD",
        "unit/test_budget_floor.py::test_pbud_a_trade_closed_while_its_short_stop_waited_has_that_page_resolved",
        "oms/manager.py",
        "a close leaves the page of its short stop open",
        (
            '        self._resized(t)\n        if t.state != "closed":',
            '        self._resize_wait.pop(t.trade_id, None)\n        if t.state != "closed":',
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[STOP_UNDERSIZED_T1-3]",
        "runtime.py",
        "a short stop that waits is paged as urgent",
        (
            'frozenset({"STOP_MOVE_WAITING", "STOP_UNDERSIZED"})',
            'frozenset({"STOP_MOVE_WAITING"})',
        ),
    ),
    b(
        "P-FRZ",
        "unit/test_pre_freeze.py::test_frz_a_page_the_manager_ends_is_resolved_through_the_gateway",
        "gateway.py",
        "the manager's resolve is not wired to the gateway's",
        (
            "        oms.resolve = self._resolve_page\n",
            "        pass\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_429_storm_on_the_stop_is_paged_once_an_episode_and_resolved_each_time",
        "gateway.py",
        "an order whose outcome is not known is not paged",
        ('            self._condition("ORDER_OUTCOME_UNKNOWN")\n', "            pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_send_whose_answer_is_lost_is_paged_once_while_unknown_and_resolved_when_found",
        "gateway.py",
        "an unknown outcome is paged at every poll and never resolved",
        ('            self._condition("ORDER_OUTCOME_UNKNOWN")\n', '            self.page("ORDER_OUTCOME_UNKNOWN")\n'),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_send_whose_answer_is_lost_is_paged_once_while_unknown_and_resolved_when_found",
        "gateway.py",
        "an order whose outcome is not known is not paged",
        ('            self._condition("ORDER_OUTCOME_UNKNOWN")\n', "            pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_an_order_the_broker_answered_for_is_never_paged_as_unknown",
        "gateway.py",
        "any open trade is paged as an unknown outcome",
        (
            "        if self.oms.s.ob.unresolved():\n            self._condition(",
            "        if self.oms.active():\n            self._condition(",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[True]",
        "gateway.py",
        "a trade stream down for five minutes is not paged",
        ('            self._condition("TRADE_STREAM_DOWN")\n', "            pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[True]",
        "gateway.py",
        "a trade stream that is down is paged at every poll and never resolved",
        ('            self._condition("TRADE_STREAM_DOWN")\n', '            self.page("TRADE_STREAM_DOWN")\n'),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[False]",
        "gateway.py",
        "a stream that never connected is paged later than five minutes",
        ("self._stream_down_since < STREAM_DOWN_PAGE_S:", "self._stream_down_since < STREAM_DOWN_PAGE_S + 2:"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[False]",
        "gateway.py",
        "a stream is paged before five minutes",
        ("self._stream_down_since < STREAM_DOWN_PAGE_S:", "self._stream_down_since < STREAM_DOWN_PAGE_S - 2:"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_stream_that_comes_back_inside_five_minutes_is_not_paged_and_the_count_starts_again",
        "gateway.py",
        "the count goes on over a stream that came back",
        (
            "        if self.stream_healthy:\n            self._stream_down_since = None\n",
            "        if self.stream_healthy:\n            pass\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_wall_clock_set_back_does_not_put_the_stream_page_off",
        "gateway.py",
        "the five minutes run on the wall clock",
        (
            "not 0 <= self.monotonic() - self._stream_down_since < STREAM_DOWN_PAGE_S",
            "self.now().timestamp() - self._stream_down_since >= STREAM_DOWN_PAGE_S",
        ),
        (
            "            self._stream_down_since = self.monotonic()\n",
            "            self._stream_down_since = self.now().timestamp()\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_calendar_source_unreachable_from_the_start_is_paged_once_and_resolved_when_reached",
        "gateway.py",
        "no calendar since the start is not paged",
        ('            self._condition("CALENDAR_UNAVAILABLE")', "            pass"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_calendar_source_unreachable_at_the_daily_fetch_is_paged_once_and_resolved_when_reached",
        "gateway.py",
        "a failed daily fetch is not paged",
        ('self._condition("CALENDAR_REFETCH_FAILED")', "pass"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_an_arming_source_that_cannot_be_reached_is_paged_once_and_entries_are_off",
        "gateway.py",
        "an unreachable arming source is not paged",
        ('            self._page_once("ARM_SOURCE_UNREACHABLE")\n', "            pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_an_arming_source_that_cannot_be_reached_is_paged_once_and_entries_are_off",
        "gateway.py",
        "an unreachable arming source is paged at every poll",
        (
            '            self._page_once("ARM_SOURCE_UNREACHABLE")\n',
            '            self.page("ARM_SOURCE_UNREACHABLE")\n',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_clock_skew_of_two_seconds_is_let_be_and_just_over_disarms_with_one_page[2.001-True]",
        "gateway.py",
        "a skew over two seconds does not disarm",
        ("                self.disarm(DisarmReason.CLOCK_SKEW)\n", "                pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_clock_skew_of_two_seconds_is_let_be_and_just_over_disarms_with_one_page[-2.0-False]",
        "gateway.py",
        "the skew limit is under two seconds",
        ("        self.skew = skew or SkewMonitor()\n", "        self.skew = skew or SkewMonitor(max_s=1.5)\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_crash_between_the_outbox_write_and_the_send_is_paged_as_unknown_until_it_is_settled",
        "gateway.py",
        "an order whose outcome is not known is not paged",
        ('            self._condition("ORDER_OUTCOME_UNKNOWN")\n', "            pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_start_that_finds_a_position_open_is_paged_once_and_the_position_keeps_its_stop",
        "gateway.py",
        "a start that finds trades open is not paged",
        ('            self._page_once("RESTARTED_WITH_OPEN_TRADES")\n', "            pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_start_that_finds_a_position_open_is_paged_once_and_the_position_keeps_its_stop",
        "gateway.py",
        "a start that found trades open is paged at every poll",
        (
            '            self._started_open = False\n            self._page_once("RESTARTED_WITH_OPEN_TRADES")\n',
            '            self.page("RESTARTED_WITH_OPEN_TRADES")\n',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_start_with_nothing_open_is_not_paged_as_a_restart_with_trades",
        "gateway.py",
        "every start is paged as one with trades open",
        ("        self._started_open = bool(oms.active())", "        self._started_open = True"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_store_down_with_a_position_open_and_no_arming_is_paged_too",
        "gateway.py",
        "a lease that cannot be renewed is paged only under an arming",
        ("(self.arming is not None or self.oms.active())", "(self.arming is not None)"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_store_down_with_no_arming_and_nothing_open_is_not_paged",
        "gateway.py",
        "a lease that cannot be renewed is paged with nothing armed and nothing open",
        ("(self.arming is not None or self.oms.active())", "(True)"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_time_since_the_stream_went_down_that_reads_as_negative_is_paged",
        "gateway.py",
        "a negative time since the stream went down is taken as under five minutes",
        (
            "not 0 <= self.monotonic() - self._stream_down_since < STREAM_DOWN_PAGE_S",
            "self.monotonic() - self._stream_down_since >= STREAM_DOWN_PAGE_S",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_stop_refused_by_the_local_budget_poll_after_poll_is_paged_once",
        "gateway.py",
        "a stop refused for the rate limit is not paged",
        ('                self._condition("BROKER_RATE_LIMITED")\n', "                pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_stop_refused_by_the_local_budget_poll_after_poll_is_paged_once",
        "gateway.py",
        "a stop refused for the rate limit is paged at every poll",
        (
            '                self._condition("BROKER_RATE_LIMITED")\n',
            '                self.page("BROKER_RATE_LIMITED")\n',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_second_episode_of_rate_limited_stops_is_paged_again_and_each_is_resolved",
        "gateway.py",
        "a second episode of rate-limited stops the same day is not paged",
        (
            '                self._condition("BROKER_RATE_LIMITED")\n',
            '                self._page_once("BROKER_RATE_LIMITED")\n',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_rate_limited_stops_of_several_trades_at_once_are_one_page",
        "oms/manager.py",
        "every trade's rate-limited stop is a page of its own",
        (
            "                self.stop_rate_limited.add(t.trade_id)  # the gateway pages it, as one condition for every trade\n",
            '                self.stop_rate_limited.add(t.trade_id)  # the gateway pages it, as one condition for every trade\n                self.page("BROKER_RATE_LIMITED")\n',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_the_rate_limit_page_is_resolved_three_polls_after_the_stop_rests_or_the_trade_closes",
        "oms/manager.py",
        "a stop that was sent still counts as rate-limited",
        (
            "        self.stop_rate_limited.discard(t.trade_id)\n        if leg.state is S.REFUSED:\n",
            "        if leg.state is S.REFUSED:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_the_rate_limit_page_is_resolved_three_polls_after_the_stop_rests_or_the_trade_closes",
        "gateway.py",
        "a closed trade's rate-limited stop keeps the page unresolved",
        (
            "            self.oms.stop_rate_limited &= {t.trade_id for t in self.oms.active()}\n",
            "            self.oms.stop_rate_limited &= set(self.oms.stop_rate_limited)\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_polls_that_cannot_send_the_stop_neither_resolve_nor_repeat_the_rate_limit_page",
        "gateway.py",
        "a poll with no view of the broker ends the rate-limit page",
        (
            '                self._condition("BROKER_VIEW_STALE")\n            self.oms.stop_rate_limited &=',
            '                self._condition("BROKER_VIEW_STALE")\n                self.oms.stop_rate_limited.clear()\n            self.oms.stop_rate_limited &=',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_store_that_is_down_is_paged_once_and_the_position_keeps_its_stop",
        "gateway.py",
        "a lease that cannot be renewed is not paged",
        ('                self._condition("LEASE_LOST")\n', "                pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_store_that_is_down_is_paged_once_and_the_position_keeps_its_stop",
        "gateway.py",
        "a lease that cannot be renewed is paged at every poll",
        ('                self._condition("LEASE_LOST")\n', '                self.page("LEASE_LOST")\n'),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_twice_in_a_day_is_paged_twice_and_resolved_each_time",
        "gateway.py",
        "a second loss of the lease the same day is not paged, and none is resolved",
        ('                self._condition("LEASE_LOST")\n', '                self._page_once("LEASE_LOST")\n'),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_an_armed_restart_with_nothing_open_restores_the_arming_with_no_page",
        "gateway.py",
        "every armed restart is paged as a refused arming",
        (
            '                waits = codes == ["RECONCILE_UNCLEAN"] and not self._reconciled\n',
            "                waits = False\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_restored_arming_refused_for_more_than_the_reconcile_is_paged_at_the_first_poll",
        "gateway.py",
        "a restore refused for more than the reconcile waits unpaged too",
        (
            '                waits = codes == ["RECONCILE_UNCLEAN"] and not self._reconciled\n',
            '                waits = "RECONCILE_UNCLEAN" in codes and not self._reconciled\n',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_restored_arming_still_refused_at_the_second_poll_is_paged_once",
        "gateway.py",
        "a restore that waited and is still refused is never paged",
        (
            "                if (codes != self.arm_refused or self._arm_unpaged) and not waits:\n",
            "                if codes != self.arm_refused and not waits:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_restored_arming_still_refused_at_the_second_poll_is_paged_once",
        "gateway.py",
        "the wait for the first reconcile never ends: a refused restore is never paged",
        ("        self._reconciled = True\n", "        pass\n"),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve",
        "gateway.py",
        "a lost lease is resolved at the first poll that renews it",
        (
            "            if self._clear[code] >= CLEAR_POLLS:\n",
            "            if self._clear[code] >= 1:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve",
        "gateway.py",
        "good polls are counted across the bad ones between them",
        (
            "        self._episode.add(code)\n        self._clear.pop(code, None)\n",
            "        self._episode.add(code)\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve",
        "gateway.py",
        "a lost lease is not one of the damped conditions",
        (
            'DAMPED: Final = frozenset({"LEASE_LOST", "BROKER_RATE_LIMITED", "STANDING',
            'DAMPED: Final = frozenset({"BROKER_RATE_LIMITED", "STANDING',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_rate_limited_stops_that_come_and_go_every_other_poll_are_one_page",
        "gateway.py",
        "rate-limited stops are not one of the damped conditions",
        (
            'DAMPED: Final = frozenset({"LEASE_LOST", "BROKER_RATE_LIMITED", "STANDING',
            'DAMPED: Final = frozenset({"LEASE_LOST", "STANDING',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[14-False]",
        "gateway.py",
        "a condition back within thirty minutes of its resolve is paged at once",
        (
            "        if last is not None and 0 <= now - last < REPAGE_QUIET_S:\n",
            "        if False:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[14-False]",
        "gateway.py",
        "the time of a resolve is not kept",
        (
            "        self._resolved_at[code] = self.monotonic()\n",
            "        pass\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[14-False]",
        "gateway.py",
        "a condition that was held back and never paged is resolved",
        (
            "        if code not in self._paged:\n            return\n        self._paged.discard(code)\n        self._resolved_at",
            "        self._paged.discard(code)\n        self._resolved_at",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]",
        "gateway.py",
        "a condition that came back is never paged while the quiet time runs",
        (
            "            if 0 <= now - since < REPAGE_AFTER_S[code]:\n",
            "            if True:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]",
        "gateway.py",
        "a lost lease that has been back for thirty seconds exactly is still held",
        (
            "            if 0 <= now - since < REPAGE_AFTER_S[code]:\n",
            "            if 0 <= now - since <= REPAGE_AFTER_S[code]:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]",
        "gateway.py",
        "a page held back is not said",
        (
            "                if self.held is not None:\n                    self.held(code)\n                return False\n",
            "                return False\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_thirty_minutes_after_the_last_was_resolved_is_paged_at_once[1800-True]",
        "gateway.py",
        "thirty minutes exactly after its resolve a condition is still held",
        (
            "0 <= now - last < REPAGE_QUIET_S:",
            "0 <= now - last <= REPAGE_QUIET_S:",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_thirty_minutes_after_the_last_was_resolved_is_paged_at_once[1790-False]",
        "gateway.py",
        "the quiet time after a resolve is under thirty minutes",
        (
            "REPAGE_QUIET_S: Final = 1800.0",
            "REPAGE_QUIET_S: Final = 1700.0",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_condition_that_is_not_damped_is_resolved_at_the_first_poll_without_it",
        "gateway.py",
        "a condition that is not damped is never resolved",
        (
            "        for code in self._firing - self._firing_now - DAMPED:\n            if self.resolve is not None:\n",
            "        for code in self._firing - self._firing_now - DAMPED:\n            if False:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lost_lease_is_not_called_cleared_when_the_arming_ends_with_nothing_open",
        "gateway.py",
        "a lost lease that stops mattering counts as a good poll",
        (
            '            elif not lease_ok and "LEASE_LOST" in self._episode:\n',
            "            elif False:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lost_lease_is_not_called_cleared_when_the_arming_ends_with_nothing_open",
        "gateway.py",
        "a lost lease that stops mattering is said to have cleared",
        (
            '                self._end_episode("LEASE_LOST", lapsed=True)\n',
            '                self._end_episode("LEASE_LOST")\n',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lost_lease_stays_paged_when_the_arming_ends_with_a_trade_open",
        "gateway.py",
        "a lost lease with a trade open and no arming is not a condition",
        (
            "            if not lease_ok and (self.arming is not None or self.oms.active()):\n",
            "            if not lease_ok and self.arming is not None:\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lost_lease_is_cleared_by_a_renewal_after_the_arming_ended",
        "gateway.py",
        "every end of a damped condition is said to no longer apply",
        (
            "        tell = self.lapsed if lapsed else self.resolve\n",
            "        tell = self.lapsed\n",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_the_end_of_a_page_reads_cleared_or_no_longer_applies",
        "runtime.py",
        "a page that no longer applies reads as cleared",
        (
            "{'no longer applies' if lapsed else 'cleared'}",
            "{'cleared'}",
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]",
        "gateway.py",
        "a lost lease that is back is held for sixty seconds",
        (
            'REPAGE_AFTER_S: Final = {"LEASE_LOST": 30.0,',
            'REPAGE_AFTER_S: Final = {"LEASE_LOST": 60.0,',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_rate_limited_stops_back_within_thirty_minutes_are_paged_only_once_they_have_lasted_a_minute[30-False]",
        "gateway.py",
        "rate-limited stops that are back are held for thirty seconds only",
        (
            '"BROKER_RATE_LIMITED": 60.0,',
            '"BROKER_RATE_LIMITED": 30.0,',
        ),
    ),
    b(
        "P-PAGE",
        "chaos/test_chaos_pages.py::test_chaos_pages_rate_limited_stops_back_within_thirty_minutes_are_paged_only_once_they_have_lasted_a_minute[31-True]",
        "gateway.py",
        "rate-limited stops back for sixty seconds exactly are still held",
        (
            "if 0 <= now - since < REPAGE_AFTER_S[code]:",
            "if 0 <= now - since <= REPAGE_AFTER_S[code]:",
        ),
    ),
    b(
        "F14",
        "unit/test_f14_lease_connect.py::test_f14_the_lease_connection_searches_the_lease_schema",
        "lease/connect.py",
        "the lease connection has no search path",
        ("        options=OPTIONS,\n", ""),
    ),
    b(
        "A1",
        "unit/test_audit_a_items.py::test_a1_kill_3_still_sells_a_blocked_trade_once_the_broker_takes_sells",
        "oms/manager.py",
        "a blocked trade's flatten sends nothing",
        ('                kind != "flatten"\n', "                True\n"),
    ),
    b(
        "A1",
        "unit/test_audit_a_items.py::test_a1_a_blocked_trade_under_kill_3_sends_one_collared_limit_an_interval_never_a_market",
        "oms/manager.py",
        "a blocked trade's flatten sells every poll",
        (
            "(last is not None and self.now() - last < BLOCKED_SELL_EVERY)",
            "(last is not None and self.now() - last < BLOCKED_SELL_EVERY * 0)",
        ),
    ),
    b(
        "A1",
        "unit/test_audit_a_items.py::test_a1_a_blocked_trade_under_kill_3_sends_one_collared_limit_an_interval_never_a_market",
        "oms/manager.py",
        "a blocked stock's flatten climbs to a market order",
        (
            "        if n < len(collars) or t.option or halt_unknown_ok or t.sell_blocked:",
            "        if n < len(collars) or t.option or halt_unknown_ok:",
        ),
    ),
    b(
        "A1",
        "unit/test_audit_a_items.py::test_a1_a_sell_the_broker_takes_resets_the_refusal_count",
        "oms/manager.py",
        "an accepted sell keeps the refusal count",
        ("        if leg.broker_id and (t.sell_refusals or t.sell_blocked):", "        if False:"),
    ),
    b(
        "A2",
        "unit/test_audit_a_items.py::test_a2_a_lost_stop_send_is_settled_and_the_stop_rests_well_inside_60_s",
        "outbox/resolver.py",
        "a stop's leg waits the entry's 120 s",
        ('        window = PROTECT_WINDOW if leg.kind == "protect" else WINDOW', "        window = WINDOW"),
    ),
    b(
        "A2",
        "unit/test_audit_a_items.py::test_a2_absent_legs_watched_for_late_fills_never_hold_a_lost_stop_past_60_s",
        "outbox/resolver.py",
        "ABSENT legs' lookups hold an unresolved stop behind the cap",
        (
            '        if leg.kind == "protect" and leg.unresolved and not self._failed.get(leg.cid):\n            return True\n',
            "",
        ),
    ),
    b(
        "A2",
        "unit/test_audit_a_items.py::test_a2_a_stop_the_broker_reports_after_absent_is_the_trades_stop_and_kill_3_sells_through_it",
        "oms/manager.py",
        "a stop found after ABSENT is left beside the trade",
        ("            if late is not None and late.broker_id:", "            if False:"),
    ),
    b(
        "A1",
        "unit/test_audit_a_items.py::test_a1_a_blocked_trade_sends_nothing_after_the_close_and_its_stop_rests",
        "oms/manager.py",
        "a blocked trade's flatten sells after the close",
        ("                or not self.in_session()\n", ""),
    ),
    b(
        "A1",
        "unit/test_audit_a_items.py::test_a1_a_blocked_try_that_stops_short_of_the_sell_still_waits_its_interval",
        "oms/manager.py",
        "a blocked try that sends nothing does not restart the interval",
        ("            at = t.blocked_try_at or t.exit_sent_at", "            at = t.exit_sent_at"),
    ),
    b(
        "A2",
        "unit/test_audit_a_items.py::test_a2_a_stop_whose_lookups_answer_429_is_looked_up_no_faster_than_the_cap",
        "outbox/resolver.py",
        "a stop whose lookups get no answer stays outside the cap, with no back-off for the failures",
        (
            '        if leg.kind == "protect" and leg.unresolved and not self._failed.get(leg.cid):',
            '        if leg.kind == "protect" and leg.unresolved:',
        ),
        ("        tries = leg.lookups + self._failed.get(leg.cid, 0)\n", "        tries = leg.lookups\n"),
    ),
    b(
        "A2",
        "unit/test_audit_a_items.py::test_a2_an_entry_leg_keeps_the_120_s_window",
        "outbox/resolver.py",
        "every leg gets the stop's short window",
        ('        window = PROTECT_WINDOW if leg.kind == "protect" else WINDOW', "        window = PROTECT_WINDOW"),
    ),
    b(
        "A4",
        "unit/test_audit_a_items.py::test_a4_an_absent_stop_is_not_working_and_the_unprotected_latch_trips",
        "gateway.py",
        "an ABSENT stop leg counts as working",
        ("            if not leg.terminal and leg.state is not S.ABSENT:", "            if not leg.terminal:"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[JOURNAL_FAILURE-journal]",
        "gateway.py",
        "a dead journal is fit",
        ('            return "JOURNAL_FAILURE"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[LEASE_NOT_HELD-lease]",
        "gateway.py",
        "a lease not held is fit",
        ('            return "LEASE_NOT_HELD"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[BROKER_VIEW_STALE-view]",
        "gateway.py",
        "a stale broker view is fit",
        ('            return "BROKER_VIEW_STALE"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[RECONCILE_MISMATCH-unknown_position]",
        "gateway.py",
        "a confirmed position finding is fit",
        ('            return "RECONCILE_MISMATCH"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[BROKER_CLOCK_STALE-clock]",
        "gateway.py",
        "a stale broker clock is fit",
        ('            return "BROKER_CLOCK_STALE"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[CALENDAR_NOT_COVERED-calendar]",
        "gateway.py",
        "a calendar that does not cover today is fit",
        ('            return "CALENDAR_NOT_COVERED"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[TRADE_STREAM_DOWN-stream]",
        "gateway.py",
        "a stream down past 300 s is fit",
        ('            return "TRADE_STREAM_DOWN"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[UNPROTECTED_LATCH-latch]",
        "gateway.py",
        "the unprotected latch is fit",
        ('            return "UNPROTECTED_LATCH"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[POSITION_UNPROTECTED-position]",
        "gateway.py",
        "a position not protected at the broker is fit",
        ('            return "POSITION_UNPROTECTED"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[ENTITLEMENT_LOST-entitlement]",
        "gateway.py",
        "lost entitlement is fit",
        ('            return "ENTITLEMENT_LOST"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[PAGE_LOST-page_lost]",
        "gateway.py",
        "a lost page is fit",
        ('            return "PAGE_LOST"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[PAGER_UNAVAILABLE-no_pager]",
        "gateway.py",
        "no pager is fit",
        ('            return "PAGER_UNAVAILABLE"\n', "            pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[PAGER_UNAVAILABLE-no_pager]",
        "gateway.py",
        "a gateway wired with no pager check is fit",
        ('        if self.pager_check is None or "PAGER_UNAVAILABLE"', '        if "PAGER_UNAVAILABLE"'),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[PAGER_UNAVAILABLE-pager_unavailable]",
        "gateway.py",
        "PAGER_UNAVAILABLE in entries_off is fit",
        (' or "PAGER_UNAVAILABLE" in self.entries_off:', ":"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[UNPROTECTED_LATCH-latch_unreadable]",
        "gateway.py",
        "an unreadable unprotected latch is fit",
        (' or "unprotected:unreadable" in latched', ""),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_condition_fails_with_its_word[POSITION_UNPROTECTED-position]",
        "gateway.py",
        "an undersized resting stop counts as protection",
        (
            "            if stop is not None and statuses.is_resting_protection(stop) and stop.remaining >= t.held:\n",
            "            if stop is not None and statuses.is_resting_protection(stop) and stop.remaining > 0:\n",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_broker_view_age_edge[30-True]",
        "gateway.py",
        "the fit view limit is the 10 s entry limit, not 30 s",
        (
            "        if not self._snapshot_usable():\n            return",
            "        if not self.view_fresh():\n            return",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_trade_stream_down_edge[300-False]",
        "gateway.py",
        "a stream down is fit however long",
        ("0 <= self.monotonic() - since < STREAM_DOWN_PAGE_S", "0 <= self.monotonic() - since"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_stream_down_since_a_time_ahead_of_the_clock_is_not_fit",
        "gateway.py",
        "a stream down since a time ahead of the clock is fit",
        ("(since is not None and 0 <= self.monotonic() - since", "(since is not None and self.monotonic() - since"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_broker_clock_age_edge[91-False]",
        "gateway.py",
        "the fit ignores the broker clock",
        (
            '        if not self._clock_fresh():\n            return "BROKER_CLOCK_STALE"',
            '        if False:\n            return "BROKER_CLOCK_STALE"',
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_position_inside_its_two_poll_latch_is_fit",
        "gateway.py",
        "a position inside its two-poll latch is unfit",
        (
            "            if not self._stop_working(t) and self._unprotected",
            "            if False and self._unprotected",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_latch_exemption_holds_only_while_its_condition_does[state]",
        "gateway.py",
        "a trade that is not open is not exempt",
        (
            '            if t.state != "open" or t.trade_id in self.oms.stop_rate_limited or t.trade_id in self.oms._closing:',
            "            if t.trade_id in self.oms.stop_rate_limited or t.trade_id in self.oms._closing:",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_latch_exemption_holds_only_while_its_condition_does[rate_limited]",
        "gateway.py",
        "a rate-limited stop send is not exempt",
        (
            '            if t.state != "open" or t.trade_id in self.oms.stop_rate_limited or t.trade_id in self.oms._closing:',
            '            if t.state != "open" or t.trade_id in self.oms._closing:',
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_latch_exemption_holds_only_while_its_condition_does[closing]",
        "gateway.py",
        "a flatten under way is not exempt",
        (
            '            if t.state != "open" or t.trade_id in self.oms.stop_rate_limited or t.trade_id in self.oms._closing:',
            '            if t.state != "open" or t.trade_id in self.oms.stop_rate_limited:',
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_latch_exemption_holds_only_while_its_condition_does[working_sell]",
        "gateway.py",
        "a working exit is not exempt",
        (
            "            if self.oms._working_sell(t) is not None or self.oms._hold_active(t):\n",
            "            if self.oms._hold_active(t):\n",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_latch_exemption_holds_only_while_its_condition_does[hold_active]",
        "gateway.py",
        "a stop held back for an exit is not exempt",
        (
            "            if self.oms._working_sell(t) is not None or self.oms._hold_active(t):\n",
            "            if self.oms._working_sell(t) is not None:\n",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_after_the_close_armed_or_holding_needs_only_the_journal_lease_and_view",
        "gateway.py",
        "off hours needs the full rule",
        ("        if off:\n            return None", "        if False:\n            return None"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_disarmed_holder_before_the_open_needs_the_journal_lease_and_view_only",
        "gateway.py",
        "before the open needs the full rule",
        ("        if off:\n            return None", "        if False:\n            return None"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_overnight_hold_does_not_fail",
        "gateway.py",
        "after the close is not off hours",
        (
            "        if close is not None and now >= close:\n            return True",
            "        if close is not None and now >= close:\n            return False",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_off_hours_edges",
        "gateway.py",
        "the close itself is still in session",
        (
            "        if close is not None and now >= close:\n            return True",
            "        if close is not None and now > close:\n            return True",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_off_hours_edges",
        "gateway.py",
        "the open itself is off hours",
        ("        return s is None or now < s.open", "        return s is None or now <= s.open"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_off_hours_edges",
        "gateway.py",
        "a position held at the close itself is not held after it",
        (
            "after_close = self._holding() and close is not None and self.now() >= close",
            "after_close = self._holding() and close is not None and self.now() > close",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_overnight_hold_does_not_fail",
        "jobs.py",
        "the held-after-close page goes out every tick",
        ("            st.held_paged = gw.ny_date()\n", ""),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_overnight_hold_does_not_fail",
        "runtime.py",
        "the held-after-close page goes out at priority 5",
        ("    if code in NOTICE_PAGES:\n        return 4\n", ""),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_disarmed_holder_whose_calendar_is_lost_in_session_gets_the_full_rule",
        "gateway.py",
        "a day that cannot be told counts as off hours",
        ("        if not self._days_ok():\n            return False\n", ""),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_disarmed_flat_gateway_on_a_weekend_never_fails",
        "gateway.py",
        "a disarmed flat gateway is watched",
        ("            if not self.watching():\n                return False, None, False\n", ""),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_disarmed_flat_gateway_on_a_weekend_never_fails",
        "jobs.py",
        "not watching pings success with the journal down",
        ("        if hc is not None and healthy:", "        if hc is not None:"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_holding_but_disarmed_still_watched",
        "gateway.py",
        "holding alone is not watched",
        ("            return self.armed() or self._holding()", "            return self.armed()"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_broker_position_the_oms_does_not_know_is_watched",
        "gateway.py",
        "holding alone is not watched",
        ("            return self.armed() or self._holding()", "            return self.armed()"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_delivered_position_is_watched",
        "gateway.py",
        "a broker position with no trade of ours is not holding",
        ("            or any(p.qty != 0 for p in self.positions.values())\n", ""),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_flat_disarmed_gateway_never_fails_even_if_the_calendar_code_raises",
        "gateway.py",
        "watching is decided after the close-time code",
        (
            "            if not self.watching():\n                return False, None, False\n            close = self._close_at()\n",
            "            close = self._close_at()\n            if not self.watching():\n                return False, None, False\n",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_flat_disarmed_gateway_never_fails_even_if_the_calendar_code_raises",
        "jobs.py",
        "a fit that cannot be read fails even when flat and disarmed",
        (
            '    return watching, "FIT_UNREADABLE" if watching else None, False',
            '    return True, "FIT_UNREADABLE", False',
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_the_ping_never_changes_trading_state",
        "jobs.py",
        "a fit that cannot be read is fit",
        ('    return watching, "FIT_UNREADABLE" if watching else None, False', "    return watching, None, False"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_the_ping_never_changes_trading_state",
        "jobs.py",
        "an unfit tick disarms",
        (
            "        _send(st, hc, healthy=gw.j.healthy, watching=watching, word=word)\n",
            '        _send(st, hc, healthy=gw.j.healthy, watching=watching, word=word)\n        if word:\n            gw.disarm("NOT_FIT")\n',
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_armed_gateway_with_a_stale_broker_view_sends_fail_within_two_ticks",
        "jobs.py",
        "unfit pings success",
        ('hc.ping_async(HC_SLUG, "fail", st.last)', "hc.ping_async(HC_SLUG)"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_armed_gateway_with_a_stale_broker_view_sends_fail_within_two_ticks",
        "jobs.py",
        "a fit gateway sends nothing",
        ("        if word is None and hc is not None:\n            hc.ping_async(HC_SLUG)\n", "        pass\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_one_bad_tick_does_not_fail",
        "jobs.py",
        "one bad tick fails",
        ("FIT_FAIL_TICKS: Final = 2", "FIT_FAIL_TICKS: Final = 1"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_a_flapping_gateway_fails",
        "jobs.py",
        "only unfit ticks in a row fail",
        ("FIT_WINDOW: Final = 3", "FIT_WINDOW: Final = 2"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_failing_clears_only_after_two_fit_ticks",
        "jobs.py",
        "one fit tick clears",
        ("FIT_CLEAR_TICKS: Final = 2", "FIT_CLEAR_TICKS: Final = 1"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_failing_clears_only_after_two_fit_ticks",
        "jobs.py",
        "an unfit tick does not restart the fit run",
        ("        st.last, st.clear = word, 0\n", "        st.last = word\n"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_again_sends_success",
        "jobs.py",
        "failing never clears",
        (
            "            st.reset()\n            if hc is not None:\n                hc.ping_async(HC_SLUG)  # resolves the check\n            return\n",
            "",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_not_watching_starts_the_count_again",
        "jobs.py",
        "a tick not watching keeps the count",
        ("        st.reset()\n        if hc is not None and healthy:", "        if hc is not None and healthy:"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_tick_still_publishes_and_logs_a_fault_once_per_class",
        "jobs.py",
        "a fault is logged every tick",
        ("    if name not in st.told:", "    if True:"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_tick_still_publishes_and_logs_a_fault_once_per_class",
        "jobs.py",
        "a fault in the ping reaches the loop",
        (
            "    except Exception as e:  # noqa: BLE001 — the ping must never",
            "    except ValueError as e:  # noqa: BLE001 — the ping must never",
        ),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_fit_lock_wait_is_five_seconds",
        "jobs.py",
        "the lock wait is not five seconds",
        ("FIT_LOCK_S: Final = 5.0", "FIT_LOCK_S: Final = 1.0"),
    ),
    b(
        "B1",
        "unit/test_fit_ping.py::test_no_pager_at_all_fails_with_pager_unavailable",
        "gateway.py",
        "a gateway wired with no pager check is fit",
        ('        if self.pager_check is None or "PAGER_UNAVAILABLE"', '        if "PAGER_UNAVAILABLE"'),
    ),
    # ---- A9: the 09:05 pager check, PAGER_UNVERIFIED, and PAGE_LOST ending on a later passing check ----
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED",
        "gateway.py",
        "the shared refusal list never names PAGER_UNVERIFIED",
        ("        if self._pager_unverified():\n", "        if False:\n"),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[missing]",
        "gateway.py",
        "a check file that cannot be read counts as passed",
        (
            "    except Exception:  # noqa: BLE001 — OSError, bad JSON (even too deep to parse), a bad date: not verified\n"
            "        return None\n",
            "    except Exception:  # noqa: BLE001 — OSError, bad JSON (even too deep to parse), a bad date: not verified\n"
            "        return now\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[yesterday]",
        "gateway.py",
        "a check from another day passes",
        (
            "        if dt.date.fromisoformat(day) != today or at.astimezone(ET).date() != today:\n",
            "        if False:\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[dated_tomorrow_stamped_now]",
        "gateway.py",
        "only a past day is refused",
        (
            "        if dt.date.fromisoformat(day) != today or at.astimezone(ET).date() != today:\n",
            "        if dt.date.fromisoformat(day) < today or at.astimezone(ET).date() < today:\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[ts_on_another_day]",
        "gateway.py",
        "the check's own time is not held to its New York date",
        (
            "        if dt.date.fromisoformat(day) != today or at.astimezone(ET).date() != today:\n",
            "        if dt.date.fromisoformat(day) != today:\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[ts_ahead_of_the_clock]",
        "gateway.py",
        "a check stamped ahead of the clock is believed",
        ("        if (at - now).total_seconds() > PAGER_CHECK_AHEAD_S:\n", "        if False:\n"),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[pushover_only]",
        "gateway.py",
        "one channel is enough (at least one, not both: decision 3)",
        (
            'any(channels[c] != "accepted" for c in PAGER_CHANNELS)',
            'all(channels.get(c) != "accepted" for c in PAGER_CHANNELS)',
        ),
        ("        if sorted(channels) != sorted(PAGER_CHANNELS) or ", "        if "),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[pushover_not_configured]",
        "gateway.py",
        "a channel that is not configured is not held against arming",
        (
            'any(channels[c] != "accepted" for c in PAGER_CHANNELS)',
            'any(channels[c] not in ("accepted", "not_configured") for c in PAGER_CHANNELS)',
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[a_third_channel]",
        "gateway.py",
        "a check naming other channels passes",
        ("        if sorted(channels) != sorted(PAGER_CHANNELS) or ", "        if "),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[wrong_schema]",
        "gateway.py",
        "any JSON object is read as a check",
        (
            '        if not isinstance(doc, dict) or doc.get("schema") != PAGER_CHECK_SCHEMA:\n',
            "        if not isinstance(doc, dict):\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_without_pushover_means_arming_is_never_possible",
        "gateway.py",
        "an absent Pushover arms on Telegram alone",
        (
            'any(channels[c] != "accepted" for c in PAGER_CHANNELS)',
            'channels.get("telegram") != "accepted"',
        ),
    ),
    b(
        "A9",
        f"{PC}::test_a_malformed_or_half_present_pushover_pair_keeps_telegram_and_refuses_arming",
        "gateway.py",
        "the serving gateway's own pager without Pushover arms on the check file alone (R1)",
        ("        if any(c not in self.pager_channels for c in PAGER_CHANNELS):", "        if False:"),
    ),
    b(
        "A9",
        f"{PC}::test_the_gateway_is_told_which_channels_its_own_pager_has",
        "runtime.py",
        "the gateway is told its pager has every channel, whatever it was built with",
        (
            "    return tuple(pager.alerts.channels_configured) if pager is not None else ()\n",
            '    return ("pushover", "telegram")\n',
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_unverified_is_in_the_one_refusal_list_for_09_20_and_arming",
        "gateway.py",
        "PAGER_UNVERIFIED only at arming, not at 09:20",
        ('        if self._pager_unverified():\n            codes.append("PAGER_UNVERIFIED")\n', ""),
        (
            "        if any(c not in self.pager_channels for c in PAGER_CHANNELS):",
            "        if self._pager_unverified() or any(c not in self.pager_channels for c in PAGER_CHANNELS):",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_unverified_never_turns_entries_off_or_blocks_an_exit",
        "gateway.py",
        "an unverified pager turns entries off",
        (
            "        try:\n            if check:\n                self._pager_check_now()\n",
            '        if self._pager_unverified():\n            self.entries_off.add("PAGER_UNVERIFIED")\n'
            "        try:\n            if check:\n                self._pager_check_now()\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_unverified_is_not_a_fit_word",
        "gateway.py",
        "PAGER_UNVERIFIED fails the dead-man ping",
        (
            '        if self.pager_check is None or "PAGER_UNAVAILABLE" in self.entries_off:  # no pager',
            '        if self._pager_unverified():\n            return "PAGER_UNVERIFIED"\n'
            '        if self.pager_check is None or "PAGER_UNAVAILABLE" in self.entries_off:  # no pager',
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_writes_one_verdict_per_channel_and_spools_nothing",
        "jobs.py",
        "the pager check flushes the gateway's spool",
        (
            "            got = dict(prober.probe())\n",
            '            getattr(prober, "flush", lambda: None)()\n            got = dict(prober.probe())\n',
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_writes_one_verdict_per_channel_and_spools_nothing",
        "jobs.py",
        "the check's time is not New York's date and UTC with an offset",
        (
            '        "ny_date": started.astimezone(ET).date().isoformat(),\n',
            '        "ny_date": started.date().isoformat(),\n',
        ),
        ('        "ts": to_utc_iso(started),\n', '        "ts": started.replace(tzinfo=None).isoformat(),\n'),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_command_builds_no_gateway_and_no_pager",
        "__main__.py",
        "the pager check runs through runtime.build (a Pager on the gateway's alerts root)",
        ('    if argv[0] == "pager-check":  # A9', '    if argv[0] == "pager-check-not":  # A9'),
    ),
    b(
        "A9",
        f"{PC}::test_a_later_failed_check_overrides_an_earlier_pass_the_same_day",
        "jobs.py",
        "a check whose Alerts cannot be built leaves the earlier verdict standing",
        (
            '        log("pager_check_unavailable", error=e.__class__.__name__)\n',
            '        log("pager_check_unavailable", error=e.__class__.__name__)\n        return REFUSED\n',
        ),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_that_cannot_write_its_verdict_fails_and_leaves_no_pass",
        "jobs.py",
        "an unwritable verdict leaves the morning's pass standing (the earlier verdict is not removed first)",
        ("        durable_remove(path)\n", "        pass\n"),
    ),
    b(
        "A9",
        f"{PC}::test_a_pager_check_killed_while_probing_leaves_no_earlier_pass",
        "jobs.py",
        "the earlier verdict is not removed before the probe (a killed run leaves the morning's pass standing)",
        ("        durable_remove(path)\n", "        pass\n"),
    ),
    b(
        "A9",
        f"{PC}::test_a_pager_check_that_cannot_remove_the_old_verdict_exits_1_without_probing",
        "jobs.py",
        "a verdict that cannot be removed is probed past",
        (
            '            durable_write(path, verdict(dict.fromkeys(PAGER_CHANNELS, "unreachable")))\n        return FAILED\n',
            '            durable_write(path, verdict(dict.fromkeys(PAGER_CHANNELS, "unreachable")))\n',
        ),
    ),
    b(
        "A9",
        f"{PC}::test_durable_remove_removes_a_file_and_passes_when_it_is_already_gone",
        "risk/latches.py",
        "a verdict whose folder is gone fails the removal",
        ("        if not path.parent.is_dir():\n            return\n", ""),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_a_channel_that_did_not_accept_exits_3",
        "jobs.py",
        "a failed check exits 0 (the dead-man ping says success)",
        ("    return OK if passed else REFUSED\n", "    return OK\n"),
    ),
    b(
        "A9",
        f"{PC}::test_pager_check_a_probe_that_raises_or_answers_nonsense_is_unreachable",
        "jobs.py",
        "any word a probe answers is written as its verdict",
        (
            "    channels = {c: v if (v := got.get(c)) in PROBE_VERDICTS else fallback for c in PAGER_CHANNELS}\n",
            "    channels = {c: str(got.get(c, fallback)) for c in PAGER_CHANNELS}\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_page_lost_clears_on_a_passing_pager_check_taken_after_the_loss",
        "gateway.py",
        "a passing check after the loss does not end PAGE_LOST",
        ("        return checked is not None and lost_at < checked <= now\n", "        return False\n"),
    ),
    b(
        "A9",
        f"{PC}::test_a_pager_check_from_before_the_loss_never_clears_it",
        "gateway.py",
        "a check taken at the loss's time ends it",
        (
            "        return checked is not None and lost_at < checked <= now\n",
            "        return checked is not None and lost_at <= checked <= now\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_a_pager_check_from_before_the_loss_never_clears_it",
        "gateway.py",
        "any passing check today ends PAGE_LOST",
        ("        return checked is not None and lost_at < checked <= now\n", "        return checked is not None\n"),
    ),
    b(
        "A9",
        f"{PC}::test_a_failed_check_after_the_loss_never_clears_it_and_a_later_failure_brings_it_back",
        "gateway.py",
        "a cleared loss is forgotten (the file is not read again)",
        (
            "        if day is not None and self._page_lost_clears(day, at):\n            day, self._lost_at = None, None\n",
            "        if day is not None and self._page_lost_clears(day, at):\n            day, self._lost_at = None, None\n"
            "            (self.data_dir / PAGE_LOST_FILE).unlink(missing_ok=True)\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_a_loss_without_a_readable_time_is_never_cleared_by_a_check",
        "gateway.py",
        "a loss with no readable time is taken as an old one",
        (
            "        except Exception:  # noqa: BLE001 — no time of loss: the loss holds for its day, no check can end it\n"
            "            at = None\n",
            "        except Exception:  # noqa: BLE001 — no time of loss: the loss holds for its day, no check can end it\n"
            "            at = dt.datetime.min.replace(tzinfo=dt.UTC)\n",
        ),
        ("            if at is not None and at.utcoffset() is None:\n                at = None\n", ""),
    ),
    b(
        "A9",
        f"{PC}::test_a_loss_held_in_memory_only_is_never_cleared_by_a_check",
        "gateway.py",
        "a loss held only in memory is ended by a check",
        (
            "        if day is not None and self._page_lost_clears(day, at):\n",
            "        if day is not None and self._page_lost_clears(day, at or self._lost_at):\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_a_second_loss_after_a_clearing_check_holds_again",
        "gateway.py",
        "page-lost.json keeps the first loss's time",
        (
            "        self._lost_at = at if self._lost_at is None else max(self._lost_at, at)\n",
            "        self._lost_at = dt.datetime.min.replace(tzinfo=dt.UTC)\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_a_job_pager_never_claims_the_gateway_s_lost_page_marker",
        "runtime.py",
        "a job's pager shares the gateway's alerts root (and claims its 60 s markers)",
        ('    return data / ("alerts-jobs" if job else "alerts")\n', '    return data / "alerts"\n'),
    ),
    b(
        "A9",
        f"{PC}::test_a_job_delivers_its_pages_before_it_exits",
        "__main__.py",
        "a job exits with its pages still queued",
        ("    lost = pages.close(JOB_PAGES_WAIT_S)\n", "    lost = False\n"),
    ),
    b(
        "A9",
        f"{PC}::test_a_job_whose_priority_5_page_is_lost_exits_failed",
        "__main__.py",
        "a job whose priority-5 page was lost exits 0",
        ("    return FAILED if lost and code == OK else code\n", "    return code\n"),
    ),
    b(
        "A9",
        f"{PC}::test_a_job_whose_page_is_only_spooled_exits_failed",
        "runtime.py",
        "a page left in a job's own spool counts as delivered",
        ("            if left:\n                lost = True\n", "            if False:\n                lost = True\n"),
    ),
    b(
        "A9",
        f"{PC}::test_page_lost_clears_by_check_on_a_sub_second_clock",
        "gateway.py",
        "the loss is written to the second while memory keeps microseconds",
        ('"lost_at": to_utc_iso(self._lost_at)}', '"lost_at": to_utc_iso(self._lost_at.replace(microsecond=0))}'),
    ),
    b(
        "A9",
        f"{PC}::test_a_second_loss_that_could_not_be_written_is_not_ended_by_a_check_between",
        "gateway.py",
        "a later loss held only in memory is measured against the file's earlier one",
        (
            "at = kept[1] if mem is None or (kept[1] is not None and mem <= kept[1]) else None",
            "at = kept[1]",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_a_check_stamped_ahead_of_the_gateway_clock_never_ends_a_loss",
        "gateway.py",
        "a check stamped ahead of the clock ends a loss",
        ("return checked is not None and lost_at < checked <= now", "return checked is not None and checked > lost_at"),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_an_arming_on_a_calendar_not_fetched_today_is_refused",
        "gateway.py",
        "an arming ignores the calendar's age",
        ('        if not self._calendar_fresh():\n            own.append("CALENDAR_STALE")\n', ""),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_a_gateway_that_never_fetched_a_calendar_cannot_be_armed",
        "gateway.py",
        "an arming ignores the calendar's age (none ever fetched)",
        ('        if not self._calendar_fresh():\n            own.append("CALENDAR_STALE")\n', ""),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_a_restarted_gateway_fetches_before_its_arming_is_restored",
        "gateway.py",
        "a restore after a restart ignores the calendar's age",
        ('        if not self._calendar_fresh():\n            own.append("CALENDAR_STALE")\n', ""),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_an_arming_on_a_calendar_not_fetched_today_is_refused",
        "gateway.py",
        "a kept calendar counts as fetched today",
        (
            "        return self.calendar is not None and self._calendar_day == self.ny_date()\n",
            "        return self.calendar is not None\n",
        ),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_health_reports_the_calendar_fresh_only_when_fetched_today",
        "gateway.py",
        "health does not report the calendar's age",
        ('                ("calendar_fresh", self._calendar_fresh(), "CALENDAR_STALE"),', ""),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_the_0920_check_refuses_when_serve_holds_a_calendar_not_fetched_today",
        "jobs.py",
        "the 09:20 check does not read serve's calendar age",
        ('    "calendar_fresh": "CALENDAR_STALE",\n', ""),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_the_0920_check_refuses_when_serves_health_lacks_the_check",
        "jobs.py",
        "a check missing from serve's health passes",
        ('if status.get(name) != "ok"]', 'if status.get(name, "ok") != "ok"]'),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_a_failed_refetch_after_arming_never_disarms_or_holds_entries_exits_or_the_fit_ping",
        "gateway.py",
        "the fit-to-manage ping reads the calendar's age",
        (
            '        if not self._calendar_ok():\n            return "CALENDAR_NOT_COVERED"',
            '        if not self._calendar_ok() or not self._calendar_fresh():\n            return "CALENDAR_NOT_COVERED"',
        ),
    ),
    b(
        "CS",
        f"{CS}::test_calstale_a_failed_refetch_after_arming_never_disarms_or_holds_entries_exits_or_the_fit_ping",
        "gateway.py",
        "a stale calendar turns entries off mid-session",
        (
            "    def _calendar_step(self) -> None:\n        if not self._refresh_calendar():\n",
            "    def _calendar_step(self) -> None:\n        if not self._refresh_calendar():\n"
            '            self.entries_off.add("CALENDAR_STALE")\n',
        ),
    ),
    b(
        "R37",
        f"{PI}::test_r37_every_option_sell_goes_out_as_sell_to_close",
        "broker/alpaca.py",
        "option orders go out without a position intent",
        (
            '    if req.position_intent is not None:\n        body["position_intent"] = req.position_intent\n',
            "",
        ),
    ),
    b(
        "R37",
        f"{PI}::test_r37_every_option_sell_goes_out_as_sell_to_close",
        "types.py",
        "an option sell goes out as an opening",
        ('"sell_to_close" if self.side == "sell"', '"sell_to_open" if self.side == "sell"'),
    ),
    b(
        "R37",
        f"{PI}::test_r37_an_option_buy_goes_out_as_buy_to_open",
        "types.py",
        "an option buy goes out without its intent",
        ('else "buy_to_open"', "else None"),
    ),
    b(
        "R37",
        f"{PI}::test_r37_a_stock_order_carries_no_position_intent",
        "types.py",
        "stock orders carry an option's intent",
        ("        if self.asset_class is not AssetClass.OPTION:\n", "        if False:\n"),
    ),
    b(
        "R37",
        f"{PI}::test_r37_the_gateway_s_option_entry_stop_and_flatten_all_say_open_or_close",
        "broker/alpaca.py",
        "option orders go out without a position intent (through the gateway)",
        (
            '    if req.position_intent is not None:\n        body["position_intent"] = req.position_intent\n',
            "",
        ),
    ),
    b(
        "R37",
        f"{PI}::test_r37_a_protective_stop_refused_over_its_intent_is_paged_urgent_and_the_contract_closed",
        "oms/manager.py",
        "giving up on a refused stop is not paged",
        ('        self._tpage(t, "PROTECT_FAILED_CLOSING")\n', ""),
    ),
    b(
        "R37",
        f"{PI}::test_r37_exit_sells_refused_over_their_intent_are_journaled_paged_urgent_and_the_stop_kept",
        "oms/manager.py",
        "repeated refused sells are not paged",
        ('                self._tpage(t, "SELL_REFUSED_REPEATEDLY")\n', ""),
    ),
    b(
        "A9",
        f"{CR}::test_every_alerts_the_execution_builds_names_its_role",
        "runtime.py",
        "the gateway's and the jobs' Pager are built with no role (core 0.3.0: anyone claims at 60 s)",
        (
            "    return Alerts.from_secrets(alerts_root(data, job=job), proxy=proxy, owner=alerts_role(job=job))\n",
            "    return Alerts.from_secrets(alerts_root(data, job=job), proxy=proxy, owner=None)\n",
        ),
    ),
    b(
        "A9",
        f"{CR}::test_every_alerts_the_execution_builds_names_its_role",
        "runtime.py",
        "a job's Pager is built under the gateway's role",
        ("    return JOBS_ROLE if job else GATEWAY_ROLE\n", "    return GATEWAY_ROLE\n"),
    ),
    b(
        "A9",
        f"{CR}::test_every_alerts_the_execution_builds_names_its_role",
        "runtime.py",
        "the 09:05 pager check's Alerts is built with no role",
        (
            "    return Alerts.from_secrets(alerts_root(data, job=False), proxy=proxy, owner=JOBS_ROLE)\n",
            "    return Alerts.from_secrets(alerts_root(data, job=False), proxy=proxy)\n",
        ),
    ),
    b(
        "A9",
        f"{CR}::test_no_alerts_in_src_is_built_without_a_role",
        "runtime.py",
        "an Alerts is built under src without `owner=`",
        (
            "    return Alerts.from_secrets(alerts_root(data, job=False), proxy=proxy, owner=JOBS_ROLE)\n",
            "    return Alerts.from_secrets(alerts_root(data, job=False), proxy=proxy)\n",
        ),
    ),
    b(
        "A9",
        f"{CR}::test_the_gateway_raises_its_own_lost_priority_5_page_at_60_s",
        "runtime.py",
        "the gateway's check never asks its Pager for a loss",
        ("            raise PagerUnavailable\n        self.pager.check()\n", "            raise PagerUnavailable\n"),
    ),
    b(
        "A9",
        f"{CR}::test_a_restarted_gateway_raises_its_predecessor_s_lost_page_at_120_s",
        "runtime.py",
        "the gateway's Alerts has no role (a successor claims its predecessor's marker at 60 s)",
        (
            "    return Alerts.from_secrets(alerts_root(data, job=job), proxy=proxy, owner=alerts_role(job=job))\n",
            "    return Alerts.from_secrets(alerts_root(data, job=job), proxy=proxy, owner=None)\n",
        ),
    ),
    b(
        "A9",
        f"{CR}::test_a_job_s_lost_page_at_exit_exits_1_counted_once",
        "runtime.py",
        "a job's Alerts has no role (its Pager's close never counts a spooled page)",
        (
            "    return Alerts.from_secrets(alerts_root(data, job=job), proxy=proxy, owner=alerts_role(job=job))\n",
            "    return Alerts.from_secrets(alerts_root(data, job=job), proxy=proxy, owner=None)\n",
        ),
    ),
    b(
        "A9",
        f"{CR}::test_a_job_page_spooled_at_close_counts_lost_even_if_the_last_flush_sends_it",
        "runtime.py",
        "the loss the job's Pager raised at its close is dropped once the last flush empties the spool",
        (
            "            except Exception:  # noqa: BLE001 — PageLostError: a priority-5 page sent on no channel\n"
            "                lost = True\n",
            "            except Exception:  # noqa: BLE001 — PageLostError: a priority-5 page sent on no channel\n"
            "                pass\n",
        ),
    ),
    b(
        "A9",
        f"{PC}::test_a_pager_check_that_cannot_remove_the_old_pass_overwrites_it_with_a_failing_verdict",
        "jobs.py",
        "an earlier pass that cannot be removed is left standing",
        (
            '            durable_write(path, verdict(dict.fromkeys(PAGER_CHANNELS, "unreachable")))\n',
            "            pass\n",
        ),
    ),
    b(
        "PH",
        f"{CR}::test_a_restarted_gateway_takes_no_entry_until_it_has_claimed_and_raised_its_predecessor_s_page",
        "gateway.py",
        "a restarted gateway takes entries before its predecessor's page is claimed",
        ("            self._predecessor_pages()\n", ""),
    ),
    b(
        "PH",
        f"{CR}::test_the_predecessor_hold_counts_only_other_instances_markers",
        "runtime.py",
        "the gateway's own marker counts as a predecessor's",
        ("            if not mine:\n", "            if True:\n"),
    ),
    b(
        "PH",
        f"{CR}::test_the_predecessor_hold_counts_only_other_instances_markers",
        "runtime.py",
        "a marker that cannot be read is nobody's",
        (
            "            except (OSError, ValueError):\n                data = None\n",
            "            except (OSError, ValueError):\n                continue\n",
        ),
    ),
    b(
        "PH",
        f"{CR}::test_a_fault_reading_the_markers_holds_entries",
        "gateway.py",
        "markers that cannot be read hold nothing",
        ('            ids = {"unreadable"}\n', "            ids = set()\n"),
    ),
    b(
        "PH",
        f"{CR}::test_the_predecessor_hold_never_holds_an_exit_a_stop_or_a_flatten",
        "gateway.py",
        "the hold also refuses exits and flattens",
        (
            '        entry = intent["kind"] == "entry"\n        try:\n',
            "        if PREDECESSOR_HOLD in self.entries_off:\n"
            '            return Result("refused", [PREDECESSOR_HOLD])\n'
            '        entry = intent["kind"] == "entry"\n        try:\n',
        ),
    ),
    b(
        "LP",
        f"{CR}::test_the_lease_outlives_a_predecessor_s_claim_delay",
        "lease/lease.py",
        "a lease shorter than the predecessor's claim delay",
        ("TTL: Final = dt.timedelta(minutes=2)", "TTL: Final = dt.timedelta(minutes=1)"),
    ),
    b(
        "LP",
        f"{CR}::test_serve_never_releases_the_lease_on_stop",
        "lease/lease.py",
        "a release that hands the lease over early",
        (
            'CHECK_SQL: Final = "SELECT',
            'RELEASE_SQL: Final = "DELETE FROM qd_execution_lease WHERE holder = %(holder)s"\nCHECK_SQL: Final = "SELECT',
        ),
    ),
    b(
        "PH",
        f"{CR}::test_runtime_build_wires_the_predecessor_hold_into_the_gateway",
        "runtime.py",
        "the serving gateway is built without the hold",
        ("        predecessor=pages,\n", ""),
    ),
    b(
        "PH",
        f"{CR}::test_the_predecessor_hold_never_holds_an_exit_a_stop_or_a_flatten",
        "gateway.py",
        "the hold turns the fit-to-manage ping unfit",
        (
            '        if "PAGE_LOST" in self.entries_off:  # set by the entry gate here',
            "        if PREDECESSOR_HOLD in self.entries_off:\n            return PREDECESSOR_HOLD\n"
            '        if "PAGE_LOST" in self.entries_off:  # set by the entry gate here',
        ),
    ),
    b(
        "PH",
        f"{CR}::test_the_hold_ends_only_after_a_sweep_that_began_once_the_marker_went_and_hears_its_claim_first",
        "gateway.py",
        "the hold ends as soon as the marker goes, with no sweep after it",
        ("and p.swept_since(self._foreign_gone_seq)", "and True"),
    ),
    b(
        "PH",
        f"{CR}::test_the_hold_ends_only_after_a_sweep_that_began_once_the_marker_went_and_hears_its_claim_first",
        "gateway.py",
        "the hold ends without checking the pager once more",
        ("            self._pager_check_now()  # a claim in that sweep", "            pass  # a claim in that sweep"),
    ),
    b(
        "PH",
        f"{CR}::test_the_hold_ends_once_the_predecessor_s_page_is_delivered",
        "runtime.py",
        "no sweep is ever counted as finished",
        ("                self._sweeps_done = max(self._sweeps_done, n)\n", "                pass\n"),
    ),
    b(
        "PH",
        f"{CR}::test_pages_counts_the_real_pager_s_finished_sweeps",
        "runtime.py",
        "the pager's sweeps are not counted",
        ("            self._count_sweeps(pager)\n", "            pass\n"),
    ),
    b(
        "PH",
        f"{CR}::test_a_hold_that_outlasts_every_claim_is_paged_urgent",
        "gateway.py",
        "a hold past every claim is silent",
        ("                self._condition(PREDECESSOR_HOLD)\n", "                pass\n"),
    ),
    b(
        "R37",
        f"{PI}::test_r37_every_option_sell_refused_leaves_a_bare_position_paged_urgent_twice",
        "oms/manager.py",
        "refused sells (the give-up's flatten included) are not counted",
        ("            t.sell_refusals += 1\n", ""),
    ),
    b(
        "R37",
        f"{PI}::test_r37_every_option_sell_refused_leaves_a_bare_position_paged_urgent_twice",
        "oms/manager.py",
        "a given-up protection is not paged",
        ('        self._tpage(t, "PROTECT_FAILED_CLOSING")\n', ""),
    ),
    b(
        "R37",
        f"{PI}::test_r37_every_sent_record_journals_the_intent_the_broker_was_sent",
        "outbox/store.py",
        "the sent record does not say the intent sent",
        ('            "position_intent": req.position_intent,', '            "position_intent": None,'),
    ),
    b(
        "PH",
        f"{CR}::test_a_gateway_takes_no_entry_before_its_first_full_sweep_even_with_no_marker_left",
        "gateway.py",
        "a gateway takes entries at its start before a sweep has run",
        ("                self._foreign_gone_seq = predecessor.sweep_seq()\n", "                pass\n"),
    ),
    b(
        "JT",
        f"{JT}::test_expiry_sweep_pages_before_its_timeout_however_many_contracts_expire[one-try-overruns]",
        "gateway.py",
        "a sweep sends every instruction whatever the time left",
        ("                if in_time is not None and not in_time():", "                if False:"),
    ),
    b(
        "JT",
        f"{JT}::test_expiry_sweep_pages_before_its_timeout_however_many_contracts_expire[retries-overrun]",
        "jobs.py",
        "a retry starts with no time left for it",
        ("        if done is None and not spent and monotonic() + wait >= end:", "        if False:"),
    ),
    b(
        "JT",
        f"{JT}::test_expiry_sweep_budgets_against_the_timeout_jobs_yaml_gives_it",
        "jobs.py",
        "the budget is not the timeout jobs.yaml gives the job",
        ("EXPIRY_SWEEP_TIMEOUT_S: Final = 600", "EXPIRY_SWEEP_TIMEOUT_S: Final = 900"),
    ),
    b(
        "LU",
        f"{LU}::test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[day]",
        "risk/guard.py",
        "an unreadable day latch is refused as a day loss latch",
        ('        "LATCH_UNREADABLE" if x.endswith(":unreadable") else "LATCH_"', '        "LATCH_"'),
    ),
    b(
        "LU",
        f"{LU}::test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[week]",
        "risk/guard.py",
        "an unreadable week latch is refused as a week loss latch",
        ('        "LATCH_UNREADABLE" if x.endswith(":unreadable") else "LATCH_"', '        "LATCH_"'),
    ),
    b(
        "LU",
        f"{LU}::test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[correlated]",
        "risk/guard.py",
        "an unreadable correlated latch is refused as a correlated loss latch",
        ('        "LATCH_UNREADABLE" if x.endswith(":unreadable") else "LATCH_"', '        "LATCH_"'),
    ),
    b(
        "LU",
        f"{LU}::test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[stop_slippage]",
        "risk/guard.py",
        "an unreadable stop_slippage latch is refused as a stop_slippage loss latch",
        ('        "LATCH_UNREADABLE" if x.endswith(":unreadable") else "LATCH_"', '        "LATCH_"'),
    ),
    b(
        "LU",
        f"{LU}::test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[engine_gap_hunter]",
        "risk/guard.py",
        "an unreadable engine_gap_hunter latch is refused as a engine_gap_hunter loss latch",
        ('        "LATCH_UNREADABLE" if x.endswith(":unreadable") else "LATCH_"', '        "LATCH_"'),
    ),
    b(
        "LU",
        f"{LU}::test_an_unreadable_latch_folder_refuses_entries_as_a_fault",
        "risk/guard.py",
        "an unreadable latch folder is refused as LATCH_FOLDER",
        ('        "LATCH_UNREADABLE" if x.endswith(":unreadable") else "LATCH_"', '        "LATCH_"'),
    ),
    b(
        "LU",
        f"{LU}::test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again",
        "gateway.py",
        "a refusal after the disarm no longer says it was a fault",
        ('        *(["latch:unreadable"] if self.latch_fault and', '        *(["latch:unreadable"] if False and'),
    ),
    b(
        "LU",
        f"{LU}::test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again",
        "gateway.py",
        "an unreadable-latch disarm is not marked a fault",
        ("                self.latch_fault = True\n", "                pass\n"),
    ),
    b(
        "LU",
        f"{LU}::test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again",
        "gateway.py",
        "the mark is lost at a restart",
        (
            "            self.latch_fault = str(DisarmReason.LATCH) in self.disarmed and self._saved_latch_fault(raw)\n",
            "            self.latch_fault = False\n",
        ),
    ),
    b(
        "LU",
        f"{LU}::test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again",
        "gateway.py",
        "the mark is not written with the disarm",
        ('                        "latch_fault": self.latch_fault,', '                        "latch_fault": False,'),
    ),
    b(
        "LU",
        f"{LU}::test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again",
        "gateway.py",
        "a new arming keeps the old mark",
        (
            "        self.arm_seen, self.arming, self.arm_refused, self.disarmed = raw, rec, [], {}\n        self.latch_fault = False\n",
            "        self.arm_seen, self.arming, self.arm_refused, self.disarmed = raw, rec, [], {}\n",
        ),
    ),
    b(
        "LU",
        f"{LU}::test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again",
        "gateway.py",
        "an unreadable latch disarm is not logged with its files",
        ('            self.log("latch_unreadable", latches=unreadable)\n', ""),
    ),
    b(
        "LU",
        f"{LU}::test_a_loss_latch_disarm_carries_disarmed_latch_alone",
        "gateway.py",
        "a fault after a loss disarm marks the loss disarm a fault",
        (
            "            if len(unreadable) == len(active) and str(DisarmReason.LATCH) not in self.disarmed:\n",
            "            if len(unreadable) == len(active):\n",
        ),
    ),
    b(
        "LU",
        f"{LU}::test_a_loss_latch_and_an_unreadable_one_at_once_disarm_as_a_loss_and_page_the_fault",
        "gateway.py",
        "a loss latch beside an unreadable one marks the disarm a fault",
        (
            "            if len(unreadable) == len(active) and str(DisarmReason.LATCH) not in self.disarmed:\n",
            "            if str(DisarmReason.LATCH) not in self.disarmed:\n",
        ),
    ),
    b(
        "LU",
        f"{LU}::test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[corrupt]",
        "gateway.py",
        "a fault mark that cannot be read back counts as a loss",
        ('        self.log("latch_fault_unknown")\n        return True\n', "        return False\n"),
    ),
    b(
        "LU",
        f"{LU}::test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[missing]",
        "gateway.py",
        "a fault mark that cannot be read back counts as a loss",
        ('        self.log("latch_fault_unknown")\n        return True\n', "        return False\n"),
    ),
    b(
        "LU",
        f"{LU}::test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[another_arming]",
        "gateway.py",
        "a fault mark that cannot be read back counts as a loss",
        ('        self.log("latch_fault_unknown")\n        return True\n', "        return False\n"),
    ),
]


# H4 (design 19.0, D-032 PR 7b): the daily report's inputs
H4 = "unit/test_h4_report_inputs.py"
BREAKS += [
    b(
        "H4R",
        f"{H4}::test_h4_protected_events_written",
        "oms/manager.py",
        "a resting stop is not journalled",
        ("            self._protection_seen(t, cur)\n", ""),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_protected_events_written",
        "oms/manager.py",
        "protected is journalled at every poll",
        ("        if t.protected_at and not t.rerest_due:\n            return\n", ""),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_protected_events_written",
        "oms/manager.py",
        "a stop found missing is not journalled",
        (
            '                "protect_missing",\n                t.trade_id,',
            '                "rejected",\n                t.trade_id,',
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_protected_events_written",
        "oms/manager.py",
        "a missing stop that rests again is not rerested",
        ("            t.rerest_due = True\n", ""),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_trade_remembers_it_was_protected_across_a_restart",
        "oms/trades.py",
        "the trade forgets it was protected",
        (
            "    known = {f.name for f in dataclasses.fields(Trade)}\n",
            '    known = {f.name for f in dataclasses.fields(Trade)} - {"protected_at"}\n',
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_evidence_that_cannot_be_written_never_stops_protection[fault0]",
        "outbox/store.py",
        "a journal failure in the evidence stops protection",
        (
            "        except Exception:  # noqa: BLE001 — never into the protective step",
            "        except KeyError:  # noqa: BLE001 — never into the protective step",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_protection_events_are_contract_documents_and_not_legs",
        "outbox/store.py",
        "evidence is replayed as a step of a leg",
        (
            "            if ev in PROTECTION_EVENTS:\n                continue",
            "            if False:\n                continue",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_protection_events_are_contract_documents_and_not_legs",
        "outbox/store.py",
        "the broker's client order id of an OTO leg is journalled as ours",
        ('client_order_id=cid if CLIENT_ORDER_ID_RE.fullmatch(cid or "") else None', "client_order_id=cid or None"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_result_written_every_run",
        "jobs.py",
        "an OK run writes no result",
        (
            "    return exit_code if _eod_result(gw, data_dir, started, out) or exit_code != OK else FAILED",
            "    return exit_code",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_result_written_when_the_run_raises",
        "jobs.py",
        "a run that raises writes no result",
        (
            "    except BaseException:\n        _eod_result(gw, data_dir, started, out)\n        raise",
            "    except BaseException:\n        raise",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_result_when_the_broker_cannot_be_read[err1]",
        "jobs.py",
        "a refused read (401/403) raises out of the reconcile",
        (
            "    except BrokerError:  # unreachable, or refused (401/403)",
            "    except TransportError:  # unreachable, or refused (401/403)",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_orphans_unreadable_is_null_never_zero",
        "jobs.py",
        "unreadable orphans are 0",
        (
            "    if orders is None:\n        return None\n",
            "    if orders is None:\n        return 0\n",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_counts_open_orders_the_journal_does_not_hold",
        "reconcile/eod.py",
        "an order of ours by prefix that the journal does not hold is not an orphan",
        (
            "        known = o.client_order_id in outbox.legs and is_ours(o.client_order_id)",
            "        known = is_ours(o.client_order_id)",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run",
        "jobs.py",
        "a result that could not be written is not paged",
        ('            gw.page("EOD_RESULT_UNWRITTEN")\n', "            pass\n"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run",
        "runtime.py",
        "a lost result page disarms",
        ('frozenset({"OVERNIGHT_HOLD", "EOD_RESULT_UNWRITTEN"})', 'frozenset({"OVERNIGHT_HOLD"})'),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_page_ledger_line_per_page",
        "runtime.py",
        "a page leaves no line",
        ('        self._ledger("page", code, page_priority(code))\n', ""),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_page_ledger_line_per_page",
        "runtime.py",
        "the ledger claims a channel took the page",
        (
            'else ("queued" if self.pager is not None else "no_pager")',
            'else ("sent" if self.pager is not None else "no_pager")',
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_page_ledger_records_a_loss_and_no_pager",
        "runtime.py",
        "a lost page leaves no line",
        ('        self._ledger("lost", None, 5)  # core names no page', "        pass  # core names no page"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_page_ledger_that_cannot_be_written_never_stops_a_page",
        "runtime.py",
        "a ledger that cannot be written stops the page",
        (
            "        except Exception:  # noqa: BLE001 — evidence only: a page is never stopped by its ledger",
            "        except KeyError:  # noqa: BLE001 — evidence only: a page is never stopped by its ledger",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop",
        "reconcile/eod.py",
        "a trade's stop is an orphan",
        ("        if not known and o.id not in leg_ids and (", "        if not known and ("),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop",
        "reconcile/eod.py",
        "an OTO leg known only by its group is an orphan",
        ("and (o.group_id is None or o.group_id not in groups):", "and True:"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_refusal_journals_and_replays_every_code",
        "gateway.py",
        "the gateway journals only the first code of a refusal",
        ("reason_codes=res.codes,  # every code", "reason_codes=res.codes[:1],  # every code"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_refusal_journals_and_replays_every_code",
        "gateway.py",
        "replay restores only the first code of a refusal",
        ('codes = r.get("reason_codes") or [r["reason_code"]]', 'codes = [r["reason_code"]]'),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_legacy_refusal_row_replays_as_its_one_code",
        "gateway.py",
        "a row without reason_codes replays as no code",
        ('codes = r.get("reason_codes") or [r["reason_code"]]', 'codes = r.get("reason_codes") or []'),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_order_event_keeps_reason_code_the_first_of_reason_codes",
        "outbox/journal.py",
        "reason_code is not the first of reason_codes",
        ("    if codes:\n        reason_code = codes[0]", "    if codes:\n        pass"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_order_event_keeps_reason_code_the_first_of_reason_codes",
        "outbox/journal.py",
        "reason_codes are not cut to 16 unique codes",
        (
            "codes = list(dict.fromkeys(c[:32] for c in reason_codes or ()))[:16]",
            "codes = [c[:32] for c in reason_codes or ()]",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_order_event_keeps_reason_code_the_first_of_reason_codes",
        "outbox/journal.py",
        "a one-code rejected row carries no reason_codes",
        ('if reason_codes is None and event == "rejected" and reason_code:', "if False:"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_fill_row_carries_the_brokers_filled_at",
        "outbox/store.py",
        "a fill row carries no broker order",
        ("qty_filled=leg.filled_qty, raw=wire)", "qty_filled=leg.filled_qty)"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]",
        "outbox/store.py",
        "a cancel_confirmed row carries no broker order",
        (
            'self._write(leg, "cancel_confirmed", order=o, raw=wire)',
            'self._write(leg, "cancel_confirmed", order=o)',
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_an_end_row_carries_the_brokers_order[expired-rejected-expired_at]",
        "outbox/store.py",
        "a broker rejected or expired row carries no broker order",
        (
            'reason_code="BROKER_" + leg.state.value.upper(), raw=wire)',
            'reason_code="BROKER_" + leg.state.value.upper())',
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]",
        "outbox/journal.py",
        "raw keeps fields outside the closed list",
        ("if k in BROKER_RAW_KEYS and (", "if ("),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]",
        "outbox/journal.py",
        "raw keeps a nested value under a kept field",
        ("(v is None or isinstance(v, (str, int, float, bool)))", "True"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_every_leg_kind_is_told_apart_by_its_client_order_id",
        "oms/manager.py",
        "a leg's client order id is not its kind's",
        (
            "return client_order_id(t.trade_id, kind, seq)",
            'return client_order_id(t.trade_id, "entry" if kind == "exit" else kind, seq)',
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade",
        "oms/manager.py",
        "a broker-made stop leg's fill is booked with no journal row",
        (
            "                self.s.ob.protection(ev, t.trade_id, t.engine, order=o, filled=True)  # never raises",
            "                pass",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade",
        "oms/manager.py",
        "a broker-made stop leg's partial fill is journaled as a fill",
        ('                ev = "fill" if o.filled_qty >= o.qty else "partial_fill"', '                ev = "fill"'),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child",
        "oms/manager.py",
        "our own leg's fill is journaled a second time, as a child",
        ('            if not CLIENT_ORDER_ID_RE.fullmatch(o.client_order_id or "") and (', "            if ("),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child",
        "oms/manager.py",
        "a broker-made order of another group is journaled as this trade's",
        (
            "                o.id == t.stop_broker_id or (t.group_id and o.group_id == t.group_id)",
            "                True",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade",
        "outbox/store.py",
        "a child fill row carries no broker order",
        (
            "                    raw=broker_raw(order) if filled or keep_order else None,",
            "                    raw=None,",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first",
        "oms/manager.py",
        "a stop that filled before a poll saw it resting gets no protected row",
        ("                if not t.protected_at:\n", "                if False:\n"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first",
        "outbox/store.py",
        "the protected row written at a fill carries no broker order (no submitted_at)",
        ("raw=broker_raw(order) if filled or keep_order else None,", "raw=broker_raw(order) if filled else None,"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first",
        "oms/manager.py",
        "the trade does not remember it was protected",
        ("                    t.protected_at = to_utc_iso(at)", "                    pass"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault",
        "gateway.py",
        "a disarm reason core does not know is LATCH (an explained loss to the scorer)",
        (
            "    return code if code in DisarmReason.__members__ else DisarmReason.CONTRACT_MISMATCH.value",
            "    return code if code in DisarmReason.__members__ else DisarmReason.LATCH.value",
        ),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault",
        "gateway.py",
        "disarm journals a reason it was given as it is",
        ("            code = fault_code(reason)", "            code = str(reason)"),
    ),
    b(
        "H4R",
        f"{H4}::test_h4_a_journaled_disarm_reason_core_does_not_know_replays_as_a_fault",
        "gateway.py",
        "a journaled disarm reason core does not know is restored as it is",
        (
            'self._journal_disarms[fault_code(r["reason_code"])] = str(r["ts"])',
            'self._journal_disarms[str(r["reason_code"])] = str(r["ts"])',
        ),
    ),
]


# B1R: an engine's state read is answered from the kept state while a poll holds the lock in a slow broker read (for
# a hold past the 1 s wait, from an answer at most 15 s old), and a long hold is logged with its slowest read. G-2: the
# kept answers are dropped when the arming ends or changes and when a poll raised, an answer is not given past its
# arming's end, and the publish beat keeps none. B1b (an owed stop sent before the poll's reads) is not built: its
# wait is measured
B1R = "unit/test_b1_slow_broker_read.py"
B1K = "unit/test_b1_kept_state.py"
B1W = "unit/test_b1_owed_stop_wait.py"
BREAKS += [
    b(
        "B1R",
        f"{B1R}::test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read[positions]",
        "gateway.py",
        "the read waits for the lock however long the poll holds it",
        (
            "            answer = self._kept_answer(engine)",
            "            answer = None",
        ),
    ),
    b(
        "B1R",
        f"{B1R}::test_b1_with_a_position_open_the_answer_comes_in_time_and_shows_the_stop_kept",
        "gateway.py",
        "the read waits for the lock however long the poll holds it (a position open)",
        (
            "            answer = self._kept_answer(engine)",
            "            answer = None",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_wait_for_the_lock_is_the_hold_that_is_logged_as_slow",
        "gateway.py",
        "the wait for the lock is a fifth of a second",
        (
            "STATE_LOCK_S = 1.0\n",
            "STATE_LOCK_S = 0.2\n",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_lock_let_go_within_the_wait_is_answered_fresh_not_from_the_kept_state",
        "gateway.py",
        "the read does not wait for the lock at all: any hold is answered from the kept state",
        (
            "        if not self.lock.acquire(timeout=STATE_LOCK_S):",
            "        if not self.lock.acquire(blocking=False):",
        ),
    ),
    b(
        "B1R",
        f"{B1R}::test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read[account]",
        "gateway.py",
        "a poll keeps no state for the reads",
        (
            "                self._keep_states()  # not after a raise",
            "                pass  # not after a raise",
        ),
    ),
    b(
        "B1R",
        f"{B1R}::test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read[open_orders]",
        "gateway.py",
        "the kept answer is given under the time it was built at, so its age does not show",
        (
            '        answer = {**copy.deepcopy(kept[1]), "as_of": to_utc_iso(now)}',
            "        answer = copy.deepcopy(kept[1])",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_engines_own_read_under_the_lock_is_kept_too",
        "gateway.py",
        "an engine's own read under the lock is not kept",
        (
            "            self._keep(engine, copy.deepcopy(doc))  # the caller owns",
            "            pass  # the caller owns",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_kept_answer_is_the_last_one_built_under_the_lock_with_only_as_of_new",
        "gateway.py",
        "the kept answer is given under the time it was built at, so its age does not show",
        (
            '        answer = {**copy.deepcopy(kept[1]), "as_of": to_utc_iso(now)}',
            "        answer = copy.deepcopy(kept[1])",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_kept_answer_after_a_poll_is_the_state_that_poll_ended_with",
        "gateway.py",
        "a poll keeps no state for the reads",
        (
            "                self._keep_states()  # not after a raise",
            "                pass  # not after a raise",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits",
        "gateway.py",
        "a kept answer is given however old it is",
        (
            "        if kept is None or not 0 <= self.monotonic() - kept[0] <= KEPT_MAX_AGE_S:",
            "        if kept is None:",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits",
        "gateway.py",
        "the limit of age is 16 s",
        (
            "KEPT_MAX_AGE_S = 15.0\n",
            "KEPT_MAX_AGE_S = 16.0\n",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits",
        "gateway.py",
        "an answer exactly 15 s old is not given",
        (
            "        if kept is None or not 0 <= self.monotonic() - kept[0] <= KEPT_MAX_AGE_S:",
            "        if kept is None or not 0 <= self.monotonic() - kept[0] < KEPT_MAX_AGE_S:",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_with_nothing_kept_the_read_waits_for_the_lock_and_no_answer_is_made_up",
        "gateway.py",
        "with nothing kept an answer is made up",
        (
            "            answer = self._kept_answer(engine)",
            '            answer = self._kept_answer(engine) or {"engine": engine, "armed": False, "positions": []}',
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_caller_that_changes_its_answer_changes_no_later_one",
        "gateway.py",
        "the answer handed to a caller is the kept one itself",
        (
            "            self._keep(engine, copy.deepcopy(doc))  # the caller owns",
            "            self._keep(engine, doc)  # the caller owns",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_caller_that_changes_its_answer_changes_no_later_one",
        "gateway.py",
        "a kept answer is handed out with its own lists",
        (
            '        answer = {**copy.deepcopy(kept[1]), "as_of": to_utc_iso(now)}',
            '        answer = {**kept[1], "as_of": to_utc_iso(now)}',
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_an_answer_kept_from_before_a_disarm_is_never_given_after_it",
        "gateway.py",
        "an answer kept from before a disarm is given after it",
        (
            "            self._drop_kept()  # B1: before the disarm takes its time, so no kept answer is stamped later than it\n",
            "            pass\n",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_says_armed_after_a_latch_disarmed",
        "gateway.py",
        "an answer kept from before a latch disarmed is given after it",
        (
            "            self._drop_kept()  # B1: before the disarm takes its time, so no kept answer is stamped later than it\n",
            "            pass\n",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_disarm_drops_the_kept_answers_before_it_takes_its_time",
        "gateway.py",
        "a disarm takes its time first and drops the kept answers after (G-2)",
        (
            "            self._drop_kept()  # B1: before the disarm takes its time, so no kept answer is stamped later than it\n            self.disarmed[code] = to_utc_iso(self.now())\n",
            "            self.disarmed[code] = to_utc_iso(self.now())\n            self._drop_kept()  # B1: before the disarm takes its time, so no kept answer is stamped later than it\n",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_says_armed_after_a_poll_has_read_the_owners_withdrawal",
        "gateway.py",
        "the kept answer says armed after a poll has read the withdrawal (G-2)",
        (
            "                self._drop_kept()  # G-2: no kept answer says armed once the withdrawal is read",
            "                pass  # G-2: no kept answer says armed once the withdrawal is read",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_from_before_an_arming_was_taken_is_given_after_it",
        "gateway.py",
        "an answer kept before an arming was taken is given after it (G-2)",
        (
            "        self._drop_kept()  # G-2: an answer kept before this arming was taken",
            "        pass  # G-2: an answer kept before this arming was taken",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_from_before_an_arming_was_restored_is_given_after_it",
        "gateway.py",
        "an answer kept before an arming was restored is given after it (G-2)",
        (
            "            self._drop_kept()  # G-2: an answer kept before the arming was restored",
            "            pass  # G-2: an answer kept before the arming was restored",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_read_overtaken_by_a_disarm_does_not_give_the_kept_answer_it_had_taken[monotonic]",
        "gateway.py",
        "a read gives the kept answer it took although it was dropped meanwhile (G-2)",
        (
            "        return answer if self._kept.get(engine) is kept else None",
            "        return answer",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_read_overtaken_by_a_disarm_does_not_give_the_kept_answer_it_had_taken[now]",
        "gateway.py",
        "the read looks again before it reads the clock for the answer's time, not last (G-2)",
        (
            "        now = self.now()\n        if kept[2] is not None and now >= kept[2]:",
            "        if self._kept.get(engine) is not kept:\n            return None\n        now = self.now()\n        if kept[2] is not None and now >= kept[2]:",
        ),
        (
            "        return answer if self._kept.get(engine) is kept else None",
            "        return answer",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_from_before_a_kill_is_given_once_a_poll_has_read_it",
        "gateway.py",
        "a kill read by a poll drops no kept answer (G-2)",
        (
            "                self._drop_kept_on_kill()\n",
            "",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_from_before_a_kill_is_given_once_a_poll_has_read_it",
        "gateway.py",
        "the kept answers are dropped after the kill is applied, not before (G-2)",
        (
            "                self._drop_kept_on_kill()\n                self.kill.apply(list(self.engines), self.positions, self.open_orders, self.market_halt)\n",
            "                self.kill.apply(list(self.engines), self.positions, self.open_orders, self.market_halt)\n                self._drop_kept_on_kill()\n",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_poll_that_reads_the_kill_it_knew_keeps_the_kept_answers[0]",
        "gateway.py",
        "every poll drops the kept answers at its kill step",
        (
            '            if (doc["kill_state"], doc["kill_unreadable"]) != (\n                int(k.state) if k.state is not None else 0,\n                k.unreadable,\n            ):\n                del self._kept[e]',
            "            if doc is not None:\n                del self._kept[e]",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_poll_that_reads_the_kill_it_knew_keeps_the_kept_answers[1]",
        "gateway.py",
        "a kill in force drops the kept answers at every poll",
        (
            '            if (doc["kill_state"], doc["kill_unreadable"]) != (\n                int(k.state) if k.state is not None else 0,\n                k.unreadable,\n            ):\n                del self._kept[e]',
            "            if k.state is not None:\n                del self._kept[e]",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_kill_file_that_became_unreadable_at_the_same_state_drops_the_kept_answer",
        "gateway.py",
        "only the kill state is compared, not whether the file could be read",
        (
            '            if (doc["kill_state"], doc["kill_unreadable"]) != (\n                int(k.state) if k.state is not None else 0,\n                k.unreadable,\n            ):\n                del self._kept[e]',
            '            if doc["kill_state"] != (int(k.state) if k.state is not None else 0):\n                del self._kept[e]',
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_kill_for_one_engine_drops_that_engines_kept_answer_only",
        "gateway.py",
        "a kill for one engine drops every engine's kept answer",
        (
            '            if (doc["kill_state"], doc["kill_unreadable"]) != (\n                int(k.state) if k.state is not None else 0,\n                k.unreadable,\n            ):\n                del self._kept[e]',
            '            if (doc["kill_state"], doc["kill_unreadable"]) != (\n                int(k.state) if k.state is not None else 0,\n                k.unreadable,\n            ):\n                self._kept.clear()\n                return',
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_says_armed_after_the_armings_time_is_over",
        "gateway.py",
        "a kept answer says armed after the arming's time is over (G-2)",
        (
            "        if kept[2] is not None and now >= kept[2]:",
            "        if False:",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_no_answer_says_armed_after_the_armings_time_is_over",
        "gateway.py",
        "the end of the arming is not kept with the answer",
        (
            "        self._kept[engine] = (self.monotonic(), doc, arm.expires_at if arm is not None else None)",
            "        self._kept[engine] = (self.monotonic(), doc, None)",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_kept_answer_is_given_up_to_the_armings_end_and_not_at_it",
        "gateway.py",
        "a kept answer is still given at the arming's end",
        (
            "        if kept[2] is not None and now >= kept[2]:",
            "        if kept[2] is not None and now > kept[2]:",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_kept_answer_with_no_arming_has_no_end_and_is_given",
        "gateway.py",
        "a kept answer with no arming is never given",
        (
            "        if kept[2] is not None and now >= kept[2]:",
            "        if kept[2] is None or now >= kept[2]:",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_after_a_poll_that_raised_no_earlier_kept_answer_is_given",
        "gateway.py",
        "a poll that raised leaves the earlier kept answers (G-2)",
        (
            "                self._drop_kept()  # G-2: nor is an earlier answer given after a poll that raised",
            "                pass  # G-2: nor is an earlier answer given after a poll that raised",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_after_a_poll_that_raised_no_earlier_kept_answer_is_given",
        "gateway.py",
        "a poll that raised keeps the state it stopped in",
        (
            "                self._drop_kept()  # G-2: nor is an earlier answer given after a poll that raised",
            "                self._keep_states()  # G-2: nor is an earlier answer given after a poll that raised",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected[account]",
        "gateway.py",
        "a poll that raised leaves the earlier kept answers (G-2)",
        (
            "                self._drop_kept()  # G-2: nor is an earlier answer given after a poll that raised",
            "                pass  # G-2: nor is an earlier answer given after a poll that raised",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected[contracts_ok]",
        "gateway.py",
        "a poll that raised leaves the earlier kept answers (G-2)",
        (
            "                self._drop_kept()  # G-2: nor is an earlier answer given after a poll that raised",
            "                pass  # G-2: nor is an earlier answer given after a poll that raised",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected[kill]",
        "gateway.py",
        "a poll that raised leaves the earlier kept answers (G-2)",
        (
            "                self._drop_kept()  # G-2: nor is an earlier answer given after a poll that raised",
            "                pass  # G-2: nor is an earlier answer given after a poll that raised",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_publish_beat_keeps_no_answer",
        "gateway.py",
        "the publish beat keeps each engine's answer (G-2)",
        (
            "            st = self._engine_state(e)  # G-2",
            "            st = self.engine_state(e)  # G-2",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_snapshot_is_built_from_the_gateways_state_never_from_a_kept_answer",
        "gateway.py",
        "the snapshot is built from a kept answer",
        (
            "            st = self._engine_state(e)  # G-2",
            "            st = self._kept_answer(e) or self._engine_state(e)  # G-2",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_age_of_a_kept_answer_is_counted_on_the_monotonic_clock_not_the_wall_clock",
        "gateway.py",
        "the age of a kept answer is taken on the wall clock (G-4)",
        (
            "        if kept is None or not 0 <= self.monotonic() - kept[0] <= KEPT_MAX_AGE_S:",
            "        if kept is None or not 0 <= self.now().timestamp() - kept[0] <= KEPT_MAX_AGE_S:",
        ),
        (
            "        self._kept[engine] = (self.monotonic(), doc, arm.expires_at if arm is not None else None)",
            "        self._kept[engine] = (self.now().timestamp(), doc, arm.expires_at if arm is not None else None)",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_hold_of_exactly_two_seconds_is_not_logged_and_a_longer_one_is[2.0-False]",
        "gateway.py",
        "a hold of exactly 2 s is logged (G-4)",
        (
            "        if held_s <= LOCK_HOLD_LOG_S:",
            "        if held_s < LOCK_HOLD_LOG_S:",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_hold_of_exactly_two_seconds_is_not_logged_and_a_longer_one_is[2.0009765625-True]",
        "gateway.py",
        "a hold just over 2 s is not logged",
        (
            "LOCK_HOLD_LOG_S = 2.0  # B1",
            "LOCK_HOLD_LOG_S = 2.001  # B1",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_an_answer_that_cannot_be_built_at_the_end_of_a_poll_does_not_leave_the_older_one",
        "gateway.py",
        "an answer that cannot be built leaves the older kept one (G-4)",
        (
            "                self._kept.pop(e, None)",
            "                pass",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_the_reads_named_in_a_hold_line_are_those_of_its_own_poll",
        "gateway.py",
        "the view's reads are not counted anew at every poll (G-4)",
        (
            "            start, self._view_reads = self.monotonic(), []",
            "            start = self.monotonic()",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_poll_that_raised_still_logs_how_long_it_held_the_lock",
        "gateway.py",
        "a poll that raised logs no hold (G-4)",
        (
            "            finally:\n                self._log_hold(self.monotonic() - start)",
            "            else:\n                self._log_hold(self.monotonic() - start)",
        ),
    ),
    b(
        "B1R",
        f"{B1R}::test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it[account]",
        "gateway.py",
        "a long lock hold is not logged",
        (
            "        if held_s <= LOCK_HOLD_LOG_S:",
            "        if True:",
        ),
    ),
    b(
        "B1R",
        f"{B1R}::test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it[positions]",
        "gateway.py",
        "the line names the first read, not the slowest",
        (
            "        read, read_s = max(self._view_reads, key=lambda x: x[1], default=(None, None))",
            "        read, read_s = self._view_reads[0] if self._view_reads else (None, None)",
        ),
    ),
    b(
        "B1R",
        f"{B1R}::test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it[open_orders]",
        "gateway.py",
        "the open-orders read is not timed",
        (
            '            open_orders = self._timed("open_orders", self.b.open_orders)',
            "            open_orders = self.b.open_orders()",
        ),
    ),
    b(
        "B1R",
        f"{B1R}::test_b1_new_requirement_a_poll_whose_reads_are_quick_logs_no_lock_hold",
        "gateway.py",
        "every poll logs a lock hold",
        (
            "        if held_s <= LOCK_HOLD_LOG_S:",
            "        if held_s <= 0:",
        ),
    ),
    b(
        "B1R",
        f"{B1K}::test_b1_a_slow_read_that_fails_is_named_in_the_lock_hold_line[account]",
        "gateway.py",
        "a read that raises is not timed",
        (
            "        try:\n            return call()\n        finally:\n            self._view_reads.append((read, self.monotonic() - start))",
            "        got = call()\n        self._view_reads.append((read, self.monotonic() - start))\n        return got",
        ),
    ),
    b(
        "B1R",
        f"{B1W}::test_b1b_measured_an_owed_stop_rests_in_the_same_poll_after_three_reads_at_the_read_limit",
        "gateway.py",
        "the protective work of a poll is not done",
        (
            "            if account is not None or self._snapshot_usable():",
            "            if False:",
        ),
    ),
]


# QD-DEC-0005 (D-032): the account is verified before any send, in every process that sends; F5's trading level is
# exact and its approved level at least that (owner, 21 Dec 2026)
G = "unit/test_d032_account_gate.py"
BREAKS += [
    b(
        "D032",
        f"{G}::test_b1_send_refused_until_verified",
        "broker/alpaca.py",
        "the adapter sends before its account is verified",
        ("        if not self.account_verified:  # QD-DEC-0005", "        if False:  # QD-DEC-0005"),
    ),
    b(
        "D032",
        f"{G}::test_d032_startup_mismatch_refuses_every_send_and_is_never_undone",
        "broker/alpaca.py",
        "a refused account is not kept",
        (
            "        if codes:\n            self.account_refused = codes",
            "        if False:\n            self.account_refused = codes",
        ),
    ),
    b(
        "D032",
        f"{G}::test_d032_startup_mismatch_refuses_every_send_and_is_never_undone",
        "broker/alpaca.py",
        "a later read undoes a refusal",
        ("        if self._verified or self.account_refused:\n", "        if self._verified:\n"),
    ),
    b(
        "D032",
        f"{G}::test_d032_startup_unreadable_starts_unverified[401]",
        "broker/alpaca.py",
        "a key the host refuses stops the start's tries",
        ("            except BrokerError:  # unreachable", "            except TransportError:  # unreachable"),
    ),
    b(
        "D032",
        f"{G}::test_d032_startup_unreadable_starts_unverified[503]",
        "broker/alpaca.py",
        "the start's check is one try",
        ("        for i in range(VERIFY_TRIES):", "        for i in range(1):"),
    ),
    b(
        "D032",
        f"{G}::test_d032_the_sender_holds_a_send_before_journalling",
        "oms/sender.py",
        "an order is journalled and sent while unverified",
        (
            "        if not self.b.account_verified:\n            # QD-DEC-0005",
            "        if False:\n            # QD-DEC-0005",
        ),
    ),
    b(
        "D032",
        f"{G}::test_d032_unverified_refuses_every_send",
        "oms/sender.py",
        "a cancel is asked while unverified",
        (
            "        if not self.b.account_verified:  # QD-DEC-0005: not sent",
            "        if False:  # QD-DEC-0005: not sent",
        ),
    ),
    b(
        "D032",
        f"{G}::test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages",
        "gateway.py",
        "an unverified start takes entries before its first poll",
        (
            '            self.entries_off.add("ACCOUNT_UNVERIFIED")  # paged by the poll',
            "            pass  # paged by the poll",
        ),
    ),
    b(
        "D032",
        f"{G}::test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages",
        "gateway.py",
        "arming passes an unverified account",
        ('            own.append("ACCOUNT_UNVERIFIED")', "            pass"),
    ),
    b(
        "D032",
        f"{G}::test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages",
        "gateway.py",
        "an unverified poll is not paged",
        ('        self._condition("ACCOUNT_UNVERIFIED")\n', ""),
    ),
    b(
        "D032",
        f"{G}::test_d032_a_refused_account_read_is_no_view_not_a_failed_poll",
        "gateway.py",
        "a 401 on the account read fails the poll",
        (
            "        except BrokerError:  # unreachable, or refused",
            "        except TransportError:  # unreachable, or refused",
        ),
    ),
    b(
        "D032",
        f"{G}::test_d032_serve_refuses_to_start_on_a_refused_account",
        "__main__.py",
        "serve starts on a refused account",
        (
            "            if account_refused(broker, pages, log):\n                return",
            "            if False:\n                return",
        ),
    ),
    b(
        "D032",
        f"{G}::test_d032_serve_starts_unverified_and_exits_when_a_poll_finds_another_account",
        "__main__.py",
        "a poll that finds another account goes on",
        ("            if not refused and account_refused(broker, pages, log):", "            if False:"),
    ),
    b(
        "D032",
        f"{G}::test_b1_expiry_sweep_verifies_first[refused0-paged0]",
        "__main__.py",
        "the expiry sweep sends without verifying",
        (
            '"expiry-sweep": lambda: verify_to_send(broker, pages, log) or jobs.expiry_sweep(gw, started=started),',
            '"expiry-sweep": lambda: jobs.expiry_sweep(gw, started=started),',
        ),
    ),
    b(
        "D032",
        f"{G}::test_d032_the_sweeps_budget_counts_the_account_check",
        "__main__.py",
        "the sweep's budget starts after the account check",
        ("jobs.expiry_sweep(gw, started=started)", "jobs.expiry_sweep(gw)"),
    ),
    b(
        "D032",
        f"{G}::test_d032_an_exit_refused_while_unverified_goes_out_on_a_re_post",
        "gateway.py",
        "an exit refused while unverified is refused for the session",
        ('        "ACCOUNT_UNVERIFIED",\n        "BROKER_UNREADABLE",\n', '        "BROKER_UNREADABLE",\n'),
    ),
    b(
        "D032",
        f"{G}::test_d032_old_journal_ref_refused",
        "runtime.py",
        "another account's journal is taken",
        ('    if not records or records[0].get("account_ref") != account_ref:', "    if not records:"),
    ),
    b(
        "D032",
        f"{G}::test_d032_account_ref_required",
        "config.py",
        "the account ref has a default",
        (
            '        account_ref = environ.get("QD_ACCOUNT_REF", "")',
            '        account_ref = environ.get("QD_ACCOUNT_REF", "live-main")',
        ),
    ),
    b(
        "D032",
        f"{G}::test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it[2-3-False]",
        "risk/guard.py",
        "a trading level above the limit passes",
        ("and trading == lim.account_options_level", "and trading >= lim.account_options_level"),
    ),
    b(
        "D032",
        f"{G}::test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it[1-2-False]",
        "risk/guard.py",
        "an approved level below the limit passes",
        ("and approved >= lim.account_options_level", "and True"),
    ),
    b(
        "D032",
        f"{G}::test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it[None-2-False]",
        "risk/guard.py",
        "an approved level the broker did not send passes",
        (
            "and approved is not None\n        and approved >= lim.account_options_level",
            "and (approved is None or approved >= lim.account_options_level)",
        ),
    ),
    b(
        "D032",
        f"{G}::test_b3_an_account_trading_above_level_2_cannot_arm",
        "risk/guard.py",
        "the arming's F5 ignores the trading level",
        ("and trading == lim.account_options_level", ""),
    ),
    b(
        "D032",
        f"{G}::test_b3_an_account_approved_at_3_and_trading_at_2_arms",
        "risk/guard.py",
        "the approved level must equal the limit (an account approved at 3 cannot arm)",
        ("and approved >= lim.account_options_level", "and approved == lim.account_options_level"),
    ),
    b(
        "D032",
        f"{G}::test_d032_no_paper_word_in_src_but_provenance",
        "../../scripts/check_no_paper_host.py",
        "the word rule unchecked",
        ("            elif _source(f):", "            elif False:"),
    ),
]


# R1: a position finding is confirmed for the symbol it was made on, at two views in a row
R1 = "unit/test_r1_confirm_by_symbol.py"
R1S = "unit/test_r1_short_by_symbol.py"
R1F = "unit/test_r1_shortfall_confirmed.py"
R1V = "unit/test_r1_views_in_a_row.py"
BREAKS += [
    b(
        "R1",
        f"{R1}::test_r1_an_unknown_position_on_one_symbol_then_on_another_is_not_confirmed",
        "gateway.py",
        "a position finding is confirmed by its code alone",
        (
            "        confirmed = {c for c, _ in rep.position_findings & self._position_findings}",
            "        confirmed = found & {c for c, _ in self._position_findings}",
        ),
    ),
    b(
        "R1",
        f"{R1}::test_r1_an_unknown_position_on_one_symbol_then_on_another_is_not_confirmed",
        "reconcile/poll.py",
        "an unknown position is reported without its symbol",
        ('rep.position_findings.add(("UNKNOWN_POSITION", sym))', 'rep.position_findings.add(("UNKNOWN_POSITION", ""))'),
    ),
    b(
        "R1",
        f"{R1}::test_r1_a_shortfall_on_one_trade_then_on_another_is_not_confirmed",
        "reconcile/poll.py",
        "a shortfall is reported without its symbol",
        (
            'rep.position_findings.add(("POSITION_SHORTFALL", sym))',
            'rep.position_findings.add(("POSITION_SHORTFALL", ""))',
        ),
    ),
    b(
        "R1",
        f"{R1S}::test_r1_a_short_position_on_one_symbol_then_on_another_is_not_confirmed",
        "reconcile/poll.py",
        "a short position is reported without its symbol",
        ('rep.position_findings.add(("SHORT_POSITION", sym))', 'rep.position_findings.add(("SHORT_POSITION", ""))'),
    ),
    b(
        "R1",
        f"{R1}::test_r1_a_finding_that_skips_a_poll_is_not_confirmed_by_its_return",
        "gateway.py",
        "what earlier views held is added to, not replaced",
        (
            "        self._position_findings = set(rep.position_findings)",
            "        self._position_findings |= rep.position_findings",
        ),
    ),
    b(
        "R1",
        f"{R1}::test_r1_the_same_finding_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed",
        "gateway.py",
        "a position finding is never confirmed",
        (
            "        confirmed = {c for c, _ in rep.position_findings & self._position_findings}",
            "        confirmed: set[str] = set()",
        ),
    ),
    b(
        "R1",
        f"{R1S}::test_r1_a_short_position_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed",
        "reconcile/poll.py",
        "a short position is reported under no finding the gateway can confirm",
        ('rep.position_findings.add(("SHORT_POSITION", sym))', "pass"),
    ),
    b(
        "R1",
        f"{R1}::test_r1_a_symbol_seen_twice_is_confirmed_whatever_else_the_second_poll_finds",
        "gateway.py",
        "a second symbol seen for the first time hides the first",
        (
            "        confirmed = {c for c, _ in rep.position_findings & self._position_findings}",
            "        confirmed = {c for c, _ in rep.position_findings & self._position_findings} if rep.position_findings <= self._position_findings else set()",
        ),
    ),
    b(
        "R1",
        f"{R1F}::test_r1_a_shortfall_on_the_same_trade_at_two_polls_in_a_row_is_confirmed",
        "reconcile/poll.py",
        "a shortfall is reported under no finding the gateway can confirm",
        ('            rep.position_findings.add(("POSITION_SHORTFALL", sym))', "            pass"),
    ),
    b(
        "R1",
        f"{R1F}::test_r1_a_shortfall_that_stays_on_one_trade_is_confirmed_while_another_trade_lags_once",
        "gateway.py",
        "a second trade seen short for the first time hides the first",
        (
            "        confirmed = {c for c, _ in rep.position_findings & self._position_findings}",
            "        same = rep.position_findings == self._position_findings\n"
            "        confirmed = {c for c, _ in rep.position_findings} if same else set()",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_the_bound_is_five_views",
        "gateway.py",
        "the bound is six views",
        (
            "R1_VIEWS_IN_A_ROW: Final = 5",
            "R1_VIEWS_IN_A_ROW: Final = 6",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_a_finding_that_moves_between_symbols_is_confirmed_at_the_fifth_view_in_a_row",
        "gateway.py",
        "a finding that moves between symbols is never confirmed",
        (
            "        if self._finding_views >= R1_VIEWS_IN_A_ROW:",
            "        if False:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_a_finding_that_moves_between_symbols_is_confirmed_at_the_fifth_view_in_a_row",
        "gateway.py",
        "the bound is one view later",
        (
            "        if self._finding_views >= R1_VIEWS_IN_A_ROW:",
            "        if self._finding_views > R1_VIEWS_IN_A_ROW:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view[A_B_clean_repeated]",
        "gateway.py",
        "a view with no finding starts the count again (G-1)",
        (
            "            self._clean_views += 1\n            if self._clean_views >= R1_VIEWS_IN_A_ROW:",
            "            self._clean_views += 1\n            if True:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view[A_B_A_B_clean_twenty_times]",
        "gateway.py",
        "a view with no finding starts the count again (G-1)",
        (
            "            self._clean_views += 1\n            if self._clean_views >= R1_VIEWS_IN_A_ROW:",
            "            self._clean_views += 1\n            if True:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view[A_clean_repeated]",
        "gateway.py",
        "a view with no finding starts the count again (G-1)",
        (
            "            self._clean_views += 1\n            if self._clean_views >= R1_VIEWS_IN_A_ROW:",
            "            self._clean_views += 1\n            if True:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_four_finding_views_around_a_clean_one_are_not_confirmed_yet",
        "gateway.py",
        "the fourth finding view confirms",
        (
            "        if self._finding_views >= R1_VIEWS_IN_A_ROW:",
            "        if self._finding_views >= R1_VIEWS_IN_A_ROW - 1:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_four_clean_views_in_a_row_do_not_start_the_count_again",
        "gateway.py",
        "four clean views in a row start the count again",
        (
            "            if self._clean_views >= R1_VIEWS_IN_A_ROW:",
            "            if self._clean_views >= R1_VIEWS_IN_A_ROW - 1:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_five_clean_views_in_a_row_start_the_count_again",
        "gateway.py",
        "the count never starts again",
        (
            "                self._finding_views = 0  # G-1",
            "                pass  # G-1",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_five_clean_views_in_a_row_start_the_count_again",
        "gateway.py",
        "six clean views in a row are needed",
        (
            "            if self._clean_views >= R1_VIEWS_IN_A_ROW:",
            "            if self._clean_views > R1_VIEWS_IN_A_ROW:",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_clean_views_count_towards_the_restart_only_in_a_row",
        "gateway.py",
        "clean views are counted whether in a row or not",
        (
            "            self._finding_views, self._clean_views = self._finding_views + 1, 0",
            "            self._finding_views += 1",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_the_count_does_not_start_again_once_it_has_confirmed",
        "gateway.py",
        "the count starts again after it confirmed (G-4)",
        (
            "            confirmed = found  # too many finding views",
            "            confirmed, self._finding_views = found, 0  # too many finding views",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_the_fifth_view_confirms_its_own_findings_whatever_their_code",
        "gateway.py",
        "the bound confirms unknown positions only",
        (
            "            confirmed = found  # too many finding views",
            '            confirmed = found & {"UNKNOWN_POSITION"}  # too many finding views',
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_the_same_symbol_under_another_code_is_a_first_sighting",
        "gateway.py",
        "a finding is confirmed by symbol whatever the code (G-4)",
        (
            "        confirmed = {c for c, _ in rep.position_findings & self._position_findings}",
            "        confirmed = found if {x for _, x in rep.position_findings} & {x for _, x in self._position_findings} else set()",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_a_poll_with_no_view_neither_counts_nor_starts_the_count_again",
        "gateway.py",
        "a poll with no view is counted",
        (
            "        except BrokerError:  # unreachable, or refused (a 401/403 key): no view, and the poll goes on (QD-DEC-0005)\n            return None",
            "        except BrokerError:  # unreachable, or refused (a 401/403 key): no view, and the poll goes on (QD-DEC-0005)\n            self._finding_views += 1\n            return None",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_a_poll_with_no_view_neither_counts_nor_starts_the_count_again",
        "gateway.py",
        "a poll with no view starts the count again",
        (
            "        except BrokerError:  # unreachable, or refused (a 401/403 key): no view, and the poll goes on (QD-DEC-0005)\n            return None",
            "        except BrokerError:  # unreachable, or refused (a 401/403 key): no view, and the poll goes on (QD-DEC-0005)\n            self._finding_views = 0\n            return None",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_the_same_symbol_at_two_views_is_still_confirmed_at_the_second",
        "gateway.py",
        "only the bound confirms: the same symbol at two views does not",
        (
            "        confirmed = {c for c, _ in rep.position_findings & self._position_findings}",
            "        confirmed: set[str] = set()",
        ),
    ),
    b(
        "R1",
        f"{R1V}::test_r1_the_same_symbol_twice_is_confirmed_before_the_bound_is_reached",
        "gateway.py",
        "under the bound nothing is confirmed",
        (
            "            confirmed = found  # too many finding views",
            "            confirmed = found\n        else:\n            confirmed = set()  # too many finding views",
        ),
    ),
]


# D-032 (QD-DEC-0005): the environment is the owner's policy's, and only the policy's
GE = "unit/test_d032_env.py"
BREAKS += [
    b(
        "D032",
        f"{GE}::test_d032_account_ref_required_and_equal_to_policy[desk-other]",
        "runtime.py",
        "a ref the policy does not name starts",
        ("    if settings.account_ref != policy.account_ref:", "    if False:"),
    ),
    b(
        "D032",
        f"{GE}::test_d032_paper_policy_builds_paper_host_and_reads_paper_keys[paper-PA0000000042]",
        "runtime.py",
        "the live key pair is read whatever the policy says",
        (
            "    key_id, secret_key = read_broker_keys(policy.env)",
            "    key_id, secret_key = read_broker_keys(Environment.LIVE)",
        ),
    ),
    b(
        "D032",
        f"{GE}::test_d032_paper_policy_builds_paper_host_and_reads_paper_keys[paper-PA0000000042]",
        "runtime.py",
        "the adapter is built for live whatever the policy says",
        ("        secret_key,\n        policy.env,", "        secret_key,\n        Environment.LIVE,"),
    ),
    b(
        "D032",
        f"{GE}::test_d032_arming_env_must_equal_the_policys",
        "gateway.py",
        "arming is checked against live whatever the policy says",
        ("        self.env: Environment = policy.env", "        self.env: Environment = Environment.LIVE"),
    ),
    b(
        "D032",
        f"{GE}::test_d032_snapshot_carries_env",
        "gateway.py",
        "the snapshot says live whatever the policy says",
        ('            "env": self.env.value,', '            "env": "live",'),
    ),
    b(
        "D032",
        f"{GE}::test_d032_page_prefix_paper_only[paper-PAPER: ]",
        "runtime.py",
        "a paper page without its word",
        ('    return _UNPREFIXED.get(env, f"{env.value.upper()}: ") + text', "    return text"),
    ),
    b(
        "D032",
        f"{GE}::test_d032_page_prefix_paper_only[live-]",
        "runtime.py",
        "a live page gains a prefix",
        (
            '    return _UNPREFIXED.get(env, f"{env.value.upper()}: ") + text',
            '    return f"{env.value.upper()}: " + text',
        ),
    ),
    b(
        "D032",
        f"{GE}::test_d032_env_isolation",
        "gateway.py",
        "the gateway compares the env",
        (
            "        self.env: Environment = policy.env",
            "        self.env: Environment = Environment.LIVE if policy.env == Environment.LIVE else policy.env",
        ),
    ),
    b(
        "D032",
        f"{GE}::test_d032_startup_account_check_is_the_policys[paper-PA3VG00001-codes1]",
        "runtime.py",
        "the adapter's account check is not the owner's policy",
        (
            "account_check=lambda number: policy.violations(settings.account_ref, number)",
            "account_check=lambda number: []",
        ),
    ),
    b(
        "D032",
        f"{GE}::test_d032_f5_not_relaxed_on_paper[multiplier-4]",
        "risk/guard.py",
        "F5 skips the multiplier",
        ("        acct.multiplier == lim.account_multiplier", "        True"),
    ),
    b(
        "D032",
        "unit/test_d032_account_gate.py::test_d032_serve_with_a_verified_account_runs",
        "__main__.py",
        "the trade stream is not built for the adapter's env",
        (
            "            broker.env,\n            gw.on_trade_update,",
            "            None,\n            gw.on_trade_update,",
        ),
    ),
    b(
        "D032",
        f"{GE}::test_d032_a_malformed_policy_refuses_to_start[nested_too_deep]",
        "runtime.py",
        "a policy fault core does not name crashes the start",
        (
            "    except Exception:  # noqa: BLE001 — any other fault in the owner's file",
            "    except KeyError:  # noqa: BLE001 — any other fault in the owner's file",
        ),
    ),
]


TX = "unit/test_t1_t2_exit_and_restart.py"
BREAKS += [
    b(
        "T1",
        f"{TX}::test_t1_a_held_back_exit_posted_again_after_a_restart_goes_out",
        "gateway.py",
        "an accepted exit that sent nothing is only a duplicate when posted again",
        ("            retry = closing or (\n", "            retry = (\n"),
    ),
    b(
        "T1",
        f"{TX}::test_guard_t1_an_old_exit_never_sells_a_newer_trade_in_the_same_contract",
        "gateway.py",
        "an exit posted again takes the open trade of its contract, not its own",
        (
            "        return next((t for t in self.oms.trades.values() if intent_id in t.exit_intents), None)\n",
            "        return None\n",
        ),
        (
            "            if t is not None and not self._received_after(iid, t.trade_id):\n",
            "            if False:\n",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_guard_t1_an_exit_left_untied_by_a_crash_never_sells_a_newer_trade",
        "gateway.py",
        "an exit never tied to a trade takes one that was opened after it",
        (
            "            if t is not None and not self._received_after(iid, t.trade_id):\n",
            "            if False:\n",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_replaced_exit_never_runs_again",
        "gateway.py",
        "an exit that a later one replaced runs again",
        ("        elif t.exit_intents[-1] != iid:\n", "        elif False:\n"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_an_error_after_the_sell_went_out_is_not_a_refusal",
        "gateway.py",
        "an exit whose sell went out is run again",
        ("        if self._exit_sells(iid):\n            return duplicate\n", ""),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_exit_sends_nothing_from_the_close_on",
        "gateway.py",
        "a held exit runs again after the close",
        ("        if self.now() >= close:\n            return duplicate\n", ""),
    ),
    b(
        "T1",
        f"{TX}::test_t1_an_exit_whose_sell_never_reached_the_broker_has_ended",
        "gateway.py",
        "an exit whose only sell is absent reads as working",
        (
            '                        and not (doc["kind"] in CLOSING_KINDS and x["state"] == "absent")  # it never got there: ended\n',
            "",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_an_exit_refused_then_sent_is_not_refused_again_after_a_restart",
        "gateway.py",
        "a refusal is read although the sell went out",
        ('                if asked and res is not None and res.status == "refused":\n', "                if False:\n"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_back_exit_is_marked_for_its_costs_once",
        "gateway.py",
        "every re-post marks the arrival price again",
        (
            "        held_back = prior is not None and (\n",
            "        held_back = False and (\n",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_exit_goes_out_while_the_calendar_cannot_be_read",
        "gateway.py",
        "an unreadable calendar reads as the session being over",
        (
            "        if self.now() >= close:\n            return duplicate\n",
            "        if self._close_at() is None or self.now() >= close:\n            return duplicate\n",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_flatten_posted_again_while_held_goes_out_at_the_first_collar",
        "oms/manager.py",
        "an engine's flatten held before its sell uses up a collar",
        ("if requester is not None and len(t.exit_cids) > sent:", "if requester is not None:"),
    ),
    b(
        "T1",
        f"{TX}::test_guard_t1_executions_own_collars_widen_poll_by_poll_also_while_nothing_is_sent",
        "oms/manager.py",
        "execution's own collar no longer widens while nothing is sent",
        (
            "        if requester is None:\n            t.flatten_attempts += 1\n",
            "        if requester is None and False:\n            t.flatten_attempts += 1\n",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_exit_leaves_a_record_and_no_refusal_row",
        "gateway.py",
        "a held exit leaves no record",
        ('            self._hold(intent["intent_id"], res)\n', "            pass\n"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_record_that_cannot_be_saved_never_stops_the_exit",
        "oms/manager.py",
        "only a trade's first failed save is passed over: the record that could not be saved stops its later saves",
        (
            "            if strict:\n                raise\n",
            "            if strict or not first:\n                raise\n",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_an_exit_posted_again_while_the_lease_is_away_leaves_one_refusal_row",
        "gateway.py",
        "every re-post that is refused again writes its row again",
        (' or self._refusal_row.get(intent["intent_id"]) != row["reason_codes"]:\n', " or True:\n"),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_a_send_time_ahead_of_the_clock_does_not_shorten_the_wait",
        "oms/manager.py",
        "a send time ahead of the clock starts the window",
        (
            "                    and leg.sent_at <= self.now()  # a send time ahead of the clock proves nothing: first lookup\n",
            "",
        ),
    ),
    b(
        "T2",
        f"{TX}::test_t2_the_fill_of_a_sell_sent_just_before_a_crash_closes_its_trade",
        "oms/manager.py",
        "a restart does not give an orphan sell back to its trade",
        (
            "                    t.exit_cids.append(leg.cid)\n                    t.exit_sent_at",
            "                    t.exit_sent_at",
        ),
    ),
    b(
        "T2",
        f"{TX}::test_t2_kill_3_closes_a_trade_whose_sell_was_sent_just_before_a_crash",
        "outbox/store.py",
        "the outbox does not tell the OMS that its legs are back",
        ("        self.on_replayed()\n", ""),
    ),
    b(
        "T2",
        f"{TX}::test_t2_a_raised_stop_sent_just_before_a_crash_replaces_the_one_in_the_trades_file",
        "oms/manager.py",
        "an orphan stop is linked for its fills, but is not the trade's stop",
        (
            "                    if not leg.terminal and leg.state is not S.ABSENT:\n",
            "                    if False:\n",
        ),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_a_sell_the_broker_never_got_leaves_no_trade_without_a_stop",
        "oms/manager.py",
        "the window of an orphan leg runs from the new process's first lookup, not from the send",
        ("                    leg.pending_since = leg.sent_at\n", "                    pass\n"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_the_engines_clock_never_ties_an_old_exit_to_a_newer_trade",
        "gateway.py",
        "which came first is judged by the engine's clock",
        (
            "            if t is not None and not self._received_after(iid, t.trade_id):\n",
            '            if t is not None and t.entry_sent_at > to_utc_iso(dt.datetime.fromisoformat(prior["created_at"])):\n',
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_an_engine_clock_that_is_behind_never_loses_its_own_trades_exit",
        "gateway.py",
        "which came first is judged by the engine's clock",
        (
            "            if t is not None and not self._received_after(iid, t.trade_id):\n",
            '            if t is not None and t.entry_sent_at > to_utc_iso(dt.datetime.fromisoformat(prior["created_at"])):\n',
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_flatten_posted_again_never_holds_up_another_trades_stop_move",
        "oms/manager.py",
        "every post of a held flatten holds up the stop moves of other trades",
        ("                    self._flatten_at = asked_at\n", "                    pass\n"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_refusal_row_is_written_once_a_change_of_codes_and_not_again_after_held_answers",
        "gateway.py",
        "the last row written is forgotten at a restart",
        ('                self._refusal_row[r["intent_id"]] = [str(c) for c in codes]\n', ""),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_exit_sends_do_not_exercise_once_a_trade_and_never_without_the_lease",
        "gateway.py",
        "every post of a held exit sends do-not-exercise",
        (" and t.option and not t.dne_asked:", " and t.option:"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_record_that_cannot_be_built_changes_no_answer",
        "gateway.py",
        "a fault in the record of a held exit reaches the engine",
        (
            "            except Exception:  # noqa: BLE001 — evidence only: the run",
            "            except KeyError:  # noqa: BLE001 — evidence only: the run",
        ),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_exit_sends_nothing_once_executions_own_close_is_due",
        "gateway.py",
        "a held exit goes in front of execution's own close",
        ("        if self._own_close_due(t):", "        if False:"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_held_exit_sends_nothing_from_the_close_on",
        "gateway.py",
        "with no close known a held exit is sent after 16:00",
        ("self._close_at() or self.ny_now().replace(hour=16", "self._close_at() or self.ny_now().replace(hour=23"),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_flatten_held_through_many_posts_pages_each_cause_once",
        "oms/manager.py",
        "every post of a held flatten pages",
        ("            if first or requester is None:", "            if True:"),
    ),
    b(
        "T2",
        f"{TX}::test_t2_restarts_that_each_lose_a_stop_never_use_up_the_trades_tries",
        "oms/manager.py",
        "a stop a crash kept from the broker counts as a lost one",
        ("            and not self._never_arrived(t)\n", ""),
    ),
    b(
        "T2",
        f"{TX}::test_t2_a_lost_order_whose_lookups_get_no_answer_leaves_no_trade_without_a_stop",
        "gateway.py",
        "a lost order whose lookups get no answer keeps the stop away for as long as they fail",
        (
            "                    self.oms.settle_lost(t, account is not None, self.positions, self.open_orders)\n",
            "                    pass\n",
        ),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_a_failure_while_a_lost_order_is_settled_never_stops_the_poll",
        "gateway.py",
        "a fault while a lost order is settled ends the poll before any stop is worked",
        (
            "                except Exception as e:  # noqa: BLE001 — one trade's failure (a full disk) never stops the poll\n",
            "                except KeyError as e:\n",
        ),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_a_stop_the_broker_gave_an_id_was_never_one_that_did_not_arrive",
        "oms/manager.py",
        "a stop the broker gave an id counts as one that never arrived",
        ("leg.state is S.ABSENT and not leg.broker_id\n", "leg.state is S.ABSENT\n"),
    ),
    b(
        "T2",
        f"{TX}::test_t2_a_lost_order_is_settled_only_by_two_views_in_a_row",
        "oms/manager.py",
        "one view settles a lost order",
        ("        if self._views_agree[t.trade_id] >= 2:", "        if self._views_agree[t.trade_id] >= 1:"),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_an_order_the_broker_has_but_does_not_list_is_never_doubled",
        "oms/manager.py",
        "lots a hidden order holds are taken as free",
        ("            or p.qty_available < t.held  #", "            or False  #"),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_a_lost_order_of_one_trade_is_judged_with_the_lots_of_every_trade",
        "oms/manager.py",
        "the position is held against one trade's lots only",
        (
            "        lots = sum(x.held for x in self.active() if x.symbol == t.symbol)\n",
            "        lots = t.held\n",
        ),
    ),
    b(
        "T2",
        f"{TX}::test_t2_a_lost_sell_of_a_part_keeps_the_stop_of_the_rest_and_is_paged",
        "oms/manager.py",
        "a lost sell is settled beside the trade's own smaller stop, which is then cancelled",
        ("            or p.qty_available < t.held  #", "            or False  #"),
        ("[o for o in open_orders if o.id not in others]", "[o for o in open_orders if False]"),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_a_lost_order_is_not_settled_while_any_sell_works_on_its_contract",
        "oms/manager.py",
        "a lost order is settled while a sell works on its contract",
        ("[o for o in open_orders if o.id not in others]", "[o for o in open_orders if False]"),
    ),
    b(
        "T2",
        f"{TX}::test_t2_a_lost_order_with_no_view_of_the_account_sends_nothing_and_says_there_is_no_stop",
        "oms/manager.py",
        "the owner is not told that a position has no stop",
        ('                self._tpage(t, "NO_STOP_ORDER_UNKNOWN")\n', ""),
    ),
    b(
        "T2",
        f"{TX}::test_guard_t2_a_lost_sell_is_not_settled_before_its_window_has_passed_since_the_send",
        "outbox/resolver.py",
        "a lost sell is settled before its window has passed",
        (" and tried and self.ob.now() - leg.sent_at >= window", " and tried"),
    ),
    b(
        "T2",
        f"{TX}::test_t2_a_lost_order_the_history_shows_is_booked_and_not_settled_as_lost",
        "outbox/resolver.py",
        "an order the history shows is settled as never arrived",
        ("        if self._search_history(leg):\n            return\n", ""),
    ),
    b(
        "T1",
        f"{TX}::test_t1_a_flatten_held_before_a_restart_never_holds_up_another_trades_stop_move_after_it",
        "oms/manager.py",
        "the first re-post after a restart holds up the stop moves of other trades",
        (" or requester in t.held_exits  #", "  #"),
    ),
    b(
        "T1",
        f"{TX}::test_guard_t1_an_exit_with_only_a_remainders_stop_that_ended_reads_as_done",
        "gateway.py",
        "an exit whose legs have ended reads as accepted",
        ('else ("done" if legs else', 'else ("done" if asked else'),
    ),
    b(
        "T1",
        f"{TX}::test_guard_t1_a_held_exit_does_not_wait_for_the_close_of_a_trade_given_up",
        "gateway.py",
        "a held exit waits for the close of a trade given up",
        (
            "        if state is not None and state >= KillState.FLATTEN:\n            return True\n        close = self._close_at()\n",
            "        if t.protect_given_up or (state is not None and state >= KillState.FLATTEN):\n            return True\n"
            "        close = self._close_at()\n",
        ),
    ),
]


# T3x: each position of the engine-state answer carries the broker's mark and the time of the read it came from
T3X = "unit/test_engine_state_carries_mark.py"
BREAKS += [
    b(
        "T3x",
        f"{T3X}::test_t3x_each_position_of_the_engine_state_carries_the_brokers_mark_and_the_time_of_its_read",
        "gateway.py",
        "the mark is stamped with the time of the answer",
        (
            '        return {"broker_mark": float(px), "broker_mark_at": to_utc_iso(at)}',
            '        return {"broker_mark": float(px), "broker_mark_at": to_utc_iso(self.now())}',
        ),
    ),
    b(
        "T3x",
        f"{T3X}::test_t3x_after_a_read_that_failed_the_mark_is_still_the_last_read_one_with_that_reads_time",
        "gateway.py",
        "the mark is stamped with the time of the answer (after a failed read)",
        (
            '        return {"broker_mark": float(px), "broker_mark_at": to_utc_iso(at)}',
            '        return {"broker_mark": float(px), "broker_mark_at": to_utc_iso(self.now())}',
        ),
    ),
    b(
        "T3x",
        f"{T3X}::test_t3x_a_mark_is_never_negative_and_its_time_is_null_only_with_a_null_price",
        "gateway.py",
        "a negative price is handed on",
        (
            "        if px is None or at is None or not px.is_finite() or px < 0:",
            "        if px is None or at is None:",
        ),
    ),
    b(
        "T3x",
        f"{T3X}::test_t3x_a_position_the_broker_gave_no_mark_for_carries_both_keys_as_null",
        "gateway.py",
        "a missing price is given with a time",
        (
            "        if px is None or at is None or not px.is_finite() or px < 0:\n"
            '            return {"broker_mark": None, "broker_mark_at": None}',
            "        if px is None:\n"
            '            return {"broker_mark": None, "broker_mark_at": to_utc_iso(self.now())}',
        ),
    ),
    b(
        "T3x",
        f"{T3X}::test_t3x_a_position_the_latest_broker_read_did_not_show_carries_both_keys_as_null",
        "gateway.py",
        "a position the read did not show is given a price",
        (
            "        px = p.current_price if p is not None else None",
            "        px = p.current_price if p is not None else Decimal(1)",
        ),
    ),
    b(
        "T3x",
        f"{T3X}::test_t3x_the_published_snapshot_keeps_its_own_mark_the_quotes",
        "gateway.py",
        "the snapshot's mark is the broker's",
        (
            '                            **self._mark(p["intent_id"]),',
            '                            "mark_price": p["broker_mark"],\n'
            '                            "mark_at": p["broker_mark_at"],',
        ),
    ),
]

# T3x, where the mark comes from: the broker's own price as its positions read gave it; never the quote's middle
# (`_mark`), never a clamp, never a zero standing in for no price
T3S = "unit/test_engine_state_broker_mark_source.py"
BREAKS += [
    b(
        "T3x",
        f"{T3S}::test_t3x_the_quotes_mark_never_appears_in_the_engine_state_answer",
        "gateway.py",
        "the engine state is given the quote's mark under the broker's names",
        (
            "                        **self._broker_mark(t.symbol),",
            '                        "broker_mark": self._mark(t.trade_id)["mark_price"],\n'
            '                        "broker_mark_at": self._mark(t.trade_id)["mark_at"],',
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_the_brokers_mark_is_given_when_the_gateway_holds_no_quote_mark_at_all",
        "gateway.py",
        "the engine state is given the quote's mark under the broker's names (no quote used)",
        (
            "                        **self._broker_mark(t.symbol),",
            '                        "broker_mark": self._mark(t.trade_id)["mark_price"],\n'
            '                        "broker_mark_at": self._mark(t.trade_id)["mark_at"],',
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in[absent]",
        "gateway.py",
        "a missing price is given as zero",
        (
            "        px = p.current_price if p is not None else None",
            "        px = (p.current_price or Decimal(0)) if p is not None else None",
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in[negative]",
        "gateway.py",
        "a negative price is clamped to zero, as the quote's mark is",
        (
            "        if px is None or at is None or not px.is_finite() or px < 0:",
            "        px = None if px is None or not px.is_finite() else max(px, Decimal(0))\n"
            "        if px is None or at is None:",
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in[not_a_number]",
        "gateway.py",
        "a price that is not a number is not turned away as a decimal (the read then raises)",
        (
            "        if px is None or at is None or not px.is_finite() or px < 0:",
            "        if px is None or at is None or px < 0:",
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_price_too_large_for_a_number_of_the_answer_is_no_mark_never_infinity[1E+400]",
        "gateway.py",
        "a price too large for a float is handed on as Infinity",
        ("        if not math.isfinite(float(px)):  # G-3", "        if False:  # G-3"),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_the_largest_price_a_number_can_carry_is_still_given",
        "gateway.py",
        "a large price a float can carry is taken for no price",
        ("        if not math.isfinite(float(px)):  # G-3", "        if float(px) > 1e300:  # G-3"),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_real_zero_from_the_broker_is_passed_on_as_zero",
        "gateway.py",
        "a real zero is taken for no price",
        (
            "        if px is None or at is None or not px.is_finite() or px < 0:",
            "        if not px or at is None or not px.is_finite() or px < 0:",
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_real_price_is_given_as_the_broker_gave_it_with_the_time_of_that_read[2.35]",
        "gateway.py",
        "the mark is stamped with the time of the answer",
        (
            '        return {"broker_mark": float(px), "broker_mark_at": to_utc_iso(at)}',
            '        return {"broker_mark": float(px), "broker_mark_at": to_utc_iso(self.now())}',
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_the_time_is_when_the_positions_read_came_back_not_the_end_of_a_view_with_a_slow_clock_read",
        "gateway.py",
        "the mark is dated at the end of the view, after the clock read",
        ("        self._positions_at = positions_at  # with", "        self._positions_at = self.now()  # with"),
    ),
    b(
        "T3x",
        f"{T3X}::test_t3x_after_a_read_that_failed_the_mark_is_still_the_last_read_one_with_that_reads_time",
        "gateway.py",
        "the time of a read that failed is kept for the mark",
        (
            "            return None\n        positions_at = self.now()",
            "            self._positions_at = self.now()\n            return None\n        positions_at = self.now()",
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_positions_row_with_no_usable_current_price_is_read_as_no_price[row0]",
        "broker/alpaca.py",
        "a positions row without a current price is read as zero",
        (
            '        current_price=_dec(p.get("current_price")),',
            '        current_price=_dec(p.get("current_price")) or Decimal(0),',
        ),
    ),
    b(
        "T3x",
        f"{T3S}::test_t3x_a_current_price_that_is_not_a_number_is_read_as_no_price[NaN]",
        "broker/alpaca.py",
        "a price that is not finite is read as a price",
        ("    return d if d.is_finite() else None", "    return d"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_call_on_an_open_connection_to_a_frozen_server_comes_back_inside_the_limit",
        "lease/bounded.py",
        "the caller waits for the answer without a limit",
        ("            call.done.wait(max(until - time.monotonic(), 0))", "            call.done.wait()"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_with_the_store_frozen_kill_3_sells",
        "runtime.py",
        "the gateway's lease store has no limit",
        ("    return BoundedStore(store, limit_s=limit_s)", "    return store  # type: ignore[return-value]"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_the_gateway_is_built_on_a_store_with_the_limit",
        "runtime.py",
        "build uses the bare Postgres store",
        (
            "    lease = Lease(lease_store(PostgresLeaseStore(connect)),",
            "    lease = Lease(PostgresLeaseStore(connect),",
        ),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_poll_asks_a_store_that_fails_at_once_only_once",
        "gateway.py",
        "each call of a poll asks a store that has failed again",
        (
            "        with self.lock, self.lease.turn():  # DB-0: one limit for all this poll's waiting on the lease store",
            "        with self.lock:",
        ),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_after_one_failure_in_a_turn_the_store_is_not_asked_again_until_the_next_turn",
        "lease/bounded.py",
        "a store that failed is asked again in the same turn",
        ("                self._failed = True\n", ""),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_the_limit_is_for_the_whole_turn_not_for_each_call",
        "lease/bounded.py",
        "every call of a turn has the whole limit",
        ("                self._left_s -= time.monotonic() - started", "                pass"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_turn_inside_a_turn_does_not_start_the_limit_again",
        "lease/bounded.py",
        "a turn inside a turn starts over",
        ("        if self._depth == 0:\n", "        if True:\n"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_call_given_up_closes_its_connection_and_the_next_one_makes_a_new_one",
        "lease/bounded.py",
        "a call given up is left to run on its connection",
        ("            self._cut()  # under", "            pass  # under"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_an_answer_that_comes_after_the_call_was_given_up_is_not_used_and_its_connection_is_closed",
        "lease/bounded.py",
        "the connection of a call given up is kept",
        ("                    discard()", "                    pass"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_an_hour_of_polls_against_a_frozen_server_leaves_one_thread_and_no_connection[connect]",
        "lease/bounded.py",
        "a new thread for a call while the old one is stuck",
        ('            raise StoreUnreachable("the last call has not ended yet")', "            self._thread = None"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_connect_that_timed_out_leaves_no_socket_for_the_garbage_collector",
        "lease/lease.py",
        "a failed connect keeps its socket until a garbage collection",
        ("            traceback.clear_frames(e.__traceback__)\n            raise", "            raise e"),
    ),
    b(
        "DB-1",
        f"{DL}::test_db1_a_lock_our_own_old_session_still_holds_is_a_store_that_cannot_be_reached_not_a_refusal",
        "lease/lease.py",
        "a lock our own old session holds ends the lease",
        ("                raise LeaseLockHeld(int(cur[1]))", "                return None"),
    ),
    b(
        "DB-1",
        f"{DL}::test_db1_any_other_row_is_a_refusal_at_once[our name, higher token]",
        "lease/lease.py",
        "a row in our name under another token is taken for ours",
        ("            if self.token is None or e.token != self.token:", "            if self.token is None:"),
    ),
    b(
        "DB-1",
        f"{DL}::test_db1_any_other_row_is_a_refusal_at_once[another holder]",
        "lease/lease.py",
        "a lock another gateway holds is taken for our own old session's",
        (
            "            if cur is not None and str(cur[0]) == holder and cur[2] is True:",
            "            if cur is not None and cur[2] is True:",
        ),
    ),
    b(
        "DB-1",
        f"{DL}::test_db1_any_other_row_is_a_refusal_at_once[ours but expired]",
        "lease/lease.py",
        "an expired row is taken for a lease still running",
        (
            "            if cur is not None and str(cur[0]) == holder and cur[2] is True:",
            "            if cur is not None and str(cur[0]) == holder:",
        ),
    ),
    b(
        "DB-1",
        f"{DL}::test_db1_every_connection_asks_the_server_to_end_it_soon_after_its_link_dies",
        "lease/lease.py",
        "a session whose link died keeps the lock for the server's default two hours",
        ("                c.execute(DEAD_LINK_SQL)\n", ""),
    ),
    # ---- DB-2 to DB-6: a lost lease store (risk/database_lost.py) ----------------------------------------------
    b(
        "DB-2",
        f"{LD}::test_db2_a_trade_is_closed_from_45_s_after_the_last_good_renewal_began",
        "risk/database_lost.py",
        "an outage closes no trade",
        (
            "                    gw.oms.flatten_isolated(t, DATABASE_LOST, gw.positions, gw.open_orders)\n",
            "                    pass\n",
        ),
    ),
    b(
        "DB-2",
        f"{LD}::test_db2_the_database_back_a_second_either_side_of_the_start[44.0]",
        "risk/database_lost.py",
        "a trade is closed a second before 45 s",
        ("lost_s >= START_S and", "lost_s >= START_S - 2 and"),
    ),
    b(
        "DB-2",
        f"{LD}::test_db2_two_failed_renewals_are_not_enough_however_long_ago_the_last_good_one",
        "risk/database_lost.py",
        "two failed renewals are enough",
        ("lost_s >= START_S and self._failed >= FAILED_RENEWALS", "lost_s >= START_S"),
    ),
    b(
        "DB-2",
        f"{LD}::test_db2_a_renewal_that_another_holder_took_starts_no_close",
        "lease/lease.py",
        "a refusal counts as a store that cannot be reached",
        (
            "        self._good_at, self._lost = began if h is not None else None, False\n        self._answered_at = began\n",
            "        if h is not None:\n            self._good_at, self._answered_at = began, began\n        self._lost = h is None\n",
        ),
    ),
    b(
        "DB-2",
        f"{LD}::test_db2_a_database_up_and_down_every_few_seconds_closes_nothing_and_latches_nothing",
        "lease/lease.py",
        "a good renewal does not end the outage",
        (
            "        self._good_at, self._lost = began if h is not None else None, False\n        self._answered_at = began\n",
            "        self._good_at = self._good_at or began\n",
        ),
    ),
    b(
        "DB-2",
        f"{LD}::test_db2_a_good_renewal_after_the_start_with_the_stop_not_touched_yet_closes_nothing",
        "risk/database_lost.py",
        "an outage that is over still closes the trade",
        ("            self._failed, self._started = 0, False\n", "            self._failed = 0\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_kill_3_and_the_engines_exit_in_the_same_seconds_obey_the_cut_off",
        "risk/database_lost.py",
        "the last guard and the cut-off are gone: an exit goes at any time of the outage",
        ("        return age + wait_s + ahead", "        return False and age + wait_s + ahead"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_unsold_trade_is_back_under_its_stop_with_20_s_to_spare",
        "oms/manager.py",
        "a working sell is not taken back at the cut-off",
        ("            late = self.s.outage.late()\n", "            late = False\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_broker_that_turns_slow_during_the_close_ends_with_the_stop_or_with_a_page",
        "risk/database_lost.py",
        "the cut-off is 70 s however slow the broker is",
        ("        return min(CUT_OFF_S, room)", "        return CUT_OFF_S"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_two_trades_leave_room_to_put_back_both",
        "risk/database_lost.py",
        "the time to put back is counted for one trade only",
        ("        held = max(1, sum(1 for t in self.gw.oms.active() if t.held > 0))\n", "        held = 0\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_stop_whose_cancel_lands_late_is_put_back_and_nothing_is_sold[1.6]",
        "oms/manager.py",
        "a sell goes out although the stop's cancel took it past the cut-off",
        (
            "        if self.s.outage.late() or (qty < t.held and (self.s.outage.closing() or self.s.outage.late(*PART_BACK))):",
            "        if False:",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_sell_whose_cancel_is_never_confirmed_has_no_stop_beside_it_and_is_paged",
        "risk/database_lost.py",
        "a trade left without a stop is not paged",
        ("                self._say(t, NO_STOP)\n        for t", "                pass\n        for t"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_partial_exit_is_not_started_once_the_whole_trade_is_being_closed",
        "oms/manager.py",
        "a part is sold while the whole trade is being closed",
        (
            "self._too_late(t, part=qty < t.held) or (qty < t.held and self.s.outage.closing())",
            "self._too_late(t, part=qty < t.held)",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_healthy_database_changes_nothing_for_a_slow_broker",
        "risk/database_lost.py",
        "a slow broker alone holds the exits back",
        (
            "        if age is None or (not at_once",
            "        age = age or 0.0\n        if age < 0 or (False and not at_once",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_exit_held_by_the_cut_off_is_carried_out_once_when_the_database_is_back[False-False-exit]",
        "risk/database_lost.py",
        "an exit held by the cut-off is forgotten",
        ("steps = (self._poll, self._say_sold, self._remember, self._carry_out)", "steps = (self._poll,)"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_exit_held_by_the_cut_off_is_carried_out_once_when_the_database_is_back[True-True-flatten]",
        "gateway.py",
        "the answer to an exit held by the cut-off does not say why",
        (", **self.database_lost.held(t, iid)}", "}"),
    ),
    b(
        "DB-4",
        f"{LD}::test_db4_without_a_fresh_quote_the_stop_is_left_alone",
        "oms/manager.py",
        "the stop is cancelled with no price for the sell in hand",
        ("        if reason == DATABASE_LOST and not self.s.outage.fresh(q, t.option):", "        if False:"),
    ),
    b(
        "DB-4",
        f"{LD}::test_db4_an_old_unknown_halt_never_sells_on_the_brokers_mark_without_a_quote",
        "risk/database_lost.py",
        "any quote prices the sell",
        (
            "        if q is None or q.halt_state",
            "        if q is None:\n            return True\n        if q.halt_state",
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_an_outage_of_45_s_latches_until_the_owner_clears_it_and_no_entry_is_taken",
        "risk/database_lost.py",
        "the outage is not latched",
        (
            "                gw.latches.trip(KIND, gw.ny_date().isoformat(), DATABASE_LOST, gw.now())\n",
            "                pass\n",
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_with_no_trade_open_an_armed_gateway_latches_too_and_a_shorter_outage_does_not",
        "risk/database_lost.py",
        "with no trade open nothing is latched",
        (
            "started = self._started or gw.arming is not None or bool(trades) or gw._restore_waits()",
            "started = self._started or bool(trades)",
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_neither_armed_nor_holding_nothing_is_latched",
        "risk/database_lost.py",
        "a gateway that is off is latched by an outage",
        (
            "started = self._started or gw.arming is not None or bool(trades) or gw._restore_waits()",
            "started = True",
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_latch_removed_during_the_outage_is_back_at_the_next_poll",
        "risk/database_lost.py",
        "the latch is written once an outage",
        (
            "        if self._started or self.owed:\n            self._trip()",
            '        if self.owed or not self._said:\n            self._said.add(("", ""))\n            self._trip()',
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_full_disk_at_the_same_time_leaves_a_stop_and_no_arming",
        "gateway.py",
        "an arming is taken while the latch is owed to a full disk",
        ("        if self.database_lost.owed:", "        if False:"),
    ),
    b(
        "DB-6",
        f"{LD}::test_db6_the_close_carries_its_own_reason_and_no_other_page_speaks_for_it",
        "risk/database_lost.py",
        "the close goes under another reason",
        ("flatten_isolated(t, DATABASE_LOST,", 'flatten_isolated(t, "SESSION_FLATTEN",'),
    ),
    b(
        "DB-6",
        f"{LD}::test_db6_an_unsold_trade_is_paged_once_and_never_as_a_failed_flatten",
        "risk/database_lost.py",
        "the stop that was kept is not paged",
        ("            self._say(t, STOP_KEPT)\n", "            pass\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_engine_that_raises_its_stop_too_late_to_undo_it_leaves_the_old_one_resting[72.0]",
        "oms/sender.py",
        "a stop is cancelled for a raise after the cut-off",
        ("        if owner is not None and self.outage.late(CANCEL_CALLS):", "        if False:"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_engine_that_raises_its_stop_too_late_to_undo_it_leaves_the_old_one_resting[55.0]",
        "oms/sender.py",
        "a stop is cancelled when its cut-off comes before the new one can rest",
        ("self.outage.late(CANCEL_CALLS)", "self.outage.late()"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_the_last_guard_no_sell_is_sent_past_the_cut_off_by_any_path[exit]",
        "oms/sender.py",
        "the sender itself sends a sell past the cut-off",
        ('            if kind in ("exit", "flatten") and self.outage.late():', "            if False:"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_exit_held_by_the_cut_off_outlives_the_lease_s_window_and_is_carried_out_once[True-True-flatten]",
        "risk/database_lost.py",
        "an exit held by the cut-off is forgotten when a later post was refused",
        ("steps = (self._poll, self._say_sold, self._remember, self._carry_out)", "steps = (self._poll,)"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_sell_that_fills_while_it_is_taken_back_closes_the_trade_and_no_stop_is_sent",
        "oms/manager.py",
        "a sell taken back is not asked what it had filled",
        (
            "        if leg.broker_id:\n            self._book_leg(t, leg.broker_id)\n        if t.held <= 0:\n",
            "        if t.held <= 0:\n",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_part_fill_leaves_the_rest_under_a_stop_of_its_size[69]",
        "oms/manager.py",
        "a sell taken back is not asked for the part it had filled",
        (
            "        if leg.broker_id:\n            self._book_leg(t, leg.broker_id)\n        if t.held <= 0:\n",
            "        if t.held <= 0:\n",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_the_database_back_a_second_either_side_of_the_cut_off[69.0]",
        "oms/manager.py",
        "a close that did not happen keeps its reason",
        ("        if t.exit_reason == DATABASE_LOST:\n", "        if False:\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_rate_limited_broker_in_the_same_minute_never_leaves_the_trade_bare_in_silence[sell]",
        "risk/database_lost.py",
        "a trade left without a stop is not paged",
        ("                self._say(t, NO_STOP)\n        for t", "                pass\n        for t"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_broker_that_cannot_be_reached_after_the_sell_went_out_is_paged",
        "risk/database_lost.py",
        "a trade left bare with the broker away is not paged",
        ("                self._say(t, NO_STOP)\n        for t", "                pass\n        for t"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_second_gateway_gets_the_lease_only_after_our_last_send_and_we_send_nothing_after[60.0]",
        "lease/lease.py",
        "with the store lost this gateway sends past its own window",
        (
            '            if self.token is not None and self._mono() < self._held_until:\n                return\n            raise LeaseError("LEASE_STORE_UNREACHABLE")',
            '            return\n            raise LeaseError("LEASE_STORE_UNREACHABLE")',
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_restart_in_the_middle_keeps_the_latch_and_sends_nothing",
        "risk/database_lost.py",
        "the latch is not on disk",
        (
            "                gw.latches.trip(KIND, gw.ny_date().isoformat(), DATABASE_LOST, gw.now())\n",
            "                pass\n",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_stop_the_broker_refuses_after_the_cut_off_is_tried_every_poll_and_never_given_up[0-6.0]",
        "oms/manager.py",
        "a stop refused after the cut-off ends in a give-up that may not sell",
        ("        keep = self.s.outage.keeps_trying(t.trade_id)\n", "        keep = False\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_stop_the_broker_refuses_after_the_cut_off_is_tried_every_poll_and_never_given_up[0-6.0]",
        "oms/manager.py",
        "a refused stop is sent twice in one poll",
        ("        if keep and t.trade_id in self.s.outage.refused:\n", "        if False:\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_stop_given_up_during_the_outage_is_tried_again_from_the_cut_off_on",
        "oms/manager.py",
        "a trade given up during the outage stays without a stop",
        (
            "        if keep:\n            t.protect_given_up = False",
            "        if False:\n            t.protect_given_up = False",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_partial_exit_with_no_time_for_its_resize_leaves_the_full_stop_untouched",
        "oms/manager.py",
        "a part goes out with no time left to make its stop whole again",
        (
            "        calls, wait_s, at_once = PART_BACK if part else (0, 0.0, False)\n",
            "        calls, wait_s, at_once = 0, 0.0, False\n",
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_process_started_in_the_outage_counts_it_from_its_own_start[20.0-True]",
        "lease/lease.py",
        "a process that never had the lease counts no outage",
        (
            "        return self._mono() - self._answered_at if self._lost else None\n",
            "        return self.unrenewed_s()\n",
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_process_started_in_the_outage_counts_it_from_its_own_start[20.0-False]",
        "risk/database_lost.py",
        "an arming that waits to be restored is not counted as armed",
        (" or gw._restore_waits()", ""),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_process_refused_by_another_holder_counts_from_its_last_answer",
        "lease/lease.py",
        "an outage after a refusal is counted from the process's start",
        ("        self._answered_at = began\n", ""),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_entry_that_still_works_is_cancelled_before_the_window_ends_however_slow_the_broker[5.0]",
        "risk/database_lost.py",
        "an entry that still works is left to fill after the window",
        ("        if (self.gw.lease.unrenewed_s() or 0.0) >= START_S:", "        if False:"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_entry_that_still_works_is_cancelled_before_the_window_ends_however_slow_the_broker[7.0]",
        "risk/database_lost.py",
        "the cut-off holds back the cancel of an entry",
        ("            if age is None or age + self._call_s() >= gw.lease.window_s:\n", "            if self.late():\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_entry_that_fills_while_it_is_cancelled_past_the_cut_off_gets_its_stop_at_once[2]",
        "risk/database_lost.py",
        "a fill found while an entry is cancelled waits for the poll's old view",
        ("                now = self.timed(partial(gw.b.position, t.symbol))\n", "                now = None\n"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_connect_and_its_setup_that_take_longer_than_the_limit_still_end_in_a_renewal",
        "lease/bounded.py",
        "a call is ended with its caller's turn",
        ("        if now - last.started >= self._link_s and not last.given_up:", "        if not last.given_up:"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_the_window_of_a_renewal_picked_up_later_runs_from_the_start_of_its_call",
        "lease/bounded.py",
        "the answer of a call that went on is dropped",
        ("                        self._kept = call\n", "                        pass\n"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_the_window_of_a_renewal_picked_up_later_runs_from_the_start_of_its_call",
        "lease/bounded.py",
        "the window is counted from when the answer was picked up",
        ("                self.late_s = max(asked - call.started, 0.0)", "                self.late_s = 0.0"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_renewal_picked_up_after_its_own_window_grants_nothing",
        "lease/lease.py",
        "an answer older than its own window is a renewal",
        ("            if h is not None and started >= began + self.window_s:", "            if False:"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_renewal_that_began_before_another_writer_was_seen_is_not_used",
        "lease/lease.py",
        "an old grant gives back a lease that was seen taken",
        ("        if began < self._fenced_at:", "        if False:"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_row_read_that_comes_late_is_never_the_answer_to_a_later_check",
        "lease/bounded.py",
        "a late row read answers the next check",
        (
            "                if renewal is not None:\n                    call, self._kept",
            "                if True:\n                    call, self._kept",
        ),
        ("                        and call.renewal is not None\n", ""),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_refusal_that_comes_late_is_a_refusal_and_not_an_outage",
        "lease/bounded.py",
        "a refusal that comes late is dropped",
        (
            "                        and (call.error is None or",
            "                        and call.answer is not None\n                        and (call.error is None or",
        ),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_late_error_is_not_the_answer_of_the_next_call",
        "lease/bounded.py",
        "a late error fails the next renewal",
        ("                        and (call.error is None or isinstance(call.error, LeaseLockHeld))\n", ""),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_renewal_on_a_good_connection_is_one_statement",
        "lease/lease.py",
        "the lock is asked for at every renewal",
        ("            self._locked = True\n", ""),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_with_a_slow_healthy_store_the_lease_is_held_nothing_latches_and_nothing_is_sent",
        "lease/lease.py",
        "a renewal is two round trips",
        ("            self._locked = True\n", ""),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_the_shipped_limit_of_a_call_is_ten_seconds",
        "lease/bounded.py",
        "a dead link is waited on for a minute",
        ("LINK_S: Final = 10.0", "LINK_S: Final = 60.0"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_thread_that_could_not_be_started_is_a_failed_call_and_is_tried_again",
        "lease/bounded.py",
        "a thread that never started is taken for one that runs",
        (
            "                        thread.start()  #",
            "                        self._thread = thread\n                        thread.start()  #",
        ),
    ),
    b(
        "DB-1",
        f"{DL}::test_db1_a_gateway_that_got_the_lock_and_not_the_row_lets_the_lock_go_at_once[False]",
        "lease/lease.py",
        "the lock is kept without the row",
        ("            self._unlock()\n", ""),
    ),
    b(
        "DB-1",
        f"{DL}::test_db1_a_gateway_that_got_the_lock_and_not_the_row_lets_the_lock_go_at_once[True]",
        "lease/lease.py",
        "a session that did not confirm the unlock is kept",
        ("            self.discard()\n", "            pass\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_one_missed_renewal_beside_one_slow_broker_call_holds_no_exit",
        "risk/database_lost.py",
        "the cut-off counts from the first missed renewal",
        (
            "        if age is None or (not at_once and self._failed < FAILED_RENEWALS and age < START_S):",
            "        if age is None:",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_one_missed_renewal_beside_one_slow_broker_call_takes_no_sell_back",
        "risk/database_lost.py",
        "a sell is taken back at the first missed renewal",
        (
            "        if age is None or (not at_once and self._failed < FAILED_RENEWALS and age < START_S):",
            "        if age is None:",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_polls_that_a_slow_broker_makes_long_do_not_put_the_cut_off_off[5.0-kill]",
        "risk/database_lost.py",
        "the cut-off waits for the third missed renewal however late",
        (
            "        if age is None or (not at_once and self._failed < FAILED_RENEWALS and age < START_S):",
            "        if age is None or self._failed < FAILED_RENEWALS:",
        ),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_partial_exit_with_no_time_for_its_resize_leaves_the_full_stop_untouched",
        "oms/manager.py",
        "a part's way back counts only from the third missed renewal",
        ("PART_BACK = (16, 18.0, True)", "PART_BACK = (16, 18.0, False)"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_exit_that_joined_the_rules_sell_and_was_taken_back_with_it_is_held_like_any_other[55.0-False-exit]",
        "risk/database_lost.py",
        "an exit that joined the rule's sell is forgotten with it",
        ('                was["codes"].append(HELD_DATABASE_LOST)\n', "                pass\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_exit_whose_run_ends_with_the_rules_sell_taken_back_says_so",
        "risk/database_lost.py",
        "the answer hides that the sell it followed was taken back",
        ("            if intent_id not in t.exit_intents or not self._unsold(t):", "            if True:"),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_trade_the_rule_sold_is_paged_as_sold_and_only_that_one",
        "risk/database_lost.py",
        "a sale by the rule is not told",
        ("                self._say(t, SOLD)\n", "                pass\n"),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_trade_put_back_and_sold_by_another_later_is_not_paged_as_sold_by_the_rule",
        "risk/database_lost.py",
        "every close after an outage is told as the rule's sale",
        (
            "            elif t.exit_reason == DATABASE_LOST:\n                self._say",
            "            else:\n                self._say",
        ),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_with_no_trade_open_the_page_says_so",
        "risk/database_lost.py",
        "the page does not say that nothing was open",
        ("                    self._tell(NO_TRADE)\n", "                    pass\n"),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_latch_that_could_not_be_written_is_paged_as_such[False]",
        "risk/database_lost.py",
        "the page hides that the latch is not on disk",
        ("                self._tell(NOT_LATCHED)\n", "                pass\n"),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_second_outage_on_the_same_day_is_paged_again",
        "risk/database_lost.py",
        "the second outage's pages have the first one's key",
        ("        return code if self._nth < 2 else", "        return code if True else"),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_lock_held_by_an_old_session_is_an_answer_and_the_row_is_still_read_in_that_turn",
        "lease/bounded.py",
        "an answer about an old session ends the turn's asking",
        (
            "            except LeaseLockHeld:\n                raise  # the store answered: the row may still be read in this turn\n",
            "",
        ),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_an_error_of_any_kind_ends_the_asking_for_that_turn",
        "lease/bounded.py",
        "only a lost connection ends the turn's asking",
        (
            "            except BaseException:\n                self._failed = True",
            "            except ConnectionError:\n                self._failed = True",
        ),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_call_waits_only_for_what_the_turn_has_left",
        "lease/bounded.py",
        "each call of a turn waits the whole limit",
        (
            "                call.done.wait(max(until - time.monotonic(), 0))",
            "                call.done.wait(self._limit_s)",
        ),
    ),
    b(
        "DB-0",
        f"{DL}::test_db0_a_connect_that_ends_after_it_was_given_up_is_closed_and_asked_nothing",
        "lease/lease.py",
        "a connect given up is set up and used",
        ('        if cut:\n            raise ConnectionError("given up while connecting")\n', ""),
    ),
    b(
        "DB-2",
        f"{DL}::test_db2_a_row_that_cannot_be_read_between_two_renewals_begins_the_outage_and_another_writer_ends_it",
        "lease/lease.py",
        "a check before an entry that failed begins no outage",
        (
            '            self._lost = True\n            raise LeaseError("LEASE_STORE_UNREACHABLE") from e',
            '            raise LeaseError("LEASE_STORE_UNREACHABLE") from e',
        ),
    ),
    b(
        "DB-2",
        f"{DL}::test_db2_a_row_that_cannot_be_read_between_two_renewals_begins_the_outage_and_another_writer_ends_it",
        "lease/lease.py",
        "a check before an exit that failed begins no outage",
        (
            "            self._lost = True\n            if self.token is not None and",
            "            if self.token is not None and",
        ),
    ),
    b(
        "DB-2",
        f"{DL}::test_db2_a_row_that_cannot_be_read_between_two_renewals_begins_the_outage_and_another_writer_ends_it",
        "lease/lease.py",
        "another writer seen in the row leaves the outage running",
        ("        self.token, self._good_at, self._lost = None, None, False", "        self.token = None"),
    ),
    b(
        "DB-2",
        f"{LD}::test_db2_the_shipped_start_is_45_s_and_three_missed_renewals",
        "risk/database_lost.py",
        "the close starts two seconds late",
        ("START_S: Final = 45.0", "START_S: Final = 47.0"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_the_slowest_call_counts_for_two_minutes_and_with_none_the_longest_one_can_take",
        "risk/database_lost.py",
        "a slow call is forgotten after half a minute",
        ("RECENT_S: Final = 120.0", "RECENT_S: Final = 30.0"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_the_slowest_call_counts_for_two_minutes_and_with_none_the_longest_one_can_take",
        "risk/database_lost.py",
        "with no call measured the broker is taken for instant",
        ("default=CALL_READ_S", "default=0.0"),
    ),
    b(
        "DB-2",
        f"{LD}::test_db2_missed_renewals_before_a_good_one_are_not_counted_after_it",
        "risk/database_lost.py",
        "missed renewals are counted across a good one",
        ("            self._failed, self._started = 0, False", "            self._started = False"),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_second_outage_on_the_same_day_is_paged_again",
        "risk/database_lost.py",
        "a trade is told of only in the first outage",
        ("            self._said.clear()\n            return", "            return"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_stop_for_fewer_lots_than_held_is_not_told_as_kept",
        "risk/database_lost.py",
        "any resting stop counts as the trade's",
        ("and o.remaining >= t.held:", "and o.remaining > 0:"),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_fault_in_the_rule_itself_is_paged_and_the_poll_goes_on",
        "risk/database_lost.py",
        "a fault in the rule is only logged",
        ('                self.gw._page_once("DATABASE_LOST_CHECK_FAILED")\n', "                pass\n"),
    ),
    b(
        "DB-5",
        f"{LD}::test_db5_a_latch_that_could_not_be_written_is_paged_as_such[True]",
        "risk/database_lost.py",
        "a latch that could not be written is not a page",
        ('            gw._page_once("LATCH_UNREADABLE")\n', "            pass\n"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_stop_that_cannot_be_read_until_the_window_ends_is_paged",
        "risk/database_lost.py",
        "a stop never read back is not told at the window's end",
        (" or age >= self.gw.lease.window_s:", ":"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_page_goes_out_without_its_trades_number_when_that_cannot_be_saved",
        "risk/database_lost.py",
        "a page that cannot be numbered is not sent",
        ("            self.gw.page(self._numbered(code))\n        with", "            pass\n        with"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_exit_starts_only_with_time_for_the_five_calls_up_to_its_sell",
        "oms/sender.py",
        "an exit starts with time for four calls",
        ("SELL_CALLS = 5", "SELL_CALLS = 4"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_the_time_a_broker_takes_for_an_order_is_measured_too",
        "oms/sender.py",
        "the time of an order's own call is not measured",
        ("o = self.outage.timed(lambda: self.b.place(req))", "o = self.b.place(req)"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_an_entry_that_still_works_is_cancelled_before_the_window_ends_however_slow_the_broker[10.0]",
        "risk/database_lost.py",
        "the cancel of an entry waits for the third missed renewal",
        ("        if (self.gw.lease.unrenewed_s() or 0.0) >= START_S:", "        if self.closing():"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_partial_exit_is_held_from_the_moment_the_whole_trade_is_being_closed[44.0-3-True]",
        "risk/database_lost.py",
        "a part is held two seconds before the close starts",
        ("age >= START_S and self._failed", "age >= START_S - 2 and self._failed"),
    ),
    b(
        "DB-3",
        f"{LD}::test_db3_a_partial_exit_is_held_from_the_moment_the_whole_trade_is_being_closed[46.0-2-True]",
        "risk/database_lost.py",
        "a part is held after two missed renewals",
        ("age >= START_S and self._failed >= FAILED_RENEWALS", "age >= START_S"),
    ),
]

# BVA, the age of the broker view: the engine-state answer says when the positions were last really read
BVA = "unit/test_engine_state_positions_read_at.py"
BREAKS += [
    b(
        "BVA",
        f"{BVA}::test_bva_the_answer_carries_the_time_of_the_last_positions_read_not_its_own[options_clone]",
        "gateway.py",
        "the positions are stamped with the time of the answer",
        (
            '                "positions_read_at": to_utc_iso(self._positions_at) if self._positions_at is not None else None,',
            '                "positions_read_at": to_utc_iso(self.now()),',
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_the_answer_carries_the_time_of_the_last_positions_read_not_its_own[gap_hunter]",
        "gateway.py",
        "an engine that holds nothing is not told when the positions were read",
        (
            '                "positions_read_at": to_utc_iso(self._positions_at) if self._positions_at is not None else None,',
            '                "positions_read_at": to_utc_iso(self._positions_at) if self._positions_at is not None and positions else None,',
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_while_the_broker_cannot_be_read_the_time_stays_that_of_the_last_good_read[account]",
        "gateway.py",
        "a read that failed is taken for a read",
        (
            ("            return None\n        positions_at = self.now()"),
            ("            self._positions_at = self.now()\n            return None\n        positions_at = self.now()"),
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_while_the_broker_cannot_be_read_the_time_stays_that_of_the_last_good_read[positions]",
        "gateway.py",
        "the time is taken before the positions read, also when that read then fails",
        (
            '            positions = {p.symbol: p for p in self._timed("positions", self.b.positions)}',
            (
                "            self._positions_at = self.now()\n"
                '            positions = {p.symbol: p for p in self._timed("positions", self.b.positions)}'
            ),
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_it_is_null_until_the_first_good_read",
        "gateway.py",
        "with no good read yet the time of the answer stands in",
        (
            '                "positions_read_at": to_utc_iso(self._positions_at) if self._positions_at is not None else None,',
            '                "positions_read_at": to_utc_iso(self._positions_at or self.now()),',
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_after_a_restart_with_no_broker_the_position_is_listed_and_the_time_is_null",
        "gateway.py",
        "after a restart a position from the disk is given as just read",
        (
            '                "positions_read_at": to_utc_iso(self._positions_at) if self._positions_at is not None else None,',
            '                "positions_read_at": to_utc_iso(self._positions_at or self.now()),',
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_a_slow_clock_read_does_not_make_the_positions_look_younger",
        "gateway.py",
        "the end of the whole view is given for the positions read",
        (
            '                "positions_read_at": to_utc_iso(self._positions_at) if self._positions_at is not None else None,',
            '                "positions_read_at": to_utc_iso(self.last_view) if self.last_view is not None else None,',
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_a_kept_answer_carries_the_time_of_the_read_it_was_built_on",
        "gateway.py",
        "a kept answer's positions are given as just read",
        (
            '        answer = {**copy.deepcopy(kept[1]), "as_of": to_utc_iso(now)}',
            '        answer = {**copy.deepcopy(kept[1]), "as_of": to_utc_iso(now), "positions_read_at": to_utc_iso(now)}',
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_the_snapshot_does_not_carry_it_and_still_passes_its_schema",
        "gateway.py",
        "the field is published in the snapshot, whose contract refuses it",
        (
            '                    "used_usd": st["used_usd"],',
            (
                '                    "used_usd": st["used_usd"],\n'
                '                    "positions_read_at": st["positions_read_at"],'
            ),
        ),
    ),
    b(
        "BVA",
        f"{BVA}::test_bva_it_is_the_only_key_added_to_the_answer",
        "gateway.py",
        "a key of the answer is dropped",
        (
            ('                "ledger_ok": self.j.healthy,\n                "reconcile": self.reconcile_state(),'),
            '                "reconcile": self.reconcile_state(),',
        ),
    ),
]


# EODF: a session that does not end flat is not OK at the end-of-day reconcile
EF = "unit/test_eod_not_flat.py"
STILL_OPEN = "bool(eod.open_trades(trades, outbox, symbols, set(), started))"
NOT_FLAT_IS = f"    something_open = bool(held) or {STILL_OPEN}"
NO_ANSWER_CAME = "isinstance(e, httpx.TransportError)"
NOT_FLAT_LAST = ("    if not something_open:  # then", "    if False:  # then")  # the second look at the same trades
NOT_FLAT_WRITE = (
    "    _block_and_page(gw, out, eod.NOT_FLAT, lambda: eod.write_not_flat_block(data_dir, started.date()))\n"
)
NOT_FLAT_FOUND = "    not_flat = something_open and _not_flat(gw, data_dir, started, out)\n"
NOT_FLAT_CODE = '    out["code"], out["not_flat"] = eod.NOT_FLAT, True\n'
EOD_HELD = "    held, read = ([], False) if refused else _positions(broker, ask)\n"
EOD_RECORDS = "    unreadable, errors = (True, []) if refused else _eod_records(gw, broker, ask, data_dir, day, out)\n"
EOD_ERRORS_RAISED = (EOD_RECORDS, EOD_RECORDS + "    if errors:\n        raise errors[0]\n")
EOD_PAGE = '    gw.page(code)\n    if out["block_unwritten"]'
EOD_DOWN = '"EOD_RECONCILE_BROKER_UNREADABLE"'
EOD_JUDGED = "    if _before_close(gw, started):\n        return False\n"
EOD_TRADES = "    trades, outbox = list(gw.oms.trades.values()), gw.oms.s.ob\n"
REFUSALS = "(400, 401, 403, 422)"
WORKING = "    if working is None or t.entry_cid in working:\n        return False\n"
OURS = "    return working_ids(left) & legs.keys()\n"
BOTH_KNOW = "min(o.filled_qty, leg.filled_qty)"  # the broker and our own leg
# an open order of ours is not flat on its own: taken out where a row is about its trade
NO_OURS = (OURS, "    return set()\n")
# nor the second look at the positions
NO_SECOND_LOOK = ("        if not something_open and any(t.active for t in trades):", "        if False:")
EOD_FILLS_READ = "    with contextlib.suppress(Exception):\n        broker.fills(day)\n"
POSITIONS_EXCEPT = (
    '    except Exception:  # noqa: BLE001 — not known to be flat: never "none held"; the run fails for it'
)


def ef(test: str, what: str, *edits: tuple[str, str], file: str = "jobs.py") -> Break:
    return b("EODF", f"{EF}::test_eodflat_{test}", file, what, *edits)


BREAKS += [
    ef(
        "a_contract_still_held_is_not_ok_though_the_fills_agree",
        "a position still held is OK when the fills agree",
        (NOT_FLAT_IS, f"    something_open = {STILL_OPEN}"),
    ),
    ef(
        "a_contract_still_held_is_not_ok_though_the_fills_agree",
        "a night not flat writes no block: the next arming is allowed",
        (NOT_FLAT_WRITE, ""),
    ),
    ef(
        "a_contract_still_held_is_not_ok_though_the_fills_agree",
        "a night not flat exits 0",
        (
            "    elif not_flat:\n        exit_code = REFUSED",
            "    elif not_flat:\n        exit_code = OK",
        ),
    ),
    ef(
        "a_trade_still_active_is_not_ok_though_the_broker_is_flat",
        "a trade still active is OK when the broker is flat",
        (NOT_FLAT_IS, "    something_open = bool(held)"),
        NOT_FLAT_LAST,
    ),
    ef(
        "a_contract_held_and_its_trade_active_is_not_ok_and_paged_once",
        "a night not flat is not paged",
        (EOD_PAGE, EOD_PAGE.replace("gw.page(code)", "pass")),
    ),
    ef(
        "holding_a_sell_the_broker_took_before_a_restart_and_never_filled",
        "fills that agree are a clean night",
        (NOT_FLAT_IS, "    something_open = False"),
        NOT_FLAT_LAST,
    ),
    ef(
        "unbooked_a_sell_that_filled_and_was_never_booked_to_its_trade",
        "only the broker's positions are read: a fill never booked to its trade is OK",
        (NOT_FLAT_IS, "    something_open = bool(held)"),
        NOT_FLAT_LAST,
    ),
    ef(
        "a_flat_view_held_in_memory_is_never_a_flat_night[positions]",
        "positions the run could not read itself are a flat night",
        ("    elif not read:", "    elif False:"),
    ),
    ef(
        "a_flat_view_held_in_memory_is_never_a_flat_night[nothing]",
        "a broker that cannot be read at all exits 0",
        (
            f'        out["code"] = {EOD_DOWN}\n        exit_code = FAILED',
            f'        out["code"] = {EOD_DOWN}\n        exit_code = OK',
        ),
    ),
    ef(
        "the_run_reads_the_broker_itself_and_judges_that_read",
        "the night is judged by the positions the gateway holds in memory",
        (EOD_HELD, "    held, read = list(gw.positions.values()), True\n"),
    ),
    ef(
        "the_page_is_urgent_like_a_mismatch_s",
        "the not-flat page is a notice: a lost one is let go",
        (
            'frozenset({"OVERNIGHT_HOLD", "EOD_RESULT_UNWRITTEN"})',
            'frozenset({"OVERNIGHT_HOLD", "EOD_RESULT_UNWRITTEN", "EOD_NOT_FLAT"})',
        ),
        file="runtime.py",
    ),
    ef(
        "a_flat_night_stays_ok_and_blocks_nothing",
        "every night is not flat",
        (NOT_FLAT_IS, "    something_open = True"),
    ),
    ef(
        "a_positions_read_that_fails_is_a_failed_run_never_ok[err0]",
        "positions that cannot be read are OK",
        ("    elif not read:", "    elif False:"),
    ),
    ef(
        "a_positions_read_that_fails_is_a_failed_run_never_ok[err0]",
        "positions that cannot be read count as none held",
        (POSITIONS_EXCEPT + "\n        return [], False", POSITIONS_EXCEPT + "\n        return [], True"),
    ),
    ef(
        "a_positions_read_that_fails_is_a_failed_run_never_ok[err2]",
        "a positions read that fails any other way raises out of the reconcile",
        (POSITIONS_EXCEPT, POSITIONS_EXCEPT.replace("except Exception", "except BrokerError")),
    ),
    ef(
        "a_trade_still_active_is_not_flat_whether_or_not_the_positions_read",
        "positions that cannot be read hide a trade known to be active (no block)",
        (NOT_FLAT_IS, f"    something_open = read and (bool(held) or {STILL_OPEN})"),
        NOT_FLAT_LAST,
    ),
    ef(
        "a_fill_mismatch_with_a_position_held_is_still_a_mismatch",
        "a night not flat takes a fill mismatch's place",
        ("    if res is not None and not res.ok:", "    if res is not None and not res.ok and not not_flat:"),
    ),
    ef(
        "fills_that_cannot_be_read_stay_their_own_failure[err0]",
        "fills that cannot be read on a flat night are OK",
        ("    elif unreadable:", "    elif False:"),
    ),
    ef(
        "the_not_flat_block_names_the_date_and_its_own_code_and_no_mismatch",
        "the not-flat block calls itself a mismatch",
        ('"mismatches": 0, "code": NOT_FLAT}', '"mismatches": 0, "code": "RECONCILE_MISMATCH"}'),
        file="reconcile/eod.py",
    ),
    ef(
        "a_block_already_there_is_left_as_the_owner_will_find_it",
        "a night not flat replaces an earlier mismatch's block",
        ("    if (data_dir / BLOCK_FILE).exists():\n        return\n", ""),
        file="reconcile/eod.py",
    ),
    ef(
        "the_rest_of_the_run_is_still_done[unreadable]",
        "positions that cannot be read end the run before the day is recorded",
        (EOD_HELD, EOD_HELD + "    if not read:\n        return FAILED\n"),
    ),
    ef(
        "the_rest_of_the_run_is_still_done[held]",
        "a night not flat ends the run before the day is recorded",
        (NOT_FLAT_FOUND, NOT_FLAT_FOUND + "    if not_flat:\n        return REFUSED\n"),
    ),
    # known not flat: nothing read or written later loses it
    ef(
        "known_not_flat_is_never_lost_to_a_later_fault[fills-TransportError-held]",
        "fills that cannot be read take a night not flat's place",
        ("    elif not_flat:", "    elif not_flat and not unreadable:"),
    ),
    ef(
        "known_not_flat_is_never_lost_to_a_later_fault[fills-ValueError-held]",
        "fills that do not parse are raised over a night not flat",
        ("        return False, [e]", "        raise"),
    ),
    ef(
        "known_not_flat_is_never_lost_to_a_later_fault[cash_flows-BrokerError-held]",
        "a refused cash-flows read is raised over a night not flat (no page)",
        EOD_ERRORS_RAISED,
    ),
    ef(
        "known_not_flat_is_never_lost_to_a_later_fault[record_day-OSError-active]",
        "a day that cannot be recorded is raised over a night not flat (no page)",
        EOD_ERRORS_RAISED,
    ),
    ef(
        "the_block_is_there_before_anything_else_is_read",
        "the block is written after the fills, the account and the day's figures are read",
        (NOT_FLAT_WRITE, ""),
        (EOD_RECORDS, EOD_RECORDS + "    if not_flat:\n    " + NOT_FLAT_WRITE),
    ),
    ef(
        "the_owner_is_also_told_what_a_not_flat_run_could_not_do[fills-err0-EOD_RECONCILE_BROKER_UNREADABLE]",
        "fills not compared on a night not flat are not said",
        ("    if unreadable:\n", "    if unreadable and not not_flat:\n"),
    ),
    ef(
        "the_owner_is_also_told_what_a_not_flat_run_could_not_do[record_day-err3-EOD_RECONCILE_FAILED]",
        "a day not recorded on a night not flat is not said",
        ('        gw.page("EOD_RECONCILE_FAILED")\n', ""),
    ),
    ef(
        "a_part_that_fails_does_not_stop_the_next_one",
        "a day that cannot be recorded ends the run before the deliveries are",
        ("        errors.append(e)\n    try:", "        return False, [e]\n    try:"),
    ),
    ef(
        "a_mismatch_outranks_all_and_is_never_lost_to_a_later_fault[flat-account-err0]",
        "an account that cannot be read takes a known mismatch's place (no block)",
        ("    if res is not None and not res.ok:", "    if res is not None and not res.ok and not unreadable:"),
    ),
    ef(
        "a_mismatch_outranks_all_and_is_never_lost_to_a_later_fault[flat-deliveries-err4]",
        "deliveries that cannot be written are raised over a known mismatch (no block)",
        EOD_ERRORS_RAISED,
    ),
    ef(
        "positions_not_read_are_still_paged_when_a_later_part_fails[record_day-err1]",
        "a day that cannot be recorded is raised over positions not read (no page)",
        ("    elif not read:", "    elif not read and not errors:"),
    ),
    # a block that cannot be written
    ef(
        "the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]",
        "a not-flat block that cannot be written is raised before the page",
        (NOT_FLAT_WRITE, "    eod.write_not_flat_block(data_dir, started.date())\n    gw.page(eod.NOT_FLAT)\n"),
    ),
    ef(
        "the_page_goes_out_when_the_block_cannot_be_written_and_says_so[active]",
        "a block that could not be written is not said by a page",
        ('        gw.page("EOD_BLOCK_UNWRITTEN")\n', "        pass\n"),
    ),
    ef(
        "the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]",
        "a block that could not be written is not said in the result file",
        ('        doc["block_unwritten"] = True\n', "        pass\n"),
        file="reconcile/eod.py",
    ),
    ef(
        "a_mismatch_s_page_goes_out_too_when_its_block_cannot_be_written",
        "a mismatch's block that cannot be written is raised before the page",
        (
            '        _block_and_page(gw, out, "RECONCILE_MISMATCH", lambda: eod.write_block(data_dir, res))\n',
            '        eod.write_block(data_dir, res)\n        gw.page("RECONCILE_MISMATCH")\n',
        ),
    ),
    ef(
        "the_result_file_says_nothing_of_a_block_that_was_written_or_not_owed",
        "every result file says that a block could not be written",
        ("    if block_unwritten:\n", "    if True:\n"),
        file="reconcile/eod.py",
    ),
    ef(
        "a_data_folder_that_cannot_be_read_is_not_taken_for_a_block_already_there",
        "a data folder that cannot be read holds a block already",
        ("    if (data_dir / BLOCK_FILE).exists():\n", "    if blocked(data_dir):\n"),
        file="reconcile/eod.py",
    ),
    # the broker's own rows
    ef(
        "a_row_of_quantity_zero_is_not_a_holding",
        "every row of the positions is a holding, one of quantity zero too",
        ("[p for p in rows if p.is_held]", "list(rows)"),
    ),
    ef(
        "any_other_quantity_is_a_holding[a-fraction]",
        "a fraction of a share is not a holding",
        ("        return self.qty != 0 or bool(self.broker_qty)", "        return self.qty != 0"),
        file="types.py",
    ),
    ef(
        "any_other_quantity_is_a_holding[a-short]",
        "a short is not a holding",
        ("        return self.qty != 0 or bool(self.broker_qty)", "        return self.qty > 0"),
        file="types.py",
    ),
    ef(
        "a_malformed_positions_row_is_unreadable_never_flat[null]",
        "a row that is not an object is dropped in silence",
        ("        rows.malformed = len(raw) - sum(", "        rows.malformed = len(rows) - sum("),
        file="broker/alpaca.py",
    ),
    ef(
        "a_malformed_positions_row_is_unreadable_never_flat[quantity-text]",
        "a quantity that does not read is a quantity of zero",
        ("sum(1 for p in rows if p.broker_qty is not None)", "len(rows)"),
        file="broker/alpaca.py",
    ),
    ef(
        "a_malformed_positions_row_is_unreadable_never_flat[empty]",
        "the run does not look at whether a row was malformed",
        (', not getattr(rows, "malformed", 0)', ", True"),
    ),
    ef(
        "a_row_that_reads_beside_one_that_does_not_is_still_held[body0]",
        "a malformed row hides a position that did read (no block)",
        (NOT_FLAT_IS, f"    something_open = read and (bool(held) or {STILL_OPEN})"),
        NOT_FLAT_LAST,
    ),
    ef(
        "a_malformed_row_is_said_and_the_rows_themselves_read_as_before",
        "a row whose quantity does not read is taken from the gateway's view",
        (
            "for p in raw if isinstance(p, Mapping))",
            'for p in raw if isinstance(p, Mapping) and _dec(p.get("qty")) is not None)',
        ),
        file="broker/alpaca.py",
    ),
    # before the session's close
    ef(
        "a_trade_open_before_the_close_is_not_judged_and_never_ok[start0-at0]",
        "a healthy trade open during the session is paged and blocks the next arming",
        (EOD_JUDGED, ""),
    ),
    ef(
        "a_trade_open_before_the_close_is_not_judged_and_never_ok[start2-at2]",
        "a half day's close is not looked at",
        ("now < session.close", "now.time() < REGULAR_CLOSE and session.close.time() == REGULAR_CLOSE"),
    ),
    ef(
        "a_trade_open_before_the_close_is_not_judged_and_never_ok[start1-at1]",
        "a run before the close writes the night OK with a trade open",
        ("    elif something_open:", "    elif False:"),
    ),
    ef(
        "a_flat_account_before_the_close_ends_clean_and_the_night_is_judged_after_it",
        "every run before the close is refused, a flat account's too",
        ("    elif something_open:", "    elif something_open or _before_close(gw, started):"),
    ),
    ef(
        "from_the_close_on_a_night_not_flat_is_judged[start1-at1]",
        "after a half day's close nothing is judged until 16:00",
        ("now < session.close", "now.time() < REGULAR_CLOSE"),
    ),
    ef(
        "from_the_close_on_a_night_not_flat_is_judged[start2-at2]",
        "on a day with no session nothing is judged",
        ("    return session is not None and now < session.close", "    return session is None or now < session.close"),
    ),
    ef(
        "with_no_calendar_to_say_the_session_is_open_the_night_is_judged[raises]",
        "with no calendar nothing is judged",
        ("the session is still open\n        return False", "the session is still open\n        return True"),
    ),
    ef(
        "the_1645_run_does_not_wait_on_a_calendar",
        "the 16:45 run asks for a calendar before it writes the block",
        ("    if now.time() >= REGULAR_CLOSE:\n        return False\n", ""),
    ),
    # an entry that never reached the broker
    ef(
        "an_entry_that_never_reached_the_broker_does_not_block_every_night",
        "an entry that never reached the broker is an open trade for ever",
        ("if t.active and not _never_arrived(t, outbox, held, working, now)]", "if t.active]"),
        file="reconcile/eod.py",
    ),
    ef(
        "an_absent_entry_is_open_until_its_late_watch_is_over[1-EOD_NOT_FLAT]",
        "an absent entry is let go while its order is still looked for",
        ("    return leg.broker_refused or now - leg.sent_at >= LATE_WATCH", "    return True"),
        file="reconcile/eod.py",
    ),
    *(
        ef(f"everything_else_about_an_open_trade_stays_strict[{case}]", what, edit, file="reconcile/eod.py")
        for case, what, edit in (
            (
                "_positions_not_read",
                "an absent entry is let go though the positions were not read",
                ("held is None or t.symbol in held", "t.symbol in (held or ())"),
            ),
            (
                "_something_filled",
                "an absent entry with a fill is let go",
                ("t.filled_qty or t.sells or", "t.sells or"),
            ),
            (
                "_something_sold",
                "an absent entry with a sell is let go",
                ("t.filled_qty or t.sells or", "t.filled_qty or"),
            ),
            ("_still_entering", "a trade still entering is let go by its leg alone", (' or t.state != "absent"', "")),
        )
    ),
    ef(
        "everything_else_about_an_open_trade_stays_strict[_positions_not_read_whole]",
        "an absent entry is let go though a row of the positions was malformed",
        ("in held} if read and broker.account_verified else", "in held} if broker.account_verified else"),
        NO_SECOND_LOOK,
    ),
    Break(
        "EODF",
        "unit/test_review_fixes.py::test_e14_a_delivery_is_protected_and_closed_only_on_the_owners_request",
        "jobs.py",
        ((NOT_FLAT_WRITE, ""),),
        "a night that ends holding a delivery blocks nothing: the next arming is allowed",
    ),
    # edits a reader might make in good faith, each of which the rest of the suite let through
    ef(
        "an_absent_entry_is_open_until_its_late_watch_is_over[1-EOD_NOT_FLAT]",
        "an absent trade is never an open one",
        ("if t.active and not _never_arrived(t, outbox, held, working, now)]", 'if t.active and t.state != "absent"]'),
        file="reconcile/eod.py",
    ),
    ef(
        "a_trade_of_an_earlier_day_still_active_is_not_flat[open]",
        "only the trades of the day are looked at",
        (
            EOD_TRADES,
            EOD_TRADES.replace(
                "list(gw.oms.trades.values())", "[t for t in gw.oms.trades.values() if t.date == day.isoformat()]"
            ),
        ),
        ("something_open = bool(ours) or ", "something_open = "),
    ),
    ef(
        "a_trade_still_active_counts_whichever_engine_it_is_of[execution]",
        "the gateway's own trades (a delivery's close) are not looked at",
        (
            EOD_TRADES,
            EOD_TRADES.replace(
                "list(gw.oms.trades.values())", '[t for t in gw.oms.trades.values() if t.engine != "execution"]'
            ),
        ),
    ),
    ef(
        "a_contract_held_in_memory_never_stands_in_for_a_read_that_failed",
        "positions that cannot be read are the ones the gateway holds in memory",
        (EOD_HELD, EOD_HELD + "    held = held if read else list(gw.positions.values())\n"),
    ),
    ef(
        "the_block_is_there_before_anything_else_is_read",
        "the positions are read after the fills",
        (EOD_HELD, EOD_FILLS_READ + EOD_HELD),
    ),
    ef(
        "the_block_is_there_before_anything_else_is_read",
        "the positions are read last",
        (EOD_HELD, EOD_FILLS_READ + "    broker.option_events(day)\n" + EOD_HELD),
    ),
    ef(
        "the_page_follows_its_block",
        "the not-flat page goes out before its block",
        (NOT_FLAT_WRITE, "    gw.page(eod.NOT_FLAT)\n" + NOT_FLAT_WRITE),
    ),
    ef(
        "a_run_ended_in_the_middle_leaves_the_block_and_the_night_s_code",
        "the night's code is set at the end of the run",
        (NOT_FLAT_CODE, '    out["not_flat"] = True\n'),
        ("    elif not_flat:\n", '    elif not_flat:\n        out["code"] = eod.NOT_FLAT\n'),
    ),
    ef(
        "whatever_the_broker_holds_is_not_flat[100-stock]",
        "only options are holdings",
        ("[p for p in rows if p.is_held]", '[p for p in rows if p.is_held and p.asset_class == "option"]'),
    ),
    ef(
        "whatever_the_broker_holds_is_not_flat[-1-option]",
        "only a long position is a holding",
        ("[p for p in rows if p.is_held]", "[p for p in rows if p.qty > 0]"),
    ),
    ef(
        "a_positions_read_that_fails_is_a_failed_run_never_ok[err3]",
        "only the broker's errors and a bad value are a positions read that failed",
        (POSITIONS_EXCEPT, POSITIONS_EXCEPT.replace("except Exception", "except (BrokerError, ValueError)")),
    ),
    ef(
        "the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]",
        "the block is written plainly: not atomic, not fsynced",
        (
            '    durable_write(data_dir / BLOCK_FILE, json.dumps({"date": date.isoformat(), "mismatches": 0, "code": NOT_FLAT}))',
            '    (data_dir / BLOCK_FILE).write_text(json.dumps({"date": date.isoformat(), "mismatches": 0, "code": NOT_FLAT}))',
        ),
        file="reconcile/eod.py",
    ),
    ef(
        "the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]",
        "a block that cannot be written is swallowed in silence",
        ('        out["block_unwritten"] = True\n', "        pass\n"),
    ),
    # a fills row that says no whole quantity
    ef(
        "a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[text]",
        "the run does not look at whether a fills row was malformed",
        ('    if getattr(fills, "malformed", 0):', "    if False:"),
    ),
    ef(
        "a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[missing]",
        "a fills row without a quantity is a fill of zero",
        ("if n is None or n <= 0 or", "if n is not None and n <= 0 or n is not None and"),
        file="broker/alpaca.py",
    ),
    ef(
        "a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[negative]",
        "a fill of less than nothing is read as one",
        ("if n is None or n <= 0 or", "if n is None or n == 0 or"),
        file="broker/alpaca.py",
    ),
    ef(
        "our_own_fills_are_never_cut_to_a_whole_number",
        "a fill that is not whole is cut to one that is",
        (" or n != n.to_integral_value()", ""),
        file="broker/alpaca.py",
    ),
    ef(
        "a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[no-object]",
        "a fills row that is no object is passed over",
        (
            '                if not isinstance(a, Mapping):\n                    raise TransportError("BAD_ACTIVITY")',
            "                if not isinstance(a, Mapping):\n                    continue",
        ),
        file="broker/alpaca.py",
    ),
    ef(
        "a_bad_fills_row_is_counted_and_the_rows_themselves_read_as_before",
        "a fills row without a whole quantity is taken from every reader",
        (
            "                    out.malformed += 1\n",
            "                    out.malformed += 1\n                    continue\n",
        ),
        file="broker/alpaca.py",
    ),
    # an entry the broker refused
    ef(
        "an_entry_the_broker_refused_does_not_cost_the_next_night[403]",
        "a refused entry is open for the 8 hours, as one whose answer was lost",
        ("return leg.broker_refused or now", "return now"),
        file="reconcile/eod.py",
    ),
    ef(
        "an_entry_the_broker_refused_does_not_cost_the_next_night[422]",
        "the refusal is not journalled: the job, another process, never learns of it",
        ('json.dumps({"refused": leg.reason}) if leg.broker_refused else None', "None"),
        file="outbox/store.py",
    ),
    ef(
        "any_answer_that_is_no_refusal_stays_open_for_the_late_watch[408]",
        "a 408 is a refusal",
        (REFUSALS, "(400, 401, 403, 408, 422)"),
        file="outbox/store.py",
    ),
    ef(
        "any_answer_that_is_no_refusal_stays_open_for_the_late_watch[429]",
        "a 429 is a refusal",
        (REFUSALS, "(400, 401, 403, 422, 429)"),
        file="outbox/store.py",
    ),
    ef(
        "any_answer_that_is_no_refusal_stays_open_for_the_late_watch[500]",
        "a 5xx is a refusal",
        (REFUSALS, "(400, 401, 403, 422, 500)"),
        file="outbox/store.py",
    ),
    ef(
        "a_refused_entry_is_let_go_on_nothing_less_than_all_the_conditions[_positions_not_read]",
        "a refused entry is let go though the positions were not read",
        ("held is None or t.symbol in held", "t.symbol in (held or ())"),
        file="reconcile/eod.py",
    ),
    ef(
        "a_refused_entry_is_let_go_on_nothing_less_than_all_the_conditions[_still_entering]",
        "a refused entry is let go before its trade is given up as absent",
        (' or t.state != "absent"', ""),
        file="reconcile/eod.py",
    ),
    ef(
        "a_fill_of_a_refused_entry_that_shows_up_is_a_mismatch",
        "a fill of an order the journal does not know is passed over",
        ("sorted(set(journal) | set(got))", "sorted(journal)"),
        file="reconcile/eod.py",
    ),
    ef(
        "the_refusal_is_all_a_restart_learns_from_its_new_journal_field",
        "a restart brings the refusal back as the leg's reason, and answers a re-post anew",
        (
            '                leg.broker_refused = _refusal(r.get("raw"))\n',
            '                leg.broker_refused = _refusal(r.get("raw"))\n                leg.reason = str(r.get("raw"))\n',
        ),
        file="outbox/store.py",
    ),
    # told at once, and of everything
    ef(
        "the_owner_is_told_before_anything_else_is_read[open_orders]",
        "the not-flat page waits for the rest of the run",
        (NOT_FLAT_WRITE, NOT_FLAT_WRITE.replace("eod.NOT_FLAT", '""')),
        ("    elif not_flat:\n", "    elif not_flat:\n        gw.page(eod.NOT_FLAT)\n"),
    ),
    ef(
        "each_thing_that_is_true_is_paged_once[unreadable-mismatch]",
        "positions not read are told only when nothing else is wrong",
        ('    if not read and not refused:\n        gw.page("EOD_POSITIONS_UNREADABLE")\n', ""),
        (
            '        out["code"] = "EOD_POSITIONS_UNREADABLE"\n',
            '        out["code"] = "EOD_POSITIONS_UNREADABLE"\n        gw.page("EOD_POSITIONS_UNREADABLE")\n',
        ),
    ),
    ef(
        "each_thing_that_is_true_is_paged_once[held-mismatch]",
        "the file of a mismatch does not say that the night was not flat",
        ('        doc["not_flat"] = True\n', "        pass\n"),
        file="reconcile/eod.py",
    ),
    ef(
        "each_thing_that_is_true_is_paged_once[held-agree]",
        "the file says not flat twice",
        ("    if not_flat and code != NOT_FLAT:", "    if not_flat:"),
        file="reconcile/eod.py",
    ),
    ef(
        "two_blocks_not_written_are_told_once",
        "each block not written is paged",
        (" and not told:", ":"),
    ),
    # the account the key opened
    ef(
        "the_key_opens_another_account_is_never_ok[flat]",
        "the run does not ask whose account it reads",
        ("    refused = _another_account(broker, ask)\n", "    refused = False\n"),
        ("    if not broker.account_verified:  # read at last", "    if False:  # read at last"),
    ),
    ef(
        "the_key_opens_another_account_is_never_ok[holding]",
        "the positions of another account are judged",
        (EOD_HELD, "    held, read = _positions(broker, ask)\n"),
    ),
    ef(
        "the_key_opens_another_account_is_never_ok[flat]",
        "the owner is not told which rule refused the account",
        ('getattr(broker, "account_refused", ()):  # the policy', "():  # the policy"),
    ),
    ef(
        "the_other_account_is_found_out_by_a_later_read_of_the_run",
        "what was read before another account was found out is judged",
        ("    if not broker.account_verified:  # read at last", "    if False:  # read at last"),
    ),
    ef(
        "an_account_that_cannot_be_read_does_not_hide_what_its_key_holds",
        "an account that cannot be read is another one (no block)",
        ('return bool(getattr(broker, "account_refused", ()))', "return True"),
    ),
    ef(
        "an_empty_account_that_is_not_known_to_be_ours_closes_no_trade[codes1-accounts1]",
        "positions of an account not verified show that a contract is gone",
        ("in held} if read and broker.account_verified else", "in held} if read else"),
    ),
    # the run's start
    ef(
        "midnight_during_a_read_changes_nothing[positions]",
        "the hour is taken after the positions are read: past midnight nothing is judged",
        (EOD_JUDGED, EOD_JUDGED.replace("started", "gw.ny_now()")),
    ),
    ef(
        "midnight_during_a_read_changes_nothing[fills]",
        "the file is the day's in which the run ended",
        ("            started.date(),\n", "            gw.ny_date(),\n"),
    ),
    ef(
        "a_run_begun_before_the_close_is_one_whenever_it_ends",
        "the file is stamped with the run's end",
        ("            started,\n            out[", "            gw.now(),\n            out["),
    ),
    # an entry given up as absent, and there after all
    ef(
        "a_refused_entry_that_is_working_after_all_is_not_flat[403]",
        "the open orders are not asked whether the entry is among them",
        (WORKING, ""),
        NO_OURS,
        file="reconcile/eod.py",
    ),
    ef(
        "an_entry_working_after_its_late_watch_is_not_flat",
        "only a refused entry is looked for among the open orders",
        (
            WORKING,
            WORKING.replace(
                "if working is None or t.entry_cid in working",
                "if leg.broker_refused and (working is None or t.entry_cid in working)",
            ),
        ),
        NO_OURS,
        file="reconcile/eod.py",
    ),
    ef(
        "a_refused_entry_that_is_working_after_all_is_not_flat[422]",
        "the trades given up as absent are not judged by the open orders",
        NOT_FLAT_LAST,
    ),
    ef(
        "an_absent_entry_is_open_when_the_open_orders_cannot_be_read[err0-refused]",
        "open orders that cannot be read are none",
        ("working is None or t.entry_cid in working", "t.entry_cid in (working or ())"),
        file="reconcile/eod.py",
    ),
    ef(
        "a_flat_night_is_judged_as_ever_when_the_open_orders_cannot_be_read[err0]",
        "open orders that cannot be read fail a flat night",
        ("    elif not read:", "    elif not read or orders is None:"),
    ),
    ef(
        "only_an_order_that_is_over_lets_its_entry_go[done_for_day-EOD_NOT_FLAT]",
        "an order that is done for today only is over",
        ("if not statuses.is_terminal(o.status)}", "if statuses.can_fill(o.status)}"),
        file="reconcile/eod.py",
    ),
    ef(
        "only_an_order_that_is_over_lets_its_entry_go[canceled-OK]",
        "an order that is over holds its entry open",
        ("if not statuses.is_terminal(o.status)}", "if o.status}"),
        file="reconcile/eod.py",
    ),
    ef(
        "an_open_order_that_names_no_client_id_is_not_a_read_to_let_an_entry_go_by[None]",
        "the run does not look at whether a row of the open orders was malformed",
        ('None if getattr(orders, "malformed", 0) else eod.working_ids(orders)', "eod.working_ids(orders)"),
    ),
    ef(
        "an_open_order_that_names_no_client_id_is_not_a_read_to_let_an_entry_go_by[row3]",
        "an open order without a client id is a row like the others",
        ("sum(1 for cid in named if cid and isinstance(cid, str))", "len(named)"),
        file="broker/alpaca.py",
    ),
    ef(
        "a_bad_open_orders_row_is_counted_and_the_rows_themselves_read_as_before",
        "an open order without a client id is taken from every reader",
        (
            "page = [parse_order(o) for o in raw if isinstance(o, Mapping)]",
            'page = [parse_order(o) for o in raw if isinstance(o, Mapping) and o.get("client_order_id")]',
        ),
        file="broker/alpaca.py",
    ),
    ef(
        "the_open_orders_are_read_once_for_the_decision_and_the_orphans",
        "the orphans are counted on another read",
        ("_orphans(gw, orders)\n", "_orphans(gw, broker.open_orders())\n"),
    ),
    ef(
        "a_refused_entry_working_before_the_close_is_not_judged_and_not_ok",
        "an absent entry found working is judged before the close",
        (EOD_JUDGED, ""),
    ),
    ef(
        "any_answer_that_is_no_refusal_stays_open_for_the_late_watch[409]",
        "a 409 is a refusal",
        (REFUSALS, "(400, 401, 403, 409, 422)"),
        file="outbox/store.py",
    ),
    ef(
        "any_answer_that_is_no_refusal_stays_open_for_the_late_watch[404]",
        "every 4xx but a 408 and a 429 is a refusal",
        (REFUSALS, "(s for s in range(400, 500) if s not in (408, 429))"),
        file="outbox/store.py",
    ),
    ef(
        "an_entry_the_broker_refused_does_not_cost_the_next_night[401]",
        "a 401 is no refusal",
        (REFUSALS, "(400, 403, 422)"),
        file="outbox/store.py",
    ),
    ef(
        "a_row_kept_under_a_wider_rule_reads_as_not_refused",
        "a row of the journal is a refusal whatever answer it names",
        ('str(doc.get("refused")) in REFUSED_BY_BROKER', 'bool(doc.get("refused"))'),
        file="outbox/store.py",
    ),
    # one second try of each read
    ef(
        "a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-503]",
        "no read is asked a second time",
        ("            if not e.no_answer or", "            if True or"),
    ),
    ef(
        "a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/orders-read-timeout]",
        "the second try is made at once",
        ("        self.sleep(EOD_AGAIN_S)\n", ""),
    ),
    *(
        ef(f"a_read_with_no_answer_is_asked_once_more_after_two_seconds[{path}-503]", f"{what} asked once", edit)
        for path, what, edit in (
            ("/v2/account", "the account is", ("        ask(broker.account)\n", "        broker.account()\n")),
            ("/v2/positions", "the positions are", ("ask(broker.positions)", "broker.positions()")),
            ("/v2/orders", "the open orders are", ("ask(broker.open_orders)", "broker.open_orders()")),
            ("/v2/account/activities/FILL", "the fills are", ("ask(lambda: broker.fills(day))", "broker.fills(day)")),
        )
    ),
    *(
        ef(
            f"a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-{case}]",
            what,
            edit,
            file="broker/alpaca.py",
        )
        for case, what, edit in (
            ("500", "a 5xx is not asked again", ('{r.status_code}", no_answer=True)', '{r.status_code}")')),
            ("429", "a 429 is not asked again", ('"HTTP 429", no_answer=True)', '"HTTP 429")')),
            (
                "no-connection",
                "no connection is not asked again",
                (NO_ANSWER_CAME, "isinstance(e, httpx.TimeoutException)"),
            ),
            (
                "read-timeout",
                "a timeout is not asked again",
                (NO_ANSWER_CAME, "isinstance(e, httpx.NetworkError)"),
            ),
            (
                "proxy",
                "a proxy's refusal is not asked again",
                (NO_ANSWER_CAME, "not isinstance(e, httpx.ProxyError)"),
            ),
            (
                "disconnected",
                "a dropped connection is not asked again",
                (NO_ANSWER_CAME, "not isinstance(e, httpx.RemoteProtocolError)"),
            ),
        )
    ),
    ef(
        "an_answer_that_refuses_or_is_malformed_is_never_asked_again[/v2/positions-no-json]",
        "an answer that cannot be used is asked for again",
        ("            if not e.no_answer or", "            if"),
    ),
    ef(
        "an_answer_that_refuses_or_is_malformed_is_never_asked_again[/v2/orders-403]",
        "a refused read is asked again",
        (
            "        except TransportError as e:\n            if not e.no_answer or",
            '        except BrokerError as e:\n            if not getattr(e, "no_answer", True) or',
        ),
    ),
    ef(
        "no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault[503]",
        "a read is asked until it answers",
        (
            "        self.sleep(EOD_AGAIN_S)\n        return read()",
            "        self.sleep(EOD_AGAIN_S)\n        return self(read)",
        ),
    ),
    ef(
        "no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault[500]",
        "an earlier read's back-off refuses a later one unsent",
        ("        elif now < self._next_try", "        if now < self._next_try"),
        file="broker/alpaca.py",
    ),
    ef(
        "no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault[429-for-a-minute]",
        "a 429's cool-down refuses every later read unsent",
        ('            pool = "priority"  # no cool-down holds it\n', "            pass\n"),
        file="broker/alpaca.py",
    ),
    ef(
        "no_second_try_begins_so_late_that_the_run_could_pass_three_minutes",
        "a second try is made however old the run is",
        (" or self.monotonic() - self.began + EOD_AGAIN_S > EOD_AGAIN_BY_S", ""),
    ),
    ef(
        "a_flat_night_whose_answers_are_slow_is_ok[all-6.0]",
        "a read of the run has less time to answer than the gateway's do",
        (
            '            pool = "priority"  # no cool-down holds it\n',
            '            pool, timeout = "priority", httpx.Timeout(5.0)\n',
        ),
        file="broker/alpaca.py",
    ),
    ef(
        "the_slowest_run_is_under_three_minutes",
        "no second try once the run is a minute old",
        ("EOD_AGAIN_BY_S: Final = 110.0", "EOD_AGAIN_BY_S: Final = 43.5"),
    ),
    # an open order of ours, whatever we hold of it
    ef(
        "an_entry_refused_as_a_duplicate_and_working_is_not_flat",
        "an open order of ours counts only through its trade",
        ("something_open = bool(ours) or ", "something_open = "),
    ),
    ef(
        "a_working_order_of_the_journal_s_is_not_flat_with_its_trade_file_gone[refused]",
        "an open order of ours counts only while its trade is there",
        (
            "        ours = eod.open_of_ours(outbox, orders or [])\n",
            "        ours = eod.open_of_ours(outbox, orders or []) & {t.entry_cid for t in trades}\n",
        ),
    ),
    ef(
        "any_open_order_the_journal_knows_is_not_flat[ours-and-a-bad-row]",
        "a bad row beside it hides an open order of ours",
        ("eod.open_of_ours(outbox, orders or [])", "eod.open_of_ours(outbox, orders or []) if working else set()"),
    ),
    ef(
        "an_open_order_that_is_over_or_not_of_the_journal_s_changes_nothing",
        "any open order at all is not flat",
        (OURS, OURS.replace(" & legs.keys()", "")),
        file="reconcile/eod.py",
    ),
    ef(
        "an_order_of_ours_filled_completely_and_still_listed_changes_nothing[calculated]",
        "an order of ours filled completely and still listed is not flat",
        (OURS, OURS.replace("left", "open_orders")),
        file="reconcile/eod.py",
    ),
    ef(
        "an_order_of_ours_not_known_to_be_filled_completely_is_not_flat[new-q=10,f=9]",
        "an order of ours filled in part has nothing left to fill",
        (BOTH_KNOW, "leg.filled_qty"),
        file="reconcile/eod.py",
    ),
    ef(
        "an_order_of_ours_not_known_to_be_filled_completely_is_not_flat[new-q=0,f=10]",
        "an order of ours of quantity zero is filled completely",
        ("not 0 < o.qty <=", "not o.qty <="),
        file="reconcile/eod.py",
    ),
    ef(
        "an_order_of_ours_not_known_to_be_filled_completely_is_not_flat[new-q=10.5,f=10]",
        "a quantity is cut to a whole number before it is compared",
        ('return Decimal(str(o.raw.get("qty", o.qty))) == o.qty', "return True"),
        file="reconcile/eod.py",
    ),
    ef(
        "an_entry_filled_completely_does_not_hide_what_is_open[absent]",
        "an absent entry is let go when the list says it is filled",
        (
            "for o in open_orders if not statuses.is_terminal(o.status)",
            "for o in open_orders if not statuses.is_terminal(o.status) and not 0 < o.qty <= o.filled_qty",
        ),
        file="reconcile/eod.py",
    ),
    ef(
        "the_journal_knows_every_fill_of_an_ordinary_night[sold_by_our_own_sell]",
        "an ordinary night whose orders are still listed is not flat",
        (OURS, OURS.replace("left", "open_orders")),
        file="reconcile/eod.py",
    ),
    *(
        ef(
            test,
            f"the broker's word alone says that a full fill is known{of}",
            (BOTH_KNOW, "o.filled_qty"),
            file="reconcile/eod.py",
        )
        for test, of in (
            ("a_full_fill_our_own_leg_does_not_know_is_not_flat[duplicate-new]", ""),
            ("a_full_fill_our_own_leg_does_not_know_is_not_flat[unknown-calculated]", ", with a leg never answered"),
            (
                "with_the_trade_file_gone_the_leg_says_whether_the_fill_is_known[False]",
                ", with the trade file gone",
            ),
            (
                "an_aborted_entry_filled_between_the_two_reads_and_still_listed_is_not_flat[there]",
                ", between the two reads",
            ),
        )
    ),
    ef(
        "a_full_fill_our_own_leg_does_not_know_is_not_flat[in-part-new]",
        "a leg that knows a part of a full fill knows it",
        (
            f"if leg is None or not 0 < o.qty <= {BOTH_KNOW}:",
            "if not (leg and leg.filled_qty and o.qty <= o.filled_qty):",
        ),
        file="reconcile/eod.py",
    ),
    # filled between the two reads
    ef(
        "an_absent_entry_filled_between_the_two_reads_is_not_flat[refused]",
        "an absent entry is let go without a second look at the positions",
        NO_SECOND_LOOK,
    ),
    ef(
        "an_absent_entry_is_open_when_the_second_look_at_the_positions_cannot_be_read[_bad_row]",
        "a second look that was not whole lets the entry go",
        ("symbols = {p.symbol for p in held} if read_again else None", "symbols = {p.symbol for p in held}"),
    ),
    ef(
        "whatever_the_second_look_shows_held_is_not_flat",
        "the second look counts only the entry's own contract",
        (
            "            something_open = bool(held) or bool(eod.open_trades(trades, outbox, symbols, working, started))\n",
            "            something_open = bool(eod.open_trades(trades, outbox, symbols, working, started))\n",
        ),
    ),
    ef(
        "the_positions_are_read_twice_only_to_let_an_absent_entry_go[flat-1]",
        "the positions are read twice on every flat night",
        ("if not something_open and any(t.active for t in trades):", "if not something_open:"),
    ),
    ef(
        "the_serving_gateway_s_reads_keep_their_back_off_and_their_limits",
        "the adapter goes on asking as the end-of-day run does",
        ("            self._one_run = False\n\n    def outage_s", "            pass\n\n    def outage_s"),
        file="broker/alpaca.py",
    ),
    ef(
        "open_orders_that_fail_twice_leave_a_refused_entry_open_before_the_fills",
        "the fills are read before the open orders decide",
        ("    orders, working = ", EOD_FILLS_READ + "    orders, working = "),
    ),
]


# The guards of the overnight-run tests (F4, F8, the clock sample, F9). Their red tests wait for the fixes and are
# not here: an entry must go green.
XF = "unit/test_exits_under_faults.py"
LA = "unit/test_loss_latch_unarmed.py"
CK = "unit/test_clock_sample.py"
FS = "unit/test_flatten_stop_between_tries.py"
CKS = "unit/test_clock_sample_span.py"
# the clock fix: the stamp is compared with the moment nearest to it between the host's two times (`_host_time_at`)
_SAMPLE = "self.skew.observe(clock.timestamp, _host_time_at(clock.timestamp, asked, answered))"
_NEAREST = "        return min(max(stamp, asked), answered)  # `answered` whenever it is before `asked`\n"
LD = "unit/test_loss_latch_day_arming.py"
XU = "unit/test_exit_saves_unwritten.py"
# the F4 fix (`OMS.save`): a trade file the disk refuses is kept in memory, paged, and written again later
_RAISES = "            if strict:\n                raise\n"
_ALWAYS_RAISES = (_RAISES, "            raise\n")
_FIRST_ONLY = (_RAISES, "            if strict or not first:\n                raise\n")
_NOT_PAGED = (
    "            if first:\n                self.page(TRADE_FILE_UNWRITABLE)\n",
    "            if False:\n                self.page(TRADE_FILE_UNWRITABLE)\n",
)
_SELL_NOT_GIVEN_BACK = (
    "                    t.exit_cids.append(leg.cid)\n                    t.exit_sent_at",
    "                    t.exit_sent_at",
)
# the F8 fix: with no arming held, the loss latches are judged by the day's journalled arming (`_day_arming`)
_DAY_ARMING = "            arm = self._day_arming()\n"
_HELD_ONLY = (
    "        if raw is None or not any(t.held > 0 for t in self.oms.active()):\n",
    "        if raw is None:\n",
)
_TODAY_ONLY = (
    "        return rec if rec.issued_at.astimezone(ET).date() == self.ny_date() else None\n",
    "        return rec\n",
)
_FROM_THE_SOURCE = (
    "        raw = self._journal_arm\n        if raw is None or not any(t.held > 0 for t in self.oms.active()):\n",
    "        raw = self._journal_arm and canonical_json(dict(self.arm_source() or {}))\n"
    "        if raw is None or not any(t.held > 0 for t in self.oms.active()):\n",
)


BREAKS += [
    b(
        "F4",
        f"{XF}::test_guard_f4_on_a_healthy_disk_each_scenario_does_what_it_says_and_meets_the_oracle",
        "oms/manager.py",
        "the stop does not go back after an exit's sell timed out",
        (
            '        t.state = "open"\n        self.save(t)\n        self.protect(t, positions, open_orders)\n',
            '        t.state = "open"\n        self.save(t)\n',
        ),
    ),
    b(
        "F4",
        f"{XF}::test_guard_f4_the_fault_is_a_full_disk_s_error_out_of_the_real_save",
        "oms/trades.py",
        "the trade file is not synced, so a full disk is not met",
        ("            fh.flush()\n            os.fsync(fh.fileno())\n", "            fh.flush()\n"),
        (
            "        try:\n            os.fsync(fd)\n        finally:",
            "        try:\n            pass\n        finally:",
        ),
    ),
    b(
        "F8",
        f"{LA}::test_guard_f8_a_day_loss_just_inside_the_limit_trips_nothing",
        "gateway.py",
        "the day limit judged is tighter than the arming's",
        ("per_day=arm.per_day_max_loss_usd,", "per_day=arm.per_day_max_loss_usd - 1,"),
    ),
    b(
        "F8",
        f"{LA}::test_guard_f8_with_no_position_open_a_loss_trips_nothing_once_the_arming_is_lost",
        "gateway.py",
        "unarmed, the journal's arming is judged with no position open",
        _HELD_ONLY,
    ),
    b(
        "F8",
        f"{LA}::test_guard_f8_with_no_arm_record_for_the_day_nothing_is_judged",
        "gateway.py",
        "unarmed, an arming of another day is judged",
        _TODAY_ONLY,
    ),
    b(
        "F8",
        f"{LA}::test_guard_f8_armed_the_day_loss_latches_at_the_journalled_limit_and_not_a_cent_inside",
        "gateway.py",
        "a latch in force does not disarm",
        ("        if active:\n            self._disarm_for_latch(active)", "        if False:\n            pass"),
    ),
    b(
        "F4",
        f"{XF}::test_f4_one_failed_save_never_stops_the_exit_or_leaves_the_lots_bare",
        "oms/manager.py",
        "a trade save the disk refuses is raised into the exit, as before the fix",
        _ALWAYS_RAISES,
    ),
    b(
        "F4",
        f"{XF}::test_f4_one_failed_save_never_stops_the_exit_or_leaves_the_lots_bare",
        "oms/manager.py",
        "the failed save is not paged",
        _NOT_PAGED,
    ),
    b(
        "F4",
        f"{XF}::test_f4_a_disk_full_for_the_whole_exit_never_stops_it_or_leaves_the_lots_bare",
        "oms/manager.py",
        "only the first failed save is passed over; the next one raises",
        _FIRST_ONLY,
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_trade_file_that_cannot_be_written_is_paged_once_and_written_at_the_first_poll_with_room",
        "gateway.py",
        "no poll writes an unsaved trade's file again",
        ("        self.oms.save_again()\n", "        pass\n"),
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_later_episode_is_paged_again",
        "oms/manager.py",
        "a trade whose file was written again is still counted unsaved",
        ("        self._unsaved.discard(t.trade_id)\n", "        pass\n"),
    ),
    b(
        "F4",
        f"{XU}::test_f4_an_error_that_is_not_the_disk_s_is_raised_as_before",
        "oms/manager.py",
        "every error of a save is passed over, not only the disk's",
        (
            "        except OSError:\n            first = not self._unsaved\n",
            "        except Exception:\n            first = not self._unsaved\n",
        ),
    ),
    b(
        "F4",
        f"{XU}::test_f4_no_entry_is_sent_while_its_trade_file_cannot_be_written",
        "oms/manager.py",
        "an entry is sent although its trade file could not be written",
        (
            "        self.trades[t.trade_id] = t\n        self.save(t, strict=True)\n",
            "        self.trades[t.trade_id] = t\n        self.save(t)\n",
        ),
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_slippage_count_that_cannot_be_saved_is_still_a_latch_fault",
        "gateway.py",
        "a slippage count that could not be saved is passed over: no latch fault, no disarm",
        ("            self.oms.save(t, strict=True)\n", "            self.oms.save(t)\n"),
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_trade_kept_only_in_memory_is_managed_from_memory_until_it_is_flat",
        "oms/manager.py",
        "every failed save is paged, not the first of the episode",
        (
            "            if first:\n                self.page(TRADE_FILE_UNWRITABLE)\n",
            "            if True:\n                self.page(TRADE_FILE_UNWRITABLE)\n",
        ),
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_trade_kept_only_in_memory_is_managed_from_memory_until_it_is_flat",
        "oms/manager.py",
        "only the first failed save is passed over; the next one raises",
        _FIRST_ONLY,
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_restart_after_a_sell_that_filled_unsaved_sends_no_second_sell",
        "oms/manager.py",
        "a restart does not give a sell the trade's file does not name back to its trade",
        _SELL_NOT_GIVEN_BACK,
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_restart_with_the_unsaved_sell_filled_meanwhile_sends_no_second_sell",
        "oms/manager.py",
        "a restart does not give a sell the trade's file does not name back to its trade",
        _SELL_NOT_GIVEN_BACK,
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_restart_with_the_unsaved_sell_still_working_keeps_it_the_trade_s_one_sell",
        "oms/manager.py",
        "a restart does not give a sell the trade's file does not name back to its trade",
        _SELL_NOT_GIVEN_BACK,
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_stop_that_went_back_unsaved_is_the_trade_s_one_stop_after_a_restart",
        "oms/manager.py",
        "a restart does not take the stop the trade's file does not name for the trade's stop",
        (
            '                        t.stop_cid, t.stop_broker_id, t.stop_is_leg = leg.cid, leg.broker_id or "", False\n',
            "                        pass\n",
        ),
    ),
    b(
        "F4",
        f"{XU}::test_f4_a_restart_after_a_disk_that_took_neither_the_file_nor_the_journal_sends_no_second_sell",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        ("        if not self.unread:\n            return True\n", "        return True\n"),
    ),
    b(
        "F8",
        f"{LA}::test_f8_a_day_loss_at_the_journalled_limit_latches_after_a_restart_that_lost_the_arming",
        "gateway.py",
        "with no arming held the loss latches are not judged",
        (_DAY_ARMING, "            arm = None\n"),
    ),
    b(
        "F8",
        f"{LD}::test_f8_an_arming_the_owner_withdrew_with_a_position_open_leaves_its_day_limit_judged",
        "gateway.py",
        "with no arming held the loss latches are not judged",
        (_DAY_ARMING, "            arm = None\n"),
    ),
    b(
        "F8",
        f"{LD}::test_f8_an_arming_that_ran_out_with_a_position_open_leaves_its_day_limit_judged",
        "gateway.py",
        "with no arming held the loss latches are not judged",
        (_DAY_ARMING, "            arm = None\n"),
    ),
    b(
        "F8",
        f"{LD}::test_f8_the_limit_judged_is_the_journalled_arming_s_not_a_wider_one_the_source_serves_now",
        "gateway.py",
        "the limits are those of the record the arm source serves now, accepted or not",
        _FROM_THE_SOURCE,
    ),
    b(
        "F8",
        f"{LD}::test_f8_the_limit_judged_is_the_journalled_arming_s_not_a_tighter_one_the_source_serves_now",
        "gateway.py",
        "the limits are those of the record the arm source serves now, accepted or not",
        _FROM_THE_SOURCE,
    ),
    b(
        "F8",
        f"{LD}::test_f8_a_journalled_arming_that_no_longer_reads_gives_no_limit_and_none_is_made_up",
        "gateway.py",
        "a journalled arming that does not read stops the poll instead of giving no limit",
        (
            "        except (ArmingError, ValueError):\n            return None\n        return rec if",
            "        except ArithmeticError:\n            return None\n        return rec if",
        ),
    ),
    b(
        "F8",
        f"{LD}::test_f8_a_position_that_is_no_trade_of_ours_is_not_judged_once_the_arming_is_lost",
        "gateway.py",
        "lots that are no trade of ours are judged by an arming nobody holds",
        (
            "        if raw is None or not any(t.held > 0 for t in self.oms.active()):\n",
            "        if raw is None or not self._holding():\n",
        ),
    ),
    b(
        "F8",
        f"{LD}::test_f8_a_latch_disarm_that_is_journalled_is_not_written_paged_or_reported_again_by_a_restart",
        "gateway.py",
        "with no arming held, the LATCH disarm already recorded for the arming is made again",
        (
            "        if self.arming is None:\n            self._recall_latch_disarm()\n",
            "        if False:\n            self._recall_latch_disarm()\n",
        ),
    ),
    b(
        "F8",
        f"{LD}::test_f8_a_latch_disarm_made_with_no_arming_held_is_not_made_again_by_a_restart",
        "gateway.py",
        "with no arming held, the LATCH disarm already recorded for the arming is made again",
        (
            "        if self.arming is None:\n            self._recall_latch_disarm()\n",
            "        if False:\n            self._recall_latch_disarm()\n",
        ),
    ),
    b(
        "F8",
        f"{LD}::test_f8_a_latch_fault_marked_before_a_restart_is_still_a_fault_after_it",
        "gateway.py",
        "the recorded LATCH disarm is taken back without its fault mark",
        (
            "        self.disarmed[code] = at\n        self.latch_fault = self._saved_latch_fault(raw)\n",
            "        self.disarmed[code] = at\n",
        ),
    ),
    b(
        "CLOCK",
        f"{CK}::test_guard_a_late_clock_answer_that_does_not_disarm_today_does_not_disarm",
        "gateway.py",
        "the stamp is compared with the host's time before the request alone",
        (_SAMPLE, "self.skew.observe(clock.timestamp, asked)"),
    ),
    b(
        "CLOCK",
        f"{CK}::test_guard_a_true_skew_over_two_seconds_disarms_at_a_prompt_read",
        "gateway.py",
        "the first sample over the bound is let go",
        (
            "            except ClockError:\n                self.disarm(DisarmReason.CLOCK_SKEW)",
            "            except ClockError:\n                if getattr(self, '_skew_seen', False):\n"
            "                    self.disarm(DisarmReason.CLOCK_SKEW)\n                self._skew_seen = True",
        ),
    ),
    b(
        "CLOCK",
        f"{CK}::test_guard_a_true_skew_of_two_seconds_or_less_does_not_disarm",
        "gateway.py",
        "the sample is 1.5 s more than the skew",
        (_SAMPLE, _SAMPLE[:-1] + " + dt.timedelta(seconds=1.5))"),
    ),
    b(
        "CLOCK",
        f"{CK}::test_guard_a_late_answer_does_not_hide_a_true_skew_past_the_next_prompt_read",
        "gateway.py",
        "a skew over the bound does not disarm",
        (
            "            except ClockError:\n                self.disarm(DisarmReason.CLOCK_SKEW)",
            "            except ClockError:\n                pass",
        ),
    ),
    b(
        "CLOCK",
        f"{CK}::test_guard_the_skew_bound_is_two_seconds_and_cannot_be_set_wider",
        "gateway.py",
        "the bound is widened after the monitor is made",
        (
            "        self.skew = skew or SkewMonitor()\n",
            "        self.skew = skew or SkewMonitor()\n        self.skew.max_s = 12.0\n",
        ),
    ),
    b(
        "CLOCK",
        f"{CK}::test_a_clock_answer_seconds_late_with_no_true_skew_does_not_disarm_or_write_a_disarm_row",
        "gateway.py",
        "the stamp is compared with the host's time after the answer alone, so the answer's delay counts as skew",
        (_SAMPLE, "self.skew.observe(clock.timestamp, answered)"),
    ),
    b(
        "CLOCK",
        f"{CKS}::test_clock_sample_counts_for_the_least_difference_it_proves",
        "gateway.py",
        "the stamp is compared with the middle of the read, not with the moment nearest to it",
        (_NEAREST, "        return asked + (answered - asked) / 2\n"),
    ),
    b(
        "CLOCK",
        f"{CKS}::test_clock_sample_with_no_span_is_judged_against_the_time_after_the_answer_as_before",
        "gateway.py",
        "a wall clock set back during the read is judged against the time before the request",
        (_NEAREST, "        return max(min(stamp, answered), asked)\n"),
    ),
    b(
        "CLOCK",
        f"{CKS}::test_clock_answer_that_is_late_hides_no_more_of_a_true_skew_than_the_time_it_took",
        "gateway.py",
        "a late answer hides twice the time it took",
        (_NEAREST, "        return min(max(stamp, asked - (answered - asked)), answered)\n"),
    ),
    b(
        "F9",
        f"{FS}::test_guard_f9_a_flatten_sell_that_does_not_fill_is_cancelled_and_the_stop_rests_again_before_the_next_try",
        "oms/manager.py",
        "the stop does not go back between flatten tries",
        (
            '        t.state = "open"\n        self.save(t)\n        self.protect(t, positions, open_orders)\n',
            '        t.state = "open"\n        self.save(t)\n',
        ),
        (
            '            if t.state in ("open", "exiting"):\n                self.protect(t, positions, open_orders)\n'
            "            self._move_remembered",
            '            if t.state in ("open", "exiting") and not t.flatten_attempts:\n'
            "                self.protect(t, positions, open_orders)\n            self._move_remembered",
        ),
    ),
    b(
        "F9",
        f"{FS}::test_guard_f9_the_longest_time_without_a_stop_is_the_sell_s_ten_seconds_plus_the_wait_for_a_poll",
        "oms/manager.py",
        "a sell has 30 s before it is cancelled",
        ("sell_timeout_s: float = 10.0", "sell_timeout_s: float = 30.0"),
    ),
    b(
        "F9",
        f"{FS}::test_guard_f9_while_the_sell_s_cancel_is_unconfirmed_no_stop_is_sent",
        "oms/manager.py",
        "a stop is sent while the sell's cancel is unconfirmed",
        (
            '                        self.note(t, "EXIT_CANCEL_UNCONFIRMED")\n',
            '                        self.note(t, "EXIT_CANCEL_UNCONFIRMED")\n'
            '                        req = stop_request(self._cid(t, "protect"), t.symbol, t.held, t.asset_class,'
            " t.stop_price, t.stop_limit)\n"
            '                        self.s.send("protect", t.trade_id, t.engine, req, entry=False)\n',
        ),
    ),
    b(
        "F9",
        f"{FS}::test_guard_f9_while_the_sell_s_outcome_is_unknown_no_stop_is_sent",
        "oms/manager.py",
        "a stop is sent under a sell that is working or unknown",
        (
            "        if self._working_sell(t) is not None:\n            return\n        if not t.stop_cid and not",
            "        if not t.stop_cid and not",
        ),
    ),
]


# the second round on these fixes: orders found again at the broker (FF-1, FF-6), the stop's level after a restart (FF-5),
# the day's flows and whose lots are judged (FF-2, FF-3), late clock answers (FF-4), and edits a review found unnoticed
GB = "unit/test_orders_given_back.py"
SL = "unit/test_stop_level_after_restart.py"
FR = "unit/test_flows_after_restart.py"
CKR = "unit/test_clock_round_trip.py"
SP = "unit/test_saves_and_arming_pins.py"

BREAKS += [
    b(
        "FF-1",
        f"{GB}::test_ff1_a_sell_the_disk_never_took_that_filled_is_not_sold_again_from_other_lots",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        (
            "        if not self.unread:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_an_unfilled_sell_the_disk_never_took_is_followed_to_its_end_and_the_stop_rests_again",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        (
            "        if not self.unread:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_a_stop_that_went_back_while_the_disk_was_full_is_the_trade_s_one_stop",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        (
            "        if not self.unread:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_after_a_partial_exit_the_disk_never_took_kill_3_sells_the_rest_and_no_more",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        (
            "        if not self.unread:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_an_option_s_lost_sell_is_found_the_same_way",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        (
            "        if not self.unread:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-6",
        f"{GB}::test_ff6_lots_whose_stop_went_back_while_the_disk_was_full_can_still_be_sold_once",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        (
            "        if not self.unread:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_an_exit_asked_before_the_first_poll_finds_the_sell_first",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        ("        if not self.unread:\n            return True\n", "        return True\n"),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_the_time_an_adopted_sell_has_worked_runs_from_when_the_broker_took_it",
        "outbox/store.py",
        "a sell found at the broker counts as sent now",
        (
            "leg.sent_at, leg.ack_unmeasured = o.submitted_at or leg.sent_at, True",
            "leg.sent_at, leg.ack_unmeasured = leg.sent_at, True",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_an_exit_asked_before_the_first_poll_finds_the_sell_first",
        "oms/manager.py",
        "what a found sell filled is not booked before the next sell is sized",
        (
            "            for t in mine.values():\n                self._book_known(t)\n",
            "",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_what_an_adopted_sell_filled_in_part_is_booked_and_only_the_rest_is_sold",
        "oms/manager.py",
        "the broker's order list is never read at a start",
        ("        if not self.unread:\n            return True\n", "        return True\n"),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_a_stop_sent_on_an_earlier_day_is_found_too",
        "oms/manager.py",
        "only today's orders are read",
        (
            "            day = min(dt.date.fromisoformat(t.date) for t in mine.values())\n",
            "            day = self.now().astimezone(ET).date()\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_the_next_sell_never_takes_an_id_the_broker_has",
        "outbox/store.py",
        "the next leg's number is a count of the legs known",
        (
            "        return max((leg_seq(c) for c in used), default=-1) + 1\n",
            "        return len(used)\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_an_order_that_is_not_the_trade_s_own_by_id_contract_and_side_is_never_booked[contract]",
        "outbox/adopt.py",
        "an order for another contract is taken for the trade's",
        (
            "contracts.get(trade_id) == o.symbol and",
            "trade_id in contracts and",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_an_order_that_is_not_the_trade_s_own_by_id_contract_and_side_is_never_booked[side]",
        "outbox/adopt.py",
        "a buy is taken for the trade's sell",
        (
            ' and o.side == ("buy" if kind == "entry" else "sell"):',
            ":",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_while_the_list_cannot_be_read_nothing_is_sold_or_cancelled_and_it_is_asked_again",
        "oms/manager.py",
        "a list that cannot be read is taken for an empty one",
        (
            "            except Exception:  # noqa: BLE001 — not read, or not understood: nothing is known, and it is asked again\n                return False\n",
            "            except Exception:  # noqa: BLE001\n                lost = []\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_what_the_process_before_sent_while_it_still_held_the_lease_is_found_too",
        "oms/manager.py",
        "the list is read before this process may send",
        (
            "        self._list_asked = True\n        self.s.lease.assert_may_reduce()\n",
            "        self._list_asked = True\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_kill_3_set_while_the_lease_is_awaited_goes_on_as_in_any_restart",
        "oms/manager.py",
        "the ladder stands still until the list is read",
        (
            "if self._list_unread(t) and (self._may_send() or self._working_sell(t) is not None):",
            "if self._list_unread(t):",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_while_the_list_cannot_be_read_a_resting_stop_stays_as_it_is",
        "oms/manager.py",
        "nothing is held while the list has not been read",
        (
            "        return t.trade_id in self.unread\n",
            "        return False\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_while_the_list_cannot_be_read_a_known_sell_is_neither_cancelled_nor_doubled",
        "kill/controller.py",
        "kill 2 cancels an exit while no stop may go back for it",
        (
            '            if leg.kind == "exit" and leg.intent_id in self.oms.unread:\n                continue',
            "            if False:\n                continue",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_a_trade_opened_by_this_process_is_not_held_for_the_list",
        "oms/manager.py",
        "every open trade is held, not only the ones of the process before",
        (
            "        return t.trade_id in self.unread\n",
            "        return bool(self.unread)\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_a_healthy_restart_reads_the_list_once_and_sends_nothing",
        "oms/manager.py",
        "the list is read again at every poll",
        (
            "        self.unread = set()\n        return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_a_start_with_no_trade_open_reads_no_list",
        "oms/manager.py",
        "the list is read with no trade open",
        (
            "        if not self.unread:\n            return True\n        self._list_asked",
            "        if not self.unread:\n            self.s.b.orders_since(self.now())\n            return True\n        self._list_asked",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_what_was_found_is_in_the_journal_for_the_process_after",
        "outbox/store.py",
        "an order found at the broker is not journalled",
        (
            "        leg = self.sent(kind, intent_id, engine, req, must_journal=False)\n",
            "        leg = self.legs[o.client_order_id] = Leg(o.client_order_id, intent_id, engine, kind, req, self.now())\n"
            "        leg.state = step(leg.state, S.SENT)\n",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_an_order_found_while_the_journal_still_takes_nothing_is_the_trade_s_all_the_same",
        "outbox/store.py",
        "an order found is dropped when the journal cannot take it",
        (
            "leg = self.sent(kind, intent_id, engine, req, must_journal=False)\n        leg.sent_at",
            "leg = self.sent(kind, intent_id, engine, req)\n        leg.sent_at",
        ),
    ),
    b(
        "FF-1",
        f"{GB}::test_ff1_a_failed_lookup_that_pauses_the_order_list_holds_the_exits_until_the_list_answers",
        "oms/manager.py",
        "a list that cannot be read is taken for an empty one",
        (
            "            except Exception:  # noqa: BLE001 — not read, or not understood: nothing is known, and it is asked again\n                return False\n",
            "            except Exception:  # noqa: BLE001\n                lost = []\n",
        ),
    ),
    b(
        "FF-5",
        f"{SL}::test_ff5_a_move_under_the_raised_stop_is_refused_after_a_restart_from_an_older_file",
        "oms/manager.py",
        "the stop's level is the older file's",
        (
            "            self._raised(t)\n",
            "",
        ),
    ),
    b(
        "FF-5",
        f"{SL}::test_ff5_an_exit_that_does_not_fill_puts_the_stop_back_at_the_raised_level",
        "oms/manager.py",
        "the stop's level is the older file's",
        (
            "            self._raised(t)\n",
            "",
        ),
    ),
    b(
        "FF-5",
        f"{SL}::test_ff5_a_refused_raise_is_not_the_level_when_the_old_stop_could_not_go_back_either",
        "oms/manager.py",
        "a refused stop counts for the level",
        (
            'x.kind == "protect" and x.state not in (S.REFUSED, S.REJECTED)',
            'x.kind == "protect"',
        ),
    ),
    b(
        "FF-5",
        f"{SL}::test_ff5_the_newest_stop_says_the_level_and_not_the_highest_one",
        "oms/manager.py",
        "the level is the highest stop ever sent",
        (
            "newest = max(sent, key=lambda x: leg_seq(x.cid), default=None)",
            "newest = max(sent, key=lambda x: x.request.stop_price or 0, default=None)",
        ),
    ),
    b(
        "FF-5",
        f"{SL}::test_ff5_a_level_between_two_ticks_stays_as_it_was_asked",
        "oms/manager.py",
        "the order's tick replaces the level that was asked",
        (
            'if level is None or level <= to_tick(t.stop_price, t.asset_class, "up"):',
            "if level is None or level <= t.stop_price:",
        ),
    ),
    b(
        "FF-5",
        f"{SL}::test_ff5_a_remembered_raise_that_was_made_is_not_still_waiting_after_the_restart",
        "oms/manager.py",
        "a remembered raise that was made waits on",
        (
            "        if t.stop_deferred is not None and to_tick(",
            "        if False and to_tick(",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_a_withdrawal_is_not_a_loss_after_a_restart",
        "gateway.py",
        "the day's flows are not read again after a restart",
        (
            "        if self._flows_day == day:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_a_deposit_hides_no_loss_after_a_restart",
        "gateway.py",
        "the day's flows are not read again after a restart",
        (
            "        if self._flows_day == day:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_a_restart_reads_the_flows_once",
        "gateway.py",
        "the day's flows are not read again after a restart",
        (
            "        if self._flows_day == day:\n            return True\n",
            "        return True\n",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_an_arming_restored_with_nothing_held_has_the_flows_too",
        "gateway.py",
        "a restored arming is judged without the day's flows",
        (
            "            if not self._flows_known():  # FF-2",
            "            if False:  # FF-2",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_a_deposit_hides_no_loss_after_a_restart[gone]",
        "gateway.py",
        "the journalled arming is judged without the day's flows",
        (
            "            if arm is None or not self._flows_known():",
            "            if arm is None:",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_while_the_flows_cannot_be_read_nothing_is_judged_the_state_says_so_and_they_are_asked_again",
        "gateway.py",
        "flows that cannot be read count as none",
        (
            '        self._condition("CASH_FLOWS_UNREADABLE")\n        return False\n',
            '        self._condition("CASH_FLOWS_UNREADABLE")\n        return True\n',
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_while_the_flows_cannot_be_read_nothing_is_judged_the_state_says_so_and_they_are_asked_again",
        "gateway.py",
        "the state does not say that no limit is judged",
        (
            '*(("CASH_FLOWS_UNREADABLE",) if self._flows_unread else ()),',
            "*(),",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_an_arming_waits_for_the_flows_and_is_then_restored",
        "gateway.py",
        "flows that could not be read are never asked for again",
        (
            "            self._flows_unread = False\n            self._read_arm(account)\n",
            "            self._read_arm(account)\n",
        ),
    ),
    b(
        "FF-2",
        f"{FR}::test_ff2_flows_read_on_one_day_are_not_the_next_day_s",
        "gateway.py",
        "flows read on an earlier day count for this one",
        (
            "        if self._flows_day == day:\n",
            "        if self._flows_day is not None:\n",
        ),
        (
            "            self.cash_flows, self._flows_day = self.b.cash_flows(day), day\n        except Exception:  # noqa: BLE001 — unreadable: no adjustment",
            "            if self._flows_day is None:\n                self.cash_flows, self._flows_day = self.b.cash_flows(day), day\n        except Exception:  # noqa: BLE001 — unreadable: no adjustment",
        ),
    ),
    b(
        "FF-3",
        f"{FR}::test_ff3_lots_that_are_no_trade_of_ours_are_not_judged_by_an_arming_that_is_not_held",
        "gateway.py",
        "lots that are no trade of ours are judged by an arming nobody holds",
        (
            "        if raw is None or not any(t.held > 0 for t in self.oms.active()):\n",
            "        if raw is None or not self._holding():\n",
        ),
    ),
    b(
        "FF-3",
        f"{FR}::test_ff3_a_trade_of_ours_held_past_the_arming_s_end_is_judged_on",
        "gateway.py",
        "the journalled arming is judged only until its own end",
        (
            "        return rec if rec.issued_at.astimezone(ET).date() == self.ny_date() else None\n",
            "        return rec if self.now() < rec.expires_at else None\n",
        ),
    ),
    b(
        "FF-4",
        f"{CKR}::test_ff4_a_true_skew_behind_late_answers_takes_no_entry_once_the_last_proof_is_old",
        "gateway.py",
        "every answer of the broker clock is a good reading, however late",
        (
            "            if clock is not None and _skew_within(clock.timestamp, asked, answered, took, self.skew.max_s):\n",
            "            if clock is not None:\n",
        ),
    ),
    b(
        "FF-4",
        f"{CKR}::test_ff4_a_new_process_that_only_ever_had_late_answers_takes_no_entry_at_all",
        "gateway.py",
        "every answer of the broker clock is a good reading, however late",
        (
            "            if clock is not None and _skew_within(clock.timestamp, asked, answered, took, self.skew.max_s):\n",
            "            if clock is not None:\n",
        ),
    ),
    b(
        "FF-4",
        f"{CKR}::test_ff4_a_late_answer_does_not_count_a_failed_read_as_mended",
        "gateway.py",
        "every answer of the broker clock is a good reading, however late",
        (
            "            if clock is not None and _skew_within(clock.timestamp, asked, answered, took, self.skew.max_s):\n",
            "            if clock is not None:\n",
        ),
    ),
    b(
        "FF-4",
        f"{CKR}::test_ff4_one_late_answer_between_agreeing_clocks_neither_disarms_nor_holds_an_entry",
        "gateway.py",
        "one late answer counts as a failed read",
        (
            "            if clock is not None and _skew_within(clock.timestamp, asked, answered, took, self.skew.max_s):\n",
            "            self._clock_failed = True\n            if clock is not None and _skew_within(clock.timestamp, asked, answered, took, self.skew.max_s):\n",
        ),
    ),
    b(
        "FF-4",
        f"{CKR}::test_ff4_a_prompt_answer_at_the_bound_is_a_fresh_reading",
        "gateway.py",
        "a reading at the bound is not a good one",
        (
            "abs((host - stamp).total_seconds()) <= max_s for host",
            "abs((host - stamp).total_seconds()) < max_s for host",
        ),
    ),
    b(
        "FF-4",
        f"{CKR}::test_ff4_a_host_clock_stepped_during_a_read_is_not_taken_for_a_good_reading",
        "gateway.py",
        "only the end of the read nearer the stamp counts",
        (
            "        return all(\n            abs((host - stamp)",
            "        return any(\n            abs((host - stamp)",
        ),
    ),
    b(
        "FF-4",
        f"{CKR}::test_ff4_a_late_answer_whose_time_a_clock_set_back_hides_is_not_a_good_reading",
        "gateway.py",
        "the time an answer took is told by the wall clock alone",
        (
            "for host in (asked, answered, asked + took, answered - took)",
            "for host in (asked, answered)",
        ),
    ),
    b(
        "FF-7",
        f"{SP}::test_ff7_both_files_are_written_again_by_one_poll_with_room",
        "oms/manager.py",
        "only the first unsaved trade is written again",
        (
            "        for tid in sorted(self._unsaved):\n",
            "        for tid in sorted(self._unsaved)[:1]:\n",
        ),
    ),
    b(
        "FF-7",
        f"{SP}::test_ff7_one_trade_saved_does_not_forget_the_other",
        "oms/manager.py",
        "one trade saved forgets every other unsaved one",
        (
            "            return\n        self._unsaved.discard(t.trade_id)\n",
            "            return\n        self._unsaved.clear()\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_two_trades_unsaved_in_one_episode_are_one_page_under_its_own_name",
        "oms/manager.py",
        "the page's name is another",
        (
            'TRADE_FILE_UNWRITABLE = "TRADE_FILE_UNWRITABLE"',
            'TRADE_FILE_UNWRITABLE = "TRADE_FILE_UNSAVED"',
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_two_trades_unsaved_in_one_episode_are_one_page_under_its_own_name",
        "oms/manager.py",
        "each trade of the episode is paged",
        (
            "            first = not self._unsaved\n",
            "            first = t.trade_id not in self._unsaved\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_a_value_error_of_a_save_is_raised_and_not_taken_for_a_full_disk",
        "oms/manager.py",
        "a trade that cannot be written as JSON is taken for a full disk",
        (
            "            self.store.save(t)\n        except OSError:\n",
            "            self.store.save(t)\n        except (OSError, ValueError):\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_a_latch_disarm_only_one_of_its_two_records_has_is_not_made_again_by_a_restart",
        "gateway.py",
        "the recorded LATCH disarm is read from the file only",
        (
            "        at = {**self._journal_disarms, **self._saved_disarms(raw)}.get(code)\n",
            "        at = self._saved_disarms(raw).get(code)\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_a_latch_disarm_only_one_of_its_two_records_has_is_not_made_again_by_a_restart",
        "gateway.py",
        "the recorded LATCH disarm is read from the journal only",
        (
            "        at = {**self._journal_disarms, **self._saved_disarms(raw)}.get(code)\n",
            "        at = self._journal_disarms.get(code)\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_the_time_of_a_latch_disarm_is_the_file_s_when_both_have_one_as_a_restore_reads_it",
        "gateway.py",
        "the journal's time of the LATCH disarm goes before the file's",
        (
            "        at = {**self._journal_disarms, **self._saved_disarms(raw)}.get(code)\n",
            "        at = {**self._saved_disarms(raw), **self._journal_disarms}.get(code)\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_an_arming_stamped_in_another_zone_is_of_its_new_york_day",
        "gateway.py",
        "the arming's day is read in the zone it was stamped in",
        (
            "        return rec if rec.issued_at.astimezone(ET).date() == self.ny_date() else None\n",
            "        return rec if rec.issued_at.date() == self.ny_date() else None\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_the_evening_is_still_the_arming_s_day_when_the_utc_day_is_over",
        "gateway.py",
        "today is the UTC day",
        (
            "        return rec if rec.issued_at.astimezone(ET).date() == self.ny_date() else None\n",
            "        return rec if rec.issued_at.astimezone(ET).date() == self.now().astimezone(dt.UTC).date() else None\n",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_an_arming_held_but_disarmed_is_still_the_one_judged",
        "gateway.py",
        "a disarmed arming counts as none held",
        (
            "        arm = self.arming\n        if arm is None:\n            arm = self._day_arming()",
            "        arm = self.arming if self.armed() else None\n        if arm is None:\n            arm = self._day_arming()",
        ),
    ),
    b(
        "FF-9",
        f"{SP}::test_ff9_a_trade_of_ours_is_judged_when_the_view_does_not_show_its_lots",
        "gateway.py",
        "only the broker's positions say that something is held",
        (
            "        if raw is None or not any(t.held > 0 for t in self.oms.active()):\n",
            "        if raw is None or not any(p.qty != 0 for p in self.positions.values()):\n",
        ),
    ),
]


# The standing stops (risk/standing.py; F6 engine_silent, exit_not_flat, sell_refused, held_past_close, blind_exits)
# and the first-fill closers (F7; protect/first_stop.py). An edit to gateway.py's or the manager's own lines is used
# only where the guard is theirs. Two guards of unit/test_blind_exits.py have no entry, because no one edit turns them
# red: an intent posted twice is stopped twice over (the gateway answers `duplicate`, and the tie to its trade is
# already there), and an exit with no trade never reaches the count (`NO_TRADE` is answered before it).
SE = "unit/test_silent_engine.py"
ENF = "unit/test_exit_not_flat.py"
SRD = "unit/test_sell_refusals_disarm.py"
HPC = "unit/test_held_past_close.py"
BLX = "unit/test_blind_exits.py"
CP = "unit/test_closers_proven.py"
STK = "unit/test_standing_stops_kept.py"
ST = "risk/standing.py"
_NOT_PAGED = ('        gw._page_once(f"LATCH_{kind.upper()}")\n', "")
_NOT_CLOSED = (
    '            gw.oms.flatten_isolated(t, "ENGINE_SILENT", gw.positions, gw.open_orders)\n',
    "            pass\n",
)
_FROM_THE_START = ("mono - self._started if age is None else age", "mono - self._started")
_ANY_ENGINE = ("for t in gw.oms.active(e) if t.held > 0]", "for t in gw.oms.active() if t.held > 0]")
_WALL_CLOCK = (
    ("        self._started = gw.hb.monotonic()", "        self._started = gw.now().timestamp()"),
    ("self._session_since = gw.hb.monotonic()\n", "self._session_since = gw.now().timestamp()\n"),
    ("mono, age = gw.hb.monotonic(), gw.hb.age_s(engine)\n", "mono, age = gw.now().timestamp(), None\n"),
)
_NINE_MINUTES = ("engine_silent_s: float = 600.0", "engine_silent_s: float = 540.0")
_RULE_SELLS = (
    "            self._all_found([t for t in self.gw.oms.active() if t.held > 0 and self._not_flat(t)], EXIT_NOT_FLAT)\n",
    "            self._all_found([t for t in self.gw.oms.active() if t.held > 0 and self._not_flat(t)], EXIT_NOT_FLAT)\n"
    "            for t in self.gw.oms.active():\n"
    "                if t.held > 0 and self._not_flat(t):\n"
    '                    self.gw.oms.flatten_isolated(t, "EXIT_NOT_FLAT", self.gw.positions, self.gw.open_orders)\n',
)
_ATTEMPTS = ("if x is not t and x.engine == t.engine\n", "if x.engine == t.engine\n")
_NO_BLIND_TRIP = ("            self._found(t, BLIND_EXITS)\n", "            pass\n")

BREAKS += [
    # ---- F6: engine_silent -----------------------------------------------------------------------------------
    b(
        "F6",
        f"{SE}::test_f6_an_engine_silent_for_ten_minutes_with_its_trade_open_has_that_trade_flattened",
        ST,
        "a silent engine's trades are not closed",
        _NOT_CLOSED,
    ),
    b(
        "F6",
        f"{SE}::test_f6_the_silent_close_is_one_collared_limit_sell_at_a_time_never_a_market_order",
        ST,
        "a silent engine's trades are not closed",
        _NOT_CLOSED,
    ),
    b(
        "F6",
        f"{SE}::test_f6_a_silent_engine_with_a_trade_open_trips_the_standing_latch_and_is_disarmed_for_it",
        ST,
        "silence closes the trades and trips no latch",
        ("            self._all_found(held, ENGINE_SILENT)\n", "            pass\n"),
    ),
    b(
        "F6",
        f"{SE}::test_f6_a_silent_engine_with_a_trade_open_is_paged_once_at_the_priority_that_wakes",
        ST,
        "a standing stop that trips is not paged",
        _NOT_PAGED,
    ),
    b(
        "F6",
        f"{SE}::test_f6_after_a_restart_the_ten_minutes_run_from_the_gateways_own_start",
        ST,
        "an engine that has not beaten since the start is never silent",
        ("mono - self._started if age is None else age", "0.0 if age is None else age"),
    ),
    b(
        "F6",
        f"{SE}::test_f6_after_a_restart_the_ten_minutes_run_from_the_gateways_own_start",
        ST,
        "the arming is restored though the engine with a trade has not been heard",
        ("        return any(gw.hb.age_s(e) is None and any(", "        return any(False and any("),
    ),
    b(
        "F6",
        f"{SE}::test_f6_a_heartbeat_after_a_restart_is_what_the_ten_minutes_run_from",
        ST,
        "silence is timed from the gateway's start, whatever the engine sent since",
        _FROM_THE_START,
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_nine_minutes_of_silence_does_nothing_more_than_today",
        "risk/limits.py",
        "nine minutes of silence are enough",
        _NINE_MINUTES,
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_a_silent_engine_with_no_trade_open_is_not_flattened_or_disarmed",
        ST,
        "a silent engine with nothing held trips the latch",
        (
            "        fault: Exception | None = None\n        held = [",
            "        fault: Exception | None = None\n        if any(self._silent(e) for e in gw.engines):\n"
            "            self._trip(ENGINE_SILENT)\n        held = [",
        ),
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_another_engines_trades_are_untouched",
        ST,
        "one engine's silence closes every engine's trades",
        _ANY_ENGINE,
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_a_delivery_which_is_no_engines_trade_is_never_sold_for_silence",
        ST,
        "the gateway's own trades are judged like an engine's, and it sends no heartbeat",
        (
            "        held = [t for e in gw.engines if",
            '        held = [t for e in [*gw.engines, "execution"] if',
        ),
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_outside_the_session_nothing_is_sent",
        ST,
        "silence counts outside the session",
        (
            "        if not gw._in_session():\n            self._session_since = None\n            return\n        if self._session_since is None:",
            "        if self._session_since is None:",
        ),
        (
            "        if self._session_since is None or not gw._in_session():\n",
            "        if self._session_since is None:\n",
        ),
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_a_heartbeat_that_returns_before_ten_minutes_cancels_the_count",
        ST,
        "silence is timed from the gateway's start, whatever the engine sent since",
        _FROM_THE_START,
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_a_wall_clock_that_jumps_an_hour_is_not_an_hour_of_silence",
        ST,
        "silence is timed on the gateway's wall clock",
        *_WALL_CLOCK,
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_a_wall_clock_jump_right_after_a_restart_is_not_silence_since_the_start",
        ST,
        "silence since the start is timed on the gateway's wall clock",
        ("        self._started = gw.hb.monotonic()", "        self._started = gw.now().timestamp()"),
        (
            "silent = min(mono - self._started if age is None else age, mono - self._session_since)",
            "silent = gw.now().timestamp() - self._started if age is None else age",
        ),
    ),
    b(
        "F6",
        f"{SE}::test_guard_f6_after_a_restart_nine_minutes_from_the_start_do_nothing",
        "risk/limits.py",
        "eight minutes of silence are enough",
        ("engine_silent_s: float = 600.0", "engine_silent_s: float = 480.0"),
    ),
    # ---- exit_not_flat ---------------------------------------------------------------------------------------
    b(
        "ENF",
        f"{ENF}::test_an_exit_first_asked_five_minutes_ago_with_its_trade_not_flat_trips_the_standing_latch",
        ST,
        "an exit not flat after five minutes trips nothing",
        (
            "            self._all_found([t for t in self.gw.oms.active() if t.held > 0 and self._not_flat(t)], EXIT_NOT_FLAT)\n",
            "            pass\n",
        ),
    ),
    b(
        "ENF",
        f"{ENF}::test_an_exit_not_flat_after_five_minutes_is_paged_once_at_the_priority_that_wakes",
        ST,
        "a standing stop that trips is not paged",
        _NOT_PAGED,
    ),
    b(
        "ENF",
        f"{ENF}::test_the_five_minutes_run_from_the_first_ask_not_from_the_latest",
        ST,
        "a later ask starts the five minutes again",
        ('        if not t.exit_asked_at and (kind == "flatten"', '        if (kind == "flatten"'),
    ),
    b(
        "ENF",
        f"{ENF}::test_a_flatten_first_asked_five_minutes_ago_with_its_trade_not_flat_trips_the_standing_latch_too",
        ST,
        "a flatten starts no five minutes",
        ('(kind == "flatten" or int(', '(kind != "flatten" and int('),
    ),
    b(
        "ENF",
        f"{ENF}::test_the_rule_sends_nothing_new_and_leaves_the_trade_under_its_stop",
        ST,
        "the rule closes the trade itself",
        _RULE_SELLS,
    ),
    b(
        "ENF",
        f"{ENF}::test_guard_a_trade_flat_at_four_minutes_fifty_nine_disarms_nothing",
        "risk/limits.py",
        "four minutes are enough",
        ("exit_not_flat_s: float = 300.0", "exit_not_flat_s: float = 240.0"),
    ),
    b(
        "ENF",
        f"{ENF}::test_guard_a_trade_closed_by_its_stop_inside_five_minutes_disarms_nothing",
        ST,
        "a trade already flat is judged",
        (
            "for t in self.gw.oms.active() if t.held > 0 and self._not_flat(t)]",
            "for t in self.gw.oms.trades.values() if self._not_flat(t)]",
        ),
    ),
    b(
        "ENF",
        f"{ENF}::test_guard_a_trade_with_no_exit_asked_is_never_disarmed_for_staying_open",
        ST,
        "a trade with no exit asked is judged from its opening",
        (
            "        return bool(t.exit_asked_at) and ",
            "        return not t.exit_asked_at or ",
        ),
    ),
    b(
        "ENF",
        f"{ENF}::test_guard_five_minutes_after_an_unfilled_exit_the_gateway_has_sent_nothing_and_the_stop_rests",
        ST,
        "the rule closes the trade itself",
        _RULE_SELLS,
    ),
    # ---- sell_refused ----------------------------------------------------------------------------------------
    b(
        "SRD",
        f"{SRD}::test_three_broker_refusals_of_a_sell_trip_the_standing_latch_and_disarm",
        ST,
        "a blocked trade trips nothing",
        (
            "        gw = self.gw\n        day = gw.ny_date()\n        if kind in",
            "        gw = self.gw\n        if kind == SELL_REFUSED:\n            return\n        day = gw.ny_date()\n        if kind in",
        ),
    ),
    b(
        "SRD",
        f"{SRD}::test_three_refusals_of_the_gateways_own_flatten_sells_trip_it_too",
        ST,
        "the sell refusals are not checked at a poll",
        ("        self._checked(SELL_REFUSED, self._sells_refused)\n", ""),
        ("for kind in [k for k, stood in t.latched.items() if not stood]:", "for kind in list[str]():"),
    ),
    b(
        "SRD",
        f"{SRD}::test_guard_the_third_refusal_blocks_the_trade_and_pages_once_at_the_priority_that_wakes",
        "oms/manager.py",
        "the block comes at the fourth refusal",
        ("MAX_SELL_REFUSALS = 3", "MAX_SELL_REFUSALS = 4"),
    ),
    b(
        "SRD",
        f"{SRD}::test_guard_after_every_refusal_the_stop_is_put_back",
        "oms/manager.py",
        "a refused sell leaves the trade with no stop",
        (
            '                self._tpage(t, "SELL_REFUSED_REPEATEDLY")\n            t.state = "open"\n'
            "            self.protect(t, positions, open_orders)\n",
            '                self._tpage(t, "SELL_REFUSED_REPEATEDLY")\n            t.state = "open"\n',
        ),
    ),
    b(
        "SRD",
        f"{SRD}::test_guard_a_blocked_trade_sends_no_ordinary_exit",
        "oms/manager.py",
        "a blocked trade's exit is sent as a flatten's is",
        (
            '                kind != "flatten"\n                or not self.in_session()',
            "                not self.in_session()",
        ),
    ),
    b(
        "SRD",
        f"{SRD}::test_guard_a_blocked_trades_flatten_tries_one_collared_limit_each_30_s_in_session_never_a_market_order",
        "oms/manager.py",
        "a blocked trade's flatten tries every 10 s",
        ("BLOCKED_SELL_EVERY = dt.timedelta(seconds=30)", "BLOCKED_SELL_EVERY = dt.timedelta(seconds=10)"),
    ),
    b(
        "SRD",
        f"{SRD}::test_guard_a_blocked_trades_flatten_sends_nothing_after_the_close",
        "oms/manager.py",
        "a blocked trade's flatten sells outside the session",
        (
            '                kind != "flatten"\n                or not self.in_session()',
            '                kind != "flatten"',
        ),
    ),
    # ---- held_past_close -------------------------------------------------------------------------------------
    b(
        "HPC",
        f"{HPC}::test_a_position_held_past_the_session_close_trips_the_standing_latch_and_disarms",
        ST,
        "a position held past the close trips nothing",
        ("        self._all_found(held, HELD_PAST_CLOSE)\n", "        pass\n"),
    ),
    b(
        "HPC",
        f"{HPC}::test_a_position_held_past_the_close_trips_the_latch_also_when_nothing_was_armed",
        ST,
        "only an armed gateway is judged",
        (
            "        self._all_found(held, HELD_PAST_CLOSE)\n",
            "        if self.gw.arming is not None:\n            self._all_found(held, HELD_PAST_CLOSE)\n",
        ),
    ),
    b(
        "HPC",
        f"{HPC}::test_a_position_found_held_the_morning_after_a_close_nobody_watched_trips_the_latch_too",
        ST,
        "a trade of an earlier day is judged only by today's close",
        (
            "return t.date < self.gw.ny_date().isoformat() or (close is not None and self.gw.now() >= close)",
            "return close is not None and self.gw.now() >= close",
        ),
    ),
    b(
        "HPC",
        f"{HPC}::test_guard_flat_at_the_close_disarms_nothing",
        ST,
        "a trade flat by the close is judged",
        (
            "held = [t for t in self.gw.oms.active() if t.held > 0 and self._past_close(t) and at_the_broker(t)]",
            "held = [t for t in self.gw.oms.trades.values() if self._past_close(t) and at_the_broker(t)]",
        ),
        (
            "            return pos is not None and pos.qty > 0\n",
            "            return True\n",
        ),
    ),
    b(
        "HPC",
        f"{HPC}::test_guard_a_trade_closed_in_the_last_seconds_before_the_close_disarms_nothing",
        ST,
        "the last minute before the close counts as past it",
        (
            "self.gw.now() >= close)\n",
            "self.gw.now() >= close - dt.timedelta(minutes=1))\n",
        ),
    ),
    b(
        "HPC",
        f"{HPC}::test_guard_no_trade_at_the_close_disarms_nothing",
        ST,
        "the close itself trips the latch, with nothing held",
        (
            "        self._all_found(held, HELD_PAST_CLOSE)\n",
            "        self._all_found(held, HELD_PAST_CLOSE)\n"
            "        if (close := self.gw._close_at()) is not None and self.gw.now() >= close:\n"
            "            self._trip(HELD_PAST_CLOSE)\n",
        ),
    ),
    # ---- blind_exits -----------------------------------------------------------------------------------------
    b(
        "BLX",
        f"{BLX}::test_the_first_blind_exit_of_a_second_trade_that_day_trips_the_standing_latch_and_disarms",
        ST,
        "a second trade's blind exit trips nothing",
        _NO_BLIND_TRIP,
    ),
    b(
        "BLX",
        f"{BLX}::test_the_latch_is_paged_once_at_the_priority_that_wakes",
        ST,
        "a standing stop that trips is not paged",
        _NOT_PAGED,
    ),
    b(
        "BLX",
        f"{BLX}::test_a_restart_between_the_first_trades_blind_exit_and_the_seconds_does_not_lose_the_count",
        "gateway.py",
        "a restart does not read the day's intents back from the journal",
        ('                self.intents[r["intent_id"]] = body\n', "                pass\n"),
    ),
    b(
        "BLX",
        f"{BLX}::test_three_blind_attempts_on_one_trade_and_then_the_first_on_a_second_trade_trip_it",
        ST,
        "a second trade's blind exit trips nothing",
        _NO_BLIND_TRIP,
    ),
    b(
        "BLX",
        f"{BLX}::test_a_later_attempt_is_a_blind_exit_of_its_trade_like_the_first",
        ST,
        "only the code EXIT_BLIND itself is a blind exit",
        ('BLIND: Final = re.compile(r"EXIT_BLIND(_R\\d+)?")', 'BLIND: Final = re.compile(r"EXIT_BLIND")'),
    ),
    b(
        "BLX",
        f"{BLX}::test_guard_the_second_trades_blind_exit_itself_goes_out_as_any_other",
        ST,
        "a fault in the stop's own hook stops the engine's exit",
        (
            "            self._found(t, BLIND_EXITS)\n",
            '            self._found(t, BLIND_EXITS)\n            raise KeyError("blind")\n',
        ),
        (
            "        except Exception as e:  # noqa: BLE001 — no exit waits on a stop; told as a latch that could not be kept\n",
            "        except OSError:\n",
        ),
    ),
    b(
        "BLX",
        f"{BLX}::test_guard_one_blind_exit_does_nothing_more_than_today",
        ST,
        "one blind exit trips the latch",
        (
            " and any(\n"
            "            self._blind(x, day) for x in self.gw.oms.trades.values() if x is not t and x.engine == t.engine\n"
            "        ):\n",
            ":\n",
        ),
    ),
    b(
        "BLX",
        f"{BLX}::test_guard_three_blind_attempts_on_one_trade_do_nothing_more_than_one",
        ST,
        "attempts are counted, not trades",
        _ATTEMPTS,
    ),
    b(
        "BLX",
        f"{BLX}::test_guard_blind_exits_of_two_trades_on_different_days_do_not_add_up",
        ST,
        "blind exits of earlier days are counted",
        ("                if parse_intent_id(iid)[1] == day:", "                if parse_intent_id(iid)[1] <= day:"),
    ),
    b(
        "BLX",
        f"{BLX}::test_guard_another_engines_blind_exit_does_not_count",
        ST,
        "another engine's blind exit is counted",
        ("if x is not t and x.engine == t.engine\n", "if x is not t\n"),
    ),
    b(
        "BLX",
        f"{BLX}::test_guard_exits_whose_reason_is_not_blind_are_not_counted",
        ST,
        "every exit counts as a blind one",
        (
            '        if BLIND.fullmatch(str(intent["reason_code"])) and any(',
            "        if any(",
        ),
        (
            '            if doc is None or not BLIND.fullmatch(str(doc.get("reason_code"))):',
            "            if doc is None:",
        ),
    ),
    # ---- F7: the first-fill closers ---------------------------------------------------------------------------
    b(
        "F7",
        f"{CP}::test_guard_f7_after_more_than_three_failed_tries_to_rest_the_stop_the_gateway_closes_the_trade_itself",
        "oms/manager.py",
        "a stop lost again and again is rested again for ever",
        (
            '        if t.rerests > self.cfg.max_rerest:\n            t.protect_given_up = True\n            self.note(t, "PROTECT_GIVEN_UP")',
            '        if False:\n            t.protect_given_up = True\n            self.note(t, "PROTECT_GIVEN_UP")',
        ),
    ),
    b(
        "F7",
        f"{CP}::test_f7_a_trade_closed_because_its_stop_could_not_be_kept_resting_disarms",
        ST,
        "a trade given up trips no latch",
        (
            "        gw = self.gw\n        day = gw.ny_date()\n        if kind in",
            "        gw = self.gw\n        if kind == UNPROTECTED:\n            return\n        day = gw.ny_date()\n        if kind in",
        ),
    ),
    b(
        "F7",
        f"{CP}::test_guard_f7_a_stop_the_broker_refuses_again_and_again_is_closed_and_disarmed",
        "oms/manager.py",
        "a stop the broker keeps refusing is sent thirty times before the trade is closed",
        ("    max_rerest: int = 3\n", "    max_rerest: int = 30\n"),
    ),
    b(
        "F7",
        f"{CP}::test_guard_f7_the_unprotected_latch_trips_at_the_second_fresh_poll_and_disarms",
        "gateway.py",
        "polls with no stop working never trip the latch",
        (
            "            if n >= self.lim.unprotected_polls_latch:\n",
            "            if False:\n",
        ),
    ),
    b(
        "F7",
        f"{CP}::test_guard_f7_a_poll_whose_view_of_the_broker_is_not_fresh_does_not_count_toward_the_latch",
        "gateway.py",
        "a poll whose view was not read counts as one more with no stop",
        (
            "            if fresh:\n                self._count_unprotected()\n",
            "            self._count_unprotected()\n",
        ),
    ),
    b(
        "F7",
        f"{CP}::test_f7_a_trade_given_up_at_a_poll_whose_view_is_not_fresh_latches_and_no_engine_gets_an_entry_before_the_disarm",
        "oms/manager.py",
        "a give-up trips no latch before its sell",
        (
            '        self._tpage(t, "PROTECT_FAILED_CLOSING")\n        self.unprotected(t)\n',
            '        self._tpage(t, "PROTECT_FAILED_CLOSING")\n',
        ),
        (
            "            self.unprotected(t)  # a flatten of it is under way: the latch all the same, before any entry\n",
            "",
        ),
    ),
    b(
        "F7",
        f"{CP}::test_f7_a_trade_given_up_at_a_poll_whose_view_is_not_fresh_latches_and_no_engine_gets_an_entry_before_the_disarm",
        "gateway.py",
        "between the latch and the disarm the latch refuses no entry",
        ('                *self.latches.active(self.ny_date(), intent["engine"]),\n', ""),
    ),
    b(
        "F7",
        f"{CP}::test_guard_f7_a_stop_put_back_at_the_next_poll_never_trips_the_latch",
        ST,
        "a stop lost once and put back counts as given up",
        (
            "            if not (t.protect_given_up or _late(t)):\n",
            "            if not (t.protect_given_up or t.rerests or _late(t)):\n",
        ),
    ),
    b(
        "F7",
        f"{CP}::test_guard_f7_today_a_stop_sent_and_never_acknowledged_counts_as_working_inside_sixty_seconds",
        "risk/limits.py",
        "thirty seconds are enough",
        ("first_stop_s: float = 60.0", "first_stop_s: float = 30.0"),
    ),
    b(
        "F7",
        f"{CP}::test_f7_a_stop_never_acknowledged_within_sixty_seconds_of_the_fill_is_closed_and_disarmed",
        ST,
        "a fill with no stop shown in time is left as it is",
        ("            elif verdict is False:\n", "            elif False:\n"),
    ),
    b(
        "F7",
        f"{CP}::test_f7_a_stop_whose_outcome_stays_unknown_for_sixty_seconds_after_the_fill_is_closed_and_disarmed",
        "protect/first_stop.py",
        "a stop that was sent counts as shown, whatever became of it",
        (
            "        legs = (oms.s.ob.legs.get(c) for c in t.protect_cids)\n",
            "        if t.protect_cids:\n            return True\n        legs = (oms.s.ob.legs.get(c) for c in t.protect_cids)\n",
        ),
    ),
    b(
        "F7",
        f"{CP}::test_f7_the_sixty_seconds_run_from_the_brokers_fill_time_not_from_the_poll_that_saw_the_fill",
        "protect/first_stop.py",
        "any stop the broker shows is in time, however long after the fill it took it",
        ("            if (o.submitted_at - filled).total_seconds() <= limit_s:", "            if True:"),
    ),
    b(
        "F7",
        f"{CP}::test_guard_f7_a_stop_the_broker_took_inside_sixty_seconds_is_in_time_however_late_a_poll_sees_it_resting",
        "protect/first_stop.py",
        "a stop is timed by the poll that first saw it",
        (
            "            if (o.submitted_at - filled).total_seconds() <= limit_s:",
            "            if (now - filled).total_seconds() <= limit_s:",
        ),
    ),
    b(
        "F7",
        f"{CP}::test_guard_f7_a_stock_whose_stop_leg_went_live_with_the_fill_is_in_time_however_late_the_first_poll",
        "protect/first_stop.py",
        "a stock's own stop leg is timed by the poll that first saw it",
        ("    if not t.option and not t.h1_started_at:\n        return True\n", ""),
        (
            "            if (o.submitted_at - filled).total_seconds() <= limit_s:",
            "            if (now - filled).total_seconds() <= limit_s:",
        ),
    ),
    # ---- what the standing stops keep (unit/test_standing_stops_kept.py) ------------------------------------------
    b(
        "STK",
        f"{STK}::test_the_five_minutes_of_an_exit_not_flat_run_on_across_a_restart",
        "oms/trades.py",
        "the first ask is not read back from the trade's file",
        (
            "    d = {k: v for k, v in d.items() if k in known}\n",
            '    d = {k: v for k, v in d.items() if k in known and k != "exit_asked_at"}\n',
        ),
    ),
    b(
        "STK",
        f"{STK}::test_an_exit_meant_to_leave_lots_starts_no_five_minutes_and_the_first_exit_of_the_whole_trade_does",
        ST,
        "an exit of some of the lots starts the five minutes",
        ('int(intent["qty"]) >= (t.held or t.qty)', 'int(intent["qty"]) > 0'),
    ),
    b(
        "STK",
        f"{STK}::test_a_standing_stop_whose_latch_file_cannot_be_written_pages_and_disarms_as_an_unreadable_latch",
        ST,
        "a latch that cannot be written is paged and the gateway stays armed",
        (
            '            self.gw._disarm_for_latch(["latch:unreadable"])\n',
            "            pass\n",
        ),
    ),
    b(
        "STK",
        f"{STK}::test_a_fault_in_the_stops_own_hook_never_keeps_an_engines_exit_from_running",
        ST,
        "only a latch's own fault is kept from the exit",
        (
            "        except Exception as e:  # noqa: BLE001 — no exit waits on a stop; told as a latch that could not be kept\n",
            "        except OSError:\n",
        ),
    ),
    b(
        "STK",
        f"{STK}::test_a_trade_given_up_trips_the_unprotected_latch_once_not_again_after_the_owner_removed_it",
        ST,
        "a trade given up trips the latch again at every poll",
        (
            "if still or (t.date == today and not t.latched.get(UNPROTECTED)):\n",
            "if True:\n",
        ),
    ),
    b(
        "STK",
        f"{STK}::test_a_trade_given_up_and_closed_before_a_restart_does_not_trip_the_unprotected_latch_again",
        ST,
        "a start counts every trade given up before it again",
        ("(t.date == today and not t.latched.get(UNPROTECTED))", "t.trade_id not in self._tried"),
    ),
]

# S-1 to S-4 (the safety review of the standing stops): their faults, a file removed while its condition holds, and what
# they judge
SF = "unit/test_standing_stops_faults.py"
SR = "unit/test_standing_stops_removed.py"
SJ = "unit/test_standing_stops_judged.py"
CT = "unit/test_standing_stops_closer_time.py"
LF = "unit/test_standing_stops_latch_first.py"
ED = "unit/test_standing_stops_edges.py"
RS = "unit/test_standing_stops_restart.py"
_LATCH_FAULTS_ONLY = (
    "        except Exception as e:  # noqa: BLE001 — see the module's text: told, and never in the way of the poll\n",
    "        except (OSError, ValueError, TypeError) as e:\n",
)
_BEFORE_THE_RULES = (
    (
        "                self.standing.poll(fresh=account is not None)\n",
        "                pass\n",
    ),
    (
        "                self._session_rules()\n",
        "                self.standing.poll(fresh=account is not None)\n                self._session_rules()\n",
    ),
)
_REMOVED = (
    f"{SR}::test_s2_a_file_removed_while_its_condition_holds_is_back_at_the_next_poll_and_no_arming_is_taken_first"
)
_BLIND_AGAIN = f"{SR}::test_s2_after_a_removal_the_next_blind_exit_of_the_day_trips_the_latch_at_once"
_BETWEEN = f"{SJ}::test_s4_a_sell_the_budget_turned_away_between_the_brokers_refusals_neither_counts_nor_ends_the_count"

BREAKS += [
    # ---- S-1 -------------------------------------------------------------------------------------------------
    b(
        "S-1",
        f"{SF}::test_s1_a_fault_in_one_check_never_keeps_the_days_flatten_from_going_out",
        ST,
        "only a latch's own fault is kept from the poll",
        _LATCH_FAULTS_ONLY,
    ),
    b(
        "S-1",
        f"{SF}::test_guard_s1_a_fault_in_the_closer_never_keeps_the_days_flatten_from_going_out",
        ST,
        "a fault of the closer is let through, and only a latch's own fault is kept from the poll",
        _LATCH_FAULTS_ONLY,
        ('            code = getattr(e, "code", None)\n', "            raise\n"),
    ),
    b(
        "S-1",
        f"{SF}::test_s1_after_a_restart_a_refused_read_of_the_entry_order_never_keeps_the_flatten_from_going_out",
        ST,
        "only a latch's own fault is kept from the poll",
        _LATCH_FAULTS_ONLY,
    ),
    b(
        "S-1",
        f"{SF}::test_s1_a_fault_in_a_check_never_keeps_the_do_not_exercise_sweep_from_going_out",
        ST,
        "only a latch's own fault is kept from the poll",
        _LATCH_FAULTS_ONLY,
    ),
    b(
        "S-1",
        f"{SF}::test_s1_the_standing_stops_are_checked_after_the_polls_own_rules_and_before_its_disarm",
        "gateway.py",
        "the standing stops are checked before the session-end flatten",
        *_BEFORE_THE_RULES,
    ),
    b(
        "S-1",
        f"{SF}::test_s1_the_other_checks_run_at_the_poll_one_of_them_fails_at",
        ST,
        "only a latch's own fault is kept from the other checks",
        _LATCH_FAULTS_ONLY,
    ),
    b(
        "S-1",
        f"{SF}::test_s1_one_trades_refused_read_never_keeps_another_late_trade_from_its_closer",
        ST,
        "one trade's fault ends the first-fill check for every trade",
        (
            "                if fault is None or isinstance(fault, BrokerError):  # one not the broker's says more: it is told\n"
            "                    fault = e\n",
            "                raise\n",
        ),
    ),
    b(
        "S-1",
        f"{SF}::test_s1_a_check_that_keeps_failing_is_paged_and_logged_once_and_resolved_when_it_ends",
        ST,
        "a failing check is paged at every poll",
        ("            self.gw._condition(FAILED)", "            self.gw.page(FAILED)"),
    ),
    b(
        "S-1",
        f"{SF}::test_s1_a_closer_that_keeps_failing_is_paged_and_logged_once_and_resolved_when_it_ends",
        ST,
        "a closer that fails is not told",
        ('            self._still_failing(f"{CLOSER}:{t.trade_id}", e, paged=code is None)\n', ""),
    ),
    b(
        "S-1",
        f"{SF}::test_s1_a_refused_read_is_told_and_leaves_the_gateway_armed_and_a_fault_of_the_checks_own_disarms",
        ST,
        "a read the broker refused disarms",
        ("        elif not isinstance(e, BrokerError) and gw.arming", "        elif gw.arming"),
    ),
    b(
        "S-1",
        f"{SF}::test_s1_a_refused_read_is_told_and_leaves_the_gateway_armed_and_a_fault_of_the_checks_own_disarms",
        ST,
        "a stop whose check is broken leaves the gateway armed",
        ("        elif not isinstance(e, BrokerError) and gw.arming is not None:", "        elif False:"),
    ),
    # ---- S-2 -------------------------------------------------------------------------------------------------
    b(
        "S-2",
        _REMOVED,
        "gateway.py",
        "an arming is refused for a latch's file only",
        ('        latched = ["LATCHED"] if self.standing.holds() else []', "        latched: list[str] = []"),
    ),
    b(
        "S-2",
        f"{_REMOVED}[unprotected_late]",
        ST,
        "a trade still open trips unprotected once",
        ("            still = t.active and t.held > 0", "            still = False"),
    ),
    b(
        "S-2",
        f"{_REMOVED}[unprotected_bare]",
        ST,
        "the count of polls with no stop working does not refuse an arming",
        ("self._not_stood() or self._bare()\n", "self._not_stood()\n"),
    ),
    b(
        "S-2",
        _BLIND_AGAIN,
        ST,
        "only a trade's first blind exit trips the latch",
        (
            '        if BLIND.fullmatch(str(intent["reason_code"])) and any(',
            '        if BLIND.fullmatch(str(intent["reason_code"])) and not self._blind(t, day) and any(',
        ),
    ),
    b(
        "S-2",
        f"{SR}::test_s2_a_check_that_could_not_judge_does_not_say_the_condition_is_over",
        ST,
        "a check that failed ends the condition it had found",
        ("            if held:\n                self._holding.add(name)\n", ""),
    ),
    b(
        "S-2",
        f"{SR}::test_guard_s2_after_a_removal_the_old_blind_exits_alone_do_not_trip_the_latch_again",
        ST,
        "blind exits count as a condition that holds",
        ("            self._found(t, BLIND_EXITS)\n", "            self._all_found([t], BLIND_EXITS)\n"),
    ),
    b(
        "S-2",
        f"{SR}::test_guard_s2_once_the_condition_is_over_and_the_file_removed_the_next_arming_is_taken",
        ST,
        "a condition once found holds for good",
        ("        self._holding.discard(name)\n", ""),
    ),
    b(
        "S-2",
        f"{SR}::test_guard_s2_a_file_removed_while_the_service_is_down_is_back_at_the_first_poll_and_no_arming_is_taken_first",
        "gateway.py",
        "the standing stops are not checked",
        ("                self.standing.poll(fresh=account is not None)\n", "                pass\n"),
    ),
    # ---- S-3, S-4 --------------------------------------------------------------------------------------------
    b(
        "S-3",
        f"{SJ}::test_s3_the_closer_goes_on_with_a_late_trade_left_exiting",
        ST,
        "the closer passes over a trade left exiting",
        ('        left = t.state == "exiting" and gw.oms._working_sell(t) is None\n', "        left = False\n"),
    ),
    b(
        "S-3",
        f"{SJ}::test_guard_s3_while_a_late_trades_sell_works_the_closer_sends_no_other",
        ST,
        "the closer steps in while a sell of the trade works",
        ('t.state == "exiting" and gw.oms._working_sell(t) is None\n', 't.state == "exiting"\n'),
        ("if t.trade_id in self._gone_on or gw.oms._working_sell(t) is not None:", "if t.trade_id in self._gone_on:"),
    ),
    b(
        "S-4",
        f"{SJ}::test_s4_a_trade_the_poll_itself_closes_at_an_early_close_is_not_held_past_it",
        "gateway.py",
        "the standing stops are checked before the session-end flatten",
        *_BEFORE_THE_RULES,
    ),
    b(
        "S-4",
        f"{SJ}::test_guard_s4_a_trade_the_poll_could_not_close_at_an_early_close_is_held_past_it",
        ST,
        "a position held past the close trips nothing",
        ("        self._all_found(held, HELD_PAST_CLOSE)\n", "        pass\n"),
    ),
    b(
        "S-4",
        f"{SJ}::test_s4_sells_the_gateways_own_budget_turned_away_do_not_trip_sell_refused",
        "oms/manager.py",
        "a sell the local budget turned away counts as the broker's refusal",
        (
            '            if leg.reason != "BROKER_RATE_LIMITED":  # the local budget\'s',
            "            if True:  # the local budget's",
        ),
    ),
    b(
        "S-4",
        f"{_BETWEEN}[False]",
        "oms/manager.py",
        "a sell the local budget turned away ends the count",
        (
            "                t.broker_sell_refusals += 1\n",
            "                t.broker_sell_refusals += 1\n            else:\n                t.broker_sell_refusals = 0\n",
        ),
    ),
    b(
        "S-4",
        f"{_BETWEEN}[True]",
        "oms/trades.py",
        "the broker's refusals are not read back from the trade's file",
        (
            "    d = {k: v for k, v in d.items() if k in known}\n",
            '    d = {k: v for k, v in d.items() if k in known and k != "broker_sell_refusals"}\n',
        ),
    ),
    b(
        "S-4",
        f"{SJ}::test_guard_s4_a_sell_the_broker_takes_ends_the_count",
        "oms/manager.py",
        "a sell the broker takes leaves its refusals counted",
        ("            t.broker_sell_refusals = 0\n", ""),
    ),
    # ---- ST-1 to ST-8 (the second safety review) ---------------------------------------------------------------
    b(
        "ST-1",
        f"{CT}::test_st1_every_trade_gets_its_sell_and_no_lot_is_left_bare[late-1.8-2.5-2]",
        ST,
        "a trade left for want of time is not the first at the next poll",
        ("t.trade_id in waiting and t not in going][:1]", "t.trade_id in waiting and t not in going][:0]"),
    ),
    b(
        "ST-1",
        f"{CT}::test_st1_every_trade_gets_its_sell_and_no_lot_is_left_bare[silent-1.8-2.5-2]",
        ST,
        "a silent engine's trade left for want of time is not the first at the next poll",
        ("t.trade_id in waiting and t not in going][:1]", "t.trade_id in waiting and t not in going][:0]"),
    ),
    b(
        "ST-1",
        f"{CT}::test_st1_a_stop_is_not_cancelled_with_too_little_of_the_poll_left_and_goes_first_at_the_next",
        ST,
        "a stop is cancelled however little of the poll is left",
        (">= CLOSE_CALLS * read + cancel\n", ">= -1e9\n"),
    ),
    b(
        "ST-1",
        f"{CT}::test_st1_once_its_cancel_is_out_a_trade_is_closed_on_at_every_poll",
        ST,
        "a trade whose stop is being cancelled waits its minute out",
        (" >= GIVE_UP_EVERY or self._unfinished(t)\n", " >= GIVE_UP_EVERY\n"),
    ),
    b(
        "ST-1",
        f"{CT}::test_st1_the_minute_between_two_finished_tries_of_a_late_trade_stands",
        ST,
        "a late trade is tried at every poll",
        ("return last is None or self.gw.now() - last >= GIVE_UP_EVERY or self._unfinished(t)\n", "return True\n"),
    ),
    b(
        "ST-2",
        f"{LF}::test_st2_the_latch_stands_before_the_sell_goes_out[given_up]",
        "oms/manager.py",
        "a trade given up is sold before its latch is tripped",
        ("        self.unprotected(t)\n", ""),
    ),
    b(
        "ST-2",
        f"{LF}::test_st2_the_latch_stands_before_the_sell_goes_out[silent]",
        ST,
        "a silent engine's trades are sold before the latch is tripped",
        ("            self._all_found(held, ENGINE_SILENT)\n", "            pass\n"),
    ),
    b(
        "ST-2",
        f"{LF}::test_st2_wherever_the_process_dies_no_trade_is_closed_for_a_fault_with_the_gateway_armed[late-write]",
        ST,
        "a closed trade whose fault never latched is not counted after a start, and its sell went first",
        ("            self.given_up(t)  # before", "            pass  # before"),
        ("        gw.oms.unprotected = self.given_up\n", ""),
        ("for kind in [k for k, stood in t.latched.items() if not stood]:", "for kind in list[str]():"),
        ("if still or (t.date == today and not t.latched.get(UNPROTECTED)):\n", "if still:\n"),
    ),
    b(
        "ST-2",
        f"{LF}::test_st2_a_latch_that_cannot_be_written_never_holds_the_sell_back_and_is_owed_over_a_restart[silent]",
        ST,
        "what a trade's file says never latched is not read after a start",
        ("for kind in [k for k, stood in t.latched.items() if not stood]:", "for kind in list[str]():"),
    ),
    b(
        "ST-2",
        f"{LF}::test_st2_a_latch_that_cannot_be_written_never_holds_the_sell_back_and_is_owed_over_a_restart[late]",
        ST,
        "a latch that cannot be written holds the sell back",
        (
            "            try:\n                self._found(t, UNPROTECTED)\n            except (OSError, ValueError, TypeError):\n                self._unwritable()\n        except Exception:  # noqa: BLE001 — as in `asked`\n",
            "            self._found(t, UNPROTECTED)\n        except RuntimeError:\n",
        ),
    ),
    b(
        "ST-2",
        f"{LF}::test_st2_a_latch_the_owner_cleared_is_not_counted_again_for_a_trade_closed_before_the_restart",
        ST,
        "that the latch stood for the trade is not kept",
        ("        self._mark(t, kind, stood=True)\n", "        self._mark(t, kind, stood=False)\n"),
    ),
    b(
        "ST-3",
        f"{LF}::test_st3_while_an_engine_that_holds_a_trade_is_not_heard_since_the_start_nothing_is_armed[restored]",
        ST,
        "an engine not heard since the start is taken as heard",
        ("return any(gw.hb.age_s(e) is None and", "return any(False and"),
    ),
    b(
        "ST-3",
        f"{LF}::test_st3_while_an_engine_that_holds_a_trade_is_not_heard_since_the_start_nothing_is_armed[restored]",
        ST,
        "the wait for the first heartbeat is paged at once",
        ("UNHEARD_QUIET_S: Final = 120.0", "UNHEARD_QUIET_S: Final = 0.0"),
    ),
    b(
        "ST-3",
        f"{LF}::test_st3_while_an_engine_that_holds_a_trade_is_not_heard_since_the_start_nothing_is_armed[new]",
        ST,
        "the wait for the first heartbeat is never paged",
        ("UNHEARD_QUIET_S: Final = 120.0", "UNHEARD_QUIET_S: Final = 1e9"),
    ),
    b(
        "ST-3",
        f"{LF}::test_st3_a_cleared_latch_and_a_restart_arm_nothing_while_the_engine_is_still_silent",
        ST,
        "a new arming is taken though the engine has not been heard",
        ("return any(gw.hb.age_s(e) is None and", "return any(False and"),
    ),
    b(
        "ST-3",
        f"{LF}::test_guard_st3_meanwhile_exits_stops_and_closers_run",
        "gateway.py",
        "an exit waits for the engine's first heartbeat too",
        (
            "        self.standing.asked(intent, t)  # before the tie",
            '        if self.standing.entry_codes():\n            return Result("refused", ["LATCHED"])\n        self.standing.asked(intent, t)  # before the tie',
        ),
    ),
    b(
        "ST-3",
        f"{LF}::test_guard_st3_an_engine_that_holds_nothing_need_not_be_heard",
        ST,
        "every engine must be heard, whatever it holds",
        (
            "return any(gw.hb.age_s(e) is None and any(t.held > 0 for t in gw.oms.active(e)) for e in gw.engines)",
            'return any(gw.hb.age_s(e) is None for e in ["options_clone"])',
        ),
    ),
    b(
        "ST-4",
        f"{LF}::test_st4_no_entry_is_accepted_between_the_third_refusal_and_the_poll",
        "gateway.py",
        "an entry is refused for a latch's file only",
        ("        off += self.standing.entry_codes()\n", ""),
    ),
    b(
        "ST-4",
        f"{LF}::test_st4_three_refusals_latch_although_the_stop_fills_before_the_poll[True]",
        "oms/manager.py",
        "the third refusal is not kept on the trade",
        ('            t.latched["sell_refused"] = False\n', "            pass\n"),
    ),
    b(
        "ST-6",
        f"{LF}::test_st6_a_latch_that_could_not_be_written_is_owed_and_nothing_is_armed_or_entered_until_it_stands",
        ST,
        "a latch that could not be written is forgotten",
        ("        self._owed[kind] = None\n", ""),
        ("        del self._owed[kind]\n", ""),
        ("for kind in [k for k, stood in t.latched.items() if not stood]:", "for kind in list[str]():"),
        ("any(False in list(t.latched.values()) for t in", "any(False for t in"),
    ),
    b(
        "ST-6",
        f"{LF}::test_st6_the_count_of_polls_with_no_stop_is_owed_too",
        ST,
        "a latch that could not be written is not tried again",
        ("for kind in list(self._owed):", "for kind in list[str]():"),
        ("for kind in [k for k, stood in t.latched.items() if not stood]:", "for kind in list[str]():"),
    ),
    b(
        "ST-7",
        f"{LF}::test_st7_a_404_on_a_replaced_first_stop_after_a_restart_never_sells_a_trade_whose_own_stop_rests[1]",
        "protect/first_stop.py",
        "a stop the broker no longer knows is taken as proof that it was late",
        ("lost = lost or (due and o is None)", "lost = False"),
    ),
    b(
        "ST-7",
        f"{LF}::test_guard_st7_a_first_stop_the_broker_shows_as_late_is_still_closed_for",
        "protect/first_stop.py",
        "a trade with a stop resting now is never judged late",
        ("lost = lost or (due and o is None)", "lost = due"),
    ),
    b(
        "ST-8",
        f"{LF}::test_st8_a_sell_the_broker_takes_and_then_rejects_counts_for_the_latch_and_not_for_the_block",
        "oms/manager.py",
        "a sell rejected after it was taken counts as one that was taken",
        ("if leg.state is S.REJECTED and not leg.filled_qty:", "if False:"),
    ),
    b(
        "ST-8",
        f"{LF}::test_guard_st8_a_sell_that_worked_and_ended_unfilled_ends_the_count",
        "oms/manager.py",
        "a sell the broker took does not end the count",
        ("            t.broker_sell_refusals = 0\n", ""),
    ),
    # ---- GS-1 to GS-6 (the general review), and each threshold at its exact second ------------------------------
    b(
        "GS-1",
        f"{ED}::test_gs1_every_trade_of_every_silent_engine_is_closed_on_though_no_buyer_takes_the_first[False]",
        ST,
        "a latch that cannot be written ends the silent engines' closes",
        (
            "            fault = e\n        for t in self._in_turn(held):",
            "            raise\n        for t in self._in_turn(held):",
        ),
    ),
    b(
        "GS-1",
        f"{ED}::test_gs1_every_trade_of_every_silent_engine_is_closed_on_though_no_buyer_takes_the_first[True]",
        ST,
        "only the first of the silent engines' trades is closed",
        ("for t in self._in_turn(held):", "for t in held[:1]:"),
    ),
    b(
        "GS-4",
        f"{ED}::test_gs4_a_latch_not_written_is_owed_though_its_condition_is_over",
        ST,
        "a latch that could not be written is forgotten when its condition ends",
        ("        self._owed[kind] = None\n", ""),
        ("        del self._owed[kind]\n", ""),
        ("for kind in [k for k, stood in t.latched.items() if not stood]:", "for kind in list[str]():"),
        ("any(False in list(t.latched.values()) for t in", "any(False for t in"),
    ),
    b(
        "GS-6",
        f"{ED}::test_gs6_a_second_episode_of_the_day_is_paged_again",
        ST,
        "a latch is paged once a day",
        ("                gw._paged.discard(code)\n", ""),
    ),
    b(
        "GS-6",
        f"{ED}::test_guard_gs6_a_file_removed_while_its_condition_holds_is_back_and_not_paged_again",
        ST,
        "a latch still in force is taken as cleared",
        (
            'if code in gw._paged and not {kind, f"{kind}:unreadable"} & lasting:',
            "if code in gw._paged and standing != []:",
        ),
    ),
    b(
        "GS-6",
        f"{ED}::test_gs6_an_unexpected_error_in_the_exit_hook_is_logged_with_its_class_and_the_exit_goes_out",
        ST,
        "a fault of the exit hook is not logged",
        (
            '                self.gw.log("standing_check_failed", check="asked", error=type(e).__name__)\n',
            "                pass\n",
        ),
    ),
    b(
        "GS-6",
        f"{ED}::test_gs6_a_check_that_still_fails_is_not_paged_as_over_while_the_view_is_gone",
        "gateway.py",
        "a poll with no view says that a failing check is well",
        ("                self.standing.unjudged()\n", "                pass\n"),
    ),
    b(
        "GS",
        f"{ED}::test_a_latch_the_hook_cannot_write_disarms_at_once_as_an_unreadable_latch",
        ST,
        "a latch the exit hook cannot write is paged and disarms only at the next poll",
        (
            "                self._asked(intent, t)\n            except (OSError, ValueError, TypeError):\n",
            "                self._asked(intent, t)\n            except (ValueError, TypeError):\n",
        ),
    ),
    b(
        "GS",
        f"{ED}::test_a_stop_move_starts_no_five_minutes_and_is_no_blind_exit",
        ST,
        "a stop move is taken as an exit",
        (
            'if kind not in CLOSING or intent["intent_id"] in t.exit_intents:',
            'if intent["intent_id"] in t.exit_intents:',
        ),
    ),
    b(
        "GS",
        f"{ED}::test_a_blind_exit_posted_again_after_the_owner_cleared_the_latch_trips_nothing",
        ST,
        "an exit posted again is a new one",
        ('if kind not in CLOSING or intent["intent_id"] in t.exit_intents:', "if kind not in CLOSING:"),
    ),
    b(
        "GS",
        f"{ED}::test_a_first_stop_is_late_at_sixty_seconds_and_not_at_fifty_nine",
        "risk/limits.py",
        "a first stop is late after fifty-nine seconds",
        ("first_stop_s: float = 60.0", "first_stop_s: float = 59.0"),
    ),
    b(
        "GS",
        f"{ED}::test_a_first_stop_is_late_at_sixty_seconds_and_not_at_fifty_nine",
        "protect/first_stop.py",
        "a first stop is late only after its sixtieth second",
        (".total_seconds() >= limit_s", ".total_seconds() > limit_s"),
    ),
    b(
        "GS",
        f"{ED}::test_a_first_stop_is_not_judged_on_a_view_that_was_not_read",
        ST,
        "a first stop is judged on a view that was not read",
        ("if fresh and not late and", "if not late and"),
    ),
    b(
        "GS",
        f"{ED}::test_a_trade_the_manager_gave_up_is_not_judged_late_too",
        ST,
        "a trade given up is judged late too",
        (
            "and not t.protect_given_up and t.trade_id not in self._stop_in_time",
            "and t.trade_id not in self._stop_in_time",
        ),
    ),
    b(
        "GS",
        f"{ED}::test_a_stop_the_broker_took_sixty_seconds_after_the_fill_is_in_time[60-True]",
        "protect/first_stop.py",
        "a stop taken at the sixtieth second is late",
        (".total_seconds() <= limit_s", ".total_seconds() < limit_s"),
    ),
    b(
        "GS",
        f"{ED}::test_a_late_trades_next_try_is_due_a_minute_after_the_last[60-True]",
        ST,
        "a late trade's next try waits past the minute",
        (" >= GIVE_UP_EVERY or", " > GIVE_UP_EVERY or"),
    ),
    b(
        "GS",
        f"{ED}::test_an_engine_is_silent_at_six_hundred_seconds_and_not_at_five_ninety_nine",
        "risk/limits.py",
        "an engine is silent after 601 seconds",
        ("engine_silent_s: float = 600.0", "engine_silent_s: float = 601.0"),
    ),
    b(
        "GS",
        f"{ED}::test_an_engine_is_silent_at_six_hundred_seconds_and_not_at_five_ninety_nine",
        ST,
        "an engine is silent only after its six hundredth second",
        ("return silent >= gw.lim", "return silent > gw.lim"),
    ),
    b(
        "GS",
        f"{ED}::test_an_exit_is_not_flat_at_three_hundred_seconds_and_not_at_two_ninety_nine",
        "risk/limits.py",
        "an exit has 301 seconds",
        ("exit_not_flat_s: float = 300.0", "exit_not_flat_s: float = 301.0"),
    ),
    b(
        "GS",
        f"{ED}::test_an_exit_is_not_flat_at_three_hundred_seconds_and_not_at_two_ninety_nine",
        ST,
        "an exit is late only after its three hundredth second",
        ("fromisoformat(t.exit_asked_at) >= limit", "fromisoformat(t.exit_asked_at) > limit"),
    ),
    b(
        "GS",
        f"{ED}::test_a_position_is_held_past_the_close_from_the_very_second_of_the_close[0-True]",
        ST,
        "the close itself is not past the close",
        ("self.gw.now() >= close)\n", "self.gw.now() > close)\n"),
    ),
    b(
        "GS",
        f"{ED}::test_the_wait_for_a_first_heartbeat_is_paged_at_a_hundred_and_twenty_seconds_and_not_before",
        ST,
        "the wait for a first heartbeat is paged only after its hundred and twentieth second",
        ("- self._started >= UNHEARD_QUIET_S", "- self._started > UNHEARD_QUIET_S"),
    ),
    b(
        "GS-6",
        f"{SR}::test_gs6_a_bare_trade_is_not_taken_as_over_at_a_poll_that_was_not_read",
        ST,
        "a trade bare at a poll that was not read is taken as protected again",
        (", *([UNPROTECTED] if self._bare() else [])}", "}"),
    ),
    b(
        "GS-4",
        f"{ED}::test_gs4_a_blind_exits_latch_the_hook_could_not_write_refuses_every_arming_until_it_stands",
        ST,
        "a latch that could not be written is not tried again",
        ("        self._checked(OWED, self._still_owed)\n", ""),
    ),
    # ---- SX-1 to SX-4 (what a restart, a flatten and an unread view must not lose) ------------------------------
    b(
        "SX-1",
        f"{RS}::test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken[blind_exits-same_day]",
        ST,
        "a blind exits' latch is kept in memory only",
        ("            self._found(t, BLIND_EXITS)\n", "            self._trip(BLIND_EXITS)\n"),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken[exit_not_flat-same_day]",
        ST,
        "that an exit was not flat in time is kept in memory only",
        (
            "            self._all_found([t for t in self.gw.oms.active() if t.held > 0 and self._not_flat(t)], EXIT_NOT_FLAT)\n",
            "            if any(t.held > 0 and self._not_flat(t) for t in self.gw.oms.active()):\n                self._trip(EXIT_NOT_FLAT)\n",
        ),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken[held_past_close-same_day]",
        ST,
        "that a position was held past the close is kept in memory only",
        (
            "        self._all_found(held, HELD_PAST_CLOSE)\n",
            "        if held:\n            self._trip(HELD_PAST_CLOSE)\n",
        ),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken[blind_exits-next_day]",
        ST,
        "a blind exits' latch is kept in memory only",
        ("            self._found(t, BLIND_EXITS)\n", "            self._trip(BLIND_EXITS)\n"),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken[exit_not_flat-next_day]",
        ST,
        "that an exit was not flat in time is kept in memory only",
        (
            "            self._all_found([t for t in self.gw.oms.active() if t.held > 0 and self._not_flat(t)], EXIT_NOT_FLAT)\n",
            "            if any(t.held > 0 and self._not_flat(t) for t in self.gw.oms.active()):\n                self._trip(EXIT_NOT_FLAT)\n",
        ),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken[held_past_close-next_day]",
        ST,
        "that a position was held past the close is kept in memory only",
        (
            "        self._all_found(held, HELD_PAST_CLOSE)\n",
            "        if held:\n            self._trip(HELD_PAST_CLOSE)\n",
        ),
    ),
    b(
        "SX-1",
        f"{RS}::test_guard_sx1_a_latch_that_stood_and_that_the_owner_cleared_does_not_come_back_at_a_start[blind_exits]",
        ST,
        "that the latch stood is not on the trade's file",
        ("        self._mark(t, kind, stood=True)\n", ""),
    ),
    b(
        "SX-1",
        f"{RS}::test_guard_sx1_a_latch_that_stood_and_that_the_owner_cleared_does_not_come_back_at_a_start[exit_not_flat]",
        ST,
        "that the latch stood is not on the trade's file",
        ("        self._mark(t, kind, stood=True)\n", ""),
    ),
    b(
        "SX-1",
        f"{RS}::test_guard_sx1_a_latch_that_stood_and_that_the_owner_cleared_does_not_come_back_at_a_start[held_past_close]",
        ST,
        "that the latch stood is not on the trade's file",
        ("        self._mark(t, kind, stood=True)\n", ""),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_every_trade_that_meets_the_condition_is_marked[exit_not_flat]",
        ST,
        "only the first trade is marked when the latch cannot be written",
        (
            "            except Exception as e:  # noqa: BLE001 — told once every trade is marked\n                fault = e\n",
            "            except Exception:\n                raise\n",
        ),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_every_trade_that_meets_the_condition_is_marked[held_past_close]",
        ST,
        "only the first trade is marked when the latch cannot be written",
        (
            "            except Exception as e:  # noqa: BLE001 — told once every trade is marked\n                fault = e\n",
            "            except Exception:\n                raise\n",
        ),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_a_latch_cleared_while_its_condition_held_and_not_written_again_is_remembered_too",
        ST,
        "a latch that stood once is not marked when it cannot be written again",
        (
            "            self._mark(t, kind, stood=False)  # it stood once, was cleared, and could not be written again\n",
            "",
        ),
    ),
    b(
        "SX-1",
        f"{RS}::test_sx1_the_count_of_polls_with_no_stop_is_remembered_too",
        "gateway.py",
        "the count of polls with no stop marks no trade",
        ("                self.standing.given_up(t)\n", '                self.standing._trip("unprotected")\n'),
    ),
    b(
        "SX-2",
        f"{RS}::test_sx2_a_give_up_inside_an_engines_flatten_latches_at_once_and_no_entry_goes_between",
        "oms/manager.py",
        "a give-up inside a flatten latches at the next poll",
        (
            "            self.unprotected(t)  # a flatten of it is under way: the latch all the same, before any entry\n",
            "",
        ),
    ),
    b(
        "SX-3",
        f"{RS}::test_sx3_an_exit_not_flat_in_time_refuses_entries_though_no_poll_reads_the_account",
        ST,
        "an exit out of its time waits for a view that was read",
        ("(self._not_flat(t) or self._past_close(t))", "self._past_close(t)"),
    ),
    b(
        "SX-3",
        f"{RS}::test_sx3_a_trade_held_past_its_close_refuses_entries_though_no_poll_reads_the_account",
        ST,
        "a trade past its close waits for a view that was read",
        ("(self._not_flat(t) or self._past_close(t))", "self._not_flat(t)"),
    ),
    b(
        "SX-3",
        f"{RS}::test_sx3_a_time_that_cannot_be_read_refuses_entries_and_raises_nothing",
        ST,
        "a time that cannot be read refuses nothing",
        ("            return True\n\n    def _not_flat", "            return False\n\n    def _not_flat"),
    ),
    b(
        "SX-4",
        f"{RS}::test_sx4_an_exit_before_the_fill_is_booked_is_measured_against_what_the_entry_was_sent_for[exit-2-False]",
        ST,
        "before the fill is booked any exit is one of the whole trade",
        (">= (t.held or t.qty)", ">= t.held"),
    ),
    b(
        "SX-4",
        f"{RS}::test_sx4_an_exit_before_the_fill_is_booked_is_measured_against_what_the_entry_was_sent_for[exit-10-True]",
        ST,
        "before the fill is booked no exit is one of the whole trade",
        ('int(intent["qty"]) >= (t.held or t.qty)', '0 < t.held <= int(intent["qty"])'),
    ),
    b(
        "SX-4",
        f"{RS}::test_sx4_an_exit_before_the_fill_is_booked_is_measured_against_what_the_entry_was_sent_for[flatten-2-True]",
        ST,
        "a flatten is measured as an exit is",
        ('(kind == "flatten" or int(intent["qty"]) >= (t.held or t.qty))', 'int(intent["qty"]) >= (t.held or t.qty)'),
    ),
    b(
        "SX-5",
        "unit/test_fit_ping.py::test_after_the_close_an_armed_gateway_needs_only_the_journal_lease_and_view",
        "gateway.py",
        "off hours needs the full rule",
        ("        if off:\n            return None", "        if False:\n            return None"),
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
