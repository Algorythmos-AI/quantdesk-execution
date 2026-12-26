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
| N | `test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds` | a failed re-fetch replaces the held calendar with nothing (`gateway.py`) | yes | yes |
| N | `test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds` | a failed re-fetch is not paged (`gateway.py`) | yes | yes |
| N | `test_n_a_kept_calendar_never_stands_in_for_a_day_it_does_not_cover` | a calendar that does not cover today answers the expiry question (`gateway.py`) | yes | yes |
| N | `test_n_a_dne_sweep_on_a_kept_calendar_that_does_not_cover_today_is_a_failed_try` | the sweep reads a calendar that does not cover today (`gateway.py`) | yes | yes |
| N | `test_n_no_calendar_is_invented_when_none_was_ever_fetched` | a failed first fetch is reported as a failed re-fetch (`gateway.py`) | yes | yes |
| N | `test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds` | a poll between two tries reports the calendar as fetched (`gateway.py`) | yes | yes |
| N | `test_n_a_fetched_calendar_that_does_not_cover_today_is_not_paged_as_a_failed_fetch` | a poll between two tries reports a fetch that succeeded as failed (`gateway.py`) | yes | yes |
| N | `test_n_a_fetch_that_left_today_uncovered_is_tried_again_only_after_its_wait` | the calendar is fetched again on every poll (`gateway.py`) | yes | yes |
| N | `test_n_a_minute_of_polls_on_a_kept_calendar_fetches_once_and_refuses_no_read` | the calendar is fetched again on every poll (`gateway.py`) | yes | yes |
| N | `test_n_a_minute_of_polls_on_a_kept_calendar_fetches_once_and_refuses_no_read` | a kept calendar is fetched again every 2 s (`gateway.py`) | yes | yes |
| N | `test_n_a_fetch_that_left_today_uncovered_is_tried_again_only_after_its_wait` | with no calendar held the wait is the kept calendar's (`gateway.py`) | yes | yes |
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
| E5 | `test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_source_has_no_arming` | a poll that leaves the gateway unarmed leaves the armed marker as it found it (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_marker_with_no_gateway_behind_it_at_all_is_gone_after_one_poll` | a poll that leaves the gateway unarmed leaves the armed marker as it found it (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_marker_left_from_before_a_restart_stays_while_the_arm_source_or_the_account_cannot_be_read` | a source that cannot be read takes away the marker of an arming that still stands (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_marker_left_from_before_a_restart_stays_when_the_pre_arm_checks_refuse_a_restore_that_still_stands` | a restore refused for a calendar that could not be read takes the marker away (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_marker_left_from_before_a_restart_stays_while_the_arm_source_or_the_account_cannot_be_read` | an account that cannot be read at the restore takes the marker away (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_unreadable_source_keeps_no_marker_for_an_arming_that_expired_or_was_disarmed` | an arming that has expired keeps the marker while the source cannot be read (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_unreadable_source_keeps_no_marker_for_an_arming_that_expired_or_was_disarmed` | an arming that was disarmed keeps the marker while the source cannot be read (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_restore_that_waits_for_the_first_reconcile_keeps_the_marker_only_for_the_journal_s_own_arming` | another arming refused for an unreconciled view keeps the marker (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_restore_that_waited_and_whose_arming_is_then_withdrawn_loses_the_marker` | an arming the source withdrew still counts as standing (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_restore_that_waited_and_whose_arming_is_then_withdrawn_loses_the_marker` | an arming the source withdrew keeps the marker on the refusal of an earlier poll (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_arming_taken_while_the_lease_store_blips_has_its_marker_at_the_next_poll` | an armed gateway whose marker is missing does not write it at the next poll (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_record_is_invalid` | a poll that leaves the gateway unarmed leaves the armed marker as it found it (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_new_arming_the_pre_arm_checks_refuse_leaves_no_marker` | a poll that leaves the gateway unarmed leaves the armed marker as it found it (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_arming_that_ends_at_its_expiry_takes_the_marker_with_it` | a poll that leaves the gateway unarmed leaves the armed marker as it found it (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_restore_that_passes_keeps_the_marker_on_and_an_armed_gateway_keeps_it_poll_after_poll` | the marker is taken away while a restore waits for the first reconcile (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_restore_that_passes_keeps_the_marker_on_and_an_armed_gateway_keeps_it_poll_after_poll` | the marker is taken away at every poll, armed or not (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_marker_left_from_before_a_restart_stays_while_a_trade_is_open` | the marker is taken away with a trade open (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_gateway_that_disarms_with_a_trade_open_keeps_the_marker_until_the_trade_is_closed` | the marker is taken away with a trade open (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_arming_that_expires_with_a_trade_open_keeps_the_marker` | the marker is taken away with a trade open (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_gateway_that_does_not_hold_the_lease_never_takes_the_marker_away` | a gateway without the lease takes the marker away (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_gateway_on_a_read_only_journal_never_takes_the_marker_away` | a gateway on a read-only journal takes the marker away (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_second_gateway_that_disarms_never_takes_the_serving_one_s_marker` | the marker writer has no guard of its own (`gateway.py`) | yes | yes |
| E5 | `test_e5_the_gateway_that_holds_the_lease_takes_the_marker_away_when_it_disarms` | the marker writer never writes or removes (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_armed_gateway_whose_marker_is_missing_writes_it_again_and_does_not_rewrite_one_that_is_there` | an armed gateway does not write a missing marker again (`gateway.py`) | yes | yes |
| E5 | `test_e5_an_armed_gateway_whose_marker_is_missing_writes_it_again_and_does_not_rewrite_one_that_is_there` | an armed gateway rewrites its marker at every poll (`gateway.py`) | yes | yes |
| E5 | `test_e5_a_restore_with_the_session_s_disarm_leaves_no_marker` | an arming restored with its disarms writes the marker (`gateway.py`) | yes | yes |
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
| E14 | `test_e14_the_0700_read_after_a_friday_holiday_reads_every_date_since_the_previous_session` | the morning read takes only the previous session and today (`jobs.py`) | yes | yes |
| E14 | `test_e14_the_0700_read_refuses_a_previous_session_too_far_back` | the morning read's span is unbounded (`jobs.py`) | yes | yes |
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
| PAGER | `test_pager_check_a_lost_page_turns_entries_off_and_a_good_check_does_not_turn_them_on` | a lost page leaves entries on (`gateway.py`) | yes | yes |
| W2 | `test_page_lost_stays_until_the_next_new_york_day` | a held PAGE_LOST ends at the next clean check (`gateway.py`) | yes | yes |
| W2 | `test_page_lost_stays_until_the_next_new_york_day` | a held PAGE_LOST never ends (`gateway.py`) | yes | yes |
| W2 | `test_page_lost_stays_until_the_next_new_york_day` | the poll never reads the pager (only an entry does) (`gateway.py`) | yes | yes |
| W2 | `test_a_clock_set_back_keeps_the_loss` | a loss dated after today clears (`gateway.py`) | yes | yes |
| W2 | `test_a_clock_set_back_keeps_the_loss` | a new loss writes today over a later held day (`gateway.py`) | yes | yes |
| W2 | `test_a_forward_clock_step_then_correction_holds_again` | a loss cleared by date removes the file (`gateway.py`) | yes | yes |
| W2 | `test_a_job_never_writes_page_lost_json` | a scheduled job writes page-lost.json (`gateway.py`) | yes | yes |
| W3 | `test_no_pager_means_no_entries_and_exits_still_run` | PagerUnavailable from the production check turns nothing off (`gateway.py`) | yes | yes |
| W2 | `test_page_lost_survives_a_gateway_restart` | page-lost.json is not read (`gateway.py`) | yes | yes |
| W2 | `test_a_corrupt_page_lost_file_keeps_entries_off` | an unreadable page-lost.json counts as no loss (`gateway.py`) | yes | yes |
| W3 | `test_no_pager_means_no_entries_and_exits_still_run` | no pager is no check (entries on) (`gateway.py`) | yes | yes |
| W3 | `test_no_pager_means_no_entries_and_exits_still_run` | Pages without a pager checks nothing (`runtime.py`) | yes | yes |
| W2 | `test_page_lost_never_blocks_an_exit` | an entries-off pause refuses exits too (`gateway.py`) | yes | yes |
| W2 | `test_page_lost_never_blocks_an_exit` | an unreadable page-lost.json breaks the poll (`gateway.py`) | yes | yes |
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
| O2 | `test_o2_the_health_document_reads_no_lease_store` | the health document reads the lease store under the lock (`gateway.py`) | yes | yes |
| O2 | `test_o2_the_lease_is_held_up_to_the_end_of_its_local_window_and_not_after` | a lease is held a second past its local window (`lease/lease.py`) | yes | yes |
| O2 | `test_o2_a_lease_taken_by_another_writer_shows_not_held_once_a_store_check_or_a_poll_finds_it` | a lease is held by the clock alone, whatever the store said (`lease/lease.py`) | yes | yes |
| O2 | `test_o2_the_health_document_shows_a_lease_run_out_by_its_own_clock_as_not_held` | a lease is held while a token is, however long ago it was renewed (`lease/lease.py`) | yes | yes |
| O2 | `test_o2_the_health_document_shows_the_lease_not_held_once_a_renewal_fails_and_held_again_after_one_is_granted` | a lease whose renewal failed is still held in the health document (`lease/lease.py`) | yes | yes |
| O2 | `test_o2_a_lease_read_on_a_new_connection_carries_the_statement_timeout` | a new connection runs its first lease read with no statement timeout (`lease/lease.py`) | yes | yes |
| O2 | `test_o2_a_lease_read_on_a_new_connection_carries_the_statement_timeout` | the statement timeout is set after the schema query (`lease/lease.py`) | yes | yes |
| O2 | `test_o2_a_connection_whose_setup_failed_is_not_kept` | a connection is kept before its setup has succeeded (`lease/lease.py`) | yes | yes |
| O2 | `test_o2_a_held_page_is_only_logged_even_with_a_pager` | a held page is fired (`runtime.py`) | yes | yes |
| O2 | `test_o2_the_feed_pages_go_out_at_four_between_the_warnings_and_every_other_page` | a feed page goes out at priority 5 (`gateway.py`) | yes | yes |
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
| O2 | `test_o2_pages_say_a_lapsed_end_and_a_held_page_and_send_warnings_at_three_feed_pages_at_four` | the feed pages go out at the urgent priority (`runtime.py`) | yes | yes |
| O2 | `test_o2_pages_say_a_lapsed_end_and_a_held_page_and_send_warnings_at_three_feed_pages_at_four` | a page that no longer applies is resolved as cleared (`runtime.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again` | a stop is cancelled for an exit with nothing held for what follows (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_close_holds_its_tail_before_the_cancel_and_gives_back_what_it_did_not_use` | an exit's calls are not the trade's own: what it holds is never used (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_reserve_is_all_or_nothing_is_debited_at_once_and_tops_up_to_the_number_asked` | a held call takes no room in its window (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used` | the windows give out the room that trades hold (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used` | a held call that is used is counted nowhere (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used` | a held call that is used still takes held room (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used` | what is given back still takes room (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_of_the_wrong_size_is_kept_when_its_cancel_and_the_new_stop_cannot_be_held` | a stop of the wrong size is cancelled with nothing held for the new one (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls` | what the trade holds is given back while its stop's cancel may still land (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost` | what the trade holds is given back while its stop's cancel may still land (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_what_a_trade_still_holds_goes_back_once_every_lot_is_under_a_stop_it_never_asked_to_cancel` | what a trade holds is kept after every lot is under its stop (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls` | a remainder's stop being cancelled is cancelled again, or noted as deferred, at every poll (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_goes_on_only_while_the_trade_holds_all_that_follows_and_else_the_whole_stop_goes_back` | a partial goes on without the calls that put every lot back under one stop (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls` | a partial goes on without the calls that put every lot back under one stop (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not` | an order just read is looked up again in the same poll (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-40]` | a stop this gateway cancelled is counted as missing, and after four the position is given up (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-58]` | the read-back of a stop that still rests eats into the three calls a resize needs (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-60]` | an exit asked again reads out of the calls held for putting every lot back under one stop (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost` | a cancel that never lands keeps the trade's held calls until the trade closes (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_three_trades_whose_cancels_never_land_give_their_held_calls_back` | three cancels that never land keep nine calls out of the windows (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost` | a cancel is taken as lost on the snapshot, with no fresh read of the stop (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost` | a cancel is taken as lost before its time (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back` | a cancel asked again does not start its wait again (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back` | a fresh read that fails counts as the stop still resting (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back` | a second ask of the same cancel is not counted (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_three_partials_at_once_with_cancels_landing_forty_seconds_apart_keep_the_read_and_the_stop_held` | a cancel asked again takes the call held for the read that learns the cancel landed (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_only_the_trade_s_own_calls_use_what_it_holds_and_each_kind_leaves_what_comes_after_it` | a cancel leaves only the stop's call (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it` | a cancel the broker took is not remembered (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it` | a cancel whose answer was lost is not remembered (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it` | a cancel the broker refused is remembered as asked (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again` | a read or a cancel may take the stop's held call (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_whose_sell_is_refused_ends_with_every_lot_under_a_stop` | a cancel's confirmation is read out of the calls the trade holds (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again` | the stop's own upkeep cannot read its stop out of a held call (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_of_the_wrong_size_is_kept_when_its_cancel_and_the_new_stop_cannot_be_held` | a stop rested again leaves the trade's unused calls held (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first` | a closed trade keeps the calls it held (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_whose_sell_is_refused_ends_with_every_lot_under_a_stop` | a partial holds no more than a whole close (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_entries_that_run_out_of_time_leave_the_next_exit_its_room` | an entry's cancel at its TTL is a protective call (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not` | a lookup is a protective path's own unless its caller says otherwise (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_entries_that_run_out_of_time_leave_the_next_exit_its_room` | an entry's cancel borrows below the floor (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_an_engine_s_cancel_of_its_entry_is_routine_traffic_and_a_kill_s_is_protective` | an engine's cancel of its entry is a protective call (`gateway.py`) | yes | yes |
| P-BUD | `test_pbud_protect_reads_a_stop_that_left_the_open_orders_and_rests_it_again_with_the_routine_window_full` | protect reads its stop as a routine lookup (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_protect_reads_a_stop_that_left_the_open_orders_and_rests_it_again_with_the_routine_window_full` | a sell leg that left the list is read as a routine lookup (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_reserve_is_all_or_nothing_is_debited_at_once_and_tops_up_to_the_number_asked` | a reserve that does not fit holds what does (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_the_adapter_counts_each_call_in_its_window` | a stop's send is counted as a sell's (`broker/alpaca.py`) | yes | yes |
| P-BUD | `test_pbud_an_entry_s_cancel_is_routine_traffic_that_a_cool_down_does_not_hold_back` | an entry's cancel uses the protective window first (`broker/budget.py`) | yes | yes |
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
| F5 | `test_f5_readiness_names_the_account_facts_mismatch` | the shared refusal list (readiness and arming) ignores the account facts (`gateway.py`) | yes | yes |
| W1 | `test_arm_window_check_passes_with_a_live_gateway_holding_the_lease` | the job compares the lease's holder with its own (`jobs.py`) | yes | yes |
| W1 | `test_arm_window_check_passes_with_a_live_gateway_holding_the_lease` | serve never journals its lease (`gateway.py`) | yes | yes |
| W1 | `test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals` | a new fencing token is not journalled (`gateway.py`) | yes | yes |
| W1 | `test_arm_window_check_refuses_when_the_lease_is_expired` | an expired lease row counts as running (`jobs.py`) | yes | yes |
| W1 | `test_arm_window_check_refuses_when_serves_health_is_stale_or_down` | serve's health is not read (`jobs.py`) | yes | yes |
| W1 | `test_arm_window_check_refuses_when_lease_token_disagrees_with_journal` | only the holder is matched with the journal, not the token (`jobs.py`) | yes | yes |
| W1 | `test_arm_window_check_reports_serves_own_reconcile_and_calendar_checks` | serve's own checks are not reported (`jobs.py`) | yes | yes |
| W1 | `test_arm_window_check_refuses_when_health_comes_from_a_process_without_the_lease` | health from a process that does not hold the lease counts (`jobs.py`) | yes | yes |
| W1 | `test_arm_window_check_refuses_when_lease_token_disagrees_with_journal` | the journal's lease record may be another account's (`jobs.py`) | yes | yes |
| W1 | `test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals` | the first lease record counts, not the last (`jobs.py`) | yes | yes |
| W1 | `test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals` | a read-only process appends lease records (`gateway.py`) | yes | yes |
| W1 | `test_a_lease_record_is_written_only_when_the_lease_was_just_granted` | a lease record is written without a granted renewal (`gateway.py`) | yes | yes |
| W1 | `test_a_failed_lease_record_never_runs_before_the_protective_work` | the lease record is appended before the stops, kills and flattens (`gateway.py`) | yes | yes |
| W6 | `test_one_refusal_list_for_09_20_and_arming` | a latch store that cannot be listed is no latch (`gateway.py`) | yes | yes |
| W6 | `test_one_refusal_list_for_09_20_and_arming` | a chain that cannot be checked is a good chain (`gateway.py`) | yes | yes |
| W6 | `test_one_refusal_list_for_09_20_and_arming` | arming skips the shared refusal list (`gateway.py`) | yes | yes |
| W6 | `test_one_refusal_list_for_09_20_and_arming` | the 09:20 check skips the shared refusal list (`jobs.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_whose_stop_is_not_below_its_limit_is_refused_and_nothing_is_sent` | an option stop at or above the entry limit passes (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_stop_at_or_above_the_entry_limit_is_refused` | the stop and the limit are compared as asked, not as sent (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_with_no_stop_is_refused_with_one_code` | an absent stop is also measured against the limit (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent` | an option stop limit above its stop passes (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent` | the entry guard is never shown the stop limit (`gateway.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused` | the stop limit and the stop are compared as asked, not as sent (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused` | a stop limit at its stop is refused (`risk/guard.py`) | yes | yes |
| O1 | `test_o1_a_stop_limit_is_measured_only_with_a_stop_and_only_for_an_option` | a stock entry's stop limit is measured on the option grid (`risk/guard.py`) | yes | yes |
| O1 | `test_to_tick_refuses_a_direction_that_is_not_up_or_down` | an unknown direction rounds down (`broker/ticks.py`) | yes | yes |
| G-D5 | `test_g_d5_an_option_entry_whose_stop_is_at_or_above_the_bid_is_refused_and_nothing_is_sent` | an option stop at or above the bid passes (`risk/guard.py`) | yes | yes |
| G-D5 | `test_g_d5_an_option_entry_stop_at_or_above_the_bid_is_refused` | the stop and the bid are compared as asked, not as sent (`risk/guard.py`) | yes | yes |
| G-D5 | `test_g_d5_a_bid_that_is_not_a_price_never_proves_the_stop_is_below_it` | a bid of zero or less proves the stop below it (`risk/guard.py`) | yes | yes |
| Mutation | `test_the_increment_changes_exactly_at_three_dollars_for_options_and_one_dollar_for_stocks` | `return NICKEL if price < THREE else DIME` -> `return NICKEL if price <= THREE else DIME` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_to_tick_refuses_anything_but_a_positive_finite_decimal_with_one_message` | `if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:` -> `if not isinstance(price, De...` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_to_tick_never_returns_zero_and_rounds_in_the_named_direction` | `if q <= 0:` -> `if q < 0:` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_on_tick_is_the_remainder_against_the_price_s_own_grid` | `return price % increment(price, asset_class) == 0` -> `return price % increment(price, asset_class) != 0` (`broker/ticks.py`) | yes | yes |
| Mutation | `test_a_resting_stop_needs_a_remaining_quantity_of_at_least_one` | `return o.side == "sell" and o.type in ("stop", "stop_limit") and o.status in RESTING and o.remaining > 0` ...` (`broker/statuses.py`) | yes | yes |
| Mutation | `test_expiring_today_takes_only_long_option_positions_of_today_s_expiry` | `if p.asset_class is AssetClass.OPTION and p.qty > 0 and expires_today(p.symbol):` -> `... p.qty >= 0 ...` (`reconcile/expiry.py`) | yes | yes |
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
| Mutation | `test_each_404_counts_one_lookup_and_absent_needs_the_window_and_exactly_three` | `if leg.state is S.PENDING_UNRESOLVED and self.ob.now() - since >= window and leg.lookups >= MIN_LOOKUPS:` ...` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_the_window_runs_from_pending_not_from_the_send` | `since = leg.pending_since or leg.sent_at` -> `since = leg.pending_since and leg.sent_at` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_a_history_search_that_fails_does_not_stop_the_absent_decision` | `return False` -> `return True` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_the_history_search_takes_only_our_id_with_our_terms` | `if o.client_order_id == leg.cid and leg.request.same_terms(o):` -> `if o.client_order_id == leg.cid or leg...` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_due_at_exactly_the_next_time_and_the_minute_s_budget_drops_entries_a_minute_old` | `if nxt is not None and now < nxt:` -> `if nxt is not None and now <= nxt:` (`outbox/resolver.py`) | yes | yes |
| Mutation | `test_the_back_off_doubles_per_lookup_capped_at_a_minute_and_absent_legs_wait_a_minute` | `step = 60.0 if leg.state is S.ABSENT else min(2.0 ** max(tries, 1), 60.0)` -> `step = 61.0 if leg.st...` (`outbox/resolver.py`) | yes | yes |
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
| Mutation | `test_active_lists_the_latches_in_force_today` | `names = [*KINDS, *STANDING, *([f"engine:{engine}"] if engine else [])]` -> `... if (engine) and False ...` (`risk/latches.py`) | yes | yes |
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
| Mutation | `test_evidence_books_partial_fills_then_the_fill_with_the_last_known_price` | `self._write(leg, ev, order=o, avg_price=float(leg.avg_price), qty_filled=leg.filled_qty, raw=wire)` -> `self._write(...` (`outbox/store.py`) | yes | yes |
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
| P-BUD | `test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window` | a close is counted as seven calls (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window` | the floor is not capped at the window (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window` | routine lookups borrow the whole window until an arming is read (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_routine_lookups_with_the_routine_window_full_take_only_what_lies_above_the_floor` | routine lookups may take the whole protective window (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out` | routine lookups may take the whole protective window (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out` | a protective path's lookup is held back by the floor (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out` | the adapter counts every lookup by id as a routine one (`broker/alpaca.py`) | yes | yes |
| P-BUD | `test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out` | the adapter counts every lookup by client id as a routine one (`broker/alpaca.py`) | yes | yes |
| P-BUD | `test_pbud_a_priority_lookup_uses_the_routine_window_first_and_then_every_protective_call` | a priority lookup takes the protective window first (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first` | the floor also holds back protective calls (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first` | a lookup takes the protective window before the routine one (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first` | a lookup may take the last call above an exact floor (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_in_a_cool_down_routine_lookups_are_refused_and_protective_calls_and_their_lookups_go_out` | routine lookups go out in a cool-down (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_in_a_cool_down_routine_lookups_are_refused_and_protective_calls_and_their_lookups_go_out` | a protective path's lookup is refused in a cool-down (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first` | an exit asks for room for three calls only (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first` | the confirmation of a stop's cancel is a routine lookup (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_with_the_routine_window_full_the_sells_of_one_two_and_four_positions_go_out` | the confirmation of a stop's cancel is a routine lookup (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_s_confirmation_is_not_refused_while_routine_lookups_are` | the confirmation of a stop's cancel is a routine lookup (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_adapter_counts_each_call_in_its_window` | the single-position read is a routine call (`broker/alpaca.py`) | yes | yes |
| P-BUD | `test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not` | a lookup of an order that left the open-orders list is a priority one (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not` | the resolver looks every leg up as a routine one (`outbox/resolver.py`) | yes | yes |
| P-BUD | `test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not` | the resolver looks an entry leg up as a priority one (`outbox/resolver.py`) | yes | yes |
| P-BUD | `test_pbud_an_arming_sizes_the_floor_from_its_max_positions_and_never_shrinks_it_under_open_trades` | an arming does not size the floor (`gateway.py`) | yes | yes |
| P-BUD | `test_pbud_an_arming_sizes_the_floor_from_its_max_positions_and_never_shrinks_it_under_open_trades` | a smaller arming shrinks the floor under open trades (`gateway.py`) | yes | yes |
| P-BUD | `test_lookups_never_leave_fewer_protective_calls_than_the_floor` | routine lookups may take the whole protective window (`broker/budget.py`) | yes | yes |
| P-BUD | `test_lookups_never_leave_fewer_protective_calls_than_the_floor` | routine lookups go out in a cool-down (`broker/budget.py`) | yes | yes |
| P-BUD | `test_an_exit_with_no_limit_sells_the_trades_lots_off_the_collared_bid` | an exit asks for room for three calls only (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_read_backs_never_take_the_last_two_protective_calls_so_a_send_always_has_one` | a read-back takes the last protective calls (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_read_backs_never_take_the_last_two_protective_calls_so_a_send_always_has_one` | a routine lookup with no floor takes the last protective calls (`broker/budget.py`) | yes | yes |
| P-BUD | `test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window` | the floor leaves no room for the send reserve (`broker/budget.py`) | yes | yes |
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
| Mutation | `test_a_flatten_without_a_trading_quote_is_deferred_and_paged` | `first = not t.flatten_deferred_since` -> `first = bool(t.flatten_deferred_since)` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unknown_halt_state_is_bounded_at_exactly_five_minutes` | `self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)` -> `self.no...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_unknown_halt_state_is_bounded_at_five_minutes_before_the_close` | `self.now() - since >= FLATTEN_WAIT or (close is not None and self.now() >= close - LAST_CALL)` -> `self.no...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_no_quote_and_no_broker_price_sells_nothing` | `if mark is None or mark <= 0:` -> `if mark is None or mark < 0:` (`oms/manager.py`) | yes | yes |
| Mutation | `test_no_quote_after_the_bound_sells_at_the_widest_collar_off_the_brokers_mark` | `Quote(t.symbol, mark, mark, self.now(), "broker"), self.cfg.flatten_collars_pct[-1], t.asset_class` -> `Qu...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stock_flatten_widens_the_collar_each_attempt_then_sends_a_market_order` | `if n >= len(collars) and halt_unknown_ok and not t.option:` -> `if n >= len(collars) and halt_unknown_ok o...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_an_option_past_the_ladder_stays_on_the_widest_collar` | `px = collared_sell_price(q, collars[min(n, len(collars) - 1)], t.asset_class)` -> `px = collared_sell_pric...` (`oms/manager.py`) | yes | yes |
| Mutation | `test_a_stock_past_the_ladder_while_unknown_notes_every_time_and_pages_once` | `self.note_once(t, "FLATTEN_LADDER_EXHAUSTED", note_every=True)` -> `self.note_once(t, "FLATTEN_LADDER_EXHA...` (`oms/manager.py`) | yes | yes |
| P-CAL | `test_pcal1_an_empty_calendar_answer_is_a_failed_read` | an empty calendar answer is a calendar with no sessions (`broker/alpaca.py`) | yes | yes |
| P-CAL | `test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one` | the broker clock is never held against the calendar (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one` | the broker clock is read for the skew only and not kept (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one` | a contradicted calendar is not paged (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal1_a_clock_read_on_another_day_contradicts_nothing` | a clock read on another day is held against today's calendar (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal1_a_contradicted_calendar_refuses_entries_is_fetched_again_each_minute_and_clears` | a contradicted calendar still answers for today (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal2_a_trade_open_with_no_calendar_for_today_is_paged_once_a_day_while_it_lasts` | a trade open with no calendar is not paged (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal2_a_trade_open_on_a_calendar_that_does_not_cover_today_is_paged_too` | only a missing calendar is paged, not one that does not cover today (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal2_no_calendar_with_no_trade_open_is_not_that_page` | the page does not ask whether a trade is open (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal3_a_held_option_expiring_after_the_calendar_ends_does_not_stop_the_poll` | the sweep asks the calendar about every expiry, unguarded (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal3_an_expiry_the_calendar_cannot_place_is_today_unless_a_later_session_is_held` | an expiry after the calendar's last day is never today (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal4_the_calendar_is_fetched_again_once_each_new_york_day_and_a_failed_fetch_keeps_it` | a calendar that covers today is never fetched again (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal1_a_clock_read_on_another_day_contradicts_nothing` | what the clock showed on another day is held against today's calendar (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal5_the_expiry_job_finds_a_session_the_calendar_lacks_and_fails_loudly_with_an_option_held` | the expiry job does not read the broker clock (`jobs.py`) | yes | yes |
| P-CAL | `test_pcal5_the_expiry_job_finds_a_session_the_calendar_lacks_and_fails_loudly_with_an_option_held` | the sweep trusts a calendar's days though the clock showed a session it lacks (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal5_the_expiry_job_times_itself_off_the_earlier_close_the_clock_shows` | the expiry job does not read the broker clock (`jobs.py`) | yes | yes |
| P-CAL | `test_pcal5_the_expiry_job_times_itself_off_the_earlier_close_the_clock_shows` | a failed clock read stops the job (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten` | another close than the calendar's is not a contradiction (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten` | the protective rules keep the calendar's close (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten` | the protective rules take the clock's close, earlier or not (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten` | another close makes the calendar's days untrusted (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_the_do_not_exercise_sweep_is_timed_off_the_earlier_close_and_names_only_today_s_contracts` | the protective rules keep the calendar's close (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_the_do_not_exercise_sweep_is_timed_off_the_earlier_close_and_names_only_today_s_contracts` | another close makes the calendar's days untrusted (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_of_two_closes_shown_on_one_day_the_earlier_is_kept_and_a_close_not_today_is_none` | the latest close shown replaces an earlier one (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal6_of_two_closes_shown_on_one_day_the_earlier_is_kept_and_a_close_not_today_is_none` | a close not after the reading is kept (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal7_a_contradiction_is_not_cleared_after_the_close_while_the_calendar_is_still_wrong` | a reading after the close takes back what the clock showed (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal8_a_held_calendar_is_fetched_after_the_protective_work_and_a_first_one_before_it` | a held calendar is fetched before the protective work (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal8_a_held_calendar_is_fetched_after_the_protective_work_and_a_first_one_before_it` | a first calendar is fetched after the protective work (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal8_the_calendar_read_has_three_seconds_in_all_and_other_reads_keep_their_own` | the calendar read waits as long as any read (`broker/alpaca.py`) | yes | yes |
| P-CAL | `test_pcal9_the_expiry_rules_and_the_sweep_give_one_answer_when_the_only_later_session_is_the_last_day` | the calendar's last day is not looked at (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal9_the_expiry_rules_and_the_sweep_give_one_answer_when_the_only_later_session_is_the_last_day` | the expiry rules take any expiry after the calendar's last day as today (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal10_no_calendar_since_the_start_is_paged_at_the_first_failed_fetch_and_resolved_by_a_good_one` | no calendar since the start is not paged (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal5_a_calendar_with_no_session_today_is_not_believed_by_the_expiry_job_until_the_clock_is_read` | a calendar with no session today is believed without a clock read (`jobs.py`) | yes | yes |
| P-CAL | `test_pcal5_a_calendar_with_no_session_today_is_not_believed_by_the_expiry_job_until_the_clock_is_read` | the clock is not read again at a retry (`jobs.py`) | yes | yes |
| P-CAL | `test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten` | a clock that cannot be read throws away the view (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten` | a failed clock read is tried again at every poll (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten` | a clock that cannot be read is not paged (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten` | a clock still down is called cleared on a poll whose account read fails (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go` | an entry is accepted while the broker clock cannot be read (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go` | a good read of the broker clock is not kept as one (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_the_last_good_reading_of_the_broker_clock_is_good_for_ninety_seconds` | a good reading of the broker clock never grows old (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_after_this_host_s_wall_clock_is_set_back_the_broker_clock_is_read_again_within_thirty_seconds` | the thirty seconds between reads of the broker clock run on the wall clock (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_a_wall_clock_set_back_is_met_by_the_skew_check_at_the_next_read_and_no_entry_is_accepted` | a wall clock set back puts off the read that would find the skew (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_a_reading_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says[92-True]` | the age of the last good reading runs on the wall clock (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_an_age_that_reads_as_negative_is_stale_and_the_broker_clock_is_read_at_the_next_poll` | an age that reads as negative counts as a young one (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_an_age_that_reads_as_negative_is_stale_and_the_broker_clock_is_read_at_the_next_poll` | a negative time since the last read of the broker clock puts the next read off (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_the_view_of_the_account_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says[12-False-True]` | the age of the view runs on the wall clock (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_the_view_of_the_account_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says[32-False-False]` | the age of the last snapshot runs on the wall clock (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_the_last_good_reading_of_the_broker_clock_is_good_for_ninety_seconds` | a reading of the broker clock is old at ninety seconds (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go` | a failed read of the broker clock leaves entries on (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed` | a reading that finds the market shut is not kept (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed` | a market found shut inside the calendar's session contradicts nothing (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed` | a market found shut does not bring the close forward (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session` | a shut reading before the open or after the close contradicts the calendar (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session` | a shut reading at the calendar's close contradicts it (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session` | a shut reading at the calendar's open does not contradict it (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session` | a later reading of an open market does not take a shut one back (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_clock_down_from_before_the_open_until_after_an_unknown_early_close` | a reading that finds the market shut is not kept (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one` | one shut reading inside the session moves the close, and the book is sold on it (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one` | a shut reading is confirmed at once (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_two_shut_readings_thirty_seconds_apart_flatten` | a shut reading is never confirmed (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed` | a shut reading is never confirmed (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_two_shut_readings_thirty_seconds_apart_flatten` | the confirmed close is the second reading's time (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock` | the same answer read again confirms itself (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock` | a second reading confirms however soon it comes (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock` | the thirty seconds count from the latest shut reading (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_jump_of_this_host_s_clock_with_broker_stamps_close_together_confirms_nothing` | a later stamp, however close, confirms once this host's clock is thirty seconds on (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_host_clock_that_steps_back_does_not_delay_the_confirmation` | the host half of the thirty seconds is measured on the wall clock (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_sweep_opened_again_by_an_open_reading_has_its_whole_retry_window` | a sweep opened again keeps the retry window of the sweep done off the capped close (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one` | a shut reading of an earlier run of them is confirmed by one after an open reading (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading` | a sweep done off a shut-capped close stays done after an open reading (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading` | a sweep done off a shut-capped close is not remembered as such (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading` | a sweep done at its own time is opened again by an open reading (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_a_stale_broker_clock_is_among_the_codes_an_engine_and_the_health_document_show` | an engine is not shown that the broker clock is stale (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal12_a_stale_broker_clock_is_among_the_codes_an_engine_and_the_health_document_show` | the health document has no check of the broker clock (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal14_a_later_fetch_with_a_later_close_for_today_does_not_move_the_close` | a later fetch moves today's close later (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal14_a_later_fetch_with_a_later_close_for_today_does_not_move_the_close` | a session kept for one day answers for the next (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal14_a_later_fetch_with_an_earlier_close_for_today_is_learned` | an earlier close in a later fetch is not learned (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal14_a_later_fetch_without_today_s_session_keeps_the_close_and_allows_no_entry` | a later fetch takes today's session away (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal14_a_later_fetch_without_today_s_session_keeps_the_close_and_allows_no_entry` | two calendars that do not agree about today still allow an entry (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal14_a_fetch_that_does_not_cover_today_never_replaces_a_calendar_that_does` | a fetch that does not cover today replaces a calendar that does (`gateway.py`) | yes | yes |
| P-CAL | `test_pcal15_the_clock_read_has_the_calendar_s_three_seconds` | the clock read waits as long as any other read (`broker/alpaca.py`) | yes | yes |
| P-N2 | `test_pn2_with_no_calendar_every_trade_is_flat_by_the_broker_clocks_close_minus_10_minutes` | with no calendar there is no close (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_with_no_calendar_every_option_is_flat_75_minutes_before_the_broker_clocks_close` | with no calendar there is no close (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close` | the poll's sweep never goes by the date (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close` | on the clock's close every option held is instructed (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close` | a symbol whose expiry cannot be read is passed over (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again` | every refused instruction of a sweep is a page of its own (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_the_job_s_sweep_with_no_calendar_is_still_a_failed_try` | any sweep with no calendar goes by the date (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_the_job_s_sweep_with_no_calendar_is_still_a_failed_try` | a sweep asked to go by the date does so even with today's session in the calendar (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_the_broker_clocks_close_never_allows_an_entry` | a broker clock reading stands in for the calendar (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day` | a shut market's next close is kept (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day` | of two closes the later reading's is kept (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day` | the kept close outlives the New York day (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_clock_that_stops_answering_at_15_40_does_not_cancel_the_session_end_flatten` | with no calendar there is no close (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_clock_that_stops_answering_at_15_40_does_not_cancel_the_session_end_flatten` | a clock that can no longer be read takes the kept close back (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_calendar_with_today_s_session_is_never_replaced_by_the_clock_and_a_calendar_that_answers_ends_it` | the kept close is read even when the calendar has today's session (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_on_the_clock_s_close_a_contract_dated_before_the_next_open_expires_today` | on the clock's close only a contract dated today expires today (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_on_the_clock_s_close_a_contract_dated_before_the_next_open_expires_today` | a contract dated on the next open's day expires today (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_on_the_clock_s_close_a_contract_dated_before_the_next_open_expires_today` | the next open a reading gave outlives the New York day (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again` | a sweep with a refused instruction is done for the day (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again` | a later try instructs again what was already instructed (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again` | nothing is paged as sent until the whole sweep has succeeded (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_do_not_exercise_refused_for_the_whole_retry_window_is_paged_as_a_failed_sweep` | a sweep with a refused instruction is done for the day (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_with_no_reading_of_an_open_market_nothing_is_flattened_on_the_clock` | a shut market's next close is kept (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_reading_before_the_open_gives_no_close_to_act_on` | a shut market's next close is kept (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_the_expiry_job_answers_ok_once_the_poll_s_own_sweep_has_succeeded_today` | the job fails although the poll's own sweep has succeeded (`jobs.py`) | yes | yes |
| P-N2 | `test_pn2_the_expiry_job_answers_ok_once_the_poll_s_own_sweep_has_succeeded_today` | a finished sweep is not marked for the job (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_the_swept_mark_is_written_whole_or_not_at_all` | the swept mark is written in place, a piece at a time (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_sweep_done_off_a_close_only_shut_readings_gave_is_not_marked_as_the_day_s` | a sweep done off a close only shut readings gave is marked for the job as the day's (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_the_expiry_job_answers_ok_once_the_poll_s_own_sweep_has_succeeded_today` | another day's finished sweep counts for today (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_do_not_exercise_refused_for_the_whole_retry_window_is_paged_as_a_failed_sweep` | a sweep given up after the retry window is marked as finished (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_the_job_s_clock_read_is_made_under_the_gateway_lock` | the job's clock read is made without the gateway lock (`gateway.py`) | yes | yes |
| P-N2 | `test_pn2_a_flatten_waiting_on_an_unknown_halt_state_has_its_last_call_five_minutes_before_the_clock_s_close` | with no calendar there is no close (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_a_failed_sweep_is_paged_two_minutes_after_its_first_try_wherever_the_wall_clock_is_set[step0]` | the sweep's retry window runs on the wall clock: set back, the page is late (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_a_failed_sweep_is_paged_two_minutes_after_its_first_try_wherever_the_wall_clock_is_set[step2]` | the sweep's retry window runs on the wall clock: set forward, the tries end early (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_a_sweep_begun_is_tried_again_and_sent_after_the_wall_clock_is_set_back_before_its_time` | a wall clock set back before the sweep's time stops the tries it began (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_a_time_since_the_first_try_that_reads_as_negative_ends_the_tries_and_pages` | a negative time since the first try keeps the sweep trying with no page (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_before_its_time_no_sweep_is_begun_whatever_the_monotonic_clock_reads` | the sweep is begun before its time (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_failed_entitlement_reads_turn_entries_off_ninety_seconds_on_wherever_the_wall_clock_is_set[step1-90-True]` | the entitlement window runs on the wall clock: set back, entries stay on (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_failed_entitlement_reads_turn_entries_off_ninety_seconds_on_wherever_the_wall_clock_is_set[step4-60-False]` | the entitlement window runs on the wall clock: set forward, entries go off early (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_a_time_since_the_first_failed_entitlement_read_that_reads_as_negative_turns_entries_off` | a negative time since the first failed entitlement read leaves entries on (`gateway.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_is_not_taken_as_lost_while_the_exit_still_asks_and_its_repeats_are_refused[90]` | a cancel is taken as lost while the exit still asks and its repeats are refused (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls[True-40]` | a later exit asks for a new stop's cancel without holding its calls (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_move_s_cancel_goes_out_on_a_call_the_trade_holds_when_the_windows_fill_after_its_read` | the stop's cancel in a move is not made on the calls the trade holds (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[0-False]` | the sender cancels a trade's stop with nothing held (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[2-False]` | the sender cancels a trade's stop with one call short of the three (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[3-True]` | the sender holds back a stop whose trade holds exactly the three (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[3-True]` | a stop whose cancel is already out is held back when asked again (`oms/sender.py`) | yes | yes |
| P-BUD | `test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again[0-False]` | a closed trade still counts as the owner of its old stop (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held[5-True]` | reconcile cancels a trade's stop without holding the calls that rest it again (`reconcile/poll.py`) | yes | yes |
| P-BUD | `test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held[5-False]` | a cancel reconcile could not send keeps the calls held for it (`reconcile/poll.py`) | yes | yes |
| P-BUD | `test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held[5-True]` | reconcile's cancel of a trade's stop is not made on the calls the trade holds (`reconcile/poll.py`) | yes | yes |
| P-BUD | `test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held[halt]` | an exit asked into a halt starts the wait of a lost cancel again at every poll (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held[read]` | a position read that failed at the broker starts the wait of a lost cancel again (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held[shortfall]` | an exit for lots the account does not show starts the wait of a lost cancel again (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_cancel_is_not_taken_as_lost_while_the_exit_still_asks_and_its_repeats_are_refused[90]` | an exit held from its cancel by the rate budget does not start the cancel's wait again (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_reconcile_gives_back_only_calls_it_held_itself_for_a_cancel_that_was_not_asked[refused]` | reconcile gives back calls the trade held before it (`reconcile/poll.py`) | yes | yes |
| P-BUD | `test_pbud_reconcile_gives_back_only_calls_it_held_itself_for_a_cancel_that_was_not_asked[lost]` | reconcile gives back the calls held for a cancel whose answer was lost (`reconcile/poll.py`) | yes | yes |
| P-BUD | `test_pbud_a_move_that_sent_no_cancel_gives_back_only_the_calls_it_held_itself[0]` | a move that sent no cancel keeps the calls it held (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_move_that_sent_no_cancel_gives_back_only_the_calls_it_held_itself[4]` | a move that sent no cancel gives back calls the trade held before it (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_move_s_cancel_goes_out_on_a_call_the_trade_holds_when_the_windows_fill_after_its_read` | a move gives back the calls held for a cancel that is out (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_is_moved_only_with_its_cancel_the_read_and_the_new_stop_held[6]` | a stop is moved with room for its cancel but not for the reads around it (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_is_moved_only_with_its_cancel_the_read_and_the_new_stop_held[7]` | a stop is moved without holding its cancel, the read and the new stop first (`oms/manager.py`) | yes | yes |
| P-FRZ | `test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[110.0-exit]` | an exit with no lease held is answered accepted with the lots still held (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[2.0-exit]` | a renewal the store could not be reached for ends the lease this gateway holds (`lease/lease.py`) | yes | yes |
| P-FRZ | `test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[108.0-flatten]` | a renewal the store could not be reached for ends the lease this gateway holds (`lease/lease.py`) | yes | yes |
| P-FRZ | `test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after[110.0-exit]` | a lease that has run out with the store down is still shown as held (`lease/lease.py`) | yes | yes |
| P-FRZ | `test_frz_a_lease_the_store_refuses_ends_this_gateway_s_own_at_once[holder-down]` | a lease the store refused still allows risk reduction while the store is down (`lease/lease.py`) | yes | yes |
| P-FRZ | `test_frz_entries_stay_off_while_the_lease_store_cannot_be_reached` | an entry is sent on a lease the store does not show (`lease/lease.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again` | a stop move held back for the budget is forgotten (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again` | no poll makes a stop move that was held back (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again` | a held-back stop move is noted again at every poll (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_of_two_stop_levels_asked_while_the_move_is_held_back_the_higher_is_the_one_rested[0.75-0.75]` | a higher stop level asked while a move is held back is not taken (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_of_two_stop_levels_asked_while_the_move_is_held_back_the_higher_is_the_one_rested[0.25-0.50]` | a lower stop level asked later takes the place of the remembered one (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_move_held_back_is_dropped_when_the_trade_is_closed[stop_filled]` | a closed trade keeps a stop level remembered (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_waits_while_the_trade_is_exiting` | a remembered stop move cancels the stop of a trade that is exiting (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_whose_cancel_is_out_is_not_asked_again_and_rests_when_it_lands` | a stop whose cancel is out is cancelled again at every poll for the remembered level (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_the_broker_removed_while_its_move_waits_for_the_budget_is_missing` | a stop the broker ended while a move was held back is not paged as missing (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends[True]` | a move's cancel that lands after it was taken as lost is paged as a missing stop (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends[False]` | the stop a move asked to cancel is not kept with the trade (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_the_broker_removed_after_a_move_whose_read_failed_is_missing` | a move that asked no cancel marks the stop as cancelled by this gateway (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends[False]` | the mark of a cancelled stop outlives the stop that rests again (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_move_held_back_is_still_made_after_a_restart` | a stop move held back is forgotten by a new process (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_waits_through_an_exit_s_hold_and_is_made_after_it` | a remembered stop move cancels the stop an exit holds back (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_mark_set_by_a_remembered_move_is_on_disk_and_holds_through_a_restart` | the mark a remembered move sets is not written to the trade's file (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_mark_of_a_lost_cancel_goes_when_the_stop_is_read_resting_again` | the mark of a lost cancel stays on a stop that is read resting again (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_mark_of_a_lost_cancel_goes_when_the_stop_is_read_resting_again` | the mark taken off is left in the trade's file (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_new_process_keeps_the_mark_of_a_cancel_that_is_out_while_the_stop_reads_as_resting` | a new process takes the mark off a stop whose cancel is still out (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_level_at_or_above_the_bid_is_dropped_without_a_cancel[19.40-False]` | a stop is cancelled for a remembered level the market has passed (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_level_at_or_above_the_bid_is_dropped_without_a_cancel[19.50-False]` | a remembered level equal to the bid is still tried (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_with_no_bid_a_remembered_level_is_held_against_the_last_price_known` | with no bid the last price known is not looked at (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_put_back_after_its_cancel_landed_is_not_rested_at_a_level_the_market_has_passed[bid_below]` | a stop put back after its cancel rests at a level the market has passed (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_put_back_after_its_cancel_landed_is_not_rested_at_a_level_the_market_has_passed[none_and_refused]` | a remembered level the broker refuses is tried again and counts towards giving up (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads` | a cancel the broker did not take is followed by its confirmation reads (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_whose_cancel_is_not_taken_waits_longer_each_time` | a remembered stop move is tried at every poll (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_whose_cancel_is_not_taken_waits_longer_each_time` | the wait of a remembered stop move does not grow (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_wait_of_a_remembered_stop_move_is_sixty_seconds_at_most` | the wait of a remembered stop move has no upper end (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_stop_cancels` | refused stop cancels and their reads leave a kill flatten no room (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_is_tried_only_with_room_left_for_a_flatten_of_every_trade[13-False]` | a remembered stop move is tried with no room left for a flatten (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_no_remembered_stop_move_is_tried_for_a_minute_after_a_flatten_was_asked` | a remembered stop move is tried while flattens are asked (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_reads_and_cancels_nothing_while_another_writer_has_the_lease` | a remembered stop move reads for a cancel the lease would refuse (`oms/manager.py`) | yes | yes |
| P-FRZ | `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]` | a protect answered deferred is not kept with the trade (`oms/manager.py`) | yes | yes |
| P-FRZ | `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]` | a remembered level that is dropped leaves its intent waiting (`oms/manager.py`) | yes | yes |
| P-FRZ | `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.99-accepted-codes0]` | a stop rested at the remembered level leaves its intent waiting (`oms/manager.py`) | yes | yes |
| P-FRZ | `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]` | the intent does not show that its stop move was refused later (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.99-accepted-codes0]` | the intent does not show that its stop move was made later (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.40-refused-codes1]` | a protect posted again after its move ended is answered as still held back (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent[19.99-accepted-codes0]` | the intent's view does not show how its move ended (`gateway.py`) | yes | yes |
| P-BUD | `test_pbud_a_quote_with_no_bid_says_nothing_of_whether_the_market_has_reached_the_level` | the middle of a quote with no bid is kept as the last price (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_resize_whose_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads` | a resize reads for the end of a stop whose cancel the broker did not take (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_resize_whose_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads` | a resize whose cancel was not taken keeps its calls held (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_resize_cancels` | a resize whose cancel was not taken is tried again at every poll (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes` | a remembered stop move that waits for the budget is noted once only (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes` | the wait is noted again only after more than five minutes (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes` | the wait is noted at every poll (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once` | a remembered stop move that waits is never paged (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once` | the wait is paged at ten minutes exactly (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once` | the wait is paged at every poll after ten minutes (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once` | the start of a remembered move's wait is not kept (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_remembered_stop_move_is_not_paged_as_waiting_while_its_trade_is_not_open` | a move that waits is paged whatever the trade's state (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_second_wait_of_a_remembered_stop_move_starts_its_ten_minutes_anew` | a second wait keeps the first one's start and page (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_trade_file_with_a_remembered_level_and_no_start_of_its_wait_counts_from_first_sight` | a remembered level with no start of its wait is not given one (`oms/manager.py`) | yes | yes |
| P-FRZ | `test_frz_a_stop_move_that_still_waits_shows_its_level_on_its_intent` | the intent's view does not show the level that waits (`gateway.py`) | yes | yes |
| P-FRZ | `test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[STOP_MOVE_WAITING-3]` | every page is urgent (`runtime.py`) | yes | yes |
| P-FRZ | `test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[STOP_MOVE_WAITING_T12-3]` | a warning about one trade is paged as urgent (`runtime.py`) | yes | yes |
| P-FRZ | `test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[LEASE_LOST-5]` | every page is a warning (`runtime.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_for_fewer_lots_than_held_is_resized_again_within_fifteen_seconds` | a stop for fewer lots than held waits up to a minute for its resize (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_for_more_lots_than_held_waits_up_to_a_minute_between_resizes` | every wrong-size stop is resized within fifteen seconds (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_for_more_lots_than_held_waits_up_to_a_minute_between_resizes` | a stop for more lots than held is taken as one for fewer (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_the_wait_of_a_resize_starts_again_once_the_stop_is_read_at_the_right_size` | the tries of a resize are kept when the stop reads at the right size (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized` | a stop for fewer lots than held that waits is not paged (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized` | it is paged at every try (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized` | its page is not resolved when the stop is the right size again (`oms/manager.py`) | yes | yes |
| P-BUD | `test_pbud_a_trade_closed_while_its_short_stop_waited_has_that_page_resolved` | a close leaves the page of its short stop open (`oms/manager.py`) | yes | yes |
| P-FRZ | `test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent[STOP_UNDERSIZED_T1-3]` | a short stop that waits is paged as urgent (`runtime.py`) | yes | yes |
| P-FRZ | `test_frz_a_page_the_manager_ends_is_resolved_through_the_gateway` | the manager's resolve is not wired to the gateway's (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_429_storm_on_the_stop_is_paged_once_an_episode_and_resolved_each_time` | an order whose outcome is not known is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_send_whose_answer_is_lost_is_paged_once_while_unknown_and_resolved_when_found` | an unknown outcome is paged at every poll and never resolved (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_send_whose_answer_is_lost_is_paged_once_while_unknown_and_resolved_when_found` | an order whose outcome is not known is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_an_order_the_broker_answered_for_is_never_paged_as_unknown` | any open trade is paged as an unknown outcome (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[True]` | a trade stream down for five minutes is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[True]` | a trade stream that is down is paged at every poll and never resolved (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[False]` | a stream that never connected is paged later than five minutes (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back[False]` | a stream is paged before five minutes (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_stream_that_comes_back_inside_five_minutes_is_not_paged_and_the_count_starts_again` | the count goes on over a stream that came back (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_wall_clock_set_back_does_not_put_the_stream_page_off` | the five minutes run on the wall clock (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_calendar_source_unreachable_from_the_start_is_paged_once_and_resolved_when_reached` | no calendar since the start is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_calendar_source_unreachable_at_the_daily_fetch_is_paged_once_and_resolved_when_reached` | a failed daily fetch is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_an_arming_source_that_cannot_be_reached_is_paged_once_and_entries_are_off` | an unreachable arming source is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_an_arming_source_that_cannot_be_reached_is_paged_once_and_entries_are_off` | an unreachable arming source is paged at every poll (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_clock_skew_of_two_seconds_is_let_be_and_just_over_disarms_with_one_page[2.001-True]` | a skew over two seconds does not disarm (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_clock_skew_of_two_seconds_is_let_be_and_just_over_disarms_with_one_page[-2.0-False]` | the skew limit is under two seconds (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_crash_between_the_outbox_write_and_the_send_is_paged_as_unknown_until_it_is_settled` | an order whose outcome is not known is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_start_that_finds_a_position_open_is_paged_once_and_the_position_keeps_its_stop` | a start that finds trades open is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_start_that_finds_a_position_open_is_paged_once_and_the_position_keeps_its_stop` | a start that found trades open is paged at every poll (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_start_with_nothing_open_is_not_paged_as_a_restart_with_trades` | every start is paged as one with trades open (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_store_down_with_a_position_open_and_no_arming_is_paged_too` | a lease that cannot be renewed is paged only under an arming (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_store_down_with_no_arming_and_nothing_open_is_not_paged` | a lease that cannot be renewed is paged with nothing armed and nothing open (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_time_since_the_stream_went_down_that_reads_as_negative_is_paged` | a negative time since the stream went down is taken as under five minutes (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_stop_refused_by_the_local_budget_poll_after_poll_is_paged_once` | a stop refused for the rate limit is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_stop_refused_by_the_local_budget_poll_after_poll_is_paged_once` | a stop refused for the rate limit is paged at every poll (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_second_episode_of_rate_limited_stops_is_paged_again_and_each_is_resolved` | a second episode of rate-limited stops the same day is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_rate_limited_stops_of_several_trades_at_once_are_one_page` | every trade's rate-limited stop is a page of its own (`oms/manager.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_the_rate_limit_page_is_resolved_three_polls_after_the_stop_rests_or_the_trade_closes` | a stop that was sent still counts as rate-limited (`oms/manager.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_the_rate_limit_page_is_resolved_three_polls_after_the_stop_rests_or_the_trade_closes` | a closed trade's rate-limited stop keeps the page unresolved (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_polls_that_cannot_send_the_stop_neither_resolve_nor_repeat_the_rate_limit_page` | a poll with no view of the broker ends the rate-limit page (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_store_that_is_down_is_paged_once_and_the_position_keeps_its_stop` | a lease that cannot be renewed is not paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_store_that_is_down_is_paged_once_and_the_position_keeps_its_stop` | a lease that cannot be renewed is paged at every poll (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_twice_in_a_day_is_paged_twice_and_resolved_each_time` | a second loss of the lease the same day is not paged, and none is resolved (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_an_armed_restart_with_nothing_open_restores_the_arming_with_no_page` | every armed restart is paged as a refused arming (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_restored_arming_refused_for_more_than_the_reconcile_is_paged_at_the_first_poll` | a restore refused for more than the reconcile waits unpaged too (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_restored_arming_still_refused_at_the_second_poll_is_paged_once` | a restore that waited and is still refused is never paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_restored_arming_still_refused_at_the_second_poll_is_paged_once` | the wait for the first reconcile never ends: a refused restore is never paged (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve` | a lost lease is resolved at the first poll that renews it (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve` | good polls are counted across the bad ones between them (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve` | a lost lease is not one of the damped conditions (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_rate_limited_stops_that_come_and_go_every_other_poll_are_one_page` | rate-limited stops are not one of the damped conditions (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[14-False]` | a condition back within thirty minutes of its resolve is paged at once (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[14-False]` | the time of a resolve is not kept (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[14-False]` | a condition that was held back and never paged is resolved (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]` | a condition that came back is never paged while the quiet time runs (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]` | a lost lease that has been back for thirty seconds exactly is still held (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]` | a page held back is not said (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_thirty_minutes_after_the_last_was_resolved_is_paged_at_once[1800-True]` | thirty minutes exactly after its resolve a condition is still held (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_thirty_minutes_after_the_last_was_resolved_is_paged_at_once[1790-False]` | the quiet time after a resolve is under thirty minutes (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_condition_that_is_not_damped_is_resolved_at_the_first_poll_without_it` | a condition that is not damped is never resolved (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lost_lease_is_not_called_cleared_when_the_arming_ends_with_nothing_open` | a lost lease that stops mattering counts as a good poll (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lost_lease_is_not_called_cleared_when_the_arming_ends_with_nothing_open` | a lost lease that stops mattering is said to have cleared (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lost_lease_stays_paged_when_the_arming_ends_with_a_trade_open` | a lost lease with a trade open and no arming is not a condition (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lost_lease_is_cleared_by_a_renewal_after_the_arming_ended` | every end of a damped condition is said to no longer apply (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_the_end_of_a_page_reads_cleared_or_no_longer_applies` | a page that no longer applies reads as cleared (`runtime.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds[15-True]` | a lost lease that is back is held for sixty seconds (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_rate_limited_stops_back_within_thirty_minutes_are_paged_only_once_they_have_lasted_a_minute[30-False]` | rate-limited stops that are back are held for thirty seconds only (`gateway.py`) | yes | yes |
| P-PAGE | `test_chaos_pages_rate_limited_stops_back_within_thirty_minutes_are_paged_only_once_they_have_lasted_a_minute[31-True]` | rate-limited stops back for sixty seconds exactly are still held (`gateway.py`) | yes | yes |
| F14 | `test_f14_the_lease_connection_searches_the_lease_schema` | the lease connection has no search path (`lease/connect.py`) | yes | yes |
| A1 | `test_a1_kill_3_still_sells_a_blocked_trade_once_the_broker_takes_sells` | a blocked trade's flatten sends nothing (`oms/manager.py`) | yes | yes |
| A1 | `test_a1_a_blocked_trade_under_kill_3_sends_one_collared_limit_an_interval_never_a_market` | a blocked trade's flatten sells every poll (`oms/manager.py`) | yes | yes |
| A1 | `test_a1_a_blocked_trade_under_kill_3_sends_one_collared_limit_an_interval_never_a_market` | a blocked stock's flatten climbs to a market order (`oms/manager.py`) | yes | yes |
| A1 | `test_a1_a_sell_the_broker_takes_resets_the_refusal_count` | an accepted sell keeps the refusal count (`oms/manager.py`) | yes | yes |
| A2 | `test_a2_a_lost_stop_send_is_settled_and_the_stop_rests_well_inside_60_s` | a stop's leg waits the entry's 120 s (`outbox/resolver.py`) | yes | yes |
| A2 | `test_a2_absent_legs_watched_for_late_fills_never_hold_a_lost_stop_past_60_s` | ABSENT legs' lookups hold an unresolved stop behind the cap (`outbox/resolver.py`) | yes | yes |
| A2 | `test_a2_a_stop_the_broker_reports_after_absent_is_the_trades_stop_and_kill_3_sells_through_it` | a stop found after ABSENT is left beside the trade (`oms/manager.py`) | yes | yes |
| A1 | `test_a1_a_blocked_trade_sends_nothing_after_the_close_and_its_stop_rests` | a blocked trade's flatten sells after the close (`oms/manager.py`) | yes | yes |
| A1 | `test_a1_a_blocked_try_that_stops_short_of_the_sell_still_waits_its_interval` | a blocked try that sends nothing does not restart the interval (`oms/manager.py`) | yes | yes |
| A2 | `test_a2_a_stop_whose_lookups_answer_429_is_looked_up_no_faster_than_the_cap` | a stop whose lookups get no answer stays outside the cap, with no back-off for the failures (`outbox/resolver.py`) | yes | yes |
| A2 | `test_a2_an_entry_leg_keeps_the_120_s_window` | every leg gets the stop's short window (`outbox/resolver.py`) | yes | yes |
| A4 | `test_a4_an_absent_stop_is_not_working_and_the_unprotected_latch_trips` | an ABSENT stop leg counts as working (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[JOURNAL_FAILURE-journal]` | a dead journal is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[LEASE_NOT_HELD-lease]` | a lease not held is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[BROKER_VIEW_STALE-view]` | a stale broker view is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[RECONCILE_MISMATCH-unknown_position]` | a confirmed position finding is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[BROKER_CLOCK_STALE-clock]` | a stale broker clock is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[CALENDAR_NOT_COVERED-calendar]` | a calendar that does not cover today is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[TRADE_STREAM_DOWN-stream]` | a stream down past 300 s is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[UNPROTECTED_LATCH-latch]` | the unprotected latch is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[POSITION_UNPROTECTED-position]` | a position not protected at the broker is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[ENTITLEMENT_LOST-entitlement]` | lost entitlement is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[PAGE_LOST-page_lost]` | a lost page is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[PAGER_UNAVAILABLE-no_pager]` | no pager is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[PAGER_UNAVAILABLE-no_pager]` | a gateway wired with no pager check is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[PAGER_UNAVAILABLE-pager_unavailable]` | PAGER_UNAVAILABLE in entries_off is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[UNPROTECTED_LATCH-latch_unreadable]` | an unreadable unprotected latch is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_condition_fails_with_its_word[POSITION_UNPROTECTED-position]` | an undersized resting stop counts as protection (`gateway.py`) | yes | yes |
| B1 | `test_fit_broker_view_age_edge[30-True]` | the fit view limit is the 10 s entry limit, not 30 s (`gateway.py`) | yes | yes |
| B1 | `test_fit_trade_stream_down_edge[300-False]` | a stream down is fit however long (`gateway.py`) | yes | yes |
| B1 | `test_a_stream_down_since_a_time_ahead_of_the_clock_is_not_fit` | a stream down since a time ahead of the clock is fit (`gateway.py`) | yes | yes |
| B1 | `test_fit_broker_clock_age_edge[91-False]` | the fit ignores the broker clock (`gateway.py`) | yes | yes |
| B1 | `test_a_position_inside_its_two_poll_latch_is_fit` | a position inside its two-poll latch is unfit (`gateway.py`) | yes | yes |
| B1 | `test_a_latch_exemption_holds_only_while_its_condition_does[state]` | a trade that is not open is not exempt (`gateway.py`) | yes | yes |
| B1 | `test_a_latch_exemption_holds_only_while_its_condition_does[rate_limited]` | a rate-limited stop send is not exempt (`gateway.py`) | yes | yes |
| B1 | `test_a_latch_exemption_holds_only_while_its_condition_does[closing]` | a flatten under way is not exempt (`gateway.py`) | yes | yes |
| B1 | `test_a_latch_exemption_holds_only_while_its_condition_does[working_sell]` | a working exit is not exempt (`gateway.py`) | yes | yes |
| B1 | `test_a_latch_exemption_holds_only_while_its_condition_does[hold_active]` | a stop held back for an exit is not exempt (`gateway.py`) | yes | yes |
| B1 | `test_after_the_close_armed_or_holding_needs_only_the_journal_lease_and_view` | off hours needs the full rule (`gateway.py`) | yes | yes |
| B1 | `test_a_disarmed_holder_before_the_open_needs_the_journal_lease_and_view_only` | before the open needs the full rule (`gateway.py`) | yes | yes |
| B1 | `test_overnight_hold_does_not_fail` | after the close is not off hours (`gateway.py`) | yes | yes |
| B1 | `test_off_hours_edges` | the close itself is still in session (`gateway.py`) | yes | yes |
| B1 | `test_off_hours_edges` | the open itself is off hours (`gateway.py`) | yes | yes |
| B1 | `test_off_hours_edges` | a position held at the close itself is not held after it (`gateway.py`) | yes | yes |
| B1 | `test_overnight_hold_does_not_fail` | the held-after-close page goes out every tick (`jobs.py`) | yes | yes |
| B1 | `test_overnight_hold_does_not_fail` | the held-after-close page goes out at priority 5 (`runtime.py`) | yes | yes |
| B1 | `test_a_disarmed_holder_whose_calendar_is_lost_in_session_gets_the_full_rule` | a day that cannot be told counts as off hours (`gateway.py`) | yes | yes |
| B1 | `test_disarmed_flat_gateway_on_a_weekend_never_fails` | a disarmed flat gateway is watched (`gateway.py`) | yes | yes |
| B1 | `test_disarmed_flat_gateway_on_a_weekend_never_fails` | not watching pings success with the journal down (`jobs.py`) | yes | yes |
| B1 | `test_holding_but_disarmed_still_watched` | holding alone is not watched (`gateway.py`) | yes | yes |
| B1 | `test_a_broker_position_the_oms_does_not_know_is_watched` | holding alone is not watched (`gateway.py`) | yes | yes |
| B1 | `test_a_delivered_position_is_watched` | a broker position with no trade of ours is not holding (`gateway.py`) | yes | yes |
| B1 | `test_a_flat_disarmed_gateway_never_fails_even_if_the_calendar_code_raises` | watching is decided after the close-time code (`gateway.py`) | yes | yes |
| B1 | `test_a_flat_disarmed_gateway_never_fails_even_if_the_calendar_code_raises` | a fit that cannot be read fails even when flat and disarmed (`jobs.py`) | yes | yes |
| B1 | `test_the_ping_never_changes_trading_state` | a fit that cannot be read is fit (`jobs.py`) | yes | yes |
| B1 | `test_the_ping_never_changes_trading_state` | an unfit tick disarms (`jobs.py`) | yes | yes |
| B1 | `test_armed_gateway_with_a_stale_broker_view_sends_fail_within_two_ticks` | unfit pings success (`jobs.py`) | yes | yes |
| B1 | `test_armed_gateway_with_a_stale_broker_view_sends_fail_within_two_ticks` | a fit gateway sends nothing (`jobs.py`) | yes | yes |
| B1 | `test_one_bad_tick_does_not_fail` | one bad tick fails (`jobs.py`) | yes | yes |
| B1 | `test_a_flapping_gateway_fails` | only unfit ticks in a row fail (`jobs.py`) | yes | yes |
| B1 | `test_failing_clears_only_after_two_fit_ticks` | one fit tick clears (`jobs.py`) | yes | yes |
| B1 | `test_failing_clears_only_after_two_fit_ticks` | an unfit tick does not restart the fit run (`jobs.py`) | yes | yes |
| B1 | `test_fit_again_sends_success` | failing never clears (`jobs.py`) | yes | yes |
| B1 | `test_not_watching_starts_the_count_again` | a tick not watching keeps the count (`jobs.py`) | yes | yes |
| B1 | `test_fit_tick_still_publishes_and_logs_a_fault_once_per_class` | a fault is logged every tick (`jobs.py`) | yes | yes |
| B1 | `test_fit_tick_still_publishes_and_logs_a_fault_once_per_class` | a fault in the ping reaches the loop (`jobs.py`) | yes | yes |
| B1 | `test_fit_lock_wait_is_five_seconds` | the lock wait is not five seconds (`jobs.py`) | yes | yes |
| B1 | `test_no_pager_at_all_fails_with_pager_unavailable` | a gateway wired with no pager check is fit (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED` | the shared refusal list never names PAGER_UNVERIFIED (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[missing]` | a check file that cannot be read counts as passed (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[yesterday]` | a check from another day passes (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[dated_tomorrow_stamped_now]` | only a past day is refused (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[ts_on_another_day]` | the check's own time is not held to its New York date (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[ts_ahead_of_the_clock]` | a check stamped ahead of the clock is believed (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[pushover_only]` | one channel is enough (at least one, not both: decision 3) (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[pushover_not_configured]` | a channel that is not configured is not held against arming (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[a_third_channel]` | a check naming other channels passes (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED[wrong_schema]` | any JSON object is read as a check (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_without_pushover_means_arming_is_never_possible` | an absent Pushover arms on Telegram alone (`gateway.py`) | yes | yes |
| A9 | `test_a_malformed_or_half_present_pushover_pair_keeps_telegram_and_refuses_arming` | the serving gateway's own pager without Pushover arms on the check file alone (R1) (`gateway.py`) | yes | yes |
| A9 | `test_the_gateway_is_told_which_channels_its_own_pager_has` | the gateway is told its pager has every channel, whatever it was built with (`runtime.py`) | yes | yes |
| A9 | `test_pager_unverified_is_in_the_one_refusal_list_for_09_20_and_arming` | PAGER_UNVERIFIED only at arming, not at 09:20 (`gateway.py`) | yes | yes |
| A9 | `test_pager_unverified_never_turns_entries_off_or_blocks_an_exit` | an unverified pager turns entries off (`gateway.py`) | yes | yes |
| A9 | `test_pager_unverified_is_not_a_fit_word` | PAGER_UNVERIFIED fails the dead-man ping (`gateway.py`) | yes | yes |
| A9 | `test_pager_check_writes_one_verdict_per_channel_and_spools_nothing` | the pager check flushes the gateway's spool (`jobs.py`) | yes | yes |
| A9 | `test_pager_check_writes_one_verdict_per_channel_and_spools_nothing` | the check's time is not New York's date and UTC with an offset (`jobs.py`) | yes | yes |
| A9 | `test_pager_check_command_builds_no_gateway_and_no_pager` | the pager check runs through runtime.build (a Pager on the gateway's alerts root) (`__main__.py`) | yes | yes |
| A9 | `test_a_later_failed_check_overrides_an_earlier_pass_the_same_day` | a check whose Alerts cannot be built leaves the earlier verdict standing (`jobs.py`) | yes | yes |
| A9 | `test_pager_check_that_cannot_write_its_verdict_fails_and_leaves_no_pass` | an unwritable verdict leaves the morning's pass standing (the earlier verdict is not removed first) (`jobs.py`) | yes | yes |
| A9 | `test_a_pager_check_killed_while_probing_leaves_no_earlier_pass` | the earlier verdict is not removed before the probe (a killed run leaves the morning's pass standing) (`jobs.py`) | yes | yes |
| A9 | `test_a_pager_check_that_cannot_remove_the_old_verdict_exits_1_without_probing` | a verdict that cannot be removed is probed past (`jobs.py`) | yes | yes |
| A9 | `test_durable_remove_removes_a_file_and_passes_when_it_is_already_gone` | a verdict whose folder is gone fails the removal (`risk/latches.py`) | yes | yes |
| A9 | `test_pager_check_a_channel_that_did_not_accept_exits_3` | a failed check exits 0 (the dead-man ping says success) (`jobs.py`) | yes | yes |
| A9 | `test_pager_check_a_probe_that_raises_or_answers_nonsense_is_unreachable` | any word a probe answers is written as its verdict (`jobs.py`) | yes | yes |
| A9 | `test_page_lost_clears_on_a_passing_pager_check_taken_after_the_loss` | a passing check after the loss does not end PAGE_LOST (`gateway.py`) | yes | yes |
| A9 | `test_a_pager_check_from_before_the_loss_never_clears_it` | a check taken at the loss's time ends it (`gateway.py`) | yes | yes |
| A9 | `test_a_pager_check_from_before_the_loss_never_clears_it` | any passing check today ends PAGE_LOST (`gateway.py`) | yes | yes |
| A9 | `test_a_failed_check_after_the_loss_never_clears_it_and_a_later_failure_brings_it_back` | a cleared loss is forgotten (the file is not read again) (`gateway.py`) | yes | yes |
| A9 | `test_a_loss_without_a_readable_time_is_never_cleared_by_a_check` | a loss with no readable time is taken as an old one (`gateway.py`) | yes | yes |
| A9 | `test_a_loss_held_in_memory_only_is_never_cleared_by_a_check` | a loss held only in memory is ended by a check (`gateway.py`) | yes | yes |
| A9 | `test_a_second_loss_after_a_clearing_check_holds_again` | page-lost.json keeps the first loss's time (`gateway.py`) | yes | yes |
| A9 | `test_a_job_pager_never_claims_the_gateway_s_lost_page_marker` | a job's pager shares the gateway's alerts root (and claims its 60 s markers) (`runtime.py`) | yes | yes |
| A9 | `test_a_job_delivers_its_pages_before_it_exits` | a job exits with its pages still queued (`__main__.py`) | yes | yes |
| A9 | `test_a_job_whose_priority_5_page_is_lost_exits_failed` | a job whose priority-5 page was lost exits 0 (`__main__.py`) | yes | yes |
| A9 | `test_a_job_whose_page_is_only_spooled_exits_failed` | a page left in a job's own spool counts as delivered (`runtime.py`) | yes | yes |
| A9 | `test_page_lost_clears_by_check_on_a_sub_second_clock` | the loss is written to the second while memory keeps microseconds (`gateway.py`) | yes | yes |
| A9 | `test_a_second_loss_that_could_not_be_written_is_not_ended_by_a_check_between` | a later loss held only in memory is measured against the file's earlier one (`gateway.py`) | yes | yes |
| A9 | `test_a_check_stamped_ahead_of_the_gateway_clock_never_ends_a_loss` | a check stamped ahead of the clock ends a loss (`gateway.py`) | yes | yes |
| CS | `test_calstale_an_arming_on_a_calendar_not_fetched_today_is_refused` | an arming ignores the calendar's age (`gateway.py`) | yes | yes |
| CS | `test_calstale_a_gateway_that_never_fetched_a_calendar_cannot_be_armed` | an arming ignores the calendar's age (none ever fetched) (`gateway.py`) | yes | yes |
| CS | `test_calstale_a_restarted_gateway_fetches_before_its_arming_is_restored` | a restore after a restart ignores the calendar's age (`gateway.py`) | yes | yes |
| CS | `test_calstale_an_arming_on_a_calendar_not_fetched_today_is_refused` | a kept calendar counts as fetched today (`gateway.py`) | yes | yes |
| CS | `test_calstale_health_reports_the_calendar_fresh_only_when_fetched_today` | health does not report the calendar's age (`gateway.py`) | yes | yes |
| CS | `test_calstale_the_0920_check_refuses_when_serve_holds_a_calendar_not_fetched_today` | the 09:20 check does not read serve's calendar age (`jobs.py`) | yes | yes |
| CS | `test_calstale_the_0920_check_refuses_when_serves_health_lacks_the_check` | a check missing from serve's health passes (`jobs.py`) | yes | yes |
| CS | `test_calstale_a_failed_refetch_after_arming_never_disarms_or_holds_entries_exits_or_the_fit_ping` | the fit-to-manage ping reads the calendar's age (`gateway.py`) | yes | yes |
| CS | `test_calstale_a_failed_refetch_after_arming_never_disarms_or_holds_entries_exits_or_the_fit_ping` | a stale calendar turns entries off mid-session (`gateway.py`) | yes | yes |
| R37 | `test_r37_every_option_sell_goes_out_as_sell_to_close` | option orders go out without a position intent (`broker/alpaca.py`) | yes | yes |
| R37 | `test_r37_every_option_sell_goes_out_as_sell_to_close` | an option sell goes out as an opening (`types.py`) | yes | yes |
| R37 | `test_r37_an_option_buy_goes_out_as_buy_to_open` | an option buy goes out without its intent (`types.py`) | yes | yes |
| R37 | `test_r37_a_stock_order_carries_no_position_intent` | stock orders carry an option's intent (`types.py`) | yes | yes |
| R37 | `test_r37_the_gateway_s_option_entry_stop_and_flatten_all_say_open_or_close` | option orders go out without a position intent (through the gateway) (`broker/alpaca.py`) | yes | yes |
| R37 | `test_r37_a_protective_stop_refused_over_its_intent_is_paged_urgent_and_the_contract_closed` | giving up on a refused stop is not paged (`oms/manager.py`) | yes | yes |
| R37 | `test_r37_exit_sells_refused_over_their_intent_are_journaled_paged_urgent_and_the_stop_kept` | repeated refused sells are not paged (`oms/manager.py`) | yes | yes |
| A9 | `test_every_alerts_the_execution_builds_names_its_role` | the gateway's and the jobs' Pager are built with no role (core 0.3.0: anyone claims at 60 s) (`runtime.py`) | yes | yes |
| A9 | `test_every_alerts_the_execution_builds_names_its_role` | a job's Pager is built under the gateway's role (`runtime.py`) | yes | yes |
| A9 | `test_every_alerts_the_execution_builds_names_its_role` | the 09:05 pager check's Alerts is built with no role (`runtime.py`) | yes | yes |
| A9 | `test_no_alerts_in_src_is_built_without_a_role` | an Alerts is built under src without `owner=` (`runtime.py`) | yes | yes |
| A9 | `test_the_gateway_raises_its_own_lost_priority_5_page_at_60_s` | the gateway's check never asks its Pager for a loss (`runtime.py`) | yes | yes |
| A9 | `test_a_restarted_gateway_raises_its_predecessor_s_lost_page_at_120_s` | the gateway's Alerts has no role (a successor claims its predecessor's marker at 60 s) (`runtime.py`) | yes | yes |
| A9 | `test_a_job_s_lost_page_at_exit_exits_1_counted_once` | a job's Alerts has no role (its Pager's close never counts a spooled page) (`runtime.py`) | yes | yes |
| A9 | `test_a_job_page_spooled_at_close_counts_lost_even_if_the_last_flush_sends_it` | the loss the job's Pager raised at its close is dropped once the last flush empties the spool (`runtime.py`) | yes | yes |
| A9 | `test_a_pager_check_that_cannot_remove_the_old_pass_overwrites_it_with_a_failing_verdict` | an earlier pass that cannot be removed is left standing (`jobs.py`) | yes | yes |
| PH | `test_a_restarted_gateway_takes_no_entry_until_it_has_claimed_and_raised_its_predecessor_s_page` | a restarted gateway takes entries before its predecessor's page is claimed (`gateway.py`) | yes | yes |
| PH | `test_the_predecessor_hold_counts_only_other_instances_markers` | the gateway's own marker counts as a predecessor's (`runtime.py`) | yes | yes |
| PH | `test_the_predecessor_hold_counts_only_other_instances_markers` | a marker that cannot be read is nobody's (`runtime.py`) | yes | yes |
| PH | `test_a_fault_reading_the_markers_holds_entries` | markers that cannot be read hold nothing (`gateway.py`) | yes | yes |
| PH | `test_the_predecessor_hold_never_holds_an_exit_a_stop_or_a_flatten` | the hold also refuses exits and flattens (`gateway.py`) | yes | yes |
| LP | `test_the_lease_outlives_a_predecessor_s_claim_delay` | a lease shorter than the predecessor's claim delay (`lease/lease.py`) | yes | yes |
| LP | `test_serve_never_releases_the_lease_on_stop` | a release that hands the lease over early (`lease/lease.py`) | yes | yes |
| PH | `test_runtime_build_wires_the_predecessor_hold_into_the_gateway` | the serving gateway is built without the hold (`runtime.py`) | yes | yes |
| PH | `test_the_predecessor_hold_never_holds_an_exit_a_stop_or_a_flatten` | the hold turns the fit-to-manage ping unfit (`gateway.py`) | yes | yes |
| PH | `test_the_hold_ends_only_after_a_sweep_that_began_once_the_marker_went_and_hears_its_claim_first` | the hold ends as soon as the marker goes, with no sweep after it (`gateway.py`) | yes | yes |
| PH | `test_the_hold_ends_only_after_a_sweep_that_began_once_the_marker_went_and_hears_its_claim_first` | the hold ends without checking the pager once more (`gateway.py`) | yes | yes |
| PH | `test_the_hold_ends_once_the_predecessor_s_page_is_delivered` | no sweep is ever counted as finished (`runtime.py`) | yes | yes |
| PH | `test_pages_counts_the_real_pager_s_finished_sweeps` | the pager's sweeps are not counted (`runtime.py`) | yes | yes |
| PH | `test_a_hold_that_outlasts_every_claim_is_paged_urgent` | a hold past every claim is silent (`gateway.py`) | yes | yes |
| R37 | `test_r37_every_option_sell_refused_leaves_a_bare_position_paged_urgent_twice` | refused sells (the give-up's flatten included) are not counted (`oms/manager.py`) | yes | yes |
| R37 | `test_r37_every_option_sell_refused_leaves_a_bare_position_paged_urgent_twice` | a given-up protection is not paged (`oms/manager.py`) | yes | yes |
| R37 | `test_r37_every_sent_record_journals_the_intent_the_broker_was_sent` | the sent record does not say the intent sent (`outbox/store.py`) | yes | yes |
| PH | `test_a_gateway_takes_no_entry_before_its_first_full_sweep_even_with_no_marker_left` | a gateway takes entries at its start before a sweep has run (`gateway.py`) | yes | yes |
| JT | `test_expiry_sweep_pages_before_its_timeout_however_many_contracts_expire[one-try-overruns]` | a sweep sends every instruction whatever the time left (`gateway.py`) | yes | yes |
| JT | `test_expiry_sweep_pages_before_its_timeout_however_many_contracts_expire[retries-overrun]` | a retry starts with no time left for it (`jobs.py`) | yes | yes |
| JT | `test_expiry_sweep_budgets_against_the_timeout_jobs_yaml_gives_it` | the budget is not the timeout jobs.yaml gives the job (`jobs.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[day]` | an unreadable day latch is refused as a day loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[week]` | an unreadable week latch is refused as a week loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[correlated]` | an unreadable correlated latch is refused as a correlated loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[stop_slippage]` | an unreadable stop_slippage latch is refused as a stop_slippage loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[engine_gap_hunter]` | an unreadable engine_gap_hunter latch is refused as a engine_gap_hunter loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_folder_refuses_entries_as_a_fault` | an unreadable latch folder is refused as LATCH_FOLDER (`risk/guard.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | a refusal after the disarm no longer says it was a fault (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | an unreadable-latch disarm is not marked a fault (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | the mark is lost at a restart (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | the mark is not written with the disarm (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | a new arming keeps the old mark (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | an unreadable latch disarm is not logged with its files (`gateway.py`) | yes | yes |
| LU | `test_a_loss_latch_disarm_carries_disarmed_latch_alone` | a fault after a loss disarm marks the loss disarm a fault (`gateway.py`) | yes | yes |
| LU | `test_a_loss_latch_and_an_unreadable_one_at_once_disarm_as_a_loss_and_page_the_fault` | a loss latch beside an unreadable one marks the disarm a fault (`gateway.py`) | yes | yes |
| LU | `test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[corrupt]` | a fault mark that cannot be read back counts as a loss (`gateway.py`) | yes | yes |
| LU | `test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[missing]` | a fault mark that cannot be read back counts as a loss (`gateway.py`) | yes | yes |
| LU | `test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[another_arming]` | a fault mark that cannot be read back counts as a loss (`gateway.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | a resting stop is not journalled (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | protected is journalled at every poll (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | a stop found missing is not journalled (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | a missing stop that rests again is not rerested (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_trade_remembers_it_was_protected_across_a_restart` | the trade forgets it was protected (`oms/trades.py`) | yes | yes |
| H4R | `test_h4_evidence_that_cannot_be_written_never_stops_protection[fault0]` | a journal failure in the evidence stops protection (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_protection_events_are_contract_documents_and_not_legs` | evidence is replayed as a step of a leg (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_protection_events_are_contract_documents_and_not_legs` | the broker's client order id of an OTO leg is journalled as ours (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_eod_result_written_every_run` | an OK run writes no result (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_result_written_when_the_run_raises` | a run that raises writes no result (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_result_when_the_broker_cannot_be_read[err1]` | a refused read (401/403) raises out of the reconcile (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_orphans_unreadable_is_null_never_zero` | unreadable orphans are 0 (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_counts_open_orders_the_journal_does_not_hold` | an order of ours by prefix that the journal does not hold is not an orphan (`reconcile/eod.py`) | yes | yes |
| H4R | `test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run` | a result that could not be written is not paged (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run` | a lost result page disarms (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_line_per_page` | a page leaves no line (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_line_per_page` | the ledger claims a channel took the page (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_records_a_loss_and_no_pager` | a lost page leaves no line (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_that_cannot_be_written_never_stops_a_page` | a ledger that cannot be written stops the page (`runtime.py`) | yes | yes |
| H4R | `test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop` | a trade's stop is an orphan (`reconcile/eod.py`) | yes | yes |
| H4R | `test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop` | an OTO leg known only by its group is an orphan (`reconcile/eod.py`) | yes | yes |
| H4R | `test_h4_a_refusal_journals_and_replays_every_code` | the gateway journals only the first code of a refusal (`gateway.py`) | yes | yes |
| H4R | `test_h4_a_refusal_journals_and_replays_every_code` | replay restores only the first code of a refusal (`gateway.py`) | yes | yes |
| H4R | `test_h4_a_legacy_refusal_row_replays_as_its_one_code` | a row without reason_codes replays as no code (`gateway.py`) | yes | yes |
| H4R | `test_h4_order_event_keeps_reason_code_the_first_of_reason_codes` | reason_code is not the first of reason_codes (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_order_event_keeps_reason_code_the_first_of_reason_codes` | reason_codes are not cut to 16 unique codes (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_order_event_keeps_reason_code_the_first_of_reason_codes` | a one-code rejected row carries no reason_codes (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_a_fill_row_carries_the_brokers_filled_at` | a fill row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]` | a cancel_confirmed row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[expired-rejected-expired_at]` | a broker rejected or expired row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]` | raw keeps fields outside the closed list (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]` | raw keeps a nested value under a kept field (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_every_leg_kind_is_told_apart_by_its_client_order_id` | a leg's client order id is not its kind's (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade` | a broker-made stop leg's fill is booked with no journal row (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade` | a broker-made stop leg's partial fill is journaled as a fill (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child` | our own leg's fill is journaled a second time, as a child (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child` | a broker-made order of another group is journaled as this trade's (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade` | a child fill row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first` | a stop that filled before a poll saw it resting gets no protected row (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first` | the protected row written at a fill carries no broker order (no submitted_at) (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first` | the trade does not remember it was protected (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault` | a disarm reason core does not know is LATCH (an explained loss to the scorer) (`gateway.py`) | yes | yes |
| H4R | `test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault` | disarm journals a reason it was given as it is (`gateway.py`) | yes | yes |
| H4R | `test_h4_a_journaled_disarm_reason_core_does_not_know_replays_as_a_fault` | a journaled disarm reason core does not know is restored as it is (`gateway.py`) | yes | yes |
| B1R | `test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read[positions]` | the read waits for the lock however long the poll holds it (`gateway.py`) | yes | yes |
| B1R | `test_b1_with_a_position_open_the_answer_comes_in_time_and_shows_the_stop_kept` | the read waits for the lock however long the poll holds it (a position open) (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_wait_for_the_lock_is_the_hold_that_is_logged_as_slow` | the wait for the lock is a fifth of a second (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_lock_let_go_within_the_wait_is_answered_fresh_not_from_the_kept_state` | the read does not wait for the lock at all: any hold is answered from the kept state (`gateway.py`) | yes | yes |
| B1R | `test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read[account]` | a poll keeps no state for the reads (`gateway.py`) | yes | yes |
| B1R | `test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read[open_orders]` | the kept answer is given under the time it was built at, so its age does not show (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_engines_own_read_under_the_lock_is_kept_too` | an engine's own read under the lock is not kept (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_kept_answer_is_the_last_one_built_under_the_lock_with_only_as_of_new` | the kept answer is given under the time it was built at, so its age does not show (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_kept_answer_after_a_poll_is_the_state_that_poll_ended_with` | a poll keeps no state for the reads (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits` | a kept answer is given however old it is (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits` | the limit of age is 16 s (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits` | an answer exactly 15 s old is not given (`gateway.py`) | yes | yes |
| B1R | `test_b1_with_nothing_kept_the_read_waits_for_the_lock_and_no_answer_is_made_up` | with nothing kept an answer is made up (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_caller_that_changes_its_answer_changes_no_later_one` | the answer handed to a caller is the kept one itself (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_caller_that_changes_its_answer_changes_no_later_one` | a kept answer is handed out with its own lists (`gateway.py`) | yes | yes |
| B1R | `test_b1_an_answer_kept_from_before_a_disarm_is_never_given_after_it` | an answer kept from before a disarm is given after it (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_says_armed_after_a_latch_disarmed` | an answer kept from before a latch disarmed is given after it (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_disarm_drops_the_kept_answers_before_it_takes_its_time` | a disarm takes its time first and drops the kept answers after (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_says_armed_after_a_poll_has_read_the_owners_withdrawal` | the kept answer says armed after a poll has read the withdrawal (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_from_before_an_arming_was_taken_is_given_after_it` | an answer kept before an arming was taken is given after it (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_from_before_an_arming_was_restored_is_given_after_it` | an answer kept before an arming was restored is given after it (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_read_overtaken_by_a_disarm_does_not_give_the_kept_answer_it_had_taken[monotonic]` | a read gives the kept answer it took although it was dropped meanwhile (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_read_overtaken_by_a_disarm_does_not_give_the_kept_answer_it_had_taken[now]` | the read looks again before it reads the clock for the answer's time, not last (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_from_before_a_kill_is_given_once_a_poll_has_read_it` | a kill read by a poll drops no kept answer (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_from_before_a_kill_is_given_once_a_poll_has_read_it` | the kept answers are dropped after the kill is applied, not before (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_poll_that_reads_the_kill_it_knew_keeps_the_kept_answers[0]` | every poll drops the kept answers at its kill step (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_poll_that_reads_the_kill_it_knew_keeps_the_kept_answers[1]` | a kill in force drops the kept answers at every poll (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_kill_file_that_became_unreadable_at_the_same_state_drops_the_kept_answer` | only the kill state is compared, not whether the file could be read (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_kill_for_one_engine_drops_that_engines_kept_answer_only` | a kill for one engine drops every engine's kept answer (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_says_armed_after_the_armings_time_is_over` | a kept answer says armed after the arming's time is over (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_no_answer_says_armed_after_the_armings_time_is_over` | the end of the arming is not kept with the answer (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_kept_answer_is_given_up_to_the_armings_end_and_not_at_it` | a kept answer is still given at the arming's end (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_kept_answer_with_no_arming_has_no_end_and_is_given` | a kept answer with no arming is never given (`gateway.py`) | yes | yes |
| B1R | `test_b1_after_a_poll_that_raised_no_earlier_kept_answer_is_given` | a poll that raised leaves the earlier kept answers (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_after_a_poll_that_raised_no_earlier_kept_answer_is_given` | a poll that raised keeps the state it stopped in (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected[account]` | a poll that raised leaves the earlier kept answers (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected[contracts_ok]` | a poll that raised leaves the earlier kept answers (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected[kill]` | a poll that raised leaves the earlier kept answers (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_publish_beat_keeps_no_answer` | the publish beat keeps each engine's answer (G-2) (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_snapshot_is_built_from_the_gateways_state_never_from_a_kept_answer` | the snapshot is built from a kept answer (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_age_of_a_kept_answer_is_counted_on_the_monotonic_clock_not_the_wall_clock` | the age of a kept answer is taken on the wall clock (G-4) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_hold_of_exactly_two_seconds_is_not_logged_and_a_longer_one_is[2.0-False]` | a hold of exactly 2 s is logged (G-4) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_hold_of_exactly_two_seconds_is_not_logged_and_a_longer_one_is[2.0009765625-True]` | a hold just over 2 s is not logged (`gateway.py`) | yes | yes |
| B1R | `test_b1_an_answer_that_cannot_be_built_at_the_end_of_a_poll_does_not_leave_the_older_one` | an answer that cannot be built leaves the older kept one (G-4) (`gateway.py`) | yes | yes |
| B1R | `test_b1_the_reads_named_in_a_hold_line_are_those_of_its_own_poll` | the view's reads are not counted anew at every poll (G-4) (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_poll_that_raised_still_logs_how_long_it_held_the_lock` | a poll that raised logs no hold (G-4) (`gateway.py`) | yes | yes |
| B1R | `test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it[account]` | a long lock hold is not logged (`gateway.py`) | yes | yes |
| B1R | `test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it[positions]` | the line names the first read, not the slowest (`gateway.py`) | yes | yes |
| B1R | `test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it[open_orders]` | the open-orders read is not timed (`gateway.py`) | yes | yes |
| B1R | `test_b1_new_requirement_a_poll_whose_reads_are_quick_logs_no_lock_hold` | every poll logs a lock hold (`gateway.py`) | yes | yes |
| B1R | `test_b1_a_slow_read_that_fails_is_named_in_the_lock_hold_line[account]` | a read that raises is not timed (`gateway.py`) | yes | yes |
| B1R | `test_b1b_measured_an_owed_stop_rests_in_the_same_poll_after_three_reads_at_the_read_limit` | the protective work of a poll is not done (`gateway.py`) | yes | yes |
| D032 | `test_b1_send_refused_until_verified` | the adapter sends before its account is verified (`broker/alpaca.py`) | yes | yes |
| D032 | `test_d032_startup_mismatch_refuses_every_send_and_is_never_undone` | a refused account is not kept (`broker/alpaca.py`) | yes | yes |
| D032 | `test_d032_startup_mismatch_refuses_every_send_and_is_never_undone` | a later read undoes a refusal (`broker/alpaca.py`) | yes | yes |
| D032 | `test_d032_startup_unreadable_starts_unverified[401]` | a key the host refuses stops the start's tries (`broker/alpaca.py`) | yes | yes |
| D032 | `test_d032_startup_unreadable_starts_unverified[503]` | the start's check is one try (`broker/alpaca.py`) | yes | yes |
| D032 | `test_d032_the_sender_holds_a_send_before_journalling` | an order is journalled and sent while unverified (`oms/sender.py`) | yes | yes |
| D032 | `test_d032_unverified_refuses_every_send` | a cancel is asked while unverified (`oms/sender.py`) | yes | yes |
| D032 | `test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages` | an unverified start takes entries before its first poll (`gateway.py`) | yes | yes |
| D032 | `test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages` | arming passes an unverified account (`gateway.py`) | yes | yes |
| D032 | `test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages` | an unverified poll is not paged (`gateway.py`) | yes | yes |
| D032 | `test_d032_a_refused_account_read_is_no_view_not_a_failed_poll` | a 401 on the account read fails the poll (`gateway.py`) | yes | yes |
| D032 | `test_d032_serve_refuses_to_start_on_a_refused_account` | serve starts on a refused account (`__main__.py`) | yes | yes |
| D032 | `test_d032_serve_starts_unverified_and_exits_when_a_poll_finds_another_account` | a poll that finds another account goes on (`__main__.py`) | yes | yes |
| D032 | `test_b1_expiry_sweep_verifies_first[refused0-paged0]` | the expiry sweep sends without verifying (`__main__.py`) | yes | yes |
| D032 | `test_d032_the_sweeps_budget_counts_the_account_check` | the sweep's budget starts after the account check (`__main__.py`) | yes | yes |
| D032 | `test_d032_an_exit_refused_while_unverified_goes_out_on_a_re_post` | an exit refused while unverified is refused for the session (`gateway.py`) | yes | yes |
| D032 | `test_d032_old_journal_ref_refused` | another account's journal is taken (`runtime.py`) | yes | yes |
| D032 | `test_d032_account_ref_required` | the account ref has a default (`config.py`) | yes | yes |
| D032 | `test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it[2-3-False]` | a trading level above the limit passes (`risk/guard.py`) | yes | yes |
| D032 | `test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it[1-2-False]` | an approved level below the limit passes (`risk/guard.py`) | yes | yes |
| D032 | `test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it[None-2-False]` | an approved level the broker did not send passes (`risk/guard.py`) | yes | yes |
| D032 | `test_b3_an_account_trading_above_level_2_cannot_arm` | the arming's F5 ignores the trading level (`risk/guard.py`) | yes | yes |
| D032 | `test_b3_an_account_approved_at_3_and_trading_at_2_arms` | the approved level must equal the limit (an account approved at 3 cannot arm) (`risk/guard.py`) | yes | yes |
| D032 | `test_d032_no_paper_word_in_src_but_provenance` | the word rule unchecked (`../../scripts/check_no_paper_host.py`) | yes | yes |
| R1 | `test_r1_an_unknown_position_on_one_symbol_then_on_another_is_not_confirmed` | a position finding is confirmed by its code alone (`gateway.py`) | yes | yes |
| R1 | `test_r1_an_unknown_position_on_one_symbol_then_on_another_is_not_confirmed` | an unknown position is reported without its symbol (`reconcile/poll.py`) | yes | yes |
| R1 | `test_r1_a_shortfall_on_one_trade_then_on_another_is_not_confirmed` | a shortfall is reported without its symbol (`reconcile/poll.py`) | yes | yes |
| R1 | `test_r1_a_short_position_on_one_symbol_then_on_another_is_not_confirmed` | a short position is reported without its symbol (`reconcile/poll.py`) | yes | yes |
| R1 | `test_r1_a_finding_that_skips_a_poll_is_not_confirmed_by_its_return` | what earlier views held is added to, not replaced (`gateway.py`) | yes | yes |
| R1 | `test_r1_the_same_finding_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed` | a position finding is never confirmed (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_short_position_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed` | a short position is reported under no finding the gateway can confirm (`reconcile/poll.py`) | yes | yes |
| R1 | `test_r1_a_symbol_seen_twice_is_confirmed_whatever_else_the_second_poll_finds` | a second symbol seen for the first time hides the first (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_shortfall_on_the_same_trade_at_two_polls_in_a_row_is_confirmed` | a shortfall is reported under no finding the gateway can confirm (`reconcile/poll.py`) | yes | yes |
| R1 | `test_r1_a_shortfall_that_stays_on_one_trade_is_confirmed_while_another_trade_lags_once` | a second trade seen short for the first time hides the first (`gateway.py`) | yes | yes |
| R1 | `test_r1_the_bound_is_five_views` | the bound is six views (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_finding_that_moves_between_symbols_is_confirmed_at_the_fifth_view_in_a_row` | a finding that moves between symbols is never confirmed (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_finding_that_moves_between_symbols_is_confirmed_at_the_fifth_view_in_a_row` | the bound is one view later (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view[A_B_clean_repeated]` | a view with no finding starts the count again (G-1) (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view[A_B_A_B_clean_twenty_times]` | a view with no finding starts the count again (G-1) (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view[A_clean_repeated]` | a view with no finding starts the count again (G-1) (`gateway.py`) | yes | yes |
| R1 | `test_r1_four_finding_views_around_a_clean_one_are_not_confirmed_yet` | the fourth finding view confirms (`gateway.py`) | yes | yes |
| R1 | `test_r1_four_clean_views_in_a_row_do_not_start_the_count_again` | four clean views in a row start the count again (`gateway.py`) | yes | yes |
| R1 | `test_r1_five_clean_views_in_a_row_start_the_count_again` | the count never starts again (`gateway.py`) | yes | yes |
| R1 | `test_r1_five_clean_views_in_a_row_start_the_count_again` | six clean views in a row are needed (`gateway.py`) | yes | yes |
| R1 | `test_r1_clean_views_count_towards_the_restart_only_in_a_row` | clean views are counted whether in a row or not (`gateway.py`) | yes | yes |
| R1 | `test_r1_the_count_does_not_start_again_once_it_has_confirmed` | the count starts again after it confirmed (G-4) (`gateway.py`) | yes | yes |
| R1 | `test_r1_the_fifth_view_confirms_its_own_findings_whatever_their_code` | the bound confirms unknown positions only (`gateway.py`) | yes | yes |
| R1 | `test_r1_the_same_symbol_under_another_code_is_a_first_sighting` | a finding is confirmed by symbol whatever the code (G-4) (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_poll_with_no_view_neither_counts_nor_starts_the_count_again` | a poll with no view is counted (`gateway.py`) | yes | yes |
| R1 | `test_r1_a_poll_with_no_view_neither_counts_nor_starts_the_count_again` | a poll with no view starts the count again (`gateway.py`) | yes | yes |
| R1 | `test_r1_the_same_symbol_at_two_views_is_still_confirmed_at_the_second` | only the bound confirms: the same symbol at two views does not (`gateway.py`) | yes | yes |
| R1 | `test_r1_the_same_symbol_twice_is_confirmed_before_the_bound_is_reached` | under the bound nothing is confirmed (`gateway.py`) | yes | yes |
| D032 | `test_d032_account_ref_required_and_equal_to_policy[desk-other]` | a ref the policy does not name starts (`runtime.py`) | yes | yes |
| D032 | `test_d032_paper_policy_builds_paper_host_and_reads_paper_keys[paper-PA0000000042]` | the live key pair is read whatever the policy says (`runtime.py`) | yes | yes |
| D032 | `test_d032_paper_policy_builds_paper_host_and_reads_paper_keys[paper-PA0000000042]` | the adapter is built for live whatever the policy says (`runtime.py`) | yes | yes |
| D032 | `test_d032_arming_env_must_equal_the_policys` | arming is checked against live whatever the policy says (`gateway.py`) | yes | yes |
| D032 | `test_d032_snapshot_carries_env` | the snapshot says live whatever the policy says (`gateway.py`) | yes | yes |
| D032 | `test_d032_page_prefix_paper_only[paper-PAPER: ]` | a paper page without its word (`runtime.py`) | yes | yes |
| D032 | `test_d032_page_prefix_paper_only[live-]` | a live page gains a prefix (`runtime.py`) | yes | yes |
| D032 | `test_d032_env_isolation` | the gateway compares the env (`gateway.py`) | yes | yes |
| D032 | `test_d032_startup_account_check_is_the_policys[paper-PA3VG00001-codes1]` | the adapter's account check is not the owner's policy (`runtime.py`) | yes | yes |
| D032 | `test_d032_f5_not_relaxed_on_paper[multiplier-4]` | F5 skips the multiplier (`risk/guard.py`) | yes | yes |
| D032 | `test_d032_serve_with_a_verified_account_runs` | the trade stream is not built for the adapter's env (`__main__.py`) | yes | yes |
| D032 | `test_d032_a_malformed_policy_refuses_to_start[nested_too_deep]` | a policy fault core does not name crashes the start (`runtime.py`) | yes | yes |
| T1 | `test_t1_a_held_back_exit_posted_again_after_a_restart_goes_out` | an accepted exit that sent nothing is only a duplicate when posted again (`gateway.py`) | yes | yes |
| T1 | `test_guard_t1_an_old_exit_never_sells_a_newer_trade_in_the_same_contract` | an exit posted again takes the open trade of its contract, not its own (`gateway.py`) | yes | yes |
| T1 | `test_guard_t1_an_exit_left_untied_by_a_crash_never_sells_a_newer_trade` | an exit never tied to a trade takes one that was opened after it (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_replaced_exit_never_runs_again` | an exit that a later one replaced runs again (`gateway.py`) | yes | yes |
| T1 | `test_t1_an_error_after_the_sell_went_out_is_not_a_refusal` | an exit whose sell went out is run again (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_exit_sends_nothing_from_the_close_on` | a held exit runs again after the close (`gateway.py`) | yes | yes |
| T1 | `test_t1_an_exit_whose_sell_never_reached_the_broker_has_ended` | an exit whose only sell is absent reads as working (`gateway.py`) | yes | yes |
| T1 | `test_t1_an_exit_refused_then_sent_is_not_refused_again_after_a_restart` | a refusal is read although the sell went out (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_back_exit_is_marked_for_its_costs_once` | every re-post marks the arrival price again (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_exit_goes_out_while_the_calendar_cannot_be_read` | an unreadable calendar reads as the session being over (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_flatten_posted_again_while_held_goes_out_at_the_first_collar` | an engine's flatten held before its sell uses up a collar (`oms/manager.py`) | yes | yes |
| T1 | `test_guard_t1_executions_own_collars_widen_poll_by_poll_also_while_nothing_is_sent` | execution's own collar no longer widens while nothing is sent (`oms/manager.py`) | yes | yes |
| T1 | `test_t1_a_held_exit_leaves_a_record_and_no_refusal_row` | a held exit leaves no record (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_record_that_cannot_be_saved_never_stops_the_exit` | a record that could not be saved stays on the trade and stops its later saves (`gateway.py`) | yes | yes |
| T1 | `test_t1_an_exit_posted_again_while_the_lease_is_away_leaves_one_refusal_row` | every re-post that is refused again writes its row again (`gateway.py`) | yes | yes |
| T2 | `test_guard_t2_a_send_time_ahead_of_the_clock_does_not_shorten_the_wait` | a send time ahead of the clock starts the window (`oms/manager.py`) | yes | yes |
| T2 | `test_t2_the_fill_of_a_sell_sent_just_before_a_crash_closes_its_trade` | a restart does not give an orphan sell back to its trade (`oms/manager.py`) | yes | yes |
| T2 | `test_t2_kill_3_closes_a_trade_whose_sell_was_sent_just_before_a_crash` | the outbox does not tell the OMS that its legs are back (`outbox/store.py`) | yes | yes |
| T2 | `test_t2_a_raised_stop_sent_just_before_a_crash_replaces_the_one_in_the_trades_file` | an orphan stop is linked for its fills, but is not the trade's stop (`oms/manager.py`) | yes | yes |
| T2 | `test_guard_t2_a_sell_the_broker_never_got_leaves_no_trade_without_a_stop` | the window of an orphan leg runs from the new process's first lookup, not from the send (`oms/manager.py`) | yes | yes |
| T1 | `test_t1_the_engines_clock_never_ties_an_old_exit_to_a_newer_trade` | which came first is judged by the engine's clock (`gateway.py`) | yes | yes |
| T1 | `test_t1_an_engine_clock_that_is_behind_never_loses_its_own_trades_exit` | which came first is judged by the engine's clock (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_flatten_posted_again_never_holds_up_another_trades_stop_move` | every post of a held flatten holds up the stop moves of other trades (`oms/manager.py`) | yes | yes |
| T1 | `test_t1_a_refusal_row_is_written_once_a_change_of_codes_and_not_again_after_held_answers` | the last row written is forgotten at a restart (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_exit_sends_do_not_exercise_once_a_trade_and_never_without_the_lease` | every post of a held exit sends do-not-exercise (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_record_that_cannot_be_built_changes_no_answer` | a fault in the record of a held exit reaches the engine (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_exit_sends_nothing_once_executions_own_close_is_due` | a held exit goes in front of execution's own close (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_held_exit_sends_nothing_from_the_close_on` | with no close known a held exit is sent after 16:00 (`gateway.py`) | yes | yes |
| T1 | `test_t1_a_flatten_held_through_many_posts_pages_each_cause_once` | every post of a held flatten pages (`oms/manager.py`) | yes | yes |
| T2 | `test_t2_restarts_that_each_lose_a_stop_never_use_up_the_trades_tries` | a stop a crash kept from the broker counts as a lost one (`oms/manager.py`) | yes | yes |
| T2 | `test_t2_a_lost_order_whose_lookups_get_no_answer_leaves_no_trade_without_a_stop` | a lost order whose lookups get no answer keeps the stop away for as long as they fail (`gateway.py`) | yes | yes |
| T2 | `test_guard_t2_a_failure_while_a_lost_order_is_settled_never_stops_the_poll` | a fault while a lost order is settled ends the poll before any stop is worked (`gateway.py`) | yes | yes |
| T2 | `test_guard_t2_a_stop_the_broker_gave_an_id_was_never_one_that_did_not_arrive` | a stop the broker gave an id counts as one that never arrived (`oms/manager.py`) | yes | yes |
| T2 | `test_t2_a_lost_order_is_settled_only_by_two_views_in_a_row` | one view settles a lost order (`oms/manager.py`) | yes | yes |
| T2 | `test_guard_t2_an_order_the_broker_has_but_does_not_list_is_never_doubled` | lots a hidden order holds are taken as free (`oms/manager.py`) | yes | yes |
| T2 | `test_guard_t2_a_lost_order_of_one_trade_is_judged_with_the_lots_of_every_trade` | the position is held against one trade's lots only (`oms/manager.py`) | yes | yes |
| T2 | `test_t2_a_lost_sell_of_a_part_keeps_the_stop_of_the_rest_and_is_paged` | a lost sell is settled beside the trade's own smaller stop, which is then cancelled (`oms/manager.py`) | yes | yes |
| T2 | `test_guard_t2_a_lost_order_is_not_settled_while_any_sell_works_on_its_contract` | a lost order is settled while a sell works on its contract (`oms/manager.py`) | yes | yes |
| T2 | `test_t2_a_lost_order_with_no_view_of_the_account_sends_nothing_and_says_there_is_no_stop` | the owner is not told that a position has no stop (`oms/manager.py`) | yes | yes |
| T2 | `test_guard_t2_a_lost_sell_is_not_settled_before_its_window_has_passed_since_the_send` | a lost sell is settled before its window has passed (`outbox/resolver.py`) | yes | yes |
| T2 | `test_t2_a_lost_order_the_history_shows_is_booked_and_not_settled_as_lost` | an order the history shows is settled as never arrived (`outbox/resolver.py`) | yes | yes |
| T1 | `test_t1_a_flatten_held_before_a_restart_never_holds_up_another_trades_stop_move_after_it` | the first re-post after a restart holds up the stop moves of other trades (`oms/manager.py`) | yes | yes |
| T1 | `test_guard_t1_an_exit_with_only_a_remainders_stop_that_ended_reads_as_done` | an exit whose legs have ended reads as accepted (`gateway.py`) | yes | yes |
| T1 | `test_guard_t1_a_held_exit_does_not_wait_for_the_close_of_a_trade_given_up` | a held exit waits for the close of a trade given up (`gateway.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | a resting stop is not journalled (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | protected is journalled at every poll (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | a stop found missing is not journalled (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_protected_events_written` | a missing stop that rests again is not rerested (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_trade_remembers_it_was_protected_across_a_restart` | the trade forgets it was protected (`oms/trades.py`) | yes | yes |
| H4R | `test_h4_evidence_that_cannot_be_written_never_stops_protection[fault0]` | a journal failure in the evidence stops protection (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_protection_events_are_contract_documents_and_not_legs` | evidence is replayed as a step of a leg (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_protection_events_are_contract_documents_and_not_legs` | the broker's client order id of an OTO leg is journalled as ours (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_eod_result_written_every_run` | an OK run writes no result (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_result_written_when_the_run_raises` | a run that raises writes no result (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_result_when_the_broker_cannot_be_read[err1]` | a refused read (401/403) raises out of the reconcile (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_orphans_unreadable_is_null_never_zero` | unreadable orphans are 0 (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_counts_open_orders_the_journal_does_not_hold` | an order of ours by prefix that the journal does not hold is not an orphan (`reconcile/eod.py`) | yes | yes |
| H4R | `test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run` | a result that could not be written is not paged (`jobs.py`) | yes | yes |
| H4R | `test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run` | a lost result page disarms (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_line_per_page` | a page leaves no line (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_line_per_page` | the ledger claims a channel took the page (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_records_a_loss_and_no_pager` | a lost page leaves no line (`runtime.py`) | yes | yes |
| H4R | `test_h4_page_ledger_that_cannot_be_written_never_stops_a_page` | a ledger that cannot be written stops the page (`runtime.py`) | yes | yes |
| H4R | `test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop` | a trade's stop is an orphan (`reconcile/eod.py`) | yes | yes |
| H4R | `test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop` | an OTO leg known only by its group is an orphan (`reconcile/eod.py`) | yes | yes |
| H4R | `test_h4_a_refusal_journals_and_replays_every_code` | the gateway journals only the first code of a refusal (`gateway.py`) | yes | yes |
| H4R | `test_h4_a_refusal_journals_and_replays_every_code` | replay restores only the first code of a refusal (`gateway.py`) | yes | yes |
| H4R | `test_h4_a_legacy_refusal_row_replays_as_its_one_code` | a row without reason_codes replays as no code (`gateway.py`) | yes | yes |
| H4R | `test_h4_order_event_keeps_reason_code_the_first_of_reason_codes` | reason_code is not the first of reason_codes (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_order_event_keeps_reason_code_the_first_of_reason_codes` | reason_codes are not cut to 16 unique codes (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_order_event_keeps_reason_code_the_first_of_reason_codes` | a one-code rejected row carries no reason_codes (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_a_fill_row_carries_the_brokers_filled_at` | a fill row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]` | a cancel_confirmed row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[expired-rejected-expired_at]` | a broker rejected or expired row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]` | raw keeps fields outside the closed list (`outbox/journal.py`) | yes | yes |
| H4R | `test_h4_every_leg_kind_is_told_apart_by_its_client_order_id` | a leg's client order id is not its kind's (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_an_end_row_carries_the_brokers_order[canceled-cancel_confirmed-canceled_at]` | raw keeps a nested value under a kept field (`outbox/journal.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[day]` | an unreadable day latch is refused as a day loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[week]` | an unreadable week latch is refused as a week loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[correlated]` | an unreadable correlated latch is refused as a correlated loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[stop_slippage]` | an unreadable stop_slippage latch is refused as a stop_slippage loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss[engine_gap_hunter]` | an unreadable engine_gap_hunter latch is refused as a engine_gap_hunter loss latch (`risk/guard.py`) | yes | yes |
| LU | `test_an_unreadable_latch_folder_refuses_entries_as_a_fault` | an unreadable latch folder is refused as LATCH_FOLDER (`risk/guard.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | a refusal after the disarm no longer says it was a fault (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | an unreadable-latch disarm is not marked a fault (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | the mark is lost at a restart (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | the mark is not written with the disarm (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | a new arming keeps the old mark (`gateway.py`) | yes | yes |
| LU | `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again` | an unreadable latch disarm is not logged with its files (`gateway.py`) | yes | yes |
| LU | `test_a_loss_latch_disarm_carries_disarmed_latch_alone` | a fault after a loss disarm marks the loss disarm a fault (`gateway.py`) | yes | yes |
| LU | `test_a_loss_latch_and_an_unreadable_one_at_once_disarm_as_a_loss_and_page_the_fault` | a loss latch beside an unreadable one marks the disarm a fault (`gateway.py`) | yes | yes |
| LU | `test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[corrupt]` | a fault mark that cannot be read back counts as a loss (`gateway.py`) | yes | yes |
| LU | `test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[missing]` | a fault mark that cannot be read back counts as a loss (`gateway.py`) | yes | yes |
| LU | `test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault[another_arming]` | a fault mark that cannot be read back counts as a loss (`gateway.py`) | yes | yes |
| H4R | `test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade` | a broker-made stop leg's fill is booked with no journal row (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade` | a broker-made stop leg's partial fill is journaled as a fill (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child` | our own leg's fill is journaled a second time, as a child (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child` | a broker-made order of another group is journaled as this trade's (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade` | a child fill row carries no broker order (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first` | a stop that filled before a poll saw it resting gets no protected row (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first` | the protected row written at a fill carries no broker order (no submitted_at) (`outbox/store.py`) | yes | yes |
| H4R | `test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first` | the trade does not remember it was protected (`oms/manager.py`) | yes | yes |
| H4R | `test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault` | a disarm reason core does not know is LATCH (an explained loss to the scorer) (`gateway.py`) | yes | yes |
| H4R | `test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault` | disarm journals a reason it was given as it is (`gateway.py`) | yes | yes |
| H4R | `test_h4_a_journaled_disarm_reason_core_does_not_know_replays_as_a_fault` | a journaled disarm reason core does not know is restored as it is (`gateway.py`) | yes | yes |
| T3x | `test_t3x_each_position_of_the_engine_state_carries_the_brokers_mark_and_the_time_of_its_read` | the mark is stamped with the time of the answer (`gateway.py`) | yes | yes |
| T3x | `test_t3x_after_a_read_that_failed_the_mark_is_still_the_last_read_one_with_that_reads_time` | the mark is stamped with the time of the answer (after a failed read) (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_mark_is_never_negative_and_its_time_is_null_only_with_a_null_price` | a negative price is handed on (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_position_the_broker_gave_no_mark_for_carries_both_keys_as_null` | a missing price is given with a time (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_position_the_latest_broker_read_did_not_show_carries_both_keys_as_null` | a position the read did not show is given a price (`gateway.py`) | yes | yes |
| T3x | `test_t3x_the_published_snapshot_keeps_its_own_mark_the_quotes` | the snapshot's mark is the broker's (`gateway.py`) | yes | yes |
| T3x | `test_t3x_the_quotes_mark_never_appears_in_the_engine_state_answer` | the engine state is given the quote's mark under the broker's names (`gateway.py`) | yes | yes |
| T3x | `test_t3x_the_brokers_mark_is_given_when_the_gateway_holds_no_quote_mark_at_all` | the engine state is given the quote's mark under the broker's names (no quote used) (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in[absent]` | a missing price is given as zero (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in[negative]` | a negative price is clamped to zero, as the quote's mark is (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in[not_a_number]` | a price that is not a number is not turned away as a decimal (the read then raises) (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_price_too_large_for_a_number_of_the_answer_is_no_mark_never_infinity[1E+400]` | a price too large for a float is handed on as Infinity (`gateway.py`) | yes | yes |
| T3x | `test_t3x_the_largest_price_a_number_can_carry_is_still_given` | a large price a float can carry is taken for no price (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_real_zero_from_the_broker_is_passed_on_as_zero` | a real zero is taken for no price (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_real_price_is_given_as_the_broker_gave_it_with_the_time_of_that_read[2.35]` | the mark is stamped with the time of the answer (`gateway.py`) | yes | yes |
| T3x | `test_t3x_the_time_is_when_the_positions_read_came_back_not_the_end_of_a_view_with_a_slow_clock_read` | the mark is dated at the end of the view, after the clock read (`gateway.py`) | yes | yes |
| T3x | `test_t3x_after_a_read_that_failed_the_mark_is_still_the_last_read_one_with_that_reads_time` | the time of a read that failed is kept for the mark (`gateway.py`) | yes | yes |
| T3x | `test_t3x_a_positions_row_with_no_usable_current_price_is_read_as_no_price[row0]` | a positions row without a current price is read as zero (`broker/alpaca.py`) | yes | yes |
| T3x | `test_t3x_a_current_price_that_is_not_a_number_is_read_as_no_price[NaN]` | a price that is not finite is read as a price (`broker/alpaca.py`) | yes | yes |
| AUTOARM | `test_marker_unreadable_is_suspended_and_has_no_time` | a marker that cannot be read is not there (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_not_cleared_without_a_later_standing_yes` | a standing yes of the marker's own instant clears it (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_empty_or_unreadable_is_never_cleared_by_a_grant` | a marker with no readable time is cleared by any standing yes (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_a_later_stop_moves_the_time_and_keeps_the_first_code` | a later stop does not move the marker's time (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_the_time_never_goes_back` | a stop on a clock set back takes the marker's time back (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_with_no_readable_time_stays_exactly_as_it_is_at_a_later_stop` | a marker with no readable time is written over by a later stop, and a yes then clears it (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_stops_the_end_of_day_verdict_moves_the_time_of_an_earlier_stop` | a later stop writes over the first one's code (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_confirm_a_time_at_or_after_the_deadline_is_too_late_whenever_it_is_read` | a confirmation written at or after 09:59 is valid (`auto_arm/confirm.py`) | yes | yes |
| AUTOARM | `test_confirm_anything_else_is_no_confirmation` | a confirmation for other figures is valid (`auto_arm/confirm.py`) | yes | yes |
| AUTOARM | `test_confirm_deadline_is_0959_new_york` | the deadline passes only after 09:59:00 (`auto_arm/confirm.py`) | yes | yes |
| AUTOARM | `test_first_night_an_unreadable_or_odd_file_is_pending` | a first-night file that cannot be read is passed (`auto_arm/first_night.py`) | yes | yes |
| AUTOARM | `test_first_night_a_trades_folder_that_cannot_be_listed_is_the_limit_reached` | trades that cannot be listed are no entry (`auto_arm/first_night.py`) | yes | yes |
| AUTOARM | `test_chain_first_night_one_contract` | the first night's quantity is not capped (`auto_arm/first_night.py`) | yes | yes |
| AUTOARM | `test_take_only_in_the_one_environment_it_exists_in` | an automatic arming is taken in any environment (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_a_record_for_the_other_environment_is_refused` | only the gateway's own environment is asked, not the record's (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_edge_a_kill_folder_changed_in_the_second_of_the_issue_is_a_kill_since` | a kill set and cleared since the issue is not seen (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_a_kill_in_force_refuses` | a kill in force does not refuse the take (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_a_second_automatic_record_the_same_day_is_refused` | a night's record of today does not stop a second judgement (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_a_crash_between_the_mark_and_the_journal_does_not_arm_and_suspends` | a start that finds the night in force does not suspend (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_refused_while_the_marker_is_there_or_cannot_be_read` | a suspended marker does not refuse the take (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_refused_when_the_apis_state_gives_no_figures_hash` | an arming is taken with no figures hash to confirm against (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_is_judged_once_in_a_process` | a record is judged again at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_a_gateway_with_no_chain_wired_refuses_every_automatic_arming` | a gateway with no chain wired judges an automatic arming (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_a_scheduled_job_beside_the_gateway_never_suspends_at_its_start` | a scheduled job's start counts as a restart of the gateway (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_every_entry_is_refused_until_the_confirmation_is_valid` | entries pass before the confirmation (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_no_confirmation_by_0959_drops_the_arming_with_no_marker` | an unconfirmed arming is kept past the deadline (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_first_night_one_entry_then_the_code_and_never_a_stop` | the first night takes a second entry (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_first_night_the_one_entry_is_remembered_with_no_arming_held_after_a_restart` | with no arming held the used entry is forgotten (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_kill_writes_the_marker_with_no_arming_at_all` | a kill writes no marker (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_kill_set_and_cleared_between_two_polls_still_writes_the_marker` | a kill set and cleared between two polls is not seen (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_kill_under_the_automatic_arming_asks_the_gateway_to_disarm` | a kill under the automatic arming does not disarm it (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_every_latch_writes_the_marker_armed_or_not` | a latch writes no marker (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_reconcile_block_on_the_disk_writes_the_marker` | a reconcile block seen at a poll writes no marker (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_marker_that_cannot_be_written_is_owed_paged_and_written_at_a_later_poll` | a stop whose marker could not be written is forgotten (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_yes_between_an_unreadable_kill_folder_and_a_real_kill_ends_nothing` | a kill after an unreadable folder is taken for the same stop (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_yes_given_during_a_kill_does_not_outlive_the_kills_clearing` | a change of the kill folder during a kill is no stop of its own (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_one_that_lasts_over_many_polls_is_written_once_at_its_beginning` | a kill that lasts is written at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_yes_given_while_a_latch_or_a_block_lasts_ends_it_once_it_is_gone` | a latch that lasts is written at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_second_latch_while_the_first_one_lasts_is_a_stop_of_its_own` | a second latch beside a first one is no stop of its own (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_yes_given_while_a_latch_or_a_block_lasts_ends_it_once_it_is_gone` | a reconcile block that lasts is written at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_what_is_owed_keeps_the_first_code_and_the_latest_time` | what is owed keeps the first stop's time (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_later_stop_still_owed_is_not_lost_to_one_on_a_clock_set_back` | an owed stop is lost to one on a clock set back (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_disarm_repeated_at_every_poll_is_written_once` | a disarm said again at every poll is written at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_the_same_disarm_after_a_quiet_poll_is_a_stop_of_its_own` | the same disarm after quiet polls is taken for the old one (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_the_same_disarm_a_while_later_with_no_poll_between_is_a_stop_of_its_own` | the same disarm minutes later is taken for the old one when no poll came between (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_the_same_disarm_in_a_process_that_never_polls_is_a_stop_of_its_own` | a job's second disarm is taken for its first (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_the_latch_disarm_after_a_broker_outage_is_still_the_same_latch` | a latch's disarm after a broker outage is a new stop (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_marker_removed_by_hand_while_the_stop_lasts_is_written_again` | a marker removed while its stop lasts stays away (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_order_after_a_restart_a_sell_leaves_as_early_as_under_the_owners_arming` | a settled arming is told to the api before the poll's protective work (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_order_one_report_a_poll_and_the_state_is_not_asked_in_the_same_poll` | a report and the state are asked in one poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_order_one_report_a_poll_and_the_state_is_not_asked_in_the_same_poll` | every report owed is sent in one poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_order_a_report_the_api_refuses_lets_the_arming_go_in_the_poll_that_picks_it_up` | an arming the api refused to note stays armed (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_order_the_state_of_the_judgement_is_the_one_the_arming_was_read_with` | the state of an older read stands after one that failed (`api_client.py`) | yes | yes |
| AUTOARM | `test_wiring_build_gives_the_serving_gateway_its_chain` | the chain reads the api's state itself, before the protective work (`runtime.py`) | yes | yes |
| AUTOARM | `test_stops_a_night_is_not_ended_on_the_disk_while_its_marker_is_owed` | the night is ended on the disk while its marker is owed (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_the_nights_end_is_written_as_soon_as_the_marker_is` | the night's end is not written after the marker's repair (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_latch_tripped_under_an_automatic_arming_names_itself_in_the_marker_and_lets_the_arming_go` | a latch's disarm hides which latch it was (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_yes_first_read_in_the_poll_of_the_stop_is_older_than_it` | a yes that came with the poll of the stop is later than it (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_stops_a_yes_from_an_api_clock_that_is_ahead_does_not_clear_a_later_stop` | a yes at hand is not seen until it is asked for (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_figures_no_take_unless_granted_is_exactly_true` | anything but false counts as granted (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_figures_an_amount_larger_than_the_yes_or_not_readable_is_refused` | the arming's amounts are not held against the yes (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_figures_a_budget_larger_than_the_yes_or_not_in_it_is_refused` | the arming's budgets are not held against the yes (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_figures_that_would_refuse_end_a_wait_at_once` | an arming the yes does not cover waits (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_confirm_one_written_before_the_arming_was_issued_does_not_count` | a confirmation from before the arming counts (`auto_arm/confirm.py`) | yes | yes |
| AUTOARM | `test_hole_b_an_entry_looks_at_the_kill_folder_itself_and_not_only_the_last_poll` | an entry goes by the last poll's look at the kill folder (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_clean_only_a_trade_sent_under_the_nights_own_automatic_arming_counts` | a trade under the owner's arming passes the first night (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_night_the_chain_never_took_does_not_pass_the_first_night` | a night never taken passes the first night (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_api_a_call_ends_at_its_total_limit_and_counts_as_no_answer` | an answer that drips holds the call open (`api_client.py`) | yes | yes |
| AUTOARM | `test_api_calls_that_never_end_do_not_pile_up` | calls left behind pile up without end (`api_client.py`) | yes | yes |
| AUTOARM | `test_chain_the_marker_is_not_cleared_while_a_kill_or_a_latch_is_in_force` | the marker is cleared while a kill is in force (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_the_end_of_the_window_ends_the_night_with_no_marker` | the end of the window leaves the night in force (the next start would suspend) (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_clean_each_clause_alone_makes_the_night_not_clean` | a lost-page answer that is not known counts as none lost (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_an_exit_sent_with_no_stop_seen_before_it_is_not_clean` | an exit with no stop seen before it is clean (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_an_order_row_that_cannot_be_read_is_not_clean` | journal rows that cannot be read are passed over (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_night_record_that_cannot_be_read_is_not_clean` | a night record that cannot be read is not judged (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_clean_night_with_no_trade_stays_pending` | a clean night with no trade passes the first night (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_eod_a_mismatch_writes_the_suspended_marker_with_no_arming_at_all` | a reconcile mismatch at 16:45 writes no marker (`jobs.py`) | yes | yes |
| AUTOARM | `test_eod_a_first_night_with_a_page_lost_today_is_not_clean` | the end-of-day job asks nobody whether a page was lost (`jobs.py`) | yes | yes |
| AUTOARM | `test_eod_a_first_night_whose_page_files_cannot_be_read_is_not_clean` | page files that cannot be read count as none lost (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_own_pages_that_cannot_be_read_are_not_known` | a held loss whose date cannot be read is another day's (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_own_pages_a_folder_that_cannot_be_searched_is_not_known` | a spool that cannot be searched holds no page (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_own_pages_no_data_folder_at_all_is_not_known` | no data folder is no lost page (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_own_pages_a_priority_five_page_still_spooled` | a page still spooled is not a lost page (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_own_pages_a_lost_line_of_today` | the ledger's lost line is not read (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_eod_a_verdict_that_cannot_be_written_fails_the_run_and_pages` | a verdict that could not be written leaves the run OK (`jobs.py`) | yes | yes |
| AUTOARM | `test_requester_never_sends_twice_in_a_night` | the requester sends again in the same night (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_mark_is_on_the_disk_before_the_request_leaves` | the request leaves before its mark is written (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_state_granted_is_true_only_for_exactly_true` | anything truthy is a standing yes in the state document (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_take_report_document_is_the_apis_arm_taken_schema_and_nothing_else` | the take report carries no schema (the api refuses it, and every night is withdrawn) (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_answer_only_a_200_is_noted_a_4xx_is_the_apis_refusal_and_all_else_is_not_known` | any 2xx is the api taking note (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_the_api_refusing_the_report_of_a_take_drops_the_arming_at_once` | the api's refusal is sent again like an outage (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_the_api_refusing_the_report_of_a_take_drops_the_arming_at_once` | an arming the api refused to note is kept (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_no_entry_until_the_api_has_noted_the_take_even_with_a_valid_confirmation` | entries pass before the api has noted the take (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_never_noted_by_the_deadline_is_dropped_though_root_confirmed` | a confirmed arming the api never noted is kept past the deadline (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_answer_only_a_200_is_noted_a_4xx_is_the_apis_refusal_and_all_else_is_not_known` | a 200 that carries a code is the api taking note (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_a_200_that_comes_back_at_or_after_the_deadline_is_not_the_api_taking_note` | a 200 that comes back after the deadline is the api taking note (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_report_pages_are_paged_again_on_a_later_night` | a later night's refused or failed report is not paged (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_word_the_same_line_twice_fails` | the allowed line passes any number of times (`../../scripts/check_no_paper_host.py`) | yes | yes |
| AUTOARM | `test_word_the_same_text_in_any_other_file_fails` | the allowed line passes in any file (`../../scripts/check_no_paper_host.py`) | yes | yes |
| AUTOARM | `test_word_a_second_line_in_the_same_file_still_fails` | every line of the allowed file passes (`../../scripts/check_no_paper_host.py`) | yes | yes |
| AUTOARM | `test_word_the_line_changed_in_any_way_fails` | a line that only contains the allowed text passes (`../../scripts/check_no_paper_host.py`) | yes | yes |
| AUTOARM | `test_view_a_marker_that_cannot_be_read_is_suspended_and_says_unreadable` | a marker that cannot be read is told to the api as not suspended (`auto_arm/suspended.py`) | yes | yes |
| AUTOARM | `test_delivered_is_a_200_and_nothing_else` | any answer of the api counts as the report delivered (`auto_arm/suspended.py`) | yes | yes |
| AUTOARM | `test_sent_at_once_when_the_marker_is_written_and_when_it_is_cleared` | a marker written or cleared waits for the 60 s report (`auto_arm/suspended.py`) | yes | yes |
| AUTOARM | `test_the_send_is_never_on_the_thread_that_asks_for_it` | the report is sent inside the poll (`auto_arm/suspended.py`) | yes | yes |
| AUTOARM | `test_the_step_returns_while_the_api_hangs_and_one_send_at_most_is_in_flight` | a second report leaves while the first is unanswered (`auto_arm/suspended.py`) | yes | yes |
| AUTOARM | `test_chain_a_stop_still_owed_to_the_disk_is_told_as_suspended` | a stop still owed to the disk is told to the api as not suspended (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_report_that_cannot_even_be_asked_for_never_stops_a_poll` | a report that raises stops the poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_flat_view_a_broker_that_cannot_be_read_leaves_the_time_of_the_last_good_read` | the flat view of kept positions carries the time of now (`auto_arm/flat_view.py`) | yes | yes |
| AUTOARM | `test_flat_view_the_time_is_the_positions_reads_not_the_end_of_a_slow_view` | the flat view carries the time the whole view ended (`auto_arm/flat_view.py`) | yes | yes |
| AUTOARM | `test_flat_view_nothing_is_there_before_the_first_good_read` | a process that has read nothing calls the account flat (`auto_arm/flat_view.py`) | yes | yes |
| AUTOARM | `test_flat_view_nothing_is_written_until_the_account_is_verified` | a view of an account not verified is written (`auto_arm/flat_view.py`) | yes | yes |
| AUTOARM | `test_flat_view_an_order_is_working_unless_the_broker_says_it_is_over` | an order done for the day that may wake again is not counted (`auto_arm/flat_view.py`) | yes | yes |
| AUTOARM | `test_flat_view_a_sent_order_nobody_has_seen_is_counted_until_it_is_settled` | a sent order of unknown fate is not counted (`auto_arm/flat_view.py`) | yes | yes |
| AUTOARM | `test_hook_every_disarm_names_its_reason_in_the_marker` | a disarm writes no suspended marker (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_an_automatic_arming_first_read_long_after_a_restart_is_not_restored` | an automatic arming is restored after a restart like the owner's (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_a_restart_under_an_automatic_arming_suspends_and_never_restores_it` | an automatic arming after a restart counts as one waiting to be restored (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_the_other_environment_refuses_the_automatic_arming` | the chain's judgement of an automatic arming is not used (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_the_take_and_a_refused_take_are_reported_to_the_api` | the chain is not told of the take (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_an_entry_under_the_automatic_arming_is_refused_before_the_confirmation_and_makes_no_trade` | an entry is not held back until the confirmation (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_first_night_an_entry_for_ten_is_one_contract` | the first night's quantity is the engine's (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_a_dropped_arming_writes_no_disarm_row_and_removes_the_armed_marker` | an unconfirmed arming is kept by the gateway (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_a_dropped_arming_leaves_no_kept_answer_that_says_armed` | a kept answer still says armed when the arming is let go (`gateway.py`) | yes | yes |
| AUTOARM | `test_hole_b_a_kill_between_the_take_and_the_confirmation_suspends` | a kill under an automatic arming does not disarm it (`gateway.py`) | yes | yes |
| AUTOARM | `test_wiring_build_gives_the_serving_gateway_its_chain` | the gateway is built without the chain (`runtime.py`) | yes | yes |
| AUTOARM | `test_wiring_each_report_has_a_client_of_its_own_with_the_gateways_key` | the marker's report shares the polls' client (`runtime.py`) | yes | yes |
| AUTOARM | `test_wiring_a_serve_that_starts_under_an_automatic_arming_suspends` | a start under an automatic arming is not looked for (`__main__.py`) | yes | yes |
| AUTOARM | `test_wiring_a_job_beside_the_gateway_suspends_nothing_and_tells_nothing` | a scheduled job counts as the serving gateway (`runtime.py`) | yes | yes |
| AUTOARM | `test_wiring_serve_writes_the_flat_view_after_each_poll` | serve writes no flat view (`__main__.py`) | yes | yes |
| AUTOARM | `test_chain_a_kill_folder_that_cannot_be_read_stops_as_a_fault_not_as_the_owners_kill` | an unreadable kill folder counts as the owner's kill (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_kill_folder_that_cannot_be_read_stops_as_a_fault_not_as_the_owners_kill` | an unreadable kill folder stops nothing (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_real_kill_beside_something_unreadable_is_the_owners_kill` | a real kill beside an unreadable file is not told from the fault (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_chain_the_repair_of_an_unreadable_kill_folder_is_never_taken_for_a_kill_of_the_owner` | the repair of an unreadable kill folder counts as the owner's kill (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_chain_a_start_that_cannot_read_the_kill_folder_suspends_even_when_the_first_poll_can` | a start that cannot read the kill folder is forgotten (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_hook_a_kill_folder_that_cannot_be_read_under_the_automatic_arming_is_a_fault_never_the_owners_act` | an unreadable kill folder is journalled as the owner's act (`gateway.py`) | yes | yes |
| AUTOARM | `test_hook_a_real_kill_under_the_automatic_arming_is_the_owners_disarm` | the owner's kill is journalled as a fault (`gateway.py`) | yes | yes |
| AUTOARM | `test_wiring_a_second_start_beside_a_running_one_touches_neither_file` | a start judges the night before it holds the process lock (`runtime.py`) | yes | yes |
| AUTOARM | `test_told_no_confirmation_by_0959_is_told_in_the_poll_that_lets_the_arming_go` | an arming let go is not told to the api (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_told_a_refused_take_with_no_answer_goes_on_past_0959` | a refusal is given up at 09:59 like a take (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_take_still_owed_at_the_deadline_is_not_told` | a take is told after 09:59 (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_told_it_is_sent_up_to_the_sessions_close_and_not_after` | a refusal is told for ever (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_told_a_drop_with_no_answer_yet_is_told_again_after_a_restart_and_only_until_it_is_answered` | that an arming let go is not told yet is not on the disk (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_told_a_drop_with_no_answer_yet_is_told_again_after_a_restart_and_only_until_it_is_answered` | the api's answer to a refusal is not on the disk (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_told_a_restart_under_the_arming_is_told_at_any_hour_until_it_is_answered` | a restart under the arming is told only when the arming is read again (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_told_an_unanswered_drop_keeps_its_reason_when_the_api_still_serves_the_arming` | the restart's code takes the place of the reason it was let go for (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_told_a_crash_inside_the_judgement_is_told_by_the_next_process` | the night's close is not on the disk before the judgement (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_hook_a_first_poll_waits_and_the_second_takes` | a start is a refusal for the night (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_for_the_old_lease_lasts_150_s_from_the_start_and_then_it_is_judged` | the old lease is waited for without end (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_hook_a_view_that_is_unclean_after_the_first_reconcile_is_a_refusal` | an unclean view after the first reconcile is waited out (`gateway.py`) | yes | yes |
| AUTOARM | `test_wait_any_other_code_beside_them_is_judged_at_once` | another code beside the start's waits too (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_what_only_the_chain_sees_against_it_is_judged_at_once_too` | a suspended marker waits too (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_a_check_that_raises_uses_the_try_once_and_never_again` | a check that raises is met again at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_never_ends_in_an_arming_that_a_fresh_judgement_would_refuse` | a kill set and cleared during the wait is not seen by the judgement (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_not_for_an_arming_more_than_5_s_ahead` | an arming far ahead of the clock waits (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_an_arming_issued_up_to_5_s_ahead_is_taken_when_its_second_has_come` | an arming whose second has not come is judged (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_no_take_at_or_after_0959` | an arming is taken at 09:59 (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_a_judgement_that_begins_before_0959_and_ends_after_it_takes_nothing` | the deadline is asked before the checks that take time (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_ends_at_0959` | the wait goes on past 09:59 (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_requester_state_is_the_document_from_the_apis_auto_object` | the state has no time of the standing yes (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_state_passes_on_the_apis_own_word_for_the_night` | the host is not given the api's word for the night (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_state_leaves_out_a_word_the_api_did_not_give_or_that_is_not_known` | a missing or unknown word for the night reaches the host (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_first_night_the_limits_hold_until_the_day_after_the_night_that_passed` | the limits end the moment the night is judged (`auto_arm/first_night.py`) | yes | yes |
| AUTOARM | `test_first_night_the_limits_hold_until_the_day_after_the_night_that_passed` | a passed night with no readable date lifts the limits (`auto_arm/first_night.py`) | yes | yes |
| AUTOARM | `test_chain_a_first_night_passed_today_still_holds_its_limits_for_the_whole_day` | the one contract ends with the verdict, on the same day (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_clean_settle_judges_and_writes_nothing_before_the_days_close` | a night is judged while its session runs (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_night_nobody_saw_end_is_not_clean` | a record still in force after the close is a night that ended (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_eod_the_job_run_by_hand_judges_no_night_before_that_days_close` | the job knows no early close (`jobs.py`) | yes | yes |
| AUTOARM | `test_marker_every_stop_is_dated_after_the_newest_yes_ever_seen` | a stop on a slow clock is dated before the yes it ends (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_every_stop_is_dated_after_the_newest_yes_ever_seen` | an older yes takes the newest one back (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_the_first_yes_read_after_a_stop_may_be_from_before_it` | a yes found after a stop is taken as given after it (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_a_state_read_before_the_stop_settles_nothing` | a state read before the stop counts as read after it (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_with_no_readable_memory_of_a_yes_the_next_one_read_is_taken_as_older` | a marker nobody read the api since is cleared (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_a_stop_on_a_clock_set_back_after_a_read_asks_for_a_new_read` | a second stop keeps the first one's read (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_a_state_that_does_not_say_is_no_read` | a yes with no readable time counts as a read (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_hole_b_a_yes_read_before_a_disarm_of_the_same_poll_is_not_after_it` | the state read in the stop's own poll counts as read after it (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_hole_b_a_restart_on_a_slow_clock_is_not_ended_by_the_yes_from_before_it` | a restart on a slow clock is ended by the yes from before it (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_take_a_record_of_a_later_day_is_a_used_try_too` | a record dated ahead frees today's try (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_chain_first_night_a_record_of_a_later_day_does_not_free_the_entry` | a record dated ahead frees the first night's one entry (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_marker_a_stop_written_while_the_old_one_is_removed_is_kept` | the marker is removed under no lock, and a stop written meanwhile is lost (`auto_arm/lock.py`) | yes | yes |
| AUTOARM | `test_marker_not_locked_is_not_cleared_and_not_looked_at` | a marker is removed without the lock (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_not_locked_is_not_cleared_and_not_looked_at` | a state is noted without the lock (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_marker_a_stop_that_gets_no_lock_is_written_all_the_same_and_told_as_not_kept` | a stop written without the lock is said to be kept (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_take_an_arming_issued_before_the_newest_yes_is_refused` | an arming older than the newest yes is taken (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_an_arming_issued_before_the_newest_yes_is_refused` | an arming older than the newest yes waits for the start (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_an_arming_issued_before_a_yes_the_api_shows_no_more_is_refused` | a yes only the disk remembers is forgotten (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_an_arming_issued_before_the_last_stop_is_refused_also_once_the_marker_is_gone` | an arming older than the last stop is taken once the marker is gone (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_hole_c1_a_confirmation_that_lands_after_0959_is_not_taken_by_a_late_poll` | a confirmation first seen after 09:59 is taken by the time it carries (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_hole_c1_a_confirmation_read_over_the_deadline_is_not_taken` | the deadline is asked before the file is read, not after (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_send_no_poll_exit_or_sell_waits_for_an_api_that_does_not_answer` | a poll waits for the api's answer to the take report (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_send_one_at_a_time_and_one_that_never_comes_back_is_left_behind` | a report is sent beside one that is still on its way (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_send_one_at_a_time_and_one_that_never_comes_back_is_left_behind` | one send that never comes back ends all reports (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_send_a_refusal_of_a_take_let_go_meanwhile_is_nobodys` | the answer to a take let go meanwhile is read (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_send_repeats_back_off_5_10_30_and_then_every_60_s` | an unanswered report is sent every 5 s for ever (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_send_with_no_thread_to_be_had_is_a_failed_send` | a send that got no thread is waited for (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wiring_each_report_has_a_client_of_its_own_with_the_gateways_key` | the take report's thread shares the polls' client (`runtime.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_suspension_of_the_night_stays_whatever_ends_it` | a suspension ended by a new yes leaves the night clean (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_hole_f_a_stop_of_the_night_is_not_hidden_from_the_verdict_by_a_new_yes` | a stop is not kept with the record of its night (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_clean_a_suspension_that_cannot_be_kept_with_the_night_is_a_marker_not_written` | a stop that could not be kept with its night is not told (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_clean_a_night_record_that_was_unreadable_when_it_was_written_over_counts_as_suspended` | an unreadable record of the night written over forgets a stop (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_hole_f_a_stop_of_the_night_is_not_hidden_from_the_verdict_by_a_new_yes` | the next write of the night forgets its stop (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_suspension_ended_before_the_take_is_not_the_nights` | a suspension of an earlier night makes this one not clean (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_wiring_the_built_chain_watches_the_kill_folder_and_no_other` | the built chain watches the data folder for a kill (`runtime.py`) | yes | yes |
| AUTOARM | `test_hole_c2_an_arming_the_api_withdraws_with_no_answer_to_its_take_ends_as_dropped` | an arming never noted by the api ends as an ordinary night (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_clean_a_stop_missing_at_the_broker_that_day_is_not_clean` | a stop found missing leaves the night clean (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_a_stop_missing_on_another_day_says_nothing_about_tonight` | a stop missing on another day makes tonight not clean (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_take_last_nights_refusal_by_the_api_does_not_drop_tonights_arming` | last night's refusal drops tonight's arming (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_last_nights_note_and_confirmation_open_nothing_tonight` | last night's note and confirmation open tonight (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_eod_a_journal_that_is_not_whole_is_not_a_clean_night` | a journal with problems is a whole one (`jobs.py`) | yes | yes |
| AUTOARM | `test_api_a_call_that_gets_no_thread_leaves_its_place_free` | a call that got no thread keeps its place for ever (`api_client.py`) | yes | yes |
| AUTOARM | `test_eod_a_night_that_is_not_clean_is_paged_as_a_notice_with_its_reasons_in_the_log` | a night that is not clean is not paged (`jobs.py`) | yes | yes |
| AUTOARM | `test_eod_a_night_that_is_not_clean_is_paged_as_a_notice_with_its_reasons_in_the_log` | a night that is not clean wakes the owner (`runtime.py`) | yes | yes |
| AUTOARM | `test_eod_a_position_the_run_has_read_is_not_a_clean_night` | the judgement is made without the positions of the run (`jobs.py`) | yes | yes |
| AUTOARM | `test_hole_h_the_same_refusal_on_a_second_night_is_paged_again` | the same refusal on a second night is silent (`gateway.py`) | yes | yes |
| AUTOARM | `test_edge_an_arming_refused_like_the_restored_one_of_the_same_day_is_not_paged_again` | a second arming of the day refused like the restored one is paged again (`gateway.py`) | yes | yes |
| AUTOARM | `test_edge_a_restore_that_waited_unpaged_never_hides_the_refusal_of_the_next_arming` | a restore that waited unpaged hides the refusal of the next arming (`gateway.py`) | yes | yes |
| AUTOARM | `test_hole_h_the_owners_arming_refused_at_every_poll_is_paged_once` | a refusal is paged at every poll (`gateway.py`) | yes | yes |
| AUTOARM | `test_take_not_noted_is_paged_only_60_s_after_the_take_and_once` | a take not noted is never paged (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_noted_within_60_s_is_never_paged` | a take that was noted is paged 60 s after it (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_take_a_refusal_the_api_does_not_answer_is_not_a_take_that_was_not_noted` | a refusal not answered is paged as a take not noted (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_wait_hook_an_account_that_cannot_be_read_once_is_asked_again` | one failed read of the account ends the night (`gateway.py`) | yes | yes |
| AUTOARM | `test_wait_hook_an_account_still_not_read_at_0957_is_a_refusal` | an account is waited for past 09:57 (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_clean_own_pages_a_torn_line_of_an_earlier_day_says_nothing_about_tonight` | a torn ledger line of an earlier day makes every night not clean (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_own_pages_a_spooled_page_with_no_readable_time_is_not_known` | a spooled page with no time is of another day (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_requester_two_starts_at_the_same_moment_send_once` | two starts at one moment both send (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_a_mark_another_start_holds_sends_nothing` | a start that did not get the lock sends (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_a_200_that_is_not_the_apis_document_is_unclear` | a 200 that is no document is a request that was taken (`api_client.py`) | yes | yes |
| AUTOARM | `test_requester_state_carries_the_time_of_the_answer` | the state carries the time before the call (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_take_a_report_names_16_codes_at_most` | a report with too many codes is refused by the api (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_take_a_kill_set_and_cleared_before_the_issue_and_after_the_last_look_refuses` | a kill set and cleared after the last look and before the issue is not seen (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_disarm_report_is_sent_again_until_the_api_answers_and_never_changes` | a disarm is told once (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_is_sent_again_until_the_api_answers_and_never_changes` | a lost disarm report is sent at every poll (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_the_api_refuses_is_paged_once_and_not_sent_again` | the api's refusal of a disarm report is silent (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_whose_sender_is_refused_is_kept_paged_once_and_sent_every_60_s` | a 401 or a 403 ends the disarm report (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_whose_sender_is_refused_is_kept_paged_once_and_sent_every_60_s` | a 403 ends the disarm report (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_whose_sender_is_refused_is_kept_paged_once_and_sent_every_60_s` | a refused sender tries again after 5 s (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_the_api_refuses_is_paged_once_and_not_sent_again` | any 4xx is sent again as if the sender were refused (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_rule_for_the_sender_is_not_the_take_reports` | a take refused with a 401 or a 403 stays armed (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_disarm_report_from_a_clock_ahead_of_the_apis_is_sent_again` | a disarm for a clock ahead is told once and refused (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_is_kept_over_a_restart` | a restart forgets a disarm the api has not heard of (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_is_on_the_disk_before_it_leaves` | a disarm is sent before it is kept (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_of_a_day_that_is_over_is_not_sent` | a disarm of a day that is over is still told (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_is_dropped_when_the_api_serves_a_later_arming` | a late report ends the owner's new arming (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_goes_on_while_the_api_serves_the_same_arming_or_none` | a disarm is not told once the api serves no arming (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_after_a_start_that_had_not_read_the_arming_yet` | a disarm before the first read of the arming is dropped at that read (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_one_call_a_poll_after_the_protective_work_never_with_a_take_report` | a take report leaves in the poll of a disarm report (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_disarm_report_one_call_a_poll_after_the_protective_work_never_with_a_take_report` | a disarm is told in front of the poll's protective work (`gateway.py`) | yes | yes |
| AUTOARM | `test_disarm_report_of_a_kill_under_the_automatic_arming_leaves_in_that_poll` | the disarm of a kill waits for the next poll (`gateway.py`) | yes | yes |
| AUTOARM | `test_disarm_report_leaves_also_when_the_poll_raises` | a poll that raised tells no disarm (`gateway.py`) | yes | yes |
| AUTOARM | `test_disarm_report_a_poll_never_waits_for_the_api` | a poll waits for the api to take a disarm (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_file_that_cannot_be_read_is_paged` | a file of disarms that cannot be read is silent (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_that_cannot_be_kept_is_still_sent_and_is_paged` | a disarm that could not be kept is silent (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_a_job_beside_the_gateway_leaves_the_file_alone` | a scheduled job writes over the gateway's file (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_wiring_each_report_has_a_client_of_its_own_with_the_gateways_key` | the disarm report's thread shares the polls' client (`runtime.py`) | yes | yes |
| AUTOARM | `test_requester_state_a_missing_ended_by_is_not_read_as_withdrawn_by_the_owner` | a missing ended_by reads as withdrawn by the owner (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_state_a_switch_with_no_known_word_is_null_as_a_whole` | a word the host does not know is passed on (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_state_a_damaged_ended_by_makes_the_whole_switch_null` | a damaged ended_by is passed on (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_state_a_damaged_ended_by_makes_the_whole_switch_null` | a stop with no real time is passed on (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_requester_state_a_damaged_ended_by_makes_the_whole_switch_null` | a reason that is no word is passed on (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_hole_h_an_arming_the_journal_does_not_take_is_no_arming_and_the_api_is_told` | an arming the journal did not take is in force (`gateway.py`) | yes | yes |
| AUTOARM | `test_edge_a_second_stop_that_cannot_be_written_is_paged_again` | a second stop that cannot be written is silent (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_start_under_a_kill_beside_a_stray_file_is_a_kill` | a start under a kill calls it an unreadable folder (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_used_night_still_names_what_else_is_wrong_with_the_record` | a used night hides what else is wrong with the record (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_stop_still_owed_is_written_by_the_judgement` | the judgement leaves an owed stop unwritten (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_nothing_waits_while_a_stop_is_owed` | an arming waits while a stop is owed (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_the_record_of_a_refusal_holds_the_close_and_that_it_is_untold` | the record of a refusal forgets until when to tell it (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_the_record_of_a_refusal_holds_the_close_and_that_it_is_untold` | the record of a refusal says it was told (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_two_reports_owed_take_turns` | one report owed keeps the other from being sent (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_the_answer_about_one_arming_does_not_settle_another` | the answer about one arming settles another (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_the_api_refusing_to_hear_of_a_refusal_drops_nothing_later` | the api's 4xx to an older refusal drops tonight's arming (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_long_list_of_codes_is_logged_short` | a list of codes of any length is logged (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_disarm_said_again_at_every_poll_is_one_stop` | a disarm said again at every poll is a new stop each time (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_latch_that_lasts_is_one_stop` | a latch that lasts is a new stop at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_the_one_entry_that_was_used_is_named_for_the_night_of_today_only` | an earlier night's entry is told as today's (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_the_one_entry_that_was_used_is_named_for_the_night_of_today_only` | the entry used is not named while the night is judged (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_night_not_clean_whose_file_is_gone_again_was_not_written` | a verdict whose file is not there counts as written (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_edge_a_4xx_that_says_later_is_not_the_apis_refusal` | a 425 is a refusal (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_edge_an_arming_more_than_60_s_ahead_is_not_tonights` | an arming far ahead of the clock is taken (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_edge_a_kill_folder_changed_in_the_second_of_the_issue_is_a_kill_since` | a kill in the second of the issue is not seen (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_edge_the_api_is_told_up_to_the_armings_own_end` | an end already past is the last moment to tell the api (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_edge_the_api_is_told_up_to_the_armings_own_end` | the api is told past the close of a half day (`auto_arm/take.py`) | yes | yes |
| AUTOARM | `test_edge_requester_exit_codes` | a request outside the window ends as a failure (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_edge_requester_defaults_are_the_containers` | the requester asks another port (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_edge_requester_defaults_are_the_containers` | the requester signs with the gateway's key id (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_edge_requester_defaults_are_the_containers` | the requester looks for the decision in another folder (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_edge_requester_defaults_are_the_containers` | the requester keeps its mark in another folder (`auto_arm/requester.py`) | yes | yes |
| AUTOARM | `test_edge_a_night_record_with_a_damaged_field_is_unreadable` | a night record with a damaged date is read (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_edge_a_night_record_with_a_damaged_field_is_unreadable` | a night record with a damaged close is read (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_edge_a_marker_that_is_there_again_was_not_removed` | a marker that is there again counts as removed (`auto_arm/marker.py`) | yes | yes |
| AUTOARM | `test_edge_a_confirmation_that_is_valid_up_to_the_limit_and_goes_on_is_none` | a confirmation of any size is read (`auto_arm/confirm.py`) | yes | yes |
| AUTOARM | `test_edge_a_file_that_is_no_trade_file_is_no_entry` | a file that is no trade file counts as an entry (`auto_arm/first_night.py`) | yes | yes |
| AUTOARM | `test_edge_flat_view_a_second_failure_is_logged_again` | a second failure of the flat view is silent (`auto_arm/flat_view.py`) | yes | yes |
| AUTOARM | `test_edge_requester_the_modules_exit_code_is_the_commands` | the module drops the command's exit code (`auto_arm/__main__.py`) | yes | yes |
| AUTOARM | `test_disarm_report_leaves_only_in_a_poll_that_read_the_arming` | a disarm is told in a poll that did not read the arming (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_of_a_poll_whose_read_failed_is_not_let_out_by_an_earlier_good_read` | an earlier poll's read lets a disarm out (`gateway.py`) | yes | yes |
| AUTOARM | `test_disarm_report_that_waits_for_a_good_read_is_paged_once` | a disarm that waits for a good read is silent (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_from_before_the_first_read_never_ends_an_arming_this_service_did_not_take` | a disarm of before the first read is of whatever the api serves then (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_from_before_the_first_read_with_nothing_journalled_is_dropped` | a disarm of no known arming is told (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_before_the_first_poll_is_added_to_what_the_last_process_owed` | a disarm before the first poll is not kept (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_stands_in_front_of_no_sell` | a disarm found by a sell is told in front of it (`gateway.py`) | yes | yes |
| AUTOARM | `test_disarm_report_a_job_beside_the_gateway_leaves_the_file_alone` | a scheduled job takes over the gateway's file (`disarm_report.py`) | yes | yes |
| AUTOARM | `test_disarm_report_a_job_beside_the_gateway_leaves_the_file_alone` | a scheduled job tells no disarm (`gateway.py`) | yes | yes |
| AUTOARM | `test_wiring_a_job_beside_the_gateway_suspends_nothing_and_tells_nothing` | a scheduled job counts as the process that polls (`runtime.py`) | yes | yes |
| AUTOARM | `test_edge_a_kill_set_and_cleared_while_the_service_was_down_suspends_at_the_start` | a kill set and cleared while the service was down is not seen (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_kill_folder_that_changed_before_the_yes_or_with_it_says_nothing_at_a_start` | a kill folder older than the yes suspends at every start (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_kill_folder_that_changed_before_the_yes_or_with_it_says_nothing_at_a_start` | a kill folder as old as the yes suspends (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_start_with_no_yes_on_file_knows_no_kill_since_it` | a start with no yes on file suspends for any kill folder (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_kill_already_in_the_marker_is_not_a_new_stop_at_every_start` | every start moves the marker of an old kill (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_edge_a_kill_already_in_the_marker_is_not_a_new_stop_at_every_start` | a marker removed by hand hides the kill from a start (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_first_night_he_disarmed_does_not_pass_and_is_no_fault` | the owner's disarm in the night is not kept (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_his_disarm_leaves_no_disarm_row_in_the_journal` | the owner's disarm is journalled as one of the service's own (`gateway.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_first_night_he_disarmed_does_not_pass_and_is_no_fault` | a night he disarmed passes (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_held_night_changes_nothing` | the end-of-day job does not read his disarm (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_only_exactly_false_says_that_he_did_not_disarm` | a word on his disarm that is no answer passes (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_owner_stop_an_api_back_after_the_close_tells_nothing_of_the_time_before` | a night whose last reads failed passes (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_state_that_cannot_be_looked_at_stops_no_poll` | a night passes with no state read after the close (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_the_apis_clock_may_be_five_seconds_ahead_at_the_close` | an api clock a second ahead is his disarm (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_the_apis_clock_may_be_five_seconds_ahead_at_the_close` | a disarm six seconds before the close is the api's clock (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_disarm_in_the_last_seconds_does_not_pass` | a disarm in the last seconds passes (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_an_end_a_second_early_with_the_yes_already_revoked_is_not_known` | an end a second early with the yes revoked passes (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_service_that_stood_still_over_the_close_knows_only_by_the_yes` | an old read says the arming was served to its end (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_service_that_stood_still_over_the_close_knows_only_by_the_yes` | the yes that still stands says nothing (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_revoke_after_the_noted_take_is_not_a_disarm` | a night with the yes revoked never passes (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_an_arming_of_his_that_is_refused_is_on_the_disk_at_once_and_written_once` | his disarm is written at every poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_an_arming_of_his_that_is_refused_is_on_the_disk_at_once_and_written_once` | his disarm waits for the night's end to reach the disk (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_his_own_arming_after_it_is_not_touched_by_it` | a night cut short reads as served to its end (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_take_the_api_never_noted_is_not_disarmed_by_him` | an arming the api never held as taken counts as disarmed by him (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_stop_of_the_services_own_is_still_a_fault` | the service's own disarm is kept as his (`gateway.py`) | yes | yes |
| AUTOARM | `test_clean_a_night_record_never_takes_his_disarm_back` | his disarm of one night holds the next (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_clean_a_night_record_never_takes_his_disarm_back` | a later write of the night takes his disarm back (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_clean_a_damaged_word_on_his_disarm_counts_as_one` | a damaged word on his disarm says that there was none (`auto_arm/night.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_state_that_cannot_be_looked_at_stops_no_poll` | a state that cannot be looked at stops the poll (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_owner_stop_a_record_that_cannot_be_written_is_a_night_that_does_not_pass` | his disarm is lost with one write that fails (`auto_arm/chain.py`) | yes | yes |
| AUTOARM | `test_clean_every_disarm_row_of_the_day_is_a_fault` | a disarm row that names the api is no fault (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_every_disarm_row_of_the_day_is_a_fault` | a disarm row with the owner's reason is no fault (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_an_end_that_was_not_seen_holds_the_night_and_is_no_fault` | an end that was not seen passes (`auto_arm/clean.py`) | yes | yes |
| AUTOARM | `test_clean_settle_a_night_record_that_does_not_say_it_was_seen_out_does_not_pass` | a damaged seen_out reads as seen (`auto_arm/night.py`) | yes | yes |
| BVA | `test_bva_the_answer_carries_the_time_of_the_last_positions_read_not_its_own[options_clone]` | the positions are stamped with the time of the answer (`gateway.py`) | yes | yes |
| BVA | `test_bva_the_answer_carries_the_time_of_the_last_positions_read_not_its_own[gap_hunter]` | an engine that holds nothing is not told when the positions were read (`gateway.py`) | yes | yes |
| BVA | `test_bva_while_the_broker_cannot_be_read_the_time_stays_that_of_the_last_good_read[account]` | a read that failed is taken for a read (`gateway.py`) | yes | yes |
| BVA | `test_bva_while_the_broker_cannot_be_read_the_time_stays_that_of_the_last_good_read[positions]` | the time is taken before the positions read, also when that read then fails (`gateway.py`) | yes | yes |
| BVA | `test_bva_it_is_null_until_the_first_good_read` | with no good read yet the time of the answer stands in (`gateway.py`) | yes | yes |
| BVA | `test_bva_after_a_restart_with_no_broker_the_position_is_listed_and_the_time_is_null` | after a restart a position from the disk is given as just read (`gateway.py`) | yes | yes |
| BVA | `test_bva_a_slow_clock_read_does_not_make_the_positions_look_younger` | the end of the whole view is given for the positions read (`gateway.py`) | yes | yes |
| BVA | `test_bva_a_kept_answer_carries_the_time_of_the_read_it_was_built_on` | a kept answer's positions are given as just read (`gateway.py`) | yes | yes |
| BVA | `test_bva_the_snapshot_does_not_carry_it_and_still_passes_its_schema` | the field is published in the snapshot, whose contract refuses it (`gateway.py`) | yes | yes |
| BVA | `test_bva_it_is_the_only_key_added_to_the_answer` | a key of the answer is dropped (`gateway.py`) | yes | yes |
| EODF | `test_eodflat_a_contract_still_held_is_not_ok_though_the_fills_agree` | a position still held is OK when the fills agree (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_contract_still_held_is_not_ok_though_the_fills_agree` | a night not flat writes no block: the next arming is allowed (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_contract_still_held_is_not_ok_though_the_fills_agree` | a night not flat exits 0 (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_trade_still_active_is_not_ok_though_the_broker_is_flat` | a trade still active is OK when the broker is flat (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_contract_held_and_its_trade_active_is_not_ok_and_paged_once` | a night not flat is not paged (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_holding_a_sell_the_broker_took_before_a_restart_and_never_filled` | fills that agree are a clean night (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_unbooked_a_sell_that_filled_and_was_never_booked_to_its_trade` | only the broker's positions are read: a fill never booked to its trade is OK (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_flat_view_held_in_memory_is_never_a_flat_night[positions]` | positions the run could not read itself are a flat night (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_flat_view_held_in_memory_is_never_a_flat_night[nothing]` | a broker that cannot be read at all exits 0 (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_run_reads_the_broker_itself_and_judges_that_read` | the night is judged by the positions the gateway holds in memory (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_page_is_urgent_like_a_mismatch_s` | the not-flat page is a notice: a lost one is let go (`runtime.py`) | yes | yes |
| EODF | `test_eodflat_a_flat_night_stays_ok_and_blocks_nothing` | every night is not flat (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_positions_read_that_fails_is_a_failed_run_never_ok[err0]` | positions that cannot be read are OK (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_positions_read_that_fails_is_a_failed_run_never_ok[err0]` | positions that cannot be read count as none held (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_positions_read_that_fails_is_a_failed_run_never_ok[err2]` | a positions read that fails any other way raises out of the reconcile (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_trade_still_active_is_not_flat_whether_or_not_the_positions_read` | positions that cannot be read hide a trade known to be active (no block) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_fill_mismatch_with_a_position_held_is_still_a_mismatch` | a night not flat takes a fill mismatch's place (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_fills_that_cannot_be_read_stay_their_own_failure[err0]` | fills that cannot be read on a flat night are OK (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_not_flat_block_names_the_date_and_its_own_code_and_no_mismatch` | the not-flat block calls itself a mismatch (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_block_already_there_is_left_as_the_owner_will_find_it` | a night not flat replaces an earlier mismatch's block (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_the_rest_of_the_run_is_still_done[unreadable]` | positions that cannot be read end the run before the day is recorded (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_rest_of_the_run_is_still_done[held]` | a night not flat ends the run before the day is recorded (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_known_not_flat_is_never_lost_to_a_later_fault[fills-TransportError-held]` | fills that cannot be read take a night not flat's place (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_known_not_flat_is_never_lost_to_a_later_fault[fills-ValueError-held]` | fills that do not parse are raised over a night not flat (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_known_not_flat_is_never_lost_to_a_later_fault[cash_flows-BrokerError-held]` | a refused cash-flows read is raised over a night not flat (no page) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_known_not_flat_is_never_lost_to_a_later_fault[record_day-OSError-active]` | a day that cannot be recorded is raised over a night not flat (no page) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_block_is_there_before_anything_else_is_read` | the block is written after the fills, the account and the day's figures are read (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_owner_is_also_told_what_a_not_flat_run_could_not_do[fills-err0-EOD_RECONCILE_BROKER_UNREADABLE]` | fills not compared on a night not flat are not said (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_owner_is_also_told_what_a_not_flat_run_could_not_do[record_day-err3-EOD_RECONCILE_FAILED]` | a day not recorded on a night not flat is not said (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_part_that_fails_does_not_stop_the_next_one` | a day that cannot be recorded ends the run before the deliveries are (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_mismatch_outranks_all_and_is_never_lost_to_a_later_fault[flat-account-err0]` | an account that cannot be read takes a known mismatch's place (no block) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_mismatch_outranks_all_and_is_never_lost_to_a_later_fault[flat-deliveries-err4]` | deliveries that cannot be written are raised over a known mismatch (no block) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_positions_not_read_are_still_paged_when_a_later_part_fails[record_day-err1]` | a day that cannot be recorded is raised over positions not read (no page) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]` | a not-flat block that cannot be written is raised before the page (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_page_goes_out_when_the_block_cannot_be_written_and_says_so[active]` | a block that could not be written is not said by a page (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]` | a block that could not be written is not said in the result file (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_mismatch_s_page_goes_out_too_when_its_block_cannot_be_written` | a mismatch's block that cannot be written is raised before the page (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_result_file_says_nothing_of_a_block_that_was_written_or_not_owed` | every result file says that a block could not be written (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_data_folder_that_cannot_be_read_is_not_taken_for_a_block_already_there` | a data folder that cannot be read holds a block already (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_row_of_quantity_zero_is_not_a_holding` | every row of the positions is a holding, one of quantity zero too (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_any_other_quantity_is_a_holding[a-fraction]` | a fraction of a share is not a holding (`types.py`) | yes | yes |
| EODF | `test_eodflat_any_other_quantity_is_a_holding[a-short]` | a short is not a holding (`types.py`) | yes | yes |
| EODF | `test_eodflat_a_malformed_positions_row_is_unreadable_never_flat[null]` | a row that is not an object is dropped in silence (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_malformed_positions_row_is_unreadable_never_flat[quantity-text]` | a quantity that does not read is a quantity of zero (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_malformed_positions_row_is_unreadable_never_flat[empty]` | the run does not look at whether a row was malformed (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_row_that_reads_beside_one_that_does_not_is_still_held[body0]` | a malformed row hides a position that did read (no block) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_malformed_row_is_said_and_the_rows_themselves_read_as_before` | a row whose quantity does not read is taken from the gateway's view (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_trade_open_before_the_close_is_not_judged_and_never_ok[start0-at0]` | a healthy trade open during the session is paged and blocks the next arming (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_trade_open_before_the_close_is_not_judged_and_never_ok[start2-at2]` | a half day's close is not looked at (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_trade_open_before_the_close_is_not_judged_and_never_ok[start1-at1]` | a run before the close writes the night OK with a trade open (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_flat_account_before_the_close_ends_clean_and_the_night_is_judged_after_it` | every run before the close is refused, a flat account's too (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_from_the_close_on_a_night_not_flat_is_judged[start1-at1]` | after a half day's close nothing is judged until 16:00 (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_from_the_close_on_a_night_not_flat_is_judged[start2-at2]` | on a day with no session nothing is judged (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_with_no_calendar_to_say_the_session_is_open_the_night_is_judged[raises]` | with no calendar nothing is judged (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_1645_run_does_not_wait_on_a_calendar` | the 16:45 run asks for a calendar before it writes the block (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_entry_that_never_reached_the_broker_does_not_block_every_night` | an entry that never reached the broker is an open trade for ever (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_absent_entry_is_open_until_its_late_watch_is_over[1-EOD_NOT_FLAT]` | an absent entry is let go while its order is still looked for (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_everything_else_about_an_open_trade_stays_strict[_positions_not_read]` | an absent entry is let go though the positions were not read (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_everything_else_about_an_open_trade_stays_strict[_something_filled]` | an absent entry with a fill is let go (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_everything_else_about_an_open_trade_stays_strict[_something_sold]` | an absent entry with a sell is let go (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_everything_else_about_an_open_trade_stays_strict[_still_entering]` | a trade still entering is let go by its leg alone (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_everything_else_about_an_open_trade_stays_strict[_positions_not_read_whole]` | an absent entry is let go though a row of the positions was malformed (`jobs.py`) | yes | yes |
| EODF | `test_e14_a_delivery_is_protected_and_closed_only_on_the_owners_request` | a night that ends holding a delivery blocks nothing: the next arming is allowed (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_absent_entry_is_open_until_its_late_watch_is_over[1-EOD_NOT_FLAT]` | an absent trade is never an open one (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_trade_of_an_earlier_day_still_active_is_not_flat[open]` | only the trades of the day are looked at (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_trade_still_active_counts_whichever_engine_it_is_of[execution]` | the gateway's own trades (a delivery's close) are not looked at (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_contract_held_in_memory_never_stands_in_for_a_read_that_failed` | positions that cannot be read are the ones the gateway holds in memory (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_block_is_there_before_anything_else_is_read` | the positions are read after the fills (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_block_is_there_before_anything_else_is_read` | the positions are read last (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_page_follows_its_block` | the not-flat page goes out before its block (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_run_ended_in_the_middle_leaves_the_block_and_the_night_s_code` | the night's code is set at the end of the run (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_whatever_the_broker_holds_is_not_flat[100-stock]` | only options are holdings (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_whatever_the_broker_holds_is_not_flat[-1-option]` | only a long position is a holding (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_positions_read_that_fails_is_a_failed_run_never_ok[err3]` | only the broker's errors and a bad value are a positions read that failed (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]` | the block is written plainly: not atomic, not fsynced (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_the_page_goes_out_when_the_block_cannot_be_written_and_says_so[held]` | a block that cannot be written is swallowed in silence (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[text]` | the run does not look at whether a fills row was malformed (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[missing]` | a fills row without a quantity is a fill of zero (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[negative]` | a fill of less than nothing is read as one (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_our_own_fills_are_never_cut_to_a_whole_number` | a fill that is not whole is cut to one that is (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped[no-object]` | a fills row that is no object is passed over (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_bad_fills_row_is_counted_and_the_rows_themselves_read_as_before` | a fills row without a whole quantity is taken from every reader (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_an_entry_the_broker_refused_does_not_cost_the_next_night[403]` | a refused entry is open for the 8 hours, as one whose answer was lost (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_entry_the_broker_refused_does_not_cost_the_next_night[422]` | the refusal is not journalled: the job, another process, never learns of it (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_any_answer_that_is_no_refusal_stays_open_for_the_late_watch[408]` | a 408 is a refusal (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_any_answer_that_is_no_refusal_stays_open_for_the_late_watch[429]` | a 429 is a refusal (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_any_answer_that_is_no_refusal_stays_open_for_the_late_watch[500]` | a 5xx is a refusal (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_a_refused_entry_is_let_go_on_nothing_less_than_all_the_conditions[_positions_not_read]` | a refused entry is let go though the positions were not read (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_refused_entry_is_let_go_on_nothing_less_than_all_the_conditions[_still_entering]` | a refused entry is let go before its trade is given up as absent (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_fill_of_a_refused_entry_that_shows_up_is_a_mismatch` | a fill of an order the journal does not know is passed over (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_the_refusal_is_all_a_restart_learns_from_its_new_journal_field` | a restart brings the refusal back as the leg's reason, and answers a re-post anew (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_the_owner_is_told_before_anything_else_is_read[open_orders]` | the not-flat page waits for the rest of the run (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_each_thing_that_is_true_is_paged_once[unreadable-mismatch]` | positions not read are told only when nothing else is wrong (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_each_thing_that_is_true_is_paged_once[held-mismatch]` | the file of a mismatch does not say that the night was not flat (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_each_thing_that_is_true_is_paged_once[held-agree]` | the file says not flat twice (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_two_blocks_not_written_are_told_once` | each block not written is paged (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_key_opens_another_account_is_never_ok[flat]` | the run does not ask whose account it reads (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_key_opens_another_account_is_never_ok[holding]` | the positions of another account are judged (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_key_opens_another_account_is_never_ok[flat]` | the owner is not told which rule refused the account (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_other_account_is_found_out_by_a_later_read_of_the_run` | what was read before another account was found out is judged (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_account_that_cannot_be_read_does_not_hide_what_its_key_holds` | an account that cannot be read is another one (no block) (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_empty_account_that_is_not_known_to_be_ours_closes_no_trade[codes1-accounts1]` | positions of an account not verified show that a contract is gone (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_midnight_during_a_read_changes_nothing[positions]` | the hour is taken after the positions are read: past midnight nothing is judged (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_midnight_during_a_read_changes_nothing[fills]` | the file is the day's in which the run ended (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_run_begun_before_the_close_is_one_whenever_it_ends` | the file is stamped with the run's end (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_refused_entry_that_is_working_after_all_is_not_flat[403]` | the open orders are not asked whether the entry is among them (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_entry_working_after_its_late_watch_is_not_flat` | only a refused entry is looked for among the open orders (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_refused_entry_that_is_working_after_all_is_not_flat[422]` | the trades given up as absent are not judged by the open orders (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_absent_entry_is_open_when_the_open_orders_cannot_be_read[err0-refused]` | open orders that cannot be read are none (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_flat_night_is_judged_as_ever_when_the_open_orders_cannot_be_read[err0]` | open orders that cannot be read fail a flat night (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_only_an_order_that_is_over_lets_its_entry_go[done_for_day-EOD_NOT_FLAT]` | an order that is done for today only is over (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_only_an_order_that_is_over_lets_its_entry_go[canceled-OK]` | an order that is over holds its entry open (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_open_order_that_names_no_client_id_is_not_a_read_to_let_an_entry_go_by[None]` | the run does not look at whether a row of the open orders was malformed (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_open_order_that_names_no_client_id_is_not_a_read_to_let_an_entry_go_by[row3]` | an open order without a client id is a row like the others (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_bad_open_orders_row_is_counted_and_the_rows_themselves_read_as_before` | an open order without a client id is taken from every reader (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_the_open_orders_are_read_once_for_the_decision_and_the_orphans` | the orphans are counted on another read (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_refused_entry_working_before_the_close_is_not_judged_and_not_ok` | an absent entry found working is judged before the close (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_any_answer_that_is_no_refusal_stays_open_for_the_late_watch[409]` | a 409 is a refusal (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_any_answer_that_is_no_refusal_stays_open_for_the_late_watch[404]` | every 4xx but a 408 and a 429 is a refusal (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_an_entry_the_broker_refused_does_not_cost_the_next_night[401]` | a 401 is no refusal (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_a_row_kept_under_a_wider_rule_reads_as_not_refused` | a row of the journal is a refusal whatever answer it names (`outbox/store.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-503]` | no read is asked a second time (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/orders-read-timeout]` | the second try is made at once (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/account-503]` | the account is asked once (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-503]` | the positions are asked once (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/orders-503]` | the open orders are asked once (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/account/activities/FILL-503]` | the fills are asked once (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-500]` | a 5xx is not asked again (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-429]` | a 429 is not asked again (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-no-connection]` | no connection is not asked again (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-read-timeout]` | a timeout is not asked again (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-proxy]` | a proxy's refusal is not asked again (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds[/v2/positions-disconnected]` | a dropped connection is not asked again (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_an_answer_that_refuses_or_is_malformed_is_never_asked_again[/v2/positions-no-json]` | an answer that cannot be used is asked for again (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_answer_that_refuses_or_is_malformed_is_never_asked_again[/v2/orders-403]` | a refused read is asked again (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault[503]` | a read is asked until it answers (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault[500]` | an earlier read's back-off refuses a later one unsent (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault[429-for-a-minute]` | a 429's cool-down refuses every later read unsent (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_no_second_try_begins_so_late_that_the_run_could_pass_three_minutes` | a second try is made however old the run is (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_flat_night_whose_answers_are_slow_is_ok[all-6.0]` | a read of the run has less time to answer than the gateway's do (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_the_slowest_run_is_under_three_minutes` | no second try once the run is a minute old (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_entry_refused_as_a_duplicate_and_working_is_not_flat` | an open order of ours counts only through its trade (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_a_working_order_of_the_journal_s_is_not_flat_with_its_trade_file_gone[refused]` | an open order of ours counts only while its trade is there (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_any_open_order_the_journal_knows_is_not_flat[ours-and-a-bad-row]` | a bad row beside it hides an open order of ours (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_open_order_that_is_over_or_not_of_the_journal_s_changes_nothing` | any open order at all is not flat (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_order_of_ours_filled_completely_and_still_listed_changes_nothing[calculated]` | an order of ours filled completely and still listed is not flat (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_order_of_ours_not_known_to_be_filled_completely_is_not_flat[new-q=10,f=9]` | an order of ours filled in part has nothing left to fill (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_order_of_ours_not_known_to_be_filled_completely_is_not_flat[new-q=0,f=10]` | an order of ours of quantity zero is filled completely (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_order_of_ours_not_known_to_be_filled_completely_is_not_flat[new-q=10.5,f=10]` | a quantity is cut to a whole number before it is compared (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_entry_filled_completely_does_not_hide_what_is_open[absent]` | an absent entry is let go when the list says it is filled (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_the_journal_knows_every_fill_of_an_ordinary_night[sold_by_our_own_sell]` | an ordinary night whose orders are still listed is not flat (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_full_fill_our_own_leg_does_not_know_is_not_flat[duplicate-new]` | the broker's word alone says that a full fill is known (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_full_fill_our_own_leg_does_not_know_is_not_flat[unknown-calculated]` | the broker's word alone says that a full fill is known, with a leg never answered (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_with_the_trade_file_gone_the_leg_says_whether_the_fill_is_known[False]` | the broker's word alone says that a full fill is known, with the trade file gone (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_aborted_entry_filled_between_the_two_reads_and_still_listed_is_not_flat[there]` | the broker's word alone says that a full fill is known, between the two reads (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_a_full_fill_our_own_leg_does_not_know_is_not_flat[in-part-new]` | a leg that knows a part of a full fill knows it (`reconcile/eod.py`) | yes | yes |
| EODF | `test_eodflat_an_absent_entry_filled_between_the_two_reads_is_not_flat[refused]` | an absent entry is let go without a second look at the positions (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_an_absent_entry_is_open_when_the_second_look_at_the_positions_cannot_be_read[_bad_row]` | a second look that was not whole lets the entry go (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_whatever_the_second_look_shows_held_is_not_flat` | the second look counts only the entry's own contract (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_positions_are_read_twice_only_to_let_an_absent_entry_go[flat-1]` | the positions are read twice on every flat night (`jobs.py`) | yes | yes |
| EODF | `test_eodflat_the_serving_gateway_s_reads_keep_their_back_off_and_their_limits` | the adapter goes on asking as the end-of-day run does (`broker/alpaca.py`) | yes | yes |
| EODF | `test_eodflat_open_orders_that_fail_twice_leave_a_refused_entry_open_before_the_fills` | the fills are read before the open orders decide (`jobs.py`) | yes | yes |
| LF-1 | `test_lf1_a_lot_shown_free_up_to_5_s_late_is_sold_at_the_second_try_at_the_latest[2.0-0.0-exit-strict]` | the position is read once (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_lot_shown_free_up_to_5_s_late_is_sold_at_the_second_try_at_the_latest[5.0-0.0-exit-strict]` | the second try looks no longer than the first (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_lot_that_stays_held_is_paged_once_and_covered_as_before[1000000000.0-0.0-kill-strict]` | every later try looks for the long time (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_clock_set_back_does_not_make_it_look_for_ever` | one look more than its count (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_no_try_looks_for_more_than_8_s_however_slow_the_broker[kill-0.0-1.0]` | only the count ends the looking (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_no_try_looks_for_more_than_8_s_however_slow_the_broker[kill-0.0-3.0]` | the time of the read is not counted (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_the_first_try_ends_with_the_polls_time` | the first try looks past the poll's time (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_look_takes_no_call_that_is_held_and_leaves_two[0-0]` | a look needs no free call (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_look_takes_no_call_that_is_held_and_leaves_two[2-0]` | a look takes the last free calls (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_with_the_database_lost_it_looks_only_while_a_sell_could_be_undone[1000000000.0-64.0]` | it looks on when a sell could not be undone any more (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_lot_taken_by_hand_while_it_looks_is_the_shortfall_as_before` | a look does not ask whether the lots are still there (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_look_that_gets_no_answer_ends_it_as_the_first_read_does` | a look without an answer is a fault of the close (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_one_trade_a_poll_looks_past_its_time_and_the_others_have_their_turn[kill]` | every trade looks past the poll's time (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_one_trade_a_poll_looks_past_its_time_and_the_others_have_their_turn[kill]` | a try that only waited for its turn uses up a long one (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_long_try_that_only_waited_for_its_turn_is_not_used_up` | a try that only waited for its turn uses up a long one (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_one_that_waits_for_its_turn_and_does_not_come_again_is_passed_over` | a trade that does not come again keeps its turn (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_stop_gone_by_the_views_alone_is_not_waited_for` | a stop that only the views call gone is waited for (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_an_order_known_to_work_on_the_symbol_is_not_waited_for` | another order in the broker's list is waited for (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_of_two_lots_one_free_nothing_is_waited_for` | it waits for the second of two lots (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_the_stop_that_goes_back_and_a_restart_keep_the_count[False]` | the page comes at every try (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_the_stop_that_goes_back_and_a_restart_keep_the_count[True]` | a restart forgets the tries (`oms/trades.py`) | yes | yes |
| LF-1 | `test_lf1_a_sell_the_broker_took_ends_the_count_and_a_refused_one_does_not` | a sell the broker took leaves the count (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_sell_the_broker_took_ends_the_count_and_a_refused_one_does_not` | a refused sell ends the count (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_broker_that_gets_quicker_after_three_tries_is_still_sold_to` | after the long tries it does not look at all (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_another_order_really_holds_the_lot[kill-True]` | nobody is told (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_the_page_rings_in_the_quiet_hours` | the page is silent in the quiet hours (`quiet.py`) | yes | yes |
| LF-1 | `test_lf1_every_exit_leaves_its_figure_on_the_trades_file_and_in_the_log` | the figure is not kept (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_the_figure_is_no_write_of_its_own_and_no_log_or_full_disk_stops_the_sell` | a log that fails stops the sell (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_the_figure_is_no_write_of_its_own_and_no_log_or_full_disk_stops_the_sell` | the figure is saved by itself (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_trades_file_keeps_the_last_twenty` | a trade's file keeps every figure (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_a_trade_file_without_the_figure_or_with_a_damaged_one_loads_and_closes[x]` | a damaged count is loaded (`oms/trades.py`) | yes | yes |
| LF-1 | `test_lf1_a_trade_file_without_the_figure_or_with_a_damaged_one_loads_and_closes[3]` | a damaged list is loaded (`oms/trades.py`) | yes | yes |
| LF-1 | `test_lf1_a_flattens_looks_leave_it_every_call_it_holds` | the looks use the calls held for the sell and the stop (`oms/manager.py`) | yes | yes |
| LF-1 | `test_lf1_the_version_before_reads_the_trades_file_and_this_one_reads_its_file_again` | a field the version before needs is gone from the file (`oms/trades.py`) | yes | yes |
| LF-1 | `test_lf1_the_version_before_reads_the_trades_file_and_this_one_reads_its_file_again` | a file without the count does not load (`oms/trades.py`) | yes | yes |
| LO-22 | `test_lo22_a_buy_whose_row_does_not_say_what_filled_is_not_forgotten[kill-4.9-7.5-none-filled missing]` | a row without `filled_qty` is read as filled with nothing: the bought lot is given up (`broker/alpaca.py`) | yes | yes |
| LO-22 | `test_lo22_an_order_says_whether_it_told_what_filled[-1-False]` | a number below 0 is taken as what filled (`broker/alpaca.py`) | yes | yes |
| LO-22 | `test_lo22_a_row_without_a_status_still_says_what_filled` | a row without a status says nothing either, and the lot waits longer for its stop (`broker/alpaca.py`) | yes | yes |
| LO-22 | `test_lo22_a_buy_whose_row_does_not_say_what_filled_is_not_forgotten[end-2.0-32.0-half-filled null]` | the trade's own look in the list takes such a row (`oms/sender.py`) | yes | yes |
| LO-22 | `test_lo22_an_older_row_that_does_not_say_what_filled_hides_no_other_order[filled missing-False]` | one such row and the list says nothing about any order (`oms/sender.py`) | yes | yes |
| LO-22 | `test_lo22_of_two_rows_of_one_order_the_one_that_says_what_filled_is_taken[False]` | the first of two rows of one order ends the look (`oms/sender.py`) | yes | yes |
| LO-22 | `test_lo22_a_sell_whose_row_does_not_say_what_filled_is_not_paged_as_one_the_list_does_not_show` | such a row counts as an order that the list does not show (`oms/sender.py`) | yes | yes |
| LO-22 | `test_lo22_a_sell_whose_row_does_not_say_what_filled_is_not_paged_as_one_the_list_does_not_show` | such a row is never counted, and nobody is told (`oms/manager.py`) | yes | yes |
| LO-22 | `test_lo22_such_a_row_answers_for_the_others_and_not_for_its_order[filled missing]` | the history takes such a row (`outbox/resolver.py`) | yes | yes |
| LO-22 | `test_lo22_such_a_row_answers_for_the_others_and_not_for_its_order[filled null]` | such a row means that the broker never had the order (`outbox/resolver.py`) | yes | yes |
| LO-22 | `test_lo22_a_send_with_no_answer_whose_row_does_not_say_what_filled_never_counts_as_not_there[buy limit]` | an order whose row does not say what filled ends as never arrived (`outbox/resolver.py`) | yes | yes |
| LO-22 | `test_lo22_of_two_rows_of_one_order_the_one_that_says_what_filled_is_taken[False]` | the first of two rows of one order ends the look in the history (`outbox/resolver.py`) | yes | yes |
| LO-22 | `test_lo22_a_lost_sell_whose_row_does_not_say_what_filled_is_not_sold_again[filled missing]` | a lost sell is taken back as unfilled and its lots are sold again (`oms/manager.py`) | yes | yes |
| LO-22 | `test_lo22_of_two_rows_of_a_lost_sell_the_one_that_says_what_filled_is_taken[True]` | a second row of a lost sell that does not say what filled keeps the list unread (`oms/manager.py`) | yes | yes |
