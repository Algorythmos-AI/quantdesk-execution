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
  same episode lasts, however long, and never resolved. A later episode is fired again, and core's pager sends it
  unless it sent the same page in the same half hour of the clock: a second episode inside that half hour is not
  sent again;
- the whole file is written again by the trade's next save and by every poll (`OMS.save_again`), so it catches up
  at the first poll with room, also for a trade that closed meanwhile.

Two saves still raise, after the page: the one before an entry is sent (no file, no entry: the intent is refused and
nothing reaches the broker) and the slippage count of a trade that closed (a count that cannot be kept is a latch
fault: `LATCH_UNREADABLE` and a disarm, as before; with no arming held there is nothing to disarm, and it is paged
only).

**What a restart loses** while a file is behind is everything the trade became since its last good save. The next
process starts from the file, from the journal and, for an order neither of them has, from the broker's own list
(below):

| in the file, stale | what the next process does |
|---|---|
| the sells and stops sent (`exit_cids`, `protect_cids`, `exit_sent_at`) | each is in the journal before it is sent; `_relink` gives them back to the trade. A stop sent later than the one the file names is the trade's stop |
| the fills booked (`sells`), and `closed` | booked again from the legs by the first poll (`_book_sell_legs`, by value: a fill is never booked twice), and the trade closes again |
| `state` (`open` for `exiting`, or the reverse) | a working sell is followed whatever the state says; with none the trade is open and its stop is checked |
| the stop's id, when the file names a stop this gateway cancelled and no later one is in the journal | read as ended and taken for a missing stop: one `PROTECT_MISSING` page too many, and a stop rests again (never a lot without one) |
| the exit tied to the trade (`exit_intents`), its held record (`held_exits`) | an exit posted again is answered `duplicate` when its sell is in the journal; otherwise it is matched by engine and symbol, never to a trade opened after it was created |
| the flatten's tries, the starts of a deferral or of an unknown halt | the collars start from the narrowest again (a market order comes later, never sooner) and the 5-minute bound starts again; the last call before the close does not depend on it |
| the refusal count and the block, the give-up and its minute, the re-rest count, an exit's hold | each starts again from the file's value: more tries before a block or a give-up, each of them still one sell at a time |
| a raised stop price | the level is that of the trade's newest stop that was not refused, from the journal or from the broker's own order, when it is above the file's (`OMS._raised`, FF-5): a restart never lowers it |
| the trade's page number, when it was first paged while unsaved | counted again at its next page. With other trades paged that day it can come out as another trade's number, and the pager's day key can then silence one page of the same code |
| notes | evidence only, with one exception: a delivery's trade names the deliveries it holds in its `DELIVERY` note, and its `CLOSED` note says on which New York day it was sold; `_deliveries` reads both. A once-a-trade page that was noted only in memory can be paged once more |

A scheduled job builds its own manager from the files, so it reads the stale file until it is written. A trade
that never had a file (a delivery first seen while the disk was full: its first save is not the save before an
entry, so it does not raise) is unknown to the next process, as it was before this rule: its stop rests at the
broker, and the delivery is taken up again from the account's position.

**Why a second sell cannot follow.** Four rules, all older than this one: a sell is in the journal before it is
sent (oms/sender.py); a trade with a working sell sends no other (`_exit`, `_working_sell`); its fills reduce what
the trade holds; and a sell is never for more than the account's fresh position shows available (`qty_available`:
lots under a working order are not available). When the same full disk took the journal's rows too, the first two
know nothing of the sell, and the last one does not see it when the account holds other lots of the contract. So the
order itself is looked for first.

### An order no record has (FF-1)

At the start, before any exit, flatten or stop is sent, `OMS.find_lost` reads the broker's own order list once, from
the start of the New York day the oldest open trade is from. With no trade open nothing is read. It is read once this
process may send: until the lease of the process before has run out, that one can still send an order the list would
not show, and every send of this one is refused by the lease.

- **What counts.** An order that carries our own client order id for a trade that is open, for that trade's contract
  and on the side its kind has (`outbox/adopt.py`), and that the outbox lacks. Never a position.
