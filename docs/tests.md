# Tests by audit item

Every C/H/M item, every PR rule that touches execution, and every finding of the adversarial review (E1-E30,
G1-G15) and of the re-review has at least one named test. Each named test was shown red (its guard broken) and then green:
[red-green.md](red-green.md). Items owned by other repositories are listed at the end.

## C1

- `test_c1_timeout_404_late_fill_resolves_once` (unit/test_c_items.py)
- `test_c1_one_404_after_a_timeout_keeps_the_leg_pending_and_blocks_more_entries` (unit/test_c_items.py)
- `test_c1_the_history_search_resolves_an_order_the_lookup_still_misses` (unit/test_c_items.py)
- `test_c1_a_404_while_cancelling_is_never_a_confirmation` (unit/test_c_items.py)

## C2

- `test_c2_an_option_fill_gets_a_resting_single_leg_stop` (unit/test_c_items.py)
- `test_c2_an_option_stop_that_cannot_rest_pages_and_closes` (unit/test_c_items.py)

## C3

- `test_c3_a_stock_entry_is_an_oto_whose_stop_leg_goes_live_on_the_full_fill` (unit/test_c_items.py)
- `test_c3_a_held_leg_never_counts_as_protection` (unit/test_c_items.py)

## C4

- `test_c4_kill_1_refuses_entries_and_cancels_working_entries` (unit/test_c_items.py)
- `test_c4_kill_2_cancels_working_orders_but_keeps_the_stops` (unit/test_c_items.py)
- `test_c4_kill_3_flattens_with_a_collared_marketable_limit` (unit/test_c_items.py)
- `test_c4_kill_3_never_sells_into_a_halt` (unit/test_c_items.py)
- `test_c4_kill_3_uses_a_market_order_only_as_the_last_resort` (unit/test_c_items.py)

## C5

- `test_c5_an_unknown_position_turns_entries_off_pages_and_is_never_sold` (unit/test_c_items.py)
- `test_c5_our_oto_leg_is_linked_by_group_id_not_mistaken_for_a_foreign_order` (unit/test_c_items.py)
- `test_c5_a_foreign_order_is_reported_and_left_alone` (unit/test_c_items.py)

## C6

- `test_c6_size_is_the_least_of_budget_equity_fraction_and_buying_power` (unit/test_c_items.py)
- `test_c6_the_account_is_read_fresh_for_every_entry` (unit/test_c_items.py)
- `test_c6_the_per_trade_loss_assumes_the_stop_gaps_through` (unit/test_c_items.py)
- `test_c6_an_engine_without_a_budget_cannot_enter` (unit/test_c_items.py)

## H1

- `test_h1_partial_fill_cancels_the_rest_waits_for_the_cancel_then_stops_the_filled_qty` (unit/test_h_items.py)
- `test_h1_no_stop_is_sent_while_the_cancel_of_the_buy_is_unconfirmed` (unit/test_h_items.py)
- `test_h1_when_the_timer_runs_out_it_pages_and_closes_the_filled_shares_with_a_collared_limit` (unit/test_h_items.py)

## H2

- `test_h2_a_second_lease_holder_is_refused` (unit/test_h_items.py)
- `test_h2_a_gateway_whose_fencing_token_is_stale_sends_nothing` (unit/test_h_items.py)

## H3

- `test_h3_a_duplicate_intent_id_with_different_terms_is_refused` (unit/test_h_items.py)
- `test_h3_the_same_intent_twice_is_one_order` (unit/test_h_items.py)
- `test_h3_a_taken_client_order_id_with_other_terms_is_never_taken_as_ours` (unit/test_h_items.py)

## H4

- `test_h4_a_journal_failure_refuses_entries_and_disarms` (unit/test_h_items.py)
- `test_h4_exits_still_go_out_while_the_journal_is_down` (unit/test_h_items.py)

## H5

- `test_h5_with_the_stream_down_fills_are_found_by_polling` (unit/test_h_items.py)
- `test_h5_a_broker_that_cannot_be_read_turns_entries_off` (unit/test_h_items.py)

## H6

- `test_h6_nothing_exits_into_a_halt` (unit/test_h_items.py)
- `test_h6_a_market_wide_circuit_breaker_is_kill_1` (unit/test_h_items.py)
- `test_h6_no_entry_into_a_halted_symbol` (unit/test_h_items.py)

