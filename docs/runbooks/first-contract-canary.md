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
2. Watch the position go to zero (step 5 tells you what that looks like). Not flat **5 minutes** after the kill:
   close it by hand, in this order (the manual path below). Never at market, never into a halt.
3. Disarm (step 7), leave the kill in place, and write the incident (quantdesk-infra `docs/runbooks/incident.md`).
   Do not clear the kill or arm again until the cause is understood and the end-of-day reconcile is clean.

**The manual path** (the gateway's collared sells are not filling). **Never stop the gateway first:** stopped while a
collared sell is working, it leaves that sell working and **no stop**, since the stop is cancelled before each sell.

1. **Lower the kill to 2:** Console, Live page, **Clear kill…**, scope root, reason `CANARY_MANUAL`, "Lower it to
   kill 2" (it calls `POST /control/kill_clear` with `lower_to: 2`, audited; the plain Kill 2 button over a kill 3 is
   refused, `KILL_WOULD_LOWER`). It needs the step-up code, as an arming does.
   **Console unreachable:** disarming is the console's and the host has no command for it, so lower the kill from the
   host **only if the desk is already disarmed**. Then run `sudo qd-kill clear && sudo qd-kill 2` on one line
   (`qd-kill` only raises a kill: `sudo qd-kill 2` over a kill 3 is refused and exits 2; between the two commands no
   kill is in force, so never run them apart). `clear` removes the ROOT file, which is also where the console's kill
   for every engine (scope root) is written, so it lowers a kill 3 set from the console too. If `clear` says
   `no ROOT kill in force`, the 3 is a kill for one engine, which only the console can lower. Neither host command
   writes an api audit row; note that in the record. **Desk still armed and console unreachable:** do not lower the
   kill (a higher kill only takes risk off); keep kill 3 and go to step 4 below.
   Under kill 2 the gateway sends no more sells: its last collared sell is cancelled when its 10-second timeout runs
   out, and the stop is rested again. Working exits are cancelled; the stop is kept.
2. **Confirm, in the Alpaca app, Orders:** after about 15 seconds, no working order on the contract except the
   gateway's one protective stop. A sell still working: wait 15 seconds more and look again.
3. **The hand sell:** cancel that stop, then at once sell to close with a limit near the bid. The gateway rests a
   missing stop again on its next poll (1 to 2 seconds), so the sell can be refused for **insufficient quantity**:
   that is the expected symptom, not a fault. Cancel the new stop and send the sell again, quickly.
4. Host and console both unreachable, or the console unreachable while the desk is armed (kill 3 kept): the gateway
   may be down or running. In the app, cancel every working order on
   the contract (sell and stop), then sell to close; the same refusal can happen if the gateway is still running.

Two rules are absolute: **no stop at the broker within 60 seconds of the fill means abort**, and the owner never
"waits to see" with an unprotected contract.

**After any hand sell or hand cancel** the journal no longer matches the broker. Expect, and do not treat as new faults:
the end-of-day reconcile exits 3 and writes `/srv/quantdesk/execution/reconcile_block.json`; a stop missing for two
polls with no exit under way trips the standing latch `/srv/quantdesk/execution/latches/unprotected` (page
`LATCH_UNPROTECTED`). Both refuse every later arming until the owner removes the file by hand, once the incident
write-up shows the only differences are the hand orders. Say in the record that you removed them.

## Step 0: the day before, and the morning of

Pick a full-length weekday (not a half day), and run in the morning, well before the expiry-day cut-offs (14:30 no
openings, 14:45 flat on contracts expiring today).

- [ ] The go-live checklist (quantdesk-infra `docs/runbooks/go-live-checklist.md`) is complete, apart from "first stop
      seen resting at the broker", which this canary provides.
