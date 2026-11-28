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

15:00 no option openings; 15:10 options expiring today are flattened; 15:12 `expiry-sweep` sends do-not-exercise for
anything still held (exit 3 when it had to: that is abnormal after the 15:10 flatten). Exercises and assignments are
non-trade activities (OPEXC, OPASN, OPEXP), not stream events. **Not built yet:** the evening read of those
activities; until it is, an exercise shows as an UNKNOWN_POSITION (the underlying's shares) at the next poll, which
pages and disarms.
