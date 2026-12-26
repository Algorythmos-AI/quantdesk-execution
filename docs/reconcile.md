# Reconciliation

The broker is the source of truth. These reconciliations run.

## 1. At arming and on every poll (`reconcile/poll.py`)

Inputs: the broker's positions and open orders (read fresh every poll), the outbox's legs, the trades.

| Finding | Meaning | Action | Blocks entries |
|---|---|---|---|
| `UNKNOWN_POSITION` | a position no trade holds, or more than the trades hold | page; never adopted, never sold (C5) | yes, and disarms |
| `POSITION_SHORTFALL` | the account holds less than the trades' own fills | page; exits sell only the trade's own lots and refuse when the account holds fewer | yes, and disarms |
| `SHORT_POSITION` | a short position | page | yes, and disarms |
| `UNKNOWN_ORDER` | a working order neither ours by id prefix nor an OTO leg of ours by `group_id` | page; left alone | yes, and disarms |
| `UNKNOWN_LEG_EVIDENCE` | an order with one of our client ids whose terms differ from what the outbox sent (H3) | page | yes, and disarms |
| `STRAY_ORDER_CANCELLED` | one of our buys the outbox does not know | cancelled | no |
| `EXCESS_SELLS_CANCELLED` | our resting sells exceed the position (they could open a short) | the newest are cancelled | no |

A position finding (`UNKNOWN_POSITION`, `POSITION_SHORTFALL`, `SHORT_POSITION`) pages and disarms only when **two
consecutive views showed it on the same symbol** (R1): one positions read lagging a fill is not a mismatch, and nor
is the same kind of finding on another symbol at the next view (A, then B, then A confirms nothing; A at two views in
a row does, whatever else the second one holds). Seen once, it is listed as `<CODE>_UNCONFIRMED` and the view is
already not clean, so entries are refused from the first sighting. A poll whose broker read failed reconciles nothing
and keeps what the last view held.

A finding that moves from symbol to symbol, or comes and goes, is bounded (R1, `R1_VIEWS_IN_A_ROW` = 5): the fifth
reconciled view that holds a position finding, on any symbol, confirmed or not, confirms the findings of that view;
they are paged and disarm exactly as the same symbol at two views does, and so does every finding view after it. It
is then not a read that lags, and it is not left unconfirmed with nobody paged. A view with no position finding does
**not** start the count again (G-1): findings that go A, B, clean and repeat are confirmed at their fifth finding
view, and so is one that shows on a single symbol at every other view. The count starts again only after five views
in a row with no position finding. A poll whose read failed neither counts nor starts anything again. By design, two
different symbols that show a finding for one view each are not confirmed at once.

A named limit, not new: positions that still show a sold lot at two views in a row, some 3 s after the sale with a poll
every 2 s, are `UNKNOWN_POSITION`, for the trade has closed and no trade holds the lot: paged, and the gateway disarms.
Nothing is sold for it.