- [ ] Options trading level 2 is confirmed on the live account (approved level 2 or more).
- [ ] **`position_intent` precondition (R37), before any arming.** This execution sends every option sell, the
      protective stop included, with `position_intent` `sell_to_close` (docs/alpaca-facts.md fact 22). Stage 1 of
      P4 experiment 1 (the owner's own runbook for it), read from its `summary.json`, must show both: its protective
      stop, sent `sell_to_close`, rested; and `second_stop_probe.with_sell_to_close.outcome` is `refused` with
      `about_qty: true`. Otherwise:
      - the Stage 1 stop sent `sell_to_close` was **refused**: Alpaca does not take the intent on a close, so this
        execution could not rest a stop. **Roll execution back** to a release without `position_intent` (release
        #37, `main` 77f2baa, or earlier) with `qd-deploy`, disarmed, before any arming;
      - the probe is `accepted`: Alpaca took a second sell-stop beyond the quantity held even as a close, so it does
        not guard against a double stop. Do not arm; the owner decides (release #37's condition is not met);
      - the probe is missing, `skipped`, `unknown` or `error`, or `refused` without `about_qty: true`: not answered.
        Run Stage 1 again; do not arm.
- [ ] `accounts.json` allows the live account and denies every other account (P5, owner).
- [ ] The api's arming ceilings in `api.json` are set (they are **0** on the host today) to at least the canary values
      of step 2, and no higher than the owner means them to be. A ceiling of 0 refuses any figure above 0, but an arming
      whose loss limits are **0 is accepted**, and execution then trips the day and **week** loss latches at once
      (a loss of 0 is "at or below -0"): every arming is refused `LATCHED` until the files under
      `/srv/quantdesk/execution/latches/` are removed. Never send an arming with a zero figure.
- [ ] The journals of execution and of the clone are initialised, both are deployed, and the clone's session job is
      enabled for today.
- [ ] The empty-account end-of-day reconcile dry run was clean.
- [ ] No `ORDER_EVENTS_CONFLICT` page is standing. A journal written before each backlogged event was given its own
      seq can hold two events with one seq: the api answers the second with a 409, and the feed is held and paged
      each day until the api's copy is put right (owner). No order, stop or position waits for it.
- [ ] The owner has un-parked `jobs/parked/execution.yaml` (and the clone's) in quantdesk-infra, moved the host's
      checkout (`/srv/quantdesk/infra`, which `qd-install-units` renders from) to that commit, and run
      `sudo qd-install-units` outside the session, disarmed. It restarts Docker, so every container starts at once:
      redo the go-live checklist's "Start order" checks afterwards (execution healthy, the calendar relay answering,
      market-data restarted if it came up first). Then `systemctl list-timers 'qd-execution-*'` lists each timer
      with a next run.
- [ ] 09:05 ET: the `pager-check` job exited 0 (Pushover and Telegram each accepted a quiet test; without it every
      arming is refused `PAGER_UNVERIFIED`): `journalctl -u qd-execution-pager-check --since today`. If it failed, fix
      the channel, then run it again by hand: `sudo systemctl start qd-execution-pager-check.service`.
- [ ] 09:20 ET: the `arm-window-check` job exited 0: `journalctl -u qd-execution-arm-window-check --since today`.
- [ ] `sudo qd-status`: no kill file in force (the api refuses an arming while any kill is in force), the apps
      `running/healthy`; market-data's `/health` status `ok` (go-live checklist, start order step 4).
- [ ] The Alpaca app is on the phone, signed in, with the **live** account selected, open on Orders.

## Step 1: write down the account's margin fields (before arming)

On the host, read them through the gateway's own adapter (one read of `GET /v2/account`; it prints numbers only, no
account number, and sends nothing):

```bash
sudo qd-job execution account-fields job account-fields
```

It prints one JSON line with `equity`, `buying_power`, `options_buying_power`, `regt_buying_power`,
`maintenance_margin` and `last_maintenance_margin`: the six fields the gateway's margin check reads
(`docs/alpaca-facts.md`, fact 21). `null` means the broker did not send that field. Exit 1: the broker could not be
read; try again. Exit 3: it could not start (its log line `refused_to_start` names the code, for example a missing
`accounts.json`); fix that first. Write the line into the owner's private copy of the P5 record (never into a
repository). It does not print the multiplier, shorting or the options level: those are checked by the arming itself
(`ACCOUNT_FACTS_MISMATCH`, below). What matters:

- `maintenance_margin` or `last_maintenance_margin` null: every entry is refused `MARGIN_UNREADABLE`. Stop and ask
  Alpaca support; do not arm.
- `options_buying_power` below the step-2 budget: the clone's entry will be refused `SIZE_ZERO`.
- the arming is refused `ACCOUNT_FACTS_MISMATCH` (also in the 09:20 `arm-window-check`) unless the account is
  `multiplier` "1", `shorting_enabled` false, options trading level exactly 2 and options approved level 2 or more
  (F5; the approved level may be higher, as on an account approved at 3, because the broker enforces the trading
  level on every order). Lower the trading level in the broker's app (`max_options_trading_level`); do not arm.
- equity below `last_maintenance_margin`: every entry is refused `MARGIN_DEFICIT` all day (a conservative rule,
  unverified). Do not arm.
- Run it once more while the entry is working (step 3) and compare `buying_power` / `options_buying_power`: it shows
  whether Alpaca nets open orders out of buying power (unverified; the gateway assumes it does not).

## Step 2: arm with a US$-minimal budget

Console, Live page, **Arm…**. Type every figure (the console has no defaults), check them on the confirm step, and give
the step-up code.

| Field | Canary value | Why |
|---|---|---|
| Account | the live account ref | |
| Budget: `options_clone` | **B**, the smallest figure that buys one contract you accept: **B = 100 × the highest entry limit**, not the ask. The gateway sizes on the clone's entry limit, which under $3 is the ask rounded **up** to the next $0.05 (options-clone `entry_limit`, `chain.py`: the ask plus 2 %, floored to the grid, or the ask rounded up when that falls below it). So an ask of 1.03 is sent as 1.05 and needs B = 105; B = 103 refuses it `SIZE_ZERO`. **B must not exceed 0.25 × the `equity` read in step 1**: the gateway's equity fraction caps one entry there whatever B says, so the highest limit that can fill is 0.25 × equity ÷ 100, rounded **down** to $0.05. The worked example assumes US$500 equity (cap US$125, so a limit up to 1.25): **B = US$120** (a limit up to 1.20, an ask up to 1.20). On a smaller account recompute both from step 1's equity; a B above the cap is not refused at arming, but every contract above the cap is refused `SIZE_ZERO`. A `SIZE_ZERO` refusal does not page: it is in the journal and the clone's decision log only | one contract, never two |
| Budget: `gap_hunter` | leave empty | not live in this phase |
| Per trade, per day, per week | **B** each | a long option can lose at most its premium |
| Max positions | **1** | while the contract is held every further entry is refused `MAX_POSITIONS` (and step 4's kill 1 covers the time after it is sold) |
| Max gross | **2B** (US$240 in the example) | one symbol may hold at most half of max gross (`CONCENTRATION`): with max gross B, any contract costing more than B/2 would be refused |
| Hours | until the canary ends (ends by 16:30 ET in any case) | |

These exact example values are pinned by `test_canary_arming_values_accept_the_one_contract_entry`
(`tests/unit/test_readiness.py`): a US$500 account, one contract at 1.20, accepted. Change the table and that test
together.

**Read:** the result line says "Armed and audited" with an audit entry number; the Live page shows armed, with the
expiry time and the budgets. That is the api's record. Execution then runs its own checks (account facts, journal,
reconcile block, lease, calendar, latches; `CALENDAR_STALE` when its calendar was not fetched today: wait for
the `CALENDAR_REFETCH_FAILED` page to resolve, it re-tries each minute, then the same arming goes through): within about a minute (execution publishes its snapshot every 60 s) the
Options Clone card must show armed too; until then the arm tile may read "In dispute". An `ARM_REFUSED` page means
execution refused the arming although the api recorded it. The page carries no reasons: run the readiness check by
hand, `sudo systemctl start qd-execution-arm-window-check.service`, then
`journalctl -u qd-execution-arm-window-check --since "-2 min"` (its `arm_window_check` line lists the codes; a
non-empty list exits non-zero and sends one more URGENT page). That check applies the arming's own shared list
(account, journal, reconcile block, contracts, calendar, latches: `docs/engine-api.md`, one refusal list), plus
serve's reconcile, calendar and calendar age (`CALENDAR_STALE`) as serve reports them and whether serve is running and holds the lease; not the
arming's own figures: if it lists nothing, the refusal is about the figures (the size floor, the ceilings). Disarm, and do not go on. Refused: the codes on the result line say why (a ceiling, a kill in force, an unexpired
arming). Nothing changed; fix and repeat, or stop.