## H7

- `test_h7_a_stale_quote_blocks_the_entry` (unit/test_h_items.py)
- `test_h7_a_wide_spread_blocks_the_entry` (unit/test_h_items.py)
- `test_h7_the_fat_finger_collar_blocks_the_entry` (unit/test_h_items.py)

## H8

- `test_h8_no_option_openings_after_14_30_on_the_expiry_day` (unit/test_h_items.py)
- `test_h8_options_expiring_today_are_flat_by_14_45` (unit/test_h_items.py)
- `test_h8_the_sweep_sends_do_not_exercise_for_anything_still_held` (unit/test_h_items.py)

## M1

- `test_m1_no_paper_host_anywhere_in_source_or_docs` (unit/test_m_items.py)
- `test_m1_the_adapter_and_stream_take_their_hosts_from_core_live_only` (unit/test_m_items.py)

## M2

- `test_m2_the_status_sets_cover_the_api_enum_exactly` (unit/test_m_items.py)
- `test_m2_an_unknown_status_is_working_never_terminal` (unit/test_m_items.py)
- `test_m2_the_journal_keeps_the_broker_status_as_given` (unit/test_m_items.py)

## M3

- `test_m3_prices_go_out_on_the_tick_grid_in_the_safe_direction` (unit/test_m_items.py)
- `test_m3_orders_are_paged_to_the_end` (unit/test_m_items.py)
- `test_m3_fill_activities_are_paged_to_the_end` (unit/test_m_items.py)

## M4

- `test_m4_a_date_the_calendar_does_not_cover_refuses_entries` (unit/test_m_items.py)

## M5

- `test_m5_the_pdt_fields_are_never_read` (unit/test_m_items.py)

## M6

- `test_m6_a_redirect_is_refused_on_reads_and_sends` (unit/test_m_items.py)

## M7

- `test_m7_an_entry_priced_on_a_quote_from_before_the_open_is_refused` (unit/test_m_items.py)
- `test_m7_no_market_order_in_the_opening_minute` (unit/test_m_items.py)

## PR #635

- `test_pr635_a_trade_whose_protection_failed_is_still_managed` (unit/test_pr_rules.py)

## PR #636

- `test_pr636_the_health_file_is_what_the_off_host_watchdog_and_healthcheck_read` (unit/test_pr_rules.py)

## PR #637

- `test_pr637_pages_carry_no_symbol_price_or_account` (unit/test_pr_rules.py)

## PR #665

- `test_pr665_the_account_is_checked_before_any_rollback_cancel` (unit/test_pr_rules.py)

## PR #680

- `test_pr680_one_key_from_secret_files_with_no_fallback` (unit/test_pr_rules.py)

## PR #709

- `test_pr709_the_root_kill_stops_every_engine` (unit/test_pr_rules.py)

## PR #712

- `test_pr712_caps_latches_kills_and_disarming_never_block_an_exit` (unit/test_pr_rules.py)

## PR #713

- `test_pr713_an_entry_never_goes_out_without_the_guard` (unit/test_pr_rules.py)
- `test_pr713_a_flat_read_while_our_fills_say_we_hold_is_not_a_close` (unit/test_pr_rules.py)

## PR #714

- `test_pr714_after_the_close_the_account_is_still_read_and_positions_managed` (unit/test_pr_rules.py)

## PR #715

- `test_pr715_a_live_flag_that_is_not_plainly_off_refuses_to_start` (unit/test_pr_rules.py)

## PR #716

- `test_pr716_a_missing_protective_sell_is_rested_again` (unit/test_pr_rules.py)

## PR #717

- `test_pr717_a_fill_landing_between_the_reads_of_one_poll_does_not_disarm` (unit/test_pr_rules.py)
- `test_pr717_a_broken_journal_chain_refuses_arming` (unit/test_pr_rules.py)

## PR #718/#720

- `test_pr718_pr720_a_quote_from_a_feed_other_than_sip_or_opra_is_refused` (unit/test_pr_rules.py)

## PR #724

- `test_pr724_exit_codes_tell_the_truth` (unit/test_pr_rules.py)

## PR #725

- `test_pr725_a_future_dated_quote_fails_closed` (unit/test_pr_rules.py)

