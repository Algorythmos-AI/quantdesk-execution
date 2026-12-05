# First-contract canary (P5 pre-step, owner-attended)

**Who:** the owner, at the console and with the phone, for the whole run. Agents never arm, kill, clear or place an
order, and never see a key.

**Why.** Every send path of the gateway has been proven only against the broker double in `tests/`. Before the first
real session, one contract goes through the whole live path once, with the owner watching: arm, one entry, a resting
stop at the broker, kill 3, flat, the end-of-day reconcile, disarm. Nothing here is a paper or test mode: it is the
live account, the live gateway and the live Options Clone, armed with the smallest budget that still buys one
contract.

**Who sends the entry.** Entries authenticate by engine key (`docs/engine-api.md`), so the one entry intent is the
Options Clone's own first signal of the day. There is no owner tool that sends an intent, and none is to be built: it
would be a new send path. If the clone gives no signal, the canary simply does not run that day.

**What it does not prove:** that the resting stop *triggers* at the broker (P4 experiment 1, or a real stop-out), that
do-not-exercise works on the live account (Alpaca support), behaviour on a partial fill (one contract cannot part-fill),
the 404 lag of an order lookup, or the rate limit. Those stay open after the canary.

## The abort rule

At **any** step, if what you read is not what the step says you should read:

1. Console, Live page, **Kill 3 · flatten**, scope root, reason `CANARY_ABORT`. (Console unreachable: the host
   fallback in quantdesk-infra `docs/runbooks/kill-and-flatten.md`, section 2, `sudo qd-kill 3`.)
2. Watch the position go to zero (step 5 tells you what that looks like). Not flat **5 minutes** after the kill, or
   neither the console nor the host answers: close it by hand in the Alpaca app (kill-and-flatten.md, section 3,
   "Manual fallback"). Sell to close with a limit near the bid; never at market, never into a halt.
3. Disarm (step 7), leave the kill in place, and write the incident (quantdesk-infra `docs/runbooks/incident.md`).
   Do not clear the kill or arm again until the cause is understood and the end-of-day reconcile is clean.

Two rules are absolute: **no stop at the broker within 60 seconds of the fill means abort**, and the owner never
"waits to see" with an unprotected contract.

## Step 0: the day before, and the morning of

Pick a full-length weekday (not a half day), and run in the morning, well before the expiry-day cut-offs (14:30 no
openings, 14:45 flat on contracts expiring today).

- [ ] The go-live checklist (quantdesk-infra `docs/runbooks/go-live-checklist.md`) is complete, apart from "first stop
      seen resting at the broker", which this canary provides.
- [ ] Options Level 2 is confirmed on the live account.
- [ ] `accounts.json` allows the live account and denies every other account (P5, owner).
- [ ] The api's arming ceilings in `api.json` are set (they are **0** on the host today, which refuses every arming)
      to at least the canary values of step 2, and no higher than the owner means them to be.
- [ ] The journals of execution and of the clone are initialised, both are deployed, and the clone's session job is
      enabled for today.
- [ ] The empty-account end-of-day reconcile dry run was clean.
- [ ] 09:20 ET: the `arm-window-check` job exited 0: `journalctl -u qd-execution-arm-window-check --since today`.
- [ ] `sudo qd-status`: no kill file in force (the api refuses an arming while any kill is in force), the apps
      running, market-data `ok`.
- [ ] The Alpaca app is on the phone, signed in, with the **live** account selected, open on Orders.

## Step 1: write down the account's margin fields (before arming)

Read from the Alpaca dashboard of the live account, and note each value or "not shown": `equity`, `buying_power`,
`options_buying_power`, `regt_buying_power`, `maintenance_margin`, `last_maintenance_margin`. These are the six
fields the gateway's margin check reads (`docs/alpaca-facts.md`, fact 21). Two answers matter here:

- `maintenance_margin` or `last_maintenance_margin` missing: every entry is refused `MARGIN_UNREADABLE`. Stop and ask
  Alpaca support; do not arm.
- `options_buying_power` below the step-2 budget: the clone's entry will be refused `SIZE_ZERO`.

## Step 2: arm with a US$-minimal budget

Console, Live page, **Arm…**. Type every figure (the console has no defaults), check them on the confirm step, and give
the step-up code.

| Field | Canary value | Why |
|---|---|---|
| Account | the live account ref | |
| Budget: `options_clone` | **B**, the smallest figure that buys one contract you accept (B = 100 × the highest ask). With US$500 equity the gateway's equity fraction (0.25) already caps one entry at US$125, an ask of 1.25 | one contract, never two |
| Budget: `gap_hunter` | leave empty | not live in this phase |
| Per trade, per day, per week | **B** each | a long option can lose at most its premium |
| Max positions | **1** | after the first fill every further entry is refused `MAX_POSITIONS` |
| Max gross | **B** | |
| Hours | until the canary ends (ends by 16:30 ET in any case) | |