- **What is done.** The order becomes a leg of its trade again (journalled, source `ORDER_LIST`), is tied to it as a
  journalled leg is, and what it filled is booked at once, before anything is sized by the trade's lots. The trade
  notes `ORDER_FOUND_AT_BROKER`. A sell is then followed to its end; a stop is the trade's stop, which an exit or
  kill 3 can cancel; the lots a partial exit left can be sold.
- **What the entry's own stop filled (FX-1).** The stop the broker makes with a stock entry (its OTO leg) is no order of
  ours: it is in neither the journal nor the list above. After the list, `find_lost` books what that stop filled, by
  value and once, for every stock trade the process started with, whatever stop the trade has now. While it is still the
  trade's stop this costs no read (the open orders show it); otherwise the entry is read once, with its legs. While the
  broker does not answer for it, or refuses the read, that trade is held as for an unread list, and only that trade. An
  entry the broker shows without its stop is no answer either: exits and kill 3 wait for that trade for as long as it
  lasts, and `ORDER_LIST_UNREADABLE` is paged. An option entry has no such stop.
- **Which stop is the trade's (FX-2).** A stop of ours that is tied to the trade and has not ended stays the trade's
  stop. The entry's own one is taken only when none is, and only while it can still fill, with one exception: a trade
  that never sent any other order keeps its own stop when that has ended, so that its fill closes the trade, and a stop
  that is gone is paged `PROTECT_MISSING`, as in a process that did not restart. One that is `held` waits for the rest
  of a buy that filled in part and protects nothing (FX-7): it is never taken at a start. The lots are paged and sold as
  without a restart (H1), and when the buy completes after all, its stop goes live and is taken then. Beside a buy that
  is already filled, `held` is only shown late, and the stop is taken (FX-10).
- **A buy that ended while the service was down (FX-10).** The trade is open with the lots its H1 timer found. The read
  that asks for the entry's own stop also ends the buy's leg, so what the buy filled meanwhile is booked by that same
  read, before what the stop sold.
- **While the list cannot be read** nothing is known, and a failed read is never "nothing there". For the trades the
  process started with, no exit and no flatten is sent, no stop is sent, moved or cancelled, and a sell we know of is
  not cancelled (kill 2, the excess-sell rule). `ORDER_LIST_UNREADABLE` is paged as a condition, and the list is
  asked for again at every poll. What the orders that are out fill is booked meanwhile. A trade opened since the start
  is not held. A raise asked meanwhile is remembered (`STOP_MOVE_DEFERRED`). Lots that had no stop when the process
  started have none meanwhile: a sell of them may be working, and a stop beside it could sell them twice.
- **How long that lasts at most (FX-4).** The hold for the list ends for a trade on the evidence `settle_lost` asks for:
  120 s after the list was first asked for with the lease held (and three failed reads), two fresh views in a row that
  show every lot still held and free, and no sell working on it. The trade notes `ORDER_LIST_UNREAD_SETTLED`, its stop
  rests again and it can be sold. The list is asked for on, and what it shows once it is read is booked. Without that
  evidence the trade stays held, and `NO_STOP_ORDER_UNKNOWN` is paged once for a trade with no stop resting. The hold
  for the entry's own stop (FX-1) never ends this way: other lots of the contract would hide what it sold. The longest
  time without a stop measured, with a list that never answers, is 242 s: up to two minutes until the lease of the
  process before has run out, then the 120 s. With a list that can be read it is the first part alone (118 s measured).
- **An order the list did not show yet (FX-3).** At every poll a sell or a stop in the open orders that is a trade's own
  by the same three marks, and that the outbox lacks, is given back in the same way (`OMS.adopt_shown`; the lease is
  needed). When a stop has been rested for the same lots meanwhile (by this process, or by the one before when
  the next start finds the order), that stop stays, and the order found is cancelled, confirmed and booked; when its
  fills closed the trade, the stop goes. A partial exit's sell and the stop of the other lots both stay. Nothing of this
  is done before the trade's entry is booked. An order of this process whose answer is still out is never taken: its
  leg is in the outbox before it is sent. When a sell is what is found, the stops the broker refused this
  process for lots that are not free (`403`) use up none of the trade's tries: given-up protection is taken back and a
  stop rests again. A stop that is found late gives no try back: it rests and covers the lots, but protection that was
  given up stays given up: the next raise, or an exit that does not fill, leaves the lots without a stop, and their sale
  is tried once a minute (inside the session only, if sells were refused three times before). A cancel that never landed
  is asked again after three minutes. Its end is waited for only in the poll whose cancel was taken; after that the open
  orders say it, and the order is read once a poll only when it has left them, so that a cancel that is stuck leaves
  the calls the other trades need (FX-8), as long as the trade of the late stop is not itself being closed: the named
  limit on the `422` below. `test_fx8_a_cancel_of_a_late_stop_that_is_refused_for_minutes_leaves_the_calls_another_trade_needs`
  does not cover that case. For the same reason no second cancel is asked while the
  open orders show the order as being cancelled, and one the broker refuses is asked at every poll for 30 s, then once
  in 30 s. Refused means the broker's `429`, or our own rate budget: nothing is on its way. A `422` (no longer
  cancelable) is taken as a cancel that is on its way or has landed, and is asked again after the three minutes.