## Review E1

- `test_e1_an_exit_that_fills_after_its_cancel_went_unconfirmed_reduces_the_trade_and_the_rest_is_protected` (unit/test_review_fixes.py)

## Review E2

- `test_e2_a_persistent_condition_pages_again_the_next_day_and_is_resolved_when_it_clears` (unit/test_review_fixes.py)

## Review E3

- `test_e3_one_poll_reads_open_orders_and_positions_once_and_looks_up_nothing_unchanged` (unit/test_review_fixes.py)
- `test_e3_a_poll_whose_view_fails_still_runs_the_kill_and_protective_paths` (unit/test_review_fixes.py)

## Review E4

- `test_e4_an_excess_sell_seen_on_one_read_only_is_never_cancelled` (unit/test_review_fixes.py)

## Review E5

- `test_e5_an_entry_answered_429_that_was_placed_is_found_and_protected` (unit/test_review_fixes.py)

## Review E6

- `test_e6_a_flatten_without_market_data_pages_at_once_and_closes_on_the_broker_mark_after_5_minutes` (unit/test_review_fixes.py)
- `test_e6_a_positive_halt_is_waited_out_whatever_the_time` (unit/test_review_fixes.py)

## Review E7

- `test_e7_the_opening_minute_guard_is_wired_in_every_gateway` (unit/test_review_fixes.py)

## Review E8

- `test_e8_three_failed_entitlement_reads_turn_entries_off_and_a_good_read_turns_them_on` (unit/test_review_fixes.py):
  lost data entitlement turns entries off (`ENTITLEMENT_LOST`); it is not a disarm

## Review E9

- `test_e9_expiry_day_times_are_14_30_14_45_14_55_and_follow_a_half_day` (unit/test_review_fixes.py)

## Review E10

- `test_e10_option_prices_go_out_on_a_valid_grid_and_an_option_is_never_sold_at_market` (unit/test_review_fixes.py)

## Review E11

- `test_e11_with_the_lease_store_down_exits_and_stops_still_go_out_but_entries_do_not` (unit/test_review_fixes.py)
- `test_e11_every_process_has_its_own_holder_and_a_takeover_gets_a_new_token` (unit/test_review_fixes.py)

## Review E12

- `test_e12_without_a_journal_nothing_arms_and_init_creates_one_once` (unit/test_review_fixes.py)

## Review E13

- `test_e13_a_stop_limit_traded_through_and_unfilled_for_10_s_is_replaced_by_a_plain_stop` (unit/test_review_fixes.py)
- `test_e13_stocks_protect_with_a_plain_stop_by_default` (unit/test_review_fixes.py)

## Review E14

- `test_e14_the_0700_read_finds_the_previous_sessions_deliveries` (unit/test_review_fixes.py)
- `test_e14_a_delivery_is_protected_and_closed_only_on_the_owners_request` (unit/test_review_fixes.py)

## Review E16

- `test_e16_a_parent_that_fills_after_the_h1_timer_has_its_oto_leg_adopted` (unit/test_review_fixes.py)

## Review E17

- `test_e17_arming_needs_the_calendar_to_cover_today` (unit/test_review_fixes.py)

## Review E22

- `test_e22_a_cancel_intent_withdraws_the_entry_and_never_exits` (unit/test_review_fixes.py)

## Review G1

- `test_g1_a_gateway_fenced_out_cannot_cancel` (unit/test_review_fixes.py)

## Review G3

- `test_g3_no_second_stop_while_the_last_one_is_unresolved` (unit/test_review_fixes.py)

## Review G4

- `test_g4_an_exit_never_sells_into_shares_already_committed_to_resting_sells` (unit/test_review_fixes.py)

## Review G5

- `test_g5_a_restart_keeps_the_sessions_disarms` (unit/test_review_fixes.py)

## Review G6

- `test_g6_a_jobs_journal_never_writes` (unit/test_review_fixes.py)

## Review G8

- `test_g8_an_untradable_account_cannot_enter` (unit/test_review_fixes.py)

## Review G10

- `test_g10_every_trade_is_flat_by_the_close_minus_10_minutes` (unit/test_review_fixes.py)

## Review G11

- `test_g11_arming_needs_the_lease` (unit/test_review_fixes.py)