**Read:** the result line says "Armed and audited" with an audit entry number; the Live page shows armed, with the
expiry time and the budgets. Refused: the codes on the result line say why (a ceiling, a kill in force, an unexpired
arming). Nothing changed; fix and repeat, or stop.

## Step 3: one entry intent

Wait for the clone's first signal. Nothing to press.

**Read:** the console's order list (Live page, working orders; Trades) shows the clone's entry. One of:

- accepted, then working, then filled: go on to step 4, starting a timer at the fill;
- refused with a code (`SIZE_ZERO`: the contract cost more than B; `MARGIN_DEFICIT` / `MARGIN_UNREADABLE`: step 1;
  any other: `docs/engine-api.md`, "Refusal codes"). A refusal sends nothing. The clone may try another contract;
- no signal by 12:00 ET: disarm (step 7). The canary did not run; nothing to clear.

A limit entry that is not filled is cancelled at its time-to-live by the gateway; that is not an abort.

## Step 4: the resting stop at the broker, within the same minute

Within **60 seconds of the fill**, in this order:

1. **Alpaca app, Orders:** a working **sell stop** (or stop-limit) on the same contract, quantity 1, status new or
   accepted, placed within a minute of the fill. This is the evidence; the rest only confirms it.
2. **Console, Live page** (the snapshot is published every 60 s, so allow up to a minute more): the position shows
   quantity 1 and the **protected at broker** badge (true only when a resting stop for the whole quantity was in the
   broker's open orders on the last poll).
3. The order list shows the protective leg (client order id ending `-p0`) with broker status `new` or `accepted`.

No stop in the app at 60 seconds: **abort** (the gateway would re-rest it and the clone closes on its own after 60 s,
but the canary's purpose is to see it rest the first time). Note the seconds from fill to stop.

## Step 5: kill 3

As soon as step 4 is seen (do not wait for the clone's own exit): Console, Live page, **Kill 3 · flatten**, scope root,
reason `CANARY`.

**Read:**

- the result line: "Done and audited" (or "Took effect, not audited": the kill file is written; the api spooled the
  audit row and paged, so carry on and note it);
- Alpaca app, Orders: the stop is cancelled, then a **limit** sell to close appears at the bid less 0.5 %, then 1 %,
  then 2 %, one per gateway poll (every 1 to 2 seconds); between attempts the stop is rested again, so the contract is
  never bare. An option is never sold at market;
- the fill of the sell, then no working order on the contract.

Not flat 5 minutes after the kill: **abort** to the Alpaca app (rule 2).

## Step 6: verify flat, then the end-of-day reconcile

**Flat:** Alpaca app, Positions: no position. Orders: nothing working. Console, Live page (next publish): no position,
no working order, reconcile clean.

**Reconcile, by hand now** (the scheduled run is at 16:45 ET; it must be clean too):

```bash
sudo systemctl start qd-execution-eod-reconcile.service
journalctl -u qd-execution-eod-reconcile --since today
```

**Read:** the job ends with exit 0 (it compares the journal's fills with the broker's FILL activities). Exit 3 is a
mismatch: it pages and blocks the next arming. Treat it as an abort (rule 3) and keep everything as it is for the
incident. Exit 1 means the broker could not be read (it pages too): run it again after a minute.

## Step 7: disarm

Console, Live page, **Disarm**, the live account.

**Read:** "Disarmed and audited"; the Live page shows not armed. Disarm is one call and always allowed, kill or not.

Then clear the kill, which is the owner's and needs a reason. The console has no `kill_clear` button yet (readiness
audit); use the host fallback, which keeps the cleared file as evidence but writes no row in the api's audit:

```bash
sudo qd-kill clear
sudo qd-status    # no kill in force
```

Note in the record that this clear is not in the api audit.

## Step 8: the record

Write into the P5 record (quantdesk-infra, owner): the date; the times of arm, fill, stop seen, kill, flat, disarm;
seconds from fill to stop; seconds from kill to flat and how many collared sells it took; the reconcile exit code (now
and at 16:45); the six step-1 fields; any refusal code and any page received. No account number, key, host detail or
price goes into a page, an issue or a log.

The canary passes when every step read as written and the record is complete. Only then does the first real session
(P5, day one) get armed, on another day, with the owner's own limits.
