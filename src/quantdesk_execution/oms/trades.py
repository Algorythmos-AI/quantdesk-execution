# Ported from trading-lab-research@96b66c09 src/wt/oms/manager.py (TradePlan, PlanStore) + src/wt/oms/options.py (OptionPlan); changes: one trade type keyed by entry intent id, Decimal, no setup fields.
"""A trade: one entry intent and everything sent to manage the position it opened.

The trade file is saved atomically and fsynced before an order is sent and after every change, so a restart resumes
from what was last true. The outbox journal is the record of every order; the trade file is the record of which
order plays which part (entry, stop, exits).

States: entering -> open -> exiting -> closed, or entering -> aborted (nothing filled), or entering -> absent (the
entry's outcome could not be found within the window; reopened if the broker later reports a fill).
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from quantdesk_execution.types import AssetClass

ACTIVE: Final = ("entering", "open", "exiting", "absent")
DONE: Final = ("closed", "aborted")
DECIMALS: Final = ("entry_limit", "stop_price", "stop_limit", "avg_entry", "stop_deferred")


@dataclass
class Trade:
    trade_id: str  # the entry intent id
    engine: str
    asset_class: AssetClass
    symbol: str  # the stock symbol, or the OCC contract for an option
    underlying: str
    date: str  # New York session date, YYYY-MM-DD
    qty: int  # the size sent
    entry_cid: str
    entry_limit: Decimal
    stop_price: Decimal
    stop_limit: Decimal | None
    ttl_s: int | None
    entry_sent_at: str
    state: str = "entering"
    filled_qty: int = 0
    avg_entry: Decimal | None = None
    sells: dict[str, list[str]] = field(default_factory=dict)  # broker order id -> [filled qty, avg price]
    stop_cid: str = ""  # our standalone stop (`-p<n>`), when one rests
    stop_broker_id: str = ""  # the resting stop's broker id: the OTO leg's, or ours
    stop_is_leg: bool = False
    group_id: str = ""
    exit_cids: list[str] = field(default_factory=list)
    # T1: every exit or flatten intent of an engine that matched this trade, oldest first. An id posted again runs for
    # this trade or for none, never for a newer one in the same contract, and only while it is the last of the list
    exit_intents: list[str] = field(default_factory=list)
    # T1: the evidence of each of them that was held back at least once (docs/engine-api.md, "Held exits"): why, and
    # when first. Its sell, if any, is in the outbox under its id. It decides nothing
    held_exits: dict[str, dict[str, Any]] = field(default_factory=dict)
    protect_cids: list[str] = field(default_factory=list)
    rerests: int = 0
    protect_given_up: bool = False
    given_up_stop: str = ""  # DB-3: the stop a given-up trade got while no sell could go; its close takes it away
    h1_started_at: str = ""  # a partial entry fill started the H1 sequence at this time
    exit_hold_stop: str = ""
    exit_wait_paged: bool = False  # paged that an exit waits for a stop nobody confirms to have ended
    exit_hold_until: str = ""  # DEC-0071: a stop an exit asked to cancel is not replaced before this
    stop_deferred: Decimal | None = None  # DEC-0075: a raised stop waiting for the old one's cancel
    stop_move_cancel: str = ""  # the stop whose cancel a move asked: when it ends, it is not a missing stop
    stop_move_tries: int = 0  # tries of a stop move in a row whose cancel the broker did not take
    stop_move_retry_at: str = ""  # the remembered move is not tried again before this time
    stop_move_since: str = ""  # when the level now remembered was first held back
    stop_move_paged: bool = False  # that wait was paged (STOP_MOVE_WAITING): once a wait
    # protect intents answered STOP_MOVE_DEFERRED -> how it ended: "" (still waiting), MOVED or STOP_MOVE_REFUSED
    stop_moves: dict[str, str] = field(default_factory=dict)
    # when an engine first asked to close the whole trade (an exit for every lot held, or a flatten), on the
    # gateway's clock; never moved by a later ask (risk/standing.py, the exit_not_flat stop)
    exit_asked_at: str = ""
    exit_reason: str = ""
    flatten_deferred_since: str = ""  # E6: a flatten first deferred at this time (no quote, or a halt)
    # F1: the start of the current unknown halt state (no quote, no bid, or `unknown`); cleared by a confirmed halt or
    # a `trading` reading, so a confirmed halt never counts toward the 5-minute bound
    halt_unknown_since: str = ""
    give_up_at: str = ""  # E10: the last close tried after protection could not rest
    stop_crossed_at: str = ""  # E13: a stop-limit's stop was first seen crossed at this time
    flatten_attempts: int = 0  # one collared sell per poll; the collar widens with each (review B f)
    exit_sent_at: str = ""  # the working sell's send time: it is cancelled after sell_timeout_s
    sell_refusals: int = 0
    # those of them the broker itself made, not this gateway's call budget (risk/standing.py, the sell_refused stop)
    broker_sell_refusals: int = 0
    sell_judged: str = ""  # the last sell of `exit_cids` whose end was counted there (once each, `OMS._judge_sells`)
    # each standing latch this trade is a reason for (risk/standing.py): False once the fault is found, True once the
    # latch stood for it. Kept here, so a restart neither loses one nor counts again one the owner has cleared
    latched: dict[str, bool] = field(default_factory=dict)
    # refused 3 times: paged once, no more exits; a flatten still tries a collared sell every BLOCKED_SELL_EVERY, and a
    # sell the broker takes ends the block (review B b)
    sell_blocked: bool = False
    blocked_try_at: str = ""  # the last try of a flatten while blocked: the next waits BLOCKED_SELL_EVERY from it
    relinked: list[str] = field(default_factory=list)  # orders a crash left untied, given back at a later start
    dne_asked: bool = False  # an exit with reason DNE_EXPIRY sent its do-not-exercise instruction (once a trade)
    page_no: int = 0  # the trade's number that day: pages about one trade never silence another's (E2)
    slip_checked: bool = False  # its stop fill was judged for the stop-slippage latch (once a trade)
    # since when the gateway's own close of it (kill 3, the session's end, the expiry) is due; "" when none is. For one
    # page only (risk/own_flatten.py)
    own_flatten_at: str = ""
    # H4 (design 19.0), evidence for the daily report: when a stop first rested for everything held (`protected`
    # journalled once), and a stop found missing that has not rested again yet (`rerested` is journalled when it does)
    protected_at: str = ""
    rerest_due: bool = False
    # FP-1: what a stop or a sell has sold by the broker's word (its cumulative quantity), told without a price so far
    unpriced: dict[str, int] = field(default_factory=dict)
    # LF-1: tries of a close to which the broker called no lot free, since it last took a sell of the trade; and for each
    # of the last exits when it read the position, the seconds from the end of its stop until a lot was free (or "not
    # free"), and how often it looked again (docs/state-machine.md). A damaged value counts as none (`_decode`)
    lot_tries: int = 0
    lot_waits: list[list[Any]] = field(default_factory=list)
    notes: list[list[Any]] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def sold_qty(self) -> int:
        return sum(int(q) for q, _ in self.sells.values())

    @property
    def exit_value(self) -> Decimal:
        return sum((int(q) * Decimal(px) for q, px in self.sells.values()), Decimal(0))

    def number(self, others: Iterable[Trade]) -> bool:
        """Give the trade its number that day (`page_no`) if it has none yet; True when it is new, and to be saved."""
        if self.page_no:
            return False
        self.page_no = 1 + sum(1 for x in others if x.date == self.date and x.page_no)
        return True

    def book_sell(self, broker_id: str, filled_qty: int, avg: Decimal | None) -> int:
        """Record a sell order's cumulative fill (idempotent: the same report twice books nothing). Returns the new
        quantity booked. A fill told without its price books nothing yet, but its lots are sold (`told`, `held`)."""
        if not broker_id or filled_qty <= 0:
            return 0
        before = int(self.sells.get(broker_id, ["0", "0"])[0])
        if avg is None and filled_qty > self.told(broker_id):
            self.unpriced[broker_id] = filled_qty
        if avg is None or filled_qty <= before:
            return 0
        if filled_qty >= self.told(broker_id):
            self.unpriced.pop(broker_id, None)
        self.sells[broker_id] = [str(filled_qty), str(avg)]
        return filled_qty - before

    def told(self, broker_id: str) -> int:
        """The lots this order has sold by the broker's word, whether or not it has given their price."""
        return max(int(self.sells.get(broker_id, ["0"])[0]), self.unpriced.get(broker_id, 0))

    @property
    def held(self) -> int:
        """Shares or contracts this trade holds, from its own fills (never the account's row)."""
        return max(self.filled_qty - sum(self.told(i) for i in {*self.sells, *self.unpriced}), 0)

    @property
    def result_unknown(self) -> bool:
        """It sold lots and `realised` cannot say for how much: a fill is told without its price."""
        return bool(self.unpriced) or (self.avg_entry is None and self.sold_qty > 0)

    @property
    def price_overdue(self) -> bool:
        return self.result_unknown and any(n[1:2] == ["FILL_PRICE_MISSING"] for n in self.notes)

    @property
    def option(self) -> bool:
        return self.asset_class is AssetClass.OPTION

    @property
    def multiplier(self) -> int:
        return 100 if self.option else 1

    def realised(self) -> Decimal:
        """Dollars realised on the shares sold so far (fees aside)."""
        if self.avg_entry is None or not self.sold_qty:
            return Decimal(0)
        return (self.exit_value - self.avg_entry * self.sold_qty) * self.multiplier