## Review G12

- `test_g12_a_restored_arming_is_checked_again` (unit/test_review_fixes.py)

## Review G13

- `test_g13_an_exit_never_sells_more_than_the_account_holds` (unit/test_review_fixes.py)

## Review G15

- `test_g15_a_contract_mismatch_disarms` (unit/test_review_fixes.py)

## Readiness audit 2026-12-05 (plan section 4 guards)

Guards that had code but no named test (tests in unit/test_readiness.py):

- `MAX_POSITIONS`: `test_max_positions_refuses_an_entry_once_the_position_count_is_reached`
- `CONCENTRATION`: `test_concentration_refuses_an_entry_above_half_of_max_gross_in_one_symbol`
- `ORDER_RATE`: `test_order_rate_refuses_an_entry_once_the_minute_is_full`
- `ENGINE_HEARTBEAT_LOST`: `test_engine_heartbeat_lost_refuses_entries_and_cancels_only_that_engines_working_entries`
  (shown red twice: with the guard's check removed, and with the kill controller's heartbeat floor removed)

Intraday margin (plan section 4; `risk/margin.py`, `MARGIN_DEFICIT`):

- `test_margin_deficit_refuses_a_stock_entry_that_would_take_the_maintenance_excess_below_zero`
- `test_margin_deficit_sizes_options_against_options_buying_power_and_refuses_an_option_deficit`
- `test_margin_deficit_refuses_while_the_account_is_already_in_deficit_or_below_last_closes_requirement`
- `test_margin_fields_are_read_from_the_account_as_the_broker_names_them`
- `test_margin_deficit_never_blocks_an_exit` (the sell reaches the broker and fills; red when `OMS.exit` refuses an
  exit as if margin-checked)
- `test_margin_deficit_reserves_working_entries_so_two_back_to_back_entries_cannot_both_pass`
- `test_account_fields_prints_the_six_margin_fields_as_numbers_only` (`python -m quantdesk_execution account-fields`)

The canary's arming values (docs/runbooks/first-contract-canary.md, step 2):

- `test_canary_arming_values_accept_the_one_contract_entry`

SLOs in the published snapshot (`Gateway.slo`; docs/engine-api.md):

- `test_slo_a_session_with_fills_publishes_non_null_slos_and_an_untouched_engine_stays_null`
- `test_slo_the_ack_time_survives_a_restart`
- `test_slo_an_ack_that_straddles_a_restart_is_not_counted`
- `test_slo_a_quote_stamped_ahead_of_the_clock_is_clamped_to_zero`
- `test_slo_a_broker_refusal_is_an_answer_and_is_timed`
- `test_slo_journal_lag_is_the_age_of_the_oldest_backlogged_record`
- `test_slo_quote_age_goes_null_two_minutes_after_the_last_entry_check`

Documentation drift: `test_every_test_named_in_docs_tests_md_exists` (unit/test_readiness.py). Its guard is this
file, not src/, so `scripts/red_green.py` cannot break it: it was shown red by hand by adding back the removed E8 name
(the one ending in "entitlement_disarms"), then green without it.

## Chaos

- `test_chaos_a_crash_between_the_outbox_write_and_the_send_never_doubles_or_guesses` (chaos/test_chaos.py)
- `test_chaos_timeout_then_404_then_a_late_fill_across_a_restart_is_booked_once` (chaos/test_chaos.py)
- `test_chaos_a_partial_fill_meets_the_wash_trade_403_and_the_stop_waits_for_the_cancel` (chaos/test_chaos.py)
- `test_chaos_the_stream_drops_mid_fill_and_polling_finishes_the_job` (chaos/test_chaos.py)
- `test_chaos_a_clock_jump_disarms_and_exits_still_work` (chaos/test_chaos.py)
- `test_chaos_a_full_disk_stops_entries_keeps_exits_and_recovers_the_chain` (chaos/test_chaos.py)
- `test_chaos_a_429_storm_refuses_entries_and_never_gives_up_on_protection` (chaos/test_chaos.py)
- `test_chaos_a_halt_during_a_kill_3_flatten_waits_then_closes_with_collars` (chaos/test_chaos.py)

## Property (Hypothesis)