- **A named limit: a sell the broker never shows, or not before the next one is sent.** Where the broker holds the lots of
  a working order back and the account holds no other lots of the contract, every stop and every sell we send for those
  lots is refused (`403`) or not sent because none is free: nothing is sold twice, protection is given up after three
  refused stops, and the owner is paged (`PROTECT_MISSING`, `PROTECT_FAILED_CLOSING`, `POSITION_SHORTFALL`). **On an
  account with other free lots of the same contract, or at a broker that does not hold lots back, such a sell CAN be sent
  twice**: until it is shown, a stop, an exit or a flatten for the same lots is taken beside it, and both can fill. Once
  the open orders show it, FX-3 ends that; one that fills without ever having been shown is found by the next start's
  read of the list. The same holds once FX-4 has ended a hold: among other free lots of the contract two views cannot
  show that a lost sell had already filled, so until the list is read the trade's lots can be sold a second time.
- **When other lots of the contract can be there at all.** An entry for a contract the account already holds is refused
  (`ALREADY_HELD`; the options engine does not ask for one either). Other free lots of a trade's contract exist only when
  the owner bought them by hand, or when a second engine's buy of the same contract was already out. Two more limits are
  accepted on that condition: once FX-4 has ended a hold (after about 124 s), a trade can be sold a second time when a
  sell nobody recorded had filled and the order list still cannot be read; and a trade can close while another late
  order of its own still works. A third: a late stop or sell whose cancel stays `pending_cancel` for ever is followed and
  its fills are booked, but it can still fill beside the trade's own stop, and only other lots of the contract let both
  rest. What is seen is a stop of ours beside the trade's own one, also beside the one made with the entry, and no page
  names it.
