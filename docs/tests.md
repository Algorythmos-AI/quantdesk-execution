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
- `test_c4_kill_2_keeps_an_option_trades_own_resting_stop` (unit/test_c_items.py)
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

### N (a failed re-fetch keeps the last good calendar; CALENDAR_REFETCH_FAILED)

- `test_n_a_failed_refetch_keeps_the_last_good_calendar_and_pages_until_a_fetch_succeeds` (unit/test_m_items.py)
- `test_n_a_kept_calendar_never_stands_in_for_a_day_it_does_not_cover` (unit/test_m_items.py)
- `test_n_a_dne_sweep_on_a_kept_calendar_that_does_not_cover_today_is_a_failed_try` (unit/test_m_items.py)
- `test_n_no_calendar_is_invented_when_none_was_ever_fetched` (unit/test_m_items.py)
- `test_n_a_calendar_that_covers_today_is_not_fetched_again` (unit/test_m_items.py; pins what was already so)
- `test_n_a_fetched_calendar_that_does_not_cover_today_is_not_paged_as_a_failed_fetch` (unit/test_m_items.py)
- `test_n_a_fetch_that_left_today_uncovered_is_tried_again_only_after_its_wait` (unit/test_m_items.py; 60 s with a
  calendar kept, 10 s with none held)
- `test_n_a_minute_of_polls_on_a_kept_calendar_fetches_once_and_refuses_no_read` (unit/test_m_items.py; the real
  adapter, its budget and the runtime's calendar source: 92 poll reads and one calendar read, none refused, the
  page fired once and not resolved)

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

## P-BUD (routine order lookups leave the protective window its floor; a close's read-backs are not held back)

- `test_pbud_the_floor_is_eight_calls_a_position_the_arming_allows_and_at_most_the_window` (unit/test_budget_floor.py)
- `test_pbud_routine_lookups_with_the_routine_window_full_take_only_what_lies_above_the_floor` (unit/test_budget_floor.py)
- `test_pbud_after_lookups_hammered_the_budget_a_protective_call_still_goes_out` (unit/test_budget_floor.py)
- `test_pbud_a_priority_lookup_uses_the_routine_window_first_and_then_every_protective_call` (unit/test_budget_floor.py)
- `test_pbud_a_routine_lookup_borrows_only_above_the_floor_and_uses_routine_first` (unit/test_budget_floor.py)
- `test_pbud_in_a_cool_down_routine_lookups_are_refused_and_protective_calls_and_their_lookups_go_out` (unit/test_budget_floor.py)
- `test_pbud_one_close_is_five_protective_calls_and_its_read_backs_and_the_exit_asks_for_room_first` (unit/test_budget_floor.py)
- `test_pbud_with_the_routine_window_full_the_sells_of_one_two_and_four_positions_go_out` (unit/test_budget_floor.py)
- `test_pbud_a_cancel_s_confirmation_is_not_refused_while_routine_lookups_are` (unit/test_budget_floor.py)
- `test_pbud_the_adapter_counts_each_call_in_its_window` (unit/test_budget_floor.py)
- `test_pbud_the_protective_paths_ask_for_priority_lookups_and_the_routine_ones_do_not` (unit/test_budget_floor.py)
- `test_pbud_an_arming_sizes_the_floor_from_its_max_positions_and_never_shrinks_it_under_open_trades` (unit/test_budget_floor.py)
- `test_pbud_read_backs_never_take_the_last_two_protective_calls_so_a_send_always_has_one` (unit/test_budget_floor.py)
- `test_lookups_never_leave_fewer_protective_calls_than_the_floor` (property/test_budget_floor.py)
- `test_pbud_a_close_holds_its_tail_before_the_cancel_and_gives_back_what_it_did_not_use` (unit/test_budget_floor.py)
- `test_pbud_a_stop_cancelled_for_an_exit_is_always_followed_by_a_sell_or_by_the_stop_again` (unit/test_budget_floor.py): slow cancels confirmed in the same call or polls later, a refused sell, tight windows, the exit asked again or not
- `test_pbud_a_partial_exit_whose_sell_is_refused_ends_with_every_lot_under_a_stop` (unit/test_budget_floor.py)
- `test_pbud_a_stop_of_the_wrong_size_is_kept_when_its_cancel_and_the_new_stop_cannot_be_held` (unit/test_budget_floor.py)
- `test_pbud_entries_that_run_out_of_time_leave_the_next_exit_its_room` (unit/test_budget_floor.py)
- `test_pbud_an_engine_s_cancel_of_its_entry_is_routine_traffic_and_a_kill_s_is_protective` (unit/test_budget_floor.py)
- `test_pbud_protect_reads_a_stop_that_left_the_open_orders_and_rests_it_again_with_the_routine_window_full` (unit/test_budget_floor.py)
- `test_pbud_a_reserve_is_all_or_nothing_is_debited_at_once_and_tops_up_to_the_number_asked` (unit/test_budget_floor.py)
- `test_pbud_only_the_trade_s_own_calls_use_what_it_holds_and_each_kind_leaves_what_comes_after_it` (unit/test_budget_floor.py)
- `test_pbud_a_read_back_uses_the_windows_first_and_a_held_call_only_above_what_its_path_keeps` (unit/test_budget_floor.py)
- `test_pbud_a_held_call_stays_held_with_no_time_limit_and_is_counted_as_a_call_when_it_is_used` (unit/test_budget_floor.py)
- `test_pbud_a_partial_exit_under_a_slow_cancel_and_full_windows_never_leaves_lots_without_a_stop_or_its_calls` (unit/test_budget_floor.py)
- `test_pbud_a_cancel_is_remembered_as_asked_unless_it_was_not_sent_or_the_broker_refused_it` (unit/test_budget_floor.py)
- `test_pbud_what_a_trade_still_holds_goes_back_once_every_lot_is_under_a_stop_it_never_asked_to_cancel` (unit/test_budget_floor.py)
- `test_pbud_a_stop_whose_cancel_was_asked_keeps_the_trade_s_calls_until_the_cancel_is_taken_as_lost` (unit/test_budget_floor.py)
- `test_pbud_a_cancel_asked_again_starts_its_wait_again_and_a_failed_fresh_read_gives_nothing_back` (unit/test_budget_floor.py)
- `test_pbud_three_trades_whose_cancels_never_land_give_their_held_calls_back` (unit/test_budget_floor.py)
- `test_pbud_a_cancel_is_not_taken_as_lost_while_the_exit_still_asks_and_its_repeats_are_refused` (unit/test_budget_floor.py)
- `test_pbud_a_stop_is_moved_only_with_its_cancel_the_read_and_the_new_stop_held` (unit/test_budget_floor.py)
- `test_pbud_a_move_s_cancel_goes_out_on_a_call_the_trade_holds_when_the_windows_fill_after_its_read` (unit/test_budget_floor.py)
- `test_pbud_a_stop_move_held_back_for_the_budget_is_made_by_a_later_poll_without_being_posted_again` (unit/test_budget_floor.py)
- `test_pbud_of_two_stop_levels_asked_while_the_move_is_held_back_the_higher_is_the_one_rested` (unit/test_budget_floor.py)
- `test_pbud_a_stop_move_held_back_is_dropped_when_the_trade_is_closed` (unit/test_budget_floor.py)
- `test_pbud_a_stop_put_back_after_an_exit_that_did_not_fill_rests_at_the_remembered_level_once` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_waits_while_the_trade_is_exiting` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_whose_cancel_is_out_is_not_asked_again_and_rests_when_it_lands` (unit/test_budget_floor.py)
- `test_pbud_a_stop_the_broker_removed_while_its_move_waits_for_the_budget_is_missing` (unit/test_budget_floor.py)
- `test_pbud_a_stop_the_broker_removed_after_a_move_whose_read_failed_is_missing` (unit/test_budget_floor.py)
- `test_pbud_a_stop_whose_cancel_a_move_asked_is_not_missing_when_it_ends` (unit/test_budget_floor.py)
- `test_pbud_a_stop_move_held_back_is_still_made_after_a_restart` (unit/test_budget_floor.py)
- `test_pbud_a_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_whose_cancel_is_not_taken_waits_longer_each_time` (unit/test_budget_floor.py)
- `test_pbud_the_wait_of_a_remembered_stop_move_is_sixty_seconds_at_most` (unit/test_budget_floor.py)
- `test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_stop_cancels` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_is_tried_only_with_room_left_for_a_flatten_of_every_trade` (unit/test_budget_floor.py)
- `test_pbud_no_remembered_stop_move_is_tried_for_a_minute_after_a_flatten_was_asked` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_reads_and_cancels_nothing_while_another_writer_has_the_lease` (unit/test_budget_floor.py)
- `test_pbud_a_resize_whose_stop_cancel_the_broker_does_not_take_is_not_followed_by_confirmation_reads` (unit/test_budget_floor.py)
- `test_pbud_a_kill_flatten_goes_out_at_any_poll_of_a_minute_of_refused_resize_cancels` (unit/test_budget_floor.py)
- `test_pbud_a_stop_for_fewer_lots_than_held_is_resized_again_within_fifteen_seconds` (unit/test_budget_floor.py)
- `test_pbud_a_stop_for_more_lots_than_held_waits_up_to_a_minute_between_resizes` (unit/test_budget_floor.py)
- `test_pbud_the_wait_of_a_resize_starts_again_once_the_stop_is_read_at_the_right_size` (unit/test_budget_floor.py)
- `test_pbud_a_stop_for_fewer_lots_than_held_that_waits_is_paged_once_and_resolved_when_it_is_resized` (unit/test_budget_floor.py)
- `test_pbud_a_trade_closed_while_its_short_stop_waited_has_that_page_resolved` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_that_waits_for_the_budget_is_noted_every_five_minutes` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_that_has_waited_over_ten_minutes_is_paged_once` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_is_not_paged_as_waiting_while_its_trade_is_not_open` (unit/test_budget_floor.py)
- `test_pbud_a_second_wait_of_a_remembered_stop_move_starts_its_ten_minutes_anew` (unit/test_budget_floor.py)
- `test_pbud_a_trade_file_with_a_remembered_level_and_no_start_of_its_wait_counts_from_first_sight` (unit/test_budget_floor.py)
- `test_pbud_the_mark_of_a_lost_cancel_goes_when_the_stop_is_read_resting_again` (unit/test_budget_floor.py)
- `test_pbud_the_mark_set_by_a_remembered_move_is_on_disk_and_holds_through_a_restart` (unit/test_budget_floor.py)
- `test_pbud_a_new_process_keeps_the_mark_of_a_cancel_that_is_out_while_the_stop_reads_as_resting` (unit/test_budget_floor.py)
- `test_pbud_with_no_bid_a_remembered_level_is_held_against_the_last_price_known` (unit/test_budget_floor.py)
- `test_pbud_a_quote_with_no_bid_says_nothing_of_whether_the_market_has_reached_the_level` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_stop_move_waits_through_an_exit_s_hold_and_is_made_after_it` (unit/test_budget_floor.py)
- `test_pbud_a_remembered_level_at_or_above_the_bid_is_dropped_without_a_cancel` (unit/test_budget_floor.py)
- `test_pbud_a_stop_put_back_after_its_cancel_landed_is_not_rested_at_a_level_the_market_has_passed` (unit/test_budget_floor.py)
- `test_pbud_no_stop_of_a_trade_is_cancelled_unless_the_trade_holds_the_calls_that_rest_it_again` (unit/test_budget_floor.py)
- `test_pbud_a_trade_s_stop_beyond_the_position_is_cancelled_only_with_its_calls_held` (unit/test_budget_floor.py)
- `test_pbud_reconcile_gives_back_only_calls_it_held_itself_for_a_cancel_that_was_not_asked` (unit/test_budget_floor.py)
- `test_pbud_a_move_that_sent_no_cancel_gives_back_only_the_calls_it_held_itself` (unit/test_budget_floor.py)
- `test_pbud_an_exit_that_cannot_go_on_does_not_keep_a_lost_cancel_waiting_or_its_calls_held` (unit/test_budget_floor.py)
- `test_pbud_three_partials_at_once_with_cancels_landing_forty_seconds_apart_keep_the_read_and_the_stop_held` (unit/test_budget_floor.py)
- `test_pbud_a_partial_goes_on_only_while_the_trade_holds_all_that_follows_and_else_the_whole_stop_goes_back` (unit/test_budget_floor.py)
- `test_pbud_an_entry_s_cancel_is_routine_traffic_that_a_cool_down_does_not_hold_back` (unit/test_budget_floor.py)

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
- `test_e14_the_0700_read_after_a_friday_holiday_reads_every_date_since_the_previous_session` (unit/test_review_fixes.py)
- `test_e14_the_0700_read_refuses_a_previous_session_too_far_back` (unit/test_review_fixes.py)
- `test_e14_a_delivery_is_protected_and_closed_only_on_the_owners_request` (unit/test_review_fixes.py)
- `test_e14_a_delivery_that_is_sold_is_not_opened_again_from_positions_read_before_the_sale` (unit/test_review_fixes.py)
- `test_e14_lots_that_remain_when_the_delivery_is_sold_are_paged_and_not_taken_for_it` (unit/test_review_fixes.py)
- `test_e14_one_trade_holds_every_delivery_of_the_stock_and_its_sale_closes_them_all` (unit/test_review_fixes.py)
- `test_e14_a_later_delivery_of_the_stock_gets_a_stop_for_its_own_lots_only_when_the_first_is_sold` (unit/test_review_fixes.py)
- `test_e14_shares_beyond_the_deliveries_are_paged_a_delivery_is_not_counted_twice` (unit/test_review_fixes.py)
- `test_e14_only_a_delivery_sold_today_in_new_york_keeps_the_next_one_s_stop_to_its_own_shares` (unit/test_review_fixes.py)
- `test_e14_the_sale_of_one_stock_s_delivery_leaves_another_stock_s_open` (unit/test_review_fixes.py)
- `test_e14_a_delivery_sold_on_an_earlier_day_is_never_opened_again` (unit/test_review_fixes.py)
- `test_e14_a_sale_whose_time_cannot_be_read_counts_as_today_and_ends_no_poll` (unit/test_review_fixes.py)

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

## O1 (an option entry's stop is below its entry limit, and its stop limit is not above its stop; ENTRY_STOP_NOT_BELOW, ENTRY_STOP_LIMIT_ABOVE_STOP)

- `test_o1_an_option_entry_whose_stop_is_not_below_its_limit_is_refused_and_nothing_is_sent` (unit/test_live_path_loopholes.py)
- `test_o1_an_option_entry_whose_stop_is_below_its_limit_is_still_accepted` (unit/test_live_path_loopholes.py)
- `test_o1_an_option_entry_stop_at_or_above_the_entry_limit_is_refused` (unit/test_mutants_risk_guard.py)
- `test_o1_a_limit_that_is_not_a_price_never_proves_the_stop_is_below_it` (unit/test_mutants_risk_guard.py)
- `test_o1_a_stock_entry_is_not_measured_on_the_option_grid` (unit/test_mutants_risk_guard.py)
- `test_o1_an_option_entry_whose_stop_limit_is_above_its_stop_is_refused_and_nothing_is_sent` (unit/test_live_path_loopholes.py)
- `test_o1_an_option_entry_whose_stop_limit_is_at_or_below_its_stop_is_still_accepted` (unit/test_live_path_loopholes.py)
- `test_o1_an_option_entry_stop_limit_above_its_stop_or_not_a_price_is_refused` (unit/test_mutants_risk_guard.py)
- `test_o1_a_stop_limit_is_measured_only_with_a_stop_and_only_for_an_option` (unit/test_mutants_risk_guard.py)
- `test_o1_an_option_entry_with_no_stop_is_refused_with_one_code` (unit/test_mutants_risk_guard.py)
- `test_to_tick_refuses_a_direction_that_is_not_up_or_down` (unit/test_mutants_pure.py): a tick direction is "up" or "down"; anything else raises, so the check refuses


## G-D5 (an option entry's stop, as sent, is below the bid it was judged on; ENTRY_STOP_AT_BID)

- `test_g_d5_an_option_entry_whose_stop_is_at_or_above_the_bid_is_refused_and_nothing_is_sent` (unit/test_live_path_loopholes.py)
- `test_g_d5_an_option_entry_stop_at_or_above_the_bid_is_refused` (unit/test_mutants_risk_guard.py)
- `test_g_d5_a_bid_that_is_not_a_price_never_proves_the_stop_is_below_it` (unit/test_mutants_risk_guard.py)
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

O2, a publish after an order or fill event (`jobs.EventPublisher`; unit/test_event_publish.py, unit/test_o2_lease_health.py):

- `test_o2_an_order_event_triggers_a_publish_within_a_second`
- `test_o2_each_order_step_grows_the_journal_the_publisher_watches`
- `test_o2_a_burst_of_events_is_a_bounded_number_of_publishes_and_the_last_event_is_covered`
- `test_o2_the_wait_after_a_publish_is_a_second_per_signed_send`
- `test_o2_publish_counts_its_sends_and_marks_events_only_when_the_api_took_them`
- `test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock`
- `test_o2_a_hung_api_never_delays_a_submit_or_a_poll_and_holds_one_thread`
- `test_o2_a_failed_publish_is_not_retried_in_a_loop`
- `test_o2_an_order_step_while_the_journal_is_down_still_triggers_a_publish`
- `test_o2_a_publish_that_raises_never_ends_the_publisher`
- `test_o2_shutdown_ends_the_thread_and_a_publish_stuck_in_the_api_is_only_a_daemon_thread`
- `test_o2_the_serve_loop_s_first_tick_starts_the_watcher_and_an_event_is_published_with_no_further_tick`
- `test_o2_the_tick_pings_only_while_the_journal_is_healthy_and_does_nothing_after_the_stop`
- `test_o2_1200_pending_order_events_all_reach_the_api_in_one_publish_and_a_fresh_one_right_after`
- `test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches`
- `test_o2_a_tick_that_falls_in_a_drain_makes_the_drain_s_next_step_a_whole_publish`
- `test_o2_publish_events_says_more_only_for_a_full_batch_the_api_took`
- `test_o2_a_journal_that_cannot_be_read_still_lets_the_snapshot_and_the_health_document_out`
- `test_o2_an_event_seen_while_a_publish_is_in_flight_is_published_when_that_one_ends`
- `test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count`
- `test_o2_an_error_in_the_watcher_s_own_loop_is_logged_and_the_watcher_goes_on`
- `test_o2_a_first_read_of_the_journal_s_length_that_fails_does_not_end_the_watcher`
- `test_o2_a_tick_that_falls_in_the_last_step_of_a_drain_gets_one_whole_publish_after_it`
- `test_o2_a_tick_at_the_very_end_of_a_flight_is_noted_before_the_release_or_runs_itself`
- `test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held`
- `test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged`
- `test_o2_a_refusal_that_is_not_about_the_event_itself_is_never_passed_over`
- `test_o2_an_event_ahead_of_the_api_s_clock_is_set_aside_paged_and_sent_again_until_taken`
- `test_o2_an_event_set_aside_that_is_then_refused_for_another_reason_is_held_and_paged_never_dropped`
- `test_o2_an_event_set_aside_and_refused_goes_behind_the_others_set_aside`
- `test_o2_with_the_set_aside_full_an_event_ahead_of_the_clock_is_held_and_paged`
- `test_o2_a_publish_that_cannot_have_the_gateway_lock_in_half_a_second_skips_the_beat`
- `test_o2_after_a_refusal_the_batch_grows_back_as_batches_are_taken`
- `test_o2_the_api_client_reports_a_409_and_a_422_on_order_events_and_still_counts_a_409_on_a_snapshot`
- `test_o2_the_feed_pages_go_out_at_four_between_the_warnings_and_every_other_page`
- `test_o2_the_health_document_reads_no_lease_store`
- `test_o2_the_health_document_shows_the_lease_not_held_once_a_renewal_fails_and_held_again_after_one_is_granted`
- `test_o2_a_lease_taken_by_another_writer_shows_not_held_once_a_store_check_or_a_poll_finds_it`
- `test_o2_the_health_document_shows_a_lease_run_out_by_its_own_clock_as_not_held`
- `test_o2_the_lease_is_held_up_to_the_end_of_its_local_window_and_not_after`
- `test_o2_a_lease_read_on_a_new_connection_carries_the_statement_timeout`
- `test_o2_a_connection_whose_setup_failed_is_not_kept`
- `test_o2_a_held_page_is_only_logged_even_with_a_pager`
- `test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick`
- `test_o2_the_publish_reads_only_the_journal_s_new_lines_and_does_not_open_it_when_it_has_not_grown`
- `test_o2_a_drain_in_many_batches_reads_the_journal_once`
- `test_o2_after_a_restart_the_journal_is_read_in_parts_no_longer_than_the_cap`
- `test_o2_order_events_that_share_one_seq_in_the_journal_are_each_sent_and_none_is_passed_by_the_mark`
- `test_o2_the_order_events_of_a_journal_outage_reach_the_api_each_under_its_own_key`
- `test_o2_a_journal_whose_new_part_breaks_the_chain_stops_the_feed_and_not_the_heartbeat`
- `test_o2_when_the_api_calls_every_order_event_invalid_none_is_passed_over`
- `test_o2_an_invalid_order_event_with_none_after_it_is_held_until_a_later_one_is_taken`
- `test_o2_a_batch_the_api_calls_too_large_is_halved_without_a_page`
- `test_o2_an_api_that_refuses_the_key_is_paged_at_once`
- `test_o2_order_events_held_for_ten_minutes_are_paged`
- `test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes`
- `test_o2_marking_events_published_does_not_take_the_gateway_lock`
- `test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails`
- `test_o2_a_busy_gateway_lock_is_logged_when_it_becomes_busy_and_when_it_clears`
- `test_o2_a_lost_page_still_turns_entries_off_when_another_page_was_fired_after_it`
- `test_o2_pages_without_a_pager_only_log_and_with_one_fire_and_resolve_under_the_page_s_key`
- `test_o2_pages_say_a_lapsed_end_and_a_held_page_and_send_warnings_at_three_feed_pages_at_four`
- `test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path`
- `test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits`
- `test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick`
- `test_chained_gives_the_complete_lines_the_bytes_they_take_and_the_last_line_s_digest` (unit/test_mutants_outbox_journal.py)
- `test_chained_leaves_a_torn_tail_unread` (unit/test_mutants_outbox_journal.py)
- `test_chained_refuses_a_line_that_is_no_object_or_does_not_continue_the_chain` (unit/test_mutants_outbox_journal.py)
- `test_chained_refuses_a_part_that_starts_after_another_line_or_has_a_line_cut_out` (unit/test_mutants_outbox_journal.py)
- `test_tail_reads_every_line_once_with_its_number_and_then_only_the_new_bytes` (unit/test_mutants_outbox_journal.py)
- `test_tail_never_reads_more_than_its_cap_at_once_and_says_when_more_is_waiting` (unit/test_mutants_outbox_journal.py)
- `test_tail_refuses_a_line_longer_than_one_read_a_shorter_file_and_a_broken_chain_and_keeps_its_place` (unit/test_mutants_outbox_journal.py)
- `test_tail_reads_under_the_ledger_s_shared_lock` (unit/test_mutants_outbox_journal.py)
- `test_try_recover_gives_each_backlogged_order_event_the_seq_of_the_line_it_is_written_as` (unit/test_mutants_outbox_journal.py)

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

## E5

The armed marker is on while the gateway is armed, while a restore waits for the first reconcile and while a
trade is open (a disarm, an expiry or an arming withdrawn never removes it then), and off otherwise; only the process that holds the lease and writes the journal writes or removes it
(unit/test_armed_marker.py).

- `test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_source_has_no_arming`
- `test_e5_a_marker_with_no_gateway_behind_it_at_all_is_gone_after_one_poll`
- `test_e5_a_marker_left_from_before_a_restart_stays_while_the_arm_source_or_the_account_cannot_be_read`
- `test_e5_an_unreadable_source_keeps_no_marker_for_an_arming_that_expired_or_was_disarmed`
- `test_e5_an_arming_taken_while_the_lease_store_blips_has_its_marker_at_the_next_poll`
- `test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_record_is_invalid`
- `test_e5_a_marker_left_from_before_a_restart_stays_when_the_pre_arm_checks_refuse_a_restore_that_still_stands`
- `test_e5_a_new_arming_the_pre_arm_checks_refuse_leaves_no_marker`
- `test_e5_a_restore_that_passes_keeps_the_marker_on_and_an_armed_gateway_keeps_it_poll_after_poll`
- `test_e5_an_arming_that_ends_at_its_expiry_takes_the_marker_with_it`
- `test_e5_a_restore_with_the_session_s_disarm_leaves_no_marker`
- `test_e5_a_gateway_that_does_not_hold_the_lease_never_takes_the_marker_away`
- `test_e5_a_gateway_on_a_read_only_journal_never_takes_the_marker_away`
- `test_e5_an_armed_gateway_whose_marker_is_missing_writes_it_again_and_does_not_rewrite_one_that_is_there`
- `test_e5_a_restore_that_waits_for_the_first_reconcile_keeps_the_marker_only_for_the_journal_s_own_arming`
- `test_e5_a_restore_that_waited_and_whose_arming_is_then_withdrawn_loses_the_marker`
- `test_e5_a_marker_left_from_before_a_restart_stays_while_a_trade_is_open`
- `test_e5_a_second_gateway_that_disarms_never_takes_the_serving_one_s_marker`
- `test_e5_the_gateway_that_holds_the_lease_takes_the_marker_away_when_it_disarms`
- `test_e5_a_gateway_that_disarms_with_a_trade_open_keeps_the_marker_until_the_trade_is_closed`
- `test_e5_an_arming_that_expires_with_a_trade_open_keeps_the_marker`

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

## C3-P and night B, case 3 (lookups of single orders without an answer)

unit/test_order_lookups.py (the pause of one order, whose turn it is) and unit/test_entry_from_list.py (the entry found
in the order list). `doubles/real_reads.py` puts the real adapter's reads, pauses and call budget in front of the double.

unit/test_sell_unread.py (a sell no lookup answers for, V3-6; an order every lookup answers "not there" for, V3-1) and
unit/test_lost_order_edges.py (each edge of the rule that settles a lost order, V3-7).

unit/test_two_stops.py (a trade with two stops, on a broker that refuses a sell beyond the free lots and on one that
takes it, LO-1), unit/test_own_id_pauses.py (one pause per order for lookups by our own id, LO-3) and
unit/test_closes_under_load.py (closes with every routine call used, LO-4). LO-2 and LO-5: see `scripts/red_green.py`.
unit/test_silent_gap.py (lots with no stop and no sell that can fill are paged, LO-6 and V3-9),
unit/test_closed_trade_leaves_nothing.py (LO-7) and unit/test_told_by_the_list.py (LO-8). LO-10 (a stop that filled
beside a lot no trade owns; wrong views, failed reads and leftovers that cost calls) is in unit/test_two_stops.py
and unit/test_closed_trade_leaves_nothing.py. unit/test_gone_by_the_views.py: when the views alone end a stop (LO-12, LO-15, LO-17).
unit/test_refused_second_stop.py: a stop or a sell refused beside a stop nothing shows (LO-16), with
`test_lo16_refused_four_times_and_then_the_first_stop_shows_up`.
unit/test_second_stop_prices.py: the price goes through both stops, with a broker that refuses a second one and one that takes it (LO-18),
and `test_lo15_a_lost_cancel_with_dead_lookups_puts_no_second_sell_out` (LO-15).
unit/test_fill_without_price.py: a fill told without its price: the stop, the price and the loss (LO-19).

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

### L1 (the poll cadence fits the routine read pool, stream up or down)

