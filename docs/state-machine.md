# The order-leg state machine

A **leg** is one order the gateway sends (an entry, a protective stop, an exit, a flatten), each with its own client
order id `<intent_id>-<e|p|x|f><n>`. Its state lives in `outbox/machine.py`; every change is a journal line
(`outbox/store.py`), and `replay` rebuilds the same state on restart (a Hypothesis test checks both).

```mermaid
stateDiagram-v2
    [*] --> PLANNED
    PLANNED --> SENT: journal "sent" (fsynced) BEFORE the request
    SENT --> WORKING: ack
    SENT --> REFUSED: 4xx on a sell or stop (nothing placed)
    SENT --> UNKNOWN: timeout / reset / 5xx / redirect
    UNKNOWN --> PENDING_UNRESOLVED: lookup 404 (never absent on one 404)
    UNKNOWN --> WORKING: found
    PENDING_UNRESOLVED --> WORKING: stream / lookup / history search
    PENDING_UNRESOLVED --> ABSENT: window (120 s; a stop 20 s) and >= 3 lookups, all 404 (or, after a crash, the views below)
    ABSENT --> WORKING: late evidence (reopened)
    ABSENT --> FILLED: late fill, booked once
    WORKING --> PARTIAL
    WORKING --> CANCEL_REQUESTED
    PARTIAL --> CANCEL_REQUESTED
    CANCEL_REQUESTED --> CANCELED: terminal status read back
    WORKING --> FILLED
    PARTIAL --> FILLED
    CANCEL_REQUESTED --> FILLED: filled before the cancel landed
    WORKING --> EXPIRED
    WORKING --> REJECTED
    FILLED --> [*]
    CANCELED --> [*]
    EXPIRED --> [*]
    REJECTED --> [*]
    REFUSED --> [*]
```

## Every transition

Evidence = any broker view of the order (ack, lookup, history, open-orders list at reconcile, stream event), mapped
by `from_broker`: `filled`→FILLED, `canceled`/`replaced`→CANCELED, `expired`→EXPIRED, `rejected`→REJECTED, any status
with a fill→PARTIAL, everything else (including statuses outside the enum, and `done_for_day`) →WORKING.

