"""Since when each trade is bare, kept over a restart for one page (`risk/trade_watch.py`, `risk/loose_stock.py`), and
since when no sale could be sent (CANNOT_CLOSE, the same way).

A gateway that starts again and again, faster than a minute, would begin the minute each time and never ring. So the
time is written to a small file when a trade turns bare or covered, not at each poll, and after every page of the poll.
A process reads the file once, when it is built, and uses it for what its first poll finds bare.

Best effort: it is not forced to the disk (a process that dies loses nothing by that, a host that dies may), a write
that fails is not tried again before the next change, and what cannot be used counts as nothing kept: a file that is
torn or from another New York day, a trade that is gone, a time without a zone or still to come."""

from __future__ import annotations

import datetime as dt
import json
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

FILE: Final = "bare_since.json"
BARE_AFTER_S: Final = 60.0
NO_KNOWN_STOP: Final = "NO_KNOWN_STOP"


class BareTimes:
    def __init__(self, gw: Gateway) -> None:
        self.gw = gw
        self.path = gw.data_dir / FILE
        self._kept = self._read()
        self._last: dict[str, float] | None = None if self._kept else {}  # what the file says, on this process's clock

    def _read(self) -> dict[str, Any]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            since = doc["since"] if doc["day"] == self.gw.ny_date().isoformat() else {}
            return dict(since) if isinstance(since, dict) else {}
        except Exception:  # noqa: BLE001 — nothing kept
            return {}

    def start(self, key: str, now: float) -> float:
        """Where the minute of `key` begins for this process (monotonic): `now`, or as long ago as was kept."""
        try:
            age = (self.gw.now() - dt.datetime.fromisoformat(self._kept[key])).total_seconds()
        except (KeyError, TypeError, ValueError):
            return now
        return now - age if age > 0 else now

    def kept(self, key: str) -> bool:
        """Did a process before this one leave a time for `key`? Asked in the first poll."""
        return key in self._kept

    def keep(self, since: dict[str, float]) -> None:
        """At the end of a poll: what is bare now, and since when (monotonic)."""
        self._kept = {}  # for the first poll only
        if since == self._last:
            return
        self._last = dict(since)
        wall, mono = self.gw.now(), self.gw.monotonic()
        at = {k: (wall - dt.timedelta(seconds=mono - x)).isoformat() for k, x in since.items()}
        self._put(json.dumps({"day": self.gw.ny_date().isoformat(), "since": at}, sort_keys=True))

    def _put(self, text: str) -> None:
        tmp = self.path.with_name(f".{FILE}.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path)