def _encode(t: Trade) -> dict[str, Any]:
    d = dataclasses.asdict(t)
    for k in DECIMALS:
        d[k] = None if d[k] is None else str(d[k])
    d["asset_class"] = str(t.asset_class)
    return d


def _decode(d: dict[str, Any]) -> Trade:
    known = {f.name for f in dataclasses.fields(Trade)}
    d = {k: v for k, v in d.items() if k in known}
    for k in DECIMALS:
        if d.get(k) is not None:
            d[k] = Decimal(str(d[k]))
    d["asset_class"] = AssetClass(d["asset_class"])
    if type(d.get("lot_tries", 0)) is not int:
        del d["lot_tries"]
    if not isinstance(d.get("lot_waits", []), list):
        del d["lot_waits"]
    return Trade(**d)


class TradeStore:
    """One JSON file per trade under `root`, written atomically and fsynced with its folder."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, trade_id: str) -> Path:
        return self.root / f"{trade_id}.json"

    def save(self, t: Trade) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        dst = self.path(t.trade_id)
        tmp = dst.with_name(f".{dst.name}.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps(_encode(t), indent=1, sort_keys=True))
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(dst)
        fd = os.open(self.root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def load_all(self) -> list[Trade]:
        """Every trade on disk, oldest first. A file that cannot be read raises: the gateway must not guess."""
        if not self.root.exists():
            return []
        return [_decode(json.loads(f.read_text(encoding="utf-8"))) for f in sorted(self.root.glob("qd-*.json"))]
