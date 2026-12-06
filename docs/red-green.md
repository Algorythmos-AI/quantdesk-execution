# Red/green proof

Produced by `make red-green` (`scripts/red_green.py --write docs/red-green.md`). For each named test the
guard it pins was broken in the source, the test was run and failed (red), the source was restored, and the
test passed (green). The edits are in `scripts/red_green.py`; `git diff -- src` was empty afterwards.

| Item | Test | Guard broken | Red | Green |
|---|---|---|---|---|
| C1 | `test_c1_timeout_404_late_fill_resolves_once` | one 404 marks the leg absent (`outbox/resolver.py`) | yes | yes |
| C1 | `test_c1_one_404_after_a_timeout_keeps_the_leg_pending_and_blocks_more_entries` | entries ignore unresolved legs (`risk/guard.py`) | yes | yes |
| C1 | `test_c1_the_history_search_resolves_an_order_the_lookup_still_misses` | no order-history search (`outbox/resolver.py`) | yes | yes |
| C1 | `test_c1_a_404_while_cancelling_is_never_a_confirmation` | a 404 confirms a cancel (`oms/sender.py`) | yes | yes |
| C2 | `test_c2_an_option_fill_gets_a_resting_single_leg_stop` | options get no stop (`oms/manager.py`) | yes | yes |
| C2 | `test_c2_an_option_stop_that_cannot_rest_pages_and_closes` | giving up does not close (`oms/manager.py`) | yes | yes |
| C3 | `test_c3_a_stock_entry_is_an_oto_whose_stop_leg_goes_live_on_the_full_fill` | entries sent without the stop leg (`protect/stocks.py`) | yes | yes |
| C3 | `test_c3_a_held_leg_never_counts_as_protection` | a held leg counts as protection (`broker/statuses.py`) | yes | yes |
| C4 | `test_c4_kill_1_refuses_entries_and_cancels_working_entries` | kill 1 leaves working entries (`kill/controller.py`) | yes | yes |
| C4 | `test_c4_kill_2_cancels_working_orders_but_keeps_the_stops` | kill 2 cancels the stops too (`kill/controller.py`) | yes | yes |
| C4 | `test_c4_kill_3_flattens_with_a_collared_marketable_limit` | the collar is wrong (`protect/orders.py`) | yes | yes |
| C4 | `test_c4_kill_3_never_sells_into_a_halt` | flatten sells into a halt (`oms/manager.py`) | yes | yes |
| C4 | `test_c4_kill_3_uses_a_market_order_only_as_the_last_resort` | no last resort (`oms/manager.py`) | yes | yes |
| C5 | `test_c5_an_unknown_position_turns_entries_off_pages_and_is_never_sold` | unknown positions pass (`reconcile/poll.py`) | yes | yes |
| C5 | `test_c5_our_oto_leg_is_linked_by_group_id_not_mistaken_for_a_foreign_order` | legs matched by id prefix only (`reconcile/poll.py`) | yes | yes |
| C5 | `test_c5_a_foreign_order_is_reported_and_left_alone` | foreign orders pass (`reconcile/poll.py`) | yes | yes |
| C6 | `test_c6_size_is_the_least_of_budget_equity_fraction_and_buying_power` | buying power ignored (`risk/sizing.py`) | yes | yes |
| C6 | `test_c6_the_account_is_read_fresh_for_every_entry` | the account is cached (`gateway.py`) | yes | yes |
| C6 | `test_c6_the_per_trade_loss_assumes_the_stop_gaps_through` | no gap-through (`risk/sizing.py`) | yes | yes |
| C6 | `test_c6_an_engine_without_a_budget_cannot_enter` | budget ignored (`risk/sizing.py`) | yes | yes |
| H1 | `test_h1_partial_fill_cancels_the_rest_waits_for_the_cancel_then_stops_the_filled_qty` | the parent is never cancelled (`oms/manager.py`) | yes | yes |
| H1 | `test_h1_no_stop_is_sent_while_the_cancel_of_the_buy_is_unconfirmed` | a stop goes out before the cancel is confirmed (`oms/manager.py`) | yes | yes |
| H1 | `test_h1_when_the_timer_runs_out_it_pages_and_closes_the_filled_shares_with_a_collared_limit` | no timer (`oms/manager.py`) | yes | yes |
| H2 | `test_h2_a_second_lease_holder_is_refused` | a refused acquire counts as held (`lease/lease.py`) | yes | yes |
| H2 | `test_h2_a_gateway_whose_fencing_token_is_stale_sends_nothing` | no fencing check (`lease/lease.py`) | yes | yes |
| H3 | `test_h3_a_duplicate_intent_id_with_different_terms_is_refused` | ids not verified and duplicates not compared (`gateway.py`) | yes | yes |
| H3 | `test_h3_the_same_intent_twice_is_one_order` | a duplicate is entered again (`gateway.py`) | yes | yes |
| H3 | `test_h3_a_taken_client_order_id_with_other_terms_is_never_taken_as_ours` | a taken id is ours whatever its terms (`oms/sender.py`) | yes | yes |
| H4 | `test_h4_a_journal_failure_refuses_entries_and_disarms` | entries pass a dead journal (`gateway.py`) | yes | yes |
| H4 | `test_h4_exits_still_go_out_while_the_journal_is_down` | exits stop with the journal (`gateway.py`) | yes | yes |
| H5 | `test_h5_with_the_stream_down_fills_are_found_by_polling` | no poll fallback (`oms/manager.py`) | yes | yes |
| H5 | `test_h5_a_broker_that_cannot_be_read_turns_entries_off` | an unreadable account passes (`risk/guard.py`) | yes | yes |
| H6 | `test_h6_nothing_exits_into_a_halt` | exits ignore halts (`oms/manager.py`) | yes | yes |
| H6 | `test_h6_a_market_wide_circuit_breaker_is_kill_1` | breakers are not kill 1 (`kill/controller.py`) | yes | yes |
| H6 | `test_h6_no_entry_into_a_halted_symbol` | halted symbols pass (`risk/guard.py`) | yes | yes |
| H7 | `test_h7_a_stale_quote_blocks_the_entry` | quote age not blocking (`risk/guard.py`) | yes | yes |
| H7 | `test_h7_a_wide_spread_blocks_the_entry` | spread not blocking (`risk/guard.py`) | yes | yes |
| H7 | `test_h7_the_fat_finger_collar_blocks_the_entry` | collar not blocking (`risk/guard.py`) | yes | yes |
| H8 | `test_h8_no_option_openings_after_14_30_on_the_expiry_day` | no expiry cut-off (`risk/guard.py`) | yes | yes |
| H8 | `test_h8_options_expiring_today_are_flat_by_14_45` | no 14:45 flatten (`gateway.py`) | yes | yes |
| H8 | `test_h8_the_sweep_sends_do_not_exercise_for_anything_still_held` | no DNE (`gateway.py`) | yes | yes |
| M1 | `test_m1_no_paper_host_anywhere_in_source_or_docs` | a paper host in source (`broker/alpaca.py`) | yes | yes |
| M1 | `test_m1_the_adapter_and_stream_take_their_hosts_from_core_live_only` | a host of the adapter's own (`broker/alpaca.py`) | yes | yes |
| M2 | `test_m2_the_status_sets_cover_the_api_enum_exactly` | a status missing (`broker/statuses.py`) | yes | yes |
| M2 | `test_m2_an_unknown_status_is_working_never_terminal` | unknown is terminal (`broker/statuses.py`) | yes | yes |
| M2 | `test_m2_the_journal_keeps_the_broker_status_as_given` | status dropped (`outbox/journal.py`) | yes | yes |
| M3 | `test_m3_prices_go_out_on_the_tick_grid_in_the_safe_direction` | no tick rounding (`broker/ticks.py`) | yes | yes |
| M3 | `test_m3_orders_are_paged_to_the_end` | one page only (`broker/alpaca.py`) | yes | yes |
| M3 | `test_m3_fill_activities_are_paged_to_the_end` | one page only (`broker/alpaca.py`) | yes | yes |
| M4 | `test_m4_a_date_the_calendar_does_not_cover_refuses_entries` | coverage ignored (`risk/guard.py`) | yes | yes |
| M5 | `test_m5_the_pdt_fields_are_never_read` | a PDT field read (`broker/alpaca.py`) | yes | yes |
| M6 | `test_m6_a_redirect_is_refused_on_reads_and_sends` | redirects followed (`broker/alpaca.py`) | yes | yes |
| M7 | `test_m7_an_entry_priced_on_a_quote_from_before_the_open_is_refused` | pre-open quotes pass (`risk/guard.py`) | yes | yes |
| M7 | `test_m7_no_market_order_in_the_opening_minute` | market in the opening minute (`oms/manager.py`) | yes | yes |
| #709 | `test_pr709_the_root_kill_stops_every_engine` | the root kill is ignored (`risk/guard.py`) | yes | yes |
| #712 | `test_pr712_caps_latches_kills_and_disarming_never_block_an_exit` | a disarm blocks exits (`gateway.py`) | yes | yes |
| #713 | `test_pr713_an_entry_never_goes_out_without_the_guard` | the guard's answer ignored (`gateway.py`) | yes | yes |
| #713 | `test_pr713_a_flat_read_while_our_fills_say_we_hold_is_not_a_close` | a lagging flat read closes the trade (`oms/manager.py`) | yes | yes |
| #715 | `test_pr715_a_live_flag_that_is_not_plainly_off_refuses_to_start` | the flag unread (`runtime.py`) | yes | yes |
| #716 | `test_pr716_a_missing_protective_sell_is_rested_again` | no re-rest (`oms/manager.py`) | yes | yes |
| #717 | `test_pr717_a_broken_journal_chain_refuses_arming` | the chain unchecked (`gateway.py`) | yes | yes |
| #714 | `test_pr714_after_the_close_the_account_is_still_read_and_positions_managed` | nothing managed after the close (`gateway.py`) | yes | yes |
| #725 | `test_pr725_a_future_dated_quote_fails_closed` | future quotes pass (`risk/guard.py`) | yes | yes |
| #724 | `test_pr724_exit_codes_tell_the_truth` | a future-stamped health is OK (`__main__.py`) | yes | yes |
| #718/#720 | `test_pr718_pr720_a_quote_from_a_feed_other_than_sip_or_opra_is_refused` | any feed passes (`risk/guard.py`) | yes | yes |
| #680 | `test_pr680_one_key_from_secret_files_with_no_fallback` | secrets not from files only (`config.py`) | yes | yes |
| #635 | `test_pr635_a_trade_whose_protection_failed_is_still_managed` | a given-up trade is abandoned (`oms/manager.py`) | yes | yes |
| #665 | `test_pr665_the_account_is_checked_before_any_rollback_cancel` | no account check (`broker/cancel_only.py`) | yes | yes |
| #636 | `test_pr636_the_health_file_is_what_the_off_host_watchdog_and_healthcheck_read` | the health file is empty (`jobs.py`) | yes | yes |
| #637 | `test_pr637_pages_carry_no_symbol_price_or_account` | pages carry symbols (`gateway.py`) | yes | yes |
| E1 | `test_e1_an_exit_that_fills_after_its_cancel_went_unconfirmed_reduces_the_trade_and_the_rest_is_protected` | sell legs not followed (`oms/manager.py`) | yes | yes |
| E2 | `test_e2_a_persistent_condition_pages_again_the_next_day_and_is_resolved_when_it_clears` | pages latched for ever (`gateway.py`) | yes | yes |
| E3 | `test_e3_one_poll_reads_open_orders_and_positions_once_and_looks_up_nothing_unchanged` | orders and positions read twice (`gateway.py`) | yes | yes |
| E3 | `test_e3_a_poll_whose_view_fails_still_runs_the_kill_and_protective_paths` | a failed view skips the kill (`gateway.py`) | yes | yes |
| E4 | `test_e4_an_excess_sell_seen_on_one_read_only_is_never_cancelled` | excess on one read (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_entry_answered_429_that_was_placed_is_found_and_protected` | a 429 is a refusal (`oms/sender.py`) | yes | yes |
| E6 | `test_e6_a_flatten_without_market_data_pages_at_once_and_closes_on_the_broker_mark_after_5_minutes` | the deferral has no bound (`oms/manager.py`) | yes | yes |
| E6 | `test_e6_a_positive_halt_is_waited_out_whatever_the_time` | a halt is sold into (`oms/manager.py`) | yes | yes |
| E7 | `test_e7_the_opening_minute_guard_is_wired_in_every_gateway` | the guard not wired (`gateway.py`) | yes | yes |
| E9 | `test_e9_expiry_day_times_are_14_30_14_45_14_55_and_follow_a_half_day` | openings until 15:00 (`risk/limits.py`) | yes | yes |
| E10 | `test_e10_option_prices_go_out_on_a_valid_grid_and_an_option_is_never_sold_at_market` | options priced in cents (`broker/ticks.py`) | yes | yes |
| E11 | `test_e11_with_the_lease_store_down_exits_and_stops_still_go_out_but_entries_do_not` | no close-only mode (`lease/lease.py`) | yes | yes |
| E11 | `test_e11_every_process_has_its_own_holder_and_a_takeover_gets_a_new_token` | one holder name for every process (`lease/lease.py`) | yes | yes |
| E12 | `test_e12_without_a_journal_nothing_arms_and_init_creates_one_once` | a missing journal arms (`gateway.py`) | yes | yes |
| E16 | `test_e16_a_parent_that_fills_after_the_h1_timer_has_its_oto_leg_adopted` | a late OTO leg orphaned (`oms/manager.py`) | yes | yes |
| E17 | `test_e17_arming_needs_the_calendar_to_cover_today` | coverage unchecked at arming (`gateway.py`) | yes | yes |
| E22 | `test_e22_a_cancel_intent_withdraws_the_entry_and_never_exits` | a cancel reaches a filled entry (`gateway.py`) | yes | yes |
| G1 | `test_g1_a_gateway_fenced_out_cannot_cancel` | cancel without the lease (`oms/sender.py`) | yes | yes |
| G3 | `test_g3_no_second_stop_while_the_last_one_is_unresolved` | a second stop on an unresolved one (`oms/manager.py`) | yes | yes |
| G4 | `test_g4_an_exit_never_sells_into_shares_already_committed_to_resting_sells` | resting sells ignored (`risk/guard.py`) | yes | yes |
| G5 | `test_g5_a_restart_keeps_the_sessions_disarms` | a restart forgets disarms (`gateway.py`) | yes | yes |
| G6 | `test_g6_a_jobs_journal_never_writes` | a job's journal writes (`outbox/journal.py`) | yes | yes |
| G8 | `test_g8_an_untradable_account_cannot_enter` | an untradable account passes (`risk/guard.py`) | yes | yes |
| G10 | `test_g10_every_trade_is_flat_by_the_close_minus_10_minutes` | no session-end flatten (`gateway.py`) | yes | yes |
| G11 | `test_g11_arming_needs_the_lease` | arming without the lease (`gateway.py`) | yes | yes |
| G12 | `test_g12_a_restored_arming_is_checked_again` | a restore skips the checks (`gateway.py`) | yes | yes |
| G13 | `test_g13_an_exit_never_sells_more_than_the_account_holds` | no shortfall check (`oms/manager.py`) | yes | yes |
| G15 | `test_g15_a_contract_mismatch_disarms` | a mismatch never disarms (`gateway.py`) | yes | yes |
| A1 | `test_a1_an_exit_intent_shows_its_own_legs_and_fills` | legs filed under the entry only (`gateway.py`) | yes | yes |
| A1 | `test_a1_the_entry_record_names_its_protective_stop` | the OTO stop unlisted (`gateway.py`) | yes | yes |
| A2 | `test_a2_a_refused_intent_reposted_is_refused_again_with_the_same_reason` | a refused re-post is a duplicate (`gateway.py`) | yes | yes |
| A3 | `test_a3_protect_at_an_unchanged_level_is_already_protected` | an unchanged protect refused (`gateway.py`) | yes | yes |
| A4 | `test_a4_an_exit_with_reason_dne_expiry_sends_do_not_exercise` | DNE_EXPIRY ignored (`gateway.py`) | yes | yes |
| A5 | `test_a5_kill_state_is_an_integer` | kill_state null (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_entry_refused_403_but_placed_is_resolved_by_id_and_the_engine_hears_503_until_known` | a 403 entry is final (`oms/sender.py`) | yes | yes |
| E5 | `test_e5_a_lookup_that_finds_other_terms_is_not_evidence` | other terms taken as ours (`oms/sender.py`) | yes | yes |
| B-b | `test_bb_no_market_order_while_the_halt_state_is_only_unknown` | unknown halt treated as trading (`oms/manager.py`) | yes | yes |
| B-b | `test_bb_repeated_sell_refusals_page_once_and_stop` | refusals loop (`oms/manager.py`) | yes | yes |
| B-c | `test_bc_the_close_only_window_ends_10_s_before_the_row_can_be_taken` | no margin (`lease/lease.py`) | yes | yes |
| B-c | `test_bc_the_lease_holder_cannot_be_set_from_the_environment` | holder from the environment (`config.py`) | yes | yes |
| B-d | `test_bd_a_stale_view_never_sells_what_a_fresh_read_says_is_gone` | sells sized on the stale view (`oms/manager.py`) | yes | yes |
| B-e | `test_be_a_stop_limit_with_only_a_bid_through_its_stop_is_left_alone` | a bid counts as a trade (`oms/manager.py`) | yes | yes |
| B-f | `test_bf_reads_can_never_use_the_protective_window_and_relays_have_their_own` | reads borrow the protective window (`broker/budget.py`) | yes | yes |
| B-f | `test_bf_a_poll_never_holds_the_lock_across_broker_calls_for_more_than_5_s` | no lock budget (`gateway.py`) | yes | yes |
| E2 | `test_e2_page_keys_carry_the_new_york_date` | page key without the date (`runtime.py`) | yes | yes |
| E4 | `test_e4_the_oto_leg_of_a_live_entry_is_never_cancelled_as_excess` | a live entry's leg cancelled (`reconcile/poll.py`) | yes | yes |
| E8 | `test_e8_three_failed_entitlement_reads_turn_entries_off_and_a_good_read_turns_them_on` | entitlement never pauses entries (`gateway.py`) | yes | yes |
| E13 | `test_e13_a_stop_limit_traded_through_and_unfilled_for_10_s_is_replaced_by_a_plain_stop` | a gapped stop-limit kept (`oms/manager.py`) | yes | yes |
| E13 | `test_e13_stocks_protect_with_a_plain_stop_by_default` | stock stop-limits by default (`gateway.py`) | yes | yes |
| E14 | `test_e14_a_delivery_is_protected_and_closed_only_on_the_owners_request` | requests acted on twice (`gateway.py`) | yes | yes |
| E14 | `test_e14_the_0700_read_finds_the_previous_sessions_deliveries` | the morning read uses today (`jobs.py`) | yes | yes |
| E24 | `test_e24_a_deposit_before_arming_does_not_mask_a_loss` | deposits count as P&L (`gateway.py`) | yes | yes |
| D5 | `test_d5_reads_back_off_when_the_broker_is_unreachable_and_page_after_60_s` | no back-off (`broker/alpaca.py`) | yes | yes |
| D5 | `test_d5_the_gateway_pages_a_broker_outage_past_60_s` | no outage page (`gateway.py`) | yes | yes |
| G-E1 | `test_g_e1_the_stop_is_sized_to_what_is_actually_held` | stop sized to t.held (`oms/manager.py`) | yes | yes |
| G-E3 | `test_g_e3_a_view_older_than_30_s_is_never_used` | snapshot age unbounded (`gateway.py`) | yes | yes |
| G-E3 | `test_g_e3_the_resolver_looks_up_at_most_5_legs_a_minute` | resolver cap removed (`outbox/resolver.py`) | yes | yes |
| G-E8 | `test_g_e8_an_unreadable_entitlement_is_not_ok` | unreadable = ok (`quotes.py`) | yes | yes |
| G-E10 | `test_g_e10_a_given_up_trade_tries_one_close_a_minute` | give-up unbounded (`oms/manager.py`) | yes | yes |
| G-E12 | `test_g_e12_a_torn_journal_starts_close_only` | a torn journal is healthy (`outbox/journal.py`) | yes | yes |
| G-E13 | `test_g_e13_a_halted_quote_never_replaces_a_stop_limit` | a halted quote counts (`oms/manager.py`) | yes | yes |
| G-E14 | `test_g_e14_a_short_delivery_is_never_touched` | short deliveries handled (`gateway.py`) | yes | yes |
| G-E16 | `test_g_e16_a_late_leg_is_adopted_only_while_it_can_fill` | dead legs adopted (`oms/manager.py`) | yes | yes |
| G-E18 | `test_g_e18_a_disarm_is_written_to_its_own_file` | disarm file never written (`gateway.py`) | yes | yes |
| G-E19 | `test_g_e19_protective_stop_limits_round_their_limit_down` | OTO limit rounded up (`protect/stocks.py`) | yes | yes |
| B-d | `test_bd_an_exit_racing_a_stop_fill_closes_the_trade_and_pages_no_shortfall` | a filled stop judged a shortfall (`oms/manager.py`) | yes | yes |
| A3 | `test_a_an_exit_refused_for_a_passing_reason_goes_out_when_re_posted` | a passing refusal blocks the exit all day (`gateway.py`) | yes | yes |
| G-E5 | `test_g_e5_a_lookup_never_takes_an_order_with_other_terms_as_evidence` | lookup accepts other terms (`outbox/resolver.py`) | yes | yes |
| PAGER | `test_pager_check_a_lost_page_turns_entries_off_and_a_good_check_turns_them_on` | a lost page leaves entries on (`gateway.py`) | yes | yes |
| G-E19 | `test_g_e19_protective_stop_limits_round_their_limit_down` | standalone stop-limit rounded up (`protect/orders.py`) | yes | yes |
| G-E20 | `test_g_e20_qty_available_bounds_a_sell` | qty_available ignored (`oms/manager.py`) | yes | yes |
| G-E21 | `test_g_e21_a_refused_send_is_looked_up_once_by_id` | no lookup after a refusal (`oms/sender.py`) | yes | yes |
| G-E22 | `test_g_e22_a_cancel_from_another_engine_is_refused` | another engine's cancel accepted (`gateway.py`) | yes | yes |
| G-E23 | `test_g_e23_the_internal_engine_never_trips_the_correlated_latch` | the internal engine latches (`gateway.py`) | yes | yes |
| G-E25 | `test_g_e25_the_live_key_client_trusts_nothing_from_the_environment` | environment trusted (`broker/alpaca.py`) | yes | yes |
| G-E26 | `test_g_e26_lease_queries_carry_a_statement_timeout` | no statement timeout (`lease/lease.py`) | yes | yes |
| MAX_POSITIONS | `test_max_positions_refuses_an_entry_once_the_position_count_is_reached` | the position count is never checked (`risk/guard.py`) | yes | yes |
| CONCENTRATION | `test_concentration_refuses_an_entry_above_half_of_max_gross_in_one_symbol` | one symbol may take all of max gross (`risk/guard.py`) | yes | yes |
| ORDER_RATE | `test_order_rate_refuses_an_entry_once_the_minute_is_full` | the order rate is never checked (`risk/guard.py`) | yes | yes |
| HEARTBEAT | `test_engine_heartbeat_lost_refuses_entries_and_cancels_only_that_engines_working_entries` | the guard ignores a lost heartbeat (`risk/guard.py`) | yes | yes |
| HEARTBEAT | `test_engine_heartbeat_lost_refuses_entries_and_cancels_only_that_engines_working_entries` | a lost heartbeat cancels nothing (`kill/controller.py`) | yes | yes |
| MARGIN | `test_margin_deficit_refuses_a_stock_entry_that_would_take_the_maintenance_excess_below_zero` | the order's added requirement is ignored (`risk/margin.py`) | yes | yes |
| MARGIN | `test_margin_deficit_sizes_options_against_options_buying_power_and_refuses_an_option_deficit` | entries never meet the margin check (`risk/guard.py`) | yes | yes |
| MARGIN | `test_margin_deficit_sizes_options_against_options_buying_power_and_refuses_an_option_deficit` | options sized on stock buying power (`risk/guard.py`) | yes | yes |
| MARGIN | `test_margin_deficit_refuses_while_the_account_is_already_in_deficit_or_below_last_closes_requirement` | the previous close's requirement is ignored (`risk/margin.py`) | yes | yes |
| MARGIN | `test_margin_deficit_refuses_while_the_account_is_already_in_deficit_or_below_last_closes_requirement` | a missing margin field reads as zero (`risk/margin.py`) | yes | yes |
| MARGIN | `test_margin_fields_are_read_from_the_account_as_the_broker_names_them` | maintenance margin never read (`broker/alpaca.py`) | yes | yes |
| SLO | `test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null` | the snapshot publishes null SLOs (`gateway.py`) | yes | yes |
| SLO | `test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null` | the broker's answer is never timed (`outbox/store.py`) | yes | yes |
| SLO | `test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null` | the entry's quote age is not kept (`gateway.py`) | yes | yes |
| SLO | `test_slo_the_ack_time_survives_a_restart` | the ack time is lost on a restart (`outbox/store.py`) | yes | yes |
| CANARY | `test_canary_arming_values_accept_the_one_contract_entry` | one symbol may hold less than half of max gross (`risk/limits.py`) | yes | yes |
| MARGIN | `test_margin_deficit_reserves_working_entries_so_two_back_to_back_entries_cannot_both_pass` | working entries are not reserved (`gateway.py`) | yes | yes |
| MARGIN | `test_margin_deficit_never_blocks_an_exit` | an exit is refused as if margin-checked (`oms/manager.py`) | yes | yes |
| ACCT_FIELDS | `test_account_fields_prints_the_six_margin_fields_as_numbers_only` | an unreadable account reported as done (`jobs.py`) | yes | yes |
| SLO | `test_slo_an_ack_that_straddles_a_restart_is_not_counted` | a replayed SENT leg is not marked (`outbox/store.py`) | yes | yes |
| SLO | `test_slo_an_ack_that_straddles_a_restart_is_not_counted` | unmeasured acks are counted (`gateway.py`) | yes | yes |
| SLO | `test_slo_a_quote_stamped_ahead_of_the_clock_is_clamped_to_zero` | no clamp at zero (`gateway.py`) | yes | yes |
| SLO | `test_slo_a_broker_refusal_is_an_answer_and_is_timed` | a refusal is not an answer (`outbox/store.py`) | yes | yes |
| SLO | `test_slo_journal_lag_is_the_age_of_the_oldest_backlogged_record` | the backlog is not aged (`outbox/journal.py`) | yes | yes |
| SLO | `test_slo_journal_lag_is_the_age_of_the_oldest_backlogged_record` | backlogged intents not aged (`outbox/journal.py`) | yes | yes |
| SLO | `test_slo_quote_age_goes_null_two_minutes_after_the_last_entry_check` | a frozen quote age stays live (`gateway.py`) | yes | yes |
| F1 | `test_f1_flatten_unknown_halt_bounded_five_minutes` | an unknown halt state with a quote waits forever (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_flatten_unknown_halt_bounded_five_minutes` | the exit re-check blocks the bounded flatten (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_a_confirmed_halt_still_blocks_the_flatten_past_the_bound` | a positive halt is bounded too (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_an_engine_exit_on_an_unknown_halt_state_still_defers` | an engine exit passes an unknown halt state (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_a_confirmed_halt_never_counts_toward_the_unknown_bound` | the bound runs from the first deferral of any kind (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_stock_flatten_past_the_collars_stays_on_limits_while_unknown` | the ladder escalates to a market order while unknown (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_stock_flatten_past_the_collars_stays_on_limits_while_unknown` | no page when the ladder runs out (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_a_confirmed_halt_with_a_zero_bid_never_counts_toward_the_unknown_bound` | a halted zero bid counts as unknown (`oms/manager.py`) | yes | yes |
| F1 | `test_f1_unknown_halt_with_a_zero_bid_closes_on_the_broker_mark_after_the_bound` | the broker-mark close defers on an unknown state forever (`oms/manager.py`) | yes | yes |
| F2 | `test_f2_flatten_no_bid_is_no_quote_never_sold_and_paged_once` | a zero bid is sold off (`oms/manager.py`) | yes | yes |
| F2 | `test_f2_flatten_no_bid_is_no_quote_never_sold_and_paged_once` | no bid is paged and journalled every poll (`oms/manager.py`) | yes | yes |
| F2 | `test_f2_an_engine_exit_without_a_limit_on_a_zero_bid_is_refused_exit_no_bid` | an exit is priced off a zero bid (`oms/manager.py`) | yes | yes |
| F2 | `test_f2_a_delivery_close_on_a_zero_bid_is_refused_exit_no_bid` | a delivery is closed off a zero bid (`gateway.py`) | yes | yes |
| F2 | `test_f2_a_flatten_failure_pages_its_own_code_when_it_has_one` | the failure's cause is hidden (`oms/manager.py`) | yes | yes |
| F2 | `test_f2_one_trades_flatten_failure_never_stops_the_poll` | one trade's failure aborts the poll (`kill/controller.py`) | yes | yes |
| F3 | `test_f3_dne_sweep_retries_a_failed_positions_read` | the sweep is done after one failed read (`gateway.py`) | yes | yes |
| F3 | `test_f3_a_stale_broker_view_never_skips_the_dne_sweep` | a stale view skips the sweep (`gateway.py`) | yes | yes |
| F3 | `test_f3_dne_sweep_failed_pages_after_the_bound` | no page when the retries run out (`gateway.py`) | yes | yes |
| F3 | `test_f3_the_backstop_job_retries_with_backoff_then_sends` | the job tries once (`jobs.py`) | yes | yes |
| F3 | `test_f3_the_backstop_job_fails_loudly_when_every_try_fails` | the job exits quietly (`jobs.py`) | yes | yes |
| F4 | `test_f4_broker_rejected_entry_is_coded_counted_and_paged_once_per_class` | a broker refusal of an entry is neither coded, counted nor paged (`gateway.py`) | yes | yes |
| F4 | `test_f4_broker_rejected_entry_is_coded_counted_and_paged_once_per_class` | the refusal's class is lost (`oms/sender.py`) | yes | yes |
| F5 | `test_f5_arming_is_refused_unless_the_account_facts_hold` | arming ignores the account facts (`gateway.py`) | yes | yes |
| F5 | `test_f5_an_entry_is_refused_once_the_account_facts_change` | an entry ignores the account facts (`risk/guard.py`) | yes | yes |
| F5 | `test_f5_account_facts_are_parsed_by_their_alpaca_names_and_missing_ones_stay_none` | a missing shorting flag reads as off (`broker/alpaca.py`) | yes | yes |
| F5 | `test_f5_readiness_names_the_account_facts_mismatch` | readiness ignores the account facts (`jobs.py`) | yes | yes |