An order with one of our client ids seen in the open-orders list is applied to its leg: a fill after ABSENT is
booked once and the trade is protected (C1). Missing protection is not a reconcile finding: every poll's `protect()`
re-rests a missing stop (#716) and pages `PROTECT_MISSING`. A stop whose cancel a stop move asked is marked on the
trade (`stop_move_cancel`, in the trade's file): its end is that cancel landing, not a missing stop, also when the
cancel was taken as lost at 180 s (`STOP_CANCEL_NOT_LANDED`) and lands in the poll after. The mark goes when the stop
rests again, when the trade closes, or when a later poll of the same process reads that stop still resting with no
new cancel asked; a stop that ends after that is paged as missing. A process started while such a cancel is out keeps
the mark until one of the first two.

A resting stop of the wrong size is cancelled, confirmed and rested anew by the same `protect()`. When the broker
does not take that cancel, nothing is read to confirm it and what was held for the resize goes back; the next try
waits 5 s, then twice as long each time, 60 s at most (`STOP_RESIZE_DEFERRED`, noted once); 15 s at most while the
stop covers fewer lots than held, which is also paged once as a warning (`STOP_UNDERSIZED`) and resolved when the stop
reads at the right size or the trade closes. The wait starts from 5 s again whenever the stop reads at the right size.
One case adds a stop instead: a sell of a part lost in a crash (`docs/state-machine.md`, ABSENT). The other lots' stop is
not cancelled, a second one rests for the lots without one, and `stop_order_ids` lists both until an exit, a flatten or
a stop move cancels them.

Arming requires a clean reconciliation (`RECONCILE_UNCLEAN` refuses it), a verified journal chain, no end-of-day
block, the contracts lock, the lease and calendar coverage.

## 2. End of day, 16:45 New York (`eod-reconcile`, `reconcile/eod.py`)

For the session date: every fill quantity the journal recorded (the outbox's legs, and OTO stop legs recorded on
trades), summed per broker order id, against the broker's FILL activities (`/v2/account/activities/FILL?date=`,
paged) summed per order id. Any difference either way writes `/data/reconcile_block.json`, pages
`RECONCILE_MISMATCH` and exits 3. The block refuses the next arming until the owner has looked and removed it (and the
postmortem is written, plan section 9). The job also records the day's P&L (equity - last_equity) for the week latch.

Fills that agree do not make a clean night (EODF). The same run reads the broker's positions and counts the gateway's
own open trades. From the session's close on (13:00 on a half day), a position still held or a trade still open is
`EOD_NOT_FLAT`: paged once, exit 3, and the next arming refused by the same `/data/reconcile_block.json` (`{"date",
"mismatches": 0, "code": "EOD_NOT_FLAT"}`; a block already there is left as it is). So is an order of ours still open
at the broker (below). That is decided, the block written and the page sent, before the fills, the cash flows, the
option events and the day's figures are read, and nothing that fails after it takes them away. The open orders are
read before it only when the positions and the trades show nothing open. The day, and whether the session has closed, are those of
the run's start, and so is the file's `ran_at`: midnight during a read changes nothing. When several things are true,
the first row that applies is the outcome:

| What the run found | Code | Exit | Block |
|---|---|---|---|
| the fills were read and disagree | `RECONCILE_MISMATCH` | 3 | written (over a not-flat one) |
| something held, or a trade or an order of ours open, after the close | `EOD_NOT_FLAT` | 3 | written, unless one is there |
| the fills or the account could not be read, or the key opened another account | `EOD_RECONCILE_BROKER_UNREADABLE` | 1 | none |
| something held, or a trade or an order of ours open, before the close | `EOD_RECONCILE_FAILED` | 3 | none, and no page for it |
| the positions could not be read, or not whole | `EOD_POSITIONS_UNREADABLE` | 1 | none |
| the day's record could not be made, on a flat night or before the close | `EOD_RECONCILE_FAILED` | 1, the error is raised | none, and no page |
| none of these | `OK` | 0 | none |

The outcome is one code, but the owner is told of everything that is true: a row that applies is paged by its code
unless the table says no page, also when an earlier row is the outcome (a mismatch on a night not flat pages both, and
the result file then carries `"not_flat": true` beside the mismatch's code). Two more pages leave the outcome
unchanged: `EOD_BLOCK_UNWRITTEN` (a block was owed and could not be written: **nothing refuses the next arming**, so
the owner must not arm; the result file then carries `"block_unwritten": true`) and `EOD_RECONCILE_FAILED` (a part of
the day's record, its P&L or its deliveries, is missing).

A run before the close can end `OK` on a flat account, and a later run that dies leaves that file as it was: a reader
of the night's result counts it only when its `ran_at` is at or after 16:00 New York of that session.

**The account.** The job is a new process and has verified nothing, so it first reads the account and puts it to the
owner's policy, by the same check as the service's start (QD-DEC-0005). When the key opened another account nothing of
it is read or judged, and the policy's codes are paged too; a trade of our own that is still open is `EOD_NOT_FLAT` all
the same. An account that could not be read is asked once more after the fills; until a read of it passes the run is
never `OK`, what the key shows as held is still held, and an empty positions list closes no trade.

**A fill** whose quantity is missing, no number, not whole or not above zero makes the fills unreadable: it is neither
dropped nor cut to a whole number.

**Held** is any quantity but zero: a short and a fraction of a share included, a row of zero not. A row that is not an
object, or whose quantity does not read as a number, is a positions read that failed, never "nothing held"; what the
other rows show is still held.

**Open** is every trade `entering`, `open`, `exiting` or `absent`, of any day and any engine, but one: an entry that
never reached the broker stays `absent` for good, and stops counting once the positions were read whole and show none
of its contract, nothing of it filled or was sold, and one of these holds:

- the broker answered the send with a refusal: 400, 401, 403 (`insufficient buying power` for one) or 422. The
  journal keeps it (the raw of the leg's `broker_response`), since this job is another process, and the list is asked
  again when the journal is read. Such an entry costs no night;
- the 8 hours its order is still looked for (`LATE_WATCH`, `outbox/resolver.py`) are over. After a timeout, a 5xx or
  any other 4xx (a 409 can speak of an order that is there) the night of that entry is therefore still
  `EOD_NOT_FLAT`; the next ones are not.

Either way the broker's open orders must have been read, every row naming its client order id, and hold no order of
the entry's that may still fill (one that is `done_for_day` may). A refused order can have been placed after all: found
working, or the open orders not read, the trade is open and the night `EOD_NOT_FLAT`. It can also have been filled
between the two reads, so before such an entry is let go the positions are read once more, after the open orders:
something held, or that read failed or not whole (paged as `EOD_POSITIONS_UNREADABLE` too), and the night is
`EOD_NOT_FLAT`.

**An order of ours still open at the broker** is `EOD_NOT_FLAT` whatever we hold of it: every open order that may
still fill and whose client order id is in the journal counts, its leg refused, its trade aborted or closed, or the
trade's file gone. One the list still shows but that is filled completely does not, when our own leg in the journal
knows that whole fill too: nothing of it is left to fill. A full fill the leg does not know (refused, never answered,
filled in part) is news, and counts: what it bought may not be in the positions, or in the fills, yet. On an ordinary
night the leg always knows: a trade counts its shares by its legs' fills, so the entry and the sells of a closed one
are in the journal. Filled in part, or with a quantity that is missing, zero or not a whole number, it counts. An
entry answered `client_order_id must be unique` and not found when it was looked for is one: its leg is refused and
its trade aborted, and its order can be working all the same.

A fill of such an entry that shows up is a mismatch like any other.

The limits: an open order whose client order id is not in the journal is counted in `orphans` and blocks nothing.
When the open orders cannot be read, or a row of them names no client order id, and no absent entry is there, an
order of ours among them is not seen: the outcome is what the rest says. On a night with a refused entry, the second
look at the positions failing twice makes the night `EOD_NOT_FLAT`, and its block costs the next night. A run by hand
from 16:00 on that ends `OK` stands as the night's result when the 16:45 run is then missed.

**A second try.** The account, the positions, the open orders and the fills are each asked once more, 2 s later, when
no answer came: any fault of the transport (a timeout, no connection, a connection dropped, a proxy that refuses), a
5xx or a 429 (whatever its `Retry-After`). A refusal (401, 403 and the like) and an answer that cannot be used are
never asked again; the cash flows and the option events are asked once. An earlier read's back-off or cool-down does
not keep a later one from being asked.

Every call has the usual limits, 3.05 s to connect and 10 s to answer, and no second try begins later than 110 s after
the run's start. The slowest run measured, every call at its limits, takes 164.6 s: the account, the positions, the
open orders and the positions again each answered at the second try, then the fills, the account again, the cash flows
and the option events. That is with each list on one page; every further page is one more call. The job may take 600 s.

The cash flows, the option events, the day's P&L and the deliveries are done whatever the outcome, unless the fills or
the account could not be read. An option delivery held for the owner (section 4) is a position too: a night that ends
holding one is `EOD_NOT_FLAT`, and the next arming is refused while the owner has not removed the block. Its stop and
the owner's close need no arming.

The positions the night is judged by are read from the broker by this run (`broker.positions()`), never taken from
what a gateway holds in memory: when the broker cannot be read a gateway keeps its last good view and goes on
answering from it, so an old "flat" would read as flat. The open orders are read by this run too
(`broker.open_orders()`), once, for the orphan count, for an order of ours still open and for an entry given up as
absent: when they alone cannot be read the count is null, and the outcome of a night with no such entry is not changed
by it. The positions are read a second time only to let such an entry go.

## 3. Expiry day (H8)

All measured back from the session's close, so a half day moves them too (a 16:00 close gives the times below; a
13:00 close gives 11:30, 11:45, 11:55): **14:30** no option openings; **14:45** options expiring today are flattened;
**14:55** the gateway itself sends do-not-exercise for anything still held, and the `expiry-sweep` job (14:55, and 11:55
for half days) is the backstop. Alpaca asks for DNE before 15:00 ET. A list of positions that does not come, or comes
with a row that cannot be read, is a failed try (`DNE_SWEEP_BROKER_UNREADABLE`, tried again for two minutes, then
`DNE_SWEEP_FAILED`); what it does show and our own trades with lots held are instructed all the same (DNE-1), a refused
one again after ten seconds. The list is a routine call and may be refused by our own call budget while a close is tried
again and again; the instruction is a protective one. Limit: with just the calls one close needs left, it takes one of
them, and a close asked right after goes out under a minute later, its stop resting until then. Limit: an instruction
the broker refuses or loses is only paged; whether an instructed contract can still be sold its pages do not say.

## 4. Option deliveries (E14): protected, sold by the owner, at the session's end, or when no stop can be rested

Exercises and assignments are non-trade activities (OPEXC, OPASN, OPEXP and the paired stock OPTRD), never stream
events, and Alpaca may post them the next morning. Two jobs read them: **16:45** (`eod-reconcile`, the session's own)
and **07:00** New York (`deliveries-read`, the previous session's, from the calendar). Each stock delivery is recorded
in `/data/deliveries.json` under its own id, `dlv-YYYYMMDD-nnnn` (`{id: {symbol, qty, date}}`), and paged
`OPTION_DELIVERY`. From then on a recorded delivery is a known position (not `UNKNOWN_POSITION`) held by an internal
trade (engine `execution`). The page rings in the quiet hours, and lots of a delivery that no known stop covers for a
minute of a session ring too (`NO_KNOWN_STOP`, [quiet-hours.md](quiet-hours.md)).

The gateway rests a plain protective stop on it. No engine and no kill sells it, but **the gateway itself does in two
cases**, as with every trade: before the close (`_session_rules`, `SESSION_END`), and when its stop cannot be rested
(`_give_up`, `PROTECT_FAILED`, paged `PROTECT_FAILED_CLOSING`). Whether it should stay overnight instead is a question for
the owner. A trade opened when the account held more shares than were recorded holds and sells those too. Otherwise it
waits for the owner:

- the owner's `close_delivery` control appears in `GET /control/state` as `close_deliveries`:
  `[{"seq", "hash", "engine": "execution", "symbol_ref": "<delivery id>", "qty", "ts"}]`;
- requests are handled in `seq` order, each once: the highest `seq` acted on is journalled (`intent_received` with
  `raw {"close_delivery_seq": n}`), so a restart never acts on one twice;
- only the referenced delivery is sold, at most `qty` and never more than it holds, with a collared limit (never at
  market), and only while the symbol's halt state is `trading` (otherwise the request waits, in order), and with the lease
  store lost only while a sell may still go (`docs/kill-states.md`, DB-3: it waits until the lease is
  renewed), and never by a process that holds no lease. A request that is tried and held back counts as acted on, whatever
  held it back: nothing is sold, there is no page, and it is not tried again. The delivery keeps its stop, or gets a new
  one once the old one's cancel is confirmed. The owner looks and asks again;
- a request naming no recorded delivery is journalled `NO_SUCH_DELIVERY` and skipped.

One trade holds every open delivery of its stock. Once that trade has sold them (its stop, the owner's request, the
gateway's own close) they are closed at once, whatever the positions still show: that read can be older than the sale, or lag
it, and a trade opened from it would rest a stop for shares that are gone, which a broker that lends stock takes as a
short sale. A read that lags past a second view, or shares that remain, are `UNKNOWN_POSITION`: paged, disarmed, nothing
sent, and **shares that do remain have no stop** until the owner acts.

A delivery the trade holds is counted once, by the trade, so shares beyond the deliveries are `UNKNOWN_POSITION` too.
One gap stays: after a part of a delivery was sold, by the owner's request or by its stop filled in part, up to as many
other shares as that part are not reported (40 of 100 sold: 40 more shares are silent, the 41st pages). When a delivery was sold today (the New York day), the stop of the next one of that stock is for the
recorded shares only; after an earlier sale, as with none, it is for all the account holds of it. A sale whose time
cannot be read counts as today's.

A named limit: a delivery is sized from the poll's positions. A sale of the engine's own shares of that symbol that these do
not show yet is counted with it. No engine that trades shares is switched on before this is cured.

A named limit: a delivered stock whose positions row has no price gets no stop: the send fails here at every poll,
`DELIVERY_PROTECTED` is paged all the same, `LATCH_UNPROTECTED` rings and the service disarms within seconds. The shares
stay without a stop until the close at 15:50 sells them. No engine that trades shares is switched on before this is cured.

A short delivery is paged for the owner and not touched.

## 5. Deposits and withdrawals (E24)

Cash movements are not P&L. The day latch subtracts today's deposits less withdrawals (`CSD`, `CSW` activities), read
once at arming (unreadable: no adjustment, paged `CASH_FLOWS_UNREADABLE`). A restart loses that figure, so it is read
again before the journalled arming is restored or its limits are judged (FF-2). While it cannot be read then, that
arming is not restored and nothing is judged by it, `CASH_FLOWS_UNREADABLE` is paged and stands in `entries_off_codes`,
and it is asked for again at every poll; no figure is made up. The 16:45 job reads the movements again before it
records the day's P&L for the week latch. A movement made during the session is seen only by the evening job: do not
move cash while armed.

## Excess sells (E4)

An excess sell is cancelled only when **two consecutive polls** saw it, and then only after **one fresh positions read
and one fresh open-orders read** still show the excess: a positions read lagging a fill never cancels a live stop.
The OTO leg of an entry still working at the broker (same `group_id` as a live entry leg) is never cancelled as excess:
its own trade's fills are the truth. Open orders are read before positions in every poll for the same reason.

## An entry no lookup answers for

With the trade stream down and no answer to lookups of single orders, the fill of an option's entry would never be
known and its lots would have no stop. After two polls in a row without an answer the entry is looked for in the
broker's order list, by our own order id with the same terms (`ENTRY_FROM_ORDER_LIST`): at most one read a poll for
every entry, then 5, 10, 20 and 30 s apart (four in any minute at most), counted in the call budget. What the list says
is booked as a lookup's answer would be, once. A position is never taken for a fill. A list that cannot be read says
nothing: `NO_STOP_ORDER_UNKNOWN` is paged at its second failed read, there is no stop, and it is asked again.
A sell that has left the open orders and that no lookup answers for is looked for in the same reads of the list, and its
lots without a stop are paged while neither tells its end (V3-6), from the second read
of the list that shows it without an end. When only the list told the end of a sell of a part,
its lots get a second stop: the other lots' stop is not cancelled, since no lookup would confirm that. A sell whose
send timed out is settled by the same rule as one lost in a crash.
A stock's entry is not looked for: its stop is a leg of it and rests at the broker without this gateway.

## An answer about an order with a field missing

The answer to a send, and a read of one order, must say an `id` and a status (texts), and `filled_qty` (a number, 0 or
more); the answer to a send and the read by our own id also `qty` (a number above 0). One that does not is no order: the
send's outcome is unknown and the order is looked up by our own id; a read says nothing, like one that never came. The read
by the broker's id does not ask for `qty`: a close needs from it only how the stop ended. Each line below comes from a run
of an entry, a stop and an exit with the field missing, then null, for as long as the run lasted, and of a stock's entry,
whose stop is a leg of it, with a kill after it. "Same" is the same end as with the whole answer.

| Field | The answer to a send | The read by our own id, the send's answer lost | The read by the broker's id |
| --- | --- | --- | --- |
| `id` | no order: looked up, same | no order: says nothing | says nothing |
| `client_order_id` | `BROKER_ACK_TERMS_DIFFER`; the order is followed as usual | says nothing | same |
| `symbol`, `type`, `limit_price` | `BROKER_ACK_TERMS_DIFFER`; followed as usual | other terms: says nothing | same |
| `stop_price` | of a stop: `BROKER_ACK_TERMS_DIFFER`; it is the trade's stop all the same | same | same |
| `side` | read as a sell: same for an exit or a stop, `BROKER_ACK_TERMS_DIFFER` for an entry | read as a sell: says nothing of an entry, same for an exit | same |
| `qty` | no order: looked up, same. Before, a sell's answer without it paged `BROKER_ACK_TERMS_DIFFER` each time; `UNKNOWN_POSITION` and the disarm came only when the positions showed the sold lot too long (3 s in the runs), and late positions alone can bring them with a whole answer too | no order: says nothing | same; `NO_KNOWN_STOP` is paged too when the open orders leave the resting stop out as well |
| `filled_qty` | no order: looked up, same | no order: says nothing | no order: says nothing |
| `status` | no order: looked up, same. A text nobody knows is an order that may still fill | no order: says nothing | no order: says nothing |
| `filled_avg_price` | empty in every answer of the runs: nothing had filled yet | as in the answer to a send | booked without a price, a true state (FP-2): `FILL_PRICE_MISSING` for a stock, same for an option |
| `order_class`, `submitted_at` | same | same | same |
| `group_id`, `group_role` | same (a stock's entry; an option's has none) | same | same |
| `legs` | empty in the runs | empty in the runs | of a stock's entry: its stop rests but is not known as the trade's (`UNPROTECTED_NO_ROOM`, `LATCH_UNPROTECTED`, disarmed), and a kill does not sell the shares |

"Says nothing" by our own id: an exit has sold once, and the trade stays open in the books until a lookup is good or the
stream tells the fill (`ORDER_OUTCOME_UNKNOWN`, `POSITION_SHORTFALL`, disarmed); an entry is answered `unknown` and gets its
stop. By the broker's id: before the stop's cancel, the exit is answered not flat, a kill does not sell
(`EXIT_STOP_UNCONFIRMED`), and the stop stays resting until the read is good; after it, the close goes on.

An order for an amount of money has `notional` and no `qty`. This service sends none; asked for by our own id, it is no order.

The open orders do not ask for these fields, and the trade stream asks for three of them. An entry that fills:

- the open orders, `status` missing: the stop rests, and `NO_KNOWN_STOP` is paged though it does. `qty` missing: that
  page, `UNKNOWN_LEG_EVIDENCE` and disarmed. `filled_qty` missing: same. `side` missing: an entry still working is
  taken for a sell too many and cancelled (`EXCESS_SELLS_CANCELLED`, disarmed). `submitted_at` missing from the first
  row of an option's stop on: the stop counts as one that came too late, and the trade is closed (`LATCH_UNPROTECTED`,
  `PROTECT_FAILED_CLOSING`, disarmed): sold once, or without a buyer stop and sell in turn. A stock's stop without
  `group_id`: `UNKNOWN_ORDER`, disarmed; without `symbol`: `EXCESS_SELLS_CANCELLED`, disarmed, the stop rests, and a
  kill does not sell the shares.
- a message of the stream whose order does not say `status`, `qty` or `filled_qty`: dropped as if it never came, and
  the next poll reads the truth. It is not remembered, so a whole message with its execution id is still taken; one
  log line (`stream_update_dropped`) has the names of the fields and nothing else, and nothing is paged. A night in
  which no message is whole, with the stream counted as up, is the night of a stream that says nothing: the same
  sells, pages and seconds without a stop. `symbol`, `side`, `type` or our own id missing, or `limit_price` null: not
  dropped, other terms, so the fill is not booked until the entry's time is over, and the lot has no stop for all of it
  (58 s with an entry of 60 s, 114 to 117 s with one of 120 s; disarmed). After that the lot got its stop; in one run
  with 120 s the trade was closed instead.

## When the broker cannot be read (D5, E8)

Every read to an unreachable or 5xx broker backs off per endpoint, 2 s doubling to 60 s, and each failed attempt
counts against the budget. One order looked up by its broker id has a pause of its own (C3-P): it holds back neither
the lists nor another order, is no outage while the lists answer, and for a stop or a sell never lasts longer than 2 s
(8 s while no routine call is left). A lookup by our own order id has a pause of its own in the same way (LO-3).
In one poll nothing more is looked up by id after the first that got no answer, and orders kept waiting go first in the
next (`oms/turns.py`). An outage longer than 60 s pages `BROKER_UNREACHABLE` once (resolved when reads come back).
Entries are refused meanwhile (`BROKER_VIEW_STALE`); exits are accepted while the last view, or the open orders
and positions read for the closes, are under 30 s old, and refused `BROKER_UNREADABLE` otherwise (a re-post of that exit is run again, docs/engine-api.md); stops already
resting at the broker protect meanwhile.

**A view that fails for another reason than the call budget (FV-1), the account alone for example.** With a trade open the
open orders and the positions are read as they are on a full call budget (LO-4): once what is held is 30 s old, both, as
priority calls, and at most once in 30 s, also after a try that failed, so that a broker that answers nothing costs one
time-out more in that time. The stops, the exits, the kills and the session's end go on with them for as long as the
account stays unread. A stop that was lost, or a purchase that filled, is seen up to about half a minute later than usual.
It is no view: no entry is taken, no arming, and neither reconcile nor a loss latch runs on it, so a loss limit is not judged
until the account answers. `BROKER_VIEW_STALE` and `BROKER_UNREACHABLE` are paged as before. Not after a restart in the
middle of it: a process that has not yet read its account sends nothing (QD-DEC-0005), and the stop at the broker is what
protects until the account answers.

An answer that is JSON of the wrong shape (LO-22) says nothing, like no answer. That holds for an order's send, for the read
of one order, by the broker's id and by our own, and for a list of orders: one row that is no order and the whole list
counts as not read. An answer about one order without its id, its status or its filled quantity counts as not known, too,
and one without its quantity except in the read by the broker's id (the section on a missing field above). A row of a list
that only leaves a field out is still taken.

A named limit, a row of the order list without `filled_qty`: it is read as "nothing filled". Three faults have to meet: the
stream does not tell what an order of ours did, its lookups fail or do not say it either, and its row leaves the number out.
Then a buy that had filled is given up (`aborted`) and its lot is held with no stop: neither kill 3 nor the session's end
sells it, also after the broker's answers are whole again. In runs of one contract with 35 timings of such a fault this
happened in 11. `UNKNOWN_POSITION` and `DISARMED_RECONCILE_MISMATCH` are paged once, 7 s after the entry, and the first of them
rings in the quiet hours; the lot has to be sold at the broker by hand. After a restart, a sell that no record names (the disk
was full) and whose row is like this is taken back as one that sold nothing: when it had filled and the account holds other
lots of that symbol, new sells go out for them. A cure that takes such a row as no answer was tried and left out: a sell or a
stop that had ended without a fill was then not known to have ended, and the lot had neither for as long as the fault lasted
(585 s in a fault of 600 s, 3 s without the cure).

The other side of the same limit, a row of our STOP without `filled_qty`: the stop has sold, the stream does not tell it, its
lookups fail or do not say the number, and the row of the order list leaves it out. The row is read as "ended, nothing sold".
When the positions still show the lot 3 s or more after the sale, a second stop is sent (4.6 s into the scene, the first one
had sold at 2.0 s). At a broker that takes it the account ends one contract SHORT: `SHORT_POSITION` is paged at 15.8 s and rings
in the quiet hours, with `LATCH_UNPROTECTED` and the disarm. **The service does not close the short** (none of these runs did in
700 s): it has to be bought back at the broker by hand. A broker that refuses to sell more than is held keeps the account flat;
it is then still asked, by up to three stops and one sell, and the service latches and disarms at 8.8 s.

Both sides, runs of one contract, `06194b5` being the release before this one:

| What is missing, and where | Lookups | `06194b5` | This version |
|---|---|---|---|
| buy's row without the number: lot held, forgotten, no stop | fail | 0 of 35 | **11 of 35** |
| same | answer without the number | 15 of 35 | 11 of 35 |
| stop's row without the number, broker takes the order: account short | fail | 0 of 14 | **10 of 14**, one contract |
| same | answer without the number | 12 of 14, up to two contracts | 10 of 14, one contract |
| list whole, broker takes the order: account short | answer without the number | 12 of 14, up to two contracts | 0 of 14 |
| any of the stop's cases, broker refuses more than is held: account short | either | 0 of 14 | 0 of 14 |
| stop's row without the number, broker refuses: it is ASKED for more than is held | fail | 0 of 14 | **10 of 14** |
| same | answer without the number | 12 of 14 | 10 of 14 |
| list whole, broker refuses: it is asked for more than is held | answer without the number | 12 of 14 | 0 of 14 |

So this version is **worse than `06194b5` when the lookups fail**, and better or equal otherwise. The zeros of `06194b5` with failing
lookups say little about its reading of such a row: it did not ask for the list in those runs. With positions that are right within
2 s of the sale this version sent no second stop in any cell. No real broker has been seen to leave the number out, and whether one
takes a sell beyond what is held, after the lot has gone, is not known (`docs/alpaca-facts.md` has one refusal, with the lot still held).

A named limit, the open orders: one unreadable row in that list holds every close back. `BROKER_VIEW_STALE` is paged. Once
the last view is 30 s old an exit is refused `BROKER_UNREADABLE`, kill 3 and the session's end wait, and a stop that rests
goes on resting. All of it goes on by itself once the list can be read, except an engine's exit, which the engine must post
again. The same holds for a list that gets no answer.

A named limit, a close already running when the list fails: while the last view is under 30 s old a close still runs, its
stop is taken away and its sell works. When the view turns 30 s old while that sell works, nobody follows it any more: its
price is not lowered, it is not cancelled, and no stop comes back, for as long as the list stays unreadable. Measured with a
list that got no answer for 200 s, one lot and no buyer: the sell stood alone for up to 186 s with the options engine's
exit, 187 s with kill 3 and 191 s with the session's end, the same as in the release before (06194b5). `NO_KNOWN_STOP`
rings.

A named limit, the same with neither a stop nor a sell: the sell's cancel has been sent, and before the view turns 30 s old
nobody has read that it landed, for want of a call or because it landed late. Without a view only a stop's cancel is
followed, not a sell's, so the lots have neither until the list is read again, which can be up to a minute after it answers.
A kill 3 given meanwhile does not end it. Measured as above, the release before and now: 173 and 173 s with kill 3 and the
session's end, already with cancels that take 1 s; 202 and 180 s with the options engine's exit, only when its stop's cancel
takes 5 s or more (2 s with up to 4 s). An engine that posts a new exit every 10 s or faster meets it with cancels that land
at once, too (172 to 190 s). `BROKER_VIEW_STALE` is paged after 31 to 49 s and `NO_KNOWN_STOP` after 77 to 95 s.

A named limit, the read of one order by the broker's id. Wrong from before the exit: the exit is accepted with
`"flat": false`, the stop rests, and there is one sell after the read is right again. Kill 3 and the session's end send it
by themselves; an engine's exit is not kept, so the engine must post it again. `EXIT_STOP_UNCONFIRMED` is paged from the
second try on. Wrong while a sale finds no buyer: cancel, stop and sell go round more often than without the fault, each
round with its short gap: in the runs at most 26.8 s more in 200 s in all, and one gap of up to 15.8 s, both with an
engine's exit, a cancel that lands after 1 s and a fault of 5 or 10 s (before this was cured over 200 s in a test of 200 s).

A paged condition is resolved at the first poll that no longer finds it. Two that can come and go poll by poll are
damped: `LEASE_LOST` (the renewal fails) and `BROKER_RATE_LIMITED` (the last send of an open trade's stop was refused
for the rate limit). Each is resolved only after three polls in a row without it; when it comes back within 30 minutes
of that resolve it is logged (`page_held`) and paged again only once it has lasted 30 s (the lease) or 60 s (the
rate limit). A `LEASE_LOST` page whose
lease is still not renewed when there is no arming and nothing open any more is not resolved as cleared: it is closed
with "no longer applies". These times run on the monotonic clock and are kept in the process only.
