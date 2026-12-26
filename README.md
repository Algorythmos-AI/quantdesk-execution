# quantdesk-execution

The order gateway of QuantDesk, a live-money trading platform on Alpaca, and **the only service that holds a broker
trading key** (the live pair, or the owner's paper pair under D-032, never both). Engines (gap-hunter, options-clone) send intents; this service checks them against the owner's arming
and dollar limits, journals them in an fsynced, hash-chained outbox, sends them to the broker, keeps every position
protected **at the broker**, and reconciles with the broker's own records.

There is no shadow mode, no simulator and no dry run. The environment (`live`, or `paper` for the owner's own paper
account, D-032) comes only from the owner's account policy; this package holds no broker host of its own and no code
here branches on the environment. Test doubles live under
`tests/` only, and CI proves none ships in the image.

## What it does

| Area | Module | Plan item |
|---|---|---|
| The live Alpaca adapter (stocks and options), the trade_updates stream, statuses, ticks | `broker/` | M1-M6 |
| Outbox: journal, leg state machine, restart replay, timeout/404 resolution | `outbox/` | C1, H3, H4 |
| Orders: trades, the one send path, exits, stop moves | `oms/` | C1, #713 |
| Protection: OTO entries, the partial-fill sequence, option stops verified and re-rested | `protect/`, `oms/manager.py` | C2, C3, H1, #716 |
| Sizing, the pre-trade guard, dollar latches | `risk/` | C6, H6, H7, #712 |
| Kill states 1/2/3, heartbeats, market-wide halts | `kill/` | C4, #709 |
| The account lease with a fencing token | `lease/` | H2 |
| Reconciliation: every poll, end of day, expiry day | `reconcile/` | C5, H8 |
| Arming, intents, the poll loop | `gateway.py` | section 4 |
| The engine API and the relays for market-data | `http_api.py` | docs/engine-api.md |

Documents: [engine API](docs/engine-api.md) · [state machine](docs/state-machine.md) ·
[kill states](docs/kill-states.md) · [quiet hours](docs/quiet-hours.md) · [reconciliation](docs/reconcile.md) · [Alpaca facts](docs/alpaca-facts.md) ·
[tests by audit item](docs/tests.md) · [red/green proof](docs/red-green.md) ·
[equivalent mutants](docs/mutation-equivalents.md) ·
[first-contract canary](docs/runbooks/first-contract-canary.md).

## Running it

```
make bootstrap      # into the shared venv ../.venv: hash-locked deps, then quantdesk-core at core.pin
make ci             # ruff, mypy --strict, pytest (network blocked), contracts lock, core pin, no test doubles, no paper host
make red-green      # re-runs the red/green proof (about 9 minutes); never needed for CI
```

Mutation testing (`mutmut`, threshold 80 %, `scripts/mutation_gate.py`) runs in CI only (`.github/workflows/mutation.yml`,
Saturdays and on demand). Until 2026-12-06 the mutants tree was not importable and the gate's exit code was hidden behind
`tee`, so every earlier run checked 0 mutants and still showed green; the first real score is the dispatch run on the fixing PR.

`python -m quantdesk_execution init` starts the journal once, on a new `/data` (the gateway never creates one: a
missing journal refuses arming). `python -m quantdesk_execution serve` runs the gateway; `pager-check` (09:05), `arm-window-check`, `deliveries-read` (07:00),
`eod-reconcile` (16:45) and `expiry-sweep` are the scheduled jobs (`jobs.yaml`, parked in quantdesk-infra `jobs/parked/execution.yaml`
until P5: the owner un-parks it and runs `sudo qd-install-units`); `account-fields` prints the account's margin fields (canary step 1);
`health` is the image's HEALTHCHECK. Exit codes: 0 ok, 1 failed, 2 usage, 3 refused.

## How it is deployed

CI builds the image (`Dockerfile`, python:3.12-slim, uid 10020, no build tools in the final stage), scans it (Trivy),
writes an SBOM (syft), checks it holds no tests and no test double, and pushes `ghcr.io/algorythmos-ai/quantdesk-execution`
on `integration` and `main`, pinned by digest. The owner deploys with `sudo qd-deploy execution <digest>` (quantdesk-infra),
which refuses while armed or in session. Configuration:

| What | Where |
|---|---|
| Secrets (files) | `/run/secrets/qd_alpaca_live_key_id`, `qd_alpaca_live_secret_key`, `qd_execution_db_password`, `qd_publish_key`, `qd_engine_keys` |
| State | `/data` (journal `journal/execution.jsonl`, trades, latches, `armed` marker, `reconcile_block.json`, `deliveries.json`, `health.json`, `flat-view.json` (the broker's last good read in counts, for the host's nightly arming decision), `auto-arm-*` (automatic arming, `docs/runbooks/arming-refusals.md`), `page-lost.json` (a lost priority-5 page: entries off for the rest of that New York day, `docs/kill-states.md`), the owner's `policy/accounts.json`) |
| Owner controls | `/control` (read-write: core's kill-file lock lives there): core's kill files `ROOT` and `<engine>`; the arming comes from quantdesk-api `GET /control/state` |
| Settings | `QD_ACCOUNT_REF` (`live-main`), `QD_ENGINES` (default `gap_hunter,options_clone`; set `options_clone` for P5 while Gap Hunter is parked), `QD_DATA` (`/data`), `QD_CONTROL` (`/control`), `QD_PORT` (8000), `QD_API_URL`, `QD_API_KEY_ID`, `QD_MARKET_DATA_URL`, `QD_PROXY_URL` (the egress proxy, passed explicitly: no client reads `HTTPS_PROXY`), `QD_DB_HOST/NAME/USER`, `QD_QUIET_HOURS` (the owner's quiet hours, no default: `docs/quiet-hours.md`), `QD_LIVE` (may only ever be unset or off). The lease holder id is derived per process; there is no override |

## Status, branches and releases

Not deployed: this gateway is P5-gated. The owner deploys it with the live key only after the go-live checklist in
quantdesk-infra is complete. `integration` is the default branch: branch from `origin/integration`, open the PR into
`integration`, let the `ci` checks (`test`, `image`) pass, squash-merge. `main` is the release branch: it takes only a
release PR from `integration`, merged by the owner with a merge commit, never squashed. The first release PR (#12,
2026-12-06) was merged as `d302998`; the `:main` image is its build. The host still runs nothing from this repository:
the first deploy is P5's, by digest, after the owner's one-time journal `init`.

## What it never does

- trade anything but the one account the owner's policy names (live, or under D-032 his own paper account); an
  account of the wrong kind for the policy's `env`, a denylisted account or an account the policy does not map is
  refused at start and before every order;
- arm itself, raise a dollar limit, clear a latch, a kill or a reconcile block: those are the owner's;
- adopt or sell a position it did not open, or sell an option delivery without the owner's `close_delivery`, but for its protective stop, the flatten before the close and the close when no stop can be rested (`docs/reconcile.md` section 4); send an entry without the guard; let a cap, latch or kill block an exit;
- retry a send, treat a single 404 as "never placed", follow a redirect, or read a PDT field;
- put a symbol, price or account number in a page.
