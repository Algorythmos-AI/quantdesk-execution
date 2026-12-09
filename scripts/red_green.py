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
            '            if self.calendar is None or not self._days_ok():\n                self._page_once("DNE_SWEEP_NO_CALENDAR")',
            '            if self.calendar is None:\n                self._page_once("DNE_SWEEP_NO_CALENDAR")',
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
        "`if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= WINDOW and leg.lookups >= MIN_LOOKUPS:` ...`",
        (
            "        if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= WINDOW and leg.lookups >= MIN_LOOKUPS:\n",
            "        if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= WINDOW and leg.lookups > MIN_LOOKUPS:\n",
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
        "`step = 60.0 if leg.state is S.ABSENT else min(2.0 ** max(leg.lookups, 1), 60.0)` -> `step = 61.0 if leg.st...`",
        (
            "        step = 60.0 if leg.state is S.ABSENT else min(2.0 ** max(leg.lookups, 1), 60.0)\n",
            "        step = 61.0 if leg.state is S.ABSENT else min(2.0 ** max(leg.lookups, 1), 60.0)\n",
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
        '`names = [*KINDS, *([f"engine:{engine}"] if engine else [])]` -> `names = [*KINDS, *([f"engine:{engine}"] i...`',
        (
            '        names = [*KINDS, *([f"engine:{engine}"] if engine else [])]\n',
            '        names = [*KINDS, *([f"engine:{engine}"] if (engine) and False else [])]\n',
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
        "`self._write(leg, ev, order=o, avg_price=float(leg.avg_price), qty_filled=leg.filled_qty)` -> `self._write(...`",
        (
            "            self._write(leg, ev, order=o, avg_price=float(leg.avg_price), qty_filled=leg.filled_qty)\n",
            "            self._write(leg, ev, order=o, avg_price=None, qty_filled=leg.filled_qty)\n",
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
            '            self._write(leg, "rejected", order=o, reason_code="BROKER_" + leg.state.value.upper())\n',
            '            self._write(leg, "rejected", order=o, reason_code="XXBROKER_XX" + leg.state.value.upper())\n',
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
        "`return sum(1 for x in self.legs.values() if x.intent_id == intent_id and x.kind == kind)` -> `return sum(2...`",
        (
            "        return sum(1 for x in self.legs.values() if x.intent_id == intent_id and x.kind == kind)\n",
            "        return sum(2 for x in self.legs.values() if x.intent_id == intent_id and x.kind == kind)\n",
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
            "        self.arm_seen, self.arming, self.arm_refused, self.disarmed = raw, rec, [], {}\n        self._size_floor(rec)",
            "        self.arm_seen, self.arming, self.arm_refused, self.disarmed = raw, rec, [], {}",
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
            "            t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))\n",
            "            t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(1))\n",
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
        "`if not t.flatten_deferred_since:` -> `if t.flatten_deferred_since:`",
        ("            if not t.flatten_deferred_since:\n", "            if t.flatten_deferred_since:\n"),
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
            "            for p in expiring_today(held, self._expires_today):",
            "            for p in expiring_today(held, lambda c: is_expiry_day(occ_expiry(c), self.ny_date(), self.calendar)):  # type: ignore[arg-type]",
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
            "            if self.calendar is None or not self._days_ok():",
            "            if self.calendar is None or not self._covers_today():",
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
            "        return self._expires_today(contract)  # one answer",
            "        return occ_expiry(contract) > self.calendar.end or self._expires_today(contract)  # one answer",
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
        ("    done = gw.dne_sweep() if seen or close is not None else None\n", "    done = gw.dne_sweep()\n"),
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
        ("        if not self._clock_fresh():\n", "        if False:\n"),
    ),
    b(
        "P-CAL",
        "unit/test_calendar_safety.py::test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go",
        "gateway.py",
        "a good read of the broker clock is not kept as one",
        (
            "                self._clock_failed, self._clock_good_at = False, self.monotonic()",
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
            "                self._clock_failed, self._clock_good_at = False, self.monotonic()",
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
