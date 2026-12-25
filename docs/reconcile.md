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

## 3. Expiry day (H8)

All measured back from the session's close, so a half day moves them too (a 16:00 close gives the times below; a
13:00 close gives 11:30, 11:45, 11:55): **14:30** no option openings; **14:45** options expiring today are flattened;
**14:55** the gateway itself sends do-not-exercise for anything still held, and the `expiry-sweep` job (14:55, and
11:55 for half days) is the backstop. Alpaca asks for DNE before 15:00 ET.

## 4. Option deliveries (E14): protected, never sold on their own

Exercises and assignments are non-trade activities (OPEXC, OPASN, OPEXP and the paired stock OPTRD), never stream
events, and Alpaca may post them the next morning. Two jobs read them: **16:45** (`eod-reconcile`, the session's own)
and **07:00** New York (`deliveries-read`, the previous session's, from the calendar). Each stock delivery is recorded
in `/data/deliveries.json` under its own id, `dlv-YYYYMMDD-nnnn` (`{id: {symbol, qty, date}}`), and paged
`OPTION_DELIVERY`. From then on a recorded delivery is a known position (not `UNKNOWN_POSITION`) held by an internal
trade (engine `execution`).

The gateway **never sells a delivery by itself**. It rests a plain protective stop on it and waits for the owner:

- the owner's `close_delivery` control appears in `GET /control/state` as `close_deliveries`:
  `[{"seq", "hash", "engine": "execution", "symbol_ref": "<delivery id>", "qty", "ts"}]`;
- requests are handled in `seq` order, each once: the highest `seq` acted on is journalled (`intent_received` with
  `raw {"close_delivery_seq": n}`), so a restart never acts on one twice;
- only the referenced delivery is sold, at most `qty` and never more than it holds, with a collared limit (never at
  market), and only while the symbol's halt state is `trading` (otherwise the request waits, in order);
- a request naming no recorded delivery is journalled `NO_SUCH_DELIVERY` and skipped.

A short delivery is paged for the owner and not touched.

## 5. Deposits and withdrawals (E24)

Cash movements are not P&L. The day latch subtracts today's deposits less withdrawals (`CSD`, `CSW` activities), read
once at arming (unreadable: no adjustment, paged `CASH_FLOWS_UNREADABLE`); the 16:45 job reads them again before it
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

A paged condition is resolved at the first poll that no longer finds it. Two that can come and go poll by poll are
damped: `LEASE_LOST` (the renewal fails) and `BROKER_RATE_LIMITED` (the last send of an open trade's stop was refused
for the rate limit). Each is resolved only after three polls in a row without it; when it comes back within 30 minutes
of that resolve it is logged (`page_held`) and paged again only once it has lasted 30 s (the lease) or 60 s (the
rate limit). A `LEASE_LOST` page whose
lease is still not renewed when there is no arming and nothing open any more is not resolved as cleared: it is closed
with "no longer applies". These times run on the monotonic clock and are kept in the process only.