- `test_the_size_respects_every_limit` (property/test_sizing.py)
- `test_more_budget_never_means_a_smaller_size` (property/test_sizing.py)
- `test_the_transition_table_is_closed_and_terminal_states_are_absorbing` (property/test_state_machine.py)
- `test_merge_never_leaves_a_terminal_state_and_never_moves_back` (property/test_state_machine.py)
- `test_any_evidence_sequence_books_each_fill_once_and_replays_identically` (property/test_state_machine.py)

## Ported from production

- `test_no_order_capable_handle_outside_the_adapter_and_the_sender` (unit/test_broker_isolation.py)
- `test_the_scan_catches_each_way_around_it` (unit/test_broker_isolation.py)
- `test_the_cancel_only_handle_exposes_look_and_cancel_only` (unit/test_broker_isolation.py)
- `test_port_a_stop_out_closes_the_trade_with_the_stop_fill_price` (unit/test_oms_ported.py)
- `test_port_a_broker_expiring_a_partially_filled_entry_is_a_position_with_a_stop` (unit/test_oms_ported.py)
- `test_port_a_submit_that_never_arrived_is_pending_and_never_resent` (unit/test_oms_ported.py)
- `test_port_a_lost_response_is_resolved_by_id` (unit/test_oms_ported.py)
- `test_port_retries_and_restops_never_reuse_an_id` (unit/test_oms_ported.py)
- `test_port_an_exit_is_deferred_when_the_stop_cancel_cannot_be_confirmed` (unit/test_oms_ported.py)
- `test_port_excess_resting_sells_are_cancelled_so_no_short_can_open` (unit/test_oms_ported.py)
- `test_port_the_trade_and_its_ids_survive_a_restart` (unit/test_oms_ported.py)
- `test_port_a_cancel_confirmed_late_is_sold_on_the_next_ask_without_a_second_stop` (unit/test_oms_ported.py)
- `test_port_an_exit_not_asked_again_gets_its_stop_back_after_the_hold` (unit/test_oms_ported.py)
- `test_port_a_partial_exit_rests_the_remainders_stop_and_counts_the_sale` (unit/test_oms_ported.py)
- `test_port_the_stop_moves_up_and_never_down` (unit/test_oms_ported.py)
- `test_port_a_refused_new_stop_puts_the_old_one_back` (unit/test_oms_ported.py)
- `test_port_a_deferred_move_lands_at_the_new_price_once_the_old_stop_is_gone` (unit/test_oms_ported.py)

## Interfaces and the rest

- `test_the_arming_comes_from_the_api_and_an_owner_disarm_there_ends_it` (unit/test_integration.py)
- `test_an_unreachable_arming_source_turns_entries_off` (unit/test_integration.py)
- `test_a_gateway_disarm_is_reported_to_the_api_as_a_control_record` (unit/test_integration.py)
- `test_an_accepted_intent_posts_an_arrival_mark` (unit/test_integration.py)
- `test_the_api_client_signs_the_get_request_line_and_reads_the_arm` (unit/test_integration.py)
- `test_market_data_quotes_fail_closed_on_unknown_halts_and_unusable_quotes` (unit/test_integration.py)
- `test_the_engine_api_authenticates_by_key_and_maps_answers_to_status_codes` (unit/test_integration.py)
- `test_a_replayed_post_is_refused` (unit/test_integration.py)
- `test_the_engine_state_holds_everything_an_engine_needs_to_trade` (unit/test_integration.py)
- `test_the_relays_serve_the_broker_bodies_cached_and_within_a_budget` (unit/test_integration.py)
- `test_the_scheduled_jobs_are_read_only_they_send_and_cancel_nothing` (unit/test_integration.py)
- `test_arm_enter_fill_and_the_oto_leg_protects` (unit/test_smoke.py)
- `test_the_stream_authenticates_listens_and_delivers_each_update_once` (unit/test_stream.py)
- `test_an_unauthorized_or_dropped_stream_reconnects_with_backoff_and_reports_down` (unit/test_stream.py)
- `test_stream_updates_resolve_legs_and_a_reconnect_re_reads_every_unresolved_leg` (unit/test_stream.py)

## Re-review (A, B, C, D5)

The re-review's items, its reviewer-GREEN guards (`G-E*`) and the core re-pin's Pager.check. Tests in
unit/test_rereview.py unless noted; E4, E8, E13 and E14 also in unit/test_review_fixes.py.

