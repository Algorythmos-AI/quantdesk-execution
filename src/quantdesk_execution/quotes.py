"""Quotes and halts from quantdesk-market-data (its docs/api.md), and arrival marks for TCA.

    GET  {base}/quote/{symbol}        stock, SIP        GET {base}/option/quote/{occ}   option, OPRA
    GET  {base}/halt/{symbol}         halt state and `market_wide.halted`
    POST {base}/arrival               {"intent_id", "symbol"} or {"intent_id", "occ"}

Everything here fails closed: no answer (a 503, a 404, a timeout) is no quote, so the guard refuses the entry and an
exit defers; a halt state of `halted` or `unknown` is a halt (never "not halted" from silence); `usable: false` is
carried into the quote and refused by the guard; an unreadable market-wide answer is a market-wide halt.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote as q

import httpx
from quantdesk_core.clock import parse_ts
from quantdesk_core.errors import FailClosedError

from quantdesk_execution.types import Quote

HALT_PROBE = "SPY"  # any covered symbol carries the market-wide state


class MarketData:
    def __init__(self, base: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self._c = httpx.Client(
            base_url=base, timeout=httpx.Timeout(2.0), follow_redirects=False, transport=transport, trust_env=False
        )

    def _get(self, path: str) -> Any:
        r = self._c.get(path)
        r.raise_for_status()
        return r.json()

    def quote(self, symbol: str, option: bool) -> Quote | None:
        path = f"/option/quote/{q(symbol, safe='')}" if option else f"/quote/{q(symbol, safe='')}"
        try:
            d = self._get(path)
            if d.get("bid") is None or d.get("ask") is None:
                return None
            halt = d.get("halt") or {}
            return Quote(
                symbol=str(d["symbol"]),
                bid=Decimal(str(d["bid"])),
                ask=Decimal(str(d["ask"])),
                ts=parse_ts(str(d["ts"])),
                feed=str(d["feed"]),
                halted=halt.get("state") != "trading",
                usable=bool(d.get("usable")),
                halt_state=str(halt.get("state") or "unknown"),
                last_trade=Decimal(str(d["last"]["price"]))
                if isinstance(d.get("last"), dict) and d["last"].get("price")
                else None,
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError, InvalidOperation, FailClosedError):
            return None

    def market_halt(self) -> bool:
        try:
            return bool(self._get(f"/halt/{HALT_PROBE}")["market_wide"]["halted"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return True

    def entitlement_ok(self) -> bool:
        """market-data's `/entitlement`: SIP and OPRA both proven (E8). Unreadable is not proven."""
        try:
            return self._get("/entitlement").get("ok") is True
        except (httpx.HTTPError, AttributeError, TypeError, ValueError):
            return False

    def arrival(self, intent_id: str, symbol: str | None, occ: str | None) -> bool:
        body = {"intent_id": intent_id, **({"occ": occ} if occ else {"symbol": symbol})}
        try:
            return self._c.post("/arrival", json=body).status_code == 200
        except httpx.HTTPError:
            return False
