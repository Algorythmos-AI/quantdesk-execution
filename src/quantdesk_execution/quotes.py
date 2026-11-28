"""Quotes, halts and the calendar from quantdesk-market-data (the only holder of the data credentials).

`GET {base}/quote?symbol=<sym>&asset_class=stock|option` -> `{"symbol","bid","ask","ts","feed","halted"}`
`GET {base}/halt` -> `{"market_wide": bool}`
`GET {base}/calendar` -> `{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "rows": [{"date","open","close"}, ...]}`

Everything here fails closed: no answer is no quote (the guard refuses the entry, an exit defers), an unreadable halt
answer is a halt, and an unreadable calendar is no calendar (entries off).
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from quantdesk_core.clock import Calendar, parse_ts
from quantdesk_core.errors import FailClosedError

from quantdesk_execution.types import Quote


class MarketData:
    def __init__(self, base: str, *, transport: httpx.BaseTransport | None = None) -> None:
        self._c = httpx.Client(
            base_url=base, timeout=httpx.Timeout(2.0), follow_redirects=False, transport=transport, trust_env=False
        )

    def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        r = self._c.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def quote(self, symbol: str, option: bool) -> Quote | None:
        try:
            d = self._get("/quote", {"symbol": symbol, "asset_class": "option" if option else "stock"})
            return Quote(
                symbol=str(d["symbol"]),
                bid=Decimal(str(d["bid"])),
                ask=Decimal(str(d["ask"])),
                ts=parse_ts(str(d["ts"])),
                feed=str(d["feed"]),
                halted=bool(d.get("halted", False)),
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, InvalidOperation, FailClosedError):
            return None

    def market_halt(self) -> bool:
        try:
            return bool(self._get("/halt")["market_wide"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return True

    def calendar(self) -> Calendar | None:
        try:
            d = self._get("/calendar")
            return Calendar(d["rows"], d["start"], d["end"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError, FailClosedError):
            return None