- `test_l1_a_minute_of_polls_fits_the_routine_read_pool_stream_up_or_down` (unit/test_review_fixes.py; polls a
  minute x reads a poll from `__main__`'s waits, `CLOCK_EVERY_S` and `ROUTINE_PER_MIN`, then a minute of polls counted
  by the real adapter's budget)
- `test_l1_the_stream_down_wait_is_never_shorter_than_the_stream_up_wait` (unit/test_review_fixes.py)
- `test_l1_the_stream_up_poll_takes_92_of_the_100_routine_reads` (unit/test_review_fixes.py)
- `test_l1_a_minute_of_the_serve_loop_waits_the_poll_wait_after_every_poll_and_no_read_is_refused`
  (unit/test_review_fixes.py; the loop the gateway runs, `serve_loop`, on the real adapter and budget)
- `test_l1_the_serve_loop_waits_on_stop_itself_so_one_poll_runs_before_a_stop_half_a_second_later` (unit/test_review_fixes.py)
- `test_l1_the_serve_loop_ticks_first_and_then_once_a_minute_and_outlives_a_failing_poll` (unit/test_review_fixes.py)
- `test_l1_the_serve_loop_does_not_poll_once_stop_is_set` (unit/test_review_fixes.py)
- `test_l1_serve_starts_the_loop_with_its_own_wait_and_the_poll_writes_health` (unit/test_review_fixes.py)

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

- `test_pager_check_a_lost_page_turns_entries_off_and_a_good_check_does_not_turn_them_on`

### W2, W3: a lost page holds for the New York day; no pager, no entries (plan-safety 2026-12-18, A3)

- `test_page_lost_stays_until_the_next_new_york_day`
- `test_page_lost_survives_a_gateway_restart`
- `test_a_corrupt_page_lost_file_keeps_entries_off`
- `test_no_pager_means_no_entries_and_exits_still_run`
- `test_page_lost_never_blocks_an_exit`
- `test_a_clock_set_back_keeps_the_loss`
- `test_a_forward_clock_step_then_correction_holds_again`
- `test_a_job_never_writes_page_lost_json`

### A9: the 09:05 pager check; arming refuses PAGER_UNVERIFIED; a later passing check ends PAGE_LOST (plan-safety 2026-12-18)

`tests/unit/test_pager_check.py`. Core v0.4.0 (db5e664); the lost-page double in `test_event_publish.py` is now core's
real `Alerts` on a refusing mock wire (`test_o2_a_lost_page_still_turns_entries_off_when_another_page_was_fired_after_it`).

- `test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED` (one case each: `missing`, `unreadable`,
  `malformed_json`, `not_an_object`, `too_deep_to_parse`, `wrong_schema`, `no_ny_date`, `bad_ny_date`, `yesterday`,
  `tomorrow`, `dated_tomorrow_stamped_now`, `ts_on_another_day`, `ts_without_offset`, `ts_ahead_of_the_clock`,
  `channels_not_a_mapping`, `pushover_only`, `telegram_only`, `a_third_channel`, `pushover_not_configured`,
  `telegram_not_configured`, `pushover_refused`, `telegram_refused`, `pushover_unreachable`, `telegram_unreachable`,
  `accepted_spelled_otherwise`, `accepted_as_true`)
- `test_pager_check_both_channels_accepted_today_arms`
- `test_pager_check_taken_after_midnight_new_york_is_today_s_whatever_the_utc_date`
- `test_pager_check_without_pushover_means_arming_is_never_possible`
- `test_a_malformed_or_half_present_pushover_pair_keeps_telegram_and_refuses_arming` (R1)
- `test_the_gateway_is_told_which_channels_its_own_pager_has`
- `test_a_refused_arming_passes_once_the_09_05_check_passes`
- `test_a_later_failed_check_overrides_an_earlier_pass_the_same_day`
- `test_pager_unverified_is_in_the_one_refusal_list_for_09_20_and_arming`
- `test_pager_unverified_never_turns_entries_off_or_blocks_an_exit`
- `test_pager_unverified_is_not_a_fit_word`
- `test_pager_check_writes_one_verdict_per_channel_and_spools_nothing`
- `test_pager_check_a_channel_that_did_not_accept_exits_3`
- `test_pager_check_without_pushover_writes_not_configured`
- `test_pager_check_a_probe_that_raises_or_answers_nonsense_is_unreachable`
- `test_pager_check_that_cannot_write_its_verdict_fails_and_leaves_no_pass`
- `test_a_pager_check_killed_while_probing_leaves_no_earlier_pass`
- `test_a_pager_check_that_cannot_remove_the_old_verdict_exits_1_without_probing`
- `test_a_pager_check_that_cannot_remove_the_old_pass_overwrites_it_with_a_failing_verdict`
- `test_durable_remove_removes_a_file_and_passes_when_it_is_already_gone`
- `test_pager_check_command_builds_no_gateway_and_no_pager`
- `test_page_lost_clears_on_a_passing_pager_check_taken_after_the_loss`
- `test_a_pager_check_from_before_the_loss_never_clears_it`
- `test_a_failed_check_after_the_loss_never_clears_it_and_a_later_failure_brings_it_back`
- `test_a_check_stamped_ahead_of_the_clock_never_clears_page_lost`
- `test_a_loss_without_a_readable_time_is_never_cleared_by_a_check`
- `test_a_loss_held_in_memory_only_is_never_cleared_by_a_check`
- `test_a_second_loss_after_a_clearing_check_holds_again`
- `test_a_job_pager_never_claims_the_gateway_s_lost_page_marker`
- `test_a_job_delivers_its_pages_before_it_exits`
- `test_a_job_whose_priority_5_page_is_lost_exits_failed`
- `test_a_job_whose_page_is_only_spooled_exits_failed`
- `test_page_lost_clears_by_check_on_a_sub_second_clock`
- `test_a_second_loss_that_could_not_be_written_is_not_ended_by_a_check_between`
- `test_a_check_stamped_ahead_of_the_gateway_clock_never_ends_a_loss`

### A9: core v0.3.1 and later; the gateway and its jobs page under their own roles

`tests/unit/test_core_roles.py`. Core v0.4.0 (db5e664) records in a priority-5 page's 60 s marker the role (`owner`)
and the `Alerts` instance that raised it: that instance claims it at 60 s, any other only at 120 s (leaving a
tombstone the raising instance collects), and with a role `Pager.close` counts the instance's own spooled, unsent
priority-5 pages as lost. Roles: the serving gateway `exec-gateway` (`/data/alerts`), every job `exec-jobs`
(`/data/alerts-jobs`), and the 09:05 pager check `exec-jobs` on `/data/alerts` (it only probes). Real core `Alerts`
and `Pager` on a tmp root, a failing mock wire and a clock the test moves; the sites are reached through
`runtime.build` and the `pager-check` command.

- `test_every_alerts_the_execution_builds_names_its_role`
- `test_no_alerts_in_src_is_built_without_a_role`
- `test_the_gateway_raises_its_own_lost_priority_5_page_at_60_s`
- `test_a_restarted_gateway_raises_its_predecessor_s_lost_page_at_120_s` (the role's accepted cost)
- `test_a_restarted_gateway_takes_no_entry_until_it_has_claimed_and_raised_its_predecessor_s_page`
- `test_the_hold_ends_once_the_predecessor_s_page_is_delivered`
- `test_the_predecessor_hold_counts_only_other_instances_markers`
- `test_an_unreadable_marker_holds_entries_until_the_sweep_claims_it_and_page_lost_after`
- `test_the_predecessor_hold_never_holds_an_exit_a_stop_or_a_flatten`
- `test_a_fault_reading_the_markers_holds_entries`
- `test_a_gateway_takes_no_entry_before_its_first_full_sweep_even_with_no_marker_left`
- `test_the_hold_ends_only_after_a_sweep_that_began_once_the_marker_went_and_hears_its_claim_first`
- `test_a_hold_that_outlasts_every_claim_is_paged_urgent`
- `test_pages_counts_the_real_pager_s_finished_sweeps`
- `test_runtime_build_wires_the_predecessor_hold_into_the_gateway`
- `test_the_lease_outlives_a_predecessor_s_claim_delay`
- `test_serve_never_releases_the_lease_on_stop`
- `test_a_job_s_lost_page_at_exit_exits_1_counted_once` (one case each: `refused`, `spooled`)
- `test_a_job_page_spooled_at_close_counts_lost_even_if_the_last_flush_sends_it` (stricter than 0.3.0)
- `test_the_core_pin_is_the_same_everywhere`
- `test_the_pin_scan_skips_a_local_mutants_folder`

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

### W1, W6: the 09:20 check reads the lease's liveness; one refusal list (plan-safety 2026-12-18, A4)

- `test_arm_window_check_passes_with_a_live_gateway_holding_the_lease`
- `test_arm_window_check_refuses_when_the_lease_is_expired`
- `test_arm_window_check_refuses_when_serves_health_is_stale_or_down`
- `test_arm_window_check_refuses_when_lease_token_disagrees_with_journal`
- `test_arm_window_check_reports_serves_own_reconcile_and_calendar_checks`
- `test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals`
- `test_arm_window_check_refuses_when_health_comes_from_a_process_without_the_lease`
- `test_arm_window_check_reads_the_lease_a_second_time_when_the_first_read_fails`
- `test_arm_window_check_passes_when_the_store_s_first_answer_is_later_than_its_limit`
- `test_arm_window_check_pages_after_two_reads_of_a_store_that_is_down`
- `test_arm_window_check_does_not_ask_again_about_a_row_it_has_read`
- `test_the_second_read_comes_after_a_slow_setup_and_before_the_store_ends_its_first_call`
- `test_a_lease_record_is_written_only_when_the_lease_was_just_granted`
- `test_a_failed_lease_record_never_runs_before_the_protective_work`
- `test_one_refusal_list_for_09_20_and_arming`

### F5 (account facts: multiplier, shorting, options level; ACCOUNT_FACTS_MISMATCH)

- `test_f5_a_non_ascii_digit_level_is_none_not_a_raise` (unit/test_live_path_loopholes.py)
- `test_f5_account_facts_are_parsed_by_their_alpaca_names_and_missing_ones_stay_none` (unit/test_live_path_loopholes.py)
- `test_f5_an_entry_is_refused_once_the_account_facts_change` (unit/test_live_path_loopholes.py)
- `test_f5_arming_is_refused_unless_the_account_facts_hold` (unit/test_live_path_loopholes.py)
- `test_f5_arming_passes_with_the_expected_account_facts` (unit/test_live_path_loopholes.py)
- `test_f5_readiness_names_the_account_facts_mismatch` (unit/test_live_path_loopholes.py)

### P-CAL (the calendar against the broker clock; a trade open with no calendar; the sweep guard; the daily fetch)

- `test_pcal1_an_empty_calendar_answer_is_a_failed_read` (unit/test_calendar_safety.py)
- `test_pcal1_the_broker_clock_contradicts_a_calendar_with_no_session_today_only_when_it_shows_one` (unit/test_calendar_safety.py)
- `test_pcal1_a_clock_read_on_another_day_contradicts_nothing` (unit/test_calendar_safety.py)
- `test_pcal1_a_contradicted_calendar_refuses_entries_is_fetched_again_each_minute_and_clears` (unit/test_calendar_safety.py)
- `test_pcal2_a_trade_open_with_no_calendar_for_today_is_paged_once_a_day_while_it_lasts` (unit/test_calendar_safety.py)
- `test_pcal2_a_trade_open_on_a_calendar_that_does_not_cover_today_is_paged_too` (unit/test_calendar_safety.py)
- `test_pcal2_no_calendar_with_no_trade_open_is_not_that_page` (unit/test_calendar_safety.py)
- `test_pcal3_a_held_option_expiring_after_the_calendar_ends_does_not_stop_the_poll` (unit/test_calendar_safety.py)
- `test_pcal3_an_expiry_the_calendar_cannot_place_is_today_unless_a_later_session_is_held` (unit/test_calendar_safety.py)
- `test_pcal4_the_calendar_is_fetched_again_once_each_new_york_day_and_a_failed_fetch_keeps_it` (unit/test_calendar_safety.py)
- `test_pcal5_the_expiry_job_finds_a_session_the_calendar_lacks_and_fails_loudly_with_an_option_held`
- `test_pcal5_the_expiry_job_times_itself_off_the_earlier_close_the_clock_shows`
- `test_pcal6_a_close_the_clock_shows_that_is_not_the_calendar_s_pages_and_the_earlier_one_times_the_flatten`
- `test_pcal6_the_do_not_exercise_sweep_is_timed_off_the_earlier_close_and_names_only_today_s_contracts`
- `test_pcal6_of_two_closes_shown_on_one_day_the_earlier_is_kept_and_a_close_not_today_is_none`
- `test_pcal7_a_contradiction_is_not_cleared_after_the_close_while_the_calendar_is_still_wrong`
- `test_pcal8_a_held_calendar_is_fetched_after_the_protective_work_and_a_first_one_before_it`
- `test_pcal8_the_calendar_read_has_three_seconds_in_all_and_other_reads_keep_their_own`
- `test_pcal9_the_expiry_rules_and_the_sweep_give_one_answer_when_the_only_later_session_is_the_last_day`
- `test_pcal10_no_calendar_since_the_start_is_paged_at_the_first_failed_fetch_and_resolved_by_a_good_one`
- `test_pcal5_a_calendar_with_no_session_today_is_not_believed_by_the_expiry_job_until_the_clock_is_read`
- `test_pcal11_a_broker_clock_that_cannot_be_read_never_costs_the_view_or_the_session_end_flatten`
- `test_pcal12_no_entry_is_accepted_while_the_broker_clock_cannot_be_read_and_exits_still_go`
- `test_pcal12_the_last_good_reading_of_the_broker_clock_is_good_for_ninety_seconds`
- `test_pcal12_with_no_reading_of_the_broker_clock_since_the_start_no_entry_is_accepted`
- `test_pcal12_after_this_host_s_wall_clock_is_set_back_the_broker_clock_is_read_again_within_thirty_seconds`
- `test_pcal12_a_wall_clock_set_back_is_met_by_the_skew_check_at_the_next_read_and_no_entry_is_accepted`
- `test_pcal12_a_reading_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says`
- `test_pcal12_an_age_that_reads_as_negative_is_stale_and_the_broker_clock_is_read_at_the_next_poll`
- `test_pcal12_the_view_of_the_account_grows_old_by_the_time_that_really_passed_whatever_the_wall_clock_says`
- `test_pcal13_a_start_after_a_close_the_calendar_does_not_have_refuses_entries_at_once_and_flattens_once_confirmed`
- `test_pcal13_a_shut_reading_contradicts_the_calendar_only_inside_its_session`
- `test_pcal13_one_shut_reading_inside_the_session_sells_nothing_and_refuses_entries_only_until_an_open_one`
- `test_pcal13_two_shut_readings_thirty_seconds_apart_flatten`
- `test_pcal13_a_shut_reading_is_confirmed_only_by_a_later_reading_thirty_seconds_on_by_this_host_s_clock`
- `test_pcal13_a_do_not_exercise_sweep_done_off_a_shut_capped_close_is_open_again_after_an_open_reading`
- `test_pcal13_a_jump_of_this_host_s_clock_with_broker_stamps_close_together_confirms_nothing`
- `test_pcal13_a_sweep_opened_again_by_an_open_reading_has_its_whole_retry_window`
- `test_pcal13_a_host_clock_that_steps_back_does_not_delay_the_confirmation`
- `test_pcal12_a_stale_broker_clock_is_among_the_codes_an_engine_and_the_health_document_show`
- `test_pcal13_a_clock_down_from_before_the_open_until_after_an_unknown_early_close`
- `test_pcal14_a_later_fetch_with_a_later_close_for_today_does_not_move_the_close`
- `test_pcal14_a_later_fetch_with_an_earlier_close_for_today_is_learned`
- `test_pcal14_a_later_fetch_without_today_s_session_keeps_the_close_and_allows_no_entry`
- `test_pcal14_a_fetch_that_does_not_cover_today_never_replaces_a_calendar_that_does`
- `test_pcal15_the_clock_read_has_the_calendar_s_three_seconds`

### P-N2 (with no calendar that has a session today, the protective rules take the close from the broker clock; entries stay refused)

- `test_pn2_with_no_calendar_every_trade_is_flat_by_the_broker_clocks_close_minus_10_minutes` (unit/test_broker_close.py)
- `test_pn2_with_no_calendar_every_option_is_flat_75_minutes_before_the_broker_clocks_close` (unit/test_broker_close.py)
- `test_pn2_with_no_calendar_the_sweep_instructs_only_the_contracts_dated_today_65_minutes_before_the_clocks_close` (unit/test_broker_close.py)
- `test_pn2_on_the_clock_s_close_a_contract_dated_before_the_next_open_expires_today` (unit/test_broker_close.py)
- `test_pn2_a_refused_do_not_exercise_is_a_failed_try_and_only_what_was_refused_is_sent_again` (unit/test_broker_close.py)
- `test_pn2_a_do_not_exercise_refused_for_the_whole_retry_window_is_paged_as_a_failed_sweep` (unit/test_broker_close.py)
- `test_pn2_with_no_reading_of_an_open_market_nothing_is_flattened_on_the_clock` (unit/test_broker_close.py)
- `test_pn2_a_reading_before_the_open_gives_no_close_to_act_on` (unit/test_broker_close.py)
- `test_pn2_the_expiry_job_answers_ok_once_the_poll_s_own_sweep_has_succeeded_today` (unit/test_broker_close.py)
- `test_pn2_the_job_s_clock_read_is_made_under_the_gateway_lock` (unit/test_broker_close.py)
- `test_pn2_a_flatten_waiting_on_an_unknown_halt_state_has_its_last_call_five_minutes_before_the_clock_s_close` (unit/test_broker_close.py)
- `test_pn2_the_job_s_sweep_with_no_calendar_is_still_a_failed_try` (unit/test_broker_close.py)
- `test_pn2_the_broker_clocks_close_never_allows_an_entry` (unit/test_broker_close.py)
- `test_pn2_only_a_reading_of_an_open_market_closing_later_today_gives_a_close_and_it_is_kept_for_the_day` (unit/test_broker_close.py)
- `test_pn2_a_clock_that_stops_answering_at_15_40_does_not_cancel_the_session_end_flatten` (unit/test_broker_close.py)
- `test_pn2_with_no_reading_of_an_open_market_nothing_is_flattened_on_the_clock` (unit/test_broker_close.py)
- `test_pn2_a_calendar_with_today_s_session_is_never_replaced_by_the_clock_and_a_calendar_that_answers_ends_it` (unit/test_broker_close.py)
- `test_pn2_the_swept_mark_is_written_whole_or_not_at_all` (unit/test_broker_close.py)
- `test_pn2_a_sweep_done_off_a_close_only_shut_readings_gave_is_not_marked_as_the_day_s` (unit/test_broker_close.py)

### P-FRZ (the do-not-exercise retry window and the entitlement window run on the monotonic clock)

- `test_frz_a_failed_sweep_is_paged_two_minutes_after_its_first_try_wherever_the_wall_clock_is_set` (unit/test_pre_freeze.py)
- `test_frz_a_sweep_begun_is_tried_again_and_sent_after_the_wall_clock_is_set_back_before_its_time` (unit/test_pre_freeze.py)
- `test_frz_a_time_since_the_first_try_that_reads_as_negative_ends_the_tries_and_pages` (unit/test_pre_freeze.py)
- `test_frz_before_its_time_no_sweep_is_begun_whatever_the_monotonic_clock_reads` (unit/test_pre_freeze.py)
- `test_frz_failed_entitlement_reads_turn_entries_off_ninety_seconds_on_wherever_the_wall_clock_is_set` (unit/test_pre_freeze.py)
- `test_frz_a_time_since_the_first_failed_entitlement_read_that_reads_as_negative_turns_entries_off` (unit/test_pre_freeze.py)
- `test_frz_with_the_lease_store_down_an_exit_goes_while_the_gateway_s_own_lease_runs_and_is_refused_after` (unit/test_pre_freeze.py)
- `test_frz_past_the_cut_off_of_a_lost_lease_store_an_exit_is_held_and_says_why` (unit/test_pre_freeze.py)
- `test_frz_a_lease_the_store_refuses_ends_this_gateway_s_own_at_once` (unit/test_pre_freeze.py)
- `test_frz_entries_stay_off_while_the_lease_store_cannot_be_reached` (unit/test_pre_freeze.py)
- `test_frz_the_end_of_a_stop_move_answered_deferred_is_read_on_its_intent` (unit/test_pre_freeze.py)
- `test_frz_a_stop_move_that_still_waits_shows_its_level_on_its_intent` (unit/test_pre_freeze.py)
- `test_frz_a_stop_move_that_waits_is_paged_as_a_warning_and_every_other_page_as_urgent` (unit/test_pre_freeze.py)
- `test_frz_a_page_the_manager_ends_is_resolved_through_the_gateway` (unit/test_pre_freeze.py)

### P-PAGE (each failure in the matrix ends in a page: one while it lasts, resolved when it ends)

- `test_chaos_pages_a_429_storm_on_the_stop_is_paged_once_an_episode_and_resolved_each_time` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_stop_refused_by_the_local_budget_poll_after_poll_is_paged_once` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_second_episode_of_rate_limited_stops_is_paged_again_and_each_is_resolved` (chaos/test_chaos_pages.py)
- `test_chaos_pages_the_rate_limit_page_is_resolved_three_polls_after_the_stop_rests_or_the_trade_closes` (chaos/test_chaos_pages.py)
- `test_chaos_pages_rate_limited_stops_of_several_trades_at_once_are_one_page` (chaos/test_chaos_pages.py)
- `test_chaos_pages_polls_that_cannot_send_the_stop_neither_resolve_nor_repeat_the_rate_limit_page` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lease_lost_twice_in_a_day_is_paged_twice_and_resolved_each_time` (chaos/test_chaos_pages.py)
- `test_chaos_pages_an_armed_restart_with_nothing_open_restores_the_arming_with_no_page` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_restored_arming_still_refused_at_the_second_poll_is_paged_once` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_restored_arming_refused_for_more_than_the_reconcile_is_paged_at_the_first_poll` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_restart_whose_first_view_fails_pages_the_refusal_once_and_not_again_for_the_reconcile` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_send_whose_answer_is_lost_is_paged_once_while_unknown_and_resolved_when_found` (chaos/test_chaos_pages.py)
- `test_chaos_pages_an_order_the_broker_answered_for_is_never_paged_as_unknown` (chaos/test_chaos_pages.py)
- `test_chaos_pages_the_trade_stream_down_for_five_minutes_is_paged_once_and_resolved_when_it_is_back` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_stream_that_comes_back_inside_five_minutes_is_not_paged_and_the_count_starts_again` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_wall_clock_set_back_does_not_put_the_stream_page_off` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_calendar_source_unreachable_from_the_start_is_paged_once_and_resolved_when_reached` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_calendar_source_unreachable_at_the_daily_fetch_is_paged_once_and_resolved_when_reached` (chaos/test_chaos_pages.py)
- `test_chaos_pages_an_arming_source_that_cannot_be_reached_is_paged_once_and_entries_are_off` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lease_store_that_is_down_is_paged_once_and_the_position_keeps_its_stop` (chaos/test_chaos_pages.py)
- `test_chaos_pages_clock_skew_of_two_seconds_is_let_be_and_just_over_disarms_with_one_page` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_crash_between_the_outbox_write_and_the_send_is_paged_as_unknown_until_it_is_settled` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_start_that_finds_a_position_open_is_paged_once_and_the_position_keeps_its_stop` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_start_with_nothing_open_is_not_paged_as_a_restart_with_trades` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lease_store_down_with_a_position_open_and_no_arming_is_paged_too` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lease_store_down_with_no_arming_and_nothing_open_is_not_paged` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_time_since_the_stream_went_down_that_reads_as_negative_is_paged` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lease_renewal_that_fails_every_other_poll_is_one_page_and_no_resolve` (chaos/test_chaos_pages.py)
- `test_chaos_pages_rate_limited_stops_that_come_and_go_every_other_poll_are_one_page` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lease_lost_again_within_thirty_minutes_is_paged_only_once_it_has_lasted_thirty_seconds` (chaos/test_chaos_pages.py)
- `test_chaos_pages_rate_limited_stops_back_within_thirty_minutes_are_paged_only_once_they_have_lasted_a_minute` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lease_lost_thirty_minutes_after_the_last_was_resolved_is_paged_at_once` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_condition_that_is_not_damped_is_resolved_at_the_first_poll_without_it` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lost_lease_is_not_called_cleared_when_the_arming_ends_with_nothing_open` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lost_lease_stays_paged_when_the_arming_ends_with_a_trade_open` (chaos/test_chaos_pages.py)
- `test_chaos_pages_a_lost_lease_is_cleared_by_a_renewal_after_the_arming_ended` (chaos/test_chaos_pages.py)
- `test_chaos_pages_the_end_of_a_page_reads_cleared_or_no_longer_applies` (chaos/test_chaos_pages.py)

## Mutation survivors (run 47608762640, 62 %)

Behaviour tests written against the surviving mutants of the first mutation run, one per cluster of mutants,
each asserting the exact boundary, code, field or count the mutants changed. Each named test has a row in
[red-green.md](red-green.md) that breaks exactly one of those lines. Equivalent survivors are listed in
[mutation-equivalents.md](mutation-equivalents.md).

### Tick grid, statuses, expiry times, limits, margin, sizing, order builders, leg machine, trade record

- `test_the_increment_changes_exactly_at_three_dollars_for_options_and_one_dollar_for_stocks` (unit/test_mutants_pure.py)
- `test_to_tick_refuses_anything_but_a_positive_finite_decimal_with_one_message` (unit/test_mutants_pure.py)
- `test_to_tick_never_returns_zero_and_rounds_in_the_named_direction` (unit/test_mutants_pure.py)
- `test_on_tick_is_the_remainder_against_the_price_s_own_grid` (unit/test_mutants_pure.py)
- `test_a_resting_stop_needs_a_remaining_quantity_of_at_least_one` (unit/test_mutants_pure.py)
- `test_expiring_today_takes_only_long_option_positions_of_today_s_expiry` (unit/test_mutants_pure.py)
- `test_past_compares_against_the_new_york_date_of_the_instant` (unit/test_mutants_pure.py)
- `test_the_option_and_stock_limits_are_picked_by_the_option_flag` (unit/test_mutants_pure.py)
- `test_a_missing_or_negative_margin_field_is_unreadable_not_a_deficit` (unit/test_mutants_pure.py)
- `test_a_negative_field_on_the_other_asset_class_s_buying_power_is_not_read` (unit/test_mutants_pure.py)
- `test_zero_buying_power_is_readable_and_a_deficit_once_there_is_a_cost` (unit/test_mutants_pure.py)
- `test_the_margin_deficit_boundaries` (unit/test_mutants_pure.py)
- `test_loss_per_unit` (unit/test_mutants_pure.py)
- `test_the_refusals_name_their_reason_with_a_zero_size` (unit/test_mutants_pure.py)
- `test_the_smallest_cap_binds_and_is_named` (unit/test_mutants_pure.py)
- `test_a_stock_stop_rests_gtc_and_an_option_stop_rests_for_the_day` (unit/test_mutants_pure.py)
- `test_the_collared_sell_price` (unit/test_mutants_pure.py)
- `test_sell_requests_are_day_orders_on_the_asset_s_grid` (unit/test_mutants_pure.py)
- `test_a_limit_entry_is_an_oto_buy_with_the_stop_leg_rounded_in_the_safe_directions` (unit/test_mutants_pure.py)
- `test_a_stop_limit_entry_carries_its_trigger_and_a_limit_entry_never_does` (unit/test_mutants_pure.py)
- `test_only_an_exact_gtc_is_gtc` (unit/test_mutants_pure.py)
- `test_the_stop_leg_is_found_by_role_or_by_a_sell_stop` (unit/test_mutants_pure.py)
- `test_an_illegal_transition_names_both_states` (unit/test_mutants_pure.py)
- `test_from_broker_maps_each_status_word_exactly` (unit/test_mutants_pure.py)
- `test_book_sell_books_only_a_growing_cumulative_fill_with_a_price_and_an_id` (unit/test_mutants_pure.py)
- `test_realised_is_exit_value_less_entry_cost_times_the_multiplier` (unit/test_mutants_pure.py)
- `test_a_trade_file_is_sorted_one_space_json_with_exactly_the_record_s_fields` (unit/test_mutants_pure.py)

### Resolver, end-of-day reconcile, deliveries, kill controller

- `test_a_lookup_that_finds_the_order_journals_it_as_found_by_lookup` (unit/test_mutants_reconcile_kill.py)
- `test_each_404_counts_one_lookup_and_absent_needs_the_window_and_exactly_three` (unit/test_mutants_reconcile_kill.py)
- `test_the_window_runs_from_pending_not_from_the_send` (unit/test_mutants_reconcile_kill.py)
- `test_a_history_search_that_fails_does_not_stop_the_absent_decision` (unit/test_mutants_reconcile_kill.py)
- `test_the_history_search_takes_only_our_id_with_our_terms` (unit/test_mutants_reconcile_kill.py)
- `test_due_at_exactly_the_next_time_and_the_minute_s_budget_drops_entries_a_minute_old` (unit/test_mutants_reconcile_kill.py)
- `test_the_back_off_doubles_per_lookup_capped_at_a_minute_and_absent_legs_wait_a_minute` (unit/test_mutants_reconcile_kill.py)
- `test_the_sweep_takes_unresolved_legs_and_absent_legs_inside_eight_hours_only` (unit/test_mutants_reconcile_kill.py)
- `test_journal_fills_sums_the_day_s_legs_and_trade_sells_per_broker_id` (unit/test_mutants_reconcile_kill.py)
- `test_compare_sums_the_broker_s_fills_per_order_and_lists_every_difference_either_way` (unit/test_mutants_reconcile_kill.py)
- `test_the_reconcile_block_file_names_the_date_the_count_and_the_code` (unit/test_mutants_reconcile_kill.py)
- `test_from_events_sums_optrd_shares_per_symbol_and_skips_what_it_cannot_read` (unit/test_mutants_reconcile_kill.py)
- `test_kinds_needs_both_an_exercise_or_assignment_row_and_an_occ_symbol` (unit/test_mutants_reconcile_kill.py)
- `test_a_deliveries_file_that_is_not_an_object_reads_as_empty` (unit/test_mutants_reconcile_kill.py)
- `test_by_symbol_sums_the_open_deliveries_of_a_symbol` (unit/test_mutants_reconcile_kill.py)
- `test_prune_drops_closed_deliveries_only_once_they_are_older_than_thirty_days` (unit/test_mutants_reconcile_kill.py)
- `test_public_keeps_only_the_two_known_kinds_and_the_last_64_entries` (unit/test_mutants_reconcile_kill.py)
- `test_record_numbers_the_day_s_deliveries_in_order_skipping_what_is_already_recorded` (unit/test_mutants_reconcile_kill.py)
- `test_save_writes_sorted_json` (unit/test_mutants_reconcile_kill.py)
- `test_a_heartbeat_is_fresh_up_to_and_including_its_maximum_age` (unit/test_mutants_reconcile_kill.py)
- `test_the_reading_floors_at_no_entries_from_the_gateway_on_a_lost_heartbeat_or_a_halt` (unit/test_mutants_reconcile_kill.py)
- `test_cancel_counts_the_engine_s_working_orders_of_the_kinds_asked_for` (unit/test_mutants_reconcile_kill.py)
- `test_state_one_cancels_the_engine_s_entries_through_the_open_orders_or_the_trade_s_own_leg` (unit/test_mutants_reconcile_kill.py)
- `test_an_engine_without_a_kill_state_does_not_stop_the_other_engines_from_being_read` (unit/test_mutants_reconcile_kill.py)
- `test_a_trade_whose_entry_leg_is_gone_from_the_outbox_is_skipped_not_an_error` (unit/test_mutants_reconcile_kill.py)
- `test_an_unreadable_kill_file_pages_once_per_engine_and_every_engine_is_still_read` (unit/test_mutants_reconcile_kill.py)
- `test_state_two_cancels_the_engine_s_working_exits_and_state_one_does_not` (unit/test_mutants_reconcile_kill.py)
- `test_state_three_flattens_every_trade_of_the_engine_with_the_kill_reason` (unit/test_mutants_reconcile_kill.py)
- `test_a_state_three_sell_that_never_fills_is_cancelled_and_the_stop_goes_back_without_a_page` (unit/test_mutants_reconcile_kill.py)

### Entry guard (`risk/guard.py`)

- `test_quote_codes_at_each_boundary` (unit/test_mutants_risk_guard.py)
- `test_each_entry_check_alone_gives_its_exact_code` (unit/test_mutants_risk_guard.py)
- `test_an_option_on_its_expiry_day_opens_nothing_from_90_minutes_before_the_close` (unit/test_mutants_risk_guard.py)
- `test_no_size_is_reported_when_the_session_is_not_armed` (unit/test_mutants_risk_guard.py)
- `test_sizing_concentration_and_margin_inputs` (unit/test_mutants_risk_guard.py)
- `test_exit_codes_for_every_position_sign` (unit/test_mutants_risk_guard.py)

### Loss latches (`risk/latches.py`)

- `test_a_tripped_latch_is_one_exact_json_file_in_a_new_nested_folder` (unit/test_mutants_risk_latches.py)
- `test_key_live_compares_a_week_latch_to_the_iso_week_and_any_other_to_the_date` (unit/test_mutants_risk_latches.py)
- `test_active_lists_the_latches_in_force_today` (unit/test_mutants_risk_latches.py)
- `test_an_unlistable_latch_folder_is_a_latch_in_force` (unit/test_mutants_risk_latches.py)
- `test_closed_days_reads_every_key_and_value_as_text` (unit/test_mutants_risk_latches.py)
- `test_record_day_keeps_13_days_back_drops_14_and_writes_sorted_keys` (unit/test_mutants_risk_latches.py)
- `test_week_pnl_sums_the_iso_weeks_closed_days_plus_today` (unit/test_mutants_risk_latches.py)
- `test_check_trips_each_latch_at_its_exact_edge` (unit/test_mutants_risk_latches.py)

### Outbox legs and replay (`outbox/store.py`)

- `test_a_request_round_trips_through_its_json_exactly` (unit/test_mutants_outbox_store.py)
- `test_cid_parts_gives_the_intent_and_the_leg_kind` (unit/test_mutants_outbox_store.py)
- `test_cid_parts_refuses_anything_that_is_not_a_quantdesk_id` (unit/test_mutants_outbox_store.py)
- `test_sent_writes_the_request_and_refuses_a_second_send_of_the_same_id` (unit/test_mutants_outbox_store.py)
- `test_a_send_the_journal_cannot_record_is_dropped_only_when_it_must_be_journalled` (unit/test_mutants_outbox_store.py)
- `test_each_outbox_step_writes_its_exact_record` (unit/test_mutants_outbox_store.py)
- `test_evidence_books_partial_fills_then_the_fill_with_the_last_known_price` (unit/test_mutants_outbox_store.py)
- `test_evidence_calls_a_full_quantity_a_fill_even_before_the_status_says_filled` (unit/test_mutants_outbox_store.py)
- `test_evidence_journals_an_end_once` (unit/test_mutants_outbox_store.py)
- `test_evidence_journals_a_status_change_no_other_record_explains` (unit/test_mutants_outbox_store.py)
- `test_evidence_resolves_an_unknown_leg_naming_its_source` (unit/test_mutants_outbox_store.py)
- `test_evidence_after_absent_reopens_the_leg_as_a_late_find` (unit/test_mutants_outbox_store.py)
- `test_for_intent_and_next_seq_count_only_the_intents_own_legs` (unit/test_mutants_outbox_store.py)
- `test_replay_rebuilds_every_leg_from_the_journal` (unit/test_mutants_outbox_store.py)
- `test_replayed_maps_each_record_to_its_state` (unit/test_mutants_outbox_store.py)
- `test_replayed_evidence_after_absent_reopens_the_leg` (unit/test_mutants_outbox_store.py)

### Order-event journal (`outbox/journal.py`)

- `test_create_writes_one_exact_disarm_genesis_record` (unit/test_mutants_outbox_journal.py)
- `test_a_journal_is_missing_only_when_its_path_holds_nothing` (unit/test_mutants_outbox_journal.py)
- `test_a_broken_journal_is_read_leniently_line_by_line` (unit/test_mutants_outbox_journal.py)
- `test_a_failed_write_fails_closed_once_and_keeps_every_record_in_the_backlog` (unit/test_mutants_outbox_journal.py)
- `test_append_refuses_an_invalid_document_with_its_contract_name` (unit/test_mutants_outbox_journal.py)
- `test_append_returns_the_seq_of_each_record_and_counts_one_per_record` (unit/test_mutants_outbox_journal.py)
- `test_append_records_the_write_time_in_milliseconds_and_keeps_the_last_100` (unit/test_mutants_outbox_journal.py)
- `test_lag_ms_is_the_age_of_the_engines_oldest_waiting_record` (unit/test_mutants_outbox_journal.py)
- `test_try_recover_writes_the_backlog_in_order_and_turns_healthy` (unit/test_mutants_outbox_journal.py)
- `test_try_recover_never_writes_over_a_broken_chain` (unit/test_mutants_outbox_journal.py)
- `test_p95_is_the_nearest_rank_value` (unit/test_mutants_outbox_journal.py)
- `test_order_event_takes_broker_fields_from_the_order_and_bounds_them` (unit/test_mutants_outbox_journal.py)

### Sender (`oms/sender.py`)

- `test_reject_class_is_funds_only_for_a_403_on_buying_power_else_the_status_or_other` (unit/test_mutants_oms_sender.py)
- `test_a_default_sender_polls_twenty_times_a_quarter_second_apart_with_no_deadline_and_empty_caches` (unit/test_mutants_oms_sender.py)
- `test_confirm_terminal_reads_every_poll_and_sleeps_only_between_reads` (unit/test_mutants_oms_sender.py)
- `test_confirm_terminal_stops_at_the_deadline_unconfirmed_with_the_last_read` (unit/test_mutants_oms_sender.py)
- `test_a_404_or_a_failed_read_is_never_a_confirmation_and_leaves_no_last_order` (unit/test_mutants_oms_sender.py)
- `test_an_entry_is_refused_when_its_sent_record_cannot_be_journalled_but_an_exit_still_goes` (unit/test_mutants_oms_sender.py)
- `test_a_plain_ack_with_our_terms_makes_the_leg_working_found_by_ack` (unit/test_mutants_oms_sender.py)
- `test_an_ack_with_other_terms_is_no_answer_the_leg_is_unknown_and_paged` (unit/test_mutants_oms_sender.py)
- `test_a_local_rate_limit_refuses_the_leg_with_broker_rate_limited` (unit/test_mutants_oms_sender.py)
- `test_a_4xx_on_an_order_that_was_placed_with_our_terms_is_the_duplicate_not_a_refusal` (unit/test_mutants_oms_sender.py)
- `test_an_entry_refused_with_a_4xx_and_not_found_is_resolved_by_id_and_classed` (unit/test_mutants_oms_sender.py)
- `test_an_entry_refused_while_the_duplicate_lookup_fails_is_still_resolved_by_id` (unit/test_mutants_oms_sender.py)
- `test_an_exit_refused_with_a_4xx_is_refused_with_the_status_in_its_reason` (unit/test_mutants_oms_sender.py)
- `test_a_transport_error_keeps_the_first_32_characters_of_its_text_as_the_reason` (unit/test_mutants_oms_sender.py)
- `test_a_duplicate_id_with_our_terms_is_our_order` (unit/test_mutants_oms_sender.py)
- `test_a_duplicate_id_with_other_terms_is_refused_and_paged` (unit/test_mutants_oms_sender.py)
- `test_a_duplicate_id_whose_lookup_fails_leaves_the_leg_unknown` (unit/test_mutants_oms_sender.py)
- `test_budget_room_asks_the_brokers_budget_for_protective_room` (unit/test_mutants_oms_sender.py)
- `test_orders_last_minute_counts_sends_at_or_after_sixty_seconds_ago` (unit/test_mutants_oms_sender.py)
- `test_read_applies_the_order_with_our_terms_as_poll_evidence_and_marks_a_terminal_one_gone` (unit/test_mutants_oms_sender.py)
- `test_read_of_an_order_with_other_terms_is_not_evidence` (unit/test_mutants_oms_sender.py)
- `test_a_streamed_order_is_the_view_until_terminal_then_kept_after_the_next_snapshot` (unit/test_mutants_oms_sender.py)
- `test_snapshot_applies_an_order_by_its_client_id_to_a_leg_with_no_broker_id_yet` (unit/test_mutants_oms_sender.py)
- `test_an_order_under_one_legs_broker_id_with_another_legs_client_id_is_not_evidence` (unit/test_mutants_oms_sender.py)
- `test_a_streamed_terminal_order_nobody_knows_is_gone_by_its_id` (unit/test_mutants_oms_sender.py)
- `test_read_id_keeps_a_terminal_order_and_marks_it_and_its_terminal_legs_gone` (unit/test_mutants_oms_sender.py)
- `test_read_id_applies_poll_evidence_to_the_leg_mapped_to_the_broker_id` (unit/test_mutants_oms_sender.py)
- `test_cancel_marks_the_mapped_leg_cancel_requested_and_reports_whether_the_request_went` (unit/test_mutants_oms_sender.py)

### Poll-time reconcile (`reconcile/poll.py`)

- `test_working_orders_that_are_not_ours_are_unknown_and_our_stray_buys_are_cancelled` (unit/test_mutants_reconcile_poll.py)
- `test_a_stray_buy_is_cancelled_at_the_broker` (unit/test_mutants_reconcile_poll.py)
- `test_an_order_with_a_legs_client_id_but_other_terms_is_unknown_leg_evidence` (unit/test_mutants_reconcile_poll.py)
- `test_an_order_of_a_known_leg_is_applied_as_reconcile_evidence_and_left_working` (unit/test_mutants_reconcile_poll.py)
- `test_a_working_buy_of_a_leg_believed_refused_is_cancelled_but_a_sell_is_not` (unit/test_mutants_reconcile_poll.py)
- `test_the_working_entry_of_an_aborted_trade_is_cancelled` (unit/test_mutants_reconcile_poll.py)
- `test_an_order_in_a_group_only_an_outbox_leg_knows_is_ours` (unit/test_mutants_reconcile_poll.py)
- `test_a_foreign_buy_in_our_group_is_neither_unknown_nor_cancelled` (unit/test_mutants_reconcile_poll.py)
- `test_position_findings_at_their_boundaries` (unit/test_mutants_reconcile_poll.py)
- `test_the_trades_of_one_symbol_hold_together` (unit/test_mutants_reconcile_poll.py)
- `test_only_our_working_released_sells_count_towards_an_excess` (unit/test_mutants_reconcile_poll.py)
- `test_excess_sells_are_cancelled_newest_first_until_the_rest_fits_the_position` (unit/test_mutants_reconcile_poll.py)
- `test_sells_that_exactly_fit_the_position_need_no_fresh_read_and_cancel_nothing` (unit/test_mutants_reconcile_poll.py)
- `test_a_sell_with_no_submit_time_counts_as_the_oldest` (unit/test_mutants_reconcile_poll.py)
- `test_a_sell_the_fresh_read_shows_done_for_the_day_is_not_resting` (unit/test_mutants_reconcile_poll.py)
- `test_the_oto_leg_of_a_live_entry_is_never_cancelled_but_an_older_sell_is` (unit/test_mutants_reconcile_poll.py)
- `test_what_happens_to_the_first_symbol_never_stops_the_next_symbols_cancel` (unit/test_mutants_reconcile_poll.py)

### OMS exits, stop moves and cancels (`oms/manager.py`)

- `test_an_exit_refused_before_the_stop_is_touched_sends_nothing_and_keeps_the_stop` (unit/test_mutants_oms_exit.py)
- `test_no_bid_is_journalled_on_every_ask_and_paged_once` (unit/test_mutants_oms_exit.py)
- `test_an_exit_with_no_limit_sells_the_trades_lots_off_the_collared_bid` (unit/test_mutants_oms_exit.py)
- `test_a_filled_exit_closes_the_trade_with_its_reason_or_exit` (unit/test_mutants_oms_exit.py)
- `test_exit_on_a_finished_trade_only_reports_whether_it_is_closed` (unit/test_mutants_oms_exit.py)
- `test_an_exit_never_sells_more_than_the_trades_own_lots` (unit/test_mutants_oms_exit.py)
- `test_a_stop_filled_since_the_last_poll_closes_the_trade_as_stopped` (unit/test_mutants_oms_exit.py)
- `test_a_stop_filled_behind_a_lagging_position_row_closes_the_trade_as_stopped` (unit/test_mutants_oms_exit.py)
- `test_a_stop_partly_filled_since_the_last_poll_leaves_one_share_that_is_sold` (unit/test_mutants_oms_exit.py)
- `test_an_account_short_of_the_trades_lots_sells_nothing_and_keeps_the_stop` (unit/test_mutants_oms_exit.py)
- `test_an_unconfirmed_stop_cancel_defers_the_exit_and_holds_the_stop_back_once` (unit/test_mutants_oms_exit.py)
- `test_the_exit_hold_lasts_until_its_instant_and_not_at_it` (unit/test_mutants_oms_exit.py)
- `test_a_failed_fresh_read_after_the_cancel_pages_and_puts_the_stop_back` (unit/test_mutants_oms_exit.py)
- `test_a_lot_taken_after_the_cancel_sells_nothing_and_protects_what_is_left` (unit/test_mutants_oms_exit.py)
- `test_a_position_gone_after_the_cancel_sells_nothing_and_judges_the_stop_on_the_last_view` (unit/test_mutants_oms_exit.py)
- `test_an_exit_of_nothing_sells_nothing_and_puts_the_stop_back` (unit/test_mutants_oms_exit.py)
- `test_a_partial_exit_rests_the_remainders_stop_before_the_sell_even_close_only` (unit/test_mutants_oms_exit.py)
- `test_a_remainder_stop_whose_send_is_unresolved_has_no_broker_id_yet` (unit/test_mutants_oms_exit.py)
- `test_a_refused_remainder_stop_sends_no_sell` (unit/test_mutants_oms_exit.py)
- `test_a_refused_sell_is_journalled_and_the_third_blocks_further_sells` (unit/test_mutants_oms_exit.py)
- `test_a_working_sell_reaching_its_timeout_is_cancelled_and_the_stop_goes_back` (unit/test_mutants_oms_exit.py)
- `test_a_working_sell_short_of_its_timeout_is_left_working_at_the_deadline` (unit/test_mutants_oms_exit.py)
- `test_a_working_sell_with_no_send_time_is_timed_from_now` (unit/test_mutants_oms_exit.py)
- `test_a_working_sell_filled_between_polls_closes_the_trade` (unit/test_mutants_oms_exit.py)
- `test_an_unresolved_sell_is_resolved_until_its_timeout` (unit/test_mutants_oms_exit.py)
- `test_a_sell_cancel_unconfirmed_at_the_timeout_books_its_fills_and_waits` (unit/test_mutants_oms_exit.py)
- `test_a_sell_that_leaves_one_share_reopens_the_trade_with_a_stop_for_it` (unit/test_mutants_oms_exit.py)
- `test_resume_with_no_working_sell_reports_whether_the_trade_is_flat` (unit/test_mutants_oms_exit.py)
- `test_booking_a_sell_unknown_to_the_outbox_books_nothing` (unit/test_mutants_oms_exit.py)
- `test_cancel_stop_with_no_stop_is_done_at_once` (unit/test_mutants_oms_exit.py)
- `test_cancel_stop_on_a_live_stop_cancels_confirms_and_forgets_it` (unit/test_mutants_oms_exit.py)
- `test_cancel_stop_on_a_stop_already_ended_sends_no_cancel` (unit/test_mutants_oms_exit.py)
- `test_cancel_stop_unconfirmed_keeps_the_stop` (unit/test_mutants_oms_exit.py)
- `test_cancel_stop_books_a_fill_that_lands_while_the_cancel_is_confirmed` (unit/test_mutants_oms_exit.py)
- `test_closed_is_journalled_once_with_the_first_reason` (unit/test_mutants_oms_exit.py)
- `test_note_once_matches_a_prior_note_with_details_on_its_code` (unit/test_mutants_oms_exit.py)
- `test_move_stop_raises_only_an_open_trades_stop_and_only_upwards` (unit/test_mutants_oms_exit.py)
- `test_a_deferred_move_keeps_the_highest_stop_asked` (unit/test_mutants_oms_exit.py)
- `test_a_refused_new_stop_puts_the_old_price_back` (unit/test_mutants_oms_exit.py)
- `test_a_new_stop_whose_send_is_unresolved_counts_as_sent` (unit/test_mutants_oms_exit.py)

### OMS protection, stop-limit watch, give-up, pages (`oms/manager.py`)

- `test_a_lost_stop_is_paged_missing_and_re_rested_for_the_held_lots` (unit/test_mutants_oms_protect.py)
- `test_the_re_rested_stop_carries_the_trades_price_and_kind` (unit/test_mutants_oms_protect.py)
- `test_a_stop_known_by_client_id_only_is_found_and_left_resting` (unit/test_mutants_oms_protect.py)
- `test_beside_a_stale_broker_id_the_stop_that_rests_is_the_trades_stop_again` (unit/test_mutants_oms_protect.py)
- `test_a_stop_sized_to_the_smaller_of_held_and_the_row_counts_as_protection` (unit/test_mutants_oms_protect.py)
- `test_a_stop_being_cancelled_is_waited_for` (unit/test_mutants_oms_protect.py)
- `test_a_wrong_sized_stop_is_cancelled_confirmed_and_rested_for_every_lot` (unit/test_mutants_oms_protect.py)
- `test_a_fill_on_the_stop_during_its_cancel_is_booked_before_the_new_stop` (unit/test_mutants_oms_protect.py)
- `test_a_resize_whose_cancel_meets_the_stops_fills_closes_or_rests_the_rest` (unit/test_mutants_oms_protect.py)
- `test_an_unconfirmed_resize_cancel_is_deferred` (unit/test_mutants_oms_protect.py)
- `test_a_lost_stop_past_max_rerest_or_already_given_up_closes_the_position` (unit/test_mutants_oms_protect.py)
- `test_a_broker_refusal_counts_toward_giving_up_past_max_rerest` (unit/test_mutants_oms_protect.py)
- `test_a_local_rate_limit_is_retried_next_poll_and_never_counted` (unit/test_mutants_oms_protect.py)
- `test_the_stop_fits_in_the_position_less_other_resting_sells` (unit/test_mutants_oms_protect.py)
- `test_a_traded_through_stop_limit_is_replaced_by_a_plain_stop_after_ten_seconds` (unit/test_mutants_oms_protect.py)
- `test_a_stop_limit_back_above_its_stop_clears_the_crossing` (unit/test_mutants_oms_protect.py)
- `test_a_give_up_close_is_tried_once_a_minute` (unit/test_mutants_oms_protect.py)
- `test_a_trades_page_number_counts_numbered_trades_of_its_own_day_once` (unit/test_mutants_oms_protect.py)
- `test_the_h1_timer_expires_at_exactly_its_seconds` (unit/test_mutants_oms_protect.py)
- `test_other_resting_sells_count_only_working_unheld_sells_of_the_symbol` (unit/test_mutants_oms_protect.py)
- `test_the_poll_deadline_is_reached_at_its_instant` (unit/test_mutants_oms_protect.py)
- `test_an_option_trade_reads_its_quote_as_an_option` (unit/test_mutants_oms_protect.py)
- `test_find_looks_only_at_the_engines_active_trades` (unit/test_mutants_oms_protect.py)

### OMS entry sync, partials, sell legs and flatten (`oms/manager.py`)

- `test_an_entry_refused_at_send_aborts_the_trade_with_entry_refused` (unit/test_mutants_oms_entry_flatten.py)
- `test_book_entry_books_only_when_the_legs_filled_quantity_grew` (unit/test_mutants_oms_entry_flatten.py)
- `test_sync_entry_without_its_outbox_leg_aborts_the_trade` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_entry_absent_after_the_window_is_noted_once` (unit/test_mutants_oms_entry_flatten.py)
- `test_evidence_on_an_absent_trade_reopens_it_as_entering_and_pages` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_refused_entry_leg_without_a_broker_id_is_read_by_client_id_and_ends_unfilled` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_entry_that_ended_unfilled_aborts_with_the_brokers_status` (unit/test_mutants_oms_entry_flatten.py)
- `test_the_entrys_group_id_is_taken_only_when_the_trade_has_none` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_option_entry_without_a_group_keeps_an_empty_group_id` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_complete_fill_opens_the_trade_on_its_oto_leg` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_oto_leg_without_a_group_id_leaves_the_trades_group_id_empty` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_full_quantity_on_a_parent_not_yet_filled_is_handled_as_a_partial` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_filled_stock_entry_whose_parent_cannot_be_read_opens_without_a_stop` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_unfilled_entry_is_cancelled_at_exactly_its_ttl` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_entry_without_a_ttl_is_never_cancelled_by_time` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_ttl_cancel_that_is_not_confirmed_leaves_the_entry_entering` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_fill_found_by_the_ttl_cancel_starts_h1_with_that_fill` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_partial_whose_parent_cancel_is_unconfirmed_waits_on_the_h1_timer` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_partial_whose_cancel_confirms_reads_the_parent_once_more_and_not_its_ended_leg` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_partial_whose_oto_leg_outlives_the_parent_is_not_called_protected` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_partial_whose_oto_leg_ends_a_moment_later_is_confirmed` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_option_partial_has_no_oto_leg_to_confirm` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_open_trade_keeps_cancelling_its_unended_entry_and_books_its_late_fills` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_parent_completed_after_the_h1_timer_adopts_its_live_oto_leg` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_completed_parent_that_cannot_be_read_again_adopts_nothing` (unit/test_mutants_oms_entry_flatten.py)
- `test_sync_follows_a_working_sell_past_its_timeout_and_puts_the_stop_back` (unit/test_mutants_oms_entry_flatten.py)
- `test_book_sell_legs_books_every_leg_past_gaps_and_failed_reads_then_closes` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_marks_the_trade_closing_while_it_runs_and_passes_the_requester` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_isolated_journals_and_pages_the_failures_code` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_isolated_still_pages_when_the_note_cannot_be_written` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_isolated_pages_the_bare_code_when_the_trade_page_fails` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_of_an_unfilled_entry_cancels_it_and_reports_the_trade_done` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_of_an_absent_entry_waits_without_reading_or_selling` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_of_an_entry_whose_cancel_is_unconfirmed_starts_no_h1` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_of_a_partial_entry_retries_h1_and_sells_once_the_cancel_confirms` (unit/test_mutants_oms_entry_flatten.py)
- `test_flatten_follows_a_working_sell_and_re_protects_after_its_timeout` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_option_bid_under_a_dollar_is_still_a_bid` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_trading_quote_ends_the_unknown_episode_and_sells_at_the_first_collar` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_flatten_without_a_trading_quote_is_deferred_and_paged` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_unknown_halt_state_is_bounded_at_exactly_five_minutes` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_unknown_halt_state_is_bounded_at_five_minutes_before_the_close` (unit/test_mutants_oms_entry_flatten.py)
- `test_no_quote_and_no_broker_price_sells_nothing` (unit/test_mutants_oms_entry_flatten.py)
- `test_no_quote_after_the_bound_sells_at_the_widest_collar_off_the_brokers_mark` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_stock_flatten_widens_the_collar_each_attempt_then_sends_a_market_order` (unit/test_mutants_oms_entry_flatten.py)
- `test_an_option_past_the_ladder_stays_on_the_widest_collar` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_stock_past_the_ladder_while_unknown_notes_every_time_and_pages_once` (unit/test_mutants_oms_entry_flatten.py)
- `test_a_ttl_cancel_confirmed_only_inside_h1_opens_the_trade` (unit/test_mutants_oms_entry_flatten.py)

F14, the lease connection's search path (`lease/connect.py`; unit/test_f14_lease_connect.py, and pg/test_lease_schema.py
in the `lease-db` CI job against Postgres 16 set up by quantdesk-infra's `compose/postgres/initdb/01-roles.sh`):

- `test_f14_the_lease_connection_searches_the_lease_schema`
- `test_f14_execution_takes_and_reads_the_lease_in_the_lease_schema`
- `test_f14_control_without_the_search_path_the_lease_cannot_be_set_up`
- `test_f14_a_second_gateway_is_fenced_and_takes_over_only_once_the_first_is_gone_and_its_lease_ran_out`

## H4: the daily report's inputs (design 19.0, D-032 PR 7b; unit/test_h4_report_inputs.py; red/green item H4R)

- `test_h4_protected_events_written`
- `test_h4_protection_events_are_contract_documents_and_not_legs`
- `test_h4_a_trade_remembers_it_was_protected_across_a_restart`
- `test_h4_evidence_that_cannot_be_written_never_stops_protection`
- `test_h4_eod_result_written_every_run`
- `test_h4_eod_result_on_a_mismatch`
- `test_h4_eod_result_when_the_broker_cannot_be_read`
- `test_h4_eod_result_written_when_the_run_raises`
- `test_h4_eod_orphans_unreadable_is_null_never_zero`
- `test_h4_eod_counts_open_orders_the_journal_does_not_hold`
- `test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run`
- `test_h4_page_ledger_line_per_page`
- `test_h4_page_ledger_records_a_loss_and_no_pager`
- `test_h4_page_ledger_that_cannot_be_written_never_stops_a_page`
- `test_h4_page_ledger_carries_no_symbol_price_or_number`
- `test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop`
- `test_h4_a_refusal_journals_and_replays_every_code`
- `test_h4_a_legacy_refusal_row_replays_as_its_one_code`
- `test_h4_order_event_keeps_reason_code_the_first_of_reason_codes`
- `test_h4_a_fill_row_carries_the_brokers_filled_at`
- `test_h4_an_end_row_carries_the_brokers_order`
- `test_h4_every_leg_kind_is_told_apart_by_its_client_order_id`
- `test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade`
- `test_h4_our_own_stops_fill_is_journaled_once_by_its_leg`
- `test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child`
- `test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first`
- `test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault`
- `test_h4_a_journaled_disarm_reason_core_does_not_know_replays_as_a_fault`

## EODF: a session that does not end flat is not OK (unit/test_eod_not_flat.py; red/green item EODF)

The 16:45 reconcile compared fills only: a night that ended holding a contract, or with a trade of the gateway's still
open, was written `OK` whenever the fills agreed. Now, from the session's close on, it is `EOD_NOT_FLAT` (paged once,
the next arming refused by the reconcile block, exit 3) unless the fills were read and disagree, which is still
`RECONCILE_MISMATCH` (both are paged). Only the account and the positions are read before the block and its page, and
nothing that fails later takes them away. An open order whose client id the journal holds is not flat either, whatever
its leg or its trade says. An entry the broker refused is not an open trade once it was looked for and not found, and
the open orders of the run do not hold it, nor the positions read once more after them. Each read is asked once more
when no answer came. With nothing known to be held or open, fills or an account that cannot be read, or another account, are
`EOD_RECONCILE_BROKER_UNREADABLE`, and positions that cannot be read, or not whole, are `EOD_POSITIONS_UNREADABLE`
(both paged, exit 1, no block). A block that cannot be written is paged too (`EOD_BLOCK_UNWRITTEN`). The run judges its
own read of the broker (`jobs._positions`: `broker.positions()`), never the positions a gateway kept in memory from its
last good view. docs/reconcile.md section 2 has the table.

- `test_eodflat_a_contract_still_held_is_not_ok_though_the_fills_agree`
- `test_eodflat_a_trade_still_active_is_not_ok_though_the_broker_is_flat`
- `test_eodflat_a_contract_held_and_its_trade_active_is_not_ok_and_paged_once`
- `test_eodflat_the_page_is_urgent_like_a_mismatch_s`
- `test_eodflat_holding_a_sell_the_broker_took_before_a_restart_and_never_filled` (the faulted night HOLDING)
- `test_eodflat_unbooked_a_sell_that_filled_and_was_never_booked_to_its_trade` (the faulted night UNBOOKED)
- `test_eodflat_a_trade_of_an_earlier_day_still_active_is_not_flat` (entering, open, exiting)
- `test_eodflat_a_trade_still_active_counts_whichever_engine_it_is_of`
- `test_eodflat_whatever_the_broker_holds_is_not_flat`
- `test_eodflat_a_flat_night_stays_ok_and_blocks_nothing`
- `test_eodflat_a_positions_read_that_fails_is_a_failed_run_never_ok` (unreachable, refused, a row that does not parse, anything else)
- `test_eodflat_a_trade_still_active_is_not_flat_whether_or_not_the_positions_read`
- `test_eodflat_a_row_of_quantity_zero_is_not_a_holding`
- `test_eodflat_any_other_quantity_is_a_holding`
- `test_eodflat_a_malformed_positions_row_is_unreadable_never_flat`
- `test_eodflat_a_row_that_reads_beside_one_that_does_not_is_still_held`
- `test_eodflat_a_malformed_row_is_said_and_the_rows_themselves_read_as_before`
- `test_eodflat_a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped` (missing, no number, not whole, zero, negative, no object)
- `test_eodflat_our_own_fills_are_never_cut_to_a_whole_number`
- `test_eodflat_a_bad_fills_row_never_hides_a_night_not_flat`
- `test_eodflat_a_bad_fills_row_is_counted_and_the_rows_themselves_read_as_before`
- `test_eodflat_a_flat_view_held_in_memory_is_never_a_flat_night` (nothing reads; positions and orders do not read)
- `test_eodflat_a_contract_held_in_memory_never_stands_in_for_a_read_that_failed`
- `test_eodflat_a_contract_held_in_memory_and_gone_at_the_broker_is_a_flat_night`
- `test_eodflat_the_run_reads_the_broker_itself_and_judges_that_read`
- `test_eodflat_a_fill_mismatch_with_a_position_held_is_still_a_mismatch`
- `test_eodflat_fills_that_cannot_be_read_stay_their_own_failure` (on a flat night: unreachable, refused)
- `test_eodflat_known_not_flat_is_never_lost_to_a_later_fault` (the fills, the account, the cash flows, the option events, the day's record, the deliveries; held and active)
- `test_eodflat_the_block_is_there_before_anything_else_is_read`
- `test_eodflat_a_run_ended_in_the_middle_leaves_the_block_and_the_night_s_code`
- `test_eodflat_the_owner_is_told_before_anything_else_is_read`
- `test_eodflat_the_page_follows_its_block`
- `test_eodflat_each_thing_that_is_true_is_paged_once` (the positions flat, held, unreadable; the fills agree, a mismatch, unreadable)
- `test_eodflat_positions_not_read_are_told_with_a_trade_open_before_the_close`
- `test_eodflat_the_owner_is_also_told_what_a_not_flat_run_could_not_do`
- `test_eodflat_a_part_that_fails_does_not_stop_the_next_one`
- `test_eodflat_a_mismatch_outranks_all_and_is_never_lost_to_a_later_fault`
- `test_eodflat_positions_not_read_are_still_paged_when_a_later_part_fails`
- `test_eodflat_the_page_goes_out_when_the_block_cannot_be_written_and_says_so`
- `test_eodflat_a_data_folder_that_cannot_be_read_is_not_taken_for_a_block_already_there`
- `test_eodflat_a_mismatch_s_page_goes_out_too_when_its_block_cannot_be_written`
- `test_eodflat_a_block_not_written_and_a_later_fault_are_all_told`
- `test_eodflat_a_run_ended_after_a_block_it_could_not_write_has_said_so`
- `test_eodflat_two_blocks_not_written_are_told_once`
- `test_eodflat_the_result_file_says_nothing_of_a_block_that_was_written_or_not_owed`
- `test_eodflat_a_trade_open_before_the_close_is_not_judged_and_never_ok`
- `test_eodflat_a_flat_account_before_the_close_ends_clean_and_the_night_is_judged_after_it`
- `test_eodflat_positions_not_read_before_the_close_are_told_as_at_any_hour`
- `test_eodflat_from_the_close_on_a_night_not_flat_is_judged`
- `test_eodflat_with_no_calendar_to_say_the_session_is_open_the_night_is_judged`
- `test_eodflat_the_1645_run_does_not_wait_on_a_calendar`
- `test_eodflat_a_mismatch_and_a_broker_not_read_are_told_before_the_close_as_ever`
- `test_eodflat_midnight_during_a_read_changes_nothing` (each read of the run)
- `test_eodflat_a_run_begun_before_the_close_is_one_whenever_it_ends`
- `test_eodflat_an_entry_that_never_reached_the_broker_does_not_block_every_night`
- `test_eodflat_an_absent_entry_is_open_until_its_late_watch_is_over`
- `test_eodflat_everything_else_about_an_open_trade_stays_strict` (nine cases)
- `test_eodflat_an_entry_the_broker_refused_does_not_cost_the_next_night` (400, 401, 403, 422)
- `test_eodflat_any_answer_that_is_no_refusal_stays_open_for_the_late_watch` (a timeout, 5xx, no status, and every 4xx but those four)
- `test_eodflat_a_row_kept_under_a_wider_rule_reads_as_not_refused`
- `test_eodflat_a_refused_entry_that_is_working_after_all_is_not_flat`
- `test_eodflat_an_entry_working_after_its_late_watch_is_not_flat`
- `test_eodflat_only_an_order_that_is_over_lets_its_entry_go`
- `test_eodflat_an_absent_entry_is_open_when_the_open_orders_cannot_be_read` (refused, and past its late watch)
- `test_eodflat_a_flat_night_is_judged_as_ever_when_the_open_orders_cannot_be_read`
- `test_eodflat_an_open_order_that_names_no_client_id_is_not_a_read_to_let_an_entry_go_by`
- `test_eodflat_a_bad_open_orders_row_is_counted_and_the_rows_themselves_read_as_before`
- `test_eodflat_the_open_orders_are_read_once_for_the_decision_and_the_orphans`
- `test_eodflat_a_night_not_flat_by_its_open_orders_is_told_before_the_rest_is_read`
- `test_eodflat_a_refused_entry_working_before_the_close_is_not_judged_and_not_ok`
- `test_eodflat_a_refused_entry_is_let_go_on_nothing_less_than_all_the_conditions`
- `test_eodflat_an_entry_refused_as_a_duplicate_and_working_is_not_flat`
- `test_eodflat_a_working_order_of_the_journal_s_is_not_flat_with_its_trade_file_gone` (refused, a duplicate)
- `test_eodflat_any_open_order_the_journal_knows_is_not_flat`
- `test_eodflat_an_order_of_ours_filled_completely_and_still_listed_changes_nothing` (every status that is not over)
- `test_eodflat_an_order_of_ours_not_known_to_be_filled_completely_is_not_flat` (in part, not at all, a quantity missing, zero, not whole)
- `test_eodflat_an_entry_filled_completely_does_not_hide_what_is_open` (its trade open, its shares held, given up as absent)
- `test_eodflat_the_journal_knows_every_fill_of_an_ordinary_night` (a round trip, our own sell, a part filled, an option's exit and stop)
- `test_eodflat_a_fill_after_the_gateway_s_last_poll_was_never_an_ok_night`
- `test_eodflat_a_full_fill_our_own_leg_does_not_know_is_not_flat` (a duplicate, refused, unknown, filled in part)
- `test_eodflat_with_the_trade_file_gone_the_leg_says_whether_the_fill_is_known`
- `test_eodflat_an_aborted_entry_filled_between_the_two_reads_and_still_listed_is_not_flat` (its trade file there, gone)
- `test_eodflat_an_open_order_that_is_over_or_not_of_the_journal_s_changes_nothing`
- `test_eodflat_an_open_order_of_ours_before_the_close_is_not_judged_and_not_ok`
- `test_eodflat_an_open_order_of_ours_is_told_before_the_rest_is_read`
- `test_eodflat_an_absent_entry_filled_between_the_two_reads_is_not_flat` (refused, past its late watch)
- `test_eodflat_an_absent_entry_is_open_when_the_second_look_at_the_positions_cannot_be_read`
- `test_eodflat_whatever_the_second_look_shows_held_is_not_flat`
- `test_eodflat_the_positions_are_read_twice_only_to_let_an_absent_entry_go`
- `test_eodflat_a_fill_of_a_refused_entry_that_shows_up_is_a_mismatch`
- `test_eodflat_the_refusal_is_all_a_restart_learns_from_its_new_journal_field`
- `test_eodflat_a_job_that_reads_its_own_account_and_finds_it_flat_is_ok`
- `test_eodflat_the_key_opens_another_account_is_never_ok`
- `test_eodflat_the_other_account_is_found_out_by_a_later_read_of_the_run`
- `test_eodflat_an_account_that_cannot_be_read_is_never_ok`
- `test_eodflat_an_account_that_cannot_be_read_does_not_hide_what_its_key_holds`
- `test_eodflat_an_account_read_at_the_second_try_is_verified_for_the_whole_run`
- `test_eodflat_an_empty_account_that_is_not_known_to_be_ours_closes_no_trade`
- `test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds` (the account, the positions, the open orders, the fills; 5xx, 429, timeouts, no connection or a dropped one, a proxy)
- `test_eodflat_no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault`
- `test_eodflat_an_answer_that_refuses_or_is_malformed_is_never_asked_again` (401, 403, 404, 422, a redirect, no JSON, the wrong shape)
- `test_eodflat_the_slowest_run_is_under_three_minutes`
- `test_eodflat_no_second_try_begins_so_late_that_the_run_could_pass_three_minutes`
- `test_eodflat_every_read_hanging_twice_is_told_in_time` (flat, an absent entry)
- `test_eodflat_a_flat_night_whose_answers_are_slow_is_ok` (4.9, 6 and 9 s; each read, all of them)
- `test_eodflat_every_read_that_times_out_twice_is_asked_twice_and_in_time`
- `test_eodflat_what_the_second_try_shows_is_blocked_and_told_before_the_fills_are_asked`
- `test_eodflat_open_orders_that_fail_twice_leave_a_refused_entry_open_before_the_fills`
- `test_eodflat_every_read_of_the_run_has_the_usual_time_to_answer`
- `test_eodflat_the_serving_gateway_s_reads_keep_their_back_off_and_their_limits`
- `test_eodflat_the_not_flat_block_names_the_date_and_its_own_code_and_no_mismatch`
- `test_eodflat_a_block_already_there_is_left_as_the_owner_will_find_it`
- `test_eodflat_a_delivery_is_protected_and_closed_for_the_owner_while_the_block_stands`
- `test_eodflat_the_rest_of_the_run_is_still_done` (held, active, unreadable)

## D032: the account is verified before any send (QD-DEC-0005, D-032; unit/test_d032_account_gate.py)

- `test_b1_send_refused_until_verified`
- `test_b1_first_good_read_verifies_and_then_sends_go_out`
- `test_d032_startup_mismatch_refuses_every_send_and_is_never_undone`
- `test_d032_startup_unreadable_starts_unverified`
- `test_b1_verified_flag_is_per_process`
- `test_b1_only_the_adapter_sets_the_verified_flag`
- `test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages`
- `test_d032_unverified_refuses_every_send`
- `test_d032_a_refused_account_read_is_no_view_not_a_failed_poll`
- `test_d032_serve_refuses_to_start_on_a_refused_account`
- `test_d032_serve_starts_unverified_and_exits_when_a_poll_finds_another_account`
- `test_d032_serve_with_a_verified_account_runs`
- `test_b1_expiry_sweep_verifies_first`
- `test_b1_expiry_sweep_runs_once_verified`
- `test_d032_the_sweeps_budget_counts_the_account_check`
- `test_d032_an_exit_refused_while_unverified_goes_out_on_a_re_post`
- `test_d032_old_journal_ref_refused`
- `test_d032_account_ref_required`
- `test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it`
- `test_b3_an_account_trading_above_level_2_cannot_arm`
- `test_b3_an_account_approved_at_3_and_trading_at_2_arms`
- `test_d032_no_paper_word_in_src_but_provenance`

## D032: the environment is the owner's policy's (QD-DEC-0005, D-032; unit/test_d032_env.py)

- `test_d032_paper_policy_builds_paper_host_and_reads_paper_keys`
- `test_d032_live_policy_unchanged_hosts`
- `test_d032_env_comes_from_policy_only`
- `test_d032_account_ref_required_and_equal_to_policy`
- `test_d032_absent_or_two_key_pairs_refuse_to_start`
- `test_d032_arming_env_must_equal_the_policys`
- `test_d032_a_live_policy_refuses_a_paper_arming_record`
- `test_d032_snapshot_carries_env`
- `test_d032_the_paper_word_survives_cores_page_scrubber`
- `test_d032_page_prefix_paper_only`
- `test_d032_env_isolation`
- `test_d032_startup_account_check_is_the_policys`
- `test_m1_a_string_env_is_refused_and_the_paper_env_builds_its_own_host`
- `test_d032_f5_not_relaxed_on_paper`
- `test_d032_a_malformed_policy_refuses_to_start`

## Owned elsewhere

- #723 (scoped, time-checked ingest): quantdesk-api.
- #718/#720 at the source (SIP only, no fallback): quantdesk-market-data; this gateway refuses any quote not tagged `sip`/`opra`.

## X: execution stops (standing latches, risk/latches.py STANDING)
- `test_x3_a_stop_that_cannot_be_put_back_latches_every_engine_until_cleared` (unit/test_execution_stops.py)
- `test_x3_a_stop_put_back_at_once_never_latches` (unit/test_execution_stops.py)
- `test_x3_the_latch_has_no_date_and_holds_into_the_next_session` (unit/test_execution_stops.py)
- `test_x5_two_stops_that_slip_past_half_an_r_latch_and_one_that_holds_does_not` (unit/test_execution_stops.py)
- `test_x5_an_exit_that_was_not_the_stop_is_never_counted` (unit/test_execution_stops.py)
- `test_x3_a_429_storm_on_the_stop_send_is_not_a_standing_fault` (unit/test_execution_stops.py)
- `test_x3_an_undersized_stop_is_a_shortfall_not_unprotected` (unit/test_execution_stops.py)
- `test_x3_a_stop_whose_cancel_was_asked_is_still_working` (unit/test_execution_stops.py)
- `test_x5_a_corrupt_slip_record_pages_and_disarms_and_the_trade_is_judged_again` (unit/test_execution_stops.py)
- `test_x5_trades_closed_on_an_earlier_day_are_not_judged` (unit/test_execution_stops.py)

## A: audit of 2026-12-17 (unit/test_audit_a_items.py)
- `test_a1_kill_3_still_sells_a_blocked_trade_once_the_broker_takes_sells`
- `test_a1_a_blocked_trade_under_kill_3_sends_one_collared_limit_an_interval_never_a_market`
- `test_a1_a_blocked_trade_sends_nothing_after_the_close_and_its_stop_rests`
- `test_a1_a_blocked_try_that_stops_short_of_the_sell_still_waits_its_interval`
- `test_a1_a_sell_the_broker_takes_resets_the_refusal_count`
- `test_a2_a_lost_stop_send_is_settled_and_the_stop_rests_well_inside_60_s`
- `test_a2_absent_legs_watched_for_late_fills_never_hold_a_lost_stop_past_60_s`
- `test_a2_a_stop_the_broker_reports_after_absent_is_the_trades_stop_and_kill_3_sells_through_it`
- `test_a2_a_stop_whose_lookups_answer_429_is_looked_up_no_faster_than_the_cap`
- `test_a2_an_entry_leg_keeps_the_120_s_window`
- `test_a4_an_absent_stop_is_not_working_and_the_unprotected_latch_trips`

## B1: fit to manage positions (unit/test_fit_ping.py)
- `test_armed_gateway_with_a_stale_broker_view_sends_fail_within_two_ticks`
- `test_disarmed_flat_gateway_on_a_weekend_never_fails`
- `test_holding_but_disarmed_still_watched`
- `test_one_bad_tick_does_not_fail`
- `test_a_flapping_gateway_fails`
- `test_failing_clears_only_after_two_fit_ticks`
- `test_not_watching_starts_the_count_again`
- `test_the_ping_never_changes_trading_state`
- `test_fit_again_sends_success`
- `test_overnight_hold_does_not_fail`
- `test_after_the_close_armed_or_holding_needs_only_the_journal_lease_and_view`
- `test_after_the_close_an_armed_gateway_needs_only_the_journal_lease_and_view`
- `test_a_disarmed_holder_whose_calendar_is_lost_in_session_gets_the_full_rule`
- `test_a_disarmed_holder_before_the_open_needs_the_journal_lease_and_view_only`
- `test_a_position_inside_its_two_poll_latch_is_fit`
- `test_fit_condition_fails_with_its_word` (one case per reason word)
- `test_fit_broker_view_age_edge`, `test_fit_broker_clock_age_edge`, `test_fit_trade_stream_down_edge`
- `test_a_stream_down_since_a_time_ahead_of_the_clock_is_not_fit`
- `test_off_hours_edges`
- `test_the_reason_words_come_in_their_fixed_order`
- `test_fit_fail_goes_out_as_fail_with_the_word_only`
- `test_fit_tick_still_publishes_and_logs_a_fault_once_per_class`
- `test_fit_lock_wait_is_five_seconds`
- `test_fit_with_the_lock_busy_sends_nothing`
- `test_no_pager_at_all_fails_with_pager_unavailable`
- `test_a_gateway_built_without_a_pager_fails_with_pager_unavailable`
- `test_a_broker_position_the_oms_does_not_know_is_watched`
- `test_a_delivered_position_is_watched`
- `test_a_flat_disarmed_gateway_never_fails_even_if_the_calendar_code_raises`
- `test_a_latch_exemption_holds_only_while_its_condition_does` (one case per exemption)
- `test_a_stop_held_back_for_an_exit_is_exempt_only_until_its_time`

## R1: a position finding is confirmed per symbol (unit/test_r1_confirm_by_symbol.py, unit/test_r1_short_by_symbol.py, unit/test_r1_shortfall_confirmed.py)

The two-read rule of `Gateway._reconcile` confirms a position finding only when the previous view showed the same
finding on the same symbol (`Report.position_findings`, reconcile/poll.py), as the rule for excess sells already
does. One sighting still turns entries off at once.

- `test_r1_an_unknown_position_on_one_symbol_then_on_another_is_not_confirmed`
- `test_r1_a_shortfall_on_one_trade_then_on_another_is_not_confirmed`
- `test_r1_the_same_finding_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed`
- `test_r1_a_symbol_seen_twice_is_confirmed_whatever_else_the_second_poll_finds`
- `test_r1_a_finding_that_skips_a_poll_is_not_confirmed_by_its_return`
- `test_r1_a_short_position_on_one_symbol_then_on_another_is_not_confirmed` (unit/test_r1_short_by_symbol.py)
- `test_r1_a_short_position_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed` (unit/test_r1_short_by_symbol.py)
- `test_r1_a_shortfall_on_the_same_trade_at_two_polls_in_a_row_is_confirmed` (unit/test_r1_shortfall_confirmed.py)
- `test_r1_a_shortfall_that_stays_on_one_trade_is_confirmed_while_another_trade_lags_once` (unit/test_r1_shortfall_confirmed.py)

The bound on a finding that moves between symbols or comes and goes (unit/test_r1_views_in_a_row.py): the fifth
reconciled view with a position finding confirms the findings of that view (`R1_VIEWS_IN_A_ROW`), so it is not left
unconfirmed, with nobody paged, for a whole session. A clean view does not start the count again; five clean views
in a row do (G-1).

- `test_r1_the_bound_is_five_views`
- `test_r1_a_finding_that_moves_between_symbols_is_confirmed_at_the_fifth_view_in_a_row` (A, B, A, B, A)
- `test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view` (G-1: A B clean repeated; A B A B clean twenty times; A clean repeated)
- `test_r1_four_finding_views_around_a_clean_one_are_not_confirmed_yet` (A, B, clean, A, B)
- `test_r1_four_clean_views_in_a_row_do_not_start_the_count_again`
- `test_r1_five_clean_views_in_a_row_start_the_count_again`
- `test_r1_clean_views_count_towards_the_restart_only_in_a_row`
- `test_r1_the_count_does_not_start_again_once_it_has_confirmed` (G-4)
- `test_r1_the_fifth_view_confirms_its_own_findings_whatever_their_code`
- `test_r1_the_same_symbol_under_another_code_is_a_first_sighting` (G-4)
- `test_r1_a_poll_with_no_view_neither_counts_nor_starts_the_count_again`
- `test_r1_the_same_symbol_at_two_views_is_still_confirmed_at_the_second`
- `test_r1_the_same_symbol_twice_is_confirmed_before_the_bound_is_reached`

## CS: no arming on a calendar not fetched today (unit/test_calendar_stale.py)

`CALENDAR_STALE` at arming and at 09:20 only; P-CAL 4 unchanged for an armed session (docs/kill-states.md).

- `test_calstale_an_arming_on_a_calendar_not_fetched_today_is_refused`
- `test_calstale_a_gateway_that_never_fetched_a_calendar_cannot_be_armed`
- `test_calstale_a_restarted_gateway_fetches_before_its_arming_is_restored`
- `test_calstale_a_failed_refetch_after_arming_never_disarms_or_holds_entries_exits_or_the_fit_ping`
- `test_calstale_health_reports_the_calendar_fresh_only_when_fetched_today`
- `test_calstale_the_0920_check_refuses_when_serve_holds_a_calendar_not_fetched_today`
- `test_calstale_the_0920_check_refuses_when_serves_health_lacks_the_check`
- `test_calstale_the_0920_check_refuses_when_its_own_calendar_read_fails`

## B1R: a slow broker read does not stand in front of an engine's read (unit/test_b1_slow_broker_read.py, unit/test_b1_kept_state.py, unit/test_b1_owed_stop_wait.py)

`GET /v1/state/{engine}` waits 1 s for the gateway lock (`STATE_LOCK_S`; a hold is logged as slow from 2 s). Past that
it is answered from the kept state: the last answer built under the lock, at most 15 s old (`KEPT_MAX_AGE_S`), with
`as_of` the time of the answer and `reconcile.as_of` the time of the view behind it. Older, or with none kept, the
read waits for the lock; and none is kept once the arming ends or changes, a poll reads another kill state, or a
poll raised (G-2, below). A poll that held the lock for more than 2 s logs
`gateway_lock_held` with its slowest view read. Red/green item B1R. The tests of test_b1_kept_state.py shorten the
wait through a seam in the test process (the module's value is set for the test); the shipped 1 s is waited for
real by test_b1_slow_broker_read.py.

- `test_b1_the_bounds_of_these_tests_are_the_codes_own`
- `test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read` (`account`, `open_orders`, `positions`)
- `test_b1_with_a_position_open_the_answer_comes_in_time_and_shows_the_stop_kept`
- `test_b1_slow_reads_with_a_position_open_sell_nothing_and_keep_the_stop` (guard: 6 s and the adapter's read limit)
- `test_b1_a_missing_stop_goes_back_in_the_poll_whose_reads_used_up_the_lock_budget` (guard)
- `test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it` (`account`, `open_orders`, `positions`)
- `test_b1_new_requirement_a_poll_whose_reads_are_quick_logs_no_lock_hold`
- `test_b1_the_wait_for_the_lock_is_the_hold_that_is_logged_as_slow` (unit/test_b1_kept_state.py)
- `test_b1_a_lock_let_go_within_the_wait_is_answered_fresh_not_from_the_kept_state` (unit/test_b1_kept_state.py)
- `test_b1_the_kept_answer_is_the_last_one_built_under_the_lock_with_only_as_of_new` (unit/test_b1_kept_state.py)
- `test_b1_the_kept_answer_after_a_poll_is_the_state_that_poll_ended_with` (unit/test_b1_kept_state.py)
- `test_b1_the_engines_own_read_under_the_lock_is_kept_too` (unit/test_b1_kept_state.py)
- `test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits` (unit/test_b1_kept_state.py)
- `test_b1_with_nothing_kept_the_read_waits_for_the_lock_and_no_answer_is_made_up` (unit/test_b1_kept_state.py)
- `test_b1_a_caller_that_changes_its_answer_changes_no_later_one` (unit/test_b1_kept_state.py)
- `test_b1_a_slow_read_that_fails_is_named_in_the_lock_hold_line` (unit/test_b1_kept_state.py; `account`, `open_orders`, `positions`)

G-2, all in unit/test_b1_kept_state.py: the kept answers are dropped when the arming ends or changes and when a poll
raised, an answer is not given past its arming's end, and the publish beat keeps none. The read then waits for the
lock.

- `test_b1_an_answer_kept_from_before_a_disarm_is_never_given_after_it`
- `test_b1_no_answer_says_armed_after_a_latch_disarmed`
- `test_b1_a_disarm_drops_the_kept_answers_before_it_takes_its_time`
- `test_b1_a_read_overtaken_by_a_disarm_does_not_give_the_kept_answer_it_had_taken` (overtaken at its look at the `monotonic` clock, and at `now`)
- `test_b1_no_answer_says_armed_after_a_poll_has_read_the_owners_withdrawal`
- `test_b1_no_answer_from_before_an_arming_was_taken_is_given_after_it`
- `test_b1_no_answer_from_before_an_arming_was_restored_is_given_after_it`
- `test_b1_no_answer_from_before_a_kill_is_given_once_a_poll_has_read_it`
- `test_b1_a_poll_that_reads_the_kill_it_knew_keeps_the_kept_answers` (no kill, and a kill in force)
- `test_b1_a_kill_file_that_became_unreadable_at_the_same_state_drops_the_kept_answer`
- `test_b1_a_kill_for_one_engine_drops_that_engines_kept_answer_only`
- `test_b1_no_answer_says_armed_after_the_armings_time_is_over`
- `test_b1_a_kept_answer_is_given_up_to_the_armings_end_and_not_at_it`
- `test_b1_a_kept_answer_with_no_arming_has_no_end_and_is_given`
- `test_b1_after_a_poll_that_raised_no_earlier_kept_answer_is_given`
- `test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected` (the poll raised in `account`, `contracts_ok`, `kill`)
- `test_b1_the_publish_beat_keeps_no_answer`
- `test_b1_the_snapshot_is_built_from_the_gateways_state_never_from_a_kept_answer`

G-4, wrong changes a review found alive, each with its killing test (unit/test_b1_kept_state.py):

- `test_b1_the_age_of_a_kept_answer_is_counted_on_the_monotonic_clock_not_the_wall_clock`
- `test_b1_a_hold_of_exactly_two_seconds_is_not_logged_and_a_longer_one_is` (1.5 s, 2.0 s, just over 2.0 s)
- `test_b1_an_answer_that_cannot_be_built_at_the_end_of_a_poll_does_not_leave_the_older_one`
- `test_b1_the_reads_named_in_a_hold_line_are_those_of_its_own_poll`
- `test_b1_a_poll_that_raised_still_logs_how_long_it_held_the_lock`

B1b, not built: `test_b1_a_stop_the_gateway_owes_is_sent_while_a_broker_read_is_slow` is a strict expected failure.
The stop it wants would be sized on the view of the poll before (`OMS._protect` takes the position and the other
resting sells from the view it is handed), where a healthy poll sizes it on that poll's own fresh read and sends none
when that read shows no position (`FLAT_READ_LAGGING`): a stop sized from an earlier view could be a sell for a
position that is gone. The limit that leaves is measured instead:

- `test_b1b_measured_an_owed_stop_rests_in_the_same_poll_after_three_reads_at_the_read_limit` (unit/test_b1_owed_stop_wait.py; 30 s on the gateway's clock, printed)

## LU: an unreadable latch is a fault, not a loss (unit/test_latch_unreadable.py)

Still fail-closed. `LATCH_UNREADABLE` replaces the loss code, and it stands beside `DISARMED_LATCH` until the next
arming. See docs/runbooks/arming-refusals.md.

- `test_an_unreadable_latch_file_refuses_entries_as_a_fault_never_as_a_loss` (day, week, correlated, stop_slippage, engine)
- `test_an_unreadable_latch_folder_refuses_entries_as_a_fault`
- `test_after_an_unreadable_latch_disarm_every_refusal_says_so_until_the_owner_arms_again`
- `test_a_loss_latch_disarm_carries_disarmed_latch_alone`
- `test_a_loss_latch_and_an_unreadable_one_at_once_disarm_as_a_loss_and_page_the_fault`
- `test_a_disarm_whose_fault_mark_cannot_be_read_back_counts_as_a_fault` (corrupt, missing, another arming's)
- `test_a_loss_disarm_whose_mark_reads_back_stays_a_loss_after_a_restart`

## R37: option orders say open or close (unit/test_position_intent.py)

Release #37's condition. Every option sell (protective stop, exit, flatten, last-resort market sell) goes out with
Alpaca's `position_intent` `sell_to_close`, every option buy with `buy_to_open`; stock orders carry none.

- `test_r37_every_option_sell_goes_out_as_sell_to_close` (one case each: `stop`, `stop_limit`, `collared_limit`, `market`)
- `test_r37_an_option_buy_goes_out_as_buy_to_open`
- `test_r37_a_stock_order_carries_no_position_intent`
- `test_r37_the_gateway_s_option_entry_stop_and_flatten_all_say_open_or_close`
- `test_r37_a_protective_stop_refused_over_its_intent_is_paged_urgent_and_the_contract_closed`
- `test_r37_exit_sells_refused_over_their_intent_are_journaled_paged_urgent_and_the_stop_kept`
- `test_r37_every_option_sell_refused_leaves_a_bare_position_paged_urgent_twice`
- `test_r37_every_sent_record_journals_the_intent_the_broker_was_sent`

## Job timeouts (unit/test_job_timeouts.py)

A job's `timeout_s` leaves room for what it must do last: expiry-sweep keeps a budget (its timeout less the reserve for
the page, the close and the start), so DNE_SWEEP_FAILED always goes out before it is killed.

- `test_expiry_sweep_budgets_against_the_timeout_jobs_yaml_gives_it`
- `test_expiry_sweep_pages_before_its_timeout_however_many_contracts_expire` (12 and 60 contracts, the broker hung)

## T3x: the engine state carries the broker's mark (unit/test_engine_state_carries_mark.py)

Each position of `GET /v1/state/{engine}` carries `broker_mark` (the broker's own `current_price` for the position,
as the latest good broker read gave it) and `broker_mark_at` (the time of that read, never of the answer). Both are
null, and only together, when that read did not show the position or gave no usable price. The snapshot's
`mark_price` stays the quote's.

- `test_t3x_each_position_of_the_engine_state_carries_the_brokers_mark_and_the_time_of_its_read`
- `test_t3x_after_a_read_that_failed_the_mark_is_still_the_last_read_one_with_that_reads_time`
- `test_t3x_a_position_the_broker_gave_no_mark_for_carries_both_keys_as_null`
- `test_t3x_a_position_the_latest_broker_read_did_not_show_carries_both_keys_as_null`
- `test_t3x_a_mark_is_never_negative_and_its_time_is_null_only_with_a_null_price`
- `test_t3x_everything_the_engine_state_carries_today_is_still_there_with_the_same_value` (guard: no key dropped or changed)
- `test_t3x_the_published_snapshot_keeps_its_own_mark_the_quotes` (guard: the snapshot still passes its schema)
- `test_t3x_an_engine_is_given_only_its_own_positions` (guard: `gap_hunter`, `options_clone`)

Where the mark comes from (unit/test_engine_state_broker_mark_source.py): the broker's own price, exactly as its
positions read gave it. Never the quote's middle (`Gateway._mark`), never a clamp, never a zero standing in for no
price; a real zero is passed on.

- `test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in` (absent, not a number, infinite, negative)
- `test_t3x_a_real_price_is_given_as_the_broker_gave_it_with_the_time_of_that_read` (2.35, 0.01, 1234.5)
- `test_t3x_a_price_too_large_for_a_number_of_the_answer_is_no_mark_never_infinity` (G-3: 1E+400, 9.9E+308, 1E+309)
- `test_t3x_the_largest_price_a_number_can_carry_is_still_given`
- `test_t3x_a_real_zero_from_the_broker_is_passed_on_as_zero`
- `test_t3x_the_time_is_when_the_positions_read_came_back_not_the_end_of_a_view_with_a_slow_clock_read`
- `test_t3x_the_quotes_mark_never_appears_in_the_engine_state_answer`
- `test_t3x_the_brokers_mark_is_given_when_the_gateway_holds_no_quote_mark_at_all`
- `test_t3x_a_positions_row_with_no_usable_current_price_is_read_as_no_price` (the adapter: no key, null, empty, not a price)
- `test_t3x_a_current_price_that_is_not_a_number_is_read_as_no_price` (the adapter: NaN, Infinity, -Infinity)
- `test_t3x_a_current_price_the_broker_gave_is_read_exactly` (the adapter: 2.35, 0, 0.00)

## Automatic arming, the order service's side (unit/test_auto_arm_*.py)

The chain is `quantdesk_execution.auto_arm`; each module has its own tests and each guard a red/green entry
(`AUTOARM`).

- `test_auto_arm_marker.py`: the suspended marker (unreadable is suspended; the first stop's code and the last stop's
  time, never back; cleared only by a later standing yes, never when it has no readable time)
- `test_auto_arm_stops.py`: every stop counts from its own time (a yes between two stops, a write that fails, a restart,
  an api outage, a clock set back), and one stop that lasts is written once
  Also: a night is never ended on the disk while a stop is owed; a latch names itself; a yes seen before a stop never
  clears it
- `test_auto_arm_order.py`: no api call in front of a poll's protective work, one a poll, the last thing in it
- `test_auto_arm_send.py`: the take report on its thread (no poll or sell waits, one at a time, the back-off, late answers)
- `test_disarm_report.py`: a disarm of the service's own is told until the api answers (the same bytes, the back-off, over
  a restart, one call a poll and never beside a take report, not past its day, not over a later arming; every 60 s when
  the api refuses the sender; only in a poll that has read the arming, never over an arming of the owner's that this
  service did not take, whatever the clocks say; in front of no sell; a fault found by the poll that first reads an
  arming of his is told for that arming, which never trades, over a restart too;
  a `disarms.json` of another shape stands in front of no stop)
- `test_auto_arm_edges.py`: single lines of the chain and of the requester, each with the one input that shows it; a
  kill set and cleared while the service was down
- `test_auto_arm_figures.py`: the take against the standing yes itself (`granted`, `grant_figures`)
- `test_auto_arm_confirm.py`: the dated confirmation (schema, date, before 09:59 New York, the figures hash)
- `test_auto_arm_first_night.py`: the first-night state and the count of the day's entries from the trade files
- `test_auto_arm_cap.py`: one entry a night, also after a clean first night: every automatic night until the owner's own file
  takes it off, from the next arming on; any doubt about that file leaves it on
- `test_auto_arm_take.py`: the take (once a day, the one environment, no kill since the issue, final on any refusal,
  never after a restart) and its report
- `test_auto_arm_chain.py`: between the take and the close (confirm lock, the 09:59 drop, kill, latch and reconcile
  block watches, the owed marker, one entry of one contract)
- `test_auto_arm_clean.py`, `test_auto_arm_eod.py`: the end-of-day judgement, clause by clause, and the 16:45 job
- `test_auto_arm_newer.py`: once the api serves a newer arming that can be read, the older one is over, his own or the
  automatic one, also when the newer one is refused; open trades stay protected, nothing is suspended or disarmed
- `test_auto_arm_owner_stop.py`: the owner's own disarm in the first automatic night: it does not pass and is no fault,
  nor does a night whose end nobody saw; the night's record keeps it, and the journal gets no `disarm` row
- `test_auto_arm_suspended.py`: the marker told to the api (first poll, every change, every 60 s, one send at a time on
  a thread of its own; a failed one changes nothing)
- `test_auto_arm_flat_view.py`: the flat view for the host's nightly decision (counts under the time of the broker read,
  never fresher; a broker that cannot be read, a restart, an account not verified write nothing)
- `test_flat_view_whole.py` (FW-1): a view with a row that says nothing (positions or open orders, alone or beside good
  ones, the first view, the reads for the closes) writes no flat view; the next whole one does; a part of a share is held
- `test_own_row_unread.py` (FW-2): our own positions row that cannot be read is a failed read, never "0 held": the stop
  rests on, no close goes out, nothing disarms, page for page as a failed read; the next whole answer goes on. A bad row
  beside our good one holds no close back. Only the list bad, only the single read bad, or both; and no protective call
  is spent looking for a sell too many. The counter-test: an answer read whole that shows nothing held still ends the stop
- `test_auto_arm_requester.py`: the requester job (`request`, `state`)
- `test_auto_arm_api.py`, `test_auto_arm_config.py`, `test_auto_arm_word.py`: the api calls, the decisions folder
  setting, the word check's one allowed line
- `test_auto_arm_told.py`: an arming refused or let go is told to the api until it answers, up to the close, over a
  restart too
- `test_auto_arm_wait.py`: a start, or an arming up to 5 s ahead, waits and uses no try; nothing else waits, no wait
  ends in an arming a fresh judgement would refuse, and none is taken at 09:59
- `test_auto_arm_gateway.py`, `test_auto_arm_holes.py`: the chain through the real gateway (every hook);
  `test_auto_arm_wiring.py`: `build` gives the gateway its chain, `serve` judges its start only under the process
  lock and writes the flat view after each poll

## BVA: the age of the broker view (unit/test_engine_state_positions_read_at.py)

`GET /v1/state/{engine}` carries `positions_read_at`, the time the broker's positions were last really read (the last
good read), never the time of the answer; null when this process has had none. No other field changes, and the
published snapshot does not carry it.

- `test_bva_the_answer_carries_the_time_of_the_last_positions_read_not_its_own` (an engine holding a position, one holding none)
- `test_bva_while_the_broker_cannot_be_read_the_time_stays_that_of_the_last_good_read` (the account, orders or positions read fails)
- `test_bva_it_is_null_until_the_first_good_read`
- `test_bva_after_a_restart_with_no_broker_the_position_is_listed_and_the_time_is_null`
- `test_bva_a_slow_clock_read_does_not_make_the_positions_look_younger`
- `test_bva_a_kept_answer_carries_the_time_of_the_read_it_was_built_on`
- `test_bva_the_snapshot_does_not_carry_it_and_still_passes_its_schema` (guard)
- `test_bva_it_is_the_only_key_added_to_the_answer` (guard: no key dropped)

## CLOCK: one slow clock read never disarms (unit/test_clock_sample.py, unit/test_clock_sample_span.py)

The poll compared the broker clock's stamp with this host's time taken after the answer arrived, so the time an
answer took counted as skew and one answer over 2 s late disarmed. The stamp is now compared with the moment nearest
to it between the host's time before the request and its time after the answer (`gateway._host_time_at`): a sample
counts for the least difference it proves. The 2 s bound is core's and is not touched.

- `test_a_clock_answer_seconds_late_with_no_true_skew_does_not_disarm_or_write_a_disarm_row` (armed or not; no
  disarm, page, journal row or report)
- `test_guard_a_late_clock_answer_that_does_not_disarm_today_does_not_disarm` (guard: the delay before the stamp)
- `test_guard_a_true_skew_over_two_seconds_disarms_at_a_prompt_read` (guard)
- `test_guard_a_true_skew_of_two_seconds_or_less_does_not_disarm` (guard)
- `test_guard_a_late_answer_does_not_hide_a_true_skew_past_the_next_prompt_read` (guard)
- `test_guard_the_skew_bound_is_two_seconds_and_cannot_be_set_wider` (guard)
- `test_clock_sample_counts_for_the_least_difference_it_proves`
- `test_clock_sample_with_no_span_is_judged_against_the_time_after_the_answer_as_before` (a wall clock set back
  during the read; a stamp with no zone)
- `test_clock_answer_that_is_late_hides_no_more_of_a_true_skew_than_the_time_it_took` (what the rule gives up, pinned)

## F8: the loss limits are judged after a restart with a position open (unit/test_loss_latch_unarmed.py, unit/test_loss_latch_day_arming.py)

`Gateway._latches` returned at once with no arming in memory, so a position open after a restart that did not get its
arming back had no day, week or engine loss latch. With no arming held and a trade of ours held (FF-3), the latches are now
judged with the limits of the arm record this gateway last accepted and journalled, if that was today in New York
(`Gateway._day_arming`). Nothing else is ever read for a limit and none is made up; with no such record nothing is
judged, as before.

- `test_f8_a_day_loss_at_the_journalled_limit_latches_after_a_restart_that_lost_the_arming` (the source answers
  without it, cannot be reached, or the restore is refused; at the limit and past it)
- `test_guard_f8_a_day_loss_just_inside_the_limit_trips_nothing` (guard)
- `test_guard_f8_with_no_position_open_a_loss_trips_nothing_once_the_arming_is_lost` (guard)
- `test_guard_f8_with_no_arm_record_for_the_day_nothing_is_judged` (guard: a position held into the next day)
- `test_guard_f8_armed_the_day_loss_latches_at_the_journalled_limit_and_not_a_cent_inside` (guard)
- `test_f8_an_arming_the_owner_withdrew_with_a_position_open_leaves_its_day_limit_judged` (no restart)
- `test_f8_an_arming_that_ran_out_with_a_position_open_leaves_its_day_limit_judged`
- `test_f8_the_limit_judged_is_the_journalled_arming_s_not_a_wider_one_the_source_serves_now`
- `test_f8_the_limit_judged_is_the_journalled_arming_s_not_a_tighter_one_the_source_serves_now`
- `test_f8_a_journalled_arming_that_no_longer_reads_gives_no_limit_and_none_is_made_up`
- `test_f8_a_position_that_is_no_trade_of_ours_is_not_judged_once_the_arming_is_lost`
- `test_f8_a_latch_disarm_that_is_journalled_is_not_written_paged_or_reported_again_by_a_restart` (one event, one
  page, one journal row, one report, however many restarts follow)
- `test_f8_a_latch_disarm_made_with_no_arming_held_is_not_made_again_by_a_restart`
- `test_f8_a_latch_fault_marked_before_a_restart_is_still_a_fault_after_it`

## F4: a full disk never stops an exit (unit/test_exits_under_faults.py, unit/test_exit_saves_unwritten.py)

A trade-file save that fails no longer raises into an exit, a flatten or a stop that goes back (`OMS.save`): the
trade goes on from memory, the owner is paged `TRADE_FILE_UNWRITABLE`, and the file is written again by the next save
and by every poll. docs/state-machine.md says what a restart loses meanwhile and why no second sell can follow.

- `test_f4_one_failed_save_never_stops_the_exit_or_leaves_the_lots_bare` (twelve cases: each of eleven saves alone)
- `test_f4_a_disk_full_for_the_whole_exit_never_stops_it_or_leaves_the_lots_bare` (nine scenarios, every save)
- `test_guard_f4_on_a_healthy_disk_each_scenario_does_what_it_says_and_meets_the_oracle` (guard)
- `test_guard_f4_the_fault_is_a_full_disk_s_error_out_of_the_real_save` (guard)
- `test_f4_a_trade_file_that_cannot_be_written_is_paged_once_and_written_at_the_first_poll_with_room`
- `test_f4_a_later_episode_is_paged_again`
- `test_f4_an_error_that_is_not_the_disk_s_is_raised_as_before`
- `test_f4_no_entry_is_sent_while_its_trade_file_cannot_be_written` (the save that still raises)
- `test_f4_a_slippage_count_that_cannot_be_saved_is_still_a_latch_fault` (the other one)
- `test_f4_a_trade_kept_only_in_memory_is_managed_from_memory_until_it_is_flat`
- `test_f4_a_restart_after_a_sell_that_filled_unsaved_sends_no_second_sell`
- `test_f4_a_restart_with_the_unsaved_sell_filled_meanwhile_sends_no_second_sell`
- `test_f4_a_restart_with_the_unsaved_sell_still_working_keeps_it_the_trade_s_one_sell`
- `test_f4_a_stop_that_went_back_unsaved_is_the_trade_s_one_stop_after_a_restart`
- `test_f4_a_restart_after_a_disk_that_took_neither_the_file_nor_the_journal_sends_no_second_sell`

## FF-1 and FF-6: an order neither the file nor the journal has is found at the broker (unit/test_orders_given_back.py)

A sell or a stop goes out even when the whole disk is full. The next process reads the broker's own order list once,
before any exit, flatten or stop, and gives back every order that carries an open trade's own client order id
(`OMS.find_lost`, `outbox/adopt.py`). Until the list has been read those trades are held, and the owner is paged.
Some run the real adapter over a mock transport.

- `test_ff1_a_sell_the_disk_never_took_that_filled_is_not_sold_again_from_other_lots`
- `test_ff1_an_exit_asked_before_the_first_poll_finds_the_sell_first`
- `test_ff1_an_unfilled_sell_the_disk_never_took_is_followed_to_its_end_and_the_stop_rests_again`
- `test_ff1_the_time_an_adopted_sell_has_worked_runs_from_when_the_broker_took_it`
- `test_ff1_what_an_adopted_sell_filled_in_part_is_booked_and_only_the_rest_is_sold`
- `test_ff1_after_a_partial_exit_the_disk_never_took_kill_3_sells_the_rest_and_no_more`
- `test_ff1_a_process_that_died_with_only_the_rest_s_stop_out_keeps_that_stop_and_covers_every_lot`
- `test_ff1_a_stop_that_went_back_while_the_disk_was_full_is_the_trade_s_one_stop`
- `test_ff6_lots_whose_stop_went_back_while_the_disk_was_full_can_still_be_sold_once`
- `test_ff1_a_stop_sent_on_an_earlier_day_is_found_too`
- `test_ff1_a_sell_of_an_earlier_day_that_filled_is_booked_and_its_lots_are_not_sold_again`
- `test_ff1_the_next_sell_never_takes_an_id_the_broker_has`
- `test_ff1_an_order_that_is_not_the_trade_s_own_by_id_contract_and_side_is_never_booked`
- `test_ff1_while_the_list_cannot_be_read_nothing_is_sold_or_cancelled_and_it_is_asked_again`
- `test_ff1_what_the_process_before_sent_while_it_still_held_the_lease_is_found_too`
- `test_ff1_kill_3_set_while_the_lease_is_awaited_goes_on_as_in_any_restart`
- `test_ff1_while_the_list_cannot_be_read_a_resting_stop_stays_as_it_is`
- `test_ff1_while_the_list_cannot_be_read_a_known_sell_is_neither_cancelled_nor_doubled`
- `test_ff1_a_trade_opened_by_this_process_is_not_held_for_the_list`
- `test_ff1_a_healthy_restart_reads_the_list_once_and_sends_nothing`
- `test_ff1_a_start_with_no_trade_open_reads_no_list`
- `test_ff1_what_was_found_is_in_the_journal_for_the_process_after`
- `test_ff1_an_order_found_while_the_journal_still_takes_nothing_is_the_trade_s_all_the_same`
- `test_ff1_an_option_s_lost_sell_is_found_the_same_way`
- `test_ff1_a_filled_buy_the_list_gives_back_is_never_settled_as_a_late_sell`
- `test_ff1_a_failed_read_that_pauses_the_order_list_holds_the_exits_until_the_list_answers`

## FF-5: a restart never lowers a stop (unit/test_stop_level_after_restart.py)

- `test_ff5_a_move_under_the_raised_stop_is_refused_after_a_restart_from_an_older_file`
- `test_ff5_an_exit_that_does_not_fill_puts_the_stop_back_at_the_raised_level`
- `test_ff5_a_raise_the_broker_refused_is_not_the_level`
- `test_ff5_a_refused_raise_is_not_the_level_when_the_old_stop_could_not_go_back_either`
- `test_ff5_the_newest_stop_says_the_level_and_not_the_highest_one`
- `test_ff5_a_level_between_two_ticks_stays_as_it_was_asked`
- `test_ff5_a_remembered_raise_that_was_made_is_not_still_waiting_after_the_restart`

## FF-2 and FF-3: the day's flows after a restart, and whose lots are judged (unit/test_flows_after_restart.py)

- `test_ff2_a_withdrawal_is_not_a_loss_after_a_restart`
- `test_ff2_a_deposit_hides_no_loss_after_a_restart`
- `test_ff2_while_the_flows_cannot_be_read_nothing_is_judged_the_state_says_so_and_they_are_asked_again`
- `test_ff2_an_arming_waits_for_the_flows_and_is_then_restored`
- `test_ff2_an_arming_restored_with_nothing_held_has_the_flows_too`
- `test_ff2_a_restart_reads_the_flows_once`
- `test_ff2_flows_read_on_one_day_are_not_the_next_day_s`
- `test_ff3_lots_that_are_no_trade_of_ours_are_not_judged_by_an_arming_that_is_not_held`
- `test_ff3_a_trade_of_ours_held_past_the_arming_s_end_is_judged_on`

## FF-4: a late clock answer is no proof (unit/test_clock_round_trip.py)

- `test_ff4_a_true_skew_behind_late_answers_takes_no_entry_once_the_last_proof_is_old`
- `test_ff4_a_new_process_that_only_ever_had_late_answers_takes_no_entry_at_all`
- `test_ff4_one_late_answer_between_agreeing_clocks_neither_disarms_nor_holds_an_entry`
- `test_ff4_a_late_answer_does_not_count_a_failed_read_as_mended`
- `test_ff4_a_prompt_answer_at_the_bound_is_a_fresh_reading`
- `test_ff4_a_host_clock_stepped_during_a_read_is_not_taken_for_a_good_reading`
- `test_ff4_a_late_answer_whose_time_a_clock_set_back_hides_is_not_a_good_reading`

## FF-7 and FF-9: edits a review found unnoticed (unit/test_saves_and_arming_pins.py)

- `test_ff7_both_files_are_written_again_by_one_poll_with_room`
- `test_ff7_one_trade_saved_does_not_forget_the_other`
- `test_ff9_two_trades_unsaved_in_one_episode_are_one_page_under_its_own_name`
- `test_ff9_a_value_error_of_a_save_is_raised_and_not_taken_for_a_full_disk`
- `test_ff9_a_latch_disarm_only_one_of_its_two_records_has_is_not_made_again_by_a_restart`
- `test_ff9_the_time_of_a_latch_disarm_is_the_file_s_when_both_have_one_as_a_restore_reads_it`
- `test_ff9_an_arming_stamped_in_another_zone_is_of_its_new_york_day`
- `test_ff9_the_evening_is_still_the_arming_s_day_when_the_utc_day_is_over`
- `test_ff9_an_arming_held_but_disarmed_is_still_the_one_judged`
- `test_ff9_a_trade_of_ours_is_judged_when_the_view_does_not_show_its_lots`

## F6: an engine silent with a trade held (standing latch `engine_silent`; unit/test_silent_engine.py)

Ten minutes with no heartbeat from an engine that holds a trade, in session, timed on the heartbeats' own clock
(never the wall clock): its trades are flattened, the latch trips, `LATCH_ENGINE_SILENT` pages once. `risk/standing.py`.

- `test_f6_an_engine_silent_for_ten_minutes_with_its_trade_open_has_that_trade_flattened`
- `test_f6_the_silent_close_is_one_collared_limit_sell_at_a_time_never_a_market_order`
- `test_f6_a_silent_engine_with_a_trade_open_trips_the_standing_latch_and_is_disarmed_for_it`
- `test_f6_a_silent_engine_with_a_trade_open_is_paged_once_at_the_priority_that_wakes`
- `test_f6_after_a_restart_the_ten_minutes_run_from_the_gateways_own_start`
- `test_f6_a_heartbeat_after_a_restart_is_what_the_ten_minutes_run_from`
- `test_guard_f6_nine_minutes_of_silence_does_nothing_more_than_today`
- `test_guard_f6_a_silent_engine_with_no_trade_open_is_not_flattened_or_disarmed`
- `test_guard_f6_another_engines_trades_are_untouched`
- `test_guard_f6_a_delivery_which_is_no_engines_trade_is_never_sold_for_silence`
- `test_guard_f6_outside_the_session_nothing_is_sent`
- `test_guard_f6_a_heartbeat_that_returns_before_ten_minutes_cancels_the_count`
- `test_guard_f6_a_wall_clock_that_jumps_an_hour_is_not_an_hour_of_silence`
- `test_guard_f6_a_wall_clock_jump_right_after_a_restart_is_not_silence_since_the_start`
- `test_guard_f6_after_a_restart_nine_minutes_from_the_start_do_nothing`

## ENF: an exit that has not made its trade flat (standing latch `exit_not_flat`; unit/test_exit_not_flat.py)

Five minutes from the first ask of an engine's exit or flatten of a whole trade, in session, the trade still held:
the latch trips, `LATCH_EXIT_NOT_FLAT` pages once, nothing is sent for it.

- `test_an_exit_first_asked_five_minutes_ago_with_its_trade_not_flat_trips_the_standing_latch`
- `test_an_exit_not_flat_after_five_minutes_is_paged_once_at_the_priority_that_wakes`
- `test_the_five_minutes_run_from_the_first_ask_not_from_the_latest`
- `test_a_flatten_first_asked_five_minutes_ago_with_its_trade_not_flat_trips_the_standing_latch_too`
- `test_the_rule_sends_nothing_new_and_leaves_the_trade_under_its_stop`
- `test_guard_a_trade_flat_at_four_minutes_fifty_nine_disarms_nothing`
- `test_guard_a_trade_closed_by_its_stop_inside_five_minutes_disarms_nothing`
- `test_guard_a_trade_with_no_exit_asked_is_never_disarmed_for_staying_open`
- `test_guard_five_minutes_after_an_unfilled_exit_the_gateway_has_sent_nothing_and_the_stop_rests`

## SRD: a trade whose sells the broker refuses (standing latch `sell_refused`; unit/test_sell_refusals_disarm.py)

The broker's third refusal with no sell taken in between trips the latch; `LATCH_SELL_REFUSED` pages once an episode.
The block after three refusals of any kind, the gateway's own call budget's too, is as before.

- `test_three_broker_refusals_of_a_sell_trip_the_standing_latch_and_disarm`
- `test_three_refusals_of_the_gateways_own_flatten_sells_trip_it_too`
- `test_guard_the_third_refusal_blocks_the_trade_and_pages_once_at_the_priority_that_wakes`
- `test_guard_after_every_refusal_the_stop_is_put_back`
- `test_guard_a_blocked_trade_sends_no_ordinary_exit`
- `test_guard_a_blocked_trades_flatten_tries_one_collared_limit_each_30_s_in_session_never_a_market_order`
- `test_guard_a_blocked_trades_flatten_sends_nothing_after_the_close`

## HPC: a position held past the close (standing latch `held_past_close`; unit/test_held_past_close.py)

Tripped also with nothing armed, and for a trade of an earlier day found at a later start; `LATCH_HELD_PAST_CLOSE`
pages once. See docs/kill-states.md, "Fit to manage positions".

- `test_a_position_held_past_the_session_close_trips_the_standing_latch_and_disarms`
- `test_a_position_held_past_the_close_trips_the_latch_also_when_nothing_was_armed`
- `test_a_position_found_held_the_morning_after_a_close_nobody_watched_trips_the_latch_too`
- `test_guard_flat_at_the_close_disarms_nothing`
- `test_guard_a_trade_closed_in_the_last_seconds_before_the_close_disarms_nothing`
- `test_guard_no_trade_at_the_close_disarms_nothing`

## BLX: blind exits on two trades in one day (standing latch `blind_exits`; unit/test_blind_exits.py)

Counted by trade (`EXIT_BLIND` and every `EXIT_BLIND_R<n>` of one trade are one), for each engine and New York day,
from what is on disk; `LATCH_BLIND_EXITS` pages once.

- `test_the_first_blind_exit_of_a_second_trade_that_day_trips_the_standing_latch_and_disarms`
- `test_the_latch_is_paged_once_at_the_priority_that_wakes`
- `test_a_restart_between_the_first_trades_blind_exit_and_the_seconds_does_not_lose_the_count`
- `test_three_blind_attempts_on_one_trade_and_then_the_first_on_a_second_trade_trip_it`
- `test_a_later_attempt_is_a_blind_exit_of_its_trade_like_the_first`
- `test_guard_the_second_trades_blind_exit_itself_goes_out_as_any_other`
- `test_guard_one_blind_exit_does_nothing_more_than_today`
- `test_guard_three_blind_attempts_on_one_trade_do_nothing_more_than_one`
- `test_guard_one_blind_exit_posted_twice_is_one_blind_exit`
- `test_guard_a_blind_exit_the_gateway_cannot_tie_to_a_trade_does_not_count`
- `test_guard_blind_exits_of_two_trades_on_different_days_do_not_add_up`
- `test_guard_another_engines_blind_exit_does_not_count`
- `test_guard_exits_whose_reason_is_not_blind_are_not_counted`

## F7: the first-fill closers (unit/test_closers_proven.py)

A trade closed because it could not be kept protected trips the existing `unprotected` latch; a fill with no stop
the broker has shown within 60 s, on the broker's own times, is closed by the manager's closer
(`protect/first_stop.py`, `risk/standing.py`).

- `test_guard_f7_after_more_than_three_failed_tries_to_rest_the_stop_the_gateway_closes_the_trade_itself`
- `test_f7_a_trade_closed_because_its_stop_could_not_be_kept_resting_disarms`
- `test_guard_f7_a_stop_the_broker_refuses_again_and_again_is_closed_and_disarmed`
- `test_guard_f7_the_unprotected_latch_trips_at_the_second_fresh_poll_and_disarms`
- `test_guard_f7_a_poll_whose_view_of_the_broker_is_not_fresh_does_not_count_toward_the_latch`
- `test_f7_a_trade_given_up_at_a_poll_whose_view_is_not_fresh_latches_and_no_engine_gets_an_entry_before_the_disarm`
- `test_guard_f7_a_stop_put_back_at_the_next_poll_never_trips_the_latch`
- `test_guard_f7_today_a_stop_sent_and_never_acknowledged_counts_as_working_inside_sixty_seconds`
- `test_f7_a_stop_never_acknowledged_within_sixty_seconds_of_the_fill_is_closed_and_disarmed`
- `test_f7_a_stop_whose_outcome_stays_unknown_for_sixty_seconds_after_the_fill_is_closed_and_disarmed`
- `test_f7_the_sixty_seconds_run_from_the_brokers_fill_time_not_from_the_poll_that_saw_the_fill`
- `test_guard_f7_a_stop_the_broker_took_inside_sixty_seconds_is_in_time_however_late_a_poll_sees_it_resting`
- `test_guard_f7_a_stock_whose_stop_leg_went_live_with_the_fill_is_in_time_however_late_the_first_poll`

A lost first stop that is found after the mark, and what takes the mark back or leaves it
(unit/test_late_mark_taken_back.py):

- `test_f7_a_first_stop_found_after_the_mark_and_in_time_by_the_brokers_times_keeps_its_trade`
- `test_f7_the_mark_stays_when_the_brokers_times_do_not_prove_the_stop`
- `test_f7_a_stop_for_only_part_of_the_lots_takes_no_mark_back`
- `test_f7_a_stop_whose_cancel_is_asked_for_a_sell_takes_no_mark_back`
- `test_f7_a_sell_that_was_lost_and_can_still_turn_up_takes_no_mark_back`
- `test_f7_a_found_stop_that_ends_right_after_leaves_no_minute_without_a_close`
- `test_f7_the_mark_stays_while_the_order_list_is_unread_after_a_restart`

## STK: what the standing stops keep (unit/test_standing_stops_kept.py)

What a stop keeps is on disk and survives a restart, a latch that cannot be written is a fault told as one, nothing
in a stop's own hook keeps an engine's exit from running, and a trade given up trips `unprotected` once.

- `test_the_five_minutes_of_an_exit_not_flat_run_on_across_a_restart`
- `test_an_exit_meant_to_leave_lots_starts_no_five_minutes_and_the_first_exit_of_the_whole_trade_does`
- `test_a_standing_stop_whose_latch_file_cannot_be_written_pages_and_disarms_as_an_unreadable_latch`
- `test_a_fault_in_the_stops_own_hook_never_keeps_an_engines_exit_from_running`
- `test_a_trade_given_up_trips_the_unprotected_latch_once_not_again_after_the_owner_removed_it`
- `test_a_trade_given_up_and_closed_before_a_restart_does_not_trip_the_unprotected_latch_again`

## S-1: a fault inside the standing stops (unit/test_standing_stops_faults.py)

A check that raises stops neither the poll's own rules, which run first, nor the other checks. Paged and logged once
while it lasts. Each parametrized test runs for every check and for the session's end and the expiry day.

- `test_s1_a_fault_in_one_check_never_keeps_the_days_flatten_from_going_out`
- `test_guard_s1_a_fault_in_the_closer_never_keeps_the_days_flatten_from_going_out`
- `test_s1_after_a_restart_a_refused_read_of_the_entry_order_never_keeps_the_flatten_from_going_out`
- `test_s1_a_fault_in_a_check_never_keeps_the_do_not_exercise_sweep_from_going_out`
- `test_s1_the_standing_stops_are_checked_after_the_polls_own_rules_and_before_its_disarm`
- `test_s1_the_other_checks_run_at_the_poll_one_of_them_fails_at`
- `test_s1_one_trades_refused_read_never_keeps_another_late_trade_from_its_closer`
- `test_s1_a_check_that_keeps_failing_is_paged_and_logged_once_and_resolved_when_it_ends`
- `test_s1_a_closer_that_keeps_failing_is_paged_and_logged_once_and_resolved_when_it_ends`
- `test_s1_a_refused_read_is_told_and_leaves_the_gateway_armed_and_a_fault_of_the_checks_own_disarms`

## S-2: a latch file removed while its condition holds (unit/test_standing_stops_removed.py)

In force again at the next poll, and an arming waiting for that poll is refused `LATCHED`, never taken first.

- `test_s2_a_file_removed_while_its_condition_holds_is_back_at_the_next_poll_and_no_arming_is_taken_first` (the four conditions, and `unprotected` for a late, a given-up and a bare trade)
- `test_s2_after_a_removal_the_next_blind_exit_of_the_day_trips_the_latch_at_once`
- `test_s2_a_check_that_could_not_judge_does_not_say_the_condition_is_over`
- `test_guard_s2_after_a_removal_the_old_blind_exits_alone_do_not_trip_the_latch_again`
- `test_guard_s2_once_the_condition_is_over_and_the_file_removed_the_next_arming_is_taken`
- `test_guard_s2_a_file_removed_while_the_service_is_down_is_back_at_the_first_poll_and_no_arming_is_taken_first`

## S-3, S-4: what the standing stops judge (unit/test_standing_stops_judged.py)

- `test_s3_the_closer_goes_on_with_a_late_trade_left_exiting`
- `test_guard_s3_while_a_late_trades_sell_works_the_closer_sends_no_other`
- `test_s4_a_trade_the_poll_itself_closes_at_an_early_close_is_not_held_past_it`
- `test_guard_s4_a_trade_the_poll_could_not_close_at_an_early_close_is_held_past_it`
- `test_s4_sells_the_gateways_own_budget_turned_away_do_not_trip_sell_refused`
- `test_s4_a_sell_the_budget_turned_away_between_the_brokers_refusals_neither_counts_nor_ends_the_count`
- `test_guard_s4_a_sell_the_broker_takes_ends_the_count`

## ST-1: the closers' time (unit/test_standing_stops_closer_time.py)

A closer never takes a stop away that it cannot follow with a sell. One, two and four contracts, a broker that takes
0.1 or 1.8 s a read and lands a cancel after 0.3 or 2.5 s, and no buyer.

- `test_st1_every_trade_gets_its_sell_and_no_lot_is_left_bare`
- `test_st1_a_stop_is_not_cancelled_with_too_little_of_the_poll_left_and_goes_first_at_the_next`
- `test_st1_once_its_cancel_is_out_a_trade_is_closed_on_at_every_poll`
- `test_st1_the_minute_between_two_finished_tries_of_a_late_trade_stands`

## KR-1: the sell before a new stop (unit/test_close_before_new_stop.py)

Kill 3, the session's end, the expiry rule, a silent engine and a late trade, on a broker that keeps count of the lots
sold and on one that does not. A read takes 1 to 5 s and a cancel lands after 8 to 40 s, in the poll, between two or after
the hold of the exit.

- `test_kr1_the_sell_goes_before_a_new_stop_whenever_the_cancel_lands`
- `test_kr1_a_late_trade_is_not_left_to_its_next_minute`
- `test_kr1_an_entry_that_never_filled_does_not_bring_the_round_back`
- `test_kr1_a_stop_missing_from_the_list_is_not_sold_beside`
- `test_kr1_nothing_goes_beside_an_early_sell_whose_answer_was_lost`
- `test_kr1_a_try_that_sends_nothing_ends_in_a_stop_that_stays_for_the_poll`
- `test_kr1_a_kill_taken_back_brings_the_stop_back`
- `test_kr1_with_the_lease_store_lost_its_own_rule_decides`
- `test_kr1_a_stop_that_filled_before_its_cancel_landed_is_not_sold_again`
- `test_kr1_a_kill_set_inside_a_poll_is_acted_on_in_that_poll`
- `test_kr1_the_lease_lost_after_the_early_try_sends_nothing_more_in_that_poll`
- `test_kr1_a_kill_controller_without_a_gateway_closes_at_kill_3`
- `test_kr1_asking_whether_the_stop_has_ended_uses_no_call_the_trade_holds`
- `test_kr1_an_early_step_that_fails_leaves_the_close_to_the_same_poll`
- `test_kr1_a_restart_between_the_cancel_and_the_sell_sells_once`
- `test_kr1_the_lease_store_lost_and_back_within_one_close`
- `test_kr1_another_trades_first_stop_does_not_wait_for_the_early_sell`
- `test_kr1_a_stop_whose_read_the_broker_refuses_is_not_known_to_have_ended`
- `test_kr1_the_early_step_does_not_ask_for_the_stop_of_an_engines_exit`
- `test_kr1_a_stock_under_its_entrys_own_stop_is_sold_before_a_new_one`
- `test_kr1_what_can_never_be_sold_stays_under_a_stop_with_a_page`
- `test_kr1_with_one_trade_the_rule_for_first_stops_changes_nothing`
- `test_kr1_a_stop_that_filled_without_a_price_is_not_sold_beside`
- `test_kr1_a_sell_that_filled_without_a_price_is_not_sold_again`
- `test_kr1_a_price_that_never_comes_is_paged_and_nothing_is_sold`
- `test_kr1_the_early_step_sells_no_lot_the_journal_knows_as_sold`
- `test_kr1_the_early_step_pages_nothing_for_a_lot_the_journal_knows_as_sold`
- `test_kr1_a_stop_whose_lookup_says_404_once_it_has_ended_is_sold_before_a_new_one`
- `test_kr1_a_trade_left_without_a_stop_after_its_try_is_closed_in_the_same_poll`
- `test_kr1_a_first_stop_that_fails_does_not_keep_the_other_trade_from_its_sell`

## LF-1: a lot that is called free late (unit/test_lot_shown_free_late.py)

An engine's exit, kill 3 and the session's end, at a broker that calls a lot free 0 to 20 s after the end of the stop that
held it, or never; cancels that land at once, after 1 s and after 8 s; a broker that refuses a sell for more than is really
free, one that refuses nothing, and one that refuses whatever it does not call free, a stop too. Every call counts in the real
call budget.

- `test_lf1_a_lot_shown_free_up_to_5_s_late_is_sold_at_the_second_try_at_the_latest`
- `test_lf1_a_lot_that_stays_held_is_paged_once_and_covered_as_before`
- `test_lf1_no_try_looks_for_more_than_8_s_however_slow_the_broker`
- `test_lf1_a_slow_broker_sells_at_the_second_try_too`
- `test_lf1_the_first_try_ends_with_the_polls_time`
- `test_lf1_a_clock_set_back_does_not_make_it_look_for_ever`
- `test_lf1_a_look_takes_no_call_that_is_held_and_leaves_two`
- `test_lf1_the_stop_that_filled_after_all_is_booked_and_nothing_is_sold`
- `test_lf1_a_lot_taken_by_hand_while_it_looks_is_the_shortfall_as_before`
- `test_lf1_a_look_that_gets_no_answer_ends_it_as_the_first_read_does`
- `test_lf1_another_order_really_holds_the_lot`
- `test_lf1_an_order_known_to_work_on_the_symbol_is_not_waited_for`
- `test_lf1_a_stop_gone_by_the_views_alone_is_not_waited_for`
- `test_lf1_of_two_lots_one_free_nothing_is_waited_for`
- `test_lf1_an_exit_a_second_after_the_buy_filled_sells_once_the_lot_is_free`
- `test_lf1_the_stop_that_goes_back_and_a_restart_keep_the_count`
- `test_lf1_a_sell_the_broker_took_ends_the_count_and_a_refused_one_does_not`
- `test_lf1_a_broker_that_gets_quicker_after_three_tries_is_still_sold_to`
- `test_lf1_a_long_try_that_only_waited_for_its_turn_is_not_used_up`
- `test_lf1_the_page_rings_in_the_quiet_hours`
- `test_lf1_the_later_alarms_still_come`
- `test_lf1_every_exit_leaves_its_figure_on_the_trades_file_and_in_the_log`
- `test_lf1_the_figure_is_no_write_of_its_own_and_no_log_or_full_disk_stops_the_sell`
- `test_lf1_a_trade_file_without_the_figure_or_with_a_damaged_one_loads_and_closes`
- `test_lf1_the_version_before_reads_the_trades_file_and_this_one_reads_its_file_again`
- `test_lf1_a_trades_file_keeps_the_last_twenty`
- `test_lf1_one_trade_a_poll_looks_past_its_time_and_the_others_have_their_turn`
- `test_lf1_one_that_waits_for_its_turn_and_does_not_come_again_is_passed_over`
- `test_lf1_the_long_look_trips_nothing_and_a_kill_is_taken_up_after_it`
- `test_lf1_with_the_database_lost_it_looks_only_while_a_sell_could_be_undone`
- `test_lf1_a_flattens_looks_leave_it_every_call_it_holds`
- `test_lf1_the_database_lost_while_it_looks`

**The version before (06194b5) and the trades' files.** The suite does not carry that version's code. The test above pins its
rule (the fields it knows stay as they are, every other one is dropped), the form of the file, and the way back. The same with
that version's own loader, from the root of a clone that holds `main`, with the test environment active; it prints the two dropped fields among
the others and ends with `read again`:

```
d=$(mktemp -d); mkdir "$d/before"; git archive 06194b5 src | tar -x -C "$d/before"
PYTHONPATH=src:tests python - "$d" <<'E'
import shutil, sys
from pathlib import Path
from unit.test_lot_shown_free_late import EVER, Scene
s = Scene(Path(sys.argv[1]) / "rig", late=EVER)
s.ask()
shutil.copytree(s.r.data / "trades", Path(sys.argv[1]) / "trades")
E
cp -R "$d/trades" "$d/new"
PYTHONPATH="$d/before/src" python - "$d" <<'E'
import json, sys
from pathlib import Path
from quantdesk_execution.oms.trades import TradeStore
store = TradeStore(Path(sys.argv[1]) / "trades")
(t,) = store.load_all()
store.save(t)
new, old = (json.loads(next((Path(sys.argv[1]) / n).glob("qd-*.json")).read_text()) for n in ("new", "trades"))
assert old == {k: v for k, v in new.items() if k in old}
print("dropped:", *sorted(set(new) - set(old)))
E
PYTHONPATH=src python - "$d" <<'E'
import sys
from pathlib import Path
from quantdesk_execution.oms.trades import TradeStore
(t,) = TradeStore(Path(sys.argv[1]) / "trades").load_all()
assert (t.held, t.lot_tries, t.lot_waits) == (1, 0, [])
print("read again")
E
```

## ST-2 to ST-8: the latch first, and what a restart remembers (unit/test_standing_stops_latch_first.py)

- `test_st2_wherever_the_process_dies_no_trade_is_closed_for_a_fault_with_the_gateway_armed`
- `test_st2_the_latch_stands_before_the_sell_goes_out`
- `test_st2_a_latch_that_cannot_be_written_never_holds_the_sell_back_and_is_owed_over_a_restart`
- `test_st2_a_latch_the_owner_cleared_is_not_counted_again_for_a_trade_closed_before_the_restart`
- `test_st3_while_an_engine_that_holds_a_trade_is_not_heard_since_the_start_nothing_is_armed`
- `test_st3_a_cleared_latch_and_a_restart_arm_nothing_while_the_engine_is_still_silent`
- `test_guard_st3_meanwhile_exits_stops_and_closers_run`
- `test_guard_st3_an_engine_that_holds_nothing_need_not_be_heard`
- `test_st4_no_entry_is_accepted_between_the_third_refusal_and_the_poll`
- `test_st4_three_refusals_latch_although_the_stop_fills_before_the_poll`
- `test_st6_a_latch_that_could_not_be_written_is_owed_and_nothing_is_armed_or_entered_until_it_stands`
- `test_st6_the_count_of_polls_with_no_stop_is_owed_too`
- `test_st8_a_sell_the_broker_takes_and_then_rejects_counts_for_the_latch_and_not_for_the_block`
- `test_guard_st8_a_sell_that_worked_and_ended_unfilled_ends_the_count`
- `test_st7_a_404_on_a_replaced_first_stop_after_a_restart_never_sells_a_trade_whose_own_stop_rests`
- `test_guard_st7_a_first_stop_the_broker_shows_as_late_is_still_closed_for`

## GS-1 to GS-6: the general review, and the thresholds (unit/test_standing_stops_edges.py)

- `test_gs1_every_trade_of_every_silent_engine_is_closed_on_though_no_buyer_takes_the_first`
- `test_gs4_a_latch_not_written_is_owed_though_its_condition_is_over`
- `test_gs6_a_second_episode_of_the_day_is_paged_again`
- `test_guard_gs6_a_file_removed_while_its_condition_holds_is_back_and_not_paged_again`
- `test_gs6_an_unexpected_error_in_the_exit_hook_is_logged_with_its_class_and_the_exit_goes_out`
- `test_gs6_a_check_that_still_fails_is_not_paged_as_over_while_the_view_is_gone`
- `test_a_latch_the_hook_cannot_write_disarms_at_once_as_an_unreadable_latch`
- `test_a_stop_move_starts_no_five_minutes_and_is_no_blind_exit`
- `test_a_blind_exit_posted_again_after_the_owner_cleared_the_latch_trips_nothing`
- `test_a_first_stop_is_late_at_sixty_seconds_and_not_at_fifty_nine`
- `test_a_first_stop_is_not_judged_on_a_view_that_was_not_read`
- `test_a_trade_the_manager_gave_up_is_not_judged_late_too`
- `test_a_stop_the_broker_took_sixty_seconds_after_the_fill_is_in_time`
- `test_a_late_trades_next_try_is_due_a_minute_after_the_last`
- `test_an_engine_is_silent_at_six_hundred_seconds_and_not_at_five_ninety_nine`
- `test_an_exit_is_not_flat_at_three_hundred_seconds_and_not_at_two_ninety_nine`
- `test_a_position_is_held_past_the_close_from_the_very_second_of_the_close`
- `test_the_wait_for_a_first_heartbeat_is_paged_at_a_hundred_and_twenty_seconds_and_not_before`
- `test_gs4_a_blind_exits_latch_the_hook_could_not_write_refuses_every_arming_until_it_stands`

In unit/test_standing_stops_removed.py:

- `test_gs6_a_file_removed_while_its_condition_holds_is_not_paged_as_over_at_polls_that_cannot_judge_it`
- `test_gs6_a_bare_trade_is_not_taken_as_over_at_a_poll_that_was_not_read`

## SX-1 to SX-4, SZ-1: what a restart, a flatten and an unread view must not lose (unit/test_standing_stops_restart.py)

- `test_sx1_a_latch_that_could_not_be_written_is_written_by_a_later_start_and_no_arming_is_taken`
- `test_guard_sx1_a_latch_that_stood_and_that_the_owner_cleared_does_not_come_back_at_a_start`
- `test_sx1_every_trade_that_meets_the_condition_is_marked`
- `test_sx1_a_latch_cleared_while_its_condition_held_and_not_written_again_is_remembered_too`
- `test_sx1_the_count_of_polls_with_no_stop_is_remembered_too`
- `test_sz1_a_mark_whose_one_save_failed_is_saved_later_and_the_latch_is_not_forgotten`
- `test_sz1_it_is_tried_at_every_poll_until_it_is_written_and_not_after`
- `test_sz1_that_a_latch_stood_is_saved_later_too`
- `test_sz1_a_third_refusal_whose_save_failed_is_saved_later_too`
- `test_sz1_a_mark_that_cannot_be_saved_holds_back_neither_a_sell_nor_a_close`
- `test_sx2_a_give_up_inside_an_engines_flatten_latches_at_once_and_no_entry_goes_between`
- `test_sx3_an_exit_not_flat_in_time_refuses_entries_though_no_poll_reads_the_account`
- `test_sx3_a_trade_held_past_its_close_refuses_entries_though_no_poll_reads_the_account`
- `test_sx3_a_time_that_cannot_be_read_refuses_entries_and_raises_nothing`
- `test_sx4_an_exit_before_the_fill_is_booked_is_measured_against_what_the_entry_was_sent_for`

### DB-0, DB-1 (a lease store that does not answer never holds a poll; our own old session is not another writer)

unit/test_db_lease_limit.py. No test there can hang: what may block runs in a helper thread with a time limit.

- `test_db0_a_call_on_an_open_connection_to_a_frozen_server_comes_back_inside_the_limit`
- `test_db0_the_limit_covers_a_connect_that_hangs_too`
- `test_db0_a_call_given_up_closes_its_connection_and_the_next_one_makes_a_new_one`
- `test_db0_an_answer_that_comes_after_the_call_was_given_up_is_not_used_and_its_connection_is_closed`
- `test_db0_a_call_right_after_one_given_up_is_made_not_refused`
- `test_db0_the_store_s_own_error_reaches_the_caller_as_it_is`
- `test_db0_the_shipped_limit_is_two_seconds`
- `test_db0_after_one_failure_in_a_turn_the_store_is_not_asked_again_until_the_next_turn`
- `test_db0_the_limit_is_for_the_whole_turn_not_for_each_call`
- `test_db0_a_turn_inside_a_turn_does_not_start_the_limit_again`
- `test_db0_an_hour_of_polls_against_a_frozen_server_leaves_one_thread_and_no_connection` (1800 polls; an open connection, and a connect that hangs)
- `test_db0_a_connect_that_timed_out_leaves_no_socket_for_the_garbage_collector`
- `test_db0_every_poll_of_a_frozen_store_ends_inside_the_limit_and_asks_the_store_once`
- `test_db0_with_the_store_frozen_a_missing_stop_is_put_back`
- `test_db0_with_the_store_frozen_kill_3_sells`
- `test_db0_with_the_store_frozen_the_day_s_own_ends_still_sell` (session end, expiry)
- `test_db0_with_the_store_frozen_an_intent_is_answered_and_an_entry_is_refused`
- `test_db0_the_gateway_is_built_on_a_store_with_the_limit`
- `test_db1_a_lock_our_own_old_session_still_holds_is_a_store_that_cannot_be_reached_not_a_refusal`
- `test_db1_it_adds_nothing_to_the_local_window`
- `test_db1_any_other_row_is_a_refusal_at_once`
- `test_db1_a_row_that_cannot_be_read_is_a_store_that_failed_and_adds_nothing_to_the_local_window`
- `test_db1_a_process_that_never_held_the_lease_is_refused_by_a_row_in_its_own_name`
- `test_db1_the_store_itself_still_answers_none_for_another_holder`
- `test_db1_every_connection_asks_the_server_to_end_it_soon_after_its_link_dies`
- `test_db0_a_grant_that_came_late_is_still_there_after_the_row_was_read`
- `test_db0_a_row_read_that_came_late_is_never_a_renewal`
- `test_db0_how_late_an_answer_is_is_told_anew_for_every_renewal`
- `test_db0_a_call_left_early_is_waited_for_until_it_has_had_a_turn_s_limit_and_no_longer_than_it_takes`
- `test_db0_waiting_for_the_last_call_never_takes_more_than_the_turn_has_left`
- `test_db0_a_call_that_has_had_its_turn_holds_the_next_one_up_for_a_moment_only`
- `test_db0_a_late_word_of_our_own_old_session_is_the_answer_of_the_next_renewal`
- `test_db0_a_refusal_is_a_refusal_however_old`
- `test_db2_an_outage_counts_from_the_start_of_the_last_call_answered`
- `test_db0_a_lock_held_by_an_old_session_is_an_answer_and_the_row_is_still_read_in_that_turn`
- `test_db0_an_error_of_any_kind_ends_the_asking_for_that_turn`
- `test_db0_a_call_waits_only_for_what_the_turn_has_left`
- `test_db0_a_connect_that_ends_after_it_was_given_up_is_closed_and_asked_nothing`
- `test_db0_a_connect_and_its_setup_that_take_longer_than_the_limit_still_end_in_a_renewal`
- `test_db0_a_name_lookup_longer_than_the_limit_still_ends_in_a_renewal`
- `test_db0_a_renewal_on_a_good_connection_is_one_statement`
- `test_db0_the_window_of_a_renewal_picked_up_later_runs_from_the_start_of_its_call`
- `test_db2_a_row_that_cannot_be_read_between_two_renewals_begins_the_outage_and_another_writer_ends_it`
- `test_db0_a_renewal_picked_up_after_its_own_window_grants_nothing`
- `test_db0_a_renewal_that_began_before_another_writer_was_seen_is_not_used`
- `test_db0_a_row_read_that_comes_late_is_never_the_answer_to_a_later_check`
- `test_db0_a_refusal_that_comes_late_is_a_refusal_and_not_an_outage`
- `test_db0_a_late_error_is_not_the_answer_of_the_next_call`
- `test_db0_the_shipped_limit_of_a_call_is_ten_seconds`
- `test_db0_with_a_slow_healthy_store_the_lease_is_held_nothing_latches_and_nothing_is_sent`
- `test_db0_a_thread_that_could_not_be_started_is_a_failed_call_and_is_tried_again`
- `test_db0_a_poll_asks_a_store_that_fails_at_once_only_once`
- `test_db1_a_gateway_that_got_the_lock_and_not_the_row_lets_the_lock_go_at_once`

outage/test_lease_outage.py, against a real Postgres that the tests pause, stop and start again (needs Docker;
`QD_TEST_POSTGRES=1 pytest -m postgres`; skipped otherwise, in CI too):

- `test_db0_a_paused_server_holds_a_renewal_no_longer_than_the_limit_and_the_lease_goes_on_after`
- `test_db0_a_stopped_server_fails_at_once_and_a_started_one_renews`
- `test_db0_half_a_minute_of_polls_against_a_paused_server_piles_nothing_up` (threads and open files here, sessions there)
- `test_db0_with_a_real_server_gone_a_poll_ends_and_kill_3_sells` (paused, stopped)
- `test_db1_a_lock_held_by_our_own_old_session_does_not_end_the_lease`
- `test_db1_another_gateway_is_still_refused_at_once`
- `test_db1_the_server_was_asked_to_end_a_session_whose_link_dies`
- `test_db1_a_new_gateway_that_asks_first_after_the_old_ones_session_dropped_does_not_keep_the_lock`

outage/test_slow_store_outage.py, against a real Postgres made slow in this process (as above):

- `test_db0_a_far_server_that_drops_the_session_once_is_renewed_again`
- `test_db0_a_name_lookup_of_more_than_the_limit_is_renewed`
- `test_db0_a_server_that_takes_most_of_the_limit_for_a_statement_keeps_the_lease_and_nothing_is_sent`

### DB-2 to DB-6 (a lease store lost for 45 s: the trades are closed in time to undo it, and the gateway stays off)

unit/test_database_lost.py, on a clock of its own, with production's waits and a broker whose every call takes time.

- `test_db2_a_trade_is_closed_from_45_s_after_the_last_good_renewal_began`
- `test_db2_a_good_renewal_before_the_stops_cancel_closes_nothing`
- `test_db2_a_good_renewal_after_the_start_with_the_stop_not_touched_yet_closes_nothing`
- `test_db2_two_failed_renewals_are_not_enough_however_long_ago_the_last_good_one`
- `test_db2_a_renewal_that_another_holder_took_starts_no_close`
- `test_db2_the_database_back_a_second_either_side_of_the_start` (44 and 46 s)
- `test_db2_a_database_up_and_down_every_few_seconds_closes_nothing_and_latches_nothing`
- `test_db3_an_unsold_trade_is_back_under_its_stop_with_20_s_to_spare` (broker calls of 0.2, 2, 5 and 10 s; one and two lots)
- `test_db3_a_broker_that_turns_slow_during_the_close_ends_with_the_stop_or_with_a_page` (2, 5 and 10 s a call, from 46 to 70 s)
- `test_db3_a_sell_that_fills_while_it_is_taken_back_closes_the_trade_and_no_stop_is_sent`
- `test_db3_a_part_fill_leaves_the_rest_under_a_stop_of_its_size`
- `test_db3_a_sell_whose_cancel_is_never_confirmed_has_no_stop_beside_it_and_is_paged`
- `test_db3_a_stop_whose_cancel_lands_late_is_put_back_and_nothing_is_sold`
- `test_db3_kill_3_and_the_engines_exit_in_the_same_seconds_obey_the_cut_off` (asked from 44 to 115 s)
- `test_db3_kill_3_sells_during_the_outage_before_the_cut_off`
- `test_db3_the_database_back_a_second_either_side_of_the_cut_off` (69 and 71 s)
- `test_db3_after_the_database_is_back_kill_3_sells_again`
- `test_db3_an_exit_held_by_the_cut_off_is_carried_out_once_when_the_database_is_back`
- `test_db3_an_exit_held_by_the_cut_off_outlives_the_lease_s_window_and_is_carried_out_once`
- `test_db3_an_engine_that_raises_its_stop_too_late_to_undo_it_leaves_the_old_one_resting`
- `test_db3_the_last_guard_no_sell_is_sent_past_the_cut_off_by_any_path`
- `test_db3_an_exit_held_by_the_cut_off_waits_for_a_price_and_ends_with_its_trade`
- `test_db3_kill_3_set_between_the_cut_off_and_the_windows_end_sells_once_the_database_is_back`
- `test_db3_two_trades_leave_room_to_put_back_both`
- `test_db3_a_second_gateway_gets_the_lease_only_after_our_last_send_and_we_send_nothing_after`
- `test_db3_a_partial_exit_is_not_started_once_the_whole_trade_is_being_closed`
- `test_db3_a_partial_exit_is_held_from_the_moment_the_whole_trade_is_being_closed` (44 and 46 s, two and three misses)
- `test_db4_without_a_fresh_quote_the_stop_is_left_alone`
- `test_db4_a_quote_that_comes_back_before_the_cut_off_is_used`
- `test_db4_an_old_unknown_halt_never_sells_on_the_brokers_mark_without_a_quote`
- `test_db5_an_outage_of_45_s_latches_until_the_owner_clears_it_and_no_entry_is_taken`
- `test_db5_with_no_trade_open_an_armed_gateway_latches_too_and_a_shorter_outage_does_not`
- `test_db5_neither_armed_nor_holding_nothing_is_latched`
- `test_db5_a_trade_open_with_nothing_armed_is_closed_and_latched`
- `test_db5_a_latch_removed_during_the_outage_is_back_at_the_next_poll`
- `test_db5_a_restart_in_the_middle_keeps_the_latch_and_sends_nothing`
- `test_db5_a_full_disk_at_the_same_time_leaves_a_stop_and_no_arming`
- `test_db5_a_disk_that_fills_during_the_close_never_leaves_the_trade_without_its_stop`
- `test_db6_the_close_carries_its_own_reason_and_no_other_page_speaks_for_it`
- `test_db6_an_unsold_trade_is_paged_once_and_never_as_a_failed_flatten`
- `test_db3_a_rate_limited_broker_in_the_same_minute_never_leaves_the_trade_bare_in_silence`
- `test_db3_a_broker_that_cannot_be_reached_after_the_sell_went_out_is_paged`
- `test_db3_a_healthy_database_changes_nothing_for_a_slow_broker`
- `test_db3_three_missed_renewals_put_a_slow_brokers_cut_off_in_force_before_45_s`
- `test_db5_a_process_without_a_lease_tries_no_close_at_all`
- `test_db3_an_exit_held_for_another_reason_is_not_told_as_held_by_the_cut_off`
- `test_db3_an_entry_taken_for_absent_that_the_broker_has_is_cancelled_at_the_next_poll`
- `test_db3_no_cancel_of_an_entry_reaches_the_broker_after_the_window`
- `test_db3_a_stop_the_broker_refuses_is_paged_at_once_and_not_at_the_windows_end`
- `test_db5_a_sale_that_ends_a_poll_after_the_database_is_back_is_paged_as_sold`
- `test_db3_a_part_has_sixteen_calls_and_18_s_to_undo`
- `test_db3_a_stop_that_goes_missing_after_the_cut_off_uses_up_no_try`
- `test_db3_a_raised_stop_the_broker_refuses_after_the_cut_off_goes_back_to_its_old_price_in_the_same_poll`
- `test_db3_a_part_whose_stops_cancel_took_too_long_is_not_sold`
- `test_db5_a_process_started_in_the_outage_counts_it_from_its_own_start`
- `test_db5_a_process_started_in_a_short_outage_or_with_nothing_to_arm_latches_nothing`
- `test_db5_a_process_refused_by_another_holder_counts_from_its_last_answer`
- `test_db3_a_stop_the_broker_refuses_after_the_cut_off_is_tried_every_poll_and_never_given_up`
- `test_db3_a_stop_given_up_during_the_outage_is_tried_again_from_the_cut_off_on`
- `test_db3_a_partial_exit_goes_only_with_time_for_the_whole_stop_to_come_back`
- `test_db3_a_partial_exit_with_no_time_for_its_resize_leaves_the_full_stop_untouched`
- `test_db3_an_entry_that_still_works_is_cancelled_before_the_window_ends_however_slow_the_broker`
- `test_db3_an_entry_that_fills_while_it_is_cancelled_past_the_cut_off_gets_its_stop_at_once`
- `test_db3_a_fault_while_an_entry_is_ended_never_stops_the_poll`
- `test_db3_an_entrys_cancel_that_was_not_taken_is_asked_again_at_every_poll_of_the_window`
- `test_db3_one_missed_renewal_beside_one_slow_broker_call_holds_no_exit`
- `test_db3_one_missed_renewal_beside_one_slow_broker_call_takes_no_sell_back`
- `test_db3_polls_that_a_slow_broker_makes_long_do_not_put_the_cut_off_off`
- `test_db3_an_exit_that_joined_the_rules_sell_and_was_taken_back_with_it_is_held_like_any_other`
- `test_db3_an_exit_whose_run_ends_with_the_rules_sell_taken_back_says_so`
- `test_db5_a_trade_the_rule_sold_is_paged_as_sold_and_only_that_one`
- `test_db5_a_sale_read_only_after_the_database_is_back_is_paged_as_sold`
- `test_db5_a_trade_put_back_and_sold_by_another_later_is_not_paged_as_sold_by_the_rule`
- `test_db5_with_no_trade_open_the_page_says_so`
- `test_db5_a_latch_that_could_not_be_written_is_paged_as_such`
- `test_db5_a_second_outage_on_the_same_day_is_paged_again`
- `test_db2_the_shipped_start_is_45_s_and_three_missed_renewals`
- `test_db3_the_slowest_call_counts_for_two_minutes_and_with_none_the_longest_one_can_take`
- `test_db3_the_time_a_broker_takes_for_an_order_is_measured_too`
- `test_db3_an_exit_starts_only_with_time_for_the_five_calls_up_to_its_sell`
- `test_db2_missed_renewals_before_a_good_one_are_not_counted_after_it`
- `test_db3_a_stop_for_fewer_lots_than_held_is_not_told_as_kept`
- `test_db3_a_stop_that_cannot_be_read_until_the_window_ends_is_paged`
- `test_db3_a_page_goes_out_without_its_trades_number_when_that_cannot_be_saved`
- `test_db5_a_fault_in_the_rule_itself_is_paged_and_the_poll_goes_on`

unit/test_database_lost_reopened.py, the trade once the database is back and its stop rests again:

- `test_db6_a_trade_put_back_under_its_stop_is_open_again_and_its_stop_can_be_raised`
- `test_db6_a_trade_open_again_that_loses_its_stop_trips_unprotected`
- `test_db6_a_stop_that_fills_after_the_trade_is_open_again_is_no_sale_of_this_rule`
- `test_db6_a_trade_is_not_open_again_while_its_sell_may_still_work`
- `test_db6_a_trade_that_a_kill_closes_is_left_to_the_kill`
- `test_db6_a_sell_whose_end_only_the_list_told_is_read_by_its_id_first`
- `test_db6_a_trade_whose_sell_sold_one_of_two_without_a_price_is_open_under_a_stop_for_the_other`
- `test_db6_a_trade_all_sold_without_a_price_is_closed_and_paged_and_its_price_is_booked_when_it_comes`
- `test_db6_a_stop_that_sold_one_of_two_without_a_price_leaves_its_trade_open_under_the_rest_of_it`
- `test_db6_any_doubt_leaves_the_trade_as_it_is`

unit/test_filled_answer.py, the broker's answer to a sell already says what it filled (DB-7):

- `test_db7_no_stop_goes_out_after_a_sell_whose_answer_says_it_filled`
- `test_db7_what_a_sell_filled_in_part_by_its_answer_leaves_is_under_a_stop_or_sold`
- `test_db7_a_sell_that_its_answer_says_ended_with_a_part_filled_leaves_the_rest_under_a_stop`
- `test_db7_the_store_back_with_the_sale_in_the_answer_to_the_next_sell`
- `test_db7_a_sale_the_stream_told_while_no_view_can_be_read_is_booked_before_a_stop_goes_out`
- `test_db7_a_second_closer_in_the_poll_of_a_sale_finds_nothing_left_to_close`
- `test_db7_a_second_closer_after_a_sell_that_ended_in_part_asks_for_the_rest_alone`
- `test_db7_an_engines_exit_that_ended_in_part_leaves_the_rest_under_a_stop_at_the_next_poll`
- `test_db7_a_second_closer_leaves_another_trade_on_the_contract_its_lot_and_its_stop`
- `test_db7_a_second_closer_never_sells_the_lot_of_another_trade_as_its_own`
- `test_db7_an_engines_exit_posted_again_after_a_filled_answer_is_a_duplicate_and_sells_nothing`
- `test_db7_the_answer_to_an_exit_that_sold_every_lot_at_once_says_flat_and_closed`

unit/test_told_between_polls.py, what the outbox knows as sold is booked before a sell or a stop is decided (DB-8):

- `test_db8_an_intent_after_a_sale_the_stream_told_sends_nothing`
- `test_db8_an_intent_after_a_part_the_stream_told_works_on_the_rest_alone`
- `test_db8_a_closer_or_a_new_stop_of_this_service_knows_what_was_told`
- `test_db8_a_sale_the_stream_told_while_the_gateway_was_busy_is_not_sold_again`
- `test_db8_an_intent_after_a_told_sale_leaves_another_trade_its_lot_and_its_stop`
- `test_db8_a_flatten_with_no_quote_after_a_told_sale_pages_nothing`
- `test_db8_an_intent_before_the_first_poll_of_a_new_start_knows_what_was_told`
- `test_db8_an_intent_whose_booking_fails_sends_nothing_and_is_answered`
- `test_db8_shares_the_stop_of_their_own_entry_sold_are_not_sold_again`
- `test_db8_a_stop_the_exit_itself_finds_filled_is_booked_before_the_sell_is_sized`
- `test_db8_a_stop_the_exit_itself_finds_filled_in_part_leaves_the_rest_to_it`
- `test_db8_every_function_that_sends_a_sell_or_a_stop_books_first`
- `test_db8_a_sale_told_before_the_database_was_lost_is_booked_long_before_its_rule_comes`
- `test_db8_the_rule_for_a_lost_database_sells_no_lot_told_as_sold_after_the_poll_booked`

unit/test_answer_wrong_shape.py, the broker answers with JSON that is no order (LO-22):

- `test_lo22_a_sell_whose_answer_is_no_order_is_the_only_one`
- `test_lo22_a_sell_whose_answer_is_no_order_and_that_never_fills_is_followed`
- `test_lo22_a_stop_whose_answer_is_no_order_is_the_trades_stop`
- `test_lo22_an_entry_whose_answer_is_no_order_is_worked_like_any_other`
- `test_lo22_no_poll_dies_of_a_row_whose_legs_are_a_number`
- `test_lo22_a_sell_whose_lookup_is_no_order_either_is_the_only_one`
- `test_lo22_an_entry_or_a_stop_whose_lookup_is_no_order_either_leaves_the_lot_under_its_stop`
- `test_lo22_no_poll_dies_of_the_lookup_of_an_order_that_is_not_settled`
- `test_lo22_a_close_goes_on_when_the_read_of_its_stop_turns_into_no_order_after_the_cancel`
- `test_lo22_a_sell_that_finds_no_buyer_meanwhile_never_leaves_the_lot_bare_for_long`
- `test_lo22_while_the_read_of_the_resting_stop_is_no_order_the_stop_rests_and_the_lot_is_sold_once_after`
- `test_lo22_each_answer_to_a_lookup_keeps_its_own_meaning`

unit/test_order_half_told.py, an answer about one order does not say its id, its status, its lots or what filled (LO-22):

- `test_lo22_a_close_goes_on_when_an_answer_does_not_say_how_its_order_stands`
- `test_lo22_an_entry_and_a_stop_are_worked_when_an_answer_does_not_say_how_they_stand`
- `test_lo22_the_stop_rests_while_its_read_does_not_say_how_it_stands_and_the_lot_is_sold_once_after`
- `test_lo22_a_read_of_the_resting_stop_that_does_not_say_its_lots_holds_no_close_back`
- `test_lo22_a_good_answer_is_read_as_it_was`
- `test_lo22_one_order_that_does_not_say_how_it_stands_and_its_lots_is_no_order`
- `test_lo22_the_order_list_takes_such_a_row_as_it_did`

unit/test_stream_half_told.py, a message of the trade stream does not say its order's status, its lots or what filled (LO-22):

- `test_lo22_a_night_in_which_no_message_is_whole_is_the_night_of_a_silent_stream`
- `test_lo22_a_message_that_does_not_say_how_its_order_stands_is_dropped_and_leaves_the_names_of_the_fields`
- `test_lo22_a_whole_message_with_the_execution_id_of_a_dropped_one_is_taken_once`
- `test_lo22_a_whole_message_of_every_event_is_taken`
- `test_lo22_a_message_without_another_field_is_taken_as_it_was`

unit/test_ordinary_nights.py, seeded nights on which the store answers, compared with what they did before the rule:

- `test_db3_a_cancel_our_own_budget_refuses_on_an_ordinary_day_goes_on_as_before_the_rule`
- `test_db3_a_night_on_which_the_store_answers_is_the_night_before_the_rule`

unit/test_database_lost_calls.py, two to four trades behind the real call budget (`broker/budget.py`):

- `test_db3_every_trade_is_back_under_its_stop_with_the_calls_of_one_minute`
- `test_db3_parts_asked_for_in_an_outage_end_whole_under_their_stops`
- `test_db3_a_stop_stays_when_the_calls_of_its_way_back_cannot_be_held`
- `test_db3_with_the_store_there_a_close_needs_no_more_calls_than_before`
- `test_db3_the_way_back_goes_out_with_every_other_call_of_the_minute_used`
- `test_db3_a_cancel_our_own_budget_refused_is_read_once_and_the_next_trade_follows`
- `test_db3_a_fill_is_seen_although_our_own_budget_refused_the_cancel`
- `test_db3_a_cancel_the_broker_itself_refused_is_followed_as_before`
- `test_db3_past_the_cut_off_a_refused_cancel_is_asked_again_in_the_same_poll_once_calls_are_free`
- `test_db3_on_the_way_back_the_trades_without_any_stop_come_first`
- `test_db3_an_exit_that_finds_the_outage_itself_holds_the_way_back_before_the_stop_goes`
- `test_db3_a_renewal_that_grows_old_inside_an_exit_leaves_no_sell_without_its_way_back`
- `test_db3_a_second_stop_of_a_trade_counts_three_calls_more_wherever_its_way_back_is_counted`
- `test_db3_the_way_back_of_a_trade_with_a_second_stop_is_held_whole`
- `test_db3_one_trade_with_every_window_used_up_is_not_left_without_a_stop_or_a_sell`
- `test_db3_room_taken_between_the_first_check_and_the_hold_leaves_the_stop_untouched`
- `test_db3_the_number_a_close_holds_changes_only_while_the_lease_store_is_lost`
- `test_db3_a_sell_still_out_when_the_store_is_back_is_taken_back_with_the_calls_it_holds`
- `test_db3_the_store_back_a_sell_keeps_its_ordinary_time`
- `test_db3_the_way_back_of_a_sell_ends_with_its_fill`
- `test_db3_a_sell_whose_end_is_never_known_keeps_the_way_back_open_for_one_window_only`
- `test_db3_a_refused_lease_ends_the_way_back_and_nothing_is_sent`
- `test_db3_a_refused_lease_ends_a_way_back_that_was_open`
- `test_db3_a_new_outage_on_top_is_undone_by_its_own_cut_off`
- `test_db3_of_two_sells_the_last_one_ends_the_way_back`
- `test_db3_an_engines_sell_from_before_the_outage_is_undone_the_same_way`
- `test_db3_with_no_outage_no_exit_ever_opens_a_way_back`
- `test_db3_the_store_back_another_trades_exit_waits_under_its_stop_or_holds_every_call`
- `test_db3_with_every_window_used_up_from_one_call_on_the_trade_ends_flat_or_under_its_stop`

unit/test_database_lost_unread_stop.py, a cancelled stop whose end the gateway does not get to see:

- `test_db3_a_stop_that_ended_while_the_view_fails_is_seen_and_put_back`
- `test_db3_a_slow_broker_and_a_view_that_fails_leave_the_lots_bare_for_two_polls_at_most`
- `test_db3_the_last_cancel_before_the_cut_off_is_read_although_no_view_comes`
- `test_db3_a_stop_that_filled_while_the_view_fails_is_booked_and_nothing_is_sold_twice`
- `test_db3_the_rest_of_a_part_comes_back_whole_while_the_view_fails`
- `test_db3_an_exit_posted_after_the_cut_off_with_the_stops_cancel_still_out_says_it_is_held`
- `test_db3_a_stop_whose_cancel_never_reached_the_broker_is_asked_again_and_the_trade_is_sold`
- `test_db3_a_stop_that_ended_with_every_window_used_up_is_seen_with_the_trades_own_calls`
- `test_db3_a_sells_cancel_that_lands_late_with_every_window_used_up_is_seen_too`
- `test_db3_with_every_window_used_up_a_stop_that_ends_late_is_still_followed_by_the_sell`
- `test_db3_the_reads_of_a_stops_cancel_leave_the_call_of_the_new_stop`
- `test_db3_with_every_window_used_up_no_call_is_spent_before_the_stop_is_known_to_have_ended`
- `test_db3_the_store_back_between_a_stops_cancel_and_its_landing_leaves_the_lots_bare_for_two_polls_at_most`
- `test_db3_a_stop_that_ends_after_the_return_is_followed_although_no_view_comes`
- `test_db3_a_stop_cancelled_when_the_store_was_back_but_not_yet_asked_is_followed`
- `test_db3_a_stop_that_ends_after_the_return_is_followed_with_the_trades_own_calls`
- `test_db3_a_close_by_another_hand_right_after_the_return_leaves_no_lot_alone`
- `test_db3_a_stop_that_fills_after_the_return_is_booked_although_no_view_comes`
- `test_db3_a_restart_right_after_the_return_puts_the_stop_back_with_the_first_view`
- `test_db3_the_follow_up_moves_no_stop_on_an_old_view`
- `test_db3_a_trade_left_bare_for_60_s_after_the_return_is_paged_once`
- `test_db3_a_sell_whose_cancel_is_out_and_cannot_be_read_does_not_silence_the_page`
- `test_db3_the_page_counts_from_the_last_time_the_trade_became_bare`
- `test_db3_a_store_that_comes_and_goes_does_not_start_the_count_again`
- `test_db3_a_restart_between_the_cancel_and_its_landing_puts_the_stop_back_once_the_lease_is_there`
- `test_db3_one_slow_call_does_not_keep_the_rule_from_selling`
- `test_db3_a_slow_call_is_forgotten_once_as_many_as_an_exit_makes_were_quick`
- `test_db3_with_two_trades_the_slowest_call_of_two_minutes_counts`
- `test_db3_with_a_second_stop_the_slowest_call_of_two_minutes_counts`
- `test_db3_for_a_part_the_slowest_call_of_two_minutes_counts`
- `test_db3_a_broker_that_turns_slow_at_any_moment_leaves_the_time_to_rest_the_stop`
- `test_db3_the_cut_off_leaves_three_calls_of_the_longest_kind_inside_the_window`
- `test_db3_a_broker_with_a_slow_call_now_and_then_never_ends_without_the_stop`
- `test_one_slow_reply_does_not_cancel_the_sale`
- `test_with_no_buyer_the_stop_is_back_before_the_window_ends`
- `test_db3_the_store_lost_half_an_hour_before_the_forced_close_leaves_nothing_open_at_the_bell`
- `test_db3_the_store_lost_before_the_forced_close_with_a_broker_slow_all_the_time_stays_open_and_is_paged`
- `test_db3_a_read_the_adapter_did_not_make_says_nothing_of_the_broker`
- `test_db3_a_list_refused_after_a_slow_first_page_counts_as_a_slow_call`
- `test_db3_two_trades_after_a_slow_reply_keep_their_stops_when_the_broker_turns_slow`
- `test_db3_a_stop_is_told_as_kept_only_while_it_rests`
- `test_db3_a_trade_without_a_stop_is_paged_as_early_after_a_slow_reply_as_without_one`
- `test_db3_a_kept_stop_that_another_close_takes_is_told_as_kept_only_once_it_rests_again`
- `test_db3_with_the_sessions_end_in_the_outage_a_stop_is_told_as_kept_only_while_it_rests`
- `test_db3_with_two_trades_a_stop_is_told_as_kept_only_while_it_rests`
- `test_db3_in_a_second_outage_a_stop_is_told_as_kept_only_while_it_rests`
- `test_db3_a_stop_whose_cancel_the_broker_refuses_is_still_kept`
- `test_db3_the_quick_calls_of_an_exit_count`
- `test_db3_for_a_part_the_cut_off_itself_is_the_careful_one`
- `test_db3_the_cut_off_is_in_force_from_the_start_on`
- `test_db3_at_the_cut_off_itself_it_is_late`
- `test_db3_the_wait_before_a_look_counts`
- `test_db3_with_no_call_measured_the_longest_read_counts`
- `test_db3_an_entry_that_holds_nothing_yet_is_no_second_trade`
- `test_a_broker_that_is_slow_all_the_time_never_costs_the_stop`

unit/test_database_lost_lines.py, single conditions of the rule for a lost store:

- `test_db3_a_followed_stop_that_the_broker_does_not_find_gets_no_second_one_beside_it`
- `test_db3_an_order_list_that_answers_again_ends_the_outage_and_the_next_failure_waits_2_s`
- `test_db3_with_the_polls_time_over_and_no_free_call_the_held_read_is_still_made`
- `test_db3_a_sells_cancel_that_lands_after_12_s_is_seen_with_the_trades_own_calls`
- `test_db3_the_reads_of_a_parts_sell_leave_the_calls_that_make_its_stop_whole`
- `test_db3_the_held_reads_of_one_order_come_after_2_4_8_and_16_s`
- `test_db3_a_store_that_refuses_inside_a_slow_poll_ends_the_rule_without_an_order_or_a_page`
- `test_db3_a_trade_given_up_whose_stop_rests_after_all_is_not_sold`
- `test_db3_an_outage_between_two_polls_leaves_a_sell_its_way_back`
- `test_db3_a_refused_lease_ends_the_follow_up`
- `test_db3_the_follow_up_ends_after_one_window`

unit/test_read_backoff.py, how long the adapter waits after a read that failed:

- `test_db3_an_order_is_read_by_its_id_while_the_order_list_fails`
- `test_db3_the_order_list_is_read_while_a_read_by_id_waits`
- `test_d5_a_read_by_id_that_failed_once_is_no_outage_of_a_broker_that_answers`
- `test_d5_an_order_list_that_fails_is_an_outage_although_orders_are_read_by_id`
- `test_d5_a_read_by_id_that_failed_long_ago_waits_2_s_again_and_not_the_doubled_time`
- `test_d5_one_position_waits_with_the_list_of_positions`
- `test_d5_a_list_that_answers_does_not_shorten_a_wait_that_runs`

unit/test_joined_four_trades.py, four trades while the lease store is lost and the broker, or our call budget, gives nothing:

- `test_joined_four_trades_in_an_outage_are_each_flat_or_under_their_stops_and_none_is_bare_for_four_seconds`
- `test_joined_a_dark_broker_takes_one_lookups_time_out_a_poll_and_four_trades_come_back_under_their_stops`
- `test_joined_four_trades_in_an_outage_with_every_window_used_up_end_under_their_stops`

unit/test_joined_held_lots.py, lots the broker says are held while the lease store is lost:

- `test_joined_a_missing_stop_that_an_outage_did_not_count_is_not_taken_back_from_the_tries`

unit/test_joined_hidden_stop.py, a live stop that neither the lists nor its own lookup show:

- `test_joined_a_live_stop_that_no_read_shows_gets_no_second_one_while_the_position_says_its_lot_is_held_back`
- `test_joined_a_strict_broker_never_sells_the_lot_of_a_hidden_stop_twice`
- `test_joined_a_second_stop_refused_for_lots_held_back_does_not_close`
- `test_joined_a_second_stop_refused_for_lots_held_back_does_not_disarm`
- `test_joined_limit_a_lax_broker_that_hides_a_stop_and_calls_its_lot_free_sells_it_twice`

unit/test_joined_outage_restart.py, the process ends in an outage just after a stop was taken away:

- `test_joined_a_trade_left_bare_by_a_restart_in_an_outage_is_told_after_60_s`
- `test_joined_a_stop_for_one_of_two_lots_after_a_restart_in_an_outage_is_told_after_60_s`

unit/test_database_lost_age.py, when nobody has asked the store for a while:

- `test_db2_an_entry_is_refused_from_45_s_after_the_last_good_renewal_whatever_the_row_says`
- `test_db2_no_entry_goes_out_late_beside_a_store_that_can_be_read`
- `test_db3_no_stop_goes_after_the_cut_off_when_the_renewal_was_not_asked_for_a_while`
- `test_db3_the_renewal_asked_right_then_fails_at_once_in_a_turn_that_has_used_its_time`
- `test_db3_a_renewal_granted_right_then_lets_the_exit_go_on`
- `test_db3_a_renewal_refused_right_then_takes_no_stop_away`
- `test_db3_an_ordinary_day_asks_for_no_renewal_more`

unit/test_database_lost_given_up.py, a trade given up before the outage:

- `test_db3_a_trade_given_up_before_the_outage_gets_a_stop_from_the_cut_off_on`
- `test_db3_a_trade_given_up_whose_stop_stays_refused_is_paged_without_one`
- `test_db3_a_trade_given_up_gets_no_stop_beside_a_sell_whose_cancel_is_not_confirmed`
- `test_db3_once_the_store_is_back_the_close_of_a_trade_given_up_goes_on`
- `test_db3_a_trade_given_up_during_the_outage_keeps_the_stop_it_got`
- `test_db3_a_trade_given_up_comes_last_on_the_way_back`
- `test_db3_a_stop_that_stays_refused_takes_no_call_of_the_other_trades`
- `test_db3_a_trade_given_up_tries_its_stop_only_with_the_calls_for_it_held`

unit/test_database_lost_delivery.py, a delivery beside the trades, and an error in one trade:

- `test_db2_a_delivery_is_not_closed_and_keeps_no_other_trade_from_its_close`
- `test_db5_a_delivery_alone_is_not_closed_and_the_latch_is_tripped`
- `test_db2_no_kill_file_is_read_for_a_delivery`
- `test_db3_an_owners_request_to_sell_a_delivery_waits_out_the_outage`
- `test_db3_two_requests_that_waited_out_the_outage_sell_once_each_also_over_a_restart`
- `test_db2_an_error_in_one_trade_ends_neither_the_loop_nor_what_follows_it`
- `test_db3_an_exit_held_in_the_outage_is_carried_out_beside_one_that_fails`
- `test_db3_an_exit_that_joined_the_rules_sell_is_remembered_beside_a_trade_that_fails`
- `test_db3_a_trade_whose_sells_cannot_be_told_keeps_no_other_from_its_stop_and_its_page`
- `test_db3_an_entry_that_cannot_be_ended_keeps_no_other_from_its_cancel`

outage/test_database_lost_outage.py, in real time against a real Postgres, about two minutes each (as above):

- `test_db3_a_real_outage_ends_with_the_stop_back_in_time_and_the_next_gateway_alone`
- `test_db1_a_gateway_that_hangs_after_a_freeze_keeps_the_next_one_out_for_as_long_as_it_lives`
- `test_db2_a_real_outage_closes_the_trade_when_the_sell_fills_and_the_lease_is_renewed_after`

outage/test_database_lost_edges.py, in real time against a real Postgres that is back at the edges, paused or stopped and
started again (as above):

- `test_db2_a_real_server_stopped_and_started_again_leaves_the_trade_alone`
- `test_db2_a_real_server_back_just_before_the_start_closes_nothing`
- `test_db2_a_real_server_back_just_after_the_start_with_the_stop_not_touched_closes_nothing`
- `test_db3_a_real_server_back_between_the_stops_cancel_and_the_sell_puts_the_stop_back`
- `test_db3_a_real_server_back_while_the_sell_works_ends_the_close_and_the_stop_goes_back`
- `test_db3_a_real_server_back_just_before_the_cut_off_ends_the_close`
- `test_db3_a_real_server_back_just_after_the_cut_off_leaves_the_stop_resting`
- `test_db3_a_real_server_back_once_the_stop_was_put_back_changes_nothing`

## QP: the owner's quiet hours (unit/test_quiet_pages.py, unit/test_quiet_pages_core.py, unit/test_quiet_pages_codes.py, unit/test_quiet_pages_flatten.py, unit/test_quiet_pages_trade_watch.py, unit/test_quiet_pages_faults.py, unit/test_quiet_pages_no_sale.py)

In the quiet hours a page makes a sound only when a trade may be open and the system cannot protect or close it;
every other page is sent without sound (docs/quiet-hours.md). The first file is the rule, the second the two channels
on core's real `Alerts` and `Pager`, down to the request on the wire, the third the list of every page code in `src`,
the fourth `FLATTEN_NOT_FLAT` (a close of the gateway's own that has not worked after five minutes), the fifth
`NO_KNOWN_STOP` (a held trade with no known stop for a minute), `CLOSE_NOT_KNOWN` and the ringing latches at a start, the
last `CANNOT_CLOSE` (no sale could have been sent for five minutes).

- `test_qp_a_setting_that_is_missing_malformed_or_names_no_time_zone_gives_no_quiet_hours`
- `test_qp_up_to_twelve_hours_in_an_area_and_city_are_quiet_hours`
- `test_qp_quiet_now_says_whether_pages_go_without_sound_now_and_never_raises`
- `test_qp_the_setting_is_read_from_its_variable_and_has_no_default`
- `test_qp_the_hours_begin_at_their_start_and_are_over_at_their_end_across_midnight`
- `test_qp_hours_inside_one_day_have_the_same_edges`
- `test_qp_the_hours_follow_the_wall_clock_through_both_daylight_saving_changes`
- `test_qp_a_time_with_no_zone_is_never_taken_for_a_quiet_one`
- `test_qp_the_ringing_codes_are_the_owner_s_list_and_the_two_of_a_job_that_cannot_tell`
- `test_qp_a_listed_code_is_marked_silent_only_when_nothing_is_held`
- `test_qp_a_trade_state_that_cannot_be_read_rings`
- `test_qp_a_code_of_the_silent_list_keeps_its_key_and_the_trades_are_not_even_asked`
- `test_qp_a_code_on_neither_list_is_taken_for_a_danger`
- `test_qp_a_clock_that_fails_never_keeps_a_page_that_became_a_danger_from_ringing`
- `test_qp_the_setting_is_read_as_it_was_written_and_never_tidied`
- `test_qp_with_no_usable_setting_no_key_is_marked`
- `test_qp_until_the_channels_carry_the_rule_no_key_is_marked`
- `test_qp_the_priority_and_the_ledger_line_of_a_silent_page_are_what_they_were`
- `test_qp_a_gateway_that_has_not_read_the_broker_yet_may_hold`
- `test_qp_a_trade_that_holds_and_an_entry_that_may_have_filled_both_count`
- `test_qp_a_position_of_nobody_s_counts`
- `test_qp_an_old_view_of_the_broker_says_nothing_about_now`
- `test_qp_the_question_waits_for_no_lock_and_asks_no_broker`
- `test_qp_a_page_sent_silently_that_becomes_danger_the_same_night_is_sent_again_to_ring_once`
- `test_qp_a_page_that_rang_by_day_is_not_repeated_by_day_and_rings_at_night`
- `test_qp_a_page_sent_silently_at_night_that_becomes_danger_in_the_morning_rings`
- `test_qp_a_code_off_the_list_is_still_paged_once_a_day_whatever_is_held`
- `test_qp_a_question_that_cannot_be_answered_never_breaks_the_page_path`
- `test_qp_a_poll_that_finds_a_position_the_system_will_not_manage_rings`
- `test_qp_a_poll_that_finds_a_trade_with_no_stop_rings`
- `test_qp_a_do_not_exercise_sweep_that_never_read_the_positions_rings`
- `test_qp_the_expiry_job_that_cannot_read_the_positions_rings`
- `test_qp_a_close_that_is_put_off_makes_no_sound`
- `test_qp_joined_an_option_an_engine_cannot_flatten_rings_five_minutes_on_though_its_price_steps_ran_out`
- `test_qp_a_listed_page_rings_whatever_numbers_follow_its_code`
- `test_qp_core_a_listed_page_rings_on_both_channels_with_a_trade_held`
- `test_qp_core_a_listed_page_makes_no_sound_on_either_channel_with_nothing_held`
- `test_qp_core_any_other_page_makes_no_sound_whatever_is_held`
- `test_qp_core_a_trade_state_that_cannot_be_read_rings`
- `test_qp_core_the_words_of_a_silent_page_still_say_urgent_on_both`
- `test_qp_core_the_lower_priorities_make_no_sound_either_and_keep_their_word`
- `test_qp_core_a_stop_for_too_few_lots_makes_a_sound_on_the_one_channel_a_warning_goes_to`
- `test_qp_core_outside_the_hours_and_with_no_usable_setting_each_request_is_core_s_own_byte_for_byte`
- `test_qp_core_with_no_usable_setting_core_s_channels_are_not_touched`
- `test_qp_core_a_silent_page_that_becomes_danger_rings_in_the_same_half_hour_and_one_resolve_ends_both`
- `test_qp_core_a_silent_page_waiting_in_the_spool_does_not_hold_back_the_one_that_rings`
- `test_qp_core_the_spooled_copy_of_a_silent_page_is_the_page_core_made`
- `test_qp_core_a_page_spooled_in_the_hours_and_sent_in_them_makes_no_sound`
- `test_qp_core_a_page_spooled_in_the_hours_and_sent_after_them_goes_as_core_sends_it`
- `test_qp_core_a_danger_spooled_in_the_hours_rings_when_it_gets_through_though_nothing_is_held_by_then`
- `test_qp_core_a_silent_page_both_channels_refuse_is_lost_once_and_stops_entries`
- `test_qp_core_a_silent_page_nobody_took_in_60_s_is_lost`
- `test_qp_core_a_silent_page_and_the_same_page_ringing_are_two_pages_each_lost_once`
- `test_qp_core_a_channel_that_refuses_our_key_is_held_after_a_silent_page_too`
- `test_qp_core_a_silent_page_that_gets_no_answer_is_tried_later_and_never_sent_a_second_time_with_sound`
- `test_qp_core_an_error_once_the_request_is_with_the_client_never_leads_to_a_second_page_with_sound`
- `test_qp_core_a_lost_silent_page_leaves_the_ledger_lines_a_lost_ringing_one_leaves`
- `test_qp_core_a_restarted_gateway_ends_both_pages_with_one_word`
- `test_qp_core_the_silent_request_to_pushover_is_core_s_own_but_for_its_priority`
- `test_qp_core_the_notice_that_a_channel_did_not_take_a_page_makes_no_sound`
- `test_qp_core_a_key_that_is_not_one_of_ours_rings`
- `test_qp_core_a_code_on_neither_list_rings_with_a_trade_held`
- `test_qp_core_a_clock_that_fails_rings_and_the_page_goes_out_once`
- `test_qp_core_a_page_is_queued_at_once_while_both_channels_hang`
- `test_qp_core_the_host_finds_every_silent_page_off_the_list_and_every_one_that_rang`
- `test_qp_core_a_job_never_knows_that_nothing_is_held_so_its_listed_pages_ring`
- `test_qp_core_the_service_and_the_jobs_are_built_with_the_rule_and_the_gateway_s_own_answer`
- `test_qp_core_the_start_goes_on_as_usual_without_a_usable_setting`
- `test_qp_core_a_core_the_rule_does_not_fit_starts_as_usual_and_rings`
- `test_qp_core_what_core_calls_quiet_is_pinned`
- `test_qp_the_source_is_read_everywhere_but_in_mutmut_s_own_copy` (the tests that read the source skip there only)
- `test_qp_every_page_code_is_on_the_ringing_list_or_is_written_down_as_silent`
- `test_qp_a_code_is_no_longer_coming_once_its_source_is_here`
- `test_qp_every_ringing_code_is_one_this_tree_raises`
- `test_qp_no_code_is_on_both_lists_and_every_silent_one_says_why_in_a_word`
- `test_qp_only_what_is_on_the_silent_list_is_silent`
- `test_qp_the_silent_list_and_the_places_hold_nothing_that_is_gone`
- `test_qp_a_new_code_is_found_however_it_is_raised`
- `test_qp_a_kill_3_that_cannot_close_a_trade_is_paged_once_after_five_minutes`
- `test_qp_an_option_whose_price_steps_ran_out_is_paged_though_it_has_no_page_of_its_own`
- `test_qp_the_session_end_and_the_expiry_flatten_count_from_when_they_are_due`
- `test_qp_a_poll_that_takes_long_is_judged_by_the_time_its_rules_were_asked`
- `test_qp_the_page_goes_out_at_300_seconds_and_not_before`
- `test_qp_a_close_is_due_at_its_very_second`
- `test_qp_an_option_that_does_not_expire_today_counts_from_the_session_end_only`
- `test_qp_a_kill_below_3_closes_nothing_and_does_not_count`
- `test_qp_each_engine_s_own_kill_file_counts_for_its_own_trades`
- `test_qp_a_fault_where_the_count_begins_is_logged`
- `test_qp_each_trade_has_its_own_page`
- `test_qp_a_close_that_fills_in_time_is_not_paged`
- `test_qp_an_entry_with_nothing_filled_is_not_a_trade_that_cannot_be_closed`
- `test_qp_a_close_an_engine_asked_for_is_not_the_gateway_s_own`
- `test_qp_a_kill_3_does_not_count_for_a_trade_it_does_not_close`
- `test_qp_a_kill_that_is_lowered_ends_the_count_and_a_new_one_starts_again`
- `test_qp_a_kill_file_that_cannot_be_read_does_not_end_the_count`
- `test_qp_a_broker_that_does_not_answer_does_not_stop_the_count`
- `test_qp_the_start_is_kept_over_a_restart_and_each_process_pages_it`
- `test_qp_a_restart_after_the_close_worked_pages_nothing`
- `test_qp_a_second_close_of_the_same_trade_that_does_not_work_is_paged_too`
- `test_qp_a_close_that_is_not_known_does_not_end_the_count`
- `test_qp_the_start_is_on_disk_at_the_poll_that_began_it_whatever_the_close_writes`
- `test_qp_a_start_that_cannot_be_saved_counts_from_the_restart_and_the_page_still_goes_out`
- `test_qp_a_trade_number_that_cannot_be_saved_does_not_hold_the_page_back`
- `test_qp_a_page_that_did_not_go_out_is_tried_again_at_the_next_poll_and_a_note_that_fails_is_not`
- `test_qp_a_kept_start_that_cannot_be_used_counts_from_now`
- `test_qp_a_fault_in_the_count_never_stops_the_close`
- `test_qp_the_orders_are_the_same_with_the_page_and_without_it`
- `test_qp_it_rings_in_the_quiet_hours`
- `test_qp_every_close_the_gateway_begins_itself_is_one_that_is_counted`
- `test_qp_a_trade_file_from_before_has_no_start`
- `test_qp_a_trade_with_no_known_stop_rings_after_a_minute_and_once`
- `test_qp_lots_with_neither_a_stop_nor_a_sell_ring_though_the_others_have_one`
- `test_qp_two_stops_that_hold_every_lot_between_them_are_silent`
- `test_qp_what_a_trade_holds_and_what_covers_it`
- `test_qp_a_sell_covers_its_lots_until_a_minute_after_its_time_limit`
- `test_qp_a_sell_from_before_a_restart_has_the_age_it_has`
- `test_qp_the_minute_runs_from_the_last_look_that_knew_every_lot_covered`
- `test_qp_a_page_that_hangs_holds_back_no_stop_and_no_sell_of_its_poll`
- `test_qp_the_end_of_a_page_that_hangs_holds_back_no_sell_of_its_poll`
- `test_qp_core_a_pager_whose_sends_hang_does_not_hold_the_poll`
- `test_qp_an_entry_nobody_can_say_anything_of_for_a_minute_rings_once`
- `test_qp_two_entries_of_one_engine_each_have_their_page`
- `test_qp_an_entry_that_works_or_rests_is_silent_while_anything_says_so`
- `test_qp_an_entry_found_by_our_own_id_in_the_dark_has_its_minute_from_then`
- `test_qp_an_entry_whose_send_was_lost_rings_until_it_is_known_absent`
- `test_qp_an_entry_that_is_known_to_be_nothing_is_silent`
- `test_qp_a_part_of_an_entry_that_only_the_list_of_orders_shows_filled_counts_as_held`
- `test_qp_an_entry_seen_again_ends_the_page_and_the_next_dark_minute_rings_again`
- `test_qp_an_entry_found_filled_after_its_page_is_not_paged_again_before_a_stop_was_known`
- `test_qp_after_a_restart_with_the_order_list_unread_each_lot_is_judged_by_its_own_order`
- `test_qp_a_lookup_later_than_the_list_of_orders_is_believed`
- `test_qp_a_stop_the_list_of_orders_shows_changed_is_what_the_list_says`
- `test_qp_a_sell_the_list_of_orders_shows_changed_is_what_the_list_says`
- `test_qp_a_stop_the_list_shows_half_filled_covers_the_other_half`
- `test_qp_a_lookup_later_than_a_changed_row_of_the_list_is_believed`
- `test_qp_an_exit_whose_cancel_does_not_land_is_silent_while_the_reads_are_good`
- `test_qp_a_sell_grows_old_though_the_wall_clock_goes_back`
- `test_qp_a_stop_seen_gone_before_the_broker_went_dark_is_not_known`
- `test_qp_the_list_of_orders_goes_on_showing_what_the_positions_read_hides`
- `test_qp_a_stop_the_broker_ended_in_the_dark_counts_until_the_first_good_read`
- `test_qp_a_dark_broker_rings_at_the_day_s_two_times_that_need_it`
- `test_qp_sixty_seconds_on_the_monotonic_clock_and_not_before`
- `test_qp_a_clock_that_cannot_be_is_not_too_soon`
- `test_qp_it_must_be_a_minute_in_a_row`
- `test_qp_once_until_a_stop_was_known_again`
- `test_qp_a_sell_alone_does_not_make_it_ring_again`
- `test_qp_a_trade_that_is_flat_ends_the_page`
- `test_qp_a_poll_that_raises_every_time_does_not_hide_it`
- `test_qp_neither_a_latch_nor_a_note_nor_a_file_keeps_it_silent`
- `test_qp_a_trade_number_that_cannot_be_saved_does_not_hold_it_back`
- `test_qp_each_bare_trade_has_its_own_page_and_a_fault_in_one_does_not_stop_the_other`
- `test_qp_the_broker_lost_while_the_stop_rests_is_silent`
- `test_qp_a_stop_whose_cancel_does_not_land_is_known_by_each_read_that_shows_it_and_by_nothing_else`
- `test_qp_a_stop_that_the_broker_is_taking_off_is_no_stop`
- `test_qp_a_restart_that_reads_the_stop_is_silent`
- `test_qp_a_stop_that_filled_as_the_stream_told_is_silent_though_no_read_comes_back`
- `test_qp_a_fill_that_only_the_stream_told_counts_as_held`
- `test_qp_a_normal_exit_is_silent`
- `test_qp_a_stop_raise_is_silent`
- `test_qp_a_flatten_between_its_price_steps_is_silent`
- `test_qp_an_entry_that_fills_in_parts_is_silent`
- `test_qp_a_part_exit_is_silent`
- `test_qp_a_stop_that_stays_too_small_for_a_minute_rings`
- `test_qp_nothing_held_is_silent`
- `test_qp_a_close_nobody_knows_rings_after_five_minutes_and_once`
- `test_qp_the_five_minutes_are_this_process_s_own_on_the_monotonic_clock`
- `test_qp_a_close_that_becomes_known_ends_the_page_and_the_count`
- `test_qp_the_five_minutes_without_a_close_are_in_a_row`
- `test_qp_a_day_without_a_session_is_known`
- `test_qp_a_close_nobody_knows_is_silent_with_nothing_held`
- `test_qp_a_ringing_latch_that_stands_at_a_start_is_paged_once_by_each_process`
- `test_qp_a_latch_of_another_branch_is_covered_by_the_lists_alone`
- `test_qp_a_latch_at_a_start_is_paged_for_what_either_the_watch_or_the_broker_s_view_knows`
- `test_qp_a_ringing_latch_that_cannot_be_read_stands`
- `test_qp_a_latch_at_a_start_waits_for_a_trade_that_is_held_and_ends_with_the_file`
- `test_qp_a_latch_this_process_tripped_itself_is_paged_once`
- `test_qp_an_entry_that_works_beside_a_covered_trade_leaves_a_latch_at_a_start_silent`
- `test_qp_a_latch_tripped_and_paged_in_the_first_poll_is_not_paged_again`
- `test_qp_the_orders_are_the_same_with_the_watch_and_without_it`
- `test_qp_a_fault_in_the_watch_never_stops_a_poll`
- `test_qp_the_orders_are_the_same_with_the_other_two_pages_and_without_them`
- `test_qp_core_two_bare_periods_in_the_same_half_hour_both_ring`
- `test_qp_core_a_page_that_died_with_its_process_rings_from_the_next_one`
- `test_qp_core_a_page_and_its_end_leave_before_the_ledger_is_written`
- `test_qp_core_a_disk_that_hangs_holds_back_neither_the_order_nor_the_page_of_its_poll`
- `test_qp_a_trade_s_number_is_saved_after_its_page_and_a_save_that_fails_stops_nothing`
- `test_qp_no_page_of_a_close_stands_behind_the_record_of_the_deliveries`
- `test_qp_the_pages_of_every_trade_go_out_before_the_watch_writes_anything`
- `test_qp_a_log_line_that_fails_keeps_neither_a_page_nor_its_ledger_line_nor_a_loss`
- `test_qp_an_earlier_loss_is_told_while_the_ledger_hangs_and_only_once`
- `test_qp_a_page_that_did_not_go_out_is_tried_again_at_the_next_poll`
- `test_qp_a_page_that_never_goes_out_does_not_keep_the_other_trades_from_theirs`
- `test_qp_a_broken_stdout_ends_no_poll_and_kill_3_sells`
- `test_qp_a_fault_and_a_log_that_breaks_as_it_is_told_end_no_poll`
- `test_qp_core_bare_again_after_a_restart_in_the_same_half_hour_rings_again`
- `test_qp_a_process_ends_the_page_of_one_before_it_once`
- `test_qp_core_a_healthy_restart_puts_nothing_on_the_wire`
- `test_qp_core_a_close_that_does_not_work_after_a_restart_rings_in_the_same_half_hour_too`
- `test_qp_the_clock_of_a_close_writes_nothing_before_the_close`
- `test_qp_delivered_stock_without_a_calendar_rings_after_a_minute_and_once`
- `test_qp_a_second_delivery_of_the_same_stock_rings_for_the_lots_without_a_stop`
- `test_qp_two_stocks_delivered_each_have_their_page`
- `test_qp_delivered_stock_is_silent_while_no_session_is_on_and_when_its_stop_rests`
- `test_qp_delivered_stock_at_the_open_with_the_broker_dark_rings`
- `test_qp_delivered_lots_that_were_sold_and_lots_of_an_engine_do_not_count`
- `test_qp_delivered_stock_rings_again_in_the_next_session_and_is_not_said_to_be_over`
- `test_qp_core_a_gateway_that_starts_again_faster_than_a_minute_rings`
- `test_qp_the_time_is_written_when_it_turns_bare_or_covered_and_after_the_page`
- `test_qp_an_entry_that_works_writes_nothing_and_one_nothing_speaks_of_is_written_once`
- `test_qp_a_page_goes_out_before_the_file_is_written`
- `test_qp_a_kept_time_that_cannot_be_used_counts_as_none`
- `test_qp_a_kept_time_a_minute_old_rings_at_the_end_of_the_first_poll`
- `test_qp_a_kept_time_is_for_what_the_first_poll_finds_and_for_nothing_later`
- `test_qp_a_file_that_cannot_be_written_or_read_stops_nothing`
- `test_qp_a_standing_unprotected_latch_is_silent_while_every_lot_has_its_stop`
- `test_qp_a_standing_unprotected_latch_rings_when_one_lot_has_no_known_stop`
- `test_qp_the_latches_that_say_it_cannot_be_closed_ring_though_every_lot_has_its_stop`
- `test_qp_an_option_delivery_rings`
- `test_qp_no_sale_for_five_minutes_rings_once_and_not_before`
- `test_qp_a_loss_of_299_seconds_is_silent_and_the_next_one_counts_from_zero`
- `test_qp_the_five_minutes_without_a_sale_are_on_the_monotonic_clock`
- `test_qp_a_lease_loss_that_turns_into_a_broker_loss_is_one_loss`
- `test_qp_one_poll_that_could_sell_ends_the_count_and_the_page`
- `test_qp_a_poll_that_ends_before_it_knows_whether_it_could_sell_counts_as_one_that_could_not`
- `test_qp_no_sale_is_silent_with_nothing_held`
- `test_qp_a_trade_that_is_closed_meanwhile_ends_it`
- `test_qp_a_second_gateway_that_never_gets_the_lease_rings`
- `test_qp_a_gateway_that_starts_again_and_again_without_a_sale_rings`
- `test_qp_core_no_sale_again_after_a_restart_in_the_same_half_hour_rings_again`
- `test_qp_core_no_sale_again_after_a_process_that_died_before_it_told_the_end_rings_again`
- `test_qp_a_process_tells_the_end_of_no_sale_once_at_its_first_poll_that_can_sell`
- `test_qp_core_no_sale_rings_in_the_quiet_hours_and_the_page_before_it_does_not`
- `test_qp_no_sale_rings_with_no_lease_no_broker_and_a_full_disk`
- `test_qp_a_new_day_tells_again_that_nothing_can_be_sold`
- `test_qp_the_orders_are_the_same_with_the_page_for_no_sale_and_without_it`
- `test_qp_a_short_loss_with_the_stop_last_seen_resting_is_silent`
- `test_qp_joined_the_close_for_a_silent_engine_is_paged_once_after_five_minutes`
- `test_qp_joined_an_engine_that_comes_back_ends_the_count`
- `test_qp_joined_the_orders_for_a_silent_engine_are_the_same_with_the_page_and_without_it`

## JOIN: what one part's rule meets in another's (unit/test_joined_silent_outage.py, unit/test_joined_parts.py, unit/test_joined_night.py, unit/test_joined_lost.py, unit/test_joined_second_exit.py, unit/test_sell_unread.py)

- `test_joined_an_exit_held_over_an_outage_does_not_go_out_in_front_of_a_silent_engine_s_close`
- `test_joined_a_silent_engine_s_trade_in_an_outage_ends_closed_or_under_its_stop`
- `test_joined_a_delivery_is_no_silent_engine_s_trade`
- `test_joined_a_first_stop_is_not_judged_late_while_the_order_list_is_not_read`
- `test_joined_an_arming_refused_for_an_outage_not_on_disk_is_paged_at_once_after_a_start`
- `test_joined_a_refused_automatic_arming_is_paged_though_an_engine_was_not_heard_yet`
- `test_joined_the_reconcile_s_time_is_the_reconcile_s_own_not_that_of_a_later_view`
- `test_joined_a_latch_tripped_while_nothing_is_armed_leaves_the_suspended_marker`
- `test_joined_a_closer_s_sell_that_is_not_answered`
- `test_joined_reads_by_id_that_fail_after_a_closer_s_cancel`
- `test_joined_a_disarm_no_file_took_then_a_restart_has_ended_the_automatic_night`
- `test_joined_a_night_flat_by_the_end_of_day_books_is_clean_for_the_arming`
- `test_joined_a_night_not_flat_by_the_end_of_day_books_is_not_clean_for_the_arming`
- `test_joined_a_poll_goes_on_under_its_one_lookup_after_an_exit_it_carried_out_itself`
- `test_joined_a_wait_for_a_cancel_that_was_broken_off_says_nothing_of_how_long_one_takes`
- `test_joined_a_trade_under_two_stops_is_kept_under_them_in_an_outage_and_not_paged_as_bare`
- `test_joined_the_time_an_exit_needs_in_an_outage_counts_every_stop_it_cancels`
- `test_joined_a_trade_s_own_stop_does_not_end_the_hold_for_an_order_nobody_knows`
- `test_joined_a_second_exit_under_a_new_id_sells_no_lot_twice`
- `test_joined_a_first_sell_nobody_can_find_rings_after_a_minute`
- `test_joined_with_the_list_never_read_since_the_start_a_working_sell_is_left_alone_until_it_is`
- `test_joined_with_the_list_never_read_a_lot_in_a_sell_long_past_its_time_rings`
- `test_joined_a_closer_s_sell_nobody_can_find_rings_after_a_minute`
- `test_joined_his_disarm_ends_no_close_of_the_gateway_s_own`
- `test_joined_a_night_he_disarmed_while_the_gateway_worked_is_held_with_no_marker_and_no_row`
- `test_joined_a_stop_given_up_in_an_engine_s_flatten_is_told_by_the_next_poll`
- `test_joined_an_exit_whose_row_cannot_be_written_is_sold_before_the_api_hears`
- `test_joined_only_a_job_tells_the_api_at_once`
- `test_joined_the_end_of_day_job_leaves_the_gateway_s_reports_alone`
- `test_joined_a_loss_after_he_ended_the_automatic_arming_latches_at_its_journalled_limit`
- `test_joined_a_latch_that_stands_is_one_disarm_however_many_healthy_starts_follow`
- `test_joined_a_stop_given_up_before_the_poll_reads_the_arming_ends_the_one_that_read_shows`
- `test_joined_a_trade_closed_in_an_outage_with_every_call_window_full_is_flat_or_under_its_stops_by_the_cut_off`
- `test_joined_stops_refused_in_an_outage_give_no_try_back_when_a_sell_is_shown_late`
- `test_joined_a_stop_shown_late_is_asked_to_end_again_when_the_trade_has_closed_meanwhile`
- `test_joined_a_sell_shown_late_that_closes_the_trade_leaves_neither_of_two_stops`
- `test_joined_a_sell_shown_late_beside_two_stops_is_left_beside_neither`

## FX-1 and FX-2: what the entry's own stop did, over a restart (unit/test_own_stop_after_restart.py)

The stop the broker makes with a stock entry has no leg in the outbox. After a start, what it filled is booked before
anything of its trade is sized or sent, and it never takes the place of a later stop that is out. The sweep ends the
process at every write and every call to the broker.

- `test_fx2_a_raised_stop_stays_the_trade_s_when_the_file_is_still_at_entering`
- `test_fx3_stops_found_for_a_trade_still_at_entering_never_close_it_before_its_entry_is_booked`
- `test_fx2_the_entry_s_own_stop_is_the_trade_s_when_nothing_took_its_place`
- `test_fx2_the_entry_s_own_stop_that_ended_is_not_taken_after_a_sell_and_the_lots_get_a_new_one`
- `test_fx2_a_part_filled_entry_keeps_the_stop_that_rests_for_it`
- `test_fx7_lots_whose_buy_waits_for_its_cancel_are_sold_after_a_restart_as_without_one`
- `test_fx7_a_buy_that_completes_after_the_restart_still_has_its_own_stop`
- `test_fx10_what_a_buy_filled_while_the_service_was_down_is_booked_and_covered`
- `test_fx10_the_stop_of_a_filled_buy_is_the_trade_s_though_still_shown_held`
- `test_fx1_lots_the_entry_s_own_stop_sold_are_not_sold_again_after_a_restart`
- `test_fx1_an_exit_asked_before_the_first_poll_sells_what_is_left`
- `test_fx1_while_the_broker_does_not_answer_for_it_the_trade_is_held_and_its_stop_stays`
- `test_fx1_a_refused_read_of_the_entry_holds_its_own_trade_and_ends_no_poll`
- `test_fx1_refused_reads_of_held_trades_leave_the_calls_another_trade_needs`
- `test_fx1_a_refused_read_is_asked_at_every_poll_for_10_s_then_once_in_30_s`
- `test_fx1_a_read_without_an_answer_is_asked_once_at_every_poll`
- `test_fx1_the_entry_s_own_stop_read_by_its_id_waits_after_a_refusal_too`
- `test_fx1_the_log_names_the_error_that_holds_a_trade_and_never_its_text`
- `test_fx1_a_refused_read_of_a_filled_entry_is_paged_once_and_taken_up_by_the_next_poll_that_is_answered`
- `test_fx1_a_refused_read_of_a_buy_that_has_not_ended_keeps_nothing_of_its_trade_waiting`
- `test_fx1_a_refused_read_of_one_sell_leaves_the_others_booked`
- `test_fx1_a_refused_read_of_the_trade_s_stop_rests_no_second_one_and_leaves_the_calls_to_the_others`
- `test_fx1_an_answer_that_does_not_say_what_it_sold_ends_no_hold_and_takes_no_stop`
- `test_fx1_no_order_shown_late_is_cancelled_while_the_trade_is_held`
- `test_fx1_it_is_booked_by_value_and_once`
- `test_fx1_a_healthy_restart_asks_for_it_only_when_a_later_stop_took_its_place`
- `test_fx1_a_healthy_restart_around_a_partial_fill_pages_no_missing_stop`
- `test_fx1_a_healthy_restart_books_the_fills_of_the_stop_it_follows_as_before`
- `test_fx1_a_delivery_has_no_entry_of_ours_and_is_not_held_after_a_restart`
- `test_fx1_an_option_trade_has_no_such_stop_and_nothing_is_asked`
- `test_fx_a_process_that_ends_at_any_step_sells_no_lot_twice_and_leaves_none_behind`

## FX-3 and FX-4: an order shown late, and an order list that cannot be read (unit/test_orders_shown_late.py)

A sell or a stop the open orders show after the start is given back to its trade at any poll. A list that cannot be
read holds a trade no longer than the evidence of `settle_lost` needs.

- `test_fx3_a_sell_the_open_orders_show_later_is_the_trade_s_and_no_lot_is_sold_twice`
- `test_fx3_with_no_other_lots_the_sell_shown_later_is_followed_and_the_stop_goes_back`
- `test_fx3_stops_refused_for_the_lots_of_a_sell_shown_later_use_up_no_try`
- `test_fx3_stops_refused_for_another_reason_leave_protection_given_up`
- `test_fx3_a_sell_that_fills_while_its_cancel_is_out_takes_the_stop_with_it`
- `test_fx3_a_sell_whose_id_the_next_exit_was_refused_for_is_found_all_the_same`
- `test_fx3_an_older_stop_shown_later_never_takes_the_place_of_the_one_that_rests`
- `test_fx3_an_older_stop_the_next_start_finds_never_rests_on_beside_the_trade_s_own`
- `test_fx3_a_sell_the_next_start_finds_beside_a_stop_never_sells_its_lots_too`
- `test_fx3_a_partial_sell_and_the_stop_of_the_other_lots_are_both_left_alone`
- `test_fx3_a_partial_sell_shown_when_the_stop_has_just_filled_does_not_work_on_beside_it`
- `test_fx3_a_cancel_of_a_stop_shown_late_that_never_landed_is_asked_again`
- `test_fx8_a_stuck_cancel_of_a_stop_shown_late_is_confirmed_once_and_then_followed_by_the_open_orders`
- `test_fx8_a_late_stop_that_left_the_open_orders_is_read_with_a_protective_call`
- `test_fx8_a_sell_shown_late_whose_cancel_is_stuck_is_waited_for_once_a_poll_and_its_fills_are_booked`
- `test_fx8_a_stuck_cancel_of_a_late_stop_leaves_the_calls_another_trade_needs`
- `test_fx8_a_late_order_whose_cancel_the_broker_refuses_is_not_read_over_and_over`
- `test_fx8_a_cancel_the_broker_refused_for_longer_than_30_s_is_still_asked_and_ends_the_late_stop`
- `test_fx8_a_cancel_asked_again_and_refused_then_is_not_read_over_and_over_either`
- `test_fx8_a_cancel_of_a_late_stop_that_is_refused_for_minutes_leaves_the_calls_another_trade_needs`
- `test_fx8_a_late_stop_is_asked_to_end_again_when_the_broker_shows_it_resting_after_all`
- `test_fx3_a_stop_shown_late_takes_over_when_the_one_beside_it_ends`
- `test_fx3_an_order_of_this_process_whose_answer_is_still_out_is_never_adopted`
- `test_fx3_a_send_that_timed_out_is_settled_by_its_own_leg_and_not_adopted`
- `test_fx3_an_order_shown_while_another_process_has_the_lease_is_not_taken`
- `test_fx3_an_order_shown_that_is_not_the_trade_s_by_id_contract_and_side_is_not_adopted`
- `test_fx3_an_order_that_cannot_be_given_back_does_not_stop_the_poll`
- `test_fx4_the_stop_rests_again_once_the_window_has_passed_and_two_views_show_the_lots_free`
- `test_fx4_the_window_alone_is_not_enough_the_list_must_have_been_asked_for_three_times`
- `test_fx4_an_option_s_lots_are_not_left_without_a_stop_either`
- `test_fx4_a_sell_the_views_show_by_the_lots_it_holds_keeps_the_trade_held_and_is_paged_once`
- `test_fx4_a_view_that_fails_between_two_that_agree_starts_the_count_again`
- `test_fx4_a_trade_whose_stop_rests_is_neither_released_nor_paged_as_bare`
- `test_fx4_the_list_is_still_asked_for_and_what_it_shows_later_is_booked`
- `test_fx4_the_views_never_stand_in_for_what_the_entry_s_own_stop_filled`

## FP-1: a fill the broker tells without its price

unit/test_told_lots.py: its lots are sold at once, for every stop and every sell; no entry while the result is unknown.

- `test_fp1_a_lot_told_as_filled_without_its_price_is_sold_and_stopped_once`
- `test_fp1_a_stop_that_fills_while_its_cancel_is_out_is_not_sold_beside`
- `test_fp1_with_the_market_below_the_stop_no_second_stop_sells_the_lot_again`
- `test_fp1_a_restart_meets_the_market_below_the_stop`
- `test_fp1_the_gateways_own_sell_fills_with_the_market_below_the_stop`
- `test_fp1_of_two_lots_only_the_one_still_held_is_sold`
- `test_fp1_a_restart_in_the_middle_sells_nothing`
- `test_fp1_a_sell_that_fills_without_its_price_is_followed_by_no_sell_and_no_stop`
- `test_fp1_a_fill_the_broker_corrects_later`
- `test_fp1_a_fill_the_stream_told_before_a_crash_is_known_to_the_next_process`
- `test_fp1_a_stop_shown_late_beside_one_that_filled_in_part_stays_for_its_own_lot`
- `test_fp1_no_entry_while_a_result_is_unknown_and_a_close_still_goes`
- `test_fp1_the_stop_the_broker_made_with_a_stocks_entry`
- `test_fp1_a_bad_fill_whose_price_comes_later_is_counted_once_as_a_slip`
- `test_fp1_a_bad_fill_of_a_stocks_own_stop_whose_price_comes_later_is_a_slip`
- `test_fp1_a_stop_whose_price_never_comes_is_not_judged`
- `test_fp1_the_lots_of_an_order_are_counted_once_priced_or_not`
- `test_fp1_a_price_that_comes_later_is_booked_once`
- `test_fp1_the_price_of_the_stop_the_broker_made_is_asked_for_too`
- `test_fp1_the_late_price_of_the_stop_the_broker_made_has_its_row_in_the_journal`
- `test_fp1_a_result_unknown_for_a_minute_is_paged_once_and_known_again_when_its_price_comes`
- `test_fp1_the_end_of_day_counts_a_sale_without_its_price`
- `test_fp1_with_a_lot_left_both_pages_of_an_exit_stay_as_they_are`
- `test_fp1_delivered_shares_are_sold_once`
- `test_fp1_a_result_that_never_comes_blocks_its_own_day_only_and_the_week_still_has_the_loss`
- `test_fp1_a_first_automatic_night_whose_result_is_unknown_is_held_and_no_fault`
- `test_fp1_a_fault_outranks_a_result_that_is_unknown`
- `test_fp1_a_price_the_stream_tells_after_the_trade_closed_is_booked`
- `test_fp1_a_part_told_with_its_price_and_the_rest_without`
- `test_fp1_a_price_told_on_the_next_day_is_booked_too`
- `test_fp1_on_the_next_day_a_price_never_told_is_asked_for_twice_a_minute_and_by_no_protective_call`
- `test_fp1_lots_once_told_as_sold_stay_sold_whatever_is_told_later`
- `test_fp1_a_sale_with_its_price_and_an_entry_without_is_a_result_unknown_too`

## FX-11: a restart after the entry's own stop sold without a price

unit/test_own_stop_without_a_price.py: how many it sold ends the hold on the trade, not for how much.

- `test_fx11_after_a_restart_the_rest_is_closed_or_stopped_without_the_price`
- `test_fx11_the_price_that_comes_later_is_booked_once_and_its_slip_is_judged`
- `test_fx11_a_count_that_grows_without_a_price_is_never_sold_twice`
- `test_fx11_while_the_count_itself_is_not_known_the_trade_is_held`
- `test_fx11_a_part_its_own_stop_sold_without_a_price_does_not_keep_the_rest_from_its_close` (unit/test_own_stop_after_restart.py)

## FP-2: no read for a price while a lot is held, and the entry's price from the poll's own positions

unit/test_entry_price_shown.py. The tests of LO-19 (unit/test_fill_without_price.py) ask for the price once nothing is held.

- `test_fp2_a_price_nobody_tells_never_keeps_the_lost_database_from_its_close`
- `test_fp2_no_price_is_read_while_a_lot_is_held`
- `test_fp2_the_price_of_an_earlier_sale_waits_until_nothing_is_held_and_is_then_booked`
- `test_fp2_the_price_of_the_stop_the_broker_made_waits_like_the_others`
- `test_fp2_a_lot_told_and_not_booked_yet_is_held_too`
- `test_fp2_an_entry_settled_as_never_arrived_and_then_told_as_filled_is_held_too`
- `test_fp2_no_price_is_read_while_an_entry_can_fill_and_it_is_once_the_entry_has_ended`
- `test_fp2_a_price_the_stream_tells_while_a_lot_is_held_is_booked`
- `test_fp2_the_engine_has_its_entry_price_at_the_poll_that_books_the_fill`
- `test_fp2_a_row_that_is_not_exactly_this_trades_gives_no_price`
- `test_fp2_a_row_an_earlier_trade_of_the_day_may_have_left_gives_no_price`
- `test_fp2_a_trade_of_an_earlier_day_on_the_symbol_takes_no_price_away`
- `test_fp2_an_old_or_incomplete_view_gives_no_price`
- `test_fp2_a_lot_already_sold_leaves_the_row_out`
- `test_fp2_the_orders_own_price_takes_the_place_of_the_row`
- `test_fp2_a_restart_before_the_first_poll_takes_the_row_too`
- `test_fp2_an_entry_that_goes_on_filling_has_the_average_of_all_its_lots`
- `test_fp2_shares_under_the_stop_of_their_own_entry`
- `test_fp2_the_sessions_end_closes_a_trade_whose_entry_price_nobody_tells`
- `test_fp2_the_expiry_closes_a_trade_whose_entry_price_nobody_tells`
- `test_fp2_kill_3_closes_a_trade_whose_entry_price_nobody_tells`

## KO-1: an entry's outcome that is learned later (unit/test_entry_outcome_known.py)

The broker's answer to an entry is lost and the engine is told `unknown`. The engine's read of the entry said so until the
next restart, also when the service held the lot or had sold it: an engine then made no exit of its own.

- `test_ko1_a_known_outcome_is_told_as_after_a_restart`
- `test_ko1_not_known_stays_unknown`
- `test_ko1_one_that_works_stays_unknown_until_it_ends`
- `test_ko1_one_that_ended_with_nothing_bought_stays_unknown`
- `test_ko1_the_trades_state_alone_does_not_make_it_known`
- `test_ko1_with_nothing_bought_it_is_not_known`
- `test_ko1_it_stays_told_while_its_sell_is_out`
- `test_ko1_a_late_fill_after_absent_is_told`
- `test_ko1_it_is_a_read_and_nothing_else`
- `test_ko1_an_answer_that_was_given_is_told_as_it_was`
- `test_ko1_with_a_part_bought_and_the_rest_still_working_it_stays_unknown`
- `test_ko1_a_refusal_kept_from_a_re_post_is_told_as_it_was`

## FV-1: only the account cannot be read (unit/test_account_unreadable.py)

The orders and the positions answer. After 30 s the service used to follow nothing: a full stop, an exit, a lost stop and the
session's end all waited for the account.

- `test_fv1_a_full_stop_sells_while_only_the_account_cannot_be_read`
- `test_fv1_an_exit_goes_out`
- `test_fv1_a_stop_that_is_gone_rests_again`
- `test_fv1_a_purchase_that_fills_has_its_stop`
- `test_fv1_a_stop_that_filled_is_booked_and_nothing_is_sold_again`
- `test_fv1_the_service_s_own_close_at_the_end_of_the_day`
- `test_fv1_it_is_no_view_for_anything_else`
- `test_fv1_a_purchase_is_refused_under_the_arming_that_stands`
- `test_fv1_when_the_account_answers_again_everything_runs_on_the_whole_view`
- `test_fv1_with_no_trade_open_nothing_more_is_read`
- `test_fv1_an_account_not_yet_found_to_be_ours_gives_no_positions`
- `test_fv1_with_the_orders_or_the_positions_gone_too_nothing_is_kept`
- `test_fv1_on_a_full_call_budget_the_closing_reads_are_the_ones_made`
- `test_fv1_a_night_without_the_fault_reads_what_it_read`
- `test_fv1_through_the_real_adapter_and_its_call_budget`
- `test_fv1_an_account_read_that_hangs_leaves_time_for_the_closes`
- `test_fv1_a_broker_that_answers_nothing_costs_one_more_time_out_in_half_a_minute`

In older files, the scenes that had lost the account alone now lose the positions, and next to them:

- `test_fv1_after_the_return_a_stop_move_goes_on_while_only_the_account_is_unread` (unit/test_database_lost_unread_stop.py)
- `test_fv1_after_the_return_no_trade_stays_bare_while_only_the_account_is_unread` (the same)
- `test_joined_a_purchase_filled_while_the_account_alone_is_dead_has_its_stop_and_rings_nothing` (unit/test_joined_dead_read.py)
- `test_fv1_with_the_account_alone_unread_the_time_is_that_of_the_last_closing_read` (unit/test_engine_state_positions_read_at.py)

## FV-2: a disarm file that cannot be read (unit/test_disarm_file_damaged.py)

The journal could not take the disarm and the file that did is damaged. A restart used to bring the arming back armed.

- `test_fv2_a_damaged_file_never_brings_the_arming_back_armed`
- `test_fv2_a_file_that_may_not_be_read`
- `test_fv2_a_file_that_reads_brings_back_its_own_disarm`
- `test_fv2_no_file_or_another_arming_s_file_is_the_usual_state`
- `test_fv2_a_disarm_the_journal_has_too_is_kept_beside_it`
- `test_fv2_the_armed_marker_goes_while_the_restore_still_waits`
- `test_fv2_his_next_arming_is_taken`
- `test_fv2_a_file_damaged_before_an_arming_was_taken_does_not_disarm_it_at_the_next_start`
- `test_fv2_after_a_disarm_a_damaged_disarm_file_and_a_restart_the_next_automatic_arming_is_refused` (unit/test_auto_arm_holes.py)
- `test_fv2_the_file_is_whole_again_also_when_the_journal_had_the_same_disarm`

## RL-1: the order list after a restart with every routine call used (unit/test_list_after_restart.py)

A contract bought around a restart stood without a stop for 202 s: the list that must be read first waited for a call.

- `test_rl1_a_bare_contract_has_its_stop_as_soon_as_the_old_lease_is_over`
- `test_rl1_an_exit_and_a_kill_go_out_as_soon_as_the_old_lease_is_over`
- `test_rl1_a_list_that_stays_unread_leaves_the_calls_of_a_close`
- `test_rl1_a_list_cut_off_between_two_pages_was_sent_and_waits_like_any_other`
- `test_rl1_a_list_of_two_pages_is_read_whole`
- `test_rl1_a_cool_down_of_the_broker_does_not_hold_the_list_back`
- `test_rl1_with_routine_calls_left_no_protective_one_is_used`
- `test_rl1_with_the_protective_calls_down_to_the_last_two_the_list_waits_and_is_asked_at_the_next_poll`
- `test_rl1_a_list_that_is_answered_but_not_understood_is_a_try_too`
