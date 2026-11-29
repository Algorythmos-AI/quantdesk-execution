"""End-of-day broker reconciliation: the journal's fills against the broker's FILL activities.

For the session date, every fill quantity the gateway recorded (its own legs from the outbox, and the OTO stop legs
recorded on trades) is summed per broker order id and compared with the sum of the broker's FILL activities per order
id. Any difference, either way, is a mismatch: it pages and writes `reconcile_block.json`, which refuses the next
arming until the owner has looked and removed it (plan section 3).
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.store import Outbox
from quantdesk_execution.risk.latches import durable_write
from quantdesk_execution.types import Fill

BLOCK_FILE = "reconcile_block.json"


@dataclass
class EodResult:
    date: dt.date
    mismatches: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.mismatches


def journal_fills(outbox: Outbox, trades: list[Trade], date: dt.date) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    day = date.strftime("%Y%m%d")
    for leg in outbox.legs.values():
        if leg.broker_id and leg.filled_qty and f"-{day}-" in leg.intent_id:
            out[leg.broker_id] = max(out[leg.broker_id], leg.filled_qty)
    for t in trades:
        if t.date != date.isoformat():
            continue
        for bid, (q, _) in t.sells.items():
            out[bid] = max(out[bid], int(q))
    return dict(out)


def compare(journal: dict[str, int], broker: list[Fill], date: dt.date) -> EodResult:
    got: dict[str, int] = defaultdict(int)
    for f in broker:
        got[f.order_id] += f.qty
    res = EodResult(date)
    for oid in sorted(set(journal) | set(got)):
        if journal.get(oid, 0) != got.get(oid, 0):
            res.mismatches.append(oid)
    return res


def write_block(data_dir: Path, res: EodResult) -> None:
    durable_write(
        data_dir / BLOCK_FILE,
        json.dumps({"date": res.date.isoformat(), "mismatches": len(res.mismatches), "code": "RECONCILE_MISMATCH"}),
    )


def blocked(data_dir: Path) -> bool:
    """True when a reconcile block exists, or the folder cannot be read (fail closed)."""
    try:
        return (data_dir / BLOCK_FILE).exists()
    except OSError:
        return True
