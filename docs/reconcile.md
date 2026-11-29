# Reconciliation

The broker is the source of truth. Three reconciliations run.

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

An order with one of our client ids seen in the open-orders list is applied to its leg: a fill after ABSENT is
booked once and the trade is protected (C1). Missing protection is not a reconcile finding: every poll's `protect()`
re-rests a missing stop (#716) and pages `PROTECT_MISSING`.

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

## 4. Option deliveries (E14)

Exercises and assignments are non-trade activities (OPEXC, OPASN, OPEXP and the paired stock OPTRD), never stream
events. The 16:45 job reads them and records each stock delivery in `/data/deliveries.json` with a page. From then on
a recorded delivery is a known position (not `UNKNOWN_POSITION`), and in the next session, after the opening minute,
the gateway closes a long delivery with collared limits (never at market) under its own internal trade (engine
`execution`). A short delivery is paged for the owner and not touched.

## Excess sells (E4)

An excess sell is cancelled only when two consecutive polls saw it: one positions read lagging a fill never cancels a
live stop. Open orders are read before positions in every poll for the same reason.