## Step 3: one entry intent

Wait for the clone's first signal. Nothing to press.

**Read:** the console's order list (Live page, working orders; Trades) shows the clone's entry. One of:

- accepted, then working, then filled: go on to step 4, starting a timer at the fill;
- refused with a code (`SIZE_ZERO`: the contract cost more than the smallest of B, 0.25 × equity, options buying
  power, the per-trade limit, or the clone's own `max_premium`; `CONCENTRATION`: it cost more than half of max
  gross, so max gross was not 2B; `MARGIN_DEFICIT` / `MARGIN_UNREADABLE`: step 1; `BROKER_REJECTED_ENTRY_FUNDS`:
  the broker refused it for buying power, paged once (F4);
  any other: `docs/engine-api.md`, "Refusal codes"). A refusal sends nothing. The clone may try another contract;
- no signal by 12:00 ET: disarm (step 7). The canary did not run; nothing to clear.

A limit entry that is not filled is cancelled at its time-to-live by the gateway; that is not an abort.

## Step 4: kill 1 at the fill, then the resting stop at the broker, within the same minute

**The moment the fill is seen: Kill 1 · no entries** (console, scope root, reason `CANARY`). Max positions 1 refuses a
second entry only while the contract is held; if the clone sold it by itself, the account would be flat, armed and
without a kill, and a second entry could go out. Kill 1 sends nothing and keeps the stop (#712). The kill 3 of step 5
raises it.

Then, within **60 seconds of the fill**, in this order:

1. **Alpaca app, Orders:** a working **sell stop** (or stop-limit) on the same contract, quantity 1, status new or
   accepted, placed within a minute of the fill. This is the evidence; the rest only confirms it.
2. **Console, Live page** (the snapshot is published within a few seconds of the fill and of the stop resting,
   and every 60 s besides): the position shows quantity 1 and the **protected at broker** badge (true only when a resting stop for the whole quantity was in the
   broker's open orders on the last poll).
3. The order list shows the protective leg (client order id ending `-p0`) with broker status `new` or `accepted`.

**Release #37's condition, read here.** Every option order the gateway sends says whether it opens or closes (`position_intent`, docs/alpaca-facts.md fact 22): the entry `buy_to_open`, the stop, every exit and every flatten sell `sell_to_close`. What the code guarantees: a second sell-stop beyond `qty_available` can only go out as a close, never as a naked short opening. What it does not show, and this canary is the first live chance to see: that Alpaca refuses such a sell (an intent mismatch or insufficient quantity) rather than accepting it. If the app ever shows two working sell orders on the contract at once beyond the quantity held, or any short option position: **abort** (kill 3), and write it into the record.

No stop in the app at 60 seconds: **abort**. (Left alone, the gateway would rest it again on a later poll, and the
clone closes the position itself when the gateway's engine state has reported it unprotected for 60 seconds; but
the canary's purpose is to see the stop rest the first time.) Note the seconds from fill to stop.

The position already gone (the clone exited by itself): kill 1 is in force; go to step 5 anyway and confirm flat.

## Step 5: kill 3

As soon as step 4 is seen (do not wait for the clone's own exit): Console, Live page, **Kill 3 · flatten**, scope root,
reason `CANARY`.

**Read:**

- the result line: "Done and audited" (or "Took effect, not audited": the kill file is written; the api spooled the
  audit row and paged, so carry on and note it);
- Alpaca app, Orders: the stop is cancelled and its cancel confirmed, then a **limit** sell to close appears at the bid
  less 0.5 %, then 1 %, then 2 %; after the 2 % rung, further sells at 2 % below the bid of the moment, one per
  gateway poll (every 1 to 2 seconds). **While a collared sell is working there is no stop in the app**: the working,
  marketable sell is the protection then. When a sell ends unfilled (its 10-second timeout), the stop is rested again
  before the next one. An option is never sold at market;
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

**Read:** the job ends with exit 0 (it compares the journal's fills with the broker's FILL activities, and reads
that nothing is held and no trade is open). Exit 3 is a mismatch, or a session that did not end flat
(`EOD_NOT_FLAT`): either pages and blocks the next arming. Run by hand before the close, exit 3 without a page means
that something is still held or a trade is still open. Treat exit 3 as an abort (rule 3) and keep everything as it is
for the incident. Run before the session's close it judges no automatic night; the scheduled run does. Exit 1 with a page means the broker could not be read: run it again after a minute. The page
`EOD_BLOCK_UNWRITTEN` means that nothing refuses the next arming: do not arm.

## Step 7: disarm

Console, Live page, **Disarm**, the live account.

**Read:** "Disarmed and audited"; the Live page shows not armed. Disarm is one call and always allowed, kill or not.

Then clear the kill, which is the owner's and needs a reason: Console, Live page, **Clear kill…**, scope root, reason
`CANARY_DONE`, "Clear it completely". It calls `POST /control/kill_clear` and the row is in the api's audit (the same
control lowers a kill to 1 or 2 instead, with `lower_to`). **Read:** the Live page shows no kill in force.

Host fallback, only when the console is unreachable **and the desk is disarmed** (the host cannot disarm; armed,
keep the kill until the console is back) (quantdesk-infra `docs/runbooks/kill-and-flatten.md`, "After any
kill"): it keeps the cleared file as evidence (`control-audit/ROOT.cleared-<time>`) but writes no row in the api's
audit, so note that in the record:

```bash
sudo qd-kill clear
sudo qd-status    # no kill in force
```

## Step 8: the record

Write into the owner's private copy of the P5 record (template: quantdesk-infra `docs/runbooks/p5-record.md`): the
date; the times of arm, fill, stop seen, kill, flat, disarm; seconds from fill to stop; seconds from kill to flat and how
many collared sells it took; the reconcile exit code (now and at 16:45); the six step-1 fields; any refusal code and any
page received; whether more than one sell order on the contract was ever working at once. The private copy is never
committed to a repository. quantdesk-infra, which is public, records only the date, the outcome and the reason codes.
No account number, key, host detail or price goes into a page, an issue or a log.

The canary passes when every step read as written and the record is complete. Only then does the first real session
(P5, day one) get armed, on another day, with the owner's own limits.