### Re-review A1

- `test_a1_an_exit_intent_shows_its_own_legs_and_fills`
- `test_a1_the_entry_record_names_its_protective_stop`

### Re-review A2

- `test_a2_a_refused_intent_reposted_is_refused_again_with_the_same_reason`

### Re-review A3

- `test_a3_protect_at_an_unchanged_level_is_already_protected`

### Re-review A (exits re-posted)

- `test_a_an_exit_refused_for_a_passing_reason_goes_out_when_re_posted`

### Re-review A4

- `test_a4_an_exit_with_reason_dne_expiry_sends_do_not_exercise`

### Re-review A5

- `test_a5_kill_state_is_an_integer`

### Re-review E5

- `test_e5_an_entry_refused_403_but_placed_is_resolved_by_id_and_the_engine_hears_503_until_known`
- `test_e5_a_lookup_that_finds_other_terms_is_not_evidence`

### Re-review B (b)

- `test_bb_no_market_order_while_the_halt_state_is_only_unknown`
- `test_bb_repeated_sell_refusals_page_once_and_stop`

### Re-review B (c)

- `test_bc_the_close_only_window_ends_10_s_before_the_row_can_be_taken`
- `test_bc_the_lease_holder_cannot_be_set_from_the_environment`

### Re-review B (d)

- `test_bd_a_stale_view_never_sells_what_a_fresh_read_says_is_gone`

### Re-review B (d), exits

- `test_bd_an_exit_racing_a_stop_fill_closes_the_trade_and_pages_no_shortfall`

### Re-review B (e)

- `test_be_a_stop_limit_with_only_a_bid_through_its_stop_is_left_alone`

### Re-review B (f)

- `test_bf_reads_can_never_use_the_protective_window_and_relays_have_their_own`
- `test_bf_a_kill_3_flatten_sends_one_sell_per_position_per_poll`
- `test_bf_a_poll_never_holds_the_lock_across_broker_calls_for_more_than_5_s`

### Re-review E2

- `test_e2_page_keys_carry_the_new_york_date`

### Re-review E4

- `test_e4_the_oto_leg_of_a_live_entry_is_never_cancelled_as_excess`

### Re-review E24

- `test_e24_a_deposit_before_arming_does_not_mask_a_loss`

### Re-review D5

- `test_d5_reads_back_off_when_the_broker_is_unreachable_and_page_after_60_s`
- `test_d5_the_gateway_pages_a_broker_outage_past_60_s`

### Re-review guard E1

- `test_g_e1_the_stop_is_sized_to_what_is_actually_held`

### Re-review guard E3

- `test_g_e3_a_view_older_than_30_s_is_never_used`
- `test_g_e3_the_resolver_looks_up_at_most_5_legs_a_minute`

### Re-review guard E5

- `test_g_e5_a_lookup_never_takes_an_order_with_other_terms_as_evidence`

### Re-review guard E8

- `test_g_e8_an_unreadable_entitlement_is_not_ok`

### Re-review guard E10

- `test_g_e10_a_given_up_trade_tries_one_close_a_minute`

### Re-review guard E12

- `test_g_e12_a_torn_journal_starts_close_only`

### Re-review guard E13

- `test_g_e13_a_halted_quote_never_replaces_a_stop_limit`

### Re-review guard E14

- `test_g_e14_a_short_delivery_is_never_touched`

### Re-review guard E16

- `test_g_e16_a_late_leg_is_adopted_only_while_it_can_fill`

### Re-review guard E18

- `test_g_e18_a_disarm_is_written_to_its_own_file`

### Re-review guard E19

- `test_g_e19_protective_stop_limits_round_their_limit_down`

### Re-review guard E20

- `test_g_e20_qty_available_bounds_a_sell`

### Re-review guard E21

- `test_g_e21_a_refused_send_is_looked_up_once_by_id`

### Re-review guard E22

- `test_g_e22_a_cancel_from_another_engine_is_refused`

### Re-review guard E23

- `test_g_e23_the_internal_engine_never_trips_the_correlated_latch`

### Re-review guard E25

- `test_g_e25_the_live_key_client_trusts_nothing_from_the_environment`

### Re-review guard E26

- `test_g_e26_lease_queries_carry_a_statement_timeout`

