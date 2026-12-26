"""End-of-day broker reconciliation: the journal's fills against the broker's FILL activities, and whether the
session ended flat.

For the session date, every fill quantity the gateway recorded (its own legs from the outbox, and the OTO stop legs
recorded on trades) is summed per broker order id and compared with the sum of the broker's FILL activities per order
id. Any difference, either way, is a mismatch: it pages and writes `reconcile_block.json`, which refuses the next
arming until the owner has looked and removed it (plan section 3).

Fills that agree do not make a clean night (EODF). From the session's close on, a position the broker still holds, or
a trade of the gateway's still open (`open_trades`), is `EOD_NOT_FLAT` unless there is a mismatch too: paged, and the
next arming refused by the same block file (`write_not_flat_block`), whether or not the fills could be read.

Every run, whatever its outcome, also writes `eod/<date>.json` (H4, design 19.0): when it ran, how many orders were
compared, how many disagreed, how many open broker orders the journal does not know (orphans), and its code; and
`block_unwritten` when it owed a block and could not write it, `not_flat` when a mismatch's night was not flat either.
`ran_at` is the run's start. A figure that could not be read is null, never 0. It is evidence for the daily report and
blocks nothing.
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from quantdesk_core.clock import to_utc_iso
from quantdesk_core.ids import is_ours

from quantdesk_execution.broker import statuses
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.resolver import LATE_WATCH
from quantdesk_execution.outbox.store import Leg, Outbox
from quantdesk_execution.risk.latches import durable_write
from quantdesk_execution.types import BrokerOrder, Fill

BLOCK_FILE = "reconcile_block.json"
RESULT_DIR = "eod"
NOT_FLAT = "EOD_NOT_FLAT"  # the broker still holds a position, or a trade of ours is still active


@dataclass
class EodResult:
    date: dt.date
    mismatches: list[str] = field(default_factory=list)

    compared: int = 0  # the broker order ids compared, the journal's and the broker's together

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
        for bid in {*t.sells, *t.unpriced}:  # a sale told without its price is a sale (FP-1)
            out[bid] = max(out[bid], t.told(bid))
    return dict(out)


def compare(journal: dict[str, int], broker: list[Fill], date: dt.date) -> EodResult:
    got: dict[str, int] = defaultdict(int)
    for f in broker:
        got[f.order_id] += f.qty
    res = EodResult(date)
    res.compared = len(set(journal) | set(got))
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


def write_not_flat_block(data_dir: Path, date: dt.date) -> None:
    """EODF: a night that did not end flat refuses the next arming as a mismatch does, by the same file. The gateway
    reads only whether it is there (`blocked`), so it carries this case with its own code and no mismatch. A block
    already there is left as the owner will find it: it refuses the arming already, and its reason (an earlier
    mismatch) is never replaced by this one. A folder that cannot be read raises: it is not known to hold one
    (`blocked` says it does, which is right for an arming only)."""
    if (data_dir / BLOCK_FILE).exists():
        return
    durable_write(data_dir / BLOCK_FILE, json.dumps({"date": date.isoformat(), "mismatches": 0, "code": NOT_FLAT}))


def open_trades(
    trades: list[Trade],
    outbox: Outbox,
    held: set[str] | None,
    working: set[str] | None,
    now: dt.datetime,
) -> list[Trade]:
    """The gateway's trades that are not over at the end of the day: every active one but an entry that never reached
    the broker (`_never_arrived`), which stays `absent` for good. `held`: the contracts the broker holds, None when
    its positions were not read whole. `working`: the client ids of its open orders (`working_ids`), None as well."""
    return [t for t in trades if t.active and not _never_arrived(t, outbox, held, working, now)]


def working_ids(open_orders: list[BrokerOrder]) -> set[str]:
    """The client order ids among the broker's open orders that may still fill, in this session or a later one."""
    return {o.client_order_id for o in open_orders if not statuses.is_terminal(o.status)}


