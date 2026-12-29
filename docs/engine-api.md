# Execution's API: what the engines and market-data call

One HTTP listener, port **8000** (`QD_PORT`), inside the compose networks only (nothing is published on the host):
`http://execution:8000` on `qd-engines` (gap-hunter, options-clone) and on `qd-internal` (api, market-data).
JSON bodies, `Cache-Control: no-store`. Times are ISO-8601 with an explicit offset. Codes are `[A-Z0-9_]{2,32}`.
Every error body is `{"status": "refused", "codes": ["<CODE>", ...]}`.

## Authentication (engine routes `/v1/*`)

Each engine has a machine key: core's HMAC headers, the same signer as its snapshots (`quantdesk_core.publish`).

```
x-qd-timestamp: 1764421800                 # unix seconds, within ±300 s of execution's clock
x-qd-key-id:    gap-hunter-1               # the key id; execution maps it to ONE engine
x-qd-signature: sha256=<hex>               # HMAC-SHA256(key, "<ts>." + what)
```

`what` is the request body for a POST, and the request line `GET <path>[?<query>]` for a GET (the query exactly as
sent). Execution holds the keys in the secret file `qd_engine_keys`:
`{"gap-hunter-1": {"engine": "gap_hunter", "key": "..."}, "options-clone-1": {"engine": "options_clone", "key": "..."}}`.
An intent, heartbeat or read for any engine other than the key's is refused.

**A POST signature is accepted once.** The same signature again is `401 REPLAYED`, whatever the body. To retry a POST
(after a timeout, a 503 or a lost answer), sign it again **at a later second**: a new `x-qd-timestamp` gives a new
signature. The body may be byte-for-byte the same; the gateway answers a re-posted intent from its record (below).

## Status codes, every route

| Status | Code(s) | When |
|---|---|---|
| 200 | | a heartbeat; a read; a duplicate intent; `already_protected` |
| 202 | | an intent accepted |
| 400 | `NOT_JSON` | the body is not JSON |
| 400 | `NOT_AN_OBJECT` | the body is JSON but not an object |
| 400 | `INTENT_INVALID` | not a valid `quantdesk/intent@1` document (core contract) |
| 400 | `BAD_REQUEST` | a malformed relay query |
| 401 | `UNAUTHENTICATED` | a missing, unknown, bad or stale (beyond ±300 s) signature |
| 401 | `REPLAYED` | a POST signature already used: re-sign at a later second |
| 403 | `ENGINE_NOT_AUTHENTICATED` | `GET /v1/state/{engine}` for another engine |
| 404 | `NOT_FOUND` | an unknown `/v1/...` path, or `GET /v1/intents/{id}` for an id this engine never sent |
| 405 | `NOT_FOUND` | a POST to a path outside `/v1/` |
| 409 | `DUPLICATE_TERMS_DIFFER`, `ID_TERMS_MISMATCH` | the intent id is known with different terms, or does not match its own terms (H3) |
| 413 | `BODY_TOO_LARGE` | a body over 64 KiB, or an unreadable `Content-Length`; the connection is closed |
| 422 | the refusal codes below | the gateway refused the intent |
| 503 | `OUTCOME_UNKNOWN` | an entry was sent and the broker's answer is not known yet |
| 503 | `RELAY_BUDGET`, `UPSTREAM_UNAVAILABLE` | a relay over its budget, or the broker unreadable |
| 503 | | `GET /health` while the journal is down |

## `POST /v1/intents`

Body: one `quantdesk/intent@1` document. The gateway validates it, recomputes the `intent_id` from its terms and the
New York session date in the id (it must be today), applies the guard, journals it and sends it.

**Re-posting an intent** (same `intent_id`, same terms; a later `created_at` is not a difference) never sends anything
again. It answers what the first post came to, also after a gateway restart (answers are journalled):

