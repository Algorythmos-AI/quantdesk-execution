# Security

This repository is proprietary (see LICENSE). Its visibility is the owner's decision: it is temporarily public while the
desk is built, so nothing PRIVATE or RESTRICTED (host details, account facts, balances, key ids, course-derived text) may
be committed. It holds no credentials and must never hold one.

## Reporting

Report a suspected vulnerability or leak privately to the maintainers (`@Algorythmos-AI/maintainers`). Do not open a
public issue and do not put details in a commit message.

## Rules this code enforces

- Secrets are read only from files under `/run/secrets/` (compose file secrets). No environment variable or dotenv
  file is ever read for one, and no secret is printed, logged or returned except as a `SecretStr`.
- Account numbers come from the owner's config file, never from code. Tests use made-up numbers.
- Pages (Telegram, healthchecks.io) go through a scrubber that removes symbols, prices, amounts, URLs and account-like
  tokens, because a page leaves our hosts: Telegram keeps it on its servers, shows it on a locked phone, and gives it to
  anyone who holds the bot token (`qd_telegram_bot_token`, read by core only).
- HTTP clients refuse redirects and plain `http`.
- gitleaks runs in pre-commit; CI scans the image with Trivy and writes an SBOM.

## If a key is exposed

Only the owner holds and rotates keys. Tell the owner at once; they revoke the key at the broker and replace the
secret file. No agent or script handles the key.

## This repository

- It is the only service that holds the live trading key (`qd_alpaca_live_*`), read from secret files at start.
- Engines authenticate with machine keys (`qd_engine_keys`, core's HMAC); every POST signature is accepted once.
- The relays for market-data are read-only, pass through a fixed set of query parameters, and never forward a
  caller's credential (callers send none).
- Its egress is the trading host only (squid in quantdesk-infra), plus the pager hosts.