### Pager.check (core bf506f0)

- `test_pager_check_a_lost_page_turns_entries_off_and_a_good_check_turns_them_on`

## Live-path loopholes (review of 2026-12-06, PR #8)

### F1 (unknown halt state: bounded flatten, confirmed halt never counts)

- `test_f1_a_confirmed_halt_never_counts_toward_the_unknown_bound` (unit/test_live_path_loopholes.py)
- `test_f1_a_confirmed_halt_still_blocks_the_flatten_past_the_bound` (unit/test_live_path_loopholes.py)
- `test_f1_a_confirmed_halt_with_a_zero_bid_never_counts_toward_the_unknown_bound` (unit/test_live_path_loopholes.py)
- `test_f1_an_engine_exit_on_an_unknown_halt_state_still_defers` (unit/test_live_path_loopholes.py)
- `test_f1_flatten_unknown_halt_bounded_five_minutes` (unit/test_live_path_loopholes.py)
- `test_f1_stock_flatten_past_the_collars_stays_on_limits_while_unknown` (unit/test_live_path_loopholes.py)
- `test_f1_unknown_halt_with_a_zero_bid_closes_on_the_broker_mark_after_the_bound` (unit/test_live_path_loopholes.py)

### F2 (zero bid: no quote, no sale, FLATTEN_NO_BID / EXIT_NO_BID)

- `test_f2_a_delivery_close_on_a_zero_bid_is_refused_exit_no_bid` (unit/test_live_path_loopholes.py)
- `test_f2_a_flatten_failure_pages_its_own_code_when_it_has_one` (unit/test_live_path_loopholes.py)
- `test_f2_an_engine_exit_without_a_limit_on_a_zero_bid_is_refused_exit_no_bid` (unit/test_live_path_loopholes.py)
- `test_f2_flatten_no_bid_is_no_quote_never_sold_and_paged_once` (unit/test_live_path_loopholes.py)
- `test_f2_one_trades_flatten_failure_never_stops_the_poll` (unit/test_live_path_loopholes.py)

### F3 (do-not-exercise sweep: retries, backstop, DNE_SWEEP_FAILED)

- `test_f3_a_stale_broker_view_never_skips_the_dne_sweep` (unit/test_live_path_loopholes.py)
- `test_f3_dne_sweep_failed_pages_after_the_bound` (unit/test_live_path_loopholes.py)
- `test_f3_dne_sweep_retries_a_failed_positions_read` (unit/test_live_path_loopholes.py)
- `test_f3_no_calendar_is_a_failed_sweep_not_a_done_one` (unit/test_live_path_loopholes.py)
- `test_f3_the_backstop_job_fails_loudly_when_every_try_fails` (unit/test_live_path_loopholes.py)
- `test_f3_the_backstop_job_retries_with_backoff_then_sends` (unit/test_live_path_loopholes.py)

### F4 (broker-rejected entries: coded, counted, paged once per class)

- `test_f4_a_re_post_of_a_rejected_entry_is_counted_once` (unit/test_live_path_loopholes.py)
- `test_f4_broker_rejected_entry_is_coded_counted_and_paged_once_per_class` (unit/test_live_path_loopholes.py)

### F5 (account facts: multiplier, shorting, options level; ACCOUNT_FACTS_MISMATCH)

- `test_f5_a_non_ascii_digit_level_is_none_not_a_raise` (unit/test_live_path_loopholes.py)
- `test_f5_account_facts_are_parsed_by_their_alpaca_names_and_missing_ones_stay_none` (unit/test_live_path_loopholes.py)
- `test_f5_an_entry_is_refused_once_the_account_facts_change` (unit/test_live_path_loopholes.py)
- `test_f5_arming_is_refused_unless_the_account_facts_hold` (unit/test_live_path_loopholes.py)
- `test_f5_arming_passes_with_the_expected_account_facts` (unit/test_live_path_loopholes.py)
- `test_f5_readiness_names_the_account_facts_mismatch` (unit/test_live_path_loopholes.py)

## Owned elsewhere

- #723 (scoped, time-checked ingest): quantdesk-api.
- #718/#720 at the source (SIP only, no fallback): quantdesk-market-data; this gateway refuses any quote not tagged `sip`/`opra`.