| From | To | Trigger | Journal event |
|---|---|---|---|
| PLANNED | SENT | the send is about to happen (fsynced first; an entry is refused if this write fails) | `sent` (raw = request) |
| SENT | WORKING / PARTIAL / FILLED / CANCELED / EXPIRED / REJECTED | the broker's answer | `broker_response` (+ `fill`/`partial_fill`) |
| SENT | REFUSED | a 4xx on a sell, stop or cancel (looked up by id once first, E21), a duplicate id with other terms, the local budget | `rejected` (reason code) |
| SENT | UNKNOWN | a 4xx on an **entry** (a 403 can come back for an order the broker placed, re-review E5): resolved by id; ABSENT ends it with reason `BROKER_REJECTED_<status>` | `broker_response` |
| SENT | UNKNOWN | no usable answer: timeout, reset, 5xx, redirect, and a 429 (E5) | `broker_response` reason `TRANSPORT_UNKNOWN` |
| UNKNOWN | evidence | found by id | `resolved` reason `FOUND_*` |
| UNKNOWN | PENDING_UNRESOLVED | the lookup answered 404 | `pending_unresolved` reason `NOT_FOUND_AFTER_TIMEOUT` |
| PENDING_UNRESOLVED | evidence | stream, lookup or history search | `resolved` reason `FOUND_*` |
| PENDING_UNRESOLVED | ABSENT | 120 s (a protective stop: 20 s, A2) and 3 lookups, all 404 (lookups back off 2, 4, 8 ... s; at most 5 a minute across legs, E3, which never holds an unresolved stop's own while its lookups are answered; lookups that get no answer back off too) | `resolved` reason `ABSENT_AFTER_WINDOW` |
| SENT, UNKNOWN, PENDING_UNRESOLVED | ABSENT (through the states between) | only an order a crash left untied to its trade, whose lookups get **no answer**: 120 s since its send (a stop: 20 s), and two polls in a row whose fresh view shows every lot of our open trades still held, the trade's lots free, and no sell working but other trades' stops; the order history is searched first. While no such view comes nothing is sent, and `NO_STOP_ORDER_UNKNOWN` is paged once a trade | `resolved` reason `ABSENT_AFTER_WINDOW`; `LOST_ORDER_SETTLED` on the trade |
| ABSENT | evidence | a late report (looked for once a minute for 8 h, and in every poll's open-orders list) | `resolved` reason `LATE_*`, `fill` |
| WORKING | PARTIAL / FILLED / CANCELED / EXPIRED / REJECTED / WORKING | evidence | `partial_fill` / `fill` / `cancel_confirmed` / `rejected` / `broker_response` |
| WORKING, PARTIAL | CANCEL_REQUESTED | a cancel was sent | `cancel_requested` |
| PARTIAL | PARTIAL / FILLED / CANCELED / EXPIRED / REJECTED | evidence (never back to WORKING) | as above |
| CANCEL_REQUESTED | CANCELED / FILLED / EXPIRED / REJECTED | evidence (a WORKING or PARTIAL snapshot keeps the request) | as above |
| FILLED, CANCELED, EXPIRED, REJECTED, REFUSED | itself | terminal: absorbing | none (a higher filled quantity is still recorded) |

Rules the table enforces:

- A leg is SENT once; a retry is a new leg with the next sequence number. Sends are never retried by the adapter.
- While any leg of an engine is SENT, UNKNOWN or PENDING_UNRESOLVED, that engine's entries are refused
  (`OUTCOME_UNKNOWN`), and nothing else is sent for that intent.
- Filled quantity only grows; evidence is applied by value, so the same fill read ten times is booked once.

## The trade around the legs (`oms/trades.py`)

`entering` → `open` (filled; for a partial, after the H1 sequence) → `exiting` → `closed`; `entering` → `aborted`
(nothing filled); `entering` → `absent` (the entry's outcome could not be found) → `entering` again on late evidence.

### A trade file that could not be written (F4)

A trade's file is written at every change (`OMS.save`). A write the disk refuses (no space, a read-only volume, an
I/O error) used to raise into whatever asked for it: between a stop's cancel and the sell, before the stop that goes
back, or as a refusal to the engine. Now it stops nothing that protects or closes the lots:

- the trade goes on **from memory**. Every decision of the process is made on the trade in memory; the files are
  read once, when a process starts;
- the owner is paged `TRADE_FILE_UNWRITABLE`, once for the episode (the first failed save while no trade is
  unsaved), urgent like every page that is not a named warning. It is an event page: not fired again while the
  same episode lasts, however long, and never resolved; a later episode is paged again;
- the whole file is written again by the trade's next save and by every poll (`OMS.save_again`), so it catches up
  at the first poll with room, also for a trade that closed meanwhile.

Two saves still raise, after the page: the one before an entry is sent (no file, no entry: the intent is refused and
nothing reaches the broker) and the slippage count of a trade that closed (a count that cannot be kept is a latch
fault: `LATCH_UNREADABLE` and a disarm, as before).

**What a restart loses** while a file is behind is everything the trade became since its last good save. The next
process starts from the file and from the journal:

| in the file, stale | what the next process does |
|---|---|
| the sells and stops sent (`exit_cids`, `protect_cids`, `exit_sent_at`) | each is in the journal before it is sent; `_relink` gives them back to the trade. A stop sent later than the one the file names is the trade's stop |
| the fills booked (`sells`), and `closed` | booked again from the legs by the first poll (`_book_sell_legs`, by value: a fill is never booked twice), and the trade closes again |
| `state` (`open` for `exiting`, or the reverse) | a working sell is followed whatever the state says; with none the trade is open and its stop is checked |
| the stop's id, when the file names a stop this gateway cancelled and no later one is in the journal | read as ended and taken for a missing stop: one `PROTECT_MISSING` page too many, and a stop rests again (never a lot without one) |
| the exit tied to the trade (`exit_intents`), its held record (`held_exits`) | an exit posted again is answered `duplicate` when its sell is in the journal; otherwise it is matched by engine and symbol, never to a trade opened after it was created |
| the flatten's tries, the starts of a deferral or of an unknown halt | the collars start from the narrowest again (a market order comes later, never sooner) and the 5-minute bound starts again; the last call before the close does not depend on it |
| the refusal count and the block, the give-up and its minute, the re-rest count, an exit's hold | each starts again from the file's value: more tries before a block or a give-up, each of them still one sell at a time |
| a raised stop price | the stop that rests keeps its price at the broker; a stop rested anew would be at the file's price |
| the trade's page number, when it was first paged while unsaved | counted again at its next page. With other trades paged that day it can come out as another trade's number, and the pager's day key can then silence one page of the same code |
| notes | evidence only; a once-a-trade page that was noted only in memory can be paged once more |

A scheduled job builds its own manager from the files, so it reads the stale file until it is written. A trade
that never had a file (a delivery first seen while the disk was full: its first save is not the save before an
entry, so it does not raise) is unknown to the next process, as it was before this rule: its stop rests at the
broker, and the delivery is taken up again from the account's position.

**Why a second sell cannot follow.** Four rules, all older than this one: a sell is in the journal before it is
sent (oms/sender.py); a trade with a working sell sends no other (`_exit`, `_working_sell`); its fills reduce what
the trade holds; and a sell is never for more than the account's fresh position shows available (`qty_available`:
lots under a working order are not available). When the same full disk took the journal's rows too, only the last
one is left, and it is enough: the next process sends nothing while the unknown sell works (paged
`UNPROTECTED_NO_ROOM`: it cannot rest a stop either) and nothing once the lots are gone (`EXIT_POSITION_SHORTFALL`);
its books then say lots the account does not hold, which reconciliation pages and the owner settles.
Tests: `unit/test_exits_under_faults.py`, `unit/test_exit_saves_unwritten.py`.
