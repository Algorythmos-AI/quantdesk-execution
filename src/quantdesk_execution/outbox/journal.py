"""The gateway's journal: one hash-chained, fsynced line per intent, order step and control record (core ledger).

Every line is a contract document (`quantdesk/intent@1`, `quantdesk/order_event@1`, `quantdesk/control@1`) plus the
chain field. A document that fails its contract is never written.

Failing closed (H4): when a write fails, `healthy` turns False and stays False, `on_failure` is called once (the gateway
disarms with JOURNAL_FAILURE and pages), and `append` raises `JournalError`. The caller decides what that means: an
entry is refused; an exit or a protective stop is still sent (risk reduction is never blocked) and its record is kept
in `backlog`, written first when the journal recovers.
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from quantdesk_core import contracts, ledger
from quantdesk_core.clock import to_utc_iso

from quantdesk_execution.types import BrokerOrder

SCHEMAS: Final = {
    "quantdesk/intent@1": "intent",
    "quantdesk/order_event@1": "order_event",
    "quantdesk/control@1": "control",
}


class JournalError(RuntimeError):
    code = "JOURNAL_FAILURE"


class Journal:
    def __init__(self, path: Path, on_failure: Callable[[str], None] | None = None, *, read_only: bool = False) -> None:
        self.path = path
        self.read_only = read_only  # a scheduled job reads the gateway's journal; only the gateway writes it
        self._on_failure = on_failure
        self.healthy = True
        self.backlog: list[dict[str, Any]] = []
        self.write_ms: dict[str, collections.deque[float]] = {}  # per engine: the last appends' write times (SLO)
        self.problems = ledger.verify_chain(path)  # "missing" for no journal (E12): never an empty, valid chain
        self.missing = self.problems == ["missing"] or not path.exists()
        self._records = self._lenient()
        self.seq = len(self._records)
        if self.problems:
            # a missing journal is created only by `init` (E12); a broken or torn one is kept as it is for the
            # owner and the gateway runs close-only: no entries, no arming, exits and protection still go out
            self.healthy = False

    @classmethod
    def create(cls, path: Path, account_ref: str, now: dt.datetime) -> Journal:
        """The one way a journal starts (`python -m quantdesk_execution init`): a genesis line that is a disarm, so a
        new journal is never armed. Refuses when anything is already at `path`."""
        ledger.create(
            path,
            {
                "schema": "quantdesk/control@1",
                "type": "disarm",
                "account_ref": account_ref,
                "reason_code": "OWNER",
                "actor": "execution",
                "ts": to_utc_iso(now),
            },
        )
        return cls(path)

    def _lenient(self) -> list[dict[str, Any]]:
        """Every complete, parseable line, in order (a torn last line is left out). Used to replay a journal whose
        chain is broken, so open positions are still managed; arming stays refused until the owner has looked."""
        try:
            data = self.path.read_bytes()
        except OSError:
            return []
        out = []
        lines = data.split(b"\n")
        for raw in lines[:-1]:  # the part after the last newline is torn (or empty)
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if isinstance(d, dict):
                out.append(d)
        return out

    def _fail(self, why: str) -> None:
        first = self.healthy
        self.healthy = False
        if first and self._on_failure is not None:
            self._on_failure(why)

    def append(self, doc: Mapping[str, Any]) -> int:
        """Validate and append `doc`; return its seq. Raises JournalError (and turns the journal unhealthy)."""
        name = SCHEMAS.get(str(doc.get("schema")))
        if name is None or contracts.errors(name, dict(doc)):
            raise ValueError(f"not a valid {name or 'journal'} document")  # a code bug, not a disk failure
        if self.read_only:
            return self.seq
        if not self.healthy:
            self.backlog.append(dict(doc))
            raise JournalError("journal unhealthy")
        t0 = time.monotonic()
        try:
            ledger.append(self.path, doc)
        except ledger.LedgerWriteError as e:
            self.backlog.append(dict(doc))
            self._fail(e.detail)
            raise JournalError(e.detail) from e
        engine = doc.get("engine")
        if isinstance(engine, str):
            q = self.write_ms.setdefault(engine, collections.deque(maxlen=100))
            q.append((time.monotonic() - t0) * 1000)
        self.seq += 1
        return self.seq - 1

    def lag_ms(self, engine: str, now: dt.datetime) -> float | None:
        """The SLO `journal_lag_ms` for one engine: while records of the engine wait in the backlog (the journal
        failed, H4), the age of the oldest (an order event's `ts`, an intent's `created_at`); otherwise the 95th percentile of its last 100 appends' write time (the
        fsync). None before the engine's first record in this process."""
        stamps = [d.get("ts") or d.get("created_at") for d in self.backlog if d.get("engine") == engine]
        waiting = [x for x in stamps if isinstance(x, str)]
        if waiting:
            oldest = min(dt.datetime.fromisoformat(x) for x in waiting)
            return max((now - oldest).total_seconds() * 1000, 0.0)
        q = self.write_ms.get(engine)
        return p95(list(q)) if q else None

    def try_recover(self) -> bool:
        """Write the backlog in order. True when the journal is healthy again (the owner re-arms; this never does)."""
        if self.healthy:
            return True
        if self.problems:
            return False  # a missing or broken chain is the owner's to look at, never written over
        try:
            while self.backlog:
                ledger.append(self.path, self.backlog[0])
                self.backlog.pop(0)
                self.seq += 1
        except ledger.LedgerWriteError:
            return False
        self.healthy = True
        return True

    def records(self) -> list[dict[str, Any]]:
        """The journal's records: verified when the chain is intact, the readable lines when it is not."""
        if not self.problems:
            return ledger.read(self.path)
        return self._lenient()


def p95(xs: list[float]) -> float | None:
    """Nearest-rank 95th percentile; None for no values."""
    if not xs:
        return None
    s = sorted(xs)
    return s[max(-(-len(s) * 95 // 100) - 1, 0)]


def order_event(
    event: str,
    *,
    seq: int,
    intent_id: str,
    engine: str,
    account_ref: str,
    client_order_id: str | None,
    now: dt.datetime,
    order: BrokerOrder | None = None,
    broker_order_id: str | None = None,
    reason_code: str | None = None,
    raw: str | None = None,
    qty_filled: int | None = None,
    avg_price: float | None = None,
) -> dict[str, Any]:
    """An order_event@1 document. Broker fields come from `order` when given; statuses are kept as given (M2)."""
    if order is not None:
        broker_order_id = broker_order_id or order.id or None
        qty_filled = order.filled_qty if qty_filled is None else qty_filled
        if avg_price is None and order.filled_avg_price is not None:
            avg_price = float(order.filled_avg_price)
    status = order.status if order is not None and order.status else None
    return {
        "schema": "quantdesk/order_event@1",
        "event": event,
        "seq": seq,
        "intent_id": intent_id,
        "engine": engine,
        "account_ref": account_ref,
        "client_order_id": client_order_id,
        "broker_order_id": broker_order_id,
        "broker_status": status if status is None or len(status) <= 32 else None,
        "qty_filled": qty_filled,
        "avg_price": avg_price if avg_price and avg_price > 0 else None,
        "reason_code": reason_code,
        "raw": raw[:65536] if raw is not None else None,
        "ts": to_utc_iso(now),
    }
