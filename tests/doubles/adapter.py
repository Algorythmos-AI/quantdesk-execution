"""The real broker adapter for tests that drive it over a mock transport (QD-DEC-0005).

`verified_adapter` is the adapter as a gateway holds it once its own read of the account passed the owner's policy,
for tests about something else (a send's pool, a redirect, a calendar read). Tests of the account check itself build
`AlpacaBroker` directly and verify it through a mocked `/v2/account`."""

from __future__ import annotations

from typing import Any

from quantdesk_execution.broker.alpaca import AlpacaBroker


def verified_adapter(*args: Any, **kw: Any) -> AlpacaBroker:
    b = AlpacaBroker(*args, account_check=lambda _number: [], **kw)
    b._verified = True  # what the start's account read sets when the policy finds nothing wrong
    return b
