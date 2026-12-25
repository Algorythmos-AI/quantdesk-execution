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
| the resolver's sweep: its send got no answer, its lookups say 404 | 404s for 20 s and the order history asked (a history that could not be read does not hold it back), then two whole views in a row that show the lots held and free (LO-21) |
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

A stop settled as never arrived by 404s may rest all the same (LO-21). While the position says its lots are taken, no second
one goes out and nothing counts as a failed protection; it is asked again with every view, and `NO_STOP_ORDER_UNKNOWN` is
paged after 20 s of that. The price: a position that goes on calling the lots of a stop that really never arrived taken
keeps them without one that much longer. Measured from the send, a poll every 2 s: 32 s with a lag of up to 20 s (as
before), 44, 64 and 124 s with one of 40, 60 and 120 s (before: 32 s each).

A fill the broker tells without its price (LO-19) is a fill: an option's stop rests at once, for its level comes from the
intent. The price is asked for in two polls, then every 30 s, by the order's id and in the order list, until it is known, also
for a trade that closed that day. Until then the trade's loss counts as nothing in the loss limits, and a sale without a
price is not booked.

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
| one lot, its entry filled, and the account, the positions or the open orders alone unread since before the fill | while it lasts, and one poll more | `BROKER_VIEW_STALE` after about 32 s, `BROKER_UNREACHABLE` after about 64 s |
| more than one lot, every lot known to have filled sold again while the entry is not known to have ended | not cured: a lot that fills after that has no stop until the entry's end is known | not measured |
| no call left in any window when a stop's cancel lands late | up to 12 s | `BROKER_VIEW_STALE` |
| the order lookups and the open orders both unread | while it lasts | `BROKER_VIEW_STALE` |
| the only sell reads `done_for_day` or `calculated` | while it lasts | `NO_STOP_ORDER_UNKNOWN` after 20 to 30 s |
| a stop ended, and its lookups and the order history both unread | 32 s, if the views agree; while it lasts, if a lot no trade owns is missing or the stop ended before a restart beside one | `NO_STOP_ORDER_UNKNOWN` |
| no lot no trade owns, two held, one sold by the stop at its cancel, its lookups 404 and the order list dead | 114 to 116 s | not measured |
| the broker refuses every stop, then every sell | while it lasts | `PROTECT_FAILED_CLOSING`, `LATCH_UNPROTECTED` |