- **A named limit: a stop whose cancel is answered `422` while it still rests.** When a late stop's cancel is answered
  422 while the broker still shows the stop resting, another trade can wait 204 to 223 s for its close (measured with
  two trades, 3 of 7 start moments), until close-in-turn. The trade whose own stop it is, late or not, is not closed for
  as long as this lasts, by an exit, by kill 3 or at the end of the session: no sell is sent beside a stop that rests.
  The stop covers the lots meanwhile (an option's stop is a day order: until the close), the gateway's own close (kill 3,
  the session's end) is paged after five minutes by `FLATTEN_NOT_FLAT` once the alarms are joined, an engine's exit that
  waits is not, and the trade is sold within seconds once the cancel lands.
- **A named limit: a read of a stock trade's entry that the broker refuses.** After a restart it holds that trade without
  a time limit (FX-1), as does an answer that shows no such order: no exit, no kill 3, no new stop, while a stop that
  rests stays. A read that is refused (a `401`, `403` or `422`, not one without an answer) is asked at every poll for
  10 s, then once in 30 s for that order, so that several held trades leave the calls another trade's stop or close
  needs; an answer is taken up within 30 s. What is seen is `ORDER_LIST_UNREADABLE` at once, which names no trade, and
  for a trade with no stop resting `NO_STOP_ORDER_UNKNOWN` at about two minutes, and `NO_KNOWN_STOP` at 60 s once the
  alarms are joined. The 10 s at every poll still cost something: with two or three trades held, a stop another trade
  loses 52 to 56 s after the restart is seen late, up to 6 s with two and 10 s with three; kill 3 closes that other trade
  in 2.5 s at every moment tried (measured at 18 moments, each with one, two and three held). The same rule goes for the
  reads of a trade's stops and sells while the trade is being kept (`_book_sell_legs`, `protect`), not while it is being
  closed: the stop read before its cancel, the cancel confirmed and the working sell followed (`_cancel_stop`,
  `confirm_terminal`, `_resume_exit`) are asked each time. So is a refused read of a buy (`_sync_entry`), for it takes
  none of the protective calls. A refusal is paged by its code (`BROKER_REJECTED`). While the trade is
  kept, a refusal ends no trade's turn; while it is closed, or its buy is read, it ends that trade's turn for this poll,
  never the other trades'.
  **What the wait costs after the answers return:** kill 3 on a trade that is held closes it up to 28.5 s later (4.5 s
  before this rule), and a stop that ended meanwhile rests again after 10 to 26 s (2 s before) (measured).
- **A named limit: a restart forgets a late stop whose cancel has not landed.** Only the running process knows that the
  stop is one too many, so after a restart nobody asks for its cancel again: it rests on beside the trade's own stop,
  also once the trade has closed, and among other lots of the contract it can sell those. What is seen is two stops for
  the same lots in the broker's open orders, or one of a trade that is closed, and no page names it.
- **A named limit: a late stock buy whose own stop fills at once.** When a stock buy completes after its H1 timer and the
  stop made with it fills completely before the next poll, that sale is never booked: the trade stays open with lots the
  account no longer holds, and among other lots of the symbol they can be sold a second time. An option entry has no such
  stop. To be cured before any engine buys stock.
- **A named limit: a stock buy that completes after a part of it was sold.** The buy is filled in part and some of those
  lots are sold. When the rest of the buy fills, the broker's own stop begins to rest for all the lots of the buy, more
  than are left. If it fills it sells the difference short: 14 sold of 10 in one random night (seed 2012), and the same on
  every version tried. It stays so for up to two minutes after a restart, or for as long as the cancel of the sell hangs;
  the service need not have been down. It is not possible with one option contract. To be cured
  before any engine buys stock, together with this one: a trade closes once everything bought so far is sold, although
  its buy still works (`_book_sell_legs`), and nothing follows what that buy still fills.
- **A named limit: a delivery is marked closed on one positions read without it.** The read can be wrong or early. A stop
  that rests stays, but the owner's `close_delivery` for it is then dropped (`NO_SUCH_DELIVERY` in the journal, no page).
  One marked before its trade was opened gets no stop; its shares are `UNKNOWN_POSITION`, paged.
- **A named limit: a trade file from before the `DELIVERY` note named every delivery.** Its trade can hold two deliveries
  of one stock and name one. When it has sold both, the other one is opened again: by a positions read that lags, and at
  the session's end without any lag. That trade holds nothing and stays open, and the `unprotected` latch trips. While the
  read lags it also gets a stop for shares that are gone: a short sale if a broker that lends stock takes it and it
  fills. Look at `deliveries.json` before
  the update: with two open deliveries of one stock, wait until they are closed.
- **A named limit: a later delivery of a stock whose earlier one is still held.** It has no stop until the trade that
  holds the earlier one has ended. It counts as a known position meanwhile, and no page says so.
- **A named limit: no stop while the open orders cannot be read (FX-9).** An exit cancels the stop, its sell never
  reaches the broker, and from then on the list of open orders stays unread. After 120 s the sell can be known not to
  exist, and still nothing is sent for the trade: every sell and every stop needs a view under 30 s old, and that list is
  part of it. The stop rests again two polls after the list is read. The free lots of the position (`qty_available`)
  are not enough by themselves: with other free lots of the contract they hide a sell that arrived after all, and a stop
  beside it would be a second order for the same lots. Paged: `ORDER_OUTCOME_UNKNOWN` and `BROKER_VIEW_STALE`, neither
  of which names the missing stop; the page that does, after a minute and for whatever reason, is `NO_KNOWN_STOP`, which
  comes with the rules of the owner's quiet hours.
- **Not covered.** A delivery whose trade file was never written.

Tests: `unit/test_exits_under_faults.py`, `unit/test_exit_saves_unwritten.py`, `unit/test_orders_given_back.py`,
`unit/test_stop_level_after_restart.py`, `unit/test_own_stop_after_restart.py`, `unit/test_orders_shown_late.py`.
