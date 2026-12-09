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
| L1 | `test_l1_a_minute_of_polls_fits_the_routine_read_pool_stream_up_or_down` | the stream-down wait is 1 s (`__main__.py`) | yes | yes |
| L1 | `test_l1_the_stream_down_wait_is_never_shorter_than_the_stream_up_wait` | the stream-down wait is 1 s (`__main__.py`) | yes | yes |
| L1 | `test_l1_a_minute_of_the_serve_loop_waits_the_poll_wait_after_every_poll_and_no_read_is_refused` | the serve loop waits 1 s with the stream down, whatever the constant says (`__main__.py`) | yes | yes |
| L1 | `test_l1_a_minute_of_the_serve_loop_waits_the_poll_wait_after_every_poll_and_no_read_is_refused` | the serve loop does not wait between polls (`__main__.py`) | yes | yes |
| L1 | `test_l1_the_serve_loop_waits_on_stop_itself_so_one_poll_runs_before_a_stop_half_a_second_later` | the default wait returns at once (`__main__.py`) | yes | yes |
| L1 | `test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health` | serve gives the loop a wait that does not end when stop is set (`__main__.py`) | yes | yes |
| L1 | `test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health` | serve gives the loop a wait of its own length (`__main__.py`) | yes | yes |
| L1 | `test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health` | serve tells the loop the stream is always up (`__main__.py`) | yes | yes |
| L1 | `test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health` | serve's poll writes health without polling (`__main__.py`) | yes | yes |
| L1 | `test_l1_the_serve_loop_ticks_first_and_then_once_a_minute_and_outlives_a_failing_poll` | the once-a-minute work runs every ten minutes (`__main__.py`) | yes | yes |
| L1 | `test_l1_the_serve_loop_ticks_first_and_then_once_a_minute_and_outlives_a_failing_poll` | a failing poll ends the loop (`__main__.py`) | yes | yes |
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
| O2 | `test_o2_an_order_event_triggers_a_publish_within_a_second` | a grown journal publishes nothing (`jobs.py`) | yes | yes |
| O2 | `test_o2_each_order_step_grows_the_journal_the_publisher_watches` | a written record does not grow the journal's length (`outbox/journal.py`) | yes | yes |
| O2 | `test_o2_a_burst_of_events_is_a_bounded_number_of_publishes_and_the_last_event_is_covered` | no wait after a publish (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_wait_after_a_publish_is_a_second_per_signed_send` | the wait ignores how many sends the publish made (`jobs.py`) | yes | yes |
| O2 | `test_o2_publish_counts_its_sends_and_marks_events_only_when_the_api_took_them` | events are marked published whatever the api answered (`jobs.py`) | yes | yes |
| O2 | `test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock` | the journal is read under the gateway lock (`jobs.py`) | yes | yes |
| O2 | `test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock` | the snapshot is sent under the gateway lock (`jobs.py`) | yes | yes |
| O2 | `test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock` | the snapshot and the health document are built without the gateway lock (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_hung_api_never_delays_a_submit_or_a_poll_and_holds_one_thread` | a second publish waits behind the one in flight (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_hung_api_never_delays_a_submit_or_a_poll_and_holds_one_thread` | the sends are made under the gateway lock (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_failed_publish_is_not_retried_in_a_loop` | the journal length is never remembered (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_order_step_while_the_journal_is_down_still_triggers_a_publish` | the journal's backlog is not watched (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_publish_that_raises_never_ends_the_publisher` | an error in a publish ends the thread (`jobs.py`) | yes | yes |
| O2 | `test_o2_shutdown_ends_the_thread_and_a_publish_stuck_in_the_api_is_only_a_daemon_thread` | the thread ignores the stop (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_serve_loop_s_first_tick_starts_the_watcher_and_an_event_is_published_with_no_further_tick` | the tick does not start the watching thread (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_serve_loop_s_first_tick_starts_the_watcher_and_an_event_is_published_with_no_further_tick` | the tick makes no publish (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_tick_pings_only_while_the_journal_is_healthy_and_does_nothing_after_the_stop` | the off-host ping goes out with the journal down (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_tick_pings_only_while_the_journal_is_healthy_and_does_nothing_after_the_stop` | a tick after the stop starts threads (`jobs.py`) | yes | yes |
| O2 | `test_o2_1200_pending_order_events_all_reach_the_api_in_one_publish_and_a_fresh_one_right_after` | a full batch is not followed by the next (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches` | no spacing between the batches of a drain (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches` | a drain goes on after the stop (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_tick_that_falls_in_a_drain_makes_the_drain_s_next_step_a_whole_publish` | a tick skipped by a drain is forgotten (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches` | the stop is not known to the publisher (`jobs.py`) | yes | yes |
| O2 | `test_o2_publish_events_says_more_only_for_a_full_batch_the_api_took` | a short batch is followed by another send (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_that_cannot_be_read_still_lets_the_snapshot_and_the_health_document_out` | the journal is read before the snapshot and the health document are sent (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_that_cannot_be_read_still_lets_the_snapshot_and_the_health_document_out` | a journal that cannot be read counts as a good publish (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_event_seen_while_a_publish_is_in_flight_is_published_when_that_one_ends` | an event is marked seen though its publish did not run (`jobs.py`) | yes | yes |
| O2 | `test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count` | a failing publish leaves no log line (`jobs.py`) | yes | yes |
| O2 | `test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count` | a skipped tick is not counted (`jobs.py`) | yes | yes |
| O2 | `test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count` | an ended watching thread is not started again (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_error_in_the_watcher_s_own_loop_is_logged_and_the_watcher_goes_on` | an error in the watching loop ends the thread (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_tick_that_falls_in_the_last_step_of_a_drain_gets_one_whole_publish_after_it` | a tick in the last step of a drain is lost (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_tick_that_falls_in_the_last_step_of_a_drain_gets_one_whole_publish_after_it` | the catch-up publish does not wait a second per send just made (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_tick_at_the_very_end_of_a_flight_is_noted_before_the_release_or_runs_itself` | a tick is noted without the lock the release is made under (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held` | a 409 on order events is counted as delivered (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held` | a 409 on order events is a plain failed send: no page, no narrowing (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held` | a conflict is passed over like an invalid event (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged` | a refused batch is not narrowed (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged` | an invalid event is never passed over (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged` | an invalid event is passed over at its first refusal (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_refusal_that_is_not_about_the_event_itself_is_never_passed_over` | any 422 is passed over (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_event_ahead_of_the_api_s_clock_is_set_aside_paged_and_sent_again_until_taken` | an event ahead of the api's clock is not set aside (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_event_ahead_of_the_api_s_clock_is_set_aside_paged_and_sent_again_until_taken` | an event set aside is never sent again (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_event_set_aside_that_is_then_refused_for_another_reason_is_held_and_paged_never_dropped` | an event set aside and refused for another reason is neither paged nor logged (`jobs.py`) | yes | yes |
| O2 | `test_o2_with_the_set_aside_full_an_event_ahead_of_the_clock_is_held_and_paged` | the set-aside has no limit (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_publish_that_cannot_have_the_gateway_lock_in_half_a_second_skips_the_beat` | the publish waits for the gateway lock as long as it takes (`jobs.py`) | yes | yes |
| O2 | `test_o2_after_a_refusal_the_batch_grows_back_as_batches_are_taken` | a batch taken after a refusal brings back the full size at once (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_api_client_reports_a_409_and_a_422_on_order_events_and_still_counts_a_409_on_a_snapshot` | the client reports a 409 on order events as taken (`api_client.py`) | yes | yes |
| O2 | `test_o2_the_feed_pages_go_out_one_priority_lower_than_every_other_page` | a feed page goes out at priority 5 (`gateway.py`) | yes | yes |
| O2 | `test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick` | an owed beat waits out the debounce before it is run again (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick` | a beat skipped for a busy lock is not owed (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick` | an owed beat is not run until the journal grows (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_publish_reads_only_the_journal_s_new_lines_and_does_not_open_it_when_it_has_not_grown` | the journal file is opened at every publish (`gateway.py`) | yes | yes |
| O2 | `test_o2_the_publish_reads_only_the_journal_s_new_lines_and_does_not_open_it_when_it_has_not_grown` | every read starts at the journal's first byte again (`outbox/journal.py`) | yes | yes |
| O2 | `test_o2_a_drain_in_many_batches_reads_the_journal_once` | each batch of a drain reads the journal file (`gateway.py`) | yes | yes |
| O2 | `test_o2_after_a_restart_the_journal_is_read_in_parts_no_longer_than_the_cap` | the first read after a restart goes on to the end of the file (`gateway.py`) | yes | yes |
| O2 | `test_o2_after_a_restart_the_journal_is_read_in_parts_no_longer_than_the_cap` | a read has no cap (`outbox/journal.py`) | yes | yes |
| O2 | `test_o2_order_events_that_share_one_seq_in_the_journal_are_each_sent_and_none_is_passed_by_the_mark` | an event is marked published by its seq (`gateway.py`) | yes | yes |
| O2 | `test_o2_the_order_events_of_a_journal_outage_reach_the_api_each_under_its_own_key` | a backlogged order event is written with the seq it was built with (`outbox/journal.py`) | yes | yes |
| O2 | `test_try_recover_gives_each_backlogged_order_event_the_seq_of_the_line_it_is_written_as` | a backlogged order event is written with the seq it was built with (`outbox/journal.py`) | yes | yes |
| O2 | `test_try_recover_gives_each_backlogged_order_event_the_seq_of_the_line_it_is_written_as` | every backlogged record is given a seq (`outbox/journal.py`) | yes | yes |
| O2 | `test_o2_a_journal_whose_new_part_breaks_the_chain_stops_the_feed_and_not_the_heartbeat` | the chain of the new lines is not checked (`outbox/journal.py`) | yes | yes |
| O2 | `test_chained_refuses_a_part_that_starts_after_another_line_or_has_a_line_cut_out` | the chain of the new lines is not checked (`outbox/journal.py`) | yes | yes |
| O2 | `test_tail_refuses_a_line_longer_than_one_read_a_shorter_file_and_a_broken_chain_and_keeps_its_place` | a journal shorter than what was read is read on (`outbox/journal.py`) | yes | yes |
| O2 | `test_tail_reads_under_the_ledger_s_shared_lock` | the journal is read without the ledger's lock (`outbox/journal.py`) | yes | yes |
| O2 | `test_o2_an_event_set_aside_and_refused_goes_behind_the_others_set_aside` | an event set aside and refused keeps the others waiting behind it (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_event_set_aside_that_is_then_refused_for_another_reason_is_held_and_paged_never_dropped` | an event set aside and refused for another reason is dropped (`jobs.py`) | yes | yes |
| O2 | `test_o2_when_the_api_calls_every_order_event_invalid_none_is_passed_over` | an invalid event is passed over though the api did not take the one after it (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_invalid_order_event_with_none_after_it_is_held_until_a_later_one_is_taken` | an invalid event with none after it is passed over (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_batch_the_api_calls_too_large_is_halved_without_a_page` | a 413 on order events is a plain failed send: the batch is not made smaller (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_batch_the_api_calls_too_large_is_halved_without_a_page` | a batch too large is paged at once (`jobs.py`) | yes | yes |
| O2 | `test_o2_an_api_that_refuses_the_key_is_paged_at_once` | a 401 and a 403 are paged only after the hold time (`jobs.py`) | yes | yes |
| O2 | `test_o2_order_events_held_for_ten_minutes_are_paged` | a 503, which an api that is restarting answers for a moment, is paged at once (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes` | a journal the feed cannot read is not paged, and its wait never starts (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes` | a journal the feed cannot read is paged, and the wait of its events is not counted (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes` | a journal the feed cannot read is logged at every publish (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes` | the page for a journal the feed cannot read goes out at the priority that can turn entries off (`gateway.py`) | yes | yes |
| O2 | `test_o2_a_first_read_of_the_journal_s_length_that_fails_does_not_end_the_watcher` | the watcher's first read is made outside any try: a raise there ends the watching thread (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_first_read_of_the_journal_s_length_that_fails_does_not_end_the_watcher` | after a first read that failed the first good read is taken as nothing new (`jobs.py`) | yes | yes |
| O2 | `test_o2_marking_events_published_does_not_take_the_gateway_lock` | the events of a batch taken are marked under the gateway lock (`jobs.py`) | yes | yes |
| O2 | `test_o2_marking_events_published_does_not_take_the_gateway_lock` | an event set aside is marked under the gateway lock (`jobs.py`) | yes | yes |
| O2 | `test_o2_marking_events_published_does_not_take_the_gateway_lock` | an event passed over and the one after it are marked under the gateway lock (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails` | the wait of an unreadable journal starts only after its page was sent (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails` | a journal that turns unreadable a second time is not logged again (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails` | a journal that turns unreadable while events already wait is not logged (`jobs.py`) | yes | yes |
| O2 | `test_o2_order_events_held_for_ten_minutes_are_paged` | order events held for any length of time are not paged (`jobs.py`) | yes | yes |
| O2 | `test_o2_order_events_held_for_ten_minutes_are_paged` | the hold is counted from the first hold ever, not from the last batch taken (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_busy_gateway_lock_is_logged_when_it_becomes_busy_and_when_it_clears` | a busy lock is logged at every beat (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_busy_gateway_lock_is_logged_when_it_becomes_busy_and_when_it_clears` | the lock clearing is not logged (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_lost_page_still_turns_entries_off_when_another_page_was_fired_after_it` | the loss of a page handed to a page or a resolve is only logged (`runtime.py`) | yes | yes |
| O2 | `test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path` | the signature is not over the bytes sent (`api_client.py`) | yes | yes |
| O2 | `test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path` | the body is not sent in its canonical form (`api_client.py`) | yes | yes |
| O2 | `test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path` | a send that gets no answer raises (`api_client.py`) | yes | yes |
| O2 | `test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits` | the publish does not carry the service's version (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits` | the publish does not log (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits` | the drain does not log (`jobs.py`) | yes | yes |
| O2 | `test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits` | the drain is a whole publish (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick` | a restart of the watching thread is not counted (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick` | the first start of the watching thread is counted as a restart (`jobs.py`) | yes | yes |
| O2 | `test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick` | a tick after the stop starts threads (`jobs.py`) | yes | yes |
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
| O1 | `test_o1_an_option_entry_whose_stop_is_not_below_its_limit_is_refused_and_nothing_is_sent` | an option stop at or above the entry limit passes (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_stop_at_or_above_the_entry_limit_is_refused` | the stop and the limit are compared as asked, not as sent (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_with_no_stop_is_refused_with_one_code` | an absent stop is also measured against the limit (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent` | an option stop limit above its stop passes (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent` | the entry guard is never shown the stop limit (`gateway.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused` | the stop limit and the stop are compared as asked, not as sent (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused` | a stop limit at its stop is refused (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_a_stop_limit_is_measured_only_with_a_stop_and_only_for_an_option` | a stock entry's stop limit is measured on the option grid (`risk/guard.py`) | yes | yes |
| O1 | `test_to_tick_refuses_a_direction_that_is_not_up_or_down` | an unknown direction rounds down (`broker/ticks.py`) | yes | yes |
| Mutation | `test_the_increment_changes_exactly_at_three_dollars_for_options_and_one_dollar_for_stocks` | `return NICKEL if price < THREE else DIME` -> `return NICKEL if price <= THREE else DIME` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_to_tick_refuses_anything_but_a_positive_finite_decimal_with_one_message` | `if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:` -> `if not isinstance(price, De...` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_to_tick_never_returns_zero_and_rounds_in_the_named_direction` | `if q <= 0:` -> `if q < 0:` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_on_tick_is_the_remainder_against_the_price_s_own_grid` | `return price % increment(price, asset_class) == 0` -> `return price % increment(price, asset_class) != 0` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_a_resting_stop_needs_a_remaining_quantity_of_at_least_one` | `return o.side == "sell" and o.type in ("stop", "stop_limit") and o.status in RESTING and o.remaining > 0` ...` (`broker/statuses.py`) | yes | yes |
| Mutation | `test_expiring_today_takes_only_long_option_positions_of_today_s_expiry` | `if p.asset_class is AssetClass.OPTION and p.qty > 0 and is_expiry_day(occ_expiry(p.symbol), today, cal):` ...` (`reconcile/expiry.py`) | yes | yes |
| Mutation | `test_past_compares_against_the_new_york_date_of_the_instant` | `return ny >= et(ny.date(), hhmm)` -> `return ny > et(ny.date(), hhmm)` (`reconcile/expiry.py`) | yes | yes |
| Mutation | `test_the_option_and_stock_limits_are_picked_by_the_option_flag` | `return self.max_quote_age_option_s if option else self.max_quote_age_stock_s` -> `return self.max_quote_ag...` (`risk/limits.py`) | yes | yes |
| Mutation | `test_a_missing_or_negative_margin_field_is_unreadable_not_a_deficit` | `if mm is None or last is None or mm < 0 or last < 0 or bp < 0:` -> `if mm is None or last is None or mm < ...` (`risk/margin.py`) | yes | yes |
| Mutation | `test_a_negative_field_on_the_other_asset_class_s_buying_power_is_not_read` | `bp = acct.options_buying_power if option else acct.buying_power` -> `bp = acct.options_buying_power if (op...` (`risk/margin.py`) | yes | yes |
| Mutation | `test_zero_buying_power_is_readable_and_a_deficit_once_there_is_a_cost` | `if mm is None or last is None or mm < 0 or last < 0 or bp < 0:` -> `if mm is None or last is None or mm < ...` (`risk/margin.py`) | yes | yes |
| Mutation | `test_the_margin_deficit_boundaries` | `if excess < 0 or acct.equity < last or excess - added < 0 or cost + reserved_cost > bp:` -> `if excess <= ...` (`risk/margin.py`) | yes | yes |
| Mutation | `test_loss_per_unit` | `return s.price * s.multiplier` -> `return s.price / s.multiplier` (`risk/sizing.py`) | yes | yes |
| Mutation | `test_the_refusals_name_their_reason_with_a_zero_size` | `if unit <= 0 or s.asked <= 0:` -> `if unit < 0 or s.asked <= 0:` (`risk/sizing.py`) | yes | yes |
| Mutation | `test_the_smallest_cap_binds_and_is_named` | `"gross": _floor(s.gross_left / unit),` -> `"gross": _floor(s.gross_left * unit),` (`risk/sizing.py`) | yes | yes |
| Mutation | `test_a_stock_stop_rests_gtc_and_an_option_stop_rests_for_the_day` | `cid, symbol, "sell", qty, "stop", "gtc" if ac is AssetClass.STOCK else "day", ac, stop_price=st` -> `cid, ...` (`protect/orders.py`) | yes | yes |
| Mutation | `test_the_collared_sell_price` | `if not q.bid.is_finite() or q.bid <= 0:` -> `if not q.bid.is_finite() or q.bid <= 1:` (`protect/orders.py`) | yes | yes |
| Mutation | `test_sell_requests_are_day_orders_on_the_asset_s_grid` | `return OrderRequest(cid, symbol, "sell", qty, "market", "day", ac)` -> `return OrderRequest(cid, symbol, "...` (`protect/orders.py`) | yes | yes |
| Mutation | `test_a_limit_entry_is_an_oto_buy_with_the_stop_leg_rounded_in_the_safe_directions` | `to_tick(stop, AssetClass.STOCK, "up"),` -> `to_tick(stop, AssetClass.STOCK, "XXupXX"),` (`protect/stocks.py`) | yes | yes |
| Mutation | `test_a_stop_limit_entry_carries_its_trigger_and_a_limit_entry_never_does` | `stop_price=to_tick(trigger, AssetClass.STOCK, "down") if t == "stop_limit" and trigger is not None else No...` (`protect/stocks.py`) | yes | yes |
| Mutation | `test_only_an_exact_gtc_is_gtc` | `return "gtc" if x == "gtc" else "day"` -> `return "gtc" if x != "gtc" else "day"` (`protect/stocks.py`) | yes | yes |
| Mutation | `test_the_stop_leg_is_found_by_role_or_by_a_sell_stop` | `if leg.group_role == "stop_loss" or (leg.side == "sell" and leg.type in ("stop", "stop_limit")):` -> `if l...` (`protect/stocks.py`) | yes | yes |
| Mutation | `test_an_illegal_transition_names_both_states` | `raise IllegalTransition(f"{cur} -> {nxt}")` -> `raise IllegalTransition(None)` (`outbox/machine.py`) | yes | yes |
| Mutation | `test_from_broker_maps_each_status_word_exactly` | `if o.filled_qty > 0 or st == "partially_filled":` -> `if o.filled_qty > 0 and st == "partially_filled":` (`outbox/machine.py`) | yes | yes |
| Mutation | `test_book_sell_books_only_a_growing_cumulative_fill_with_a_price_and_an_id` | `return filled_qty - before` -> `return filled_qty + before` (`oms/trades.py`) | yes | yes |
| Mutation | `test_realised_is_exit_value_less_entry_cost_times_the_multiplier` | `return (self.exit_value - self.avg_entry * self.sold_qty) * self.multiplier` -> `return (self.exit_value +...` (`oms/trades.py`) | yes | yes |
| Mutation | `test_a_trade_file_is_sorted_one_space_json_with_exactly_the_record_s_fields` | `fh.write(json.dumps(_encode(t), indent=1, sort_keys=True))` -> `fh.write(json.dumps(_encode(t), indent=2, ...` (`oms/trades.py`) | yes | yes |
| Mutation | `test_a_lookup_that_finds_the_order_journals_it_as_found_by_lookup` | `self.ob.evidence(leg.cid, o, "LOOKUP")` -> `self.ob.evidence(leg.cid, o, "XXLOOKUPXX")` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_each_404_counts_one_lookup_and_absent_needs_the_window_and_exactly_three` | `if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= WINDOW and leg.lookups >= MIN_LOOKUPS:` ...` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_the_window_runs_from_pending_not_from_the_send` | `since = leg.pending_since or leg.sent_at` -> `since = leg.pending_since and leg.sent_at` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_a_history_search_that_fails_does_not_stop_the_absent_decision` | `return False` -> `return True` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_the_history_search_takes_only_our_id_with_our_terms` | `if o.client_order_id == leg.cid and leg.request.same_terms(o):` -> `if o.client_order_id == leg.cid or leg...` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_due_at_exactly_the_next_time_and_the_minute_s_budget_drops_entries_a_minute_old` | `if nxt is not None and now < nxt:` -> `if nxt is not None and now <= nxt:` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_the_back_off_doubles_per_lookup_capped_at_a_minute_and_absent_legs_wait_a_minute` | `step = 60.0 if leg.state is S.ABSENT else min(2.0 ** max(leg.lookups, 1), 60.0)` -> `step = 61.0 if leg.st...` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_the_sweep_takes_unresolved_legs_and_absent_legs_inside_eight_hours_only` | `if (leg.unresolved or (leg.state is S.ABSENT and now - leg.sent_at < LATE_WATCH)) and self.due(leg):` -> `...` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_journal_fills_sums_the_day_s_legs_and_trade_sells_per_broker_id` | `if leg.broker_id and leg.filled_qty and f"-{day}-" in leg.intent_id:` -> `if leg.broker_id and leg.filled_...` (`reconcile/eod.py`) | yes | yes |
| Mutation | `test_compare_sums_the_broker_s_fills_per_order_and_lists_every_difference_either_way` | `got[f.order_id] += f.qty` -> `got[f.order_id] = f.qty` (`reconcile/eod.py`) | yes | yes |
| Mutation | `test_the_reconcile_block_file_names_the_date_the_count_and_the_code` | `json.dumps({"date": res.date.isoformat(), "mismatches": len(res.mismatches), "code": "RECONCILE_MISMATCH"}...` (`reconcile/eod.py`) | yes | yes |
| Mutation | `test_from_events_sums_optrd_shares_per_symbol_and_skips_what_it_cannot_read` | `if sym and q:` -> `if sym or q:` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_kinds_needs_both_an_exercise_or_assignment_row_and_an_occ_symbol` | `if kind is not None and m is not None:` -> `if kind is not None or m is not None:` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_a_deliveries_file_that_is_not_an_object_reads_as_empty` | `return {str(k): dict(v) for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}` -> `...` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_by_symbol_sums_the_open_deliveries_of_a_symbol` | `out[str(v["symbol"])] = out.get(str(v["symbol"]), 0) + int(v["qty"])` -> `out[str(v["symbol"])] = out.get(...` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_prune_drops_closed_deliveries_only_once_they_are_older_than_thirty_days` | `if v.get("closed") and (today - dt.date.fromisoformat(str(v["date"]))).days > KEEP_CLOSED_DAYS` -> `if v.g...` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_public_keeps_only_the_two_known_kinds_and_the_last_64_entries` | `return out[-64:]` -> `return out[-65:]` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_record_numbers_the_day_s_deliveries_in_order_skipping_what_is_already_recorded` | `n += 1` -> `n += 2` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_save_writes_sorted_json` | `durable_write(data_dir / FILE, json.dumps(known, sort_keys=True))` -> `durable_write(data_dir / FILE, json...` (`reconcile/deliveries.py`) | yes | yes |
| Mutation | `test_a_heartbeat_is_fresh_up_to_and_including_its_maximum_age` | `return t is not None and self.monotonic() - t <= self.max_age_s` -> `return t is not None and self.monoton...` (`kill/controller.py`) | yes | yes |
| Mutation | `test_the_reading_floors_at_no_entries_from_the_gateway_on_a_lost_heartbeat_or_a_halt` | `return KillReading(floor, r.source if r.state is not None else "gateway", r.unreadable)` -> `return KillRe...` (`kill/controller.py`) | yes | yes |
| Mutation | `test_cancel_counts_the_engine_s_working_orders_of_the_kinds_asked_for` | `n += 1` -> `n += 2` (`kill/controller.py`) | yes | yes |
| Mutation | `test_state_one_cancels_the_engine_s_entries_through_the_open_orders_or_the_trade_s_own_leg` | `if t.state == "entering" and t.filled_qty == 0:` -> `if t.state == "entering" and t.filled_qty != 0:` (`kill/controller.py`) | yes | yes |
| Mutation | `test_a_trade_whose_entry_leg_is_gone_from_the_outbox_is_skipped_not_an_error` | `if leg is not None and leg.broker_id and not leg.terminal:` -> `if leg is not None or leg.broker_id and no...` (`kill/controller.py`) | yes | yes |
| Mutation | `test_an_unreadable_kill_file_pages_once_per_engine_and_every_engine_is_still_read` | `self.page("KILL_FILE_UNREADABLE")` -> `self.page("XXKILL_FILE_UNREADABLEXX")` (`kill/controller.py`) | yes | yes |
| Mutation | `test_state_two_cancels_the_engine_s_working_exits_and_state_one_does_not` | `if r.state >= KillState.CANCEL_ALL:` -> `if r.state > KillState.CANCEL_ALL:` (`kill/controller.py`) | yes | yes |
| Mutation | `test_state_three_flattens_every_trade_of_the_engine_with_the_kill_reason` | `self.oms.flatten_isolated(t, "KILL_3", positions, open_orders)` -> `self.oms.flatten_isolated(t, "XXKILL_3...` (`kill/controller.py`) | yes | yes |
| Mutation | `test_an_engine_without_a_kill_state_does_not_stop_the_other_engines_from_being_read` | `continue` -> `break` (`kill/controller.py`) | yes | yes |
| Mutation | `test_a_state_three_sell_that_never_fills_is_cancelled_and_the_stop_goes_back_without_a_page` | `self.oms.flatten_isolated(t, "KILL_3", positions, open_orders)` -> `self.oms.flatten_isolated(t, "KILL_3",...` (`kill/controller.py`) | yes | yes |
| Mutation | `test_quote_codes_at_each_boundary` | `if age < -lim.future_tolerance_s:` -> `if age <= -lim.future_tolerance_s:` (`risk/guard.py`) | yes | yes |
| Mutation | `test_each_entry_check_alone_gives_its_exact_code` | `codes += [f"DISARMED_{c}"[:32] for c in ctx.disarmed_codes]` -> `codes += [f"DISARMED_{c}"[:33] for c in c...` (`risk/guard.py`) | yes | yes |
| Mutation | `test_an_option_on_its_expiry_day_opens_nothing_from_90_minutes_before_the_close` | `if ask.option and ctx.expiry_day and s is not None and ctx.now >= s.close - lim.option_no_open_before_clos...` (`risk/guard.py`) | yes | yes |
| Mutation | `test_no_size_is_reported_when_the_session_is_not_armed` | `sz: Size \| None = None` -> `sz: Size \| None = ""` (`risk/guard.py`) | yes | yes |
| Mutation | `test_sizing_concentration_and_margin_inputs` | `conc_left = arm.max_gross_usd * lim.concentration_fraction - ctx.symbol_usd` -> `conc_left = arm.max_gross...` (`risk/guard.py`) | yes | yes |
| Mutation | `test_exit_codes_for_every_position_sign` | `if position_qty > 0:` -> `if position_qty >= 0:` (`risk/guard.py`) | yes | yes |
| Mutation | `test_a_tripped_latch_is_one_exact_json_file_in_a_new_nested_folder` | `path.parent.mkdir(parents=True, exist_ok=True)` -> `path.parent.mkdir(parents=False, exist_ok=True)` (`risk/latches.py`) | yes | yes |
| Mutation | `test_key_live_compares_a_week_latch_to_the_iso_week_and_any_other_to_the_date` | `return key == week_key(day)` -> `return key != week_key(day)` (`risk/latches.py`) | yes | yes |
| Mutation | `test_active_lists_the_latches_in_force_today` | `names = [*KINDS, *([f"engine:{engine}"] if engine else [])]` -> `names = [*KINDS, *([f"engine:{engine}"] i...` (`risk/latches.py`) | yes | yes |
| Mutation | `test_an_unlistable_latch_folder_is_a_latch_in_force` | `out.append("folder:unreadable")` -> `out.append("FOLDER:UNREADABLE")` (`risk/latches.py`) | yes | yes |
| Mutation | `test_closed_days_reads_every_key_and_value_as_text` | `return {str(k): str(v) for k, v in data.items()}` -> `return {str(k): str(None) for k, v in data.items()}` (`risk/latches.py`) | yes | yes |
| Mutation | `test_record_day_keeps_13_days_back_drops_14_and_writes_sorted_keys` | `keep = {k: v for k, v in days.items() if (day - dt.date.fromisoformat(k)).days < 14}` -> `keep = {k: v for...` (`risk/latches.py`) | yes | yes |
| Mutation | `test_week_pnl_sums_the_iso_weeks_closed_days_plus_today` | `return past + today_pnl` -> `return past - today_pnl` (`risk/latches.py`) | yes | yes |
| Mutation | `test_check_trips_each_latch_at_its_exact_edge` | `if today <= -per_day:` -> `if today < -per_day:` (`risk/latches.py`) | yes | yes |
| Mutation | `test_a_request_round_trips_through_its_json_exactly` | `stop_loss = StopLoss(sp, dec(sl["limit_price"]))` -> `stop_loss = None` (`outbox/store.py`) | yes | yes |
| Mutation | `test_cid_parts_gives_the_intent_and_the_leg_kind` | `return m.group(1), LEG_KINDS[m.group(2)]` -> `return m.group(2), LEG_KINDS[m.group(2)]` (`outbox/store.py`) | yes | yes |
| Mutation | `test_cid_parts_refuses_anything_that_is_not_a_quantdesk_id` | `raise ValueError("not a QuantDesk client order id")` -> `raise ValueError("not a quantdesk client order id")` (`outbox/store.py`) | yes | yes |
| Mutation | `test_sent_writes_the_request_and_refuses_a_second_send_of_the_same_id` | `raise ValueError("a client order id is sent once")` -> `raise ValueError("XXa client order id is sent once...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_a_send_the_journal_cannot_record_is_dropped_only_when_it_must_be_journalled` | `self._write(leg, "sent", must=True, raw=request_json(kind, req, requested_by))` -> `self._write(leg, "sent...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_each_outbox_step_writes_its_exact_record` | `self._write(leg, "pending_unresolved", reason_code="NOT_FOUND_AFTER_TIMEOUT")` -> `self._write(leg, "pendi...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_evidence_books_partial_fills_then_the_fill_with_the_last_known_price` | `self._write(leg, ev, order=o, avg_price=float(leg.avg_price), qty_filled=leg.filled_qty)` -> `self._write(...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_evidence_calls_a_full_quantity_a_fill_even_before_the_status_says_filled` | `ev = "fill" if leg.state is S.FILLED or leg.filled_qty >= leg.request.qty else "partial_fill"` -> `ev = "f...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_evidence_journals_an_end_once` | `self._write(leg, "rejected", order=o, reason_code="BROKER_" + leg.state.value.upper())` -> `self._write(le...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_evidence_journals_a_status_change_no_other_record_explains` | `was_unresolved = leg.state in UNRESOLVED or leg.state is S.ABSENT` -> `was_unresolved = leg.state in UNRES...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_evidence_resolves_an_unknown_leg_naming_its_source` | `self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:20])` ...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_evidence_after_absent_reopens_the_leg_as_a_late_find` | `self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:20])` ...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_for_intent_and_next_seq_count_only_the_intents_own_legs` | `return sum(1 for x in self.legs.values() if x.intent_id == intent_id and x.kind == kind)` -> `return sum(2...` (`outbox/store.py`) | yes | yes |
| Mutation | `test_replay_rebuilds_every_leg_from_the_journal` | `leg.pending_since = parse_ts(r["ts"])` -> `leg.pending_since = None` (`outbox/store.py`) | yes | yes |
| Mutation | `test_replayed_maps_each_record_to_its_state` | `return merge(cur, target)` -> `return merge(cur, None)` (`outbox/store.py`) | yes | yes |
| Mutation | `test_replayed_evidence_after_absent_reopens_the_leg` | `if cur is S.ABSENT and target is not S.ABSENT:` -> `if cur is S.ABSENT and target is S.ABSENT:` (`outbox/store.py`) | yes | yes |
| Mutation | `test_create_writes_one_exact_disarm_genesis_record` | `"reason_code": "OWNER",` -> `"reason_code": "XXOWNERXX",` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_a_journal_is_missing_only_when_its_path_holds_nothing` | `self.missing = self.problems == ["missing"] or not path.exists()` -> `self.missing = self.problems == ["mi...` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_a_broken_journal_is_read_leniently_line_by_line` | `for raw in lines[:-1]:  # the part after the last newline is torn (or empty)` -> `for raw in lines[:-2]:  ...` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_a_failed_write_fails_closed_once_and_keeps_every_record_in_the_backlog` | `self._on_failure(why)` -> `self._on_failure(None)` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_append_refuses_an_invalid_document_with_its_contract_name` | `if name is None or contracts.errors(name, dict(doc)):` -> `if name is None and contracts.errors(name, dict...` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_append_returns_the_seq_of_each_record_and_counts_one_per_record` | `return self.seq - 1` -> `return self.seq + 1` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_append_records_the_write_time_in_milliseconds_and_keeps_the_last_100` | `q = self.write_ms.setdefault(engine, collections.deque(maxlen=100))` -> `q = self.write_ms.setdefault(engi...` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_lag_ms_is_the_age_of_the_engines_oldest_waiting_record` | `return max((now - oldest).total_seconds() * 1000, 0.0)` -> `return max((now - oldest).total_seconds() * 10...` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_try_recover_writes_the_backlog_in_order_and_turns_healthy` | `return False` -> `return True` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_try_recover_never_writes_over_a_broken_chain` | `return False  # a missing or broken chain is the owner's to look at, never written over` -> `return True  ...` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_p95_is_the_nearest_rank_value` | `return s[max(-(-len(s) * 95 // 100) - 1, 0)]` -> `return s[max(-(-len(s) * 96 // 100) - 1, 0)]` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_order_event_takes_broker_fields_from_the_order_and_bounds_them` | `"broker_status": status if status is None or len(status) <= 32 else None,` -> `"broker_status": status if ...` (`outbox/journal.py`) | yes | yes |
| Mutation | `test_reject_class_is_funds_only_for_a_403_on_buying_power_else_the_status_or_other` | `if e.status == 403 and "buying power" in str(e).lower():` -> `if e.status == 403 or "buying power" in str(...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_default_sender_polls_twenty_times_a_quarter_second_apart_with_no_deadline_and_empty_caches` | `confirm_polls: int = 20,` -> `confirm_polls: int = 21,` (`oms/sender.py`) | yes | yes |
| Mutation | `test_confirm_terminal_reads_every_poll_and_sleeps_only_between_reads` | `if i < self.confirm_polls - 1:` -> `if i <= self.confirm_polls - 1:` (`oms/sender.py`) | yes | yes |
| Mutation | `test_confirm_terminal_stops_at_the_deadline_unconfirmed_with_the_last_read` | `break  # not confirmed in this poll: the caller treats it as unconfirmed and the next poll goes on` -> `re...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_404_or_a_failed_read_is_never_a_confirmation_and_leaves_no_last_order` | `o = None` -> `o = ""` (`oms/sender.py`) | yes | yes |
| Mutation | `test_an_entry_is_refused_when_its_sent_record_cannot_be_journalled_but_an_exit_still_goes` | `leg = self.ob.sent(kind, intent_id, engine, req, must_journal=entry, requested_by=requested_by)` -> `leg =...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_plain_ack_with_our_terms_makes_the_leg_working_found_by_ack` | `self.ob.evidence(leg.cid, o, "ACK")` -> `self.ob.evidence(leg.cid, o, "XXACKXX")` (`oms/sender.py`) | yes | yes |
| Mutation | `test_an_ack_with_other_terms_is_no_answer_the_leg_is_unknown_and_paged` | `self.page("BROKER_ACK_TERMS_DIFFER")` -> `self.page("XXBROKER_ACK_TERMS_DIFFERXX")` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_local_rate_limit_refuses_the_leg_with_broker_rate_limited` | `self.ob.refused(leg, "BROKER_RATE_LIMITED")` -> `self.ob.refused(leg, "XXBROKER_RATE_LIMITEDXX")` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_4xx_on_an_order_that_was_placed_with_our_terms_is_the_duplicate_not_a_refusal` | `found = self.b.get_by_client_id(leg.cid)` -> `found = self.b.get_by_client_id(None)` (`oms/sender.py`) | yes | yes |
| Mutation | `test_an_entry_refused_with_a_4xx_and_not_found_is_resolved_by_id_and_classed` | `leg.reason = f"BROKER_REJECTED_{e.status or 0}"` -> `leg.reason = f"BROKER_REJECTED_{e.status or 1}"` (`oms/sender.py`) | yes | yes |
| Mutation | `test_an_entry_refused_while_the_duplicate_lookup_fails_is_still_resolved_by_id` | `found = None` -> `found = ""` (`oms/sender.py`) | yes | yes |
| Mutation | `test_an_exit_refused_with_a_4xx_is_refused_with_the_status_in_its_reason` | `self.ob.refused(leg, f"BROKER_REJECTED_{e.status or 0}")` -> `self.ob.refused(leg, f"BROKER_REJECTED_{e.st...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_transport_error_keeps_the_first_32_characters_of_its_text_as_the_reason` | `leg.reason = str(e)[:32]  # "HTTP 429", "ReadTimeout", ...: why the outcome is unknown` -> `leg.reason = s...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_duplicate_id_with_our_terms_is_our_order` | `if found is not None and leg.request.same_terms(found):` -> `if found is None and leg.request.same_terms(f...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_duplicate_id_with_other_terms_is_refused_and_paged` | `self.ob.refused(leg, "DUPLICATE_TERMS_DIFFER")` -> `self.ob.refused(leg, "XXDUPLICATE_TERMS_DIFFERXX")` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_duplicate_id_whose_lookup_fails_leaves_the_leg_unknown` | `found = self.b.get_by_client_id(leg.cid)` -> `found = None` (`oms/sender.py`) | yes | yes |
| Mutation | `test_budget_room_asks_the_brokers_budget_for_protective_room` | `return True if budget is None else bool(budget.room(n, protective=True))` -> `return True if budget is Non...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_orders_last_minute_counts_sends_at_or_after_sixty_seconds_ago` | `cut = time.monotonic() - 60` -> `cut = time.monotonic() - 61` (`oms/sender.py`) | yes | yes |
| Mutation | `test_read_applies_the_order_with_our_terms_as_poll_evidence_and_marks_a_terminal_one_gone` | `self.ob.evidence(leg.cid, o, "POLL")` -> `self.ob.evidence(leg.cid, o, "poll")` (`oms/sender.py`) | yes | yes |
| Mutation | `test_read_of_an_order_with_other_terms_is_not_evidence` | `if o is not None and leg.request.same_terms(o):` -> `if o is not None or leg.request.same_terms(o):` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_streamed_order_is_the_view_until_terminal_then_kept_after_the_next_snapshot` | `self._done[o.id] = o` -> `self._done[o.id] = None` (`oms/sender.py`) | yes | yes |
| Mutation | `test_snapshot_applies_an_order_by_its_client_id_to_a_leg_with_no_broker_id_yet` | `if cid is None and o.client_order_id in self.ob.legs:` -> `if cid is not None and o.client_order_id in sel...` (`oms/sender.py`) | yes | yes |
| Mutation | `test_an_order_under_one_legs_broker_id_with_another_legs_client_id_is_not_evidence` | `cid = self.ob.by_broker_id.get(o.id)` -> `cid = None` (`oms/sender.py`) | yes | yes |
| Mutation | `test_a_streamed_terminal_order_nobody_knows_is_gone_by_its_id` | `self.gone.add(o.id)` -> `self.gone.add(None)` (`oms/sender.py`) | yes | yes |
| Mutation | `test_read_id_keeps_a_terminal_order_and_marks_it_and_its_terminal_legs_gone` | `if statuses.is_terminal(leg.status):` -> `if statuses.is_terminal(None):` (`oms/sender.py`) | yes | yes |
| Mutation | `test_read_id_applies_poll_evidence_to_the_leg_mapped_to_the_broker_id` | `self.ob.evidence(cid, o, "POLL")` -> `self.ob.evidence(cid, o, "XXPOLLXX")` (`oms/sender.py`) | yes | yes |
| Mutation | `test_cancel_marks_the_mapped_leg_cancel_requested_and_reports_whether_the_request_went` | `cid = self.ob.by_broker_id.get(broker_id)` -> `cid = None` (`oms/sender.py`) | yes | yes |
| Mutation | `test_working_orders_that_are_not_ours_are_unknown_and_our_stray_buys_are_cancelled` | `if not statuses.can_fill(o.status):` -> `if not statuses.can_fill(None):` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_a_stray_buy_is_cancelled_at_the_broker` | `if is_ours(o.client_order_id) and o.side == "buy":` -> `if is_ours(None) and o.side == "buy":` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_an_order_with_a_legs_client_id_but_other_terms_is_unknown_leg_evidence` | `rep.codes.append("UNKNOWN_LEG_EVIDENCE")` -> `rep.codes.append("XXUNKNOWN_LEG_EVIDENCEXX")` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_an_order_of_a_known_leg_is_applied_as_reconcile_evidence_and_left_working` | `ob.evidence(leg.cid, o, "RECONCILE")` -> `ob.evidence(leg.cid, o, "XXRECONCILEXX")` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_a_working_buy_of_a_leg_believed_refused_is_cancelled_but_a_sell_is_not` | `if o.side == "buy" and (leg.state.value == "refused" or (t_of is not None and t_of.state == "aborted")):` ...` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_the_working_entry_of_an_aborted_trade_is_cancelled` | `t_of = oms.trades.get(leg.intent_id)` -> `t_of = None` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_an_order_in_a_group_only_an_outbox_leg_knows_is_ours` | `groups = {t.group_id for t in oms.trades.values() if t.group_id} \| {` -> `groups = {t.group_id for t in o...` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_a_foreign_buy_in_our_group_is_neither_unknown_nor_cancelled` | `if is_ours(o.client_order_id) and o.side == "buy":` -> `if is_ours(o.client_order_id) or o.side == "buy":` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_position_findings_at_their_boundaries` | `if p.qty < 0:` -> `if p.qty <= 0:` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_the_trades_of_one_symbol_hold_together` | `held[t.symbol] = held.get(t.symbol, 0) + t.held` -> `held[t.symbol] = held.get(None, 0) + t.held` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_only_our_working_released_sells_count_towards_an_excess` | `and (is_ours(o.client_order_id) or o.id in leg_ids or (o.group_id or "") in groups)` -> `and (is_ours(o.cl...` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_excess_sells_are_cancelled_newest_first_until_the_rest_fits_the_position` | `resting -= o.remaining` -> `resting = o.remaining` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_sells_that_exactly_fit_the_position_need_no_fresh_read_and_cancel_nothing` | `if resting <= have:` -> `if resting < have:` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_a_sell_with_no_submit_time_counts_as_the_oldest` | `key=lambda o: o.submitted_at.isoformat() if o.submitted_at else "",` -> `key=lambda o: o.submitted_at.isof...` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_a_sell_the_fresh_read_shows_done_for_the_day_is_not_resting` | `fresh_ids = {x.id for x in oms.s.b.open_orders() if x.symbol == sym and statuses.can_fill(x.status)}` -> `...` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_the_oto_leg_of_a_live_entry_is_never_cancelled_but_an_older_sell_is` | `continue  # never the OTO leg of a live entry: its own trade's fills are the truth` -> `break  # never the...` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_what_happens_to_the_first_symbol_never_stops_the_next_symbols_cancel` | `continue  # seen once: a lagging position read is not a reason to cancel a stop (E4)` -> `break  # seen on...` (`reconcile/poll.py`) | yes | yes |
| Mutation | `test_an_exit_refused_before_the_stop_is_touched_sends_nothing_and_keeps_the_stop` | `self.note(t, "SELL_BLOCKED")` -> `self.note(t, "XXSELL_BLOCKEDXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_no_bid_is_journalled_on_every_ask_and_paged_once` | `self.note_once(t, "EXIT_NO_BID", note_every=True)  # no bid: nothing to collar off, nothing is sent` -> `s...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_exit_with_no_limit_sells_the_trades_lots_off_the_collared_bid` | `if not q.bid.is_finite() or q.bid <= 0:` -> `if not q.bid.is_finite() or q.bid <= 1:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_filled_exit_closes_the_trade_with_its_reason_or_exit` | `if leg.terminal or leg.state is S.ABSENT:` -> `if leg.terminal and leg.state is S.ABSENT:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_exit_on_a_finished_trade_only_reports_whether_it_is_closed` | `return t.state == "closed"` -> `return t.state != "closed"` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_exit_never_sells_more_than_the_trades_own_lots` | `qty = min(qty, t.held, fresh.qty_available)` -> `qty = min(qty, fresh.qty_available)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stop_filled_since_the_last_poll_closes_the_trade_as_stopped` | `t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False` -> `t.stop_broker_id, t.stop_cid, t.stop_is_l...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stop_filled_behind_a_lagging_position_row_closes_the_trade_as_stopped` | `if pre is None or pre.qty < t.held:` -> `if pre is None or pre.qty <= t.held:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stop_partly_filled_since_the_last_poll_leaves_one_share_that_is_sold` | `cur = self.s.read_id(t.stop_broker_id)` -> `cur = None` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_account_short_of_the_trades_lots_sells_nothing_and_keeps_the_stop` | `cur = None` -> `cur = ""` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unconfirmed_stop_cancel_defers_the_exit_and_holds_the_stop_back_once` | `t.exit_hold_stop = stop_id` -> `t.exit_hold_stop = None` (`oms/manager.py`) | yes | yes |
| Mutation | `test_the_exit_hold_lasts_until_its_instant_and_not_at_it` | `return bool(t.exit_hold_until) and self.now() < dt.datetime.fromisoformat(t.exit_hold_until)` -> `return b...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_failed_fresh_read_after_the_cancel_pages_and_puts_the_stop_back` | `self._tpage(t, "SELL_NO_FRESH_POSITION")` -> `self._tpage(t, "XXSELL_NO_FRESH_POSITIONXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_lot_taken_after_the_cancel_sells_nothing_and_protects_what_is_left` | `self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)` -> `self.protect(t, {...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_position_gone_after_the_cancel_sells_nothing_and_judges_the_stop_on_the_last_view` | `self.protect(t, {**positions, **({t.symbol: fresh} if fresh else {})}, open_orders)` -> `self.protect(t, {...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_exit_of_nothing_sells_nothing_and_puts_the_stop_back` | `self.note(t, "EXIT_NOTHING_AVAILABLE")` -> `self.note(t, "XXEXIT_NOTHING_AVAILABLEXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_partial_exit_rests_the_remainders_stop_before_the_sell_even_close_only` | `req = stop_request(self._cid(t, "protect"), t.symbol, rem, t.asset_class, t.stop_price, t.stop_limit)` -> ...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_remainder_stop_whose_send_is_unresolved_has_no_broker_id_yet` | `t.stop_cid, t.stop_broker_id = sleg.cid, sleg.broker_id or ""` -> `t.stop_cid, t.stop_broker_id = sleg.cid...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_refused_remainder_stop_sends_no_sell` | `self.note(t, "PARTIAL_REMAINDER_STOP_REFUSED")` -> `self.note(t, "XXPARTIAL_REMAINDER_STOP_REFUSEDXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_refused_sell_is_journalled_and_the_third_blocks_further_sells` | `self.note(t, "EXIT_REFUSED_BY_BROKER", leg.reason)` -> `self.note(t, "XXEXIT_REFUSED_BY_BROKERXX", leg.rea...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_working_sell_reaching_its_timeout_is_cancelled_and_the_stop_goes_back` | `if self.now() - sent >= dt.timedelta(seconds=self.cfg.sell_timeout_s):` -> `if self.now() - sent > dt.time...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_working_sell_short_of_its_timeout_is_left_working_at_the_deadline` | `self.note(t, "EXIT_WORKING")` -> `self.note(t, "XXEXIT_WORKINGXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_working_sell_with_no_send_time_is_timed_from_now` | `sent = dt.datetime.fromisoformat(t.exit_sent_at) if t.exit_sent_at else self.now()` -> `sent = dt.datetime...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_working_sell_filled_between_polls_closes_the_trade` | `self.s.read_id(leg.broker_id)` -> `self.s.read_id(None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unresolved_sell_is_resolved_until_its_timeout` | `self.s.resolver.resolve(leg)` -> `self.s.resolver.resolve(None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_sell_cancel_unconfirmed_at_the_timeout_books_its_fills_and_waits` | `self.note(t, "EXIT_CANCEL_UNCONFIRMED")` -> `self.note(t, "XXEXIT_CANCEL_UNCONFIRMEDXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_sell_that_leaves_one_share_reopens_the_trade_with_a_stop_for_it` | `self.sleep(self.cfg.poll_s)` -> `self.sleep(None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_resume_with_no_working_sell_reports_whether_the_trade_is_flat` | `return t.held <= 0` -> `return t.held <= 1` (`oms/manager.py`) | yes | yes |
| Mutation | `test_booking_a_sell_unknown_to_the_outbox_books_nothing` | `if leg is not None and leg.filled_qty and leg.avg_price is not None:` -> `if leg is not None or leg.filled...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_cancel_stop_with_no_stop_is_done_at_once` | `if not t.stop_broker_id:` -> `if t.stop_broker_id:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_cancel_stop_on_a_live_stop_cancels_confirms_and_forgets_it` | `t.stop_broker_id, t.stop_cid, t.stop_is_leg = "", "", False` -> `t.stop_broker_id, t.stop_cid, t.stop_is_l...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_cancel_stop_on_a_stop_already_ended_sends_no_cancel` | `if cur is not None:` -> `if cur is None:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_cancel_stop_unconfirmed_keeps_the_stop` | `ok, o = self.s.confirm_terminal(t.stop_broker_id)` -> `ok, o = None` (`oms/manager.py`) | yes | yes |
| Mutation | `test_cancel_stop_books_a_fill_that_lands_while_the_cancel_is_confirmed` | `if o is not None:` -> `if o is None:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_closed_is_journalled_once_with_the_first_reason` | `if t.state != "closed":` -> `if t.state != "CLOSED":` (`oms/manager.py`) | yes | yes |
| Mutation | `test_note_once_matches_a_prior_note_with_details_on_its_code` | `first = not any(n[1:2] == [code] for n in t.notes)` -> `first = not any(n[1:3] == [code] for n in t.notes)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_move_stop_raises_only_an_open_trades_stop_and_only_upwards` | `if new_stop <= t.stop_price:` -> `if new_stop < t.stop_price:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_deferred_move_keeps_the_highest_stop_asked` | `t.stop_deferred = max(new_stop, t.stop_deferred or Decimal(0))` -> `t.stop_deferred = max(new_stop, t.stop...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_refused_new_stop_puts_the_old_price_back` | `self.note(t, "STOP_MOVE_REFUSED", new_stop)` -> `self.note(t, "stop_move_refused", new_stop)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_new_stop_whose_send_is_unresolved_counts_as_sent` | `if not t.stop_broker_id and not t.stop_cid:` -> `if not t.stop_broker_id or not t.stop_cid:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_lost_stop_is_paged_missing_and_re_rested_for_the_held_lots` | `self.note(t, "PROTECT_MISSING", t.rerests)` -> `self.note(t, "XXPROTECT_MISSINGXX", t.rerests)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_the_re_rested_stop_carries_the_trades_price_and_kind` | `price = max(t.stop_price, t.stop_deferred or Decimal(0))` -> `price = max(t.stop_price, t.stop_deferred or...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stop_known_by_client_id_only_is_found_and_left_resting` | `if sleg is not None and sleg.broker_id:` -> `if sleg is None and sleg.broker_id:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stale_broker_id_is_not_replaced_by_the_client_ids_leg` | `if t.stop_cid and not t.stop_broker_id:` -> `if t.stop_cid or not t.stop_broker_id:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stop_sized_to_the_smaller_of_held_and_the_row_counts_as_protection` | `target = min(t.held, pos_now.qty) if pos_now is not None and pos_now.qty > 0 else t.held` -> `target = min...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stop_being_cancelled_is_waited_for` | `if cur is not None and statuses.can_fill(cur.status) and not statuses.is_resting_protection(cur):` -> `if ...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_wrong_sized_stop_is_cancelled_confirmed_and_rested_for_every_lot` | `ok, o = self.s.confirm_terminal(cur.id)` -> `ok, o = self.s.confirm_terminal(None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_fill_on_the_stop_during_its_cancel_is_booked_before_the_new_stop` | `if o is not None:` -> `if o is None:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_resize_whose_cancel_meets_the_stops_fills_closes_or_rests_the_rest` | `self._book_sell(t, o)` -> `self._book_sell(t, None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unconfirmed_resize_cancel_is_deferred` | `self.note(t, "STOP_RESIZE_DEFERRED")` -> `self.note(t, "XXSTOP_RESIZE_DEFERREDXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_lost_stop_past_max_rerest_or_already_given_up_closes_the_position` | `self.note(t, "PROTECT_GIVEN_UP")` -> `self.note(t, "protect_given_up")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_broker_refusal_counts_toward_giving_up_past_max_rerest` | `self.note(t, "STOP_REFUSED_BY_BROKER", leg.reason)` -> `self.note(t, "XXSTOP_REFUSED_BY_BROKERXX", leg.rea...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_local_rate_limit_is_retried_next_poll_and_never_counted` | `self.note(t, "STOP_RATE_LIMITED")` -> `self.note(t, "XXSTOP_RATE_LIMITEDXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_the_stop_fits_in_the_position_less_other_resting_sells` | `room = max(pos.qty - others, min(pos.qty_available, pos.qty))` -> `room = max(pos.qty + others, min(pos.qt...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_traded_through_stop_limit_is_replaced_by_a_plain_stop_after_ten_seconds` | `if self.now() - dt.datetime.fromisoformat(t.stop_crossed_at) >= STOP_LIMIT_GRACE:` -> `if self.now() - dt....` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stop_limit_back_above_its_stop_clears_the_crossing` | `t.stop_crossed_at = ""` -> `t.stop_crossed_at = "XXXX"` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_give_up_close_is_tried_once_a_minute` | `if last is not None and self.now() - last < GIVE_UP_EVERY:` -> `if last is not None and self.now() - last ...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_trades_page_number_counts_numbered_trades_of_its_own_day_once` | `t.page_no = 1 + sum(1 for x in self.trades.values() if x.date == t.date and x.page_no)` -> `t.page_no = 1 ...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_the_h1_timer_expires_at_exactly_its_seconds` | `if self.now() - started >= dt.timedelta(seconds=self.cfg.h1_timer_s):` -> `if self.now() - started > dt.ti...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_other_resting_sells_count_only_working_unheld_sells_of_the_symbol` | `and o.status != "held"` -> `and o.status == "held"` (`oms/manager.py`) | yes | yes |
| Mutation | `test_the_poll_deadline_is_reached_at_its_instant` | `return self.deadline is not None and self.now() >= self.deadline` -> `return self.deadline is not None and...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_option_trade_reads_its_quote_as_an_option` | `q = self.quotes.quote(t.symbol, t.option)` -> `q = self.quotes.quote(t.symbol, None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_find_looks_only_at_the_engines_active_trades` | `for t in self.active(engine):` -> `for t in self.active(None):` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_entry_refused_at_send_aborts_the_trade_with_entry_refused` | `self.note(t, "ENTRY_REFUSED")` -> `self.note(t, "XXENTRY_REFUSEDXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_book_entry_books_only_when_the_legs_filled_quantity_grew` | `if leg is None or leg.filled_qty <= t.filled_qty:` -> `if leg is None or leg.filled_qty < t.filled_qty:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_sync_entry_without_its_outbox_leg_aborts_the_trade` | `self.note(t, "ENTRY_NOT_IN_OUTBOX")` -> `self.note(t, "XXENTRY_NOT_IN_OUTBOXXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_entry_absent_after_the_window_is_noted_once` | `if t.state != "absent":` -> `if t.state != "XXabsentXX":` (`oms/manager.py`) | yes | yes |
| Mutation | `test_evidence_on_an_absent_trade_reopens_it_as_entering_and_pages` | `self.note(t, "ENTRY_LATE_EVIDENCE")` -> `self.note(t, "XXENTRY_LATE_EVIDENCEXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_refused_entry_leg_without_a_broker_id_is_read_by_client_id_and_ends_unfilled` | `parent = self.s.view(leg.broker_id) if leg.broker_id else self.s.read(leg)` -> `parent = self.s.view(leg.b...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_entry_that_ended_unfilled_aborts_with_the_brokers_status` | `self.note(t, "ENTRY_ENDED_UNFILLED", leg.status or leg.state)` -> `self.note(t, "XXENTRY_ENDED_UNFILLEDXX"...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_the_entrys_group_id_is_taken_only_when_the_trade_has_none` | `if leg.group_id and not t.group_id:` -> `if leg.group_id and t.group_id:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_option_entry_without_a_group_keeps_an_empty_group_id` | `if leg.group_id and not t.group_id:` -> `if leg.group_id or not t.group_id:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_complete_fill_opens_the_trade_on_its_oto_leg` | `self.note(t, "ENTRY_FILLED", t.filled_qty)` -> `self.note(t, "XXENTRY_FILLEDXX", t.filled_qty)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_oto_leg_without_a_group_id_leaves_the_trades_group_id_empty` | `t.stop_broker_id, t.stop_is_leg, t.group_id = sl.id, True, sl.group_id or ""` -> `t.stop_broker_id, t.stop...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_full_quantity_on_a_parent_not_yet_filled_is_handled_as_a_partial` | `if leg.state is S.FILLED and t.filled_qty >= t.qty:` -> `if leg.state is S.FILLED or t.filled_qty >= t.qty:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_filled_stock_entry_whose_parent_cannot_be_read_opens_without_a_stop` | `if not t.option and parent is not None:` -> `if not t.option or parent is not None:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unfilled_entry_is_cancelled_at_exactly_its_ttl` | `if self.now() - sent >= dt.timedelta(seconds=t.ttl_s) and leg.broker_id:` -> `if self.now() - sent > dt.ti...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_entry_without_a_ttl_is_never_cancelled_by_time` | `if t.ttl_s is not None and leg.live:` -> `if t.ttl_s is not None or leg.live:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_ttl_cancel_that_is_not_confirmed_leaves_the_entry_entering` | `if ok and t.filled_qty == 0:` -> `if ok or t.filled_qty == 0:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_fill_found_by_the_ttl_cancel_starts_h1_with_that_fill` | `elif t.filled_qty > 0:` -> `elif t.filled_qty > 1:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_ttl_cancel_confirmed_only_inside_h1_opens_the_trade` | `self._partial(t, leg.broker_id)` -> `self._partial(t, None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_partial_whose_parent_cancel_is_unconfirmed_waits_on_the_h1_timer` | `self.note(t, "H1_PARTIAL_FILL", t.filled_qty, t.qty)` -> `self.note(t, "XXH1_PARTIAL_FILLXX", t.filled_qty...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_partial_whose_cancel_confirms_reads_the_parent_once_more_and_not_its_ended_leg` | `if sl is not None and not statuses.is_terminal(sl.status):` -> `if sl is not None and not statuses.is_term...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_partial_whose_oto_leg_outlives_the_parent_is_not_called_protected` | `if parent is not None:  # the held leg is cancelled with its parent; it must be terminal too` -> `if paren...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_partial_whose_oto_leg_ends_a_moment_later_is_confirmed` | `if not ok2:` -> `if ok2:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_option_partial_has_no_oto_leg_to_confirm` | `if sl is not None and not statuses.is_terminal(sl.status):` -> `if sl is not None or not statuses.is_termi...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_open_trade_keeps_cancelling_its_unended_entry_and_books_its_late_fills` | `self.note(t, "ENTRY_FILL_AFTER_OPEN", t.filled_qty)` -> `self.note(t, "XXENTRY_FILL_AFTER_OPENXX", t.fille...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_parent_completed_after_the_h1_timer_adopts_its_live_oto_leg` | `self.note(t, "OTO_LEG_ADOPTED")` -> `self.note(t, "XXOTO_LEG_ADOPTEDXX")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_completed_parent_that_cannot_be_read_again_adopts_nothing` | `sl = stop_leg(parent) if parent is not None else None` -> `sl = stop_leg(parent) if (parent is not None) o...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_sync_follows_a_working_sell_past_its_timeout_and_puts_the_stop_back` | `self.note(t, "EXIT_WORKING")` -> `self.note(None, "EXIT_WORKING")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_book_sell_legs_books_every_leg_past_gaps_and_failed_reads_then_closes` | `self.note(t, "SELL_FILL_BOOKED", leg.kind, leg.filled_qty)` -> `self.note(t, "XXSELL_FILL_BOOKEDXX", leg.k...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_marks_the_trade_closing_while_it_runs_and_passes_the_requester` | `self._closing.add(t.trade_id)` -> `self._closing.add(None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_isolated_journals_and_pages_the_failures_code` | `code = c if isinstance(c, str) and c else "FLATTEN_FAILED"  # the cause (LEASE_NOT_HELD, ...) when known` ...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_isolated_still_pages_when_the_note_cannot_be_written` | `with contextlib.suppress(Exception):  # an unwritable note must not stop the page or the loop` -> `with co...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_isolated_pages_the_bare_code_when_the_trade_page_fails` | `self.page(code)` -> `self.page(None)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_of_an_unfilled_entry_cancels_it_and_reports_the_trade_done` | `return t.state in ("aborted", "closed")` -> `return t.state not in ("aborted", "closed")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_of_an_absent_entry_waits_without_reading_or_selling` | `if leg is not None and leg.broker_id and not leg.terminal:` -> `if leg is not None and leg.broker_id or no...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_of_an_entry_whose_cancel_is_unconfirmed_starts_no_h1` | `if t.state == "entering" and t.filled_qty > 0:` -> `if t.state == "entering" and t.filled_qty >= 0:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_of_a_partial_entry_retries_h1_and_sells_once_the_cancel_confirms` | `self._partial(t, leg.broker_id if leg is not None and leg.broker_id else "")` -> `self._partial(t, leg.bro...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_flatten_follows_a_working_sell_and_re_protects_after_its_timeout` | `self.note(t, "EXIT_WORKING")` -> `self.note("EXIT_WORKING")` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_option_bid_under_a_dollar_is_still_a_bid` | `if q is not None and q.halt_state != "halted" and (not q.bid.is_finite() or q.bid <= 0):` -> `if q is not ...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_trading_quote_ends_the_unknown_episode_and_sells_at_the_first_collar` | `t.halt_unknown_since = ""  # a confirmed halt or a `trading` reading ends the unknown episode (F1)` -> `t....` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_flatten_without_a_trading_quote_is_deferred_and_paged` | `if not t.flatten_deferred_since:` -> `if t.flatten_deferred_since:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unknown_halt_state_is_bounded_at_exactly_five_minutes` | `self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)` -> `self.no...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unknown_halt_state_is_bounded_at_five_minutes_before_the_close` | `self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)` -> `self.no...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_no_quote_and_no_broker_price_sells_nothing` | `if mark is None or mark <= 0:` -> `if mark is None or mark < 0:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_no_quote_after_the_bound_sells_at_the_widest_collar_off_the_brokers_mark` | `Quote(t.symbol, mark, mark, self.now(), "broker"), self.cfg.flatten_collars_pct[-1], t.asset_class` -> `Qu...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stock_flatten_widens_the_collar_each_attempt_then_sends_a_market_order` | `if n >= len(collars) and halt_unknown_ok and not t.option:` -> `if n >= len(collars) and halt_unknown_ok o...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_option_past_the_ladder_stays_on_the_widest_collar` | `px = collared_sell_price(q, collars[min(n, len(collars) - 1)], t.asset_class)` -> `px = collared_sell_pric...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stock_past_the_ladder_while_unknown_notes_every_time_and_pages_once` | `self.note_once(t, "FLATTEN_LADDER_EXHAUSTED", note_every=True)` -> `self.note_once(t, "FLATTEN_LADDER_EXHA...` (`oms/manager.py`) | yes | yes |
