# Equivalent mutants

Mutants that `mutmut` reports as surviving but that change no observable behaviour. They are listed here, by cause,
instead of being silenced in the source: no `# pragma: no mutate`, no module left out of `paths_to_mutate`, and the
gate in `scripts/mutation_gate.py` is unchanged. Each one was checked by hand against the source and by running the
module's tests with that single mutant switched on (mutmut's own trampoline, `MUTANT_UNDER_TEST=<id>`). A mutant
that a later run kills simply leaves this list; a new survivor is a test to write first, and only then an entry here.

Baseline: run 47608762640 on `integration` left 1 799 survivors of 4 732 (62.0 %). 127 were left once the
`tests/unit/test_mutants_*.py` files were in; the per-id list is in the pull request that added them.

Since then `to_tick` raises for a direction that is neither "up" nor "down" (it used to round every other value
down). That killed the 21 survivors of the former tick-direction row (`protect/orders.py` `collared_sell_price` 6,
`sell_request` 3, `stop_request` 3; `protect/stocks.py` `entry_request` 9), which is gone from the table, and every
mutant of the new `risk/guard.py` `option_stop_below_entry`. Run 48083190125 left the 106 below (4 652 killed of
4 758, 97.8 %). That count and the per-function counts were read from that run's log; the by-hand check with one
mutant switched on was made for the original 127, of which these 106 are the unchanged remainder.

| Cause | Where (mutants per function) | Count |
|---|---|---|
| Dead or unreachable code: no input reaches the mutated branch | `broker/ticks.py` `to_tick` 5 (a cent-grid price at or above $1 never rounds below $1.00, so the re-grid branch is dead); `outbox/machine.py` `from_broker` 1 (both arms of the last `if` return WORKING); `kill/controller.py` `reading` 1 (no `KillState` lies below NO_ENTRIES, so a file state can never be under the floor); `oms/manager.py` `protect` 8 (the STOP_REFUSED_BY_GUARD branch: `qty <= room <= pos.qty`, so the guard never refuses), `_flatten` 5 and `_sync_entry` 1 (a trade still entering is never "closed" there; the broker-id branch never sees an empty id); `risk/guard.py` `entry` 2 (`codes` is empty at the `+=`; every KillState is truthy, so the `or 1` fallback is never used), `_quote_codes` 1 (`ask <= 0` is implied by the other two clauses); `risk/latches.py` `active` 3 (`_key_live` already treats every non-week kind alike, so the kind mapping is redundant) | 27 |
| A value only tested for truth, where `None`, `""`, `0` and `False` agree | `oms/manager.py` `exit` 3, `_flatten` 1, `protect` 1 (flags passed as `None`); `outbox/journal.py` `order_event` 1 (a truthy value equal to zero cannot exist); `reconcile/deliveries.py` `from_events` 2 (symbol default), `public` 2 (`closed` default) | 10 |
| A key the lookup never holds, or `.get(None)` being `None` anyway | `kill/controller.py` `_cancel` 1; `oms/manager.py` `_book_leg` 1, `protect` 4 ("held" is never resting protection; a confirmed-cancelled order is already in the sender's gone set, and no order has the id `""` or `"XXXX"`), `_rate_limited` 1 (no leg has an empty client order id); `oms/sender.py` `stream` 1 (the key was set on the line before, so `pop` cannot miss); `reconcile/deliveries.py` `kinds` 4 (`None` and `"XXXX"` are not activity types or OCC symbols); `reconcile/poll.py` `reconcile` 1 (`groups` never holds `""` or `"XXXX"`) | 13 |
| An argument the callee never reads on that path, or that equals its default | `oms/sender.py` `read`, `_apply`, `read_id` 3 (`Outbox.evidence` defaults `source` to "POLL"); `oms/manager.py` `protect` 3 and `_give_up` 1 (`open_orders` passed as `None`: the nested `protect` returns in its given-up branch before reading it), `_flatten` 6 (`Quote` fields `collared_sell_price` never reads); `outbox/store.py` `_replayed` 9 (snapshot fields `from_broker` never reads), `evidence` 2 (`qty_filled=None` falls back to the same number); `oms/trades.py` `book_sell` 1 (the unread second element of a default list); `protect/orders.py` `sell_request` 2 (the `kind` default: anything but "market" is a limit) | 27 |
| The same number by another route: a boundary the next line repeats, a re-rounding, a second read | `oms/trades.py` `book_sell` 1 (`<= 0` vs `< 0`: zero falls to the `filled_qty <= before` guard); `risk/sizing.py` `_floor` 1 (the floor of zero is zero); `risk/latches.py` `week_pnl` 1 (`sum` starting at `0` or `Decimal(0)` gives the same Decimal); `reconcile/deliveries.py` `from_events` 1 (a bad `qty` default raises the `InvalidOperation` the next line skips); `oms/manager.py` `_partial` 2 (the same order read twice), `exit` 1 and `_flatten` 2 (asset class `None` means the stock grid, and `sell_request` re-rounds down on the trade's own grid, with the same `penny`: every option increment, a cent, a nickel or a dime, is a whole number of cents, so rounding down to the cent first changes nothing); `protect/stocks.py` `entry_request` 4 (`increment(price, None)` is the stock grid); `outbox/resolver.py` `_search_history` 1 (its return value is unobservable once the state has left PENDING); `kill/controller.py` `reading` 1 (`<` vs `<=` against the floor: at equality the rebuilt reading has the same state, source and flag) | 15 |
| Text-encoding spellings on ASCII JSON (`"utf-8"` → `"UTF-8"`, `None` or dropped) | `oms/trades.py` `save`, `load_all` 5; `reconcile/deliveries.py` `load` 2; `risk/latches.py` `_durable_write`, `active`, `closed_days` 7 | 14 |

Dead code found this way, left as it is (a change to `src/` is its own review): the `to_tick` re-grid branch, the
`from_broker` final `if`, the `STOP_REFUSED_BY_GUARD` branch of `protect`, the `or 1` fallback and the `ask <= 0`
clause in `risk/guard.py`, and the kind mapping in `Latches.active`.