def open_of_ours(outbox: Outbox, open_orders: list[BrokerOrder]) -> set[str]:
    """The client ids among the broker's open orders that the journal holds, whatever it says of them: the leg can
    have been refused, its trade aborted or closed, or the trade's file be gone. The broker says the order is there.
    But not one filled completely that our own leg knows as filled too: the list is behind, and nothing is left to
    fill. A full fill the leg does not know (refused, unknown, filled in part) is news: the order counts."""
    legs = outbox.legs
    left = [o for o in open_orders if not _filled_and_known(o, legs.get(o.client_order_id))]
    return working_ids(left) & legs.keys()


def _filled_and_known(o: BrokerOrder, leg: Leg | None) -> bool:
    """Filled completely by the broker's word and by our leg's. False too for a quantity that is missing, zero or not
    whole (`qty` is cut to a whole number, `raw` is not)."""
    if leg is None or not 0 < o.qty <= min(o.filled_qty, leg.filled_qty):
        return False
    return Decimal(str(o.raw.get("qty", o.qty))) == o.qty


def _never_arrived(t: Trade, outbox: Outbox, held: set[str] | None, working: set[str] | None, now: dt.datetime) -> bool:
    """Given up as absent with nothing filled or sold, by the trade and by its entry's leg; the broker's positions
    show none of its contract and its open orders not the entry; and either the broker answered the send with a
    refusal, or the resolver no longer looks for the order (LATE_WATCH after the send). Until all of it holds, a fill
    may still turn up: the trade is open."""
    leg = outbox.legs.get(t.entry_cid)
    if leg is None or t.state != "absent" or leg.state is not S.ABSENT:
        return False
    if t.filled_qty or t.sells or leg.filled_qty:
        return False
    if held is None or t.symbol in held:
        return False
    if working is None or t.entry_cid in working:
        return False
    return leg.broker_refused or now - leg.sent_at >= LATE_WATCH


def orphans(outbox: Outbox, trades: list[Trade], open_orders: list[BrokerOrder]) -> int:
    """Working broker orders the journal does not hold: neither a leg the outbox sent (by client order id) nor an
    OTO leg of one of ours (by group id, or as a trade's stop). Ours by prefix but unknown to the journal counts."""
    groups = {t.group_id for t in trades if t.group_id} | {x.group_id for x in outbox.legs.values() if x.group_id}
    leg_ids = {t.stop_broker_id for t in trades if t.stop_broker_id}
    n = 0
    for o in open_orders:
        if not statuses.can_fill(o.status):
            continue
        known = o.client_order_id in outbox.legs and is_ours(o.client_order_id)
        if not known and o.id not in leg_ids and (o.group_id is None or o.group_id not in groups):
            n += 1
    return n


def write_result(
    data_dir: Path,
    date: dt.date,
    ran_at: dt.datetime,
    code: str,
    *,
    res: EodResult | None = None,
    orphan_count: int | None = None,
    block_unwritten: bool = False,
    not_flat: bool = False,
) -> None:
    """`eod/<date>.json`, written by every run. `res` None: the fills could not be compared (compared and mismatches
    null). `orphan_count` None: the open orders could not be read. `block_unwritten`: this run owed a block and could
    not write it; the key is there only then. `not_flat`: the night did not end flat; the key is there only when the
    code is another one (a mismatch)."""
    doc: dict[str, object] = {
        "date": date.isoformat(),
        "ran_at": to_utc_iso(ran_at),
        "compared": None if res is None else res.compared,
        "mismatches": None if res is None else len(res.mismatches),
        "orphans": orphan_count,
        "code": code,
    }
    if block_unwritten:
        doc["block_unwritten"] = True
    if not_flat and code != NOT_FLAT:
        doc["not_flat"] = True
    durable_write(data_dir / RESULT_DIR / f"{date.isoformat()}.json", json.dumps(doc, sort_keys=True))
