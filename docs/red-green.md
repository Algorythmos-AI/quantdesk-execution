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
| H8 | `test_h8_no_option_openings_after_15_00_on_the_expiry_day` | no expiry cut-off (`risk/guard.py`) | yes | yes |
| H8 | `test_h8_options_expiring_today_are_flat_by_15_10` | no 15:10 flatten (`gateway.py`) | yes | yes |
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
