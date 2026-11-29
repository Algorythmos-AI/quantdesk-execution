# Execution's API: what the engines and market-data call

One HTTP listener, port **8000**, inside the compose networks only (nothing is published on the host):
`http://execution:8000` on `qd-engines` (gap-hunter, options-clone) and on `qd-internal` (api, market-data).
JSON bodies, `Cache-Control: no-store`. Times are ISO-8601 with an explicit offset. Codes are `[A-Z0-9_]{2,32}`.

## Authentication (engine routes `/v1/*`)

Each engine has a machine key: core's HMAC headers, the same signer as its snapshots (`quantdesk_core.publish`).

```
x-qd-timestamp: 1764421800                 # unix seconds, within ±300 s of execution's clock
x-qd-key-id:    gap-hunter-1               # the key id; execution maps it to ONE engine
x-qd-signature: sha256=<hex>               # HMAC-SHA256(key, "<ts>." + what)
```

`what` is the request body for a POST, and the request line `GET <path>[?<query>]` for a GET (the query exactly as
sent). A POST signature is accepted once: an identical POST is a replay (401); re-sign a retry at a later second.
Execution holds the keys in the secret file `qd_engine_keys`:
`{"gap-hunter-1": {"engine": "gap_hunter", "key": "..."}, "options-clone-1": {"engine": "options_clone", "key": "..."}}`.
An intent, heartbeat or read for any engine other than the key's is refused.

## `POST /v1/intents`

Body: one `quantdesk/intent@1` document (core contract). The gateway validates it, recomputes the `intent_id` from its
terms and the New York session date in the id (it must be today), applies the guard, journals it and sends it.
Idempotent on `intent_id`.

| Status | When | Body |
|---|---|---|
| 202 | accepted | `{"status": "accepted", "codes": [], "intent_id": "qd-...", "qty": 7, "state": "entering"}` (entries; `qty` is the size actually sent, never more than asked) or `{"status": "accepted", "codes": [], "flat": false, "state": "open"}` (exit, flatten, protect) |
| 200 | the same intent again (same terms; a later `created_at` is not a difference) | `{"status": "duplicate", "codes": [], "intent_id": "qd-..."}` |
| 409 | the id is known, or does not match, with different terms (H3) | `{"status": "refused", "codes": ["DUPLICATE_TERMS_DIFFER"]}` or `["ID_TERMS_MISMATCH"]` |
| 422 | refused by the gateway | `{"status": "refused", "codes": ["KILL_1", "QUOTE_STALE", ...]}` |
| 400 | not an intent@1 document | `{"status": "refused", "codes": ["INTENT_INVALID"]}` |
| 401 | missing, bad, stale or replayed signature | `{"status": "refused", "codes": ["UNAUTHENTICATED"]}` |

What each `kind` does:

- `entry`: a buy, `order.type` `limit` or `stop_limit`, `order.tif` `day`, `order.ttl_s` 1..600,
  `protection.stop_price` required. Stocks go out as an OTO with
  the stop leg; options as a limit, with a single-leg stop rested after the fill. `order.ttl_s` is the entry's life:
  when it runs out unfilled the gateway cancels it.
- `protect`: raise the trade's stop to `protection.stop_price` (never lowered: `STOP_NOT_RAISED`).
- `exit`: sell up to `qty` of the trade's own lots at `order.limit_price`, or a collared marketable limit when it is
  null. A partial exit rests the remainder's stop first.
- `flatten`: close everything the trade holds (collared limits, a market order only as the last resort).

**Expiry day (options).** Times are measured back from the session close: no openings at close−90 min, flat at
close−75, do-not-exercise at close−65. A 16:00 close gives 14:30, 14:45, 14:55; a 13:00 half day gives 11:30, 11:45,
11:55.

A trade is found by `(engine, symbol)` for stocks and `(engine, occ)` for options; `NO_TRADE` when there is none.

