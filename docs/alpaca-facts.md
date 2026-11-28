# Alpaca facts this gateway relies on

Checked on 2026-11-29 in Alpaca's official documentation (docs.alpaca.markets, read with Alpaca's documentation
tools). Each fact names the page it was read on. A fact marked **unverified** is assumed by the code in the safest
direction and must be confirmed by the owner (with Alpaca support or a paper-production experiment, plan section 10).

## Verified

| # | Fact | Where the code relies on it | Source |
|---|---|---|---|
| 1 | Bracket and OTO legs are not active until the entry is **completely** filled; cancelling any order of the group cancels the rest. | `protect/stocks.py` (H1: a partial fill is unprotected; cancel the parent, which cancels the held leg) | https://docs.alpaca.markets/us/docs/orders-at-alpaca (Bracket Orders, OTO Orders) |
| 2 | OTO is `order_class: "oto"` with one of `take_profit` / `stop_loss`; the stop-loss leg is a stop, or a stop-limit when `limit_price` is given. OTO replacement is "not supported yet". | `broker/alpaca.py::order_body`; stop moves are cancel, confirm, new stop (never PATCH) | https://docs.alpaca.markets/us/docs/orders-at-alpaca (OTO Orders) |
| 3 | A stop-loss leg's stop price must be at least $0.01 below the base price (the entry's limit for a limit entry). | engines' stops; a refusal surfaces as a 4xx | https://docs.alpaca.markets/us/docs/orders-at-alpaca (Threshold on stop price) |
| 4 | Order responses with legs carry `group_id` and `group_role` (`entry`, `stop_loss`, `take_profit`); legs have broker-generated client order ids and show status `held` before activation; the stream does not populate `legs`. | `reconcile/poll.py` links legs by group id (C5); `held` is never protection (`broker/statuses.py`) | Trading API reference: POST /v2/orders (BracketOrderResponse example, `group_id`, `OrderGroupRole`) |
| 5 | Options order classes are `simple` and `mleg` only (no bracket, OCO or OTO); option order types are `market`, `limit`, `stop`, `stop_limit`, the stop types for single-leg orders only; option TIF is `day` or `gtc`. | `protect/orders.py` rests a single-leg stop after the fill (C2); `OrderRequest` refuses an OTO for options | https://docs.alpaca.markets/us/docs/options-trading (Placing an Order); Trading API reference: POST /v2/orders (OrderClass, OrderType, TimeInForce) |
| 6 | `client_order_id` is at most 128 characters. Ours are at most 58 (core). | `quantdesk_core.ids.client_order_id` | Trading API reference: POST /v2/orders (CreateOrderRequest) |
| 7 | The OrderStatus enum: new, partially_filled, filled, done_for_day, canceled, expired, replaced, pending_cancel, pending_replace, accepted, pending_new, accepted_for_bidding, pending_review, stopped, rejected, suspended, calculated, held. An order may be cancelled until it is filled, canceled or expired; `pending_replace` rejects a cancel. | `broker/statuses.py` (M2; unknown statuses are working and paged) | Trading API reference: POST /v2/orders (OrderStatus); https://docs.alpaca.markets/us/docs/orders-at-alpaca (Order Lifecycle) |
| 8 | Sub-penny rule: at most 2 decimals at or above $1.00, 4 below, for limit and stop prices. | `broker/ticks.py` (M3) | https://docs.alpaca.markets/us/docs/orders-at-alpaca (Sub-penny increments) |
| 9 | trade_updates: connect to `wss://api.alpaca.markets/stream`; send `{"action":"auth","key","secret"}`; expect stream `authorization` with `status: authorized`; send `{"action":"listen","data":{"streams":["trade_updates"]}}`; expect stream `listening`. Messages are `{"stream":"trade_updates","data":{"event","order",...}}` with `price`, `qty`, `position_qty`, `timestamp`, `execution_id` on fills. Events: new, fill, partial_fill, canceled, expired, done_for_day, replaced, accepted, rejected, pending_new, stopped, pending_cancel, pending_replace, calculated, suspended, order_replace_rejected, order_cancel_rejected. Frames may be binary. In-stream errors send `{"action":"error"}` and close. | `broker/stream.py` (host from core) | https://docs.alpaca.markets/us/docs/websocket-streaming |
| 10 | `GET /v2/orders`: `status` open/closed/all; `limit` max 500; `after`/`until` (exclusive, by submission time); `direction`; `nested`; `symbols`; `after_order_id`/`before_order_id` (not with `after`/`until`). No client-order-id prefix filter: the search is filtered here. | `broker/alpaca.py::_paged_orders`, `outbox/resolver.py` (C1, M3) | Trading API reference: GET /v2/orders |
| 11 | `GET /v2/orders:by_client_order_id?client_order_id=` is the lookup by client id. | `broker/alpaca.py::get_by_client_id` | Trading API reference: GET /v2/orders:by_client_order_id |
| 12 | `DELETE /v2/orders/{id}`: 204 accepted, 422 no longer cancelable. A cancel is confirmed only by reading a terminal status. | `broker/alpaca.py::cancel`, `oms/sender.py::confirm_terminal` | Trading API reference: DELETE /v2/orders/{order_id} |
| 13 | Positions carry `qty_available`: shares not tied up in open orders. | `broker/alpaca.py::parse_position` | Trading API reference: GET /v2/positions; https://docs.alpaca.markets/us/docs/options-trading-overview (position example) |
| 14 | Wash-trade protection: an order that could execute against the account's own opposite-side open order is rejected with HTTP 403. A sell market or stop always washes against a working buy; a sell limit or stop-limit when the buy's limit is at or above it. Bracket, OCO and trailing stops are exempt; OTO is not in the exempt list. The message text is not documented. | H1: no standalone stop until the parent buy's cancel is confirmed; a 403 is never told apart by its text | https://docs.alpaca.markets/us/docs/user-protection |
| 15 | `GET /v2/account/activities/FILL`: `date`, `after`, `until`, `direction`, `page_size` 1-100, `page_token` (last id); FILL rows have `id`, `transaction_time`, `type` (fill / partial_fill), `price`, `qty`, `side`, `symbol`, `order_id`, `cum_qty`, `leaves_qty`. | `broker/alpaca.py::fills`, `reconcile/eod.py` | Trading API reference: GET /v2/account/activities/{activity_type} |
| 16 | `POST /v2/positions/{symbol_or_contract_id}/do-not-exercise` stops the automatic exercise of an ITM long option (auto-exercise is the default at $0.01 ITM). | `gateway.dne_sweep` (H8) | Trading API reference: POST /v2/positions/{symbol_or_contract_id}/do-not-exercise; https://docs.alpaca.markets/us/docs/options-trading (Expiration) |
| 17 | Expiry day: new opening orders on same-day contracts stop at 15:15 ET (15:30 for broad-based ETFs such as SPY and QQQ); auto-liquidation from 15:30 (15:45); closing orders stay allowed. | H8: our openings stop at 15:00, flat by 15:10 | https://docs.alpaca.markets/us/docs/options-expiration-0-dte-faq-1 |
| 18 | `GET /v2/account`: `equity`, `last_equity` (previous session's 16:00 equity), `buying_power`, `options_buying_power`, `trading_blocked`, `account_blocked`, `status`, `account_number`. `pattern_day_trader` and `daytrade_count` are not in the schema. | sizing (C6), latches, M5 | Trading API reference: GET /v2/account; https://docs.alpaca.markets/us/docs/understanding-finras-new-intraday-margin-rule-and-the-end-of-pdt-1 |
| 19 | `GET /v2/clock`: `timestamp`, `is_open`, `next_open`, `next_close`; 429 responses carry `X-RateLimit-*` headers. | clock skew (core `SkewMonitor`), the relay | Trading API reference: GET /v2/clock |
| 20 | Option exercise, assignment and expiry are non-trade activities (OPEXC, OPASN, OPEXP, OPTRD), not stream events; they must be polled. | the EOD reconcile reads activities | https://docs.alpaca.markets/us/docs/options-trading-overview; https://docs.alpaca.markets/us/docs/options-trading (Assignment) |

## Unverified (assumed, safest direction)

| Fact | What the code assumes | Who confirms |
|---|---|---|
| The Trading API allows 200 requests a minute per account | the relay takes at most 40 fresh reads a minute; sends are never retried | owner (Alpaca support) |
| `GET /v2/orders:by_client_order_id` answers 404 for an unknown id (the spec shows only 200) | a 404 is evidence, never proof: pending, history search, bounded window (C1) | paper experiment 4 (plan section 10) |
| An OTO parent may be a stop-limit | supported, but an engine should prefer limit entries until confirmed; a refusal is a 4xx and the trade aborts | paper experiment 1 |
| What happens to an OTO's held leg when the parent is partially filled and then cancelled | the held leg is cancelled with its group (fact 1); the gateway confirms the leg terminal before a standalone stop | paper experiment 1 |
| Option tick sizes ($0.05 above $3 for non-penny classes) | prices go out in cents; a refused tick is a 4xx refusal, never a guessed price | owner |
| A 429 on a send means "not processed" | treated as refused, retried by the next poll for protection; reconcile would find any order that did arrive | paper experiment 6 |
| The Broker-API options page says "market and limit" while the Trading-API page lists stop and stop-limit for single legs | the Trading-API page (fact 5) is the one that applies; paper experiment 2 confirms an option stop rests and triggers | paper experiment 2 |

## Conflicts recorded

- **DNE timing.** The expiry FAQ asks for do-not-exercise instructions before **15:00 ET**; later requests are best
  effort. This repository's sweep is scheduled at 15:12 (as specified). It is a backstop: the 15:10 flatten means
  nothing should be held at 15:12. Recommendation for the owner: move the sweep to 14:55, or add a 14:55 run.
- **Opening cut-off.** The broker stops openings at 15:15 (15:30 for broad ETFs); ours stop at 15:00, inside both.