| The first post was | A re-post answers |
|---|---|
| accepted | 200 `{"status": "duplicate", "codes": [], "intent_id": "..."}`; except an `exit` or `flatten` that has **sent no sell yet**, which is **run again** for the trade it first matched and answered as below. It is not run again once a later exit or flatten of that trade was posted, or after the session close (`duplicate`; 16:00 New York when the close is not known), or once its trade has closed (422 `NO_TRADE`). While the gateway's own close of the trade is due (kill 3, the session's end, the expiry flatten) it is answered as held and sends nothing: that close owns the trade |
| refused (422) | **422 with the same codes**; except an `exit`, `flatten` or `protect` refused only for a passing reason (`BROKER_UNREADABLE`, `EXIT_FAILED`, `LEASE_STORE_UNREACHABLE`, `LEASE_EXPIRED`, `LEASE_NOT_HELD`, `LEASE_MISSING`), which is **run again**: an identical exit has the same id all day, and a recorded refusal must never block it |
| an entry whose outcome was unknown (503) | its outcome now: 422 if the broker refused it or it was never placed, 503 again while it is still being resolved, 200 `duplicate` once it is working |
| an entry since aborted, or found absent with nothing filled | 422 `NOT_PLACED` (or the broker's reason) |

A re-post never answers 200 for an intent that did not take effect.

| Status | Body |
|---|---|
| 202 | entry: `{"status": "accepted", "codes": [], "intent_id": "qd-...", "qty": 7, "state": "entering"}` (`qty` is the size actually sent, never more than asked). exit, flatten: `{"status": "accepted", "codes": [], "flat": false, "state": "open"}`. protect: `{"status": "accepted", "codes": []}`. cancel: `{"status": "accepted", "codes": [], "confirmed": true, "filled_qty": 0}` |
| 200 | `{"status": "duplicate", ...}`; or, for a `protect` at the stop the trade already has, `{"status": "already_protected", "codes": [], "stop_price": 19.0, "state": "open"}` |
| 503 | `{"status": "unknown", "codes": ["OUTCOME_UNKNOWN"], "intent_id": "qd-..."}`: re-post it (re-signed) later to learn the outcome; never send a new entry for the same idea meanwhile |
| 409, 422, 400 | `{"status": "refused", "codes": [...]}` |

### Entries: 202 only when the broker's answer is known

An entry is answered 202 only once the broker has it working (or filled). A send whose answer is lost or is no order (not
JSON, or JSON of another shape: LO-22), a 429, a 5xx, or a 4xx such as a 403 (wash-trade protection can answer 403 for an
order the broker in fact placed) is first resolved by client order id within a bounded window: found placed, it is managed
and protected like any order; found absent, the entry is refused (`BROKER_REJECTED_<http status>` or `NOT_PLACED`); not
known yet, the answer is 503 `OUTCOME_UNKNOWN`.

### What each `kind` does

- `entry`: a buy, `order.type` `limit` or `stop_limit`, `order.tif` `day`, `order.ttl_s` 1..600,
  `protection.stop_price` required. Stocks go out as an OTO with the stop leg (a plain stop; a stop-limit only when
  the gateway's config turns it on); options as a limit, with a single-leg stop rested after the fill. When `ttl_s`
  runs out unfilled the gateway cancels the entry.
- `protect`: raise the trade's stop to `protection.stop_price`. Never lowered (`STOP_NOT_RAISED`). At the level the
  trade already has: 200 `already_protected`, nothing sent. A restart never lowers it either.
- `exit`: sell up to `qty` of the trade's own lots at `order.limit_price`, or a collared marketable limit when it is
  null. A partial exit rests the remainder's stop first.
- `flatten`: close everything the trade holds: one collared limit per poll (wider each time); a market order only as
  the last resort, only while the symbol's halt state is `trading`, and never for an option.
- The answer to an `exit` or `flatten`: when the broker's own answer to the sell already says that all of the trade's lots
  are sold, it is `"flat": true, "state": "closed"` at once, also when no price is told yet (DB-7). Before, it was
  `"flat": false, "state": "exiting"` until the next poll. With a part sold it still is.
  It is the same when the lots were sold since the last poll, by an earlier exit or by the stop, and the stream has told it
  (DB-8): nothing is sent and nothing is paged. A `protect` is then refused with `NOT_OPEN`.
  After `"flat": true` the same `exit` or `flatten` posted again is refused with 422 `NO_TRADE` if it sent no sell itself, for
  its trade has closed, although the first answer was 202. One that did send a sell is answered `duplicate`.
- `cancel` with `target_intent_id`: withdraw the target entry's working order (below).

**Before any sell** the gateway reads the position fresh from the broker, sells at most its `qty_available`, and never
more than the trade's own lots. When the broker calls none of them free just after the stop has ended, the gateway looks
again for 3 s, and for 8 s at the second and third try, before the stop goes back (state-machine.md, LF-1): the answer to
such an exit can take that much longer, and an engine that gave up waiting for it asks for the intent's status, as after any
lost answer. When the account holds fewer shares than the trade (a lot closed by hand), the stop is
left in place, nothing is sold, and `EXIT_POSITION_SHORTFALL` is paged. A resting stop is cancelled only once the
cancel, the read that confirms it, the fresh read, the sell and a re-rest are held in the protective budget
(`broker/budget.py`), with the lease store lost also three more for taking the sell back (docs/kill-states.md,
DB-3), and the sell goes out only once the cancel is confirmed. With no routine call left and a trade
open, the poll reads the open orders and the positions with protective calls, at most once in 30 s.
When one of them fails, both are tried again after 5 s, as long as the calls of a close of every open trade stay free
(LO-20), and else 30 s after the last try, so up to 32 s apart with a poll every 2 s (LO-13); a list that keeps answering 5xx has its own pause (docs/reconcile.md). When only one of the two could go out,
neither is sent, and that is no try.

**After a restart**, no exit, flatten or stop is sent for a trade that was open until the broker's own order list has been
read once, with a protective call when no routine one is left (RL-1; `ORDER_LIST_UNREADABLE` is paged while it cannot be;
the hold ends without it only on the evidence named under FX-4 in docs/state-machine.md), nor for a stock trade until the broker has said what the entry's own stop filled
(FX-1). An `exit` or `flatten` asked meanwhile is answered 202
with `"flat": false` and nothing is sent; a `protect` is `STOP_MOVE_DEFERRED` (docs/state-machine.md, FF-1).

**Repeated sell refusals.** When the broker refuses a trade's sell three times, that trade's sells stop (`SELL_BLOCKED`
in its notes; a refusal because a stop of the trade whose end is not known still holds the lots is not counted,
state-machine.md, LO-16), the stop is rested again, and `SELL_REFUSED_REPEATEDLY` is paged once. Later exits for the trade are
accepted with `"flat": false` but send nothing until the owner acts. A flatten (an engine's, kill 3, the session end,
the expiry flatten, a protection given up) still tries one collared limit sell every 30 s, only inside the session and
before its close, never a market order; a sell the broker takes ends the block (`SELL_UNBLOCKED`) and its count of
refusals.

**`reason_code: DNE_EXPIRY`** on an option `exit` or `flatten` sends the broker's do-not-exercise for the contract at
once, before the sell (the 14:55 sweep is the backstop).

**Expiry day (options).** Times are measured back from the session close: no openings at close−90 min, flat at
close−75, do-not-exercise at close−65. A 16:00 close gives 14:30, 14:45, 14:55; a 13:00 half day gives 11:30, 11:45,
11:55. A failed positions read in the DNE sweep is tried again for 2 minutes (the gateway on every poll, the backstop
job 5 times with backoff); then `DNE_SWEEP_FAILED` is paged and the owner sends the DNE in the broker's app (F3). The job keeps a budget (its 600 s timeout less a reserve for one broker call in flight, the page, its close and
its start): once it is spent no retry starts and no further instruction is sent, and `DNE_SWEEP_FAILED` is paged with
the contracts still to instruct in the job's `dne_sweep_failed` log line, so the page goes out before the job is
killed however many contracts expire.

A trade is found by `(engine, symbol)` for stocks and `(engine, occ)` for options; `NO_TRADE` when there is none.

### Withdrawing an entry (`kind: cancel`)

The gateway cancels the target entry's working order, confirms it, and answers 202 `{"confirmed": true, "filled_qty":
n}` (`confirmed: false` when the cancel went out but its terminal status was not read yet; the next poll confirms it).
A fill that landed meanwhile is honoured and protected like any other. A cancel never exits a position. Refusals, each
journalled as `cancel_refused`:

| Code | Meaning |
|---|---|
| `NO_SUCH_INTENT` | no entry with that id from this engine |
| `NO_WORKING_ENTRY` | the entry is not working any more (filled, cancelled, refused) or was never placed |
| `CANCEL_NOT_SENT` | the broker did not take the cancel; send a new cancel intent (a new id) to try again |

### Refusal codes an engine will see

**Entries**, by family:

| Family | Codes |
|---|---|
| arming | `NOT_ARMED`, `ARM_NOT_STARTED`, `ARM_EXPIRED`, `ENV_MISMATCH`, `ACCOUNT_*` (`ACCOUNT_FACTS_MISMATCH`: the account is not `multiplier` "1", `shorting_enabled` false, options trading level exactly 2 and options approved level 2 or more; refused at arming too, F5), `DISARMED_<reason>` (`LATCH`, `JOURNAL_FAILURE`, `RECONCILE_MISMATCH`, `CLOCK_SKEW`, `CONTRACT_MISMATCH`, `ARM_SOURCE_UNREACHABLE`) |
| entries off (end by themselves, not a disarm) | `ENTITLEMENT_LOST` (three failed entitlement reads over at least 90 s; the next good read turns entries back on), `PAGE_LOST` (a priority-5 page could be neither sent nor spooled; held in `/data/page-lost.json` until the New York date changes, or until a passing pager check taken after the loss (A9), across restarts (the file stays after that; a clock put right holds it again); an unreadable file holds it until the owner removes it), `PAGER_UNAVAILABLE` (the gateway has no pager; for the life of the process), `BROKER_CLOCK_STALE` (no reading of the broker clock in the last 90 s proves, with the time the answer took counted, that the clocks differ by at most 2 s, or a read has failed since the last that did), `CASH_FLOWS_UNREADABLE` (after a restart, until the day's deposits and withdrawals have been read) |
| kill | `KILL_1`, `KILL_2`, `KILL_3`, `KILL_UNREADABLE`, `MARKET_WIDE_HALT`, `ENGINE_HEARTBEAT_LOST` |
| automatic arming (an arming the api issued on the owner's standing yes; never a disarm), and the one entry a day of every arming | `AUTO_UNCONFIRMED` (no valid confirmation of tonight's arming has been read yet: every entry is refused until one is, and with none by 09:59 New York the arming is dropped for the night), `AUTO_TAKE_UNREPORTED` (the api has not answered 200 to execution's report that it took the arming: every entry is refused until it does, and with no such answer by 09:59 New York the arming is dropped), `AUTO_FIRST_NIGHT_ONE_ENTRY` (until the owner takes the cap off (`docs/runbooks/arming-refusals.md`), a New York day takes one entry, of one contract, whoever armed and whatever became of it; the code stands for the rest of that day, across a restart too. It is also the answer while a trade is open from any day, while the broker shows a position or a working buy, and when any of these cannot be read. It refuses entries only) |
| state | `RESULT_UNKNOWN` (FP-1: a trade of today sold lots and the broker has not told for how much; ends with that price, or with the day), `LATCHED` (a standing latch is owed: its file could not be written yet, or a trade's third refused sell waits for the next poll; a trade is still held on the gateway's books 5 minutes after its exit was asked, or past its session's close; or an engine that holds an open trade has not been heard since the gateway started: ends with its first heartbeat, `docs/kill-states.md`), `LATCH_DAY`, `LATCH_WEEK`, `LATCH_CORRELATED`, `LATCH_ENGINE`, `LATCH_DATABASE_LOST` (standing: `docs/kill-states.md`), `LATCH_UNREADABLE` (a latch file or the latch folder could not be read: a fault, still refused; after the disarm it causes it stands beside `DISARMED_LATCH` until the next arming), `LEASE_NOT_HELD`, `RECONCILE_UNCLEAN`, `BROKER_VIEW_STALE`, `BROKER_CLOCK_STALE` (the broker clock is not being read: the last read failed or the last good reading is over 90 s old), `ACCOUNT_UNREADABLE`, `OUTCOME_UNKNOWN` (one of this engine's entries is still being resolved), `JOURNAL_FAILURE` |
| time | `CALENDAR_NOT_COVERED`, `MARKET_CLOSED`, `OUTSIDE_ENTRY_WINDOW` (open to close minus 10 min), `EXPIRY_NO_OPENINGS` |
| quote | `QUOTE_MISSING`, `QUOTE_STALE`, `QUOTE_FUTURE_DATED`, `QUOTE_BEFORE_OPEN`, `QUOTE_FEED_NOT_ALLOWED`, `QUOTE_NOT_USABLE`, `QUOTE_CROSSED_OR_LOCKED`, `SPREAD_TOO_WIDE`, `PRICE_COLLAR`, `HALTED` |
| size | `SIZE_ZERO`, `MAX_POSITIONS`, `CONCENTRATION`, `ORDER_RATE`, `MARGIN_DEFICIT` (the entry, with the account's other working entries reserved, would take the maintenance excess below zero or cost more than buying power, or the excess already is below zero; options against `options_buying_power`, stocks against `buying_power`), `MARGIN_UNREADABLE` (a margin field the check needs was missing), `ALREADY_HELD`, `ENTRY_WITHOUT_PROTECTION`, `ENTRY_STOP_NOT_BELOW` (an option entry whose stop, rounded up to the grid as it is sent, is not below its limit rounded down), `ENTRY_STOP_AT_BID` (an option entry whose stop, rounded up to the grid as it is sent, is below its limit but at or above the bid of the quote the entry was judged on: it would trigger as soon as the entry fills; given only when `ENTRY_STOP_NOT_BELOW` is not), `ENTRY_STOP_LIMIT_ABOVE_STOP` (an option entry whose `stop_limit_price`, rounded down to the grid as it is sent, is above its stop rounded up, or is not a positive price: such a stop-limit sell could not fill when it triggers), `ENTRY_NOT_A_BUY` |
| ids | `ENGINE_NOT_AUTHENTICATED`, `ENGINE_UNKNOWN`, `ACCOUNT_REF_MISMATCH`, `INTENT_NOT_TODAY`, `ID_MALFORMED`, `ID_ENGINE_MISMATCH` |
| broker | `BROKER_REJECTED_<http status>` (resolved absent after a 4xx; with it `BROKER_REJECTED_ENTRY` and `BROKER_REJECTED_ENTRY_<class>`, class `FUNDS` (a 403 on buying power), `403`, `422` or `OTHER`: counted in `broker_rejected_entries` and paged once a session per class, F4), `NOT_PLACED`, `SEND_FAILED` |

**Exits, flattens and protects** are refused only by these. Nothing in the arming, entries-off, kill, latch, quote or
size families ever blocks one (#712):

| Code | Kinds | Meaning |
|---|---|---|
| `NO_TRADE` | exit, flatten, protect | no open trade for `(engine, symbol)` / `(engine, occ)` |
| `BROKER_UNREADABLE` | exit, flatten, protect | the broker cannot be read and the last view is older than its limit; re-post it (re-signed) |
| `LEASE_NOT_HELD`, `LEASE_EXPIRED`, `LEASE_FENCED`, `LEASE_MISSING`, `LEASE_STORE_UNREACHABLE` | exit, flatten, protect | another writer holds the account (H2), or this gateway's own lease has run out; while its own lease is current, an unreadable lease store does not stop risk reduction until the cut-off of a lost store (DB-3, `docs/kill-states.md`): from then on an exit or flatten is accepted and held (below) |
| `NOT_OPEN` | protect | the trade is not open (still entering, exiting, or closed) |
| `STOP_NOT_RAISED` | protect | the new stop is below the current one |
| `STOP_MOVE_DEFERRED` | protect | the move cannot be made now (the old stop's cancel is not confirmed yet, or the rate budget has no room for the whole move): the highest level asked is remembered and a later poll rests the stop at it; do not re-post (a re-post gets the same answer). How it ends is read on `GET /v1/intents/{id}`, also after a restart: `accepted` with no code once the stop rests at the level, or `refused` with `STOP_MOVE_REFUSED` when the level is given up (the bid, or with no bid the last price, is at or under it, or the broker refuses the stop there) and the stop rests on at its old price. While it waits the intent shows the level as `stop_pending`, the trade's notes say `STOP_MOVE_DEFERRED_BUDGET` again every five minutes that the budget has no room, and a wait of more than ten minutes with the trade open is paged once as a warning (`STOP_MOVE_WAITING`). Nothing is pushed to the engine: it reads the intent (the same protect posted again after that end is answered with it too, and nothing is done for it) |
| `STOP_MOVE_REFUSED` | protect | the broker refused the new stop; the old level was rested again |
| `EXIT_FAILED` | exit, flatten | an unexpected error; nothing was left bare; re-post it (re-signed) |

An exit or flatten that cannot go out now (a halt, no quote, the budget, a stop cancel not confirmed yet, a shortfall,
sells blocked) is **accepted** with `"flat": false` and lists no leg on `GET /v1/intents/{id}`: the stop stays resting,
and **the gateway does not try it again by itself. The engine posts the same intent again** (same id, re-signed) until a
leg shows. Once a sell went out, the intent is only read. Its sell settled `absent` counts as ended (`state: done`).

**One exception (DB-3).** With the lease store lost and too little time left to undo a sell, an exit or flatten sends
nothing and its answer says why: `"flat": false, "held": "EXIT_DEFERRED_DATABASE_LOST"`. The gateway remembers it and
carries it out once when the store is back, also after a restart. An exit that followed the gateway's own sell is answered
the same way once that sell was taken back. Posting it again is allowed and never sells twice.

**Held exits.** Such an exit is not a refusal and writes no `rejected` row. Its record is in its trade's file, under
`held_exits` by intent id: `codes` (why, each once, in the order first seen) and `first_at`. When it sold is in the outbox,
under the same id. A post refused for a passing reason (the lease, just after a restart) writes a row only when its codes
differ from the last row written for that id.

### Arming and the 09:20 arm-window check: one refusal list (W6)

An arming (`Gateway.pre_arm_codes`) and the 09:20 `arm-window-check` job (`jobs.readiness_codes`) take their shared
refusals from one function, `Gateway.common_arm_codes`, so the two lists cannot drift:

| Shared (both) | `ACCOUNT_DENYLISTED`, `ACCOUNT_IS_PAPER`, `ACCOUNT_REF_NOT_ALLOWED`, `ACCOUNT_MISMATCH`, `ACCOUNT_UNREADABLE` (the owner's policy for this gateway's `QD_ACCOUNT_REF`), `ACCOUNT_NOT_TRADABLE`, `ACCOUNT_FACTS_MISMATCH` (F5), `JOURNAL_MISSING`, `JOURNAL_CHAIN_BROKEN`, `RECONCILE_BLOCK`, `CONTRACT_MISMATCH`, `CALENDAR_NOT_COVERED`, `LATCHED`, `PAGER_UNVERIFIED` (no passing 09:05 pager check today with both Pushover and Telegram accepted, A9; `docs/kill-states.md`) |
|---|---|
| Arming only (the serving process's own state and the record) | the record's own checks (`ARM_NOT_STARTED`, `ARM_EXPIRED`, `ENV_MISMATCH`, the policy for the record's `account_ref`), `ACCOUNT_UNREADABLE` (no account read), `JOURNAL_FAILURE`, `LEASE_NOT_HELD` (the arming takes the lease), `RECONCILE_UNCLEAN`, `PAGER_UNVERIFIED` also when the gateway's own pager lacks Pushover or Telegram (R1), `CALENDAR_STALE` (the held calendar was not fetched on today's New York day, or none was ever fetched; `docs/kill-states.md`) |
| 09:20 only | `BROKER_UNREADABLE` (the account read failed), `NO_SESSION_TODAY` (no session today, or no calendar could be read), `GATEWAY_NOT_RUNNING`, and serve's own `RECONCILE_UNCLEAN`, `CALENDAR_NOT_COVERED` and `CALENDAR_STALE` as its health document reports them (a check missing from that document is reported as failing) |

Added to the shared list on 2026-12-18 (each was in one list only): `ACCOUNT_NOT_TRADABLE` now refuses an arming too;
the policy is checked for the gateway's own `QD_ACCOUNT_REF` at arming as well as for the record's; a missing journal
reads `JOURNAL_MISSING` at 09:20 (it read `JOURNAL_CHAIN_BROKEN`); a latch file that cannot be read is `LATCHED` at
arming (it raised); a calendar that could not be fetched at 09:20 adds `CALENDAR_NOT_COVERED` to `NO_SESSION_TODAY`.

`GATEWAY_NOT_RUNNING` (W1). The job has its own holder id (unique per process), so it never compares it with the
lease's. The gateway counts as running when (a) the lease store's row for the account is held and unexpired and its
holder and fencing token are those of the last `control@1` `lease` record in the journal (serve journals one each time
it takes a new token), and (b) serve's `/data/health.json` passes the image HEALTHCHECK's own rule: written in the last
60 s (serve writes it after every poll, every 1 to 5 s), not stamped ahead of the clock, and not `down`, and (c)
`/data/health-lease.json`, written beside it on every poll by the same rule, names that same holder and token: the
process writing the health holds the lease. A second serve that started inside the lease's life writes fresh health,
but with its own holder and no token, so the check refuses. (health@1 is a closed contract, so the lease is kept in
its own file rather than in the health document.) The lease record is journalled after the poll's protective work;
an append that fails disarms (`JOURNAL_FAILURE`), as every journal failure does. Any read that fails (the lease
store, the journal, either document) is `GATEWAY_NOT_RUNNING`. The lease store's is tried once more, 7 s later: the job
starts cold, and a first answer that is only slow must not page. Run by hand while serve is up
(`sudo systemctl start qd-execution-arm-window-check.service`), the check now lists the real reasons.

## `POST /v1/heartbeat`

Body `{}`. 200 `{"status": "ok", "codes": []}`. Send at least every 10 s; after 30 s without one the engine is in kill
state 1 and its working entries are cancelled.

## `GET /v1/intents/{intent_id}`

The intent's own record (only the engine that sent it may read it; 404 otherwise). **Every intent lists the legs it
caused**: an entry its entry leg and its protective stop; an exit, flatten or protect the sells and stops sent
because of it; a cancel none. A leg sent because of an intent is filed under that intent's id, never under the
entry's.

```json
{
  "intent_id": "qd-gap_hunter-20261201-0123456789abcdef",
  "kind": "entry",
  "status": "accepted",
  "codes": [],
  "state": "open",
  "filled_qty": 10, "avg_entry": 20.0, "held": 10,
  "stop_order_id": "b-00002",
  "stop_pending": null,
  "legs": [
    {"client_order_id": "qd-gap_hunter-20261201-0123456789abcdef-e0", "broker_order_id": "b-00001", "kind": "entry",
     "state": "filled", "broker_status": "filled", "qty": 10, "filled_qty": 10, "avg_price": 20.0},
    {"client_order_id": null, "broker_order_id": "b-00002", "kind": "protect", "state": "oto_leg",
     "broker_status": "new", "qty": 10, "filled_qty": 0, "avg_price": null}
  ]
}
```

- `status`, `codes`: the answer the intent got (`accepted`, `refused`, `unknown`, `already_protected`), the one a
  re-post would get; `received`, with no codes, when none is kept (after a restart only a refusal is).
  An entry answered `unknown` that is known since to have bought (its trade is `open`, `exiting` or `closed`) says
  `received` too, as after a restart (KO-1). While it still works, could not be found (`absent`) or ended with nothing
  bought (`aborted`), it stays `unknown` until a restart or a re-post. A re-post while it is `absent` is refused
  `NOT_PLACED`, and that answer is kept until a restart, also when the order fills after all: read `state` too.
- `state`: for an entry, the trade's: `entering`, `open`, `exiting`, `closed`, `aborted`, `absent` (the outcome could
  not be found within the window; a late fill reopens it). For any other kind: `working` while one of its legs is
  live, `done` once they have all ended, or the answer's status when it sent nothing.
- `filled_qty`: an entry's bought quantity; for any other kind, the quantity its own legs sold.
- `avg_entry`: the entry's average price. While its order has not told it, it can be the average of the position, and
  changes when the order tells its own; null when neither is known (docs/state-machine.md, FP-2). With null the options
  engine makes no exit of its own; the stop and the closes of this service do not need it.
- `stop_order_id`: an entry's current protective stop at the broker (it changes when a `protect` moves it); null for
  other kinds.
- `stop_pending`: for a `protect` answered `STOP_MOVE_DEFERRED` that still waits, the level that will be rested
  (the highest asked for its trade); null once the move has ended, and for every other intent.
- A leg's `state` is the outbox state (docs/state-machine.md). An OTO stop leg has no client order id of ours (the
  broker names it) and shows `oto_leg`.

## `GET /v1/state/{engine}` (and `GET /v1/reconcile/{engine}`)

Everything an engine needs to trade without quantdesk-api. `/v1/reconcile/{engine}` returns the `reconcile` object.

The answer does not wait for the broker for ever (B1). A poll holds the gateway's lock while its broker reads are
under way (up to the adapter's read limit each). A state read waits 1 s for that lock (`STATE_LOCK_S`: the wait
and the answer together stay inside the shortest engine read timeout; a hold is logged as slow from 2 s): behind a
healthy poll it has the lock and the answer is built fresh. When it cannot have it, it is given the **kept** answer:
this engine's state as it was last built under the lock (at the end of the last poll
that came to its end, or at this engine's own last read, whichever is later), whole. A poll keeps nothing half-way.
Only `as_of` is new: it is always the time of the answer. `reconcile.as_of`
stays the time of the broker view the last reconcile judged (a poll that ended before its reconcile does not move it), so **`as_of` less `reconcile.as_of` is at least the age of
what the answer says**; an engine that must not act on an old view checks that difference. A kept answer can lack
what happened since it was built (an intent taken, a fill the stream brought), and every field of it is that old: it
may still carry earlier `entries_off_codes`, or `protected_at_broker`; the gateway decides
nothing on it, and checks every intent again, under the lock, when it is submitted.

**When there is no kept answer to give, the read waits for the lock**, as it did before there was a kept state. That
is so:

- before the first poll or read, and when the kept answer was built **more than 15 s ago** (the gateway's monotonic
  clock; the patience of an engine's client, three tries of 5 s). A gateway that is stuck holding its lock therefore
  stops answering, and the engine's own alarm for a gateway it cannot reach fires;
- once the arming **ends or changes**: the kept answers are dropped at a disarm (a latch disarms the same way), when a
  poll reads the owner's withdrawal, and when an arming is taken or restored (a withdrawal no poll has read yet is
  not known to the gateway, and any answer may precede it by that long). An answer kept under an arming is not
  given once that arming's time is over (`arm_expires_at`), whether or not a poll has ended it yet. So **no kept
  answer says `armed: true` after the gateway knows the arming ended**, and a read that had already taken a kept
  answer when a disarm overtook it does not give it;
- once a poll has read a **kill** state other than the one in the kept answer (`kill_state`, `kill_unreadable`): that
  engine's kept answer is dropped before the kill is applied. A kill does not change `armed`. A kill written between
  two polls is not known to the gateway until the next poll reads it, and a kept answer may precede it by that long;
- after **a poll that raised**: it keeps nothing and drops what was kept, because the earlier answer may no longer be
  so (a stop that filled and was booked before the raise would still be shown resting). An engine's own read that
  then has the lock is built from the gateway's state as that poll left it, as it always was, and is kept like any
  other read.

Only an engine's own read and the end of a whole poll keep an answer: the publish beat builds the same state for the
console and keeps nothing. An answer built under the lock says what the gateway holds, as it always did: between
`arm_expires_at` and the end of the next poll (which is what ends the arming) it still says `armed: true`, with
`arm_expires_at` in the past.

`GET /v1/intents/{id}`, `/health` and `POST /v1/intents` always wait for the lock: nothing but this one read is ever
answered from what was kept, so an intent posted again (an exit, a flatten) is answered and acted on from the
gateway's own record, under the lock. A poll that held the lock for more than 2 s logs one line,
`gateway_lock_held`, with `held_s` and the slowest of its three view reads (`read`: `account`, `open_orders` or
`positions`; `read_s`); the line covers polls only.

```json
{
  "schema": "quantdesk-execution/engine_state@1",
  "as_of": "2026-12-01T15:31:00+00:00",
  "engine": "gap_hunter",
  "armed": true,
  "arm_expires_at": "2026-12-01T21:30:00+00:00",
  "disarmed_codes": [],
  "entries_off_codes": [],
  "broker_rejected_entries": {},
  "kill_state": 0,
  "kill_unreadable": false,
  "budget_usd": 5000.0, "used_usd": 200.0, "left_usd": 4800.0,
  "positions": [
    {"intent_id": "qd-gap_hunter-20261201-0123456789abcdef", "asset_class": "stock", "symbol": "ABC", "occ": null,
     "qty": 10, "avg_price": 20.0, "stop_price": 19.0, "protected_at_broker": true, "stop_order_ids": ["b-00002"],
     "broker_mark": 20.4, "broker_mark_at": "2026-12-01T15:30:58+00:00"}
  ],
  "positions_read_at": "2026-12-01T15:30:58+00:00",
  "working_orders": [
    {"client_order_id": null, "broker_order_id": "b-00002", "kind": "protect", "side": "sell", "type": "stop",
     "qty": 10, "filled_qty": 0, "limit_price": null, "stop_price": 19.0, "broker_status": "new"}
  ],
  "last_fills": [{"client_order_id": "qd-...-e0", "kind": "entry", "filled_qty": 10, "avg_price": 20.0}],
  "ledger_ok": true,
  "reconcile": {"clean": true, "codes": [], "as_of": "2026-12-01T15:31:00+00:00"}
}
```

- `kill_state` is an integer: 0 none, 1 no entries, 2 cancel all, 3 flatten (docs/kill-states.md).
- `broker_rejected_entries`: this session's broker refusals of entries by class (`FUNDS`, `403`, `422`, `OTHER`), e.g.
  `{"FUNDS": 2}` (F4). Not a latch: entries go on. Counted since the process started: after a restart the class of an
  earlier refusal is its raw HTTP status, and its page may repeat.
- `armed` is true only when the session is armed, not disarmed, and the engine has a budget. It leaves out the
  pauses that end by themselves: `entries_off_codes` lists those (`ENTITLEMENT_LOST`, `PAGE_LOST`, `PAGER_UNAVAILABLE`, `BROKER_CLOCK_STALE`, `RESULT_UNKNOWN`). Entries are
  refused while it is not empty, and it empties without the owner.
- `protected_at_broker` is true only when a resting stop for at least the whole quantity was in the broker's
  open-orders list on the last poll (an OTO leg in `held` never counts).
- `positions_read_at`: when the broker's positions were last really read (UTC; the gateway's clock, as the last good
  positions read returned); null until this process has had a good read. While the broker cannot be read the gateway
  keeps the positions of that last read and still answers, and `as_of` is always the time of the answer: `as_of` less
  `positions_read_at` is how old the gateway's view of the broker's positions is. It is given with no position held
  too. It dates that read, not each entry of `positions`, which are the gateway's own trades: a fill the stream
  brought since is in `qty` and does not move it. The snapshot does not carry it.
- `client_order_id` is null for an OTO stop leg.
- `broker_mark`, `broker_mark_at`: the broker's own mark for the position (its positions row's `current_price`),
  exactly as the gateway's latest good positions read gave it, and the time that read came back (UTC; the gateway's
  clock, taken as the positions read returns, so it can be a little earlier than `reconcile.as_of`, which is taken
  when the whole view is in). A second price for an engine whose own quote read failed, never a quote: the snapshot's
  `mark_price` and `mark_at` are another price (the middle of the last market-data quote the gateway used, clamped
  at zero) and are not in this answer. `broker_mark_at` is never the time of the answer: `as_of` less
  `broker_mark_at` is how long ago the gateway was given the price (the read itself took some of the time before
  that), and a poll whose read failed leaves both as the last good read gave them. `broker_mark` is a number, zero
  or more; a zero the broker gave is passed on as zero. Both are null, and only together, when that read did not
  show the position (a positions read lagging a fill), when the broker's row carried no price, or when its price was
  negative, not a number, or too large to be carried as a JSON number (never `Infinity`): never a clamp, a stand-in
  zero or a quote. The gateway makes no order decision on either.

## Read-only relays for market-data (no caller credential)

market-data may not reach the trading host; execution relays four reads. Bodies are the broker's, unchanged. Each is
cached (calendar 1 h, clock 1 s, option contracts 60 s, assets 5 min). Fresh relay reads have their own budget, 40 a
minute, separate from the gateway's own (docs/alpaca-facts.md): past it the answer is 503 `RELAY_BUDGET`. A relay
never uses the gateway's routine or protective share. Any broker failure is 503 `UPSTREAM_UNAVAILABLE`; a malformed
query is 400 `BAD_REQUEST`.

| Route | Broker route | Query passed through |
|---|---|---|
| `GET /calendar?start=YYYY-MM-DD&end=YYYY-MM-DD` | `/v2/calendar` | `start`, `end` (both required) |
| `GET /clock` | `/v2/clock` | none |
| `GET /option/contracts/{ROOT}?...` | `/v2/options/contracts?underlying_symbols={ROOT}` | `expiration_date`, `expiration_date_gte`, `expiration_date_lte`, `type`, `strike_price_gte`, `strike_price_lte`, `status`, `limit`, `page_token`, `root_symbol`, `style` |
| `GET /assets?...` | `/v2/assets` | `status`, `asset_class`, `exchange`, `attributes` |

`GET /health` answers the `quantdesk/health@1` document (503 when the journal is down). Its `pager` check is `degraded` with `PAGER_UNAVAILABLE` or `PAGE_LOST` while entries are off for either (the status is then `degraded`, never `down`).

## Calls execution makes

| To | Call | When |
|---|---|---|
| market-data `http://market-data:8081` | `GET /quote/{symbol}`, `GET /option/quote/{occ}` | every entry (the guard) and every collared exit; `halt.state` other than `trading`, or `usable: false`, refuses an entry; a halted or unknown state defers an exit |
| market-data | `GET /halt/SPY` (`market_wide.halted`) | every poll (market-wide breaker = kill 1; unreadable = halted) |
| market-data | `GET /entitlement` | every poll: three failures over at least 90 s turn entries off (`ENTITLEMENT_LOST`), never a disarm; a good read turns them back on |
| market-data | `POST /arrival` `{"intent_id", "symbol"}` or `{"intent_id", "occ"}` | when an intent is accepted (TCA); a failure never affects the order |
| the broker | `GET /v2/calendar` (today − 10 to today + 45 days) | at the start, then once each New York day at the first poll of the day, and whenever no calendar is held or the held one does not answer for today. An empty answer is a failed read. A failed read never replaces a held calendar: it is kept, it answers only for the dates it covers, and the condition `CALENDAR_REFETCH_FAILED` is paged once a day until a read succeeds; the next try comes after 60 s (10 s with no calendar held), so the tries stay inside the routine pool. A calendar with no session today is held against the broker clock (read every 30 s): when the clock, read today, shows the market open or its next open or close today, the calendar does not answer for today (entries refused with `CALENDAR_NOT_COVERED`, every held option treated as expiring today, the calendar read again each minute) and `CALENDAR_CONTRADICTS_CLOCK` is paged; no session is ever taken from the clock. What the clock showed is kept for the New York day, so the page is not cleared after the close while the calendar is still wrong. When the calendar has a session today and the clock shows another close for today, `CALENDAR_CONTRADICTS_CLOCK` is paged as well and the session-end flatten, the expiry flatten and the do-not-exercise instruction are timed off the earlier of the two closes; the clock's close never allows an entry. A reading stamped today that finds the market shut inside the session the calendar gives for today (a half day the calendar does not have, met after its close) is the same contradiction, and entries are refused from that first reading. One reading moves no close: only when a later, distinct reading, at least 30 s on by the broker's stamps and by the gateway's own clock alike, and with no open reading between, also finds the market shut are those three timed off no later than the first of them. A reading that finds the market open ends it, and makes the day's do-not-exercise sweep due again if it was done only because of those readings; a calendar fetched later that has the real close ends it too. A broker clock that is not being read (`BROKER_CLOCK_STALE`) is listed in `entries_off_codes` of the engine state and as the `broker_clock` check of the health document. A calendar fetched later in the day never makes today less strict: a calendar that covers today is not replaced by one that does not, of two closes for today the earlier stands, and when the later calendar has no session today the close first known still times the flatten and no entry is allowed (`CALENDAR_NOT_COVERED`). Entries also need the clock itself: while the last read of it failed, or the last good reading is older than 90 s, an entry is refused with `BROKER_CLOCK_STALE`; exits and flattens are not held back by it. The clock read has the calendar's short timeout (1 s to connect, 2 s to read). The clock is read in a try of its own: a clock that cannot be read never costs the poll its view of the account, the orders and the positions, is tried again after 30 s, and is paged as `BROKER_CLOCK_UNREADABLE` (once a day while it lasts, resolved by a good read). A close the clock shows that is not the calendar's is a contradiction like any other: entries are refused for the rest of the New York day. The expiry job (11:55 and 14:55 New York) reads the clock itself before it decides, and does not believe a calendar with no session today until that read has succeeded (a failed try, then `DNE_SWEEP_FAILED`). The calendar read has its own short timeout (1 s to connect, 2 s to answer); a held calendar is fetched after the protective work of the poll, a first one before it. While no calendar has been held since the start, `CALENDAR_UNAVAILABLE` is paged from the first failed read and resolved by the first good one. With no calendar that has a session today (none held, one that does not cover today, one the clock contradicts) the protective rules, and only they, take today's close from the broker clock: the close of a reading taken today that said the market was open and closes later today, kept from that reading until the New York day changes (the earlier, of two), whether or not the clock or the view can still be read. Every trade is flat ten minutes before it, every option 75 minutes before it, and 65 minutes before it the do-not-exercise instruction goes to the options whose symbol carries today's date, or a date before the next open that reading gave (a Saturday date, on Friday); one whose date cannot be read is instructed too. A refused instruction makes the sweep a failed try: it is tried again at each poll for the retry window (only what was refused is sent again), then `DNE_SWEEP_FAILED` is paged. Once the poll's sweep has succeeded it is marked on disk for the day, and the expiry job answers OK on that mark when it has no calendar of its own to go by. No session, open or calendar is built from it and no entry is allowed by it. With a trade open and no calendar that answers for today, `CALENDAR_MISSING_TRADE_OPEN` is paged once a day while it lasts |
| api `http://api:8000` | `GET /control/state` (signed request line, key `qd_publish_key`, id `QD_API_KEY_ID`, default `gateway-1`) | every poll: the arming record and the owner's `close_deliveries` requests |
| api | `POST /ingest/disarm` (a control@1 `disarm` record) | whenever execution disarms itself |
| api | `POST /ingest/snapshot`, `/ingest/order_events` (up to 500, `intent_received.raw` holds the intent JSON), `/ingest/health` | every 60 s, and within about a second of a journalled order step (sent, the broker's answer, a partial, a fill, a cancel, a refusal, a stop resting). Two publishes that events start are at least 1 s apart, and at least one second per signed send of the first (2 without order events, 3 with), so a burst of events is one publish per wait, never one per event. The snapshot and the health document go first, then the order events, oldest first, 500 a send; a full batch the api took is followed by the next one, after one second per send just made (3 s after the publish, then a batch a second), until a batch is short, so nothing waits for the next 60 s publish; a 60 s tick that falls in such a run makes its next step a whole publish, so the snapshot and the health document keep their cadence; a tick that falls in the last step gets one whole publish right after it (after a restart every order event of the journal is sent again, 500 a second, and the api answers a repeat as a duplicate). One publish runs at a time, from its own thread and its own api client; the gateway lock is held only to build the snapshot and the health document, never for a send or for the journal read. A publish that cannot have that lock within 0.5 s (a poll is holding it) skips the beat (`publish_lock_busy` is logged when the lock becomes busy and `publish_lock_free` when it clears, not at every beat); the beat is owed, and the watching thread runs it again at its next look (every 0.25 s, half a second of waiting for the lock each time) until the documents are built. Order events move on only on a 200: a 409 (the api holds a different event under the same key), a 422 and a 413 (the batch is too large; not paged while it can be made smaller) store nothing of the batch and are never counted as delivered. After any of them, the batch is halved at each refusal and doubled at each batch taken, so the events before the refused one are delivered and that one is sent alone (from a full batch: up to 27 sends, up to 18 of them refused). Alone: after the api has called one `INVALID` three times in a row, the event after it is sent alone, and only when the api takes that one is the refused event passed over (`ORDER_EVENT_SKIPPED`); with no later event, or when the api does not take it either, nothing is passed over and the feed is held and paged, because an api that refuses every event has a fault that is not in one event; one ahead of the api's clock is set aside (`ORDER_EVENT_AHEAD_OF_CLOCK`; at most 100) so the events after it go on, and is sent again at every publish until it is taken (if the api then refuses it for another reason it is never dropped: it is paged as a conflict or a refusal, logged once, and sent again after the other events set aside); a conflict (`ORDER_EVENTS_CONFLICT`) or any other refusal (`ORDER_EVENTS_REFUSED`) is never passed over: it is sent again at each publish and the events after it wait, while the snapshot and the health document keep going. Order events that are not taken for 10 minutes, whatever the reason (a 503 included: an api that is restarting answers it for a moment), and at once on a 401 or a 403, are paged (`ORDER_EVENTS_UNDELIVERED`). A journal whose new part the feed cannot read (a chain that breaks, a file that shrank or was replaced, a line too long) is paged at once (`ORDER_EVENTS_JOURNAL_UNREADABLE`) and again as undelivered after the same 10 minutes; the snapshot and the health document keep going out. These six pages are sent one priority lower (4) than the gateway's other pages (5): they are about the api's copy of the events, and a lost one must not turn entries off. (The loss of a priority-5 page is handed by the pager to its next caller, once; when that caller is a page or a resolve and not the entry gate, `runtime.Pages` keeps it for the gate's next check, so it still turns entries off.) They and their log lines (`order_events_refused`, `order_event_refused`, `order_event_skipped`, `order_event_set_aside`, `order_event_set_aside_refused`, `order_event_delivered_late`, `order_events_undelivered`) carry journal seqs and counts only. What is set aside or passed over is kept in memory: after a restart the whole journal is sent again. The journal is read a part at a time, on the publishing thread: each read starts at the byte where the last one ended, takes the lines written since and checks their chain against the last line read before, so its cost does not grow with the journal; while the journal's seq is what it was at the last read, the file is not opened. A read holds the ledger's shared lock, which an append on the order path waits for, for at most 4 MiB of file; after a restart the journal is read from its first line again, in such parts, as the events are sent. A new part that does not continue the chain, or a file shorter than what was read, stops the feed (the publish is not ok) and nothing is skipped. An event is marked delivered by its journal line, not by its `seq`. Order events journalled after an outage of the journal are written with the seq of the line they become; a journal written before this change may hold several events of one intent under one seq, and the api then answers the second as a conflict, which is held and paged as any conflict is. A publish the api did not take, a tick that found a publish in flight, and a watching thread that ended are log lines (`publish_failed`, `publish_recovered`, `publish_skipped`, `publish_watcher_error`, `publish_watcher_restarted`); the 60 s tick starts the watching thread again |
| Alpaca `api.alpaca.markets` | REST and `wss://api.alpaca.markets/stream` | through the explicit proxy `QD_PROXY_URL` (environment proxy variables are ignored) |

### The snapshot's SLO numbers (`engines[].slo`, snapshot@1)

Per engine, built by `Gateway.slo` at every publish. Each is null until there is something to measure (an engine that never
traded in this process shows nulls, not zeros) and is clamped into the contract's range, 0 to 1e9.

| Field | What it measures |
|---|---|
| `order_ack_p95_ms` | 95th percentile (nearest rank), over today's legs of the engine, from the outbox's `sent` record to the broker's first answer (`broker_response` or a refusal). Left out: a send whose answer was lost (`TRANSPORT_UNKNOWN`), and a send whose answer came after a restart (`ack_unmeasured`: the gap is downtime). Rebuilt from the journal on a restart |
| `quote_age_ms` | the age of the quote the engine's last entry was checked on, at that moment; null 120 s after that check (otherwise it would look live) |
| `journal_lag_ms` | the journal's write time (fsync) for the engine's records, 95th percentile of the last 100; after a journal failure (H4), the age of the engine's oldest record still waiting in the backlog (an order event's `ts`, an intent's `created_at`) |
| `heartbeat_age_s` | seconds since the engine's last `POST /v1/heartbeat` (over 30 s is kill state 1 for that engine) |

## What the snapshot carries for the console (core 0.2.0)

`POST /ingest/snapshot` sends core's `snapshot.schema.json` (`quantdesk/snapshot@1`). Since core 0.2.0 it also fills
the optional fields below, all from what the gateway already holds; nothing extra is read to fill them.

| Field | Where | Source |
|---|---|---|
| `mark_price`, `mark_at` | each position | the mid and timestamp of the **last quote the OMS used for that trade** (stop-limit watch, exits, flatten). Null when none was used since the process started (a stock under a plain stop reads no quote); never the broker's mark, never a guess. A mid may be 0. |
| `entries_off_codes` | each engine | the gateway's entries-off pauses (`ENTITLEMENT_LOST`, `PAGE_LOST`, `PAGER_UNAVAILABLE`, `BROKER_CLOCK_STALE`, `RESULT_UNKNOWN`), the same list as `GET /v1/state/{engine}` |
| `disarmed_codes` | each engine | the session's disarm codes (the same list as `GET /v1/state/{engine}`) |
| `gross_usd` | account | every broker position from this poll's positions read, at cost (`|qty| × avg entry × 100 for options`), exactly as the entry guard counts gross |
| `broker_position_count` | account | non-zero positions in the same read, whatever engine (or none) holds them |
| `deliveries[]` | account | `/data/deliveries.json`: `{id, symbol_ref_only: false, qty, kind, date, closed}`. **The symbol is never sent**; the id (`dlv-YYYYMMDD-nnnn`) is what the owner's `close_delivery` control names. `kind` is `exercise` or `assignment` from that day's OPEXC/OPASN activities, null when they do not say which. A delivery whose position is flat is kept as `closed: true` (its id is never reused) and dropped 30 days after its date. |

Codes that would not fit the contract's `[A-Z0-9_]{2,32}` are rewritten (upper case, other characters to `_`,
truncated), never dropped. **Deploy order:** quantdesk-api must be on core 0.2.0's contracts first; an api on 0.1.0
refuses a snapshot carrying these fields.