**Withdrawing an entry.** `kind: cancel` with `target_intent_id` (core 20e56707): the gateway cancels the target
entry's working order, confirms it, and answers 202 `{"status": "accepted", "confirmed": true, "filled_qty": n}`. A
fill that landed meanwhile is honoured and protected like any other. A cancel never exits a position: with no working
entry the answer is 422 `NO_WORKING_ENTRY` (or `NO_SUCH_INTENT`), journalled as `cancel_refused`. Every entry also
carries `ttl_s` (1 to 600 s, `tif: day`, core's rule): when it runs out unfilled the gateway cancels it.

Refusal codes an engine will see, by family:

| Family | Codes |
|---|---|
| arming | `NOT_ARMED`, `ARM_NOT_STARTED`, `ARM_EXPIRED`, `ENV_MISMATCH`, `ACCOUNT_*`, `DISARMED_<reason>` (`LATCH`, `JOURNAL_FAILURE`, `RECONCILE_MISMATCH`, `CLOCK_SKEW`, `CONTRACT_MISMATCH`, `ARM_SOURCE_UNREACHABLE`) |
| kill | `KILL_1`, `KILL_2`, `KILL_3`, `KILL_UNREADABLE`, `MARKET_WIDE_HALT`, `ENGINE_HEARTBEAT_LOST` |
| state | `LATCH_DAY`, `LATCH_WEEK`, `LATCH_CORRELATED`, `LATCH_ENGINE`, `LEASE_NOT_HELD`, `RECONCILE_UNCLEAN`, `BROKER_VIEW_STALE`, `ACCOUNT_UNREADABLE`, `OUTCOME_UNKNOWN`, `JOURNAL_FAILURE` |
| time | `CALENDAR_NOT_COVERED`, `MARKET_CLOSED`, `OUTSIDE_ENTRY_WINDOW` (open to close minus 10 min), `EXPIRY_NO_OPENINGS` |
| quote | `QUOTE_MISSING`, `QUOTE_STALE`, `QUOTE_FUTURE_DATED`, `QUOTE_BEFORE_OPEN`, `QUOTE_FEED_NOT_ALLOWED`, `QUOTE_NOT_USABLE`, `QUOTE_CROSSED_OR_LOCKED`, `SPREAD_TOO_WIDE`, `PRICE_COLLAR`, `HALTED` |
| size | `SIZE_ZERO`, `MAX_POSITIONS`, `CONCENTRATION`, `ORDER_RATE`, `ALREADY_HELD`, `ENTRY_WITHOUT_PROTECTION`, `ENTRY_NOT_A_BUY` |
| ids | `ENGINE_NOT_AUTHENTICATED`, `ENGINE_UNKNOWN`, `ACCOUNT_REF_MISMATCH`, `INTENT_NOT_TODAY`, `ID_MALFORMED`, `ID_ENGINE_MISMATCH` |
| manage | `NO_TRADE`, `NOT_OPEN`, `STOP_NOT_RAISED`, `STOP_MOVE_DEFERRED`, `STOP_MOVE_REFUSED`, `BROKER_UNREADABLE` |

Exits are refused only by `NO_TRADE`, `BROKER_UNREADABLE` and `LEASE_*` (one writer per account, H2); nothing in the arming, kill, latch, quote or size families
ever blocks an exit (#712). An exit into a halt is accepted and deferred (`"flat": false`).

## `POST /v1/heartbeat`

Body `{}`. 200 `{"status": "ok", "codes": []}`. Send at least every 10 s; after 30 s without one the engine is in kill
state 1 and its working entries are cancelled.

## `GET /v1/intents/{intent_id}`

The intent's lifecycle (only the engine that sent it may read it; 404 otherwise).

```json
{
  "intent_id": "qd-gap_hunter-20261201-0123456789abcdef",
  "kind": "entry",
  "state": "open",
  "filled_qty": 10, "avg_entry": 20.0, "held": 10,
  "legs": [
    {"client_order_id": "qd-gap_hunter-20261201-0123456789abcdef-e0", "kind": "entry", "state": "filled",
     "broker_status": "filled", "qty": 10, "filled_qty": 10, "avg_price": 20.0}
  ]
}
```

`state` is the trade's: `entering`, `open`, `exiting`, `closed`, `aborted`, `absent` (the entry's outcome could not
be found within the window; a late fill reopens it), or `received`/`sent` for a non-entry intent. Leg `state` is the
outbox state (docs/state-machine.md).

## `GET /v1/state/{engine}` (and `GET /v1/reconcile/{engine}`)

Everything an engine needs to trade without quantdesk-api. `/v1/reconcile/{engine}` returns the `reconcile` object.

```json
{
  "schema": "quantdesk-execution/engine_state@1",
  "as_of": "2026-12-01T15:31:00+00:00",
  "engine": "gap_hunter",
  "armed": true,
  "arm_expires_at": "2026-12-01T21:30:00+00:00",
  "disarmed_codes": [],
  "kill_state": null,
  "kill_unreadable": false,
  "budget_usd": 5000.0, "used_usd": 200.0, "left_usd": 4800.0,
  "positions": [
    {"intent_id": "qd-gap_hunter-20261201-0123456789abcdef", "asset_class": "stock", "symbol": "ABC", "occ": null,
     "qty": 10, "avg_price": 20.0, "stop_price": 19.0, "protected_at_broker": true, "stop_order_ids": ["b-00002"]}
  ],
  "working_orders": [
    {"client_order_id": null, "broker_order_id": "b-00002", "kind": "protect", "side": "sell", "type": "stop",
     "qty": 10, "filled_qty": 0, "limit_price": null, "stop_price": 19.0, "broker_status": "new"}
  ],
  "last_fills": [{"client_order_id": "qd-...-e0", "kind": "entry", "filled_qty": 10, "avg_price": 20.0}],
  "ledger_ok": true,
  "reconcile": {"clean": true, "codes": [], "as_of": "2026-12-01T15:31:00+00:00"}
}
```

`protected_at_broker` is true only when a resting stop for at least the whole quantity was in the broker's
open-orders list on the last poll (an OTO leg in `held` never counts). `armed` is true only when the session is armed,
not disarmed, and the engine has a budget. `client_order_id` is null for an OTO stop leg (the broker names it).

## Read-only relays for market-data (no caller credential)

market-data may not reach the trading host; execution relays four reads. Bodies are the broker's, unchanged. Each is
cached (calendar 1 h, clock 1 s, option contracts 60 s, assets 5 min) and fresh reads are capped at 40 a minute, on top
of the gateway's own 120 (docs/alpaca-facts.md): past that the answer is 503 `RELAY_BUDGET`. Any broker failure is 503
`UPSTREAM_UNAVAILABLE`; a malformed query is 400.

| Route | Broker route | Query passed through |
|---|---|---|
| `GET /calendar?start=YYYY-MM-DD&end=YYYY-MM-DD` | `/v2/calendar` | `start`, `end` (both required) |
| `GET /clock` | `/v2/clock` | none |
| `GET /option/contracts/{ROOT}?...` | `/v2/options/contracts?underlying_symbols={ROOT}` | `expiration_date`, `expiration_date_gte`, `expiration_date_lte`, `type`, `strike_price_gte`, `strike_price_lte`, `status`, `limit`, `page_token`, `root_symbol`, `style` |
| `GET /assets?...` | `/v2/assets` | `status`, `asset_class`, `exchange`, `attributes` |

`GET /health` answers the `quantdesk/health@1` document (503 when the journal is down).

## Calls execution makes

| To | Call | When |
|---|---|---|
| market-data `http://market-data:8081` | `GET /quote/{symbol}`, `GET /option/quote/{occ}` | every entry (the guard) and every collared exit; `halt.state` other than `trading`, or `usable: false`, refuses an entry; a halted or unknown state defers an exit |
| market-data | `GET /halt/SPY` (`market_wide.halted`) | every poll (market-wide breaker = kill 1; unreadable = halted) |
| market-data | `POST /arrival` `{"intent_id", "symbol"}` or `{"intent_id", "occ"}` | when an intent is accepted (TCA); failure never affects the order |
| api `http://api:8000` | `GET /control/state` (signed request line, key `qd_publish_key`, id `QD_API_KEY_ID`, default `gateway-1`) | every poll: the arming record |
| api | `POST /ingest/disarm` (a control@1 `disarm` record) | whenever execution disarms itself |
| api | `POST /ingest/snapshot`, `/ingest/order_events` (up to 500, `intent_received.raw` holds the intent JSON), `/ingest/health` | every 60 s |
| market-data | `GET /entitlement` | every poll: not `ok` disarms (E8) |
| Alpaca `api.alpaca.markets` | REST and `wss://api.alpaca.markets/stream` | through `HTTPS_PROXY` |
