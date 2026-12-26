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
| SENT | UNKNOWN | a 4xx on an **entry** (a 403 can come back for an order the broker placed, re-review E5): resolved by id; ABSENT ends it with reason `BROKER_REJECTED_<status>` | `broker_response` reason `TRANSPORT_UNKNOWN`, with raw `{"refused": "BROKER_REJECTED_<status>"}` when the status is 400, 401, 403 or 422 (read by the end-of-day reconcile only, docs/reconcile.md section 2) |
| SENT | UNKNOWN | no usable answer: timeout, reset, 5xx, redirect, a 429 (E5), and a 2xx whose body is not JSON or is JSON that is no order (LO-22) | `broker_response` reason `TRANSPORT_UNKNOWN` |
| UNKNOWN | evidence | found by id | `resolved` reason `FOUND_*` |
| UNKNOWN | PENDING_UNRESOLVED | the lookup answered 404 | `pending_unresolved` reason `NOT_FOUND_AFTER_TIMEOUT` |
| PENDING_UNRESOLVED | evidence | stream, lookup or history search | `resolved` reason `FOUND_*` |
| PENDING_UNRESOLVED | ABSENT | 120 s (a protective stop: 20 s, A2) and 3 lookups, all 404 (lookups back off 2, 4, 8 ... s; at most 5 a minute across legs, E3, which never holds an unresolved stop's own while its lookups are answered; lookups that get no answer back off too) | `resolved` reason `ABSENT_AFTER_WINDOW` |
| SENT, UNKNOWN, PENDING_UNRESOLVED | ABSENT (through the states between) | an order whose send got no answer and whose lookups get **no answer** either (a crash left it untied to its trade, or it was lost while running, LO-3): 120 s since its send (a stop: 20 s), and two polls in a row whose fresh view shows every lot of our open trades still held, the trade's lots free, and no sell working but our open trades' stops (after a lost sell of a part, the stop of the other lots rests on, untouched); the order history is searched first, and one that cannot be read settles nothing: it is asked for again every 10 s. While no such view comes, or the history stays unread, nothing is sent, and `NO_STOP_ORDER_UNKNOWN` is paged once a trade. A clock set back does not lengthen the wait | `resolved` reason `ABSENT_AFTER_WINDOW`; `LOST_ORDER_SETTLED` on the trade; for a part, a second stop rests for the lots without one (`PART_STOP_RESTED`) and both rest until an exit, a flatten or a stop move cancels them |
| ABSENT | evidence | a late report (looked for about once a minute for 8 h, fewer of them at a time while a stop or a sell is unresolved, and in every poll's open-orders list) | `resolved` reason `LATE_*`, `fill` |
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
| `state` (`open` for `exiting`, or the reverse) | a working sell is followed whatever the state says, and the trade is open when that poll sees it end unsold; with none its stop is checked, and a trade left `exiting` stays so, but for one of the database rule (kill-states.md) |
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

### A lot that is called free late (LF-1)

An exit takes the stop away, reads the position and sells what the broker calls free (`qty_available`). The broker may
confirm the stop's cancel and call its lot free only some seconds later. The stop then went back at once and took the lot
again, so no close ever sold. Now such a close looks again before the stop goes back.

- **When.** It took a stop away; that stop, and every earlier one of the trade, has ended by its own order's answer (the
  views alone do not count); all the trade's lots are held, and none is free; and no other order we know of works on the
  symbol. With one of two lots free, or in any other case, all is as before.
- **How long.** Every 0.5 s: 6 looks (3 s) at the first try, 16 (8 s) at the second and the third, 6 again from the fourth
  on. The time of the reads is counted in, so a slow broker gets fewer looks and not more time. The lot has no stop
  meanwhile. The first try, and those from the fourth on, also end with the poll's 5 s. The two long ones may go past
  them, one trade a poll; another trade that is due for a long one has it at a later poll, and until then its last long
  try is not used up.
- **A read that hangs.** The 8 s hold as long as no read is much slower than those before it: a look that has begun is
  waited for. With the last look of a long try hanging for 5 s the try took about 13 s, and for 9.9 s about 18 s (a read
  has 10 s to answer), with neither a stop nor a sell.
- **The price and the halt are not looked at again.** Both are checked before the stop's cancel, so at the sell they can
  be about 8 s old. It never sells below its limit. When the bid has fallen under the limit meanwhile, the sell works
  for 10 s without a buyer, then the stop goes back and the next try takes a new price; that try may have to wait for
  the lot again. A halt that begins during the looks: the sell is sent, cancelled after 10 s, and the stop goes back. In
  both the lot has no stop from the first cancel on: 16 s with a lot called free 5 s late.
- **A bid that falls fast.** The old price can cost more than the wait gains. Kill 3, a lot called free 5 s late: with a
  bid that falls 1 % a second the stop filled about 5 % under its level, with 2 % a second about 27 % under it, where
  the version without LF-1 filled at the level both times. At 0.5 % a second the two were about the same, and at 0.2 %
  the lot is sold well above the stop.
- **What is still not sold.** A lot that is called free later than about 8 s is mostly never sold. A try that our own
  call budget cuts short counts as a try. With a lot 5 s late, a cancel of 8 s and kill 3 on top of the options engine's
  exit nothing was sold in 420 s, nor without LF-1.
- **With the open orders unreadable too.** Before, the stop mostly stayed and the lot was never sold. Now kill 3 or the
  session's end sells, and with no buyer that sell can lie alone, with no stop, for up to 188 s when the list is gone
  for 200 s and the lot is 3 or 5 s late ([reconcile.md](reconcile.md), when the broker cannot be read).
- **What it does not touch.** The sell still waits for the broker to call the lot free. Every look is checked like the
  first read: fewer lots than the trade holds is `EXIT_POSITION_SHORTFALL`, no answer is `SELL_NO_FRESH_POSITION`. A look
  takes only a call that nobody holds, and leaves two. With the lease store lost it ends when a sell could no longer be
  taken back in time; the cut-off does not move.
- **Nothing free at the end.** The stop goes back at once (`EXIT_NOTHING_AVAILABLE`). At the second such try, and at any
  later one, `EXIT_LOTS_NOT_FREE` is paged, once a trade; it rings in the quiet hours. `LATCH_EXIT_NOT_FLAT` and
  `FLATTEN_NOT_FLAT` come after five minutes as before.
- **The count of tries** (`lot_tries`) is the trade's own and survives a restart. The stop that goes back does not end it,
  nor does a sell the broker refuses; a sell the broker takes does.
- **The figure.** Each of a trade's last 20 exits leaves `[when, seconds, looks]` in `lot_waits` of the trade's file: the
  seconds from the end of the stop until a lot was seen free, or `"not free"`, and how often it looked again. 0 looks is the
  ordinary exit, and its seconds are the first read's own time. It goes with a save that is made anyway. The service's log
  has the same as `exit_lots_free` (`trade_id`, `seconds`, `looks`). To read it, in the data directory:

      python3 -c "import json,sys; [print(f, json.load(open(f)).get('lot_waits')) for f in sys.argv[1:]]" trades/qd-*.json

  A file without the fields, or with a damaged value in them, loads as a trade that has none. An older version of the
  service loads a file that has them, and leaves them out when it next saves it.

The price: a lot that is never called free is without its stop for longer. In 150 s, with a cancel that lands at once and
0.1 s a call, 54 s in all at kill 3, 52 s at the session's end and 36 s with an engine's exit every 10 s, where it was
10 s, 9 s and 4 s. The looks add at most 8 s to one stretch without a stop; after a cancel that landed late, in the 15 s
in which an exit holds its place, the two can follow each other: 16 s in all with a cancel of 8 s, up to 22 s with one of
5 to 6.5 s, and 24.5 s when each call takes 3 s. A poll, or the answer to an exit, can take 8 s longer.

### An order no record has (FF-1)

At the start, before any exit, flatten or stop is sent, `OMS.find_lost` reads the broker's own order list once, from
the start of the New York day the oldest open trade is from. With no trade open nothing is read. It is read once this
process may send: until the lease of the process before has run out, that one can still send an order the list would
not show, and every send of this one is refused by the lease.

**The calls it takes (RL-1).** The poll's own reads can take every routine call for minutes, and a list that waited for
one left a contract bought around a restart without a stop for 202 s. So when no routine call is left the list takes a
protective one, never the last two: at once, and while it stays unread again after 5, 10, 20, then 30 s, four times in
any minute at most. Between those it is asked at every poll as a routine read. A read refused before it was sent is no
try; one cut off between two pages is, and so is one that is answered and not understood. A 429's cool-down does not
hold these reads back; a list that answers 5xx has its own pause, which does. Each page of 500 orders is a call: a list
of more than some 18 pages cannot be read while no routine call comes free, and each try then takes the protective calls
down to the last two (a named limit; a day's list is one or two pages). The other reads that can hold a trade after a
restart are as they were: the read of a stock entry's own stop (FX-1; no option has one) and the whole views that FX-4
counts when the list stays dead wait for a routine call.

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
  The stop covers the lots meanwhile (an option's stop is a day order: until the close), and the trade is sold within
  seconds once the cancel lands. `FLATTEN_NOT_FLAT` rings when a close of the gateway's own has waited 300 s
  ([quiet-hours.md](quiet-hours.md)); no page names an engine's exit that waits.
- **A named limit: no view at all.** While the open orders or the positions cannot be read nothing is closed and nothing
  is disarmed for a stop that was never confirmed (F7): no sell goes out on a view that is not there. `NO_KNOWN_STOP`
  rings about 62 s after the fill.
- **A restart while the entry's own stop has sold lots without a price (FX-11).** The stock trade is held until the broker
  tells how many that stop sold (FX-1), not for how much. Those lots are sold from then on (FP-1); the rest is closed, or
  gets its stop, at once. While the count itself is not known the trade stays held: nothing is sold and no stop is sent.
- **A named limit: a restart with the order list and the lookups by id both dead.** The trade is held for the list
  first (FX-4) and only then do the views count that show its stop gone: a stop rests again after about 272 s.
  `NO_STOP_ORDER_UNKNOWN` is paged after 8 s and `NO_KNOWN_STOP` after 58 s.
- **A named limit: a read of a stock trade's entry that the broker refuses.** After a restart it holds that trade without
  a time limit (FX-1), as does an answer that shows no such order: no exit, no kill 3, no new stop, while a stop that
  rests stays. A read that is refused (a `401`, `403` or `422`, not one without an answer) is asked at every poll for
  10 s, then once in 30 s for that order, so that several held trades leave the calls another trade's stop or close
  needs; an answer is taken up within 30 s. What is seen is `ORDER_LIST_UNREADABLE` at once, which names no trade, and
  for a trade with no stop resting `NO_STOP_ORDER_UNKNOWN` at about two minutes and `NO_KNOWN_STOP` at 60 s. The 10 s at every poll still cost something: with two or three trades held, a stop another trade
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

### A trade may have more than one stop

After a lost sell of a part two stops rest. Every stop is known from the trade's own protect legs and from the broker's
lists, and before any sell (an exit, a flatten, a kill, a stop move) each one is confirmed ended by its own order's
answer or by its row in the order history. A 404 or a missing row confirms nothing (but for
a stock buy's own stop: it has no order here, so a 404 with the stop not listed is paged `PROTECT_MISSING`). When no answer tells a stop's end,
it is taken as ended by the views alone: two fresh ones in a row that show every lot held and free, if this gateway
asked for its cancel and the broker answered that, or its own last lookup answered 404; else views that agree for 30 s
(so also when the answer to the cancel was lost: it may never have arrived, LO-15). Until then nothing is sold.

A stop that filled looks the same in the views when the account also holds a lot no trade owns: that lot stands in for
the one sold. So the lots no trade owns are counted while the stop is still listed, and once there are fewer of them the
views no longer end it: its own answer or its row in the order history must. The same holds for a stop the broker took
that this process never saw listed while the account holds more lots than the books. Its lots can then be without a stop
for as long as neither is answered (`NO_STOP_ORDER_UNKNOWN`). One case is left: exactly one trade's worth of lots no
trade owns, a stop that filled and that this process never saw listed (a restart; or its send got no answer, and it
arrived and filled before the first whole view), and no answer about it. The views
then match the books and a stop is rested for a lot that is sold already. The count errs the other way too: a surplus
lot that one view shows by mistake while the stop is listed is remembered, and if the stop then ends and neither its
lookup nor the list answers, its lots are without a stop as long as that lasts (`NO_STOP_ORDER_UNKNOWN`).

A broker that shows a live stop in no list and answers no lookup of it, and says at the same time that its lot is free
(`qty_available`), cannot be told from one that never got the stop: a second stop goes out after about 22 s. A broker
that refuses a sell for lots held back refuses it; one that takes it can sell the lot twice.

When the broker refuses a stop or a sell because its lots are not free (403 with the text "uncovered
option", seen on 22 December 2026, or "insufficient qty available", which has no source of ours; the code
40310000 alone is not enough, other refusals carry it), and a stop of the trade has no known end, that stop holds the lots (LO-16). The
refusal is no failed protection and blocks no sell (but for the sell of a part of the trade, which counts as any other): it is not counted, the first stop is the trade's stop again, a 404 or a
cancel's answer from before counts no more, and nothing is sent beside it for 30 s. While no view shows it,
`NO_STOP_ORDER_UNKNOWN` is paged. With no such stop, or for any other refusal, it counts, and the fourth gives the
protection up. A cancel that lands just after such a refusal costs up to about 30 s without a stop when no lookup answers.

What has been read before a second stop goes out for a lot (`oms/manager.py`, `outbox/resolver.py`):

| Path | Read before it |
|---|---|
| `_protect`: the first stop's own order | it ended: `canceled`, `expired`, `rejected`. The only path that reads the end itself |
| `_lots_free`: the broker had taken the first stop, no lookup answers | two whole views in a row (`_watch_stops`) without it, with the lots held and free, and one of: our cancel answered, a 404 to its own lookup, 30 s of such views |
| `never_arrived`: its send got no answer, its lookups neither | the same two views, 20 s since the send, and the order history read without it |
| the resolver's sweep: its send got no answer, its lookups say 404 | 404s for 20 s and the order history asked; a history that could not be read does not hold it back |
| `_part_stops`, and the remainder of a partial exit | only for lots without a stop: a fresh view, or the confirmed cancel and a fresh position, that shows them free |

But for the first, the first stop may in truth still rest, have filled unseen, or still arrive. A broker that refuses a sell
of lots that are not free never sells more than was held then, in any order of events (LO-18). A named limit: one that
takes it can sell one lot too many, when the price goes through both stops before a poll reads the truth. That needs, for a
stop that rests or filled unseen, no answer to its lookups and the order history, open orders without it and positions that
call its lot held and free, all at once and for 30 s (two views after an answered cancel or a 404). For a late arrival it
needs a lost answer AND a landing after the second stop AND the broker not refusing it; the positions may all be true. The
first poll that reads the truth cancels the extra stop. The paper broker refused such a stop on 22 December 2026
(alpaca-facts.md, with what was not seen). It rests on one trade a contract too: the second stop of one trade could be
taken for the lots of another in the same contract that has no stop.

Two more named limits. An exit's sell that gets no answer and is not shown for 120 s is taken as lost and a second one goes
out. If the first arrives after the second has filled (tried at 124, 130, 160 and 300 s), a broker that takes a sell for a lot
not held sells one contract too many; one that refuses it never does. Which of the two the paper broker is once the
position is gone has not been seen. And while the stop's own lookups and the order list are both dead, exits and kill 3
wait for as long as that lasts: the stop rests on, and `EXIT_STOP_UNCONFIRMED` is paged.

A fill the broker tells without its price (LO-19) is a fill: an option's stop rests at once, for its level comes from the
intent. While no trade holds a lot the price is asked for in two polls, then every 30 s, by the order's id and in the order
list, until it is known, also for a trade that closed that day.

No price is asked for while any trade holds a lot, or has an entry that can still fill (FP-2): one that filled during such a
read had its stop only 14 s later. A read without an answer takes 13 s, and the rule for a lost lease store sizes its
cut-off by the slowest call of the last 120 s: after one such read, even seconds before the store was lost, it had no time
left to close anything. What the stream or a poll tells is booked at once as ever, and the minute to `FILL_PRICE_MISSING`
runs on.

An engine works its trade only with the entry's price, so the trade gets it from the positions of the same poll, with no
call (noted `ENTRY_PRICE_SHOWN`, no page): the average of the row, if the poll's own view came back whole, the row holds
exactly the trade's lots, none of them is sold, its price is above 0, and no other trade on that symbol is open or was
opened or closed that day. The order's own price takes its place when it is told (`ENTRY_PRICE_LATE`).

What a price decides, and what not. No stop, no sell and no quantity of an engine's trade uses the price of its entry. The
options engine makes no exit of its own without the entry's price. Where the positions row cannot give it either, the stop,
the close at 15:50, the expiry flatten and kill 3 of this service work all the same, for none of them reads it. Tests show
it, with a row whose price is 0 or left out, not with a missing row:
`test_lo19_the_price_comes_later_and_the_loss_counts[closed meanwhile]` for the stop,
`test_fp2_the_sessions_end_closes_a_trade_whose_entry_price_nobody_tells`,
`test_fp2_the_expiry_closes_a_trade_whose_entry_price_nobody_tells` and
`test_fp2_kill_3_closes_a_trade_whose_entry_price_nobody_tells`. No page tells that the entry's price is missing while its
lots are held. Beside the trade itself a price does decide: the room left in the engine's budget for its next entry (without
the price the entry's own limit counts, which is never less than what was paid), the two limits of an engine, the count of
bad stop fills, and whether entries are taken at all that day (`RESULT_UNKNOWN`). A delivered stock has no entry: its first
stop is set at 90% of the average in the positions row (without one it gets no stop: [reconcile.md](reconcile.md), section
4).

A named limit, how late a price can be: that of a sale, and that of an entry the row cannot give, is known only when the
stream or a poll tells it, or once no trade holds a lot or has an entry out any more; with trades that overlap that can be
the session's end, and when a lot is still held after the close, one kept overnight or delivered shares, it can be days.
Until then: no entry is taken when a trade of the day sold lots (`RESULT_UNKNOWN`), that trade counts as nothing in the two
limits of an engine, its stop's slippage is not judged, and the journal has no `fill` row of that order. So if the price of
an entry never comes, its buy has no `fill` row, also when the positions row gave the engine a price, and an automatic night
with that trade alone counts as one without a trade: the first night does not pass on it, and stays to be done.

An entry that ends without a fill (its time, a cancel) lets the price be asked for again at once; one the broker refused or
never had, when the resolver has settled it as absent, about three minutes after its send, but only while its lookups are
answered: with lookups that get no answer there is no upper bound. A named limit: until an entry has ended it holds back the
price of an older trade. Every entry has a time limit, 10 minutes at most; it takes longer only while the end of its cancel,
or whether the broker has it at all, is not known.

A named limit: a price read when nothing is held can still go unanswered, and for 120 s after it the rule for a lost store
has as little time for a trade that is entered then: measured, that trade is not closed by the rule, and keeps its stop. A
sale of the same day without its price takes no entry, so this is left to the price of an earlier day's sale, and to that
of an entry whose price the row gave: its trade is over and its result known, so the next entry is taken, while its order
is still asked for its own price every 30 s. The second needs an earlier trade of the same day, so it cannot happen with one
entry a night; the first can. Measured before this change was joined with the rest, not again since.

A filled quantity is a fact about lots, the price says nothing about them (FP-1). The lots a stop or a sell is told to have
sold leave the trade at once (`Trade.held`), also when the order is the stop the broker made with a stock's entry, and
whatever the positions still show: those are late, and no proof that the lots are held. No stop is rested and no sell is
sent for them; the lots not told as sold are stopped and sold as ever. The stream, a lookup or the answer to a send tells
the outbox first, and the trade at the next poll. So before a sell or a stop of a trade is decided, by whomever, what the
outbox knows is booked (DB-8): the two functions that send one begin with it, and the step that ends a stop finishes with
it, because it can learn that the stop had filled. 9,600 random nights: the change costs nothing there; they do not show its
gain. This does not hold for the stop the broker made with a stock's entry: it is no order of the outbox. A named limit:
when the send of a stop had no answer, the stop has filled and the positions show it, an exit stops at the positions first:
it sends nothing, is answered `"flat": false`, and pages `EXIT_POSITION_SHORTFALL`, which is false then, for no lot was
taken by hand; the next polls find the stop and close the trade. The sale itself is booked once, with its price. Until then
the trade's loss counts as nothing in an engine's two limits, so its result is unknown and no entry is taken
(`RESULT_UNKNOWN`), also after a restart, for the rest of that day if the price never comes. Closing orders are never held
back by it.

The price of the stop the broker made with a stock's entry is asked for like that of our own orders, and a price that comes
when the trade is closed is still booked on it. After a minute without it (`FILL_PRICE_WAIT`; while no trade holds a lot it
is asked once more right before) the trade is noted and paged once with `FILL_PRICE_MISSING`: sold, result unknown. A first
automatic night with such a trade does not pass; it is held, not a fault (`RESULT_UNKNOWN`,
[arming-refusals.md](runbooks/arming-refusals.md)). That bound ends the waiting for the price only: it never ends in a sell
or a stop for those lots. With lots left, `EXIT_STOP_UNCONFIRMED` and `FLATTEN_NOT_FLAT` are paged as ever.

A price told on a later day is still booked on its trade; the slippage of that stop is not judged any more, for each day judges
its own trades. On the same day it is judged one poll after `RESULT_UNKNOWN` has ended, so an entry can go out in between.
A result that never comes: the next day takes entries again, nobody has to clear anything. The limits of the
day and of the week do not miss it, for they go by the account's own equity. The two limits of an engine (`ENGINE_LOSS`,
`CORRELATED_LOSS`) go by its trades of the day, and miss it on that day, on which no entry is taken.

A named limit: a price that is never told rings nobody at night. `FILL_PRICE_MISSING` is silent in the quiet hours, for the
lots are sold and nothing is to be done for them before the morning.

A named limit: the cost of asking. While no trade holds a lot, each order whose price is missing takes about two calls a
minute, on later days too, and none of them is a protective call. About three such orders at a time fit beside the poll's
own reads; from about four or five on some of the views of the account are refused. This was worked out from the code, not
measured.

A named limit: going back to an older version. One from before this rule does not know that lots sold without a price are
sold: it counts them as held, and may rest a stop or send a sell for them. So go back only when no trade is open, or when no
sale is without its price.

A named limit: an order whose first part was told with a price and whose rest was told without one. All its lots are sold at
once, but the rest is booked with the price known then, and a later average is not taken over: the booked result can be off by
the difference. The limits of the day and of the week are not, for they go by the account's equity.

A named limit: a sale the broker told without a price and later takes back, in whole or in part. What was once told as sold
stays sold here, for a lower answer may be a late one, and a second sale is worse. If the broker still holds the lots, this
service neither sells them nor stops them again, neither an option nor a stock, whose own stop it even cancels as an order of a
closed trade: the lots are bare, and nobody sells them. `UNKNOWN_POSITION` is paged, which rings at night too, the service
disarms, and the lots must be sold by hand at the broker. The owner has accepted this gap for paper trading with one
contract.

A named limit, stocks only: the cancel of the rest of a part-filled buy comes too late, and the stop the broker made with
the buy sells at once. That sale is not booked: the trade stays open with nothing held at the broker, and kill 3 does not
close it. No engine that trades shares is switched on before this is cured.

A named limit, more than one contract: a part of the buy is filled and sold while the cancel of the rest never lands. The
trade closes and says flat, which is true of what is held. If the rest is bought later nobody owns it: it has no stop,
`UNKNOWN_POSITION` is paged and the service disarms. One contract cannot be filled in part.

A named limit: the process ends before that fill has its stop, the next one starts, and the broker answers neither the
order list nor any lookup. The fill is known, but a stop or a sell of the process before may be out unseen, so for the
120 s of a lost order's window nothing is sent for the trade: no stop, and no sell by an exit, kill 3, the session's end or
the rule for a lost store. The first stop rests after at most 124 s (2 s without a restart). `ORDER_LIST_UNREADABLE` is told
at the first poll, `LATCH_UNPROTECTED` rings after 4 s and `NO_KNOWN_STOP` after 62 s. Once the list is read, a close that
was asked goes out at once.

A trade that closes leaves no order behind. A sell settled as lost can still arrive and fill; the stop that rests by
then, or a later sell, would sell lots nobody holds. Each is cancelled and confirmed ended as above, after 4, 4, 10 and
then every 15 s, until it is, and looked up twice a try at most. `ORDER_LEFT_BY_CLOSED_TRADE`
is paged at the first try after 20 s, so after about 34 s, once a trade in each process.

`NO_STOP_ORDER_UNKNOWN` is paged once a trade in each process when, for 20 s, lots are held and no sell works on them while the cancel of
their stop is out and unconfirmed, while nothing tells whether the rest of a part-filled purchase has ended, or while
the only sell cannot fill any more in this session (`done_for_day`, `calculated`). It is only a page: no order follows
from it. Not covered: a process that restarts while the cancel is pending does not page it.

A sell or stop whose end only the order list told is read by its own id every 30 s until one answer comes, and a fill the
list left out is booked then. That is kept in memory only: after a restart such a sell is not read again, and a fill the
list left out shows as `POSITION_SHORTFALL` until the owner settles it.

### How long lots can be without a stop or a sell

Measured with the broker double and the real adapter's reads, every other answer good. A longer fault lasts longer.

| What fails | Without a stop or a sell | Page |
|---|---|---|
| a stop ended or an entry filled, its lookups dead or refused | 2 to 4 s (the order history tells) | none, or `PROTECT_MISSING` |
| an entry filled, its lookup by the broker's id answers 404 (V3-1) | up to 46 s | `UNKNOWN_POSITION`, `DISARMED_RECONCILE_MISMATCH` |
| a stop's cancel for an exit is out and answered, then its lookups die | up to 16 s | none, or `EXIT_STOP_UNCONFIRMED` |
| the same, the cancel landed but its answer was lost (LO-15) | up to 40 s | `NO_STOP_ORDER_UNKNOWN` |
| the same, and the open orders unread too, or the broker leaves the cancel pending | while it lasts | `NO_STOP_ORDER_UNKNOWN` after 22 to 30 s |
| a stop's send was lost and never arrived, lookups dead | 20 s; 30 s when they answer 404 | `ORDER_OUTCOME_UNKNOWN`, `PROTECT_MISSING` |
| a sell's send was lost and never arrived | about 120 s, up to 129 s after a crash (the window above) | `ORDER_OUTCOME_UNKNOWN` |
| an entry filled in part, its lookups dead, 404 or 429 | up to 8 s (the order list shows the rest ended) | none |
| the same, and the order list unread, or without its end | while it lasts: the rest may still fill, so no stop is rested on a guess; past 15 s a sell is offered for seconds at a time | `NO_STOP_ORDER_UNKNOWN` after 12 to 26 s, `PROTECT_FAILED_CLOSING` |
| one lot, its entry filled, and the account alone unread since before the fill (FV-1) | up to about 32 s | `BROKER_VIEW_STALE` after about 32 s |
| the same, and the positions or the open orders alone unread | while it lasts, and one poll more | `BROKER_VIEW_STALE` after about 32 s, `BROKER_UNREACHABLE` after about 64 s |
| more than one lot, every lot known to have filled sold again while the entry is not known to have ended | not cured: a lot that fills after that has no stop until the entry's end is known | not measured |
| no call left in any window when a stop's cancel lands late | up to 12 s | `BROKER_VIEW_STALE` |
| the order lookups and the open orders both unread | while it lasts | `BROKER_VIEW_STALE` |
| the only sell reads `done_for_day` or `calculated` | while it lasts | `NO_STOP_ORDER_UNKNOWN` after 20 to 30 s |
| a stop ended, and its lookups and the order history both unread | 32 s, if the views agree; while it lasts, if a lot no trade owns is missing or the stop ended before a restart beside one | `NO_STOP_ORDER_UNKNOWN` |
| no lot no trade owns, two held, one sold by the stop at its cancel, its lookups 404 and the order list dead | 114 to 116 s | not measured |
| the broker refuses every stop, then every sell | while it lasts | `PROTECT_FAILED_CLOSING`, `LATCH_UNPROTECTED` |
