"""The gateway: arming, intents, the poll loop, and the disarm rules, around one lock.

Every public method takes `self.lock`, so an intent and a poll never interleave. One gateway process runs per
account (the lease, H2, and a host-local process lock).

Arming (plan section 4). The owner's arm record is read from quantdesk-api (`GET /control/state`, `arm_source`). It is accepted only when every
pre-arm check passes: the journal chain verifies, no end-of-day reconcile block exists, the vendored contracts match
their lock and core's, the lease is held, reconciliation is clean, the calendar covers today, no loss latch is in
force, and the broker account is tradable, has the F5 facts and is the one the record and this gateway name. The
checks the 09:20 arm-window job applies too are one function, `common_arm_codes` (W6). Each later poll re-checks the account and the window. Any of these DISARMS for the rest
of the session: a latch, a journal failure, a reconcile mismatch, clock skew over 2 s, a contract-hash mismatch.
Disarmed means close and cancel only; exits and protection carry on.

Lost data entitlement is NOT a disarm (re-review E8, deliberate; plan section 4 still says it is): three failed
market-data entitlement reads over at least 90 s turn entries OFF (`ENTITLEMENT_LOST`, paged), exits and protection
carry on, and the next good read turns entries back on without the owner (`_entitlement`). A lost pager also turns
entries off and leaves exits alone, but holds longer (W2, `_pages_ok`): a priority-5 page that could be neither sent nor
spooled (`PAGE_LOST`) is written to `<data>/page-lost.json` and keeps entries off for the rest of that New York day,
across restarts, or until a passing 09:05-style pager check taken after it (A9); no pager at all
(`PAGER_UNAVAILABLE`, W3) keeps them off for the life of the process. An arming also needs this morning's pager check
with both channels accepted (`PAGER_UNVERIFIED`, A9, decision 3): an arming refusal only, never entries off.
"""

from __future__ import annotations

import collections
import contextlib
import copy
import dataclasses
import datetime as dt
import itertools
import json
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Final, Protocol

from quantdesk_core import contracts, ledger
from quantdesk_core.clock import ET, Calendar, ClockError, SkewMonitor, et, is_expiry_day, occ_expiry, to_utc_iso
from quantdesk_core.config import Environment
from quantdesk_core.errors import FailClosedError
from quantdesk_core.ids import (
    IdError,
    canonical_json,
    client_order_id,
    compare_terms,
    intent_id,
    parse_intent_id,
    verify_intent_id,
)
from quantdesk_core.kill import KillState
from quantdesk_core.safety import AccountPolicy, ArmingError, ArmingRecord, DisarmReason, arming_violations

from quantdesk_execution import auto_arm
from quantdesk_execution.broker import budget, statuses
from quantdesk_execution.broker.base import Broker, BrokerError, TransportError
from quantdesk_execution.broker.budget import protective_floor
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.broker.ticks import to_tick
from quantdesk_execution.disarm_report import DisarmReports
from quantdesk_execution.kill.controller import Heartbeats, KillController
from quantdesk_execution.lease.lease import Lease, LeaseError
from quantdesk_execution.oms.manager import OMS, QuoteSource
from quantdesk_execution.oms.sender import NOT_SENT, EntryJournalRefused
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.journal import Journal, JournalError, Tail, order_event, p95
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.store import Leg
from quantdesk_execution.protect.orders import collared_sell_price
from quantdesk_execution.protect.stocks import entry_request
from quantdesk_execution.reconcile import deliveries, eod
from quantdesk_execution.reconcile.expiry import expiring_today
from quantdesk_execution.reconcile.poll import BLOCKING, reconcile
from quantdesk_execution.risk import guard
from quantdesk_execution.risk.database_lost import DatabaseLost
from quantdesk_execution.risk.latches import Latches, durable_write
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.risk.own_flatten import OwnFlatten
from quantdesk_execution.risk.standing import StandingStops
from quantdesk_execution.risk.trade_watch import TradeWatch
from quantdesk_execution.types import Account, AssetClass, BrokerClock, BrokerOrder, OrderRequest, Position, StopLoss

STALE_VIEW_S = 10.0
CLOCK_STALE_S = 90.0  # the broker clock is read every CLOCK_EVERY_S: two reads may be missed, not three
BROKER_OUTAGE_PAGE_S = 60.0
REDUCING_KINDS: Final = frozenset({"exit", "flatten", "protect"})
CLOSING_KINDS: Final = frozenset({"exit", "flatten"})
# refusals that pass by themselves: a re-post of a risk-reducing intent refused for one of these is run again
RETRY_ON_REPOST: Final = frozenset(
    {
        "ACCOUNT_UNVERIFIED",
        "BROKER_UNREADABLE",
        "EXIT_FAILED",
        "LEASE_STORE_UNREACHABLE",
        "LEASE_EXPIRED",
        "LEASE_NOT_HELD",
        "LEASE_MISSING",
    }
)

LOCK_BUDGET_S = 5.0  # a poll or an intent never holds the gateway lock across broker calls for longer (re-review B f)
# B1: how long an engine's state read waits for the gateway lock before it is answered from the kept state. One
# second: behind a healthy poll (three quick broker reads) the read has the lock inside its wait and is built fresh,
# and the wait with the answer fits well inside the shortest read timeout of any engine's client (3 s; the others
# allow 5 s), so an engine never times out, and so never retries, because the broker was slow. It is shorter than
# LOCK_HOLD_LOG_S: a hold of one to two seconds can be answered from the kept state without a log line
STATE_LOCK_S = 1.0
LOCK_HOLD_LOG_S = 2.0  # B1: a poll that held the gateway lock for longer is logged, with its slowest broker read
# B1: a kept engine-state answer is given only while it was built at most this long ago (monotonic clock). It is the
# patience of the engine's client (three tries of 5 s): past it the read waits for the lock as it did before there
# was a kept state, so a gateway stuck holding its lock stops answering and the engine's own alarm for it fires
KEPT_MAX_AGE_S = 15.0
ENTITLEMENT_FAILS = 3
ENTITLEMENT_WINDOW_S = 90.0
# W6: listed after the serving process's own refusals in `pre_arm_codes`, as they always were (a refused arming is
# paged again only when its list of codes changes)
ARM_CODES_LAST: Final = frozenset({"CALENDAR_NOT_COVERED", "LATCHED"})
CLOSING_RETRY_S = 5.0  # `_closing_view`: until a closing read that failed is tried again
SNAPSHOT_MAX_AGE_S = 30.0
QUOTE_AGE_HOLD_S = 120.0  # the SLO quote_age_ms is published for this long after the entry check it describes
CLOCK_EVERY_S = 30.0
SHUT_CONFIRM_S = 30.0  # a shut reading inside the session moves the close only once a later reading confirms it
# N: after a calendar fetch that left today uncovered, the next try waits. Each try is one routine read beside the
# poll's 92 a minute (three reads a poll and the clock), so a try on every poll would take the pool past its 100.
# With a calendar kept from an earlier day: one try a minute (93). With none held at all: one every 10 s (98).
CALENDAR_RETRY_KEPT_S = 60.0
CALENDAR_RETRY_NONE_S = 10.0
# F3: a DNE sweep whose positions read fails is tried again: the 14:55 job sleeps these steps (5 tries over 2 min);
# the gateway retries on every poll for the same 2 minutes. After that, DNE_SWEEP_FAILED (paged) so the owner can act
# in the broker's app before Alpaca's 15:00 cut-off.
DNE_RETRY_S: Final = (10.0, 20.0, 30.0, 60.0)
STREAM_DOWN_PAGE_S: Final = 300.0  # the trade stream not up for this long is paged (TRADE_STREAM_DOWN); polling goes on
DNE_RETRY_WINDOW_S: Final = sum(DNE_RETRY_S)
# Conditions that come and go poll by poll (a renewal that fails now and then, a stop refused and then sent): resolved
# only after CLEAR_POLLS polls in a row without them, and one that comes back within REPAGE_QUIET_S of its resolve is
# paged again only once it has lasted its REPAGE_AFTER_S (a lost lease sooner: what reduces a position runs on the
# lease last granted for under two minutes).
DAMPED: Final = frozenset({"LEASE_LOST", "BROKER_RATE_LIMITED", "STANDING_CHECK_FAILED"})
CLEAR_POLLS: Final = 3
REPAGE_QUIET_S: Final = 1800.0
REPAGE_AFTER_S: Final = {"LEASE_LOST": 30.0, "BROKER_RATE_LIMITED": 60.0, "STANDING_CHECK_FAILED": 60.0}
POSITION_FINDINGS = frozenset({"UNKNOWN_POSITION", "POSITION_SHORTFALL", "SHORT_POSITION"})
# R1: the fifth reconciled view with a position finding, on any symbol, confirms the findings of that view. A finding
# that moves between symbols, or comes and goes, is never "the same symbol at two views in a row", and is not left
# unconfirmed (nobody paged) for longer than this. G-1: a view with no finding does not start the count again; only
# this many views IN A ROW with no position finding do
R1_VIEWS_IN_A_ROW: Final = 5
# W2: a lost priority-5 page, kept on the data volume with its New York date, so a restart does not clear it
PAGE_LOST_FILE: Final = "page-lost.json"
PAGER_CODES: Final = ("PAGE_LOST", "PAGER_UNAVAILABLE")
# a priority-5 page another instance raised (a predecessor) is not sent yet and not yet claimed: no entry until it is
PREDECESSOR_HOLD: Final = "PREDECESSOR_PAGE_UNCLAIMED"
PREDECESSOR_PAGE_AFTER_S: Final = 300.0  # a hold this long is past every claim (120 s): paged, so it is never silent


class PredecessorPages(Protocol):
    """A predecessor's unsent priority-5 pages on the gateway's pager root, and the pager's watchdog sweeps
    (`runtime.Pages`)."""

    def unclaimed_foreign(self) -> list[str]: ...

    def sweep_seq(self) -> int: ...

    def swept_since(self, seq: int) -> bool: ...


# A9: the 09:05 pager check's verdict (`jobs.pager_check`). Arming and the 09:20 check refuse PAGER_UNVERIFIED unless
# it holds a check taken today (New York) with EVERY one of these channels `accepted` (decision 3: both channels).
PAGER_CHECK_FILE: Final = "pager-check.json"
PAGER_CHECK_SCHEMA: Final = "quantdesk-execution/pager-check@1"
PAGER_CHANNELS: Final = ("pushover", "telegram")
PAGER_CHECK_AHEAD_S: Final = 5.0  # a check stamped further ahead of the clock than this is not believed


def pager_check_passed(data_dir: Path, today: dt.date, now: dt.datetime) -> dt.datetime | None:
    """When `<data>/pager-check.json` holds a passing check for `today` (New York): its time (UTC, with an offset);
    otherwise None. Passing means exactly: the file reads and parses as one JSON object of this repo's schema, its
    `ny_date` is `today`, its `ts` has an offset, falls on that New York date and is not ahead of `now` (beyond
    PAGER_CHECK_AHEAD_S), and its `channels` name exactly PAGER_CHANNELS, each `accepted`. Anything else (missing,
    unreadable, malformed, another day past or future, one channel only, not_configured, refused, unreachable) is
    None. Never raises. The one rule for the arming refusal (PAGER_UNVERIFIED) and for ending a held PAGE_LOST."""
    try:
        doc = json.loads((data_dir / PAGER_CHECK_FILE).read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("schema") != PAGER_CHECK_SCHEMA:
            return None
        day, ts, channels = doc.get("ny_date"), doc.get("ts"), doc.get("channels")
        if not isinstance(day, str) or not isinstance(ts, str) or not isinstance(channels, dict):
            return None
        at = dt.datetime.fromisoformat(ts)
        if at.tzinfo is None or at.utcoffset() is None:
            return None
        if dt.date.fromisoformat(day) != today or at.astimezone(ET).date() != today:
            return None
        if (at - now).total_seconds() > PAGER_CHECK_AHEAD_S:
            return None
        if sorted(channels) != sorted(PAGER_CHANNELS) or any(channels[c] != "accepted" for c in PAGER_CHANNELS):
            return None
        return at.astimezone(dt.UTC)
    except Exception:  # noqa: BLE001 — OSError, bad JSON (even too deep to parse), a bad date: not verified
        return None


def fault_code(reason: object) -> str:
    """A disarm's reason code: a DisarmReason member as it is; anything else (a caller's slip, a row core's enum
    does not know) is CONTRACT_MISMATCH, a fault, never OWNER and never LATCH (the one reason the QD-EXP-0004 scorer
    can treat as an explained loss). A reason outside the control contract is a contract mismatch. Core 0.4.0 has no
    UNKNOWN reason and the contract's enum takes only its members; an UNKNOWN member is owed by core 0.4.1."""
    code = str(reason)
    return code if code in DisarmReason.__members__ else DisarmReason.CONTRACT_MISMATCH.value


class PagerUnavailable(Exception):
    """No pager could be built (W3): no page can reach the owner, so no entry is allowed."""


class RelayBudgetError(RuntimeError):
    code = "RELAY_BUDGET"


@dataclass
class Result:
    status: str  # accepted | refused | duplicate
    codes: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)

    def doc(self) -> dict[str, Any]:
        return {"status": self.status, "codes": self.codes, **self.detail}


class MarketView(Protocol):
    """What the gateway needs from market data besides quotes."""

    def market_halt(self) -> bool: ...

    def entitlement_ok(self) -> bool: ...

    def calendar(self) -> Calendar | None: ...


# The pages about the order-event feed to the api. They say the api's copy of the order events is behind or differs;
# no order, stop or position depends on that copy, so they go out one priority lower than the gateway's urgent pages
# (4, core's default): a priority-5 page that can be neither sent nor spooled turns entries off, and a feed page must
# never do that. (The warnings, `runtime.WARN_PAGES`, go lower still: 3.)
FEED_PAGES: Final = frozenset(
    {
        "ORDER_EVENTS_CONFLICT",
        "ORDER_EVENTS_REFUSED",
        "ORDER_EVENTS_UNDELIVERED",
        "ORDER_EVENTS_JOURNAL_UNREADABLE",
        "ORDER_EVENT_SKIPPED",
        "ORDER_EVENT_AHEAD_OF_CLOCK",
    }
)


def page_priority(code: str) -> int:
    """The feed's part of the page priority: 4 for a feed page, 5 otherwise. `runtime.page_priority`, which every
    page of the gateway goes out with, takes this for a feed page and adds the warnings (3)."""
    return 4 if code in FEED_PAGES else 5


@dataclass
class EventFeed:
    """What `jobs.publish` remembers between sends. In memory only: after a restart the feed starts again from the
    journal's first event (the api answers a duplicate as taken).

      * `limit`: the batch size after a refused batch (None: full).
      * `held`, `tries`: the event last refused when sent alone, and its refusals in a row.
      * `aside`: the events set aside because the api called them ahead of its clock, sent again one at each
        publish until it takes them; `aside_told`: those of them it then refused for another reason (logged once).
      * `since`, `told`: when the events waiting now were first not taken, and whether that wait was logged.
      * `lock_busy`: the last publish found the gateway lock busy (logged when it turns, not at every beat).
      * `unreadable`: the last publish could not read the journal's new part (logged when it turns)."""

    limit: int | None = None
    held: dict[str, Any] | None = None
    tries: int = 0
    aside: list[dict[str, Any]] = field(default_factory=list)
    aside_told: list[dict[str, Any]] = field(default_factory=list)
    since: dt.datetime | None = None
    told: bool = False
    lock_busy: bool = False
    unreadable: bool = False


def _host_time_at(stamp: dt.datetime, asked: dt.datetime, answered: dt.datetime) -> dt.datetime:
    """The host time one read of the broker clock is compared with: the moment between `asked` (this host's wall
    clock before the request left) and `answered` (the same clock once the answer was in) that lies nearest the
    broker's `stamp`.

    The broker stamped its answer at some moment of this host's clock between those two; which one, the sample does
    not say. So the sample proves only that the clocks differ by AT LEAST the distance from the stamp to that span:
    nothing when the stamp falls inside it, `asked - stamp` when the stamp is older than the request (this host is
    ahead), `answered - stamp` (negative) when it is later than the answer (this host is behind). That least
    difference is what core's SkewMonitor is given, against its own bound (MAX_SKEW_S, 2 s, which nothing here
    widens or sets): a sample over it disarms as before. Comparing with `answered` alone, as was done, counted the
    time the answer took as skew, and one slow answer between two agreeing clocks ended the session.

    What this gives up, and why it must: a true skew is seen in full only by an answer that takes no time. One that
    takes `d` seconds can show up to `d` less of it, because a skew that large is then not told apart from a slow
    answer. When every answer is slow such a skew is never proved here, however long it lasts; and a wall clock that
    is stepped during the read moves one end of the span, so that the step shows only at the next read. So a sample
    that raises nothing is not a good reading for that alone: `_skew_within` says which one is (FF-4).

    Never looser than the comparison it replaces in the two cases that leave no span. A wall clock set back during
    the read (`answered` before `asked`): the answer is `answered`, as before. A time with no zone cannot be placed
    in the span: `answered` again, and it is core's monitor that refuses it (CLOCK_NAIVE), as before."""
    try:
        return min(max(stamp, asked), answered)  # `answered` whenever it is before `asked`
    except TypeError:
        return answered


def _read_whole(orders: list[BrokerOrder], positions: list[Position]) -> bool:
    """FW-1: no row of the two answers says nothing (`malformed`, broker/base.py), and no symbol comes twice: the
    gateway keeps one row a symbol, so a held one could be lost behind another."""
    read = not getattr(orders, "malformed", 0) and not getattr(positions, "malformed", 0)
    return read and len({p.symbol for p in positions}) == len(positions)


def _skew_within(stamp: dt.datetime, asked: dt.datetime, answered: dt.datetime, took_s: float, max_s: float) -> bool:
    """FF-4: does one read of the broker clock PROVE that the two clocks differ by no more than `max_s`?

    `_host_time_at` gives the least difference the read shows; this is about the most it leaves possible. The stamp
    was made at some moment of the read, so the whole span has to lie within `max_s` of it: the time the answer took
    is part of the reading's error. The span is told twice, by the wall clock (`asked` to `answered`) and by the
    monotonic clock (`took_s`, from either end): a wall clock that was stepped during the read makes them differ, and
    then neither is taken on trust. A time that cannot be compared (no zone) proves nothing."""
    took = dt.timedelta(seconds=max(took_s, 0.0))
    try:
        return all(
            abs((host - stamp).total_seconds()) <= max_s for host in (asked, answered, asked + took, answered - took)
        )
    except TypeError:
        return False


def _covers(cal: Calendar, day: dt.date) -> bool:
    try:
        cal.session_for(day)
    except FailClosedError:
        return False
    return True


class Gateway:
    def __init__(
        self,
        *,
        broker: Broker,
        oms: OMS,
        journal: Journal,
        lease: Lease,
        quotes: QuoteSource,
        market: MarketView,
        policy: AccountPolicy,
        account_ref: str,
        engines: tuple[str, ...],
        data_dir: Path,
        kill_root: Path,
        arm_source: Callable[[], Mapping[str, Any] | None],
        latches: Latches,
        page: Callable[[str], None],
        now: Callable[[], dt.datetime],
        limits: Limits | None = None,
        heartbeats: Heartbeats | None = None,
        skew: SkewMonitor | None = None,
        contracts_ok: Callable[[], bool] | None = None,
        report_disarm: Callable[[Mapping[str, Any]], object] | None = None,
        arrival: Callable[[str, str | None, str | None], bool] | None = None,
        resolve: Callable[[str], None] | None = None,
        lapsed: Callable[[str], None] | None = None,
        held: Callable[[str], None] | None = None,
        rings_now: Callable[[str], bool] | None = None,
        controls: Callable[[], list[dict[str, Any]]] | None = None,
        pager_check: Callable[[], None] | None = None,
        predecessor: PredecessorPages | None = None,
        pager_channels: tuple[str, ...] = (),
        monotonic: Callable[[], float] = time.monotonic,
        log: Callable[..., None] | None = None,
        auto: auto_arm.Chain | None = None,
        polls: bool = True,  # False: a scheduled job beside the serving process
    ) -> None:
        # automatic arming: with no chain wired, every automatic record is refused and no file is touched
        self.auto = auto if auto is not None else auto_arm.Chain.unwired(data_dir, now)
        self.b, self.oms, self.j, self.lease, self.quotes, self.market = broker, oms, journal, lease, quotes, market
        self.policy, self.account_ref, self.engines = policy, account_ref, engines
        # D-032: the environment is the owner's policy's. It is only handed to core (arming, the guard's F checks) and
        # written in the snapshot; nothing here compares it
        self.env: Environment = policy.env
        self.data_dir, self.arm_source, self.latches, self.page, self.now = data_dir, arm_source, latches, page, now
        self._unprotected: dict[str, int] = {}  # trade id -> fresh polls in a row with no resting stop
        self.report_disarm, self.arrival = report_disarm, arrival
        self._untold = False  # a poll is on its way and has not come to its api call yet
        self._arm_read = False  # this very poll has read which arming the api serves
        self._unread = False  # a poll is on its way and has not asked which arming the api serves yet
        self._early: dict[str, bool] = {}  # the disarms made in it so far: code -> not one that stood already
        self.disarm_told = DisarmReports(
            data_dir, lambda rec: self.report_disarm(rec) if self.report_disarm is not None else True, now,
            self._page_once, polls=polls,
        )  # fmt: skip
        self.arm_source_ok = False
        self._relay_lock = threading.Lock()
        self._relay: dict[str, tuple[dt.datetime, Any]] = {}
        self._relay_calls: list[dt.datetime] = []
        self.lim: Limits = limits or Limits()
        self.hb = heartbeats or Heartbeats(self.lim.heartbeat_max_s)
        self.kill = KillController(kill_root, oms, page, self.hb, engines)
        self.standing = StandingStops(self)  # risk/standing.py: the standing stops, checked each poll
        self.kill.close = self.standing.own_close
        self.database_lost = DatabaseLost(self)  # risk/database_lost.py: DB-2 to DB-6, called three times a poll
        self.skew = skew or SkewMonitor()
        self.contracts_ok = contracts_ok or _contracts_ok
        self.lock = threading.RLock()
        # B1: per engine, the last engine-state answer built under the lock and when it was built, on the monotonic
        # clock (`_keep_states`, `engine_state`). Written only by a thread that holds the lock; read without it, one
        # whole (time, answer) pair at a time (a dict lookup), so an answer is never judged by another one's age
        self._kept: dict[str, tuple[float, dict[str, Any], dt.datetime | None]] = {}
        self._view_reads: list[tuple[str, float]] = []  # B1: this poll's broker reads and how long each took
        self.arming: ArmingRecord | None = None
        self.arm_seen: str | None = None
        self.disarmed: dict[str, str] = {}
        # this arming's LATCH disarm came from a latch file that could not be read, not from a loss: until the owner
        # arms again every entry refusal says LATCH_UNREADABLE beside DISARMED_LATCH (the disarm record's reason is
        # LATCH: the contract has no reason of its own for it yet)
        self.latch_fault = False
        self.arm_refused: list[str] = []
        self._refused_of: dt.date | None = None  # the New York day the refused arming was issued on
        self.intents: dict[str, dict[str, Any]] = {}
        self.results: dict[str, Result] = {}  # every answered intent: re-posts get the same answer (review A)
        self._notes_before = 0
        self._close_seq = 0
        self.dne_left: list[str] = []  # the expiring contracts the last sweep did not instruct (refused, or no time)
        self.cash_flows = Decimal(0)
        self._flows_day: dt.date | None = None  # FF-2: the New York day this process read `cash_flows` for
        self._flows_unread = False  # asked for at this poll and not read: the journalled arming is not judged
        self.controls = controls
        self.pager_check = pager_check  # None is no pager: entries off (PAGER_UNAVAILABLE, W3), never "no check"
        # a predecessor's unsent priority-5 pages on this pager's root (runtime.Pages.unclaimed_foreign): entries held
        self.predecessor = predecessor
        self._foreign_seen: set[str] = set()
        # the sweep count when a foreign marker was last seen gone. At the start, as if one had just gone: the pager's
        # first sweep may claim (rename) a predecessor's marker before the markers are read here, so entries wait for
        # one full sweep that began after the start (about a second) and a pager check after it
        self._foreign_gone_seq: int | None = None
        if predecessor is not None:
            try:
                self._foreign_gone_seq = predecessor.sweep_seq()
            except Exception:  # noqa: BLE001 — no count: wait for the first sweep there is
                self._foreign_gone_seq = 0
        self._held_since: float | None = None
        # R1 (A9): the channels this process's own pager was built with (core's `Alerts.channels_configured`); an
        # arming needs every one of PAGER_CHANNELS here too, not only in the 09:05 check's file
        self.pager_channels = pager_channels
        self.log: Callable[..., None] = log or (lambda event, **fields: None)
        self._lost_day: dt.date | None = None  # W2: the New York day of the last lost page held (memory and file)
        self._lost_at: dt.datetime | None = None  # A9: when this process last lost a page (memory), UTC
        self._lost_unreadable_told = False
        self._pages_fault_told = False
        self.calendar: Calendar | None = None
        self.monotonic = monotonic
        self._calendar_tried: float | None = None  # the last fetch that left today uncovered (monotonic), N
        self._calendar_failed = False  # that fetch failed while a calendar was held: paged until one succeeds
        self._calendar_day: dt.date | None = None  # the New York day `calendar` was fetched on (once a day, P-CAL 4)
        self._clock: BrokerClock | None = None  # the broker clock as last read (every CLOCK_EVERY_S), P-CAL 1
        # the New York day the clock showed a session on, and that day's close when it showed one (`_note_clock`)
        self._clock_seen: tuple[dt.date, dt.datetime | None] | None = None
        # P-N2: an open market's close, kept for the day, and the date of the next open that reading gave
        self._clock_open: tuple[dt.date, dt.datetime, dt.date] | None = None
        self._dne_told: tuple[dt.date, set[str]] | None = None  # the contracts instructed today: a retry repeats none
        self.reconcile_clean = False
        self._reconciled = False  # no reconcile has run yet: RECONCILE_UNCLEAN alone is not yet a refused arming
        self._arm_unpaged = False  # a restore that waited for the first reconcile: paged if still refused after it
        self.reconcile_codes: list[str] = []
        self.last_view: dt.datetime | None = None
        self._reconciled_view: dt.datetime | None = None  # `last_view` as the last reconcile judged it
        self.positions: dict[str, Position] = {}
        self._positions_at: dt.datetime | None = None  # T3x: when the read that gave `positions` came back
        self.open_orders: list[BrokerOrder] = []
        # FW-1: whether every row of those two answers was read; for the flat view and the one entry a day
        self._view_whole = False
        self.market_halt = True
        self.stream_healthy = False
        self._stream_down_since: float | None = None  # the first poll that found the stream not up (monotonic)
        self._paged: set[str] = set()
        self._journal_arm: str | None = None  # the last arm record accepted before a restart
        self._journal_arm_gone = False  # since this start the source answered without the journal's arming
        self._journal_disarms: dict[str, str] = {}  # and the disarms journalled after it: a restart keeps them
        self._over = self._saved_over()  # an arming that was first read by the poll that found a fault, and its disarms
        self._lease_journalled: tuple[str, int] | None = None  # the (holder, token) this process last journalled
        self._position_findings: set[tuple[str, str]] = set()  # R1: (code, symbol) the last reconciled view held
        self._finding_views = 0  # R1: the reconciled views that held a position finding since the count last began
        self._clean_views = 0  # G-1: the reconciled views in a row, this one included, with no position finding
        self._excess_prev: set[str] = set()
        self._firing: set[str] = set()
        self._firing_now: set[str] = set()
        self._episode: set[str] = set()  # the DAMPED conditions that fired and are not resolved yet
        self._clear: dict[str, int] = {}  # polls in a row without one of them
        self._resolved_at: dict[str, float] = {}  # when one was last resolved (monotonic)
        self._again_since: dict[str, float] = {}  # one that came back within REPAGE_QUIET_S: since when (monotonic)
        self._day: dt.date | None = None
        self._clock_at: float | None = None  # the last try at the broker clock, on this host's monotonic clock
        self._clock_failed = False
        self._clock_good_at: float | None = None  # the last good read of the broker clock (monotonic)
        self._closing_at: float | None = None  # `_closing_view`: its last orders and positions (monotonic)
        self._closing_asked: float | None = None  # when they were last sent, answered or not
        self._closing_failed = False  # that one got no answer
        self._view_at: float | None = None  # the last good view of the account (monotonic); `last_view` is its date
        # P-CAL 13: the first reading stamped today that found the market shut since the last one that found it
        # open: (day, its stamp, this host's time when it was read, confirmed by a later reading). An open reading
        # ends it.
        self._clock_shut: tuple[dt.date, dt.datetime, float, bool] | None = None
        self._dne_capped: dt.date | None = None  # the day's sweep was done off a close only shut readings gave
        # the session a calendar held earlier today gave for today, with the earliest close of any (P-CAL 14)
        self._session_kept: tuple[dt.date, Any] | None = None
        self._dne_done: dt.date | None = None
        # F4: the session's broker refusals of entries, by class (engine_state `broker_rejected_entries`). Each order
        # is counted once: its refusal is answered once and kept in `results` for every re-post
        self.entry_rejects: dict[str, int] = {}
        # F3: the day's first sweep try, for the bound: the day, its time on the monotonic clock (the bound is
        # measured on that) and on the wall clock (only to tell a wall clock that was set back since)
        self._dne_first: tuple[dt.date, float, dt.datetime] | None = None
        # the order events journalled and not yet published to the api, oldest first, each with its journal line.
        # Filled by `new_order_events` from the journal's new lines (`Tail`), emptied by `mark_published`.
        self._events: collections.deque[tuple[int, dict[str, Any]]] = collections.deque()
        self._tail = Tail(journal.path)
        self._tail_seq = -1  # the journal's seq when its file was last read to the end
        self._events_mu = threading.Lock()  # the three above; never held with, or instead of, the gateway lock
        self.feed = EventFeed()
        self._ent_fails = 0
        self._ent_first: float | None = None  # the first failed entitlement read of a run (monotonic)
        self.entries_off: set[str] = set()  # pauses that end by themselves (entitlement), unlike a disarm
        self._stream_q: collections.deque[TradeUpdate] = collections.deque()
        self.last_account: Account | None = None
        # per engine: (the age of the quote its last entry was checked on, when that check ran)
        self._quote_age: dict[str, tuple[float, dt.datetime]] = {}
        self.resolve = resolve
        self.lapsed, self.held = lapsed, held  # a page that no longer applies; a page held back (DAMPED)
        self.rings_now = rings_now  # QP: a page sent without sound that is a danger now
        self.own_flatten = OwnFlatten(self)  # QP: FLATTEN_NOT_FLAT
        self.trade_watch = TradeWatch(self)  # QP: NO_KNOWN_STOP, CLOSE_NOT_KNOWN, CANNOT_CLOSE, latches
        oms.opening_minute = self.in_opening_minute  # E7: wired here, so every gateway (and every test) has it
        oms.session_close = self._close_at
        oms.in_session = self._in_session
        oms.resolve = self._resolve_page
        oms.page_once = self._page_once
        oms.log = self.log
        j_on_fail = journal._on_failure
        if j_on_fail is None:
            journal._on_failure = lambda why: self.disarm(DisarmReason.JOURNAL_FAILURE)
        self._refusal_row: dict[str, list[str]] = {}  # the codes of the last `rejected` row written for each intent
        self._replay()
        if self.pager_check is None:
            self.entries_off.add("PAGER_UNAVAILABLE")
        self._pages_ok(check=False)  # a restart shows a loss kept from earlier today before its first poll
        self._started_open = bool(oms.active())  # a start that finds trades open is paged at the first poll
        if not broker.account_verified:  # QD-DEC-0005: no entry before this process has verified its account
            self.entries_off.add("ACCOUNT_UNVERIFIED")  # paged by the poll (`_account_gate`), never by a job

    # ---- start ---------------------------------------------------------------------------------------------------
    def _replay(self) -> None:
        recs = self.j.records() if self.j.path.exists() else []
        self.oms.s.ob.replay(recs)
        for r in recs:
            body = {k: v for k, v in r.items() if k != ledger.CHAIN_KEY}
            if r.get("schema") == "quantdesk/intent@1":
                self.intents[r["intent_id"]] = body
            elif r.get("event") == "intent_received" and r.get("engine") == "execution" and r.get("raw"):
                with contextlib.suppress(ValueError, TypeError):
                    self._close_seq = max(self._close_seq, int(json.loads(r["raw"]).get("close_delivery_seq", 0)))
            elif r.get("event") == "rejected" and r.get("client_order_id") is None and r.get("reason_code"):
                # every code the refusal had; a row written before reason_codes existed has its one code
                codes = r.get("reason_codes") or [r["reason_code"]]
                self.results[r["intent_id"]] = Result("refused", [str(c) for c in codes])
                self._refusal_row[r["intent_id"]] = [str(c) for c in codes]
            elif r.get("schema") == "quantdesk/control@1" and r.get("type") == "arm":
                self._journal_arm, self._journal_disarms = canonical_json(body), {}
            elif r.get("schema") == "quantdesk/control@1" and r.get("type") == "disarm" and self._journal_arm:
                self._journal_disarms[fault_code(r["reason_code"])] = str(r["ts"])

    def _resolve_page(self, code: str) -> None:
        """A page of the manager's that is a condition has ended (a trade's stop is the right size again)."""
        if self.resolve is not None:
            self.resolve(code)

    def _page_once(self, code: str) -> None:
        """An event page: once per code per New York day (the pager's key carries the date, so the owner hears
        about it again tomorrow, E2). QP: and once more when it went out without sound and is a danger now."""
        if code not in self._paged or (self.rings_now is not None and self.rings_now(code)):
            self._paged.add(code)
            self.page(code)

    def _condition(self, code: str) -> None:
        """A condition page: fired while the condition holds this poll, paged once per day while it persists, and
        resolved by `_resolve_cleared` (E2): at the first poll without it, or for a DAMPED one after CLEAR_POLLS
        polls in a row without it (one of those is also held back when it returns soon after, `_repage`)."""
        self._firing_now.add(code)
        if code in DAMPED and not self._repage(code):
            return
        self._page_once(code)

    def _repage(self, code: str) -> bool:
        """A DAMPED condition holds this poll: may it be paged? Not while it was resolved under REPAGE_QUIET_S ago
        and has been back for under its REPAGE_AFTER_S: that is said once (`held`) and paged when it has lasted. Both
        on the monotonic clock; a time that reads as negative holds nothing back."""
        self._episode.add(code)
        self._clear.pop(code, None)
        if code in self._paged:
            return True
        now, last = self.monotonic(), self._resolved_at.get(code)
        if last is not None and 0 <= now - last < REPAGE_QUIET_S:
            since = self._again_since.get(code)
            if since is None:
                self._again_since[code] = now
                if self.held is not None:
                    self.held(code)
                return False
            if 0 <= now - since < REPAGE_AFTER_S[code]:
                return False
        return True

    def _end_episode(self, code: str, *, lapsed: bool = False) -> None:
        """A DAMPED condition is over. A page sent for it is resolved (or, `lapsed`, said to no longer apply); one
        that was held back and never paged ends with nothing sent."""
        self._episode.discard(code)
        self._clear.pop(code, None)
        self._again_since.pop(code, None)
        if code not in self._paged:
            return
        self._paged.discard(code)
        self._resolved_at[code] = self.monotonic()
        tell = self.lapsed if lapsed else self.resolve
        if tell is not None:
            tell(code)

    def _resolve_cleared(self) -> None:
        for code in self._firing - self._firing_now - DAMPED:
            if self.resolve is not None:
                self.resolve(code)
            self._paged.discard(code)
        for code in sorted(self._episode - self._firing_now):
            self._clear[code] = self._clear.get(code, 0) + 1
            if self._clear[code] >= CLEAR_POLLS:
                self._end_episode(code)
        self._firing, self._firing_now = self._firing_now, set()

    def _new_day(self) -> None:
        d = self.ny_date()
        if d != self._day:
            self._day = d
            self._paged.clear()  # the pager's keys carry the date too; a new session pages persistent faults again
            self.entry_rejects = {}

    def _entitlement(self) -> None:
        """E8 (re-review): three failed `/entitlement` reads in a row spanning at least 90 s turn entries OFF (code
        ENTITLEMENT_LOST, paged); the next good read turns them back on. Not a disarm: a latch or a disarm ends the
        session for the day; this only pauses entries while market-data cannot prove SIP and OPRA."""
        if self.market.entitlement_ok():
            self._ent_fails, self._ent_first = 0, None
            self.entries_off.discard("ENTITLEMENT_LOST")
            return
        self._ent_fails += 1
        if self._ent_first is None:
            self._ent_first = self.monotonic()
        # the 90 s run on the monotonic clock; a time since the first failure that reads as negative is not "too
        # soon": entries go off
        if self._ent_fails >= ENTITLEMENT_FAILS and not 0 <= self.monotonic() - self._ent_first < ENTITLEMENT_WINDOW_S:
            self.entries_off.add("ENTITLEMENT_LOST")
        if "ENTITLEMENT_LOST" in self.entries_off:
            self._condition("ENTITLEMENT_LOST")

    def _snapshot_usable(self) -> bool:
        return self._within(self._view_at, SNAPSHOT_MAX_AGE_S)

    # ---- B1: fit to manage positions (the off-host ping, `jobs.minute_tick`) --------------------------------------
    def watching(self) -> bool:
        """B1: armed, or holding anything (`_holding`). Reads nothing but memory: no calendar or close-time code, so
        a flat, disarmed gateway is told apart before any of that can fail."""
        with self.lock:
            return self.armed() or self._holding()

    def _holding(self) -> bool:
        """A trade of ours holds shares or contracts, the last broker view has a position of any size (ours or not,
        a delivered one too), or reconcile has confirmed a position finding (UNKNOWN_POSITION, POSITION_SHORTFALL,
        SHORT_POSITION)."""
        return (
            any(t.held > 0 for t in self.oms.active())
            or any(p.qty != 0 for p in self.positions.values())
            or any(c in POSITION_FINDINGS for c in self.reconcile_codes)
        )

    def may_hold(self) -> bool:
        """QP: may a trade be open? True unless a view of the broker no older than SNAPSHOT_MAX_AGE_S shows no position
        and no trade of ours is active (an entry sent and not settled may have filled). From memory, without the lock:
        it is asked while a page is raised, and must neither wait for a poll nor hold one up."""
        return not self._snapshot_usable() or bool(self.oms.active()) or self._holding()

    def fitness(self) -> tuple[bool, str | None, bool]:
        """B1: (watching, the first failing reason word or None, holding after today's close). Not watching (disarmed
        and flat) is decided first and answers (False, None, False). Read from memory and the latch files only: no
        broker call, no lease-store read, and nothing is changed (no latch, no disarm, no `entries_off`, no page)."""
        with self.lock:
            if not self.watching():
                return False, None, False
            close = self._close_at()
            after_close = self._holding() and close is not None and self.now() >= close
            return True, self._fit_word(off=self._off_hours()), after_close

    def _fit_word(self, *, off: bool) -> str | None:
        """The reason words in their fixed order (docs/kill-states.md). Off hours (`_off_hours`), armed or holding,
        only the first four are asked: journal, lease, broker view, and reconcile's position findings."""
        if not self.j.healthy:
            return "JOURNAL_FAILURE"
        if not self.lease.held():
            return "LEASE_NOT_HELD"
        if not self._snapshot_usable():
            return "BROKER_VIEW_STALE"
        if any(c in POSITION_FINDINGS for c in self.reconcile_codes):
            return "RECONCILE_MISMATCH"
        if off:
            return None  # off hours: journal, lease, view and reconcile only
        if not self._clock_fresh():
            return "BROKER_CLOCK_STALE"
        if not self._calendar_ok():
            return "CALENDAR_NOT_COVERED"
        if not self._stream_fit():
            return "TRADE_STREAM_DOWN"
        latched = self.latches.active(self.ny_date())
        if "unprotected" in latched or "unprotected:unreadable" in latched:
            return "UNPROTECTED_LATCH"
        if self._held_unprotected():
            return "POSITION_UNPROTECTED"
        if "ENTITLEMENT_LOST" in self.entries_off:
            return "ENTITLEMENT_LOST"
        if "PAGE_LOST" in self.entries_off:  # set by the entry gate here; held and read every poll with W2 (#39)
            return "PAGE_LOST"
        if self.pager_check is None or "PAGER_UNAVAILABLE" in self.entries_off:  # no pager (runtime.build), W3
            return "PAGER_UNAVAILABLE"
        return None

    def _off_hours(self) -> bool:
        """Proven outside today's regular session: today's close (the calendar's, or one the broker clock showed) has
        passed, or a calendar whose days can be trusted gives no session today or one not open yet. A day that
        cannot be told is in session: the full rule."""
        now, close = self.now(), self._close_at()
        if close is not None and now >= close:
            return True
        if not self._days_ok():
            return False
        s = self._session()
        return s is None or now < s.open

    def _stream_fit(self) -> bool:
        """The trade stream is up, or a poll found it down under STREAM_DOWN_PAGE_S ago (monotonic)."""
        since = self._stream_down_since
        return self.stream_healthy or (since is not None and 0 <= self.monotonic() - since < STREAM_DOWN_PAGE_S)

    def _held_unprotected(self) -> bool:
        """A held position with no stop resting at the broker for all of it (`protected_at_broker`), outside the
        unprotected latch's count: not one the latch leaves out (an exit under way, a stop held back for an exit, a
        flatten, a rate-limited stop send), nor one counted fewer than `unprotected_polls_latch` fresh polls with no
        stop working. A stop that is working but does not rest for the whole position fails here."""
        for t in self.oms.active():
            if t.held <= 0:
                continue
            if sum(o.remaining for o in self.oms.stops_resting(t, self.open_orders)) >= t.held:
                continue
            if t.state != "open" or t.trade_id in self.oms.stop_rate_limited or t.trade_id in self.oms._closing:
                continue
            if self.oms._working_sell(t) is not None or self.oms._hold_active(t):
                continue
            if not self._stop_working(t) and self._unprotected.get(t.trade_id, 0) < self.lim.unprotected_polls_latch:
                continue
            return True
        return False

    def _close_at(self) -> dt.datetime | None:
        """Today's close for the protective rules only (the session-end flatten, the expiry-day flatten, the
        do-not-exercise sweep, the last call of a deferred flatten): the held calendar's, or, when the broker clock
        has shown an earlier close for today (P-CAL: a half day the calendar does not have), that earlier one.
        Entries never read this. With no calendar that has a session today (none held, one that does not cover
        today, one the clock contradicts) the close is the one the broker clock itself has shown (`_clock_close`,
        P-N2)."""
        s, seen, shut = self._session(), self._clock_today(), self._shut_in_session(confirmed=True)
        if s is None:
            return self._clock_close()
        close: dt.datetime = s.close
        if shut is not None:  # found shut inside this session, twice: it closed no later than the first reading
            close = min(close, shut)
        return close if seen is None or seen[1] is None else min(close, seen[1])

    def _in_session(self) -> bool:
        """A1: today's session has opened (when the calendar gives one) and its protective close (`_close_at`) has
        not come. No close known: not in session."""
        close, s, now = self._close_at(), self._session(), self.now()
        return close is not None and now < close and (s is None or s.open <= now)

    def in_opening_minute(self) -> bool:
        """E7: the first minute of the session, when no market order is sent."""
        s = self._session()
        return s is not None and s.open <= self.now() < s.open + self.lim.opening_minute

    # ---- arming --------------------------------------------------------------------------------------------------
    def armed(self) -> bool:
        return self.arming is not None and not self.disarmed

    def disarm(self, reason: DisarmReason) -> None:
        with self.lock:
            code = fault_code(reason)
            self.auto.suspend(code)  # every disarm keeps automatic arming off, a repeated one too
            if self._unread:
                self._early.setdefault(code, code not in self.disarmed)
            if code in self.disarmed:
                return
            self._drop_kept()  # B1: before the disarm takes its time, so no kept answer is stamped later than it
            self.disarmed[code] = to_utc_iso(self.now())
            self._marker(False)
            self.page(f"DISARMED_{code}")
            rec = self._disarm_row(code)
            self._persist_disarms()
            if self.report_disarm is not None:  # the api shows armed until it hears; the gateway is not
                # a poll tells it, after its protective work (`_tell_disarm`)
                self.disarm_told.owe(rec, early=self._unread)
                if not self.disarm_told.polls:
                    self.disarm_told.send_now()

    def _disarm_row(self, code: str) -> dict[str, Any]:
        rec = {
            "schema": "quantdesk/control@1",
            "type": "disarm",
            "account_ref": self.account_ref,
            "reason_code": code,
            "actor": "execution",
            "ts": to_utc_iso(self.now()),
        }
        with contextlib.suppress(JournalError):
            self.j.append(rec)
        return rec

    def _hold_over(self, raw: str, early: Mapping[str, bool]) -> None:
        """The faults this poll found before it read the arming are over the arming it then read, one that this service
        has not taken yet (a clock that is off, with him arming while the service was down). They are kept with it: it
        may be taken by this poll or a later one, by this process or the next, and is never armed over them. Only a
        newer arming of his is. A fault that stood already, for an earlier arming, is a new disarm of this one, once."""
        if not early:
            return
        known = self._saved_disarms(raw)
        for code, new in early.items():
            if not new and code not in known:
                self.disarmed.pop(code, None)
                self.disarm(DisarmReason(code))
        self._over = raw, {**{code: self.disarmed[code] for code in early}, **known}
        self._persist_disarms()

    def _tell_disarm(self) -> bool:
        """The poll's one api call, when a disarm is still to be told. Never raises."""
        with contextlib.suppress(Exception):
            return self.disarm_told.step(read=self._arm_read)
        return False

    def _journal_lease(self) -> None:
        """W1: the lease this process holds goes into the journal (control@1 `lease`) once per holder and fencing
        token, so the 09:20 job can tell that the row in the lease store belongs to the process that writes this
        journal. Only by that process, only to a journal that exists and is healthy (a missing journal is `init`'s),
        and only after the poll's protective work: an append that fails turns the journal unhealthy and disarms
        (JOURNAL_FAILURE, reported to the api), as every journal failure does. It is tried again once the journal is
        healthy. Never raises."""
        rec = self.lease.record()
        if rec is None or self.j.read_only or not self.j.healthy or not self.j.path.exists():
            return
        key = (str(rec["holder"]), int(rec["token"]))
        if key == self._lease_journalled:
            return
        try:
            self.j.append(rec)
        except (JournalError, ValueError):
            return
        self._lease_journalled = key

    def _persist_disarms(self) -> None:
        """E18: the session's disarms in their own durable file too, so a disarm survives a restart even when the
        journal (the JOURNAL_FAILURE case) could not record it."""
        try:
            durable_write(
                self.data_dir / "disarms.json",
                json.dumps(
                    {
                        "arm": self.arm_seen or self._journal_arm,
                        "codes": self.disarmed,
                        "latch_fault": self.latch_fault,
                        "over": {"arm": self._over[0], "codes": self._over[1]},
                    },
                    sort_keys=True,
                ),
            )
        except OSError:
            self._page_once("DISARM_FILE_UNWRITABLE")

    def _saved_disarms(self, raw: str) -> dict[str, str]:
        """The disarms kept in the file for this arming, and what is over it (`_hold_over`). Never raises: it is asked
        in front of the poll's protective work, so a file of another shape is one that cannot be read. A code nobody
        knows is still a disarm (`fault_code`)."""
        over = dict(self._over[1]) if self._over[0] == raw else {}
        try:
            d = json.loads((self.data_dir / "disarms.json").read_text(encoding="utf-8"))
            codes = (d.get("codes") or {}) if d.get("arm") == raw else {}
            return {**over, **{fault_code(k): str(v) for k, v in codes.items()}}
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            return over

    def _disarms_damaged(self) -> bool:
        """FV-2: `disarms.json` is there and cannot be read as one, so what it held is not known. No file is the usual
        state: nothing was ever disarmed."""
        try:
            d = json.loads((self.data_dir / "disarms.json").read_text(encoding="utf-8"))
            return not (isinstance(d["arm"], str | None) and isinstance(d["codes"], dict))
        except FileNotFoundError:
            return False
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return True

    def _saved_over(self) -> tuple[str | None, dict[str, str]]:
        """What the last process kept with an arming it may not have taken (`_hold_over`)."""
        try:
            d = json.loads((self.data_dir / "disarms.json").read_text(encoding="utf-8"))["over"]
            return (str(d["arm"]), {fault_code(k): str(v) for k, v in d["codes"].items()}) if d["arm"] else (None, {})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return None, {}

    def _saved_latch_fault(self, raw: str) -> bool:
        """Whether this arming's LATCH disarm was marked a fault. Asked only when there is one. A disarms.json that
        cannot be read, or is not this arming's, leaves it unknown, and unknown counts as a fault (logged): a fault
        read as a loss would be the worse mistake."""
        try:
            d = json.loads((self.data_dir / "disarms.json").read_text(encoding="utf-8"))
            if d.get("arm") == raw and isinstance(d.get("latch_fault"), bool):
                return bool(d["latch_fault"])
        except (OSError, ValueError, AttributeError, RecursionError):
            pass
        self.log("latch_fault_unknown")
        return True

    def _disarm_for_latch(self, active: list[str]) -> None:
        """Disarm on the latches in force. Every file that could not be read is paged LATCH_UNREADABLE and logged.
        When those are all of them (and there is no LATCH disarm yet this arming), the disarm is a fault, marked so
        entries say so until the next arming; with a loss latch among them it is a loss."""
        if self.arming is None:
            self._recall_latch_disarm()
        unreadable = [a for a in active if a.endswith(":unreadable")]
        if unreadable:
            self.log("latch_unreadable", latches=unreadable)
            self._page_once("LATCH_UNREADABLE")
            if len(unreadable) == len(active) and str(DisarmReason.LATCH) not in self.disarmed:
                self.latch_fault = True
        self.disarm(DisarmReason.LATCH)

    def _recall_latch_disarm(self) -> None:
        """F8: with no arming held, the LATCH disarm already recorded for the journal's arming is this one.

        `disarmed` is filled from the journal and disarms.json only when an arming is restored, and a restore is
        refused while a latch is in force (LATCHED). So after a restart with a latch tripped, a position open and no
        arming held, `disarmed` is empty, and the latch found again by `_latches` would be a second DISARMED_LATCH
        page, a second journal row and a second report for one event, at every restart. The recorded LATCH disarm
        of that arming (its journal rows since the arm record, and the file, as a restore reads them) is taken back
        first, with its fault mark, so `disarm` sees it and does nothing.

        Only the LATCH code and only here: every other disarm made with no arming held pages as it did."""
        code, raw = str(DisarmReason.LATCH), self._journal_arm
        if raw is None or code in self.disarmed:
            return
        at = {**self._journal_disarms, **self._saved_disarms(raw)}.get(code)
        if at is None:
            return
        self.disarmed[code] = at
        self.latch_fault = self._saved_latch_fault(raw)

    def _marker(self, on: bool) -> None:
        """Write or remove the armed marker. Only the process that holds the account's lease and writes the journal
        does either (E5): the file may be the serving process's, and a scheduled job or a second gateway beside it
        must never remove it, whichever path asks (a disarm, an arming withdrawn, the expiry, the mirror). And it is
        never removed while a trade is open."""
        if self.j.read_only or not self.lease.ok():
            return
        if not on and self.oms.active():
            return  # still managing a position: the marker stays until the trade is closed, armed or not
        p = self.data_dir / "armed"
        try:
            if on:
                p.write_text(to_utc_iso(self.now()) + "\n", encoding="utf-8")
            else:
                p.unlink(missing_ok=True)
        except OSError:
            self._page_once("ARMED_MARKER_UNWRITABLE")

    def _mirror_marker(self) -> None:
        """E5: after the arm read, the marker says whether this gateway is armed or about to be.

        `arming` starts as None, so after a restart no branch of `_read_arm` that leaves the gateway unarmed (no
        arming at the source, the source unreachable, a record that is invalid or refused) takes away a marker
        the last process left behind: this does. It stays on in two cases that are not `armed()`:

          * a restore is only late (`_restore_waits`): the journal's arming still stands, and at this poll the
            source or the account could not be read, or the first reconcile has not run. The session is about to
            be restored.
          * a trade is open: the gateway is managing a position, armed or not.

        An armed gateway whose marker is missing writes it again. `_marker` itself leaves the file alone in a
        process that does not hold the lease or does not write the journal, and never removes it with a trade open."""
        if self.armed():
            if not (self.data_dir / "armed").exists():
                self._marker(True)
        elif not self._restore_waits():
            self._marker(False)

    def _restore_waits(self) -> bool:
        """The arming accepted before the restart still stands and its restore is only late. It stands while it has
        not expired, was not disarmed (journal or file) and the arm source has not, since this start, answered
        without it. Its restore is late when, at this poll, the source could not be read, or served it and the pre-arm
        checks refused it, whatever the code: no reconciled view yet (the first poll after every start), an account,
        a calendar or a journal that could not be read just then. An invalid record is never the journal's arming.
        A deploy must not slip through such a poll, so the marker stays."""
        raw = self._journal_arm
        if self.arming is not None or raw is None or self._journal_arm_gone or auto_arm.raw_is_auto(raw):
            return False  # (an automatic arming is never restored, so its restore is never "late")
        if self._journal_disarms or self._saved_disarms(raw) or self._disarms_damaged():
            return False
        try:
            if ArmingRecord.from_dict(json.loads(raw)).expires_at <= self.now():
                return False
        except (ArmingError, ValueError):
            return False
        if not self.arm_source_ok:
            return True
        # the source serves it (`_journal_arm_gone`) and the pre-arm checks refuse it for now, whatever the code
        return bool(self.arm_refused)

    def common_arm_codes(self, account: Account, *, calendar_covered: bool) -> list[str]:
        """W6: the one list of refusals that an arming (`pre_arm_codes`) and the 09:20 arm-window check
        (`jobs.readiness_codes`) both apply, from facts either process can read: the broker account (this gateway's
        account_ref in the owner's policy, tradable, the F5 facts), the journal's chain, an end-of-day reconcile
        block, the contract hashes, the calendar's coverage of today (each process says how it read the calendar)
        and the loss latches. Reads only; never sends, never raises.

        Only at arming (the serving process's own state): the arming record's checks (`arming_violations`),
        ACCOUNT_UNREADABLE, JOURNAL_FAILURE, LEASE_NOT_HELD (the arming takes the lease) and RECONCILE_UNCLEAN.
        Only at 09:20: BROKER_UNREADABLE, NO_SESSION_TODAY and GATEWAY_NOT_RUNNING, and serve's RECONCILE_UNCLEAN and
        CALENDAR_NOT_COVERED as its own health document reports them (`jobs.serve_codes`).

        PAGER_UNVERIFIED (A9, decision 3): `<data>/pager-check.json` holds no passing 09:05 check for today with both
        Pushover and Telegram accepted. It refuses an arming only: it is not in `entries_off`, never a fit word, and
        no exit, stop or flatten reads it. At arming it is also refused when this process's own pager lacks a
        channel (R1)."""
        codes = list(self.policy.violations(self.account_ref, account.account_number))
        if not account.tradable:
            codes.append("ACCOUNT_NOT_TRADABLE")
        codes += guard.account_fact_codes(account, self.lim)  # F5
        try:
            chain = ledger.verify_chain(self.j.path)
        except Exception:  # noqa: BLE001 — a chain that cannot be checked is not a good chain
            chain = ["unreadable"]
        if chain == ["missing"]:
            codes.append("JOURNAL_MISSING")  # E12: created only by `init`, never by arming
        elif chain:
            codes.append("JOURNAL_CHAIN_BROKEN")
        if eod.blocked(self.data_dir):
            codes.append("RECONCILE_BLOCK")
        if not self.contracts_ok():
            codes.append("CONTRACT_MISMATCH")
        if not calendar_covered:  # E17
            codes.append("CALENDAR_NOT_COVERED")
        try:
            if self.latches.active(self.ny_date()):
                codes.append("LATCHED")
        except (OSError, ValueError):
            codes.append("LATCHED")
        if self._pager_unverified():
            codes.append("PAGER_UNVERIFIED")
        return codes

    def _pager_unverified(self) -> bool:
        """A9, decision 3: no passing pager check today with both channels accepted (`pager_check_passed`)."""
        try:
            return pager_check_passed(self.data_dir, self.ny_date(), self.now()) is None
        except Exception:  # noqa: BLE001 — a check that cannot be read is not a check that passed
            return True

    def pre_arm_codes(self, rec: ArmingRecord, account: Account | None) -> list[str]:
        if account is None:
            return ["ACCOUNT_UNREADABLE"]
        own: list[str] = []  # the serving process's own state (see `common_arm_codes`)
        if not self.j.healthy:
            own.append("JOURNAL_FAILURE")
        if not self.lease.acquire():
            own.append("LEASE_NOT_HELD")
        if self.database_lost.owed:  # DB-5: tripped, and not on disk yet
            own.append("LATCHED")
        if not self.reconcile_clean:
            own.append("RECONCILE_UNCLEAN")
        if any(c not in self.pager_channels for c in PAGER_CHANNELS):  # R1: this process's own pager lacks one
            own.append("PAGER_UNVERIFIED")
        if not self.b.account_verified:  # QD-DEC-0005: this process has not yet verified the account
            own.append("ACCOUNT_UNVERIFIED")
        if not self._calendar_fresh():
            own.append("CALENDAR_STALE")
        latched = ["LATCHED"] if self.standing.holds() else []  # its file was removed: this poll puts it back
        common = self.common_arm_codes(account, calendar_covered=self._calendar_ok())
        late = [c for c in common if c in ARM_CODES_LAST]  # the order the refusals were always listed in
        codes = arming_violations(rec, self.now(), account.account_number, self.env, self.policy)
        return list(dict.fromkeys([*codes, *(c for c in common if c not in late), *own, *late, *latched]))

    def _starting_codes(self, account: Account | None) -> list[str]:
        """The pre-arm codes that this process's own start explains, as they stand now, and that of an account this
        poll could not read. How long the lease and the account may be waited for is the chain's rule."""
        out = [] if self.reconcile_clean or self._reconciled else ["RECONCILE_UNCLEAN"]
        if account is None:
            out.append("ACCOUNT_UNREADABLE")
        return out if self.lease.acquire() else [*out, "LEASE_NOT_HELD"]

    def _size_floor(self, rec: ArmingRecord) -> None:
        """P-BUD: the protective calls routine lookups never take are sized from the positions this arming allows
        (broker/budget.py). It is never made smaller while trades are open: they may come from a larger arming."""
        budget = getattr(self.b, "budget", None)
        if budget is None:
            return
        want = protective_floor(rec.max_positions)
        budget.set_floor(max(want, budget.floor) if self.oms.active() else want)

    def _served(self, doc: Mapping[str, Any] | None) -> None:
        """A disarm not told yet is not told over another arming than the one it ended (`disarm_report`)."""
        self.disarm_told.served(None if doc is None else canonical_json(dict(doc)), self._journal_arm)
        self._arm_read = True

    def _heard(self, asked: dt.datetime, *, served: bool | None) -> None:
        """What this poll read of the arming, against the automatic one in force, before that one is let go and before a
        new one is taken. An arming this service disarmed itself is none: that end is no act of the owner's."""
        self.auto.heard(self.arming if self.armed() else None, asked, served=served)

    def _read_arm(self, account: Account | None) -> None:
        asked = self.now()
        early, self._early, self._unread = self._early, {}, False
        try:
            doc = self.arm_source()
        except Exception:  # noqa: BLE001 — an arming source that cannot be read arms nothing: entries off
            self.arm_source_ok = False
            self._heard(asked, served=None)
            self._page_once("ARM_SOURCE_UNREACHABLE")
            return
        self.arm_source_ok = True
        self._served(doc)
        self._heard(asked, served=doc is not None and canonical_json(dict(doc)) == self.arm_seen)
        if doc is None:
            self._journal_arm_gone = True
            if self.arming is not None:  # the owner disarmed through the api (or the window ended there)
                self._drop_kept()  # G-2: no kept answer says armed once the withdrawal is read
                self.arming = None
                self._marker(False)
            return
        raw = canonical_json(dict(doc))
        self._journal_arm_gone = raw != self._journal_arm
        if raw == self.arm_seen:
            return  # already accepted; a refused record is checked again on every poll until it passes or changes
        try:
            rec = ArmingRecord.from_dict(doc)
        except ArmingError:
            self.arm_refused = ["ARM_INVALID"]
            self._page_once("ARM_REFUSED")
            return
        held = self.arming is not None
        if self.arming is not None:
            if rec.issued_at <= self.arming.issued_at:
                return
            # the api serves a newer one: the older is over, whether or not the new one passes. He made it with the
            # figures he wants now, and the api holds one arming. What is open stays managed, as at every end of one;
            # `_mirror_marker` takes the armed marker off after this read
            self._drop_kept()  # G-2: no kept answer says armed once the newer one is read
            self.arming = None
        self._hold_over(raw, early)
        issued = rec.issued_at.astimezone(et(dt.date(2000, 1, 1), "00:00").tzinfo).date()
        auto = auto_arm.is_auto(rec)  # judged once by the chain, never restored: it comes before the restore
        judged = None
        if auto:
            judged = self.auto.judge(
                raw, rec, self.env, lambda: self.pre_arm_codes(rec, account), armed=held,
                starting=lambda: self._starting_codes(account),
            )  # fmt: skip
            if judged is None:
                return
        if raw == self._journal_arm and not auto:
            # accepted before a restart: restored with its disarms (journal and file, E18), and only when the
            # pre-arm checks still pass (E18/G12): a restart never re-arms a session
            codes = self.pre_arm_codes(rec, account)
            if codes:
                # a poll reads the arming before it reconciles: until the first reconcile since the start has
                # run, a restore with nothing else against it waits unpaged. Still refused after it, it is paged.
                waits = codes == ["RECONCILE_UNCLEAN"] and not self._reconciled
                # and so does one that waits for the first heartbeat of an engine with a trade open
                waits |= self.standing.starting([c for c in codes if c != "RECONCILE_UNCLEAN" or self._reconciled])
                if (codes != self.arm_refused or self._arm_unpaged) and not waits:
                    self.page("ARM_REFUSED")
                self.arm_refused, self._refused_of, self._arm_unpaged = codes, issued, waits
                return
            if not self._flows_known():  # FF-2: its loss limits could not be judged: restored once they can be
                self.arm_refused, self._refused_of, self._arm_unpaged = ["CASH_FLOWS_UNREADABLE"], issued, False
                return
            self._drop_kept()  # G-2: an answer kept before the arming was restored is not this arming's
            self.arm_seen, self.arming, self.arm_refused = raw, rec, []
            self._size_floor(rec)
            self.disarmed = {**self._journal_disarms, **self._saved_disarms(raw)}
            self.latch_fault = str(DisarmReason.LATCH) in self.disarmed and self._saved_latch_fault(raw)
            if self._disarms_damaged():  # FV-2: it may have held a disarm that the journal could not take
                self.disarm(DisarmReason.JOURNAL_FAILURE)
                self._persist_disarms()  # also when the journal had that disarm already: whole from here on
            self._marker(self.armed())
            return
        codes = judged if judged is not None else self.pre_arm_codes(rec, account)
        if codes:
            # unpaged for now, and paged if it is still refused after; an automatic arming is judged once, so its refusal
            # would never come to its page later: it is paged now
            quiet = not auto and self.standing.starting(codes)
            if ((codes, issued) != (self.arm_refused, self._refused_of) or self._arm_unpaged) and not quiet:
                self.page("ARM_REFUSED")  # asked again at every poll: once, and again for another night's arming
            self.arm_refused, self._refused_of, self._arm_unpaged = codes, issued, quiet
            self.auto.settle(codes)
            return
        try:
            self.j.append(dict(doc))
        except JournalError:
            self.arm_refused = ["JOURNAL_FAILURE"]
            self.auto.settle(self.arm_refused)
            return
        self._drop_kept()  # G-2: an answer kept before this arming was taken is not this arming's
        over = self._saved_disarms(raw)  # the faults of the poll that first read it (`_hold_over`), else none
        self.arm_seen, self.arming, self.arm_refused, self.disarmed = raw, rec, [], over
        self.latch_fault = False
        self._size_floor(rec)
        self._read_flows()
        self._journal_arm, self._journal_disarms, self._journal_arm_gone = raw, {}, False
        if over:  # after its own row in the journal, where a restart looks for them
            for code in sorted(over):
                self._disarm_row(code)
        damaged = self._disarms_damaged()  # of an earlier arming: told, and not to disarm this one at a later start
        if damaged:
            self._page_once("DISARM_FILE_UNREADABLE")
        if over or damaged:
            self._persist_disarms()
        self._marker(self.armed())
        self.auto.settle([])

    # ---- time and calendar ---------------------------------------------------------------------------------------
    def ny_now(self) -> dt.datetime:
        return self.now().astimezone(et(dt.date(2000, 1, 1), "00:00").tzinfo)

    def ny_date(self) -> dt.date:
        return self.ny_now().date()

    @staticmethod
    def _ny_day(ts: str) -> dt.date | None:
        """The New York day of a trade note's time; None when it cannot be read or has no offset."""
        try:
            at = dt.datetime.fromisoformat(ts)
        except (TypeError, ValueError):
            return None
        return at.astimezone(ET).date() if at.tzinfo is not None else None

    def _held_session(self) -> Any:
        """Today's session in the calendar held now, or None."""
        if self.calendar is None:
            return None
        try:
            return self.calendar.session_for(self.ny_date())
        except FailClosedError:
            return None

    def _session(self) -> Any:
        """Today's session. A calendar fetched later in the day never makes it less strict (P-CAL 14): a session
        an earlier calendar gave for today stays one for the day, and of two closes the earlier stands."""
        s, kept = self._held_session(), self._kept_session()
        if s is None or kept is None:
            return s if kept is None else kept
        return s if s.close <= kept.close else dataclasses.replace(s, close=kept.close)

    def _kept_session(self) -> Any:
        kept = self._session_kept
        return kept[1] if kept is not None and kept[0] == self.ny_date() else None

    def _session_withdrawn(self) -> bool:
        """A calendar held earlier today gave a session for today and the one held now gives none: the two do not
        agree about today, so no entry is allowed on either (the close first known still times the flatten)."""
        return self._kept_session() is not None and self._held_session() is None

    def _covers_today(self) -> bool:
        if self.calendar is None:
            return False
        try:
            self.calendar.session_for(self.ny_date())
        except FailClosedError:
            return False
        return True

    def _note_clock(self, c: BrokerClock) -> None:
        """Keep what a broker clock reading says about today: that there is a session (the market is open, or its
        next open or next close falls on today) and, when it says so, today's close. It is kept for the rest of the
        New York day: after the close the clock looks the same as on a holiday, and that must not take back what it
        showed while the session ran. Of two closes shown on one day the earlier is kept."""
        today = self.ny_date()
        if c.timestamp.astimezone(ET).date() != today:
            return
        self._note_shut(today, c)
        close = c.next_close if c.next_close.astimezone(ET).date() == today and c.next_close > c.timestamp else None
        if not (c.is_open or close is not None or c.next_open.astimezone(ET).date() == today):
            return
        prev, own = self._clock_today(), close
        if prev is not None and prev[1] is not None:
            close = prev[1] if close is None else min(close, prev[1])
        self._clock_seen = (today, close)
        if c.is_open and own is not None:  # P-N2: only an open market's own close is ever acted on alone
            was = self._clock_close()
            self._clock_open = (today, own if was is None else min(own, was), c.next_open.astimezone(ET).date())

    def _clock_close(self) -> dt.datetime | None:
        """P-N2: today's close as the broker itself reported it, for the protective rules while no calendar has a
        session today. It is the close of a reading taken today that said the market was open and closes later
        today, kept from that reading on (the earlier one, of two) until the New York day changes: a clock that
        can no longer be read, or a view that has gone stale, does not take it back. Nothing is built from it: no
        session, no open, no calendar, and no entry is ever allowed by it (`_session` stays None, so the guard goes
        on refusing)."""
        kept = self._clock_open
        return kept[1] if kept is not None and kept[0] == self.ny_date() else None

    def _clock_next_open(self) -> dt.date | None:
        """P-N2: the date of the next open, as the reading that gave `_clock_close` had it (the latest such)."""
        kept = self._clock_open
        return kept[2] if kept is not None and kept[0] == self.ny_date() else None

    def _note_shut(self, today: dt.date, c: BrokerClock) -> None:
        """Keep the first reading that found the market shut, and whether a later one confirmed it. One reading is
        not enough to sell on (a wrong or lagging answer would sell the book): it is confirmed by a later reading
        that also finds the market shut, at least SHUT_CONFIRM_S later by the broker's stamps and by this host's
        monotonic clock alike (a jump of either alone confirms nothing, and a wall clock that is set back or forward
        neither delays nor hastens it), with no open reading between. An open reading
        ends it whatever its stamp, an older one included: that errs toward no cap. It also opens again a
        do-not-exercise sweep that was marked done off a close only those readings gave, with its whole retry
        window."""
        if c.is_open:
            self._clock_shut = None
            if self._dne_capped == today:
                self._dne_done = self._dne_capped = self._dne_first = None
            return
        prev = self._clock_shut
        if prev is None or prev[0] != today:
            self._clock_shut = (today, c.timestamp, self.monotonic(), False)
        elif min((c.timestamp - prev[1]).total_seconds(), self.monotonic() - prev[2]) >= SHUT_CONFIRM_S:
            self._clock_shut = (today, prev[1], prev[2], True)

    def _shut_in_session(self, *, confirmed: bool = False) -> dt.datetime | None:
        """P-CAL 13: the time of the first broker clock reading that found the market shut (since the last that
        found it open), when it was stamped today and falls inside the session the calendar gives for today (a
        half day the calendar does not have, met after its close: the clock no longer shows today's close then, so
        nothing else tells). One such reading refuses entries; with `confirmed`, only a reading a later one has
        confirmed counts, and only that moves the close. Judged against the session held now, each time it is
        asked: a calendar fetched later that has the real close ends it."""
        shut, s = self._clock_shut, self._session()
        if shut is None or shut[0] != self.ny_date() or s is None or (confirmed and not shut[3]):
            return None
        return shut[1] if s.open <= shut[1] < s.close else None

    def _clock_fresh(self) -> bool:
        """P-CAL 12: the broker clock was read, no read has failed since the last good reading, and that reading is
        no older than CLOCK_STALE_S on this host's monotonic clock (a wall clock that is set back or forward changes
        nothing here). A good reading is one that proves the skew is inside the bound, its own round trip counted
        (`_skew_within`, FF-4): an answer too late to prove it is no failed read, and no good one. Entries need it
        (BROKER_CLOCK_STALE); exits and flattens do not."""
        return not self._clock_failed and self._within(self._clock_good_at, CLOCK_STALE_S)

    def _within(self, at: float | None, limit: float) -> bool:
        """True when `at`, a time taken on this host's monotonic clock, is no more than `limit` seconds ago. No time
        is not within it, and nor is one that reads as later than now: an age that cannot be told is not a young
        one."""
        return at is not None and 0 <= self.monotonic() - at <= limit

    def _clock_today(self) -> tuple[dt.date, dt.datetime | None] | None:
        """(today, today's close or None) once the broker clock has shown a session today; else None."""
        seen = self._clock_seen
        return seen if seen is not None and seen[0] == self.ny_date() else None

    def close_at(self) -> dt.datetime | None:
        """`_close_at` for a job."""
        return self._close_at()

    def read_clock(self) -> bool:
        """One read of the broker clock, for a job (the poll reads it in `_view`). A failed read changes nothing
        and answers False. Under the gateway lock, as every other writer of what the clock showed."""
        with self.lock:
            try:
                self._note_clock(self.b.clock())
            except (TransportError, budget.BudgetExhausted):
                return False
            return True

    def _no_session_contradicted(self) -> bool:
        """The held calendar has no session today and the broker clock has shown one: the calendar's days cannot be
        trusted for today (which contracts expire, whether there is a close at all)."""
        return self._covers_today() and self._session() is None and self._clock_today() is not None

    def _clock_contradicts(self) -> bool:
        """P-CAL 1: the broker clock, read today, has shown a session the held calendar does not have, or a close
        for today other than the calendar's. The clock is evidence against a calendar only: it never makes a
        session or an open, no calendar is built from it, and no entry is ever allowed by it; with no clock read
        today nothing is contradicted. What the clock showed is kept for the day (`_note_clock`), so the
        contradiction lasts until the New York day ends or a fetched calendar agrees with it."""
        seen, s = self._clock_today(), self._session()
        if not self._covers_today():
            return False
        if self._shut_in_session() is not None:
            return True  # the broker says the market is shut inside the session the calendar gives for today
        if seen is None:
            return False
        return s is None or (seen[1] is not None and seen[1] != s.close)

    def _calendar_ok(self) -> bool:
        """A calendar is held, it covers today, the broker clock does not contradict what it says about today, and
        it has not dropped a session an earlier calendar gave for today."""
        return self._covers_today() and not self._clock_contradicts() and not self._session_withdrawn()

    def _calendar_fresh(self) -> bool:
        """A calendar is held and was fetched on today's New York day. Not fresh: none was ever fetched (a start whose
        fetches have all failed), or today's daily fetch (P-CAL 4) failed and yesterday's is kept. Read only at arming
        (CALENDAR_STALE, `pre_arm_codes`) and by the 09:20 check through serve's health (`calendar_fresh`): a session
        already armed, entries, exits, protection and the fit-to-manage ping go on with the kept calendar."""
        return self.calendar is not None and self._calendar_day == self.ny_date()

    def _days_ok(self) -> bool:
        """The held calendar can say which days are sessions: it covers today and the clock has not shown a session
        it lacks. (A close that differs is a contradiction too, but leaves the days as they are.)"""
        return self._covers_today() and not self._no_session_contradicted()

    def _refresh_calendar(self) -> bool:
        """N: fetch a calendar when none is held or the held one does not cover today. A failed fetch never replaces
        a held calendar with nothing: the last good one stays, and the answer is False (the poll pages
        CALENDAR_REFETCH_FAILED until a fetch succeeds). A kept calendar answers only for the dates it covers: for
        today it is as good as no calendar (`_calendar_ok` is False, `_session` is None, `_is_expiry` is True), so
        yesterday's calendar never stands in for a day it does not hold. With none ever fetched there is nothing to
        keep and nothing is invented. A fetch that left today uncovered is not tried again on the next poll but
        after CALENDAR_RETRY_KEPT_S (CALENDAR_RETRY_NONE_S with none held); in between the answer stays the same.

        P-CAL 4: a calendar that covers today is fetched again once each New York day (the first poll of the day,
        which is before the open, and the first poll after a start), so a change the exchange announced after the
        last fetch is learned. A failed daily fetch keeps the held calendar, which goes on answering for today, and
        is paged and tried again the same way."""
        today = self.ny_date()
        if self._calendar_ok() and self._calendar_day == today:
            self._calendar_tried, self._calendar_failed = None, False
            return True
        wait = CALENDAR_RETRY_NONE_S if self.calendar is None else CALENDAR_RETRY_KEPT_S
        if self._calendar_tried is not None and self.monotonic() - self._calendar_tried < wait:
            return not self._calendar_failed
        fresh = self.market.calendar()
        if fresh is not None and self._covers_today() and not _covers(fresh, today):
            fresh = None  # P-CAL 14: a calendar that covers today is never replaced by one that does not
        if fresh is not None and (kept := self._session()) is not None:
            self._session_kept = (today, kept)  # what was known of today before this fetch stays known (P-CAL 14)
        if fresh is not None:
            self.calendar, self._calendar_day = fresh, today
        self._calendar_tried = None if fresh is not None and self._calendar_ok() else self.monotonic()
        self._calendar_failed = fresh is None and self.calendar is not None
        return not self._calendar_failed

    def _calendar_step(self) -> None:
        if not self._refresh_calendar():
            self._condition("CALENDAR_REFETCH_FAILED")

    def _calendar_conditions(self) -> None:
        """Paged once a day while they hold (no symbol, price or account). CALENDAR_CONTRADICTS_CLOCK: see
        `_clock_contradicts`; entries are refused (CALENDAR_NOT_COVERED) and the calendar is fetched again each
        minute. CALENDAR_MISSING_TRADE_OPEN (P-CAL 2): a trade is open and there is no calendar that answers for
        today (none held, one that does not cover today, or one the clock contradicts), so today's session end is
        not known to the gateway."""
        if self._clock_failed:  # here, not in `_view`: it holds on a poll whose account read failed too
            self._condition("BROKER_CLOCK_UNREADABLE")  # paged once a day while it lasts; resolved by a good read
        if self.calendar is None:
            self._condition("CALENDAR_UNAVAILABLE")  # none held since the start: no fetch has succeeded yet
        if self._clock_contradicts():
            self._condition("CALENDAR_CONTRADICTS_CLOCK")
        if not self._calendar_ok() and self.oms.active():
            self._condition("CALENDAR_MISSING_TRADE_OPEN")

    def _expires_today(self, contract: str) -> bool:
        """For the expiry-day rules and the do-not-exercise sweep (P-CAL 3): True when today is the contract's last
        trading day, and whenever that cannot be told (the stricter rule). An expiry after the held calendar's last day is not today when the calendar holds a
        session after today (the last trading day is that session or a later one); when it holds none, or the
        expiry cannot be read, or the calendar does not answer for today, the answer is True."""
        cal, today = self.calendar, self.ny_date()
        if cal is None or not self._days_ok():
            return True
        try:
            expiry = occ_expiry(contract)
            if expiry > cal.end:
                later = (today + dt.timedelta(days=n) for n in range(1, (cal.end - today).days + 1))
                return not any(cal.session_for(d) is not None for d in later)
            return is_expiry_day(expiry, today, cal)
        except FailClosedError:
            return True

    # ---- the broker view -----------------------------------------------------------------------------------------
    def _view(self) -> Account | None:
        """One account, one open-orders and one positions read (orders first, so a fill landing in between shows as
        a position the next read confirms, never as an excess sell, E4), and the broker clock every 30 s (E3)."""
        try:
            account = self._timed("account", self.b.account)
            open_orders = self._timed("open_orders", self.b.open_orders)
            self.trade_watch.orders(open_orders)  # QP: known though the next read fails. A page only; it never raises
            rows = self._timed("positions", self.b.positions)
            positions = self._by_symbol(rows)
        except BrokerError as e:  # unreachable, or refused (a 401/403 key): no view, the poll goes on (QD-DEC-0005)
            if e.args[:1] == ("RATE_BUDGET",):
                self._closing_view()
            elif self.b.account_verified:  # FV-1: the stop, an exit and a kill wait for no read they do not need
                self._closing_view(quick=False)
            return None
        positions_at = self.now()  # T3x: the positions read has just come back; the clock read below may take long
        clock = None
        if self._clock_at is None or not 0 <= self.monotonic() - self._clock_at < CLOCK_EVERY_S:
            # the clock has a try of its own: a clock that cannot be read never throws away a good view of the
            # account, the orders and the positions, and is tried again after the same 30 s, not at every poll.
            # The 30 s run on this host's monotonic clock: a wall clock that is set back does not put the read off
            asked = self.now()  # this host's wall clock before the request leaves, and again once the answer is in
            self._clock_at = self.monotonic()
            try:
                clock = self.b.clock()
            except TransportError:
                self._clock_failed = True
            answered, took = self.now(), self.monotonic() - self._clock_at
            if clock is not None and _skew_within(clock.timestamp, asked, answered, took, self.skew.max_s):
                self._clock_failed, self._clock_good_at = False, self._clock_at + took
        self.open_orders, self.positions = open_orders, positions
        self._positions_at = positions_at  # with the positions it dates, and only for a view that came back whole
        self._view_whole = _read_whole(open_orders, rows)
        self.oms.s.snapshot(open_orders)
        if clock is not None:
            self._clock = clock
            self._note_clock(clock)
            try:
                # the wall clock here: it is what is being checked
                self.skew.observe(clock.timestamp, _host_time_at(clock.timestamp, asked, answered))
            except ClockError:
                self.disarm(DisarmReason.CLOCK_SKEW)
        self.last_view, self._view_at = self.now(), self.monotonic()
        self.last_account = account
        return account

    def _closing_view(self, quick: bool = True) -> None:
        """LO-4: no routine call is left for a view, or one of its reads failed (FV-1), and the last one is too old to
        act on. With a trade open its
        stop, an exit or a kill must not wait for the minute to pass: the open orders and the positions, and nothing
        else, are read as priority calls. At most once in SNAPSHOT_MAX_AGE_S, so four of the protective calls a minute.
        One that failed is tried again after CLOSING_RETRY_S while the budget has room for a close, this try and the
        next, or, with more trades open, a close of each and this try (LO-20); one that was not sent is no try (LO-13).
        Not so `quick` after a read that failed: a broker that answers nothing would cost most polls a second time-out.
        It is no view: the account is not read, no entry is taken on it, reconcile and the latches do not run on it,
        and `view_fresh`, the fitness and BROKER_VIEW_STALE say what they say without it."""
        calls = getattr(self.b, "budget", None)
        need = max(
            budget.CLOSE_CALLS + 2 * budget.CLOSING_CALLS,
            budget.CLOSE_CALLS * len(self.oms.active()) + budget.CLOSING_CALLS,
        )
        soon = quick and self._closing_failed and calls is not None and calls.room(need)
        asked = self._within(self._closing_asked, CLOSING_RETRY_S if soon else SNAPSHOT_MAX_AGE_S)
        if asked or self._may_close() or not self.oms.active():
            return
        before = self._closing_asked, self._closing_failed
        self._closing_asked, self._closing_failed = self.monotonic(), True
        try:
            open_orders, held = self._timed("closing_reads", self.b.closing_reads)
            positions = self._by_symbol(held)
        except BrokerError as e:
            if e.args[:1] in NOT_SENT:
                self._closing_asked, self._closing_failed = before
            return
        self._closing_failed = False
        self.open_orders, self.positions = open_orders, positions
        self._positions_at = self.now()
        self._view_whole = _read_whole(open_orders, held)
        self.trade_watch.orders(open_orders)  # QP: as in `_view`
        self.oms.s.snapshot(open_orders)
        self._closing_at = self.monotonic()

    def _by_symbol(self, rows: list[Position]) -> dict[str, Position]:
        """The positions answer, one row a symbol. FW-2: with a row that says nothing in it, and none that can be read
        for a trade that holds lots, that trade's own row was not read: a failed read, never "0 held". Beside a good
        row of ours a bad one changes nothing: it never stands in front of a close."""
        got = {p.symbol: p for p in rows}
        if getattr(rows, "malformed", 0):
            ours = (got.get(t.symbol) for t in self.oms.active() if t.held > 0)
            if any(p is None or p.broker_qty is None for p in ours):
                raise TransportError("BAD_POSITIONS")
        return got

    def _may_close(self) -> bool:
        """Whether the orders and positions held are recent enough for the stops, the exits and the kills."""
        return self._snapshot_usable() or self._within(self._closing_at, SNAPSHOT_MAX_AGE_S)

    def _timed[T](self, read: str, call: Callable[[], T]) -> T:
        """B1: one of the view's three broker reads, made exactly as before, with the time it took noted for
        `_log_hold`. The time is noted when the read raises too: the slowest read is most often one that timed out."""
        start = self.monotonic()
        try:
            return call()
        finally:
            self._view_reads.append((read, self.monotonic() - start))
            self.database_lost.took(self.monotonic() - start)
            self.database_lost.put_back()  # DB-3: a slow view never stands in front of a sell to be taken back

    def _account_gate(self) -> None:
        """QD-DEC-0005: until this process has read the broker's account and the owner's policy found it to be its
        one account, entries are off and the condition is paged (resolved at the first poll after it passes). Every
        send is refused meanwhile by the sender and the adapter; a refused account ends the process (`__main__`)."""
        if self.b.account_verified:
            self.entries_off.discard("ACCOUNT_UNVERIFIED")
            return
        self.entries_off.add("ACCOUNT_UNVERIFIED")
        self._condition("ACCOUNT_UNVERIFIED")

    def view_fresh(self) -> bool:
        return self._within(self._view_at, STALE_VIEW_S)

    # ---- stream --------------------------------------------------------------------------------------------------
    def on_trade_update(self, u: TradeUpdate) -> None:
        """The stream thread never waits on the gateway lock (a long exit holds it): an update is applied at once
        when the lock is free, else queued and applied at the start of the next poll."""
        if not self.lock.acquire(blocking=False):
            self._stream_q.append(u)
            return
        try:
            self._apply_update(u)
        finally:
            self.lock.release()

    def _apply_update(self, u: TradeUpdate) -> None:
        if True:
            ob = self.oms.s.ob
            cid = u.order.client_order_id if u.order.client_order_id in ob.legs else ob.by_broker_id.get(u.order.id)
            if cid is not None and ob.legs[cid].request.same_terms(u.order):
                ob.evidence(cid, u.order, "STREAM")
            self.oms.s.stream(u.order)

    def on_stream_state(self, up: bool) -> None:
        with self.lock:
            self.stream_healthy = up
            if up:
                self.oms.s.resolver.wake()  # events sent while disconnected are not replayed: re-read by id
                self.oms.s.resolver.sweep()

    # ---- the poll ------------------------------------------------------------------------------------------------
    def poll(self) -> None:
        """One poll (`_poll`), and before the lock is let go the state each engine may read is kept (B1). Only a
        poll that came to its end keeps it. One that raised stopped half-way: it keeps nothing, and it DROPS what
        was kept (G-2), because what the earlier whole poll kept may no longer be so (a stop that filled and was
        booked before the raise would still be shown resting). The reads then wait for the lock. That is all this
        promises: an engine's own read that has the lock after a poll that raised is built from the state as that
        poll left it, as it always was, and `engine_state` keeps that answer like any other."""
        with self.lock, self.lease.turn():  # DB-0: one limit for all this poll's waiting on the lease store
            start, self._view_reads = self.monotonic(), []
            self._untold, self._arm_read = True, False
            self._unread, self._early = True, {}
            try:
                try:
                    self.disarm_told.restore()
                    with self.oms.s.turns.one("poll"):
                        self._poll()
                finally:
                    # QP: pages only, after a poll that raised too; none of these raises. First what may ring, then
                    # all that is written: a disk that hangs holds back no page of this poll, and nothing it sends
                    self.own_flatten.check()  # it asks no file
                    self.trade_watch.check()
                    self.trade_watch.finish()
                    self.own_flatten.finish()
                self._keep_states()  # not after a raise: a kept answer never shows a poll half-way
            except BaseException:
                self._drop_kept()  # G-2: nor is an earlier answer given after a poll that raised
                raise
            finally:
                self._unread = False  # a poll that raised before its read: the next disarm is not of a poll
                if self._untold:  # the poll raised on its way: a disarm it made is told all the same
                    self._tell_disarm()
                self._log_hold(self.monotonic() - start)

    def _log_hold(self, held_s: float) -> None:
        """B1 (observability only): one line when a poll held the gateway lock for longer than LOCK_HOLD_LOG_S, the
        time for which an engine's read was answered from the kept state. It carries how long the lock was held and
        the slowest of the view's three broker reads with its own time (`read`: account, open_orders or positions;
        null when the poll did not get to them), both on this host's monotonic clock: a read that took most of the
        hold is its cause, one that took little is not. Numbers and the read's name only: no symbol, price or
        account."""
        if held_s <= LOCK_HOLD_LOG_S:
            return
        read, read_s = max(self._view_reads, key=lambda x: x[1], default=(None, None))
        self.log(
            "gateway_lock_held",
            held_s=round(held_s, 3),
            read=read,
            read_s=None if read_s is None else round(read_s, 3),
        )

    def _keep_states(self) -> None:
        """B1: build every engine's state answer and keep it for the reads that cannot have the lock in time
        (`engine_state`). Called with the lock held, by a poll that came to its end and never by one that raised,
        so no poll keeps an answer half-way through its own work (a stop taken off a trade before it rests again, a
        view read and not yet reconciled). An answer that cannot be built is not kept: that engine's read then waits
        for the lock, as it always did."""
        for e in self.engines:
            try:
                self._keep(e, self._engine_state(e))
            except Exception:  # noqa: BLE001 — never a reason for a poll to fail; the read itself will raise it
                self._kept.pop(e, None)

    def _keep(self, engine: str, doc: dict[str, Any]) -> None:
        """Keep this answer for the engine, with when it was built (monotonic) and the end of the arming it was
        built under (None with no arming). Lock held."""
        arm = self.arming
        self._kept[engine] = (self.monotonic(), doc, arm.expires_at if arm is not None else None)

    def _drop_kept(self) -> None:
        """G-2: every kept answer is dropped, so the next read that cannot have the lock in time waits for it, as
        before there was a kept state. Called, lock held, whenever the arming ends or changes (a disarm, which is
        also how a latch disarms; the owner's withdrawal; an arming taken or restored; an automatic arming let go
        unconfirmed) BEFORE the change is made,
        and when a poll raised. A read that had taken a kept answer before the drop does not give it
        (`_kept_answer` looks again last)."""
        self._kept.clear()

    def _drop_kept_on_kill(self) -> None:
        """G-2: a kill does not change `armed`; the answer carries it as `kill_state`. Before a poll applies the kill
        states (the cancels and sells of that step are broker calls and can be slow), each engine's kept answer that
        says another kill state than the one read now is dropped. Only a change drops: every poll reads the kill
        files. A kill written between two polls is not known here until the next poll reads it."""
        for e in list(self._kept):
            k = self.kill.reading(e, self.market_halt)
            doc = self._kept[e][1]
            if (doc["kill_state"], doc["kill_unreadable"]) != (
                int(k.state) if k.state is not None else 0,
                k.unreadable,
            ):
                del self._kept[e]

    def _poll(self) -> None:
        """The poll itself, as it was. Its own `with self.lock` is re-entrant: `poll` holds the lock already."""
        with self.lock:
            self.oms.deadline = self.now() + dt.timedelta(seconds=LOCK_BUDGET_S)
            while self._stream_q:
                self._apply_update(self._stream_q.popleft())
            self._new_day()
            lease_ok = self.lease.acquire()
            self.database_lost.renewed()
            # P-CAL: with no calendar held the fetch comes first (nothing below can be timed without one, and the
            # arming needs it); a held calendar's daily fetch and its retries wait until the protective work of
            # this poll is done, so a slow calendar answer never stands in front of a stop, a kill or a flatten
            late_fetch = self.calendar is not None
            if not late_fetch:
                self._calendar_step()
            self.market_halt = self.market.market_halt()
            self._entitlement()
            account = self._view()
            self.trade_watch.look(read=account is not None)  # QP: what it shows, before this poll changes anything
            self._account_gate()
            outage = getattr(self.b, "outage_s", None)
            if outage is not None and outage() > BROKER_OUTAGE_PAGE_S:
                self._condition("BROKER_UNREACHABLE")  # one page when an outage passes 60 s (stack-run D5)
            self._flows_unread = False
            self._read_arm(account)
            self._mirror_marker()  # E5
            if not self.contracts_ok():
                self.disarm(DisarmReason.CONTRACT_MISMATCH)
            self._find_lost()
            if account is not None:
                try:
                    self.oms.adopt_shown(self.open_orders)
                except Exception as e:  # noqa: BLE001 — an order that cannot be given back never stops the poll
                    self._page_once(getattr(e, "code", "TRADE_SYNC_FAILED"))
            self.oms.s.resolver.sweep()
            for t in list(self.oms.active()):
                try:
                    self.oms.settle_lost(t, account is not None, self.positions, self.open_orders)
                except Exception as e:  # noqa: BLE001 — one trade's failure (a full disk) never stops the poll
                    self._page_once(getattr(e, "code", "TRADE_SYNC_FAILED"))
                try:  # its own: a failure above never leaves a cancel unread (LO-17)
                    if account is None:
                        self.oms.follow_cancel(t)
                except Exception as e:  # noqa: BLE001 — one trade's failure (a full disk) never stops the poll
                    self._page_once(getattr(e, "code", "TRADE_SYNC_FAILED"))
            self._watch_conditions()
            self.own_flatten.begin()  # with a stale view too: a close that is due and cannot be sent counts
            self.trade_watch.may_sell(lease_ok and (account is not None or self._may_close()))  # QP: CANNOT_CLOSE
            # the protective paths run on this poll's view, or on the last one when it is under 30 s old (a 429 or a
            # timeout never skips a stop, a kill or the session-end flatten, E3); reconcile and latches need a fresh one
            if account is None and not self._snapshot_usable():
                self._condition("BROKER_VIEW_STALE")
            if self._may_close() or account is not None:
                self.standing.ahead()  # a stop being cancelled, or left for want of time, before the poll's time goes
            if account is not None or self._may_close():
                for t in list(self.oms.active()):
                    try:
                        self.oms.sync(t, self.positions, self.open_orders)
                    except Exception as e:  # noqa: BLE001 — one trade's failure (a lost lease) never stops the poll
                        self._page_once(getattr(e, "code", "TRADE_SYNC_FAILED"))
                self._drop_kept_on_kill()
                self.kill.apply(list(self.engines), self.positions, self.open_orders, self.market_halt)
                self._execution_stops(fresh=account is not None)
                self._session_rules()
                self._expiry_rules()
            try:
                self.oms.price_fills(self.ny_date().isoformat())
                if account is not None:
                    self.oms.entry_prices_shown(self.positions, self.ny_date().isoformat())
            except Exception as e:  # noqa: BLE001 — a price that cannot be booked never stops the poll
                self._page_once(getattr(e, "code", "TRADE_SYNC_FAILED"))
            try:
                self.oms.watch_gaps(self.open_orders)
                self.oms.end_left(account is not None, self.positions, self.open_orders)
            except Exception as e:  # noqa: BLE001 — what a closed trade left never stops the poll
                self._page_once(getattr(e, "code", "TRADE_SYNC_FAILED"))
            self.oms.stop_rate_limited &= {t.trade_id for t in self.oms.active()}
            if self.oms.stop_rate_limited:
                # one page while the last send of any open trade's stop was refused for the rate limit, whatever
                # the number of trades; resolved after CLEAR_POLLS polls in which none is (the stop was sent, or
                # rests); a later episode is paged again, at once or (soon after) when it has lasted (DAMPED). A
                # poll that could send nothing (no view, a failed read) ends nothing.
                self._condition("BROKER_RATE_LIMITED")
            self.database_lost.poll()
            if not lease_ok and (self.arming is not None or self.oms.active()):
                # a condition: paged once while the lease cannot be renewed, resolved after CLEAR_POLLS renewals
                # in a row, and paged again by a later loss, at once or (soon after) when it has lasted (DAMPED).
                # With trades open too, armed or not: past the lease's life nothing can be reduced
                self._condition("LEASE_LOST")
            elif not lease_ok and "LEASE_LOST" in self._episode:
                # still not renewed, with no arming and nothing open: it did not clear, it stopped mattering
                self._end_episode("LEASE_LOST", lapsed=True)
            self._dne_rules()  # F3: its own read, so a stale view never skips the do-not-exercise sweep
            if account is not None or self._may_close():
                # after every rule above that closes a position by itself, and before `_latches` disarms on what trips
                self.standing.poll(fresh=account is not None)
            else:
                self.standing.unjudged()
            if lease_ok:  # W1: after the protective work (a failed append disarms, as any journal failure does)
                self._journal_lease()
            if late_fetch:
                self._calendar_step()
            self._calendar_conditions()
            # every poll, after the protective work, so entries_off and health show a lost page now; never an exit
            self._pages_ok()
            if account is not None:
                self._reconcile()
                self._latches(account)
            self._resolve_cleared()
            if self.arming is not None and self.now() >= self.arming.expires_at:
                self.arming = None
                self._marker(False)
            # automatic arming, after the protective work of this poll (its api calls never stand in front of a
            # stop, a kill or a flatten): stops seen from outside the gateway, and the confirmation's deadline
            self._untold = False
            told = self._tell_disarm()  # a disarm is told first; with it, or one that this step asks for, no other call
            act = self.auto.step(self.arming, quiet=told)
            if act == auto_arm.DROP:  # no confirmation in time: let go, with no disarm, no row and no report
                self._drop_kept()  # G-2: before the arming ends, as at every other end of one
                self.arming = None
                self._marker(False)
            elif act == auto_arm.KILL:  # the owner's kill under the automatic arming
                self.disarm(DisarmReason.OWNER)
            elif act == auto_arm.KILL_UNREADABLE:  # nobody's act: a fault without a name of its own
                self.disarm(DisarmReason.CONTRACT_MISMATCH)
            if act in auto_arm.KILLS and not told:
                self._tell_disarm()
            if not self.j.healthy:
                self.j.try_recover()

    def _find_lost(self) -> None:
        """FF-1: before the first exit, flatten or stop of this process, the orders an earlier one could write down
        nowhere are given back to their trades from the broker's own list (`OMS.find_lost`). While that list cannot be
        read this is a condition: paged once, asked again at every poll, resolved when it has been read. Without the
        lease nothing is read and nothing is wrong with the list: every send is refused by the lease itself."""
        with contextlib.suppress(LeaseError):
            if not self.oms.find_lost():
                self._condition("ORDER_LIST_UNREADABLE")

    def _watch_conditions(self) -> None:
        """Pages for states the gateway works through on its own but the owner should hear of (no symbol, price or
        account in any of them). ORDER_OUTCOME_UNKNOWN: an order was sent and, after this poll's look for it, it is
        still not known whether the broker has it (a lost answer, a 429 on the send, a stop between the journal
        write and the send); entries of that engine wait meanwhile. TRADE_STREAM_DOWN: the trade stream has not been
        up for STREAM_DOWN_PAGE_S on the monotonic clock, counted from the first poll that found it so; the gateway
        polls faster meanwhile. Both are conditions: paged once while they last, resolved when they end.
        RESTARTED_WITH_OPEN_TRADES: this process started with trades open or an entry in flight; paged once, at
        its first poll.

        F4: a trade file the disk would not take is written again here, every poll (`OMS.save_again`). The manager
        pages it itself (TRADE_FILE_UNWRITABLE), at the save that failed."""
        self.oms.save_again()
        if self.oms.s.ob.unresolved():
            self._condition("ORDER_OUTCOME_UNKNOWN")
        if self.stream_healthy:
            self._stream_down_since = None
        elif self._stream_down_since is None:
            self._stream_down_since = self.monotonic()
        elif not 0 <= self.monotonic() - self._stream_down_since < STREAM_DOWN_PAGE_S:
            self._condition("TRADE_STREAM_DOWN")
        if self._started_open:
            self._started_open = False
            self._page_once("RESTARTED_WITH_OPEN_TRADES")

    def _reconcile(self) -> None:
        """Reconcile this poll's view, and let a position finding block only when the previous poll saw it too: one
        position read lagging a fill is not a mismatch (production's two-read rule). Excess sells are cancelled
        only when the previous poll saw them too (E4). Order findings block at once.

        R1: "saw it too" is the same finding on the same symbol, as it is for excess sells. A finding on symbol A at
        one view and on symbol B at the next is two first sightings, not one mismatch seen twice. The views are
        consecutive ones: what the last view held replaces what was kept, it is never added to it, so A, then B,
        then A confirms nothing. A poll with no view runs no reconcile and keeps what the last view held, as before.
        Nothing is loosened for one sighting: it is still listed (`<CODE>_UNCONFIRMED`) and the view is still not
        clean, so entries are refused at once.

        R1, the bound: a finding that moves from symbol to symbol, or comes and goes, is never the same symbol at
        two views in a row. At the R1_VIEWS_IN_A_ROW-th view that holds a position finding (any symbol, confirmed or
        not), every finding of that view is confirmed, exactly as above: the same codes, page and disarm; and so at
        every finding view after it. G-1: a view with no position finding does not start the count again (A, B,
        clean, repeated, would then never be confirmed, and an entry at the clean view would be taken); the count
        starts again only after R1_VIEWS_IN_A_ROW views in a row with none. A poll with no view does not come here,
        so it neither counts nor resets."""
        self._deliveries()
        self._reconciled = True
        rep = reconcile(
            self.oms,
            self.positions,
            self.open_orders,
            confirmed_excess=self._excess_prev,
            deliveries=deliveries.by_symbol(deliveries.load(self.data_dir)),
        )
        self._excess_prev = rep.excess
        found = {c for c in rep.codes if c in POSITION_FINDINGS}
        # a code is confirmed when at least one symbol showed it at the previous view too; a second symbol that
        # shows it for the first time never hides the first
        confirmed = {c for c, _ in rep.position_findings & self._position_findings}
        self._position_findings = set(rep.position_findings)
        if found:
            self._finding_views, self._clean_views = self._finding_views + 1, 0
        else:
            self._clean_views += 1
            if self._clean_views >= R1_VIEWS_IN_A_ROW:
                self._finding_views = 0  # G-1: only this many clean views in a row start the count again
        if self._finding_views >= R1_VIEWS_IN_A_ROW:
            confirmed = found  # too many finding views to be a read that lags: confirmed whatever the symbols
        codes = [c for c in rep.codes if c not in POSITION_FINDINGS or c in confirmed]
        pending = sorted(found - confirmed)
        self.reconcile_codes = codes + [f"{c}_UNCONFIRMED"[:32] for c in pending]
        self.reconcile_clean = not any(c in BLOCKING for c in codes) and not pending
        self._reconciled_view = self.last_view  # after the two above (`reconcile_state`)
        for c in codes:
            self._condition(c)
        if any(c in BLOCKING for c in codes) and self.arming is not None:
            self.disarm(DisarmReason.RECONCILE_MISMATCH)

    def _deliveries(self) -> None:
        """Deliveries (re-review B a): protect a long one with a plain stop; close it on the owner's control. One
        that its own trade has sold is closed, whatever this poll's positions still show: they were read before the
        sale, or lag it, and a trade opened from them rests a stop for lots that are gone, a short sale at a broker
        that lends the stock. Lots that do remain are UNKNOWN_POSITION, paged and disarmed."""
        known = deliveries.load(self.data_dir)
        if not known:
            return
        s = self._session()
        changed = deliveries.prune(known, self.ny_date())
        ended = [t for t in self.oms.trades.values() if t.engine == "execution" and not t.active]
        sold = {did for t in ended for n in t.notes if n[1] == "DELIVERY" for did in n[2:]}  # an id is never used again
        # closed today, in New York; an unreadable time counts as today: a stop for the recorded shares, the rest paged
        days = (None, self.ny_date())
        today = {t.symbol for t in ended for n in t.notes if n[1] == "CLOSED" and self._ny_day(n[0]) in days}
        for did, d in list(known.items()):
            if d.get("closed"):
                continue
            sym = str(d["symbol"])
            if did in sold:
                deliveries.mark_closed(known, did)
                changed = True
                continue
            pos = self.positions.get(sym)
            if pos is None or pos.qty == 0:
                deliveries.mark_closed(known, did)  # kept (closed): its id is never reused, the console shows it
                changed = True
                continue
            if pos.qty < 0 or int(d["qty"]) < 0:
                self._condition("SHORT_DELIVERY")
                continue
            if s is None or not (s.open <= self.now() < s.close) or self.oms.find("execution", sym) is not None:
                continue
            ours = [
                k
                for k, v in known.items()
                if v["symbol"] == sym and int(v["qty"]) > 0 and not v.get("closed") and k not in sold
            ]
            qty = pos.qty
            if sym in today:  # another delivery of it was sold today (New York): those lots may show still
                qty = min(qty, sum(int(known[k]["qty"]) for k in ours))
            t = Trade(
                trade_id=intent_id("execution", self.ny_date(), canonical_json({"delivery": did})),
                engine="execution",
                asset_class=AssetClass.STOCK,
                symbol=sym,
                underlying=sym,
                date=self.ny_date().isoformat(),
                qty=qty,
                entry_cid="",
                entry_limit=pos.avg_entry_price,
                stop_price=(pos.avg_entry_price * Decimal("0.9")).quantize(Decimal("0.01")),
                stop_limit=None,
                ttl_s=None,
                entry_sent_at=to_utc_iso(self.now()),
                state="open",
                filled_qty=qty,
                avg_entry=pos.avg_entry_price,
                exit_reason="",
            )
            t.notes.append([to_utc_iso(self.now()), "DELIVERY", *ours])
            self.oms.trades[t.trade_id] = t
            self.oms.save(t)  # protect() rests its plain stop; sold by the owner, SESSION_END or PROTECT_FAILED
            self._page_once("DELIVERY_PROTECTED")
        if changed:
            deliveries.save(self.data_dir, known)
        self._close_requests(known)

    def _close_requests(self, known: dict[str, dict[str, Any]]) -> None:
        """The owner's close_delivery requests, each once (highest seq journalled), only while trading."""
        if self.controls is None:
            return
        try:
            reqs = self.controls()
        except Exception:  # noqa: BLE001 — no answer: nothing is closed
            return
        for r in sorted(reqs, key=lambda x: int(x.get("seq", 0))):
            seq = int(r.get("seq", 0))
            if seq <= self._close_seq or r.get("engine") != "execution":
                continue
            d = known.get(str(r.get("symbol_ref")))
            t = self.oms.find("execution", str(d["symbol"])) if d is not None and not d.get("closed") else None
            if t is None:
                self._mark_close_seq(seq, "NO_SUCH_DELIVERY")
                continue
            if t.trade_id in self.oms.unread:
                return  # waits, in order, until the broker's order list has been read (`_find_lost`)
            q = self.quotes.quote(t.symbol, False)
            if q is None or q.halt_state != "trading":
                return  # waits, in order, until the symbol is positively trading
            if not q.bid.is_finite() or q.bid <= 0:
                self.oms.note_once(t, "EXIT_NO_BID", note_every=True)  # no bid: waits, in order, like no quote (F2)
                return
            qty = min(int(Decimal(str(r.get("qty", 0)))), t.held)
            if qty > 0 and (self.lease.token is None or self.oms.sell_waits(t, qty)):
                return  # DB-3: waits, in order, until the lease is renewed, or this process holds one
            if qty > 0:
                px = collared_sell_price(q, self.oms.cfg.collar_stock_pct, AssetClass.STOCK)
                self.oms.exit(t, qty, px, "CLOSE_DELIVERY", self.positions, self.open_orders)
            self._mark_close_seq(seq, "CLOSE_DELIVERY")

    def _mark_close_seq(self, seq: int, code: str) -> None:
        self._close_seq = seq
        with contextlib.suppress(JournalError):
            self.j.append(
                order_event(
                    "intent_received",
                    seq=self.j.seq,
                    intent_id=intent_id("execution", self.ny_date(), canonical_json({"close_delivery_seq": seq})),
                    engine="execution",
                    account_ref=self.account_ref,
                    client_order_id=None,
                    now=self.now(),
                    reason_code=code,
                    raw=canonical_json({"close_delivery_seq": seq}),
                )
            )

    def _read_flows(self) -> None:
        """E24: today's deposits less withdrawals, read once at arming, so a deposit before arming never masks a loss
        in the day latch (one made during the session still does until the evening job: do not move cash while
        armed). Kept in memory only: after a restart `_flows_known` reads them again."""
        day = self.ny_date()
        try:
            self.cash_flows, self._flows_day = self.b.cash_flows(day), day
        except Exception:  # noqa: BLE001 — unreadable: no adjustment, and paged
            self.cash_flows, self._flows_day = Decimal(0), None
            self._page_once("CASH_FLOWS_UNREADABLE")

    def _flows_known(self) -> bool:
        """FF-2: whether this process has read today's flows, asking for them when it has not (once a poll). The
        limits of the journalled arming are judged, and that arming is restored, only with them: a restart that took
        them for nothing read a withdrawal as a loss and let a deposit hide one. A read that fails gives no figure:
        CASH_FLOWS_UNREADABLE is paged as a condition and shown with the reasons entries are off."""
        day = self.ny_date()
        if self._flows_day == day:
            return True
        if not self._flows_unread:
            try:
                self.cash_flows, self._flows_day = self.b.cash_flows(day), day
                return True
            except Exception:  # noqa: BLE001 — not read, whatever the cause: never a figure of our own
                self._flows_unread = True
        self._condition("CASH_FLOWS_UNREADABLE")
        return False

    def _day_arming(self) -> ArmingRecord | None:
        """F8: the arming whose limits the loss latches are judged by while no arming is held, or None.

        `_latches` used to return at once with no arming in memory. A restart that does not get its arming back (the
        source answers without it, cannot be reached, or the restore is refused), an arming the owner withdrew and
        one that ran out all leave that state, and a position open in it had no day, week or engine loss latch for
        the rest of the session.

        The limits are the owner's and are read from one place only: the last `quantdesk/control@1` `arm` record in
        this gateway's own journal (`_journal_arm`: written there by `_read_arm` when it accepted the arming, read
        back by `_replay` at a start). Never the arm source, never a file, never a figure made up here. It counts
        only when both hold:

          * a trade of OURS holds lots (FF-3). Lots in the account that are no trade of ours are not judged by an
            arming nobody holds: a latch they tripped after hours would refuse the owner's next arming. With an
            arming held the whole account is judged, as it always was;
          * the record is today's: it was issued on this New York day. An arming ends on the day it was issued
            (core refuses any other) and is accepted only between its issue and its end, so that is the day it was
            journalled. A position carried into a later day has no limit of that day to be judged by: as before.

        Its own end (`expires_at`) does not stop it while a trade of ours is still held: those lots can lose as much
        after the end as before it, and the owner's figure for the day is still the only one there is.

        A journalled record that no longer reads as an arming (a contract that changed under it) gives no limit
        either: an unreadable arming is no arming (AGENTS rule 14), and nothing is invented in its place."""
        raw = self._journal_arm
        if raw is None or not any(t.held > 0 for t in self.oms.active()):
            return None
        try:
            rec = ArmingRecord.from_dict(json.loads(raw))
        except (ArmingError, ValueError):
            return None
        return rec if rec.issued_at.astimezone(ET).date() == self.ny_date() else None

    def _latches(self, account: Account) -> None:
        """The loss latches, judged on a fresh account read: with the limits of the arming held, or, with none held
        and a trade of ours held, with those of the day's journalled arming (`_day_arming`, F8). A latch in force disarms
        (page, journal row, report) whether or not an arming is held: `disarm` needs none. The journalled arming is
        judged only with today's deposits and withdrawals read by this process (`_flows_known`, FF-2)."""
        arm = self.arming
        if arm is None:
            arm = self._day_arming()
            if arm is None or not self._flows_known():
                return
        realised: dict[str, Decimal] = {}
        today = self.ny_date().isoformat()
        for t in self.oms.trades.values():
            if t.date == today and t.engine in self.engines:  # the internal `execution` trades are not an engine
                realised[t.engine] = realised.get(t.engine, Decimal(0)) + t.realised()
        try:
            active = self.latches.check(
                self.ny_date(),
                self.now(),
                equity=account.equity,
                last_equity=account.last_equity + self.cash_flows,
                per_day=arm.per_day_max_loss_usd,
                per_week=arm.per_week_max_loss_usd,
                per_trade=arm.per_trade_max_loss_usd,
                engine_realised=realised,
                correlated_usd=self.lim.correlated_loss_usd,
            )
        except (OSError, ValueError):
            active = ["latch:unreadable"]
        if active:
            self._disarm_for_latch(active)

    def _execution_stops(self, *, fresh: bool) -> None:
        """The standing latches (risk/latches.py): faults of execution itself, which hold across sessions until the
        owner clears them. A tripped one is in `latches.active()`, so `_latches` disarms on it and every entry is
        refused; exits and protection carry on.

        Unprotected: an open trade with NO stop working for it at all, at `unprotected_polls_latch` fresh polls in a
        row. A stop that rests at the broker (any size: an undersized one is paged as PROTECTED_SHORTFALL), or whose
        own leg has not ended in our outbox (sent, unresolved), or whose cancel this gateway asked for (a resize, a stop
        move), is working. A leg the resolver settled ABSENT (never found at the broker) is not. Not counted
        while the trade sells, holds its stop back for an exit, waits for an OTO parent, is being flattened, or its
        last stop send was refused for the rate limit (BROKER_RATE_LIMITED pages that, and the stop goes back after
        it). Counted on fresh views only: a stale one would count the same orders twice.
        Slippage: each trade closed today, once; each stop fill against the price of the stop that filled."""
        try:
            if fresh:
                self._count_unprotected()
            self._count_slips()
        except (OSError, ValueError, TypeError):
            self._page_once("LATCH_UNREADABLE")
            if self.arming is not None:
                self._disarm_for_latch(["latch:unreadable"])

    def _stop_working(self, t: Trade) -> bool:
        if t.stop_broker_id and self.oms._cancel_asked(t.stop_broker_id):
            return True  # a resize or a stop move this gateway asked for: `protect` puts the stop back after it
        ids = {t.stop_broker_id} if t.stop_broker_id else set()
        for c in t.protect_cids:
            leg = self.oms.s.ob.legs.get(c)
            if leg is None:
                continue
            if not leg.terminal and leg.state is not S.ABSENT:
                return True  # sent and not ended, as far as our outbox knows
            if leg.broker_id:
                ids.add(leg.broker_id)
        return any(o.id in ids and statuses.is_resting_protection(o) for o in self.open_orders)

    def _count_unprotected(self) -> None:
        seen: set[str] = set()
        for t in self.oms.active():
            if t.state != "open" or t.held <= 0 or t.trade_id in self.oms.stop_rate_limited:
                continue
            if self.oms._working_sell(t) is not None or self.oms._hold_active(t) or t.trade_id in self.oms._closing:
                continue
            seen.add(t.trade_id)
            if self._stop_working(t):
                self._unprotected.pop(t.trade_id, None)
                continue
            n = self._unprotected.get(t.trade_id, 0) + 1
            self._unprotected[t.trade_id] = n
            if n >= self.lim.unprotected_polls_latch:
                self.standing.given_up(t)
        for k in set(self._unprotected) - seen:
            del self._unprotected[k]

    def _stop_fills(self, t: Trade) -> list[tuple[int, Decimal, Decimal]]:
        """(qty, avg fill, the stop's own price) for every stop of the trade that filled."""
        out: list[tuple[int, Decimal, Decimal]] = []
        for c in t.protect_cids:
            leg = self.oms.s.ob.legs.get(c)
            if leg is None or not leg.filled_qty or leg.avg_price is None or leg.request.stop_price is None:
                continue
            out.append((leg.filled_qty, leg.avg_price, leg.request.stop_price))
        if t.stop_is_leg and t.stop_broker_id in t.sells:  # the OTO leg rests at the entry's stop price
            q, a = t.sells[t.stop_broker_id]
            if int(q) > 0:
                out.append((int(q), Decimal(a), t.stop_price))
        return out

    def _result_unknown(self) -> bool:
        today = self.ny_date().isoformat()
        return any(t.result_unknown and t.date == today for t in self.oms.trades.values())

    def _count_slips(self) -> None:
        today = self.ny_date().isoformat()
        for t in self.oms.trades.values():
            if t.unpriced or t.state != "closed" or t.slip_checked or t.avg_entry is None or t.date != today:
                # each trade once, judged the day it closes (history before this rule is not judged), and not before its
                # stop's price is there: judged without it, a bad fill counts as none for good (FP-1)
                continue
            fills = self._stop_fills(t)
            qty = sum(q for q, _, _ in fills)
            if qty:
                avg_slip = sum((q * (stop - a) for q, a, stop in fills), Decimal(0)) / qty
                avg_stop = sum((q * stop for q, _, stop in fills), Decimal(0)) / qty
                r = max(t.avg_entry - avg_stop, Decimal(0))
                if avg_slip > max(self.lim.stop_slip_r * r, self.lim.stop_slip_min_usd) and self.latches.record_slip(
                    t.trade_id, self.lim.stop_slips_latch, self.now()
                ):
                    self._page_once("LATCH_STOP_SLIPPAGE")
            t.slip_checked = True  # only once it is counted: a failed write judges it again next poll
            # strict (F4): a save that fails here still raises, so `_execution_stops` pages LATCH_UNREADABLE and
            # disarms as it always has. An exit never passes through this save.
            self.oms.save(t, strict=True)

    def _session_rules(self) -> None:
        """Intraday only: every trade is flat by the close minus `flat_before_close` (earlier on a half day, and by
        the earlier close when the broker clock has shown one the calendar does not have)."""
        close = self._close_at()
        if close is None:
            return
        if self.now() >= close - self.lim.flat_before_close:
            for t in list(self.oms.active()):
                self.standing.own_close(t, "SESSION_END", self.positions, self.open_orders)

    def _dne_rules(self) -> None:
        """E9: the gateway sends DNE itself at 14:55 (half days: close - 65 min). F3: a failed positions read is
        tried again on every poll for DNE_RETRY_WINDOW_S; the sweep is done for the day only once a read succeeded,
        or when the window ran out (then DNE_SWEEP_FAILED is paged). The window runs on the monotonic clock: a wall
        clock set back or forward after the first try neither puts the page off nor ends the tries early, and a
        wall clock set back to before that first try does not stop the tries it began. The time of day itself (14:55)
        is read on the wall clock: one set forward begins the sweep that much early, by no more than the skew from the
        broker's clock that the poll allows before it disarms (CLOCK_SKEW)."""
        close, day = self._close_at(), self.ny_date()
        if close is None or self._dne_done == day:
            return
        first = self._dne_first if self._dne_first is not None and self._dne_first[0] == day else None
        if self.now() < close - self.lim.option_dne_before_close and not (first is not None and self.now() < first[2]):
            return
        if first is None:
            self._dne_first = first = (day, self.monotonic(), self.now())
        # P-N2: on the broker clock's close no calendar says which days are sessions: the contracts are picked by
        # the expiry date in their symbol
        done = self.dne_sweep(by_date=self._session() is None)
        if self._told_today():
            self._page_once("DNE_SENT")
        if done is not None:
            self._dne_done = day
            # due only because shut readings moved the close: an open reading later makes the day's sweep due again,
            # and such a sweep is not marked on disk as the day's
            session = self._session()
            early = session is not None and self.now() < session.close - self.lim.option_dne_before_close
            self._dne_capped = day if early and self._shut_in_session(confirmed=True) is not None else None
            if self._dne_capped is None:
                self._mark_swept(day)
        elif not 0 <= self.monotonic() - first[1] < DNE_RETRY_WINDOW_S:  # a negative time since: run out, too
            self._dne_done = day
            self._page_once("DNE_SWEEP_FAILED")

    def _expiry_rules(self) -> None:
        close = self._close_at()
        if close is None or self.now() < close - self.lim.option_flat_before_close:
            return
        for t in list(self.oms.active()):
            if t.option and self._is_expiry(t.symbol):
                self.standing.own_close(t, "EXPIRY_FLAT", self.positions, self.open_orders)

    def _is_expiry(self, contract: str) -> bool:
        """One answer for the entry guard, the expiry flatten and the sweep on a calendar. With no calendar whose
        days can be trusted it is True for every contract, so every option is flattened by the expiry rule; the
        poll's sweep at the broker clock's close is the one place that goes by the date in the symbol instead
        (`_expires_on_this_date`), so that it instructs only the contracts that expire."""
        return self._expires_today(contract)

    def _dne_now(self, contract: str) -> None:
        """An engine's exit with reason DNE_EXPIRY also sends do-not-exercise for that contract at once."""
        try:
            self.b.do_not_exercise(contract)
        except Exception:  # noqa: BLE001 — a refused DNE is paged; the 14:55 sweep tries again
            self._page_once("DNE_REFUSED")

    def _expires_on_this_date(self, contract: str) -> bool:
        """P-N2, for the sweep at the broker clock's close: the expiry date in the contract's symbol is today's New
        York date. A symbol whose expiry cannot be read is taken as today's (the instruction is sent, and a refusal
        is paged), never passed over."""
        try:
            expiry = occ_expiry(contract)
        except FailClosedError:
            return True
        today, nxt = self.ny_date(), self._clock_next_open()
        # dated on a day with no session before the next open (a Saturday date, on Friday): today is its last day
        return bool(expiry == today or (nxt is not None and today < expiry < nxt))

    def _told_today(self) -> set[str]:
        told = self._dne_told
        if told is None or told[0] != self.ny_date():
            told = self._dne_told = (self.ny_date(), set())
        return told[1]

    def _mark_swept(self, day: dt.date) -> None:
        """The poll's sweep has succeeded for `day`: written beside the armed marker, so the expiry job (another
        process) can tell. Written beside it and moved into place, so the job reads a whole mark or the one before,
        never half of one. A marker that cannot be written changes nothing here; the job then answers as before."""
        tmp = self.data_dir / "dne_swept.tmp"
        with contextlib.suppress(OSError):
            tmp.write_text(day.isoformat() + "\n", encoding="utf-8")
            tmp.replace(self.data_dir / "dne_swept")

    def swept_today(self) -> bool:
        """For the expiry job: this gateway's own poll has finished today's do-not-exercise sweep."""
        try:
            return (self.data_dir / "dne_swept").read_text(encoding="utf-8").strip() == self.ny_date().isoformat()
        except OSError:
            return False

    def dne_sweep(self, by_date: bool = False, in_time: Callable[[], bool] | None = None) -> list[str] | None:
        """Do-not-exercise on every option still held that expires today (H8). Returns the contracts instructed
        today, or None for a failed try (F3: the caller tries again, bounded, then pages DNE_SWEEP_FAILED): the
        positions could not be read, or an instruction was refused. A contract already instructed today is not
        instructed again by a later try. With no
        calendar whose days can be trusted for today the sweep is a failed try, unless `by_date` (the poll, at the
        broker clock's close, P-N2): then the contracts are those whose symbol carries today's date."""
        with self.lock:
            self._refresh_calendar()
            pick = self._expires_today
            if by_date and self._session() is None:
                pick = self._expires_on_this_date
            elif self.calendar is None or not self._days_ok():
                self._page_once("DNE_SWEEP_NO_CALENDAR")
                return None  # F3: no calendar is a failed try (retried, then DNE_SWEEP_FAILED), never "done"
            try:
                held = self.b.positions()
            except Exception:  # noqa: BLE001 — any failed read is tried again (F3), never taken as "nothing held"
                self._page_once("DNE_SWEEP_BROKER_UNREADABLE")
                return None
            due, told, refused = [p.symbol for p in expiring_today(held, pick)], self._told_today(), False
            for contract in due:
                if contract in told:
                    continue
                if in_time is not None and not in_time():  # the caller's time is up: what is left is reported
                    self.dne_left = [c for c in due if c not in told]
                    return None
                try:
                    self.b.do_not_exercise(contract)
                    told.add(contract)
                except Exception:  # noqa: BLE001 — one refusal must not stop the others; it is paged
                    refused = True
                    self._page_once("DNE_REFUSED")
            self.dne_left = [c for c in due if c not in told]
            return None if refused else due  # a refusal is a failed try: tried again, then DNE_SWEEP_FAILED

    # ---- intents -------------------------------------------------------------------------------------------------
    def heartbeat(self, engine: str) -> None:
        """Lock-free on purpose: a long exit holding the gateway lock must never make an engine look dead."""
        self.hb.beat(engine)

    def submit(self, intent: Mapping[str, Any], engine: str) -> Result:
        with self.lock, self.lease.turn(), self.oms.s.turns.one("intent"):  # DB-0: and one for the intent's
            return self._submit(dict(intent), engine)

    def _submit(self, intent: dict[str, Any], engine: str) -> Result:
        problems = contracts.errors("intent", intent)
        if problems:
            return Result("refused", ["INTENT_INVALID"])
        if intent["engine"] != engine:
            return Result("refused", ["ENGINE_NOT_AUTHENTICATED"])
        if engine not in self.engines:
            return Result("refused", ["ENGINE_UNKNOWN"])
        try:
            verify_intent_id(intent, session_date=self.ny_date())
            parse_intent_id(intent["intent_id"])
        except IdError as e:
            return Result("refused", ["INTENT_NOT_TODAY"] if "ID_DATE_MISMATCH" in e.codes else list(e.codes))
        if intent["account_ref"] != self.account_ref:
            return Result("refused", ["ACCOUNT_REF_MISMATCH"])
        prior = self.intents.get(intent["intent_id"])
        if prior is not None:
            diff = compare_terms(prior, intent)
            if diff:
                self.page("DUPLICATE_TERMS_DIFFER")
                return Result("refused", ["DUPLICATE_TERMS_DIFFER"])  # H3
            end = self._move_end(intent["intent_id"]) if intent["kind"] == "protect" else None
            if end is not None:
                return end  # a stop move that was held back and has since ended: its end, and nothing is done again
            done = self.results.get(intent["intent_id"])
            closing = intent["kind"] in CLOSING_KINDS
            if closing and (answer := self._closing_answer(prior, done)) is not None:
                return answer
            retry = closing or (
                done is not None
                and done.status == "refused"
                and intent["kind"] in REDUCING_KINDS
                and bool(RETRY_ON_REPOST & set(done.codes))
            )
            if done is not None and done.status == "refused" and not retry:
                return Result("refused", list(done.codes))  # a re-post of a refused intent is refused again (review A)
            if not retry:
                t = self.oms.trades.get(intent["intent_id"])
                if t is not None:
                    out = self._entry_outcome(t)
                    if out.status != "accepted":
                        self.results[intent["intent_id"]] = out
                        return out
                return Result("duplicate", [], {"intent_id": intent["intent_id"]})
            # an exit, flatten or protect refused only for a passing reason is tried again: an identical exit has
            # the same id all day, so a cached refusal would block it for the session (#712). So is an exit or flatten
            # that was accepted and has sent nothing yet (T1): the engine is the only one that posts it again
        held_back = prior is not None and (
            not (done is not None and done.status == "refused") or self._held_record(intent["intent_id"]) is not None
        )
        entry = intent["kind"] == "entry"
        try:
            if prior is None:  # a re-post run again is in the journal already
                self.j.append(intent)
                # the api prices trades from the intent itself: it rides in intent_received's raw (api convention)
                self.j.append(
                    order_event(
                        "intent_received",
                        seq=self.j.seq,
                        intent_id=intent["intent_id"],
                        engine=engine,
                        account_ref=self.account_ref,
                        client_order_id=None,
                        now=self.now(),
                        raw=canonical_json(intent),
                    )
                )
        except JournalError:
            if entry:
                return Result("refused", ["JOURNAL_FAILURE"])  # H4: entries stop; exits still go out
        self.intents[intent["intent_id"]] = intent
        self.oms.deadline = self.now() + dt.timedelta(seconds=LOCK_BUDGET_S)
        if intent["kind"] == "cancel":
            res = self._cancel_intent(intent)
        elif entry:
            res = self._entry(intent)
        else:
            res = self._manage(intent)
        self.results[intent["intent_id"]] = res
        if intent["kind"] in CLOSING_KINDS:
            try:
                self._hold(intent["intent_id"], res)
            except Exception:  # noqa: BLE001 — evidence only: the run's answer stands
                self.log("held_exit_record_failed", intent_id=intent["intent_id"])
        if res.status == "refused" and res.codes:
            row = order_event(
                "rejected",
                seq=self.j.seq,
                intent_id=intent["intent_id"],
                engine=engine,
                account_ref=self.account_ref,
                client_order_id=None,
                now=self.now(),
                reason_code=res.codes[0][:32],
                reason_codes=res.codes,  # every code of the refusal (the daily report reads them all)
            )
            # an exit or flatten refused for a passing reason is posted again at every poll of its engine: a row only
            # when its codes differ from the last row written for it, whatever was answered in between
            if intent["kind"] not in CLOSING_KINDS or self._refusal_row.get(intent["intent_id"]) != row["reason_codes"]:
                with contextlib.suppress(JournalError):  # so a restart still answers a re-post with the same refusal
                    self.j.append(row)
                    self._refusal_row[intent["intent_id"]] = row["reason_codes"]
        if res.status == "accepted" and self.arrival is not None and not held_back:  # marked once, not at every re-post
            occ = intent["occ"]
            try:
                self.arrival(intent["intent_id"], None if occ else intent["symbol"], occ)
            except Exception:  # noqa: BLE001 — a TCA mark never affects an order
                self._page_once("ARRIVAL_MARK_FAILED")
        return res

    def _working_entries(self) -> tuple[Decimal, Decimal]:
        """What the account's entries that can still fill (every engine; sent, unresolved, working or partly filled)
        will add to the maintenance requirement, and cost, once they fill. The broker's margin fields move only on
        fills, so without this two entries sent back to back would each see the same excess (risk/margin.py)."""
        req, cost = Decimal(0), Decimal(0)
        for leg in self.oms.s.ob.legs.values():
            if leg.kind != "entry" or leg.terminal or leg.state is S.ABSENT:
                continue
            left = max(leg.request.qty - leg.filled_qty, 0)
            price = leg.request.limit_price or leg.request.stop_price or Decimal(0)
            option = leg.request.asset_class is AssetClass.OPTION
            c = left * price * (100 if option else 1)
            cost += c
            req += c if option else c * self.lim.stock_maintenance_rate
        return req, cost

    def _symbol(self, intent: Mapping[str, Any]) -> str:
        return str(intent["occ"] if intent["asset_class"] == "option" else intent["symbol"])

    def _pages_ok(self, *, check: bool = True) -> None:
        """Entries off while the owner may not hear of the next problem; exits, stops and flattens never read this.

        No pager (`pager_check` None, or it says PagerUnavailable): PAGER_UNAVAILABLE, for as long as that lasts (W3).
        A priority-5 page that could be neither sent nor spooled (core's Pager.check raises its PageLostError once,
        anything else it raises counts the same): PAGE_LOST, written to `page-lost.json` with its New York date, and
        held until `_page_lost_clears` says so (W2): a good check after it clears nothing. Never raises: any fault in
        here holds PAGE_LOST in memory (logged once)."""
        try:
            if check:
                self._pager_check_now()
            self._page_lost_held()
            self._predecessor_pages()
        except Exception:  # noqa: BLE001 — never in front of a stop or a reconcile: a fault here is a lost page
            self.entries_off.add("PAGE_LOST")
            if not self._pages_fault_told:
                self._pages_fault_told = True
                with contextlib.suppress(Exception):
                    self.log("page_lost_check_failed")

    def _predecessor_pages(self) -> None:
        """PREDECESSOR_PAGE_UNCLAIMED in `entries_off` while a priority-5 page another instance raised is neither sent
        nor claimed (`PredecessorPages.unclaimed_foreign`). core 0.3.1 lets a restarted gateway claim its
        predecessor's page only 120 s after it was raised, and the lease can free sooner than that: without this hold
        the new gateway could take an entry before it hears of a page the owner never got. The hold starts with the
        gateway (`__init__`). When the last such marker is gone (sent, or claimed by this process's pager), it ends
        only after a pager sweep that started after that has finished, and the pager has been checked once more: a
        claim in that sweep has raised PAGE_LOST (held, W2) by then, so no entry slips between the two. A fault
        reading the markers holds it. Held PREDECESSOR_PAGE_AFTER_S, it is paged (URGENT), so entries are never off
        in silence. Entries only: exits, stops, flattens and the fit-to-manage ping never read it."""
        now, p = self.monotonic(), self.predecessor
        swept = False
        try:
            ids = set(p.unclaimed_foreign()) if p is not None else set()
            if p is not None and self._foreign_seen - ids:
                self._foreign_gone_seq = p.sweep_seq()
            swept = p is not None and self._foreign_gone_seq is not None and p.swept_since(self._foreign_gone_seq)
        except Exception:  # noqa: BLE001 — markers that cannot be read: someone's page may be unsent
            ids = {"unreadable"}
        self._foreign_seen = ids
        if not ids and swept:
            self._pager_check_now()  # a claim in that sweep is heard here, before entries are taken again
            self._foreign_gone_seq = None
        if ids or self._foreign_gone_seq is not None:
            if self._held_since is None:
                self._held_since = now
                self.log("predecessor_page_unclaimed", count=len(ids))
            self.entries_off.add(PREDECESSOR_HOLD)
            if now - self._held_since >= PREDECESSOR_PAGE_AFTER_S:
                self._condition(PREDECESSOR_HOLD)
        else:
            self._held_since = None
            self.entries_off.discard(PREDECESSOR_HOLD)

    def _pager_check_now(self) -> None:
        try:
            if self.pager_check is None:
                raise PagerUnavailable
            self.pager_check()
        except PagerUnavailable:
            self.entries_off.add("PAGER_UNAVAILABLE")
        except Exception:  # noqa: BLE001 — PageLostError, or a check that failed: a loss either way
            self.entries_off.discard("PAGER_UNAVAILABLE")
            self._page_lost()
        else:
            self.entries_off.discard("PAGER_UNAVAILABLE")

    def _page_lost(self) -> None:
        """A priority-5 page was lost now: held in memory at once, and in the file (only by the process that writes
        the journal: a scheduled job beside it never writes the gateway's state). A file that cannot be written keeps
        the loss in memory for the day; it is logged, never raised."""
        today, at = self.ny_date(), self.now().astimezone(dt.UTC)
        self._lost_day = today if self._lost_day is None else max(self._lost_day, today)
        self._lost_at = at if self._lost_at is None else max(self._lost_at, at)
        self.entries_off.add("PAGE_LOST")
        self.log("page_lost_held", ny_date=today.isoformat())
        if self.j.read_only:
            return
        doc = {"code": "PAGE_LOST", "ny_date": self._lost_day.isoformat(), "lost_at": to_utc_iso(self._lost_at)}
        try:
            durable_write(self.data_dir / PAGE_LOST_FILE, json.dumps(doc, sort_keys=True))
        except OSError:
            self.log("page_lost_file_unwritable")

    def _page_lost_read(self) -> tuple[dt.date, dt.datetime | None] | None:
        """The New York day `page-lost.json` holds, with its `lost_at` (None when that is missing or not a time with
        an offset); None when there is no file. Anything else raises ValueError."""
        p = self.data_dir / PAGE_LOST_FILE
        try:
            if not p.exists():
                return None
            doc = json.loads(p.read_text(encoding="utf-8"))
            day = dt.date.fromisoformat(str(doc["ny_date"]))
        except Exception as e:  # OSError, bad JSON (even too deep to parse), no date: unreadable
            raise ValueError("page-lost.json unreadable") from e
        try:
            at: dt.datetime | None = dt.datetime.fromisoformat(str(doc["lost_at"]))
            if at is not None and at.utcoffset() is None:
                at = None
        except Exception:  # noqa: BLE001 — no time of loss: the loss holds for its day, no check can end it
            at = None
        return day, None if at is None else at.astimezone(dt.UTC)

    def _page_lost_clears(self, day: dt.date, lost_at: dt.datetime | None) -> bool:
        """The rules that end a held PAGE_LOST:

        - the New York date has moved past the day of the loss (a day ahead of today, a clock set back, holds);
        - A9 (core 0.3.0): a passing pager check (`pager_check_passed`: today's, both channels accepted) whose time is
          strictly later than the loss's and not ahead of this clock: the check proved both channels take a request
          after the page was lost. The check runs in the job container: it proves the job's client and secrets, the
          same files the gateway read at its start. After the owner rotates a pager secret the gateway must be
          restarted before the check is trusted to end a loss (docs/kill-states.md).
          This loosens W2, so only on a known time of loss (`lost_at` None holds) and never on a check taken at or
          before it.

        core (0.3.0, and 0.3.1 still) gives the gateway no signal that a later priority-5 page was delivered
        (Pager.fire returns nothing and its outcomes are private), so a delivered page does not end it."""
        if self.ny_date() > day:
            return True
        if lost_at is None:
            return False
        now = self.now()
        checked = pager_check_passed(self.data_dir, self.ny_date(), now)
        # strictly after the loss, and never ahead of this clock: the arming rule's PAGER_CHECK_AHEAD_S slack is not
        # given here, so a check "from the future" (a wall clock stepped back) cannot end a loss it did not follow
        return checked is not None and lost_at < checked <= now

    def _page_lost_held(self) -> None:
        """PAGE_LOST in `entries_off` while the file or memory holds a loss that has not cleared. A file that cannot
        be read or makes no sense holds it too, until the owner removes it (logged once). Never raises.

        A loss that clears leaves the file where it is (only a new loss writes over it): a clock that stepped a day
        ahead and was then put right, or a pager check that a later run overwrote with a failing one, reads the file
        again and holds again.

        The time a check must beat is the loss's as the file holds it. A loss held in memory only (the file could not
        be written, or a job that never writes it) or one later than the file's has no durable time: it holds for its
        day."""
        day, unreadable, at = self._lost_day, False, None
        try:
            kept = self._page_lost_read()
        except ValueError:
            kept, unreadable = None, True
        if kept is not None:
            day = kept[0] if day is None else max(day, kept[0])
            mem = self._lost_at
            at = kept[1] if mem is None or (kept[1] is not None and mem <= kept[1]) else None
        if day is not None and self._page_lost_clears(day, at):
            day, self._lost_at = None, None
        self._lost_day = day
        if unreadable and not self._lost_unreadable_told:
            self.log("page_lost_file_unreadable")
        self._lost_unreadable_told = unreadable
        if day is not None or unreadable:
            self.entries_off.add("PAGE_LOST")
        else:
            self.entries_off.discard("PAGE_LOST")

    def _entry(self, intent: dict[str, Any]) -> Result:
        option = intent["asset_class"] == "option"
        symbol = self._symbol(intent)
        self._pages_ok()
        account = self._view()  # read fresh for this order (C6)
        ac = AssetClass.OPTION if option else AssetClass.STOCK
        order, prot = intent["order"], intent["protection"]
        limit = Decimal(str(order["limit_price"]))
        stop = Decimal(str(prot["stop_price"]))
        q = self.quotes.quote(symbol, option)
        if q is not None:
            self._quote_age[intent["engine"]] = ((self.now() - q.ts).total_seconds() * 1000, self.now())
        reserved_req, reserved_cost = self._working_entries()
        committed = sum(
            (
                (t.avg_entry or t.entry_limit) * (t.held or t.qty) * t.multiplier
                for t in self.oms.active(intent["engine"])
            ),
            Decimal(0),
        )
        gross = self.gross_usd()
        sym_usd = sum(
            (t.entry_limit * t.qty * t.multiplier for t in self.oms.active() if t.symbol == symbol), Decimal(0)
        )
        unresolved = sum(1 for leg in self.oms.s.ob.unresolved() if leg.engine == intent["engine"])
        ctx = guard.EntryContext(
            now=self.now(),
            arming=self.arming,
            disarmed_codes=[
                *self.disarmed,
                *([] if self.arm_source_ok else ["ARM_SOURCE_UNREACHABLE"]),
            ],
            account=account,
            env=self.env,
            policy=self.policy,
            kill=self.kill.reading(intent["engine"], self.market_halt),
            latches=[
                *self.latches.active(self.ny_date(), intent["engine"]),
                *(["latch:unreadable"] if self.latch_fault and str(DisarmReason.LATCH) in self.disarmed else []),
            ],
            lease_ok=self.lease.ok(),
            reconcile_clean=self.reconcile_clean,
            broker_view_fresh=account is not None and self.view_fresh(),
            heartbeat_ok=self.hb.ok(intent["engine"]),
            session=self._session(),
            calendar_ok=self._calendar_ok(),
            quote=q,
            engine_committed_usd=committed,
            gross_usd=gross,
            symbol_usd=sym_usd,
            open_positions=sum(1 for p in self.positions.values() if p.qty != 0),
            engine_unresolved=unresolved,
            orders_last_minute=self.oms.s.orders_last_minute(),
            holds_symbol=symbol in self.positions or self.oms.find(intent["engine"], symbol) is not None,
            expiry_day=option and self._is_expiry(symbol),
            market_halt=self.market_halt,
            reserved_requirement_usd=reserved_req,
            reserved_cost_usd=reserved_cost,
        )
        stop_limit = None if prot["stop_limit_price"] is None else Decimal(str(prot["stop_limit_price"]))
        if not option and not self.lim.stock_stop_limit:
            stop_limit = None  # re-review B e: a stock's protection is a plain stop by default
        ask = guard.EntryAsk(
            engine=intent["engine"],
            option=option,
            side=intent["side"],
            qty=int(intent["qty"]),
            limit_price=limit,
            stop_price=stop,
            engine_max_loss=Decimal(str(intent["risk"]["max_loss_usd"])),
            stop_limit_price=stop_limit,
        )
        d = guard.entry(ask, ctx, self.lim)
        off = [*self.auto.entry_codes(self.arming), *sorted(self.entries_off)]  # the confirm lock, the one entry
        one_entry = auto_arm.first_night.capped(self.data_dir, self.ny_date())  # whoever armed; asked at every entry
        if one_entry and self._one_entry_used():
            off.append(auto_arm.ONE_ENTRY)
        if not self._clock_fresh():
            off.append("BROKER_CLOCK_STALE")  # P-CAL 12: no entry on a broker clock that is not being read
        off += self.standing.entry_codes()
        if self._result_unknown():
            off.append("RESULT_UNKNOWN")  # FP-1: its result counts as nothing in an engine's limits, and may be a loss
        if off:  # pauses that end by themselves: their own codes, never DISARMED_* (re-review C E8)
            return Result("refused", list(dict.fromkeys([*off, *d.codes])))
        if not d.ok or d.size is None:
            return Result("refused", list(d.codes) or ["SIZE_ZERO"])
        qty = self.auto.cap_qty(self.arming, d.size.qty)  # as the automatic night was taken: one contract
        if one_entry:
            qty = auto_arm.first_night.cap(qty)
        cid = client_order_id(intent["intent_id"], "entry", 0)
        req: OrderRequest
        if option:
            req = OrderRequest(cid, symbol, "buy", qty, "limit", "day", ac, limit_price=to_tick(limit, ac, "down"))
        else:
            trig = None if order["stop_price"] is None else Decimal(str(order["stop_price"]))
            req = entry_request(cid, symbol, qty, order["type"], limit, trig, stop, stop_limit, order["tif"])
        t = Trade(
            trade_id=intent["intent_id"],
            engine=intent["engine"],
            asset_class=ac,
            symbol=symbol,
            underlying=intent["symbol"],
            date=self.ny_date().isoformat(),
            qty=qty,
            entry_cid=cid,
            entry_limit=req.limit_price or limit,
            stop_price=stop,
            stop_limit=stop_limit,
            ttl_s=order["ttl_s"],
            entry_sent_at=to_utc_iso(self.now()),
        )
        try:
            self.oms.open_trade(t, req)
        except EntryJournalRefused:
            t.state = "aborted"
            self.oms.save(t)
            return Result("refused", ["JOURNAL_FAILURE"])
        except FailClosedError as e:
            t.state = "aborted"
            self.oms.save(t)
            return Result("refused", list(e.codes))
        except Exception as e:  # noqa: BLE001 — the lease refusal and anything else is a refusal with a code
            t.state = "aborted"
            self.oms.save(t)
            return Result("refused", [getattr(e, "code", "SEND_FAILED")])
        return self._entry_outcome(t)

    def _one_entry_used(self) -> bool:
        """The one entry of the New York day is used, or something is open already. For a new entry alone: no sale, stop
        or kill asks it. Read from the order service's own trade files and from the view `_entry` has just taken:
        a trade file of today (whatever became of it), a trade of ours still open from any day, a position or a
        working buy at the broker, ours or not. A folder that cannot be listed, or a row of the broker's answers that
        could not be read, is the limit reached."""
        return (
            auto_arm.first_night.one_entry_used(self.oms.store.root, self.ny_date(), self.engines)
            or bool(self.oms.active())
            or any(p.is_held for p in self.positions.values())
            or any(o.side != "sell" for o in self.open_orders)
            or not self._view_whole
        )

    def _entry_outcome(self, t: Trade) -> Result:
        """202 only once the broker's answer is known (re-review E5): placed and working -> accepted; refused or
        never placed -> refused with the reason; still being resolved -> unknown (503 OUTCOME_UNKNOWN)."""
        leg = self.oms.s.ob.legs.get(t.entry_cid)
        if leg is None or t.state == "aborted" or (leg.state is S.ABSENT and leg.filled_qty == 0):
            reason = leg.reason if leg is not None and leg.reason else "NOT_PLACED"
            codes = [reason[:32] if reason.isupper() else "NOT_PLACED"]
            if leg is not None and codes[0].startswith("BROKER_REJECTED_"):
                codes += self._broker_rejected_entry(leg.cid, codes[0])
            return Result("refused", codes)
        if leg.unresolved:
            return Result("unknown", ["OUTCOME_UNKNOWN"], {"intent_id": t.trade_id})
        return Result("accepted", [], {"intent_id": t.trade_id, "qty": t.qty, "state": t.state})

    def _broker_rejected_entry(self, cid: str, reason: str) -> list[str]:
        """F4: the broker refused an entry (a 403 on buying power, a 422, ...). Counted for the session and paged
        once a session per class; no new latch: entries go on unless the existing checks refuse. Called once per
        order (the refusal is then the cached answer to every re-post)."""
        cls = self.oms.s.reject_classes.get(cid) or (reason.removeprefix("BROKER_REJECTED_") or "OTHER")
        self.entry_rejects[cls] = self.entry_rejects.get(cls, 0) + 1
        self._page_once(f"BROKER_REJECTED_ENTRY_{cls}"[:32])
        return ["BROKER_REJECTED_ENTRY", f"BROKER_REJECTED_ENTRY_{cls}"[:32]]

    def _cancel_intent(self, intent: dict[str, Any]) -> Result:
        """E22: `kind: cancel` withdraws the target entry's working order, only that: it never exits a position.
        A fill that landed meanwhile is honoured and protected like any other."""
        t = self.oms.trades.get(str(intent.get("target_intent_id")))
        leg = self.oms.s.ob.legs.get(t.entry_cid) if t is not None else None
        code = ""
        if t is None or t.engine != intent["engine"]:
            code = "NO_SUCH_INTENT"
        elif leg is None or leg.terminal or not leg.broker_id or t.state not in ("entering", "absent"):
            code = "NO_WORKING_ENTRY"
        if code:
            with contextlib.suppress(JournalError):
                self.j.append(
                    order_event(
                        "cancel_refused",
                        seq=self.j.seq,
                        intent_id=intent["intent_id"],
                        engine=intent["engine"],
                        account_ref=self.account_ref,
                        client_order_id=None,
                        now=self.now(),
                        reason_code=code,
                    )
                )
            return Result("refused", [code])
        assert leg is not None and leg.broker_id is not None and t is not None
        if not self.oms.s.cancel(leg.broker_id, protective=False):  # an entry's cancel is routine traffic
            return Result("refused", ["CANCEL_NOT_SENT"])
        ok, _ = self.oms.s.confirm_terminal(leg.broker_id)
        self.oms._book_entry(t)
        return Result("accepted", [], {"confirmed": ok, "filled_qty": t.filled_qty})

    def _exit_trade(self, intent_id: str) -> Trade | None:
        """The trade an exit or flatten matched when it was first posted, open or closed."""
        return next((t for t in self.oms.trades.values() if intent_id in t.exit_intents), None)

    def _held_record(self, intent_id: str) -> dict[str, Any] | None:
        t = self._exit_trade(intent_id)
        return None if t is None else t.held_exits.get(intent_id)

    def _hold(self, intent_id: str, res: Result) -> None:
        """Write down why an accepted exit or flatten sent nothing: what its run noted on the trade. Written when first
        held and again only for a new code. Evidence only: it comes after the run, and a failed save changes nothing."""
        t = self._exit_trade(intent_id)
        if res.status != "accepted" or t is None or not t.active or self._exit_sells(intent_id):
            return
        was = t.held_exits.get(intent_id)
        codes = list(was["codes"]) if was else []
        why = [str(n[1]) for n in t.notes[self._notes_before :]] or ["NOT_NAMED"]
        new = [c for c in dict.fromkeys(why) if c not in codes]
        if not new:
            return
        t.held_exits[intent_id] = {"codes": codes + new, "first_at": was["first_at"] if was else to_utc_iso(self.now())}
        try:
            self.oms.save(t)
        except Exception:  # noqa: BLE001 — tried again at its next post
            if was is None:
                del t.held_exits[intent_id]

    def _exit_sells(self, intent_id: str) -> list[Leg]:
        """The sells an exit or flatten sent. A partial's remainder stop is not one of them."""
        return [x for x in self.oms.s.ob.legs.values() if x.requested_by == intent_id and x.kind in CLOSING_KINDS]

    def _received_after(self, intent_id: str, entry_id: str) -> bool:
        """This service received the intent after the entry `entry_id`, by the order of its own journal (`intents` keeps
        it, also after a restart) and by no clock: the engine's can be ahead or behind, and the host's can be set back.
        An entry is sent before the next intent is taken. False when either is not known."""
        order = {iid: n for n, iid in enumerate(self.intents)}
        return entry_id in order and intent_id in order and order[entry_id] < order[intent_id]

    def _closing_answer(self, prior: Mapping[str, Any], done: Result | None) -> Result | None:
        """The answer to an exit or flatten posted again, or None when it is to be run again (T1). Judged on what is
        on disk (its sells, its trade), so a restart changes nothing. It runs again only while it has sent no sell, its
        own trade is still open, no later exit or flatten of that trade took its place, and the session is not over."""
        iid = prior["intent_id"]
        duplicate = Result("duplicate", [], {"intent_id": iid})
        if self._exit_sells(iid):
            return duplicate
        if done is not None and done.status == "refused" and not RETRY_ON_REPOST & set(done.codes):
            return Result("refused", list(done.codes))  # refused for good (review A)
        t = self._exit_trade(iid)
        if t is None:  # the process died before it was tied to a trade: never to one that was opened after it
            t = self.oms.find(prior["engine"], self._symbol(prior))
            if t is not None and not self._received_after(iid, t.trade_id):
                t = None
        elif t.exit_intents[-1] != iid:
            return duplicate
        if t is None or not t.active:
            self.results[iid] = Result("refused", ["NO_TRADE"])  # no journal row: nothing was asked of the broker
            return Result("refused", ["NO_TRADE"])
        # with no close known, the latest regular one: 16:00 New York
        close = self._close_at() or self.ny_now().replace(hour=16, minute=0, second=0, microsecond=0)
        if self.now() >= close:
            return duplicate
        if self._own_close_due(t):  # answered as held: the engine makes no new exit, and the closer owns the trade
            return Result("accepted", [], {"flat": False, "state": t.state})
        return None

    def _own_close_due(self, t: Trade) -> bool:
        """Execution's own close of the trade has begun or is due: kill 3, a silent engine, the session's end or the
        expiry flatten, each run at every poll until the trade is flat. An exit posted again then would take the stop away and wait at its
        old limit in front of it. Not a trade given up: its close is tried once a minute, and a held exit may be
        sooner. A delivery is of no engine: a kill does not close it (`KillController.apply`)."""
        return bool(self.own_close(t)) or self.standing.closes(t)

    def own_close(self, t: Trade) -> str:
        """The rule of this module or the kill that closes the trade now, the first of a poll's order; "": none."""
        state = self.kill.reading(t.engine, self.market_halt).state if t.engine in self.engines else None
        if state is not None and state >= KillState.FLATTEN:
            return "KILL_3"
        close = self._close_at()
        if close is None:
            return ""
        if self.now() >= close - self.lim.flat_before_close:
            return "SESSION_END"
        due = t.option and self.now() >= close - self.lim.option_flat_before_close and self._is_expiry(t.symbol)
        return "EXPIRY_FLAT" if due else ""

    def _manage(self, intent: dict[str, Any]) -> Result:
        symbol = self._symbol(intent)
        t = self._exit_trade(intent["intent_id"]) or self.oms.find(intent["engine"], symbol)
        if t is None:
            return Result("refused", ["NO_TRADE"])
        self.standing.asked(intent, t)  # before the tie: what it marks on the trade is saved with the tie
        if intent["kind"] in CLOSING_KINDS and intent["intent_id"] not in t.exit_intents:
            t.exit_intents.append(intent["intent_id"])
            try:
                self.oms.save(t)
            except Exception:  # noqa: BLE001 — not on disk means not tied after a restart: posted again, never lost
                t.exit_intents.remove(intent["intent_id"])
                return Result("refused", ["EXIT_FAILED"])
        self._notes_before = len(t.notes)  # what this run notes on the trade is why it was held (`_hold`)
        try:
            if self.oms.sold_out(t):  # DB-8: sold since the last poll: the engine has what it asks for
                if intent["kind"] in CLOSING_KINDS:
                    return Result("accepted", [], {"flat": True, "state": t.state})
                return Result("refused", ["NOT_OPEN"])
        except Exception as e:  # noqa: BLE001 — not booked: nothing is sent on it, the engine asks again; never a crash
            return Result("refused", [getattr(e, "code", "EXIT_FAILED")])
        if self._view() is None and not self._may_close():
            return Result("refused", ["BROKER_UNREADABLE"])
        self._find_lost()  # an intent can come before the first poll
        try:
            iid = intent["intent_id"]
            if intent["kind"] == "protect":
                new = Decimal(str(intent["protection"]["stop_price"]))
                if new == t.stop_price:
                    return Result("already_protected", [], {"stop_price": float(t.stop_price), "state": t.state})
                code = self.oms.move_stop(t, new, self.positions, self.open_orders, requester=iid)
                return Result("accepted" if not code else "refused", [code] if code else [])
            # no writer's right, no sell: refused with the lease's code, which the engine re-posts (RETRY_ON_REPOST)
            self.lease.assert_may_reduce()
            if intent["reason_code"] == "DNE_EXPIRY" and t.option and not t.dne_asked:
                t.dne_asked = True  # once a trade, not at every re-post; it is on disk with the run's next save
                self._dne_now(t.symbol)
            if intent["kind"] == "flatten":
                done = self.oms.flatten(t, intent["reason_code"], self.positions, self.open_orders, requester=iid)
            else:
                lp = intent["order"]["limit_price"]
                done = self.oms.exit(
                    t,
                    int(intent["qty"]),
                    None if lp is None else Decimal(str(lp)),
                    intent["reason_code"],
                    self.positions,
                    self.open_orders,
                    requester=iid,
                )
        except Exception as e:  # noqa: BLE001 — an exit that could not run is retried by the engine; never a crash
            if intent["kind"] in CLOSING_KINDS and self._exit_sells(iid):
                return Result("accepted", [], {"flat": False, "state": t.state})  # its sell is out: read, not re-run
            return Result("refused", [getattr(e, "code", "EXIT_FAILED")])
        return Result("accepted", [], {"flat": done, "state": t.state, **self.database_lost.held(t, iid)})

    # ---- the internal relay for market-data (it may not reach the trading host) ------------------------------------
    RELAY_TTL_S: ClassVar[dict[str, float]] = {
        "/v2/calendar": 3600.0,
        "/v2/clock": 1.0,
        "/v2/options/contracts": 60.0,
        "/v2/assets": 300.0,
    }
    RELAY_PER_MIN = 40  # the relay's share of the account's 200 trading-API calls a minute; the rest is the desk's

    def relay(self, path: str, params: Mapping[str, str]) -> Any:
        """The broker's body for one relayed read, as given (no key leaves this process). Cached with a short TTL and
        counted: past RELAY_PER_MIN fresh reads a minute the answer is `RelayBudgetError` (503 to the caller)."""
        if path not in self.RELAY_TTL_S:
            raise ValueError("NOT_RELAYED")
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        with self._relay_lock:
            hit = self._relay.get(key)
            if hit is not None and (self.now() - hit[0]).total_seconds() < self.RELAY_TTL_S[path]:
                return hit[1]
            cut = self.now() - dt.timedelta(minutes=1)
            self._relay_calls = [t for t in self._relay_calls if t > cut]
            if len(self._relay_calls) >= self.RELAY_PER_MIN:
                raise RelayBudgetError("RELAY_BUDGET")
            self._relay_calls.append(self.now())
        val = self.b.relay(path, dict(params))
        with self._relay_lock:
            self._relay[key] = (self.now(), val)
        return val

    def _move_end(self, intent_id: str) -> Result | None:
        """How a stop move that was answered STOP_MOVE_DEFERRED ended at a later poll (None: it did not wait, or
        still waits). Kept with the trade, so a new process answers the same."""
        end = next((x.stop_moves[intent_id] for x in self.oms.trades.values() if intent_id in x.stop_moves), "")
        if end == "MOVED":
            return Result("accepted", [])
        return Result("refused", [end]) if end else None

    def _move_pending(self, intent_id: str) -> float | None:
        """The level a protect answered STOP_MOVE_DEFERRED still waits for (the highest asked of its trade)."""
        for x in self.oms.trades.values():
            if x.stop_moves.get(intent_id, "-") == "" and x.stop_deferred is not None:
                return float(x.stop_deferred)
        return None

    def _entry_known(self, t: Trade) -> bool:
        """Whether an entry is known to have bought: its order has an outcome and its lot was taken over. Not while it
        works (this service withdraws it at its time to live itself), not `absent`, which a late fill reopens, and not
        `aborted`: nothing was bought, so there is no lot to take over."""
        leg = self.oms.s.ob.legs.get(t.entry_cid)
        if leg is None or leg.unresolved:
            return False
        return t.state in ("open", "exiting", "closed") and t.filled_qty > 0

    # ---- what an engine may read about itself --------------------------------------------------------------------
    def intent_view(self, intent_id: str, engine: str) -> dict[str, Any] | None:
        """Every intent's own record (review A): the legs IT asked for and their fills. An entry also lists its
        protective stop (an OTO leg has no client order id: it is named by broker id) and its stop's id."""
        with self.lock:
            doc = self.intents.get(intent_id)
            if doc is None or doc.get("engine") != engine:
                return None
            ob = self.oms.s.ob
            entry = doc["kind"] == "entry"
            t = self.oms.trades.get(intent_id) if entry else None
            mine = [
                x
                for x in ob.legs.values()
                if (entry and x.intent_id == intent_id and x.requested_by in (None, intent_id))
                or (not entry and x.requested_by == intent_id)
            ]
            legs: list[dict[str, Any]] = [
                {
                    "client_order_id": x.cid,
                    "broker_order_id": x.broker_id,
                    "kind": x.kind,
                    "state": x.state.value,
                    "broker_status": x.status,
                    "qty": x.request.qty,
                    "filled_qty": x.filled_qty,
                    "avg_price": None if x.avg_price is None else float(x.avg_price),
                }
                for x in mine
            ]
            if t is not None and t.stop_is_leg and t.stop_broker_id:
                o = self.oms.s._open.get(t.stop_broker_id) or self.oms.s._done.get(t.stop_broker_id)
                sold_q, sold_px = t.sells.get(t.stop_broker_id, ["0", ""])
                legs.append(
                    {
                        "client_order_id": None,
                        "broker_order_id": t.stop_broker_id,
                        "kind": "protect",
                        "state": "oto_leg",
                        "broker_status": o.status if o is not None else None,
                        "qty": o.qty if o is not None else t.held,
                        "filled_qty": int(sold_q),
                        "avg_price": float(sold_px) if sold_px else None,
                    }
                )
            res = self.results.get(intent_id)
            if t is not None and res is not None and res.status == "unknown" and self._entry_known(t):
                res = None  # unknown at first, bought as is known since: told as after a restart, which keeps no answer (KO-1)
            if doc["kind"] == "protect":
                res = self._move_end(intent_id) or res
            sold = sum(x["filled_qty"] for x in legs if x["kind"] in ("exit", "flatten", "protect"))
            asked = legs
            if doc["kind"] in CLOSING_KINDS:
                asked = [x for x in legs if x["kind"] in CLOSING_KINDS]
                if asked and res is not None and res.status == "refused":
                    res = Result("accepted")  # refused at first for a passing reason, then its sell went out
            return {
                "intent_id": intent_id,
                "kind": doc["kind"],
                "status": res.status if res is not None else "received",
                "codes": list(res.codes) if res is not None else [],
                "state": t.state
                if t is not None
                else (
                    "working"
                    if any(
                        not ob.legs[x["client_order_id"]].terminal
                        and not (doc["kind"] in CLOSING_KINDS and x["state"] == "absent")  # it never got there: ended
                        for x in legs
                        if x["client_order_id"]
                    )
                    else ("done" if legs else (res.status if res else "received"))
                ),
                "filled_qty": t.filled_qty if t is not None else sold,
                "avg_entry": None if t is None or t.avg_entry is None else float(t.avg_entry),
                "held": t.held if t is not None else None,
                "stop_order_id": (t.stop_broker_id or None) if t is not None else None,
                "stop_pending": self._move_pending(intent_id),
                "legs": legs,
            }

    def engine_state(self, engine: str) -> dict[str, Any]:
        """Everything an engine needs to trade without quantdesk-api: arming, kill, budget, its own positions with
        broker protection, working orders, last fills, journal and reconcile status. Numbers and codes only.

        B1: a poll holds the gateway lock for as long as its broker reads take, and an engine's client gives up on a
        read long before that. The read waits STATE_LOCK_S for the lock (one second: behind a healthy poll it has the
        lock, and the wait fits well inside every engine's read timeout). With it, the answer is built as before.
        Without it, the answer is the kept one: this engine's state as it was last built under the lock (the end of
        the last poll, or this engine's last read, whichever is later), whole, with nothing read from the state the
        lock holder is changing. Only `as_of` is new (the time of this answer); `reconcile.as_of` is still the time
        of the broker view the kept answer was built on, so the difference of the two is at least the age of what
        the engine is told. Every field of a kept answer is that old, for as long as the lock is held: `armed`,
        `kill_state`, `entries_off_codes`, the budget, `protected_at_broker`, the working orders and the fills (an
        intent taken or a fill streamed since is not in it). That is safe only because nothing is decided on it here.
        Every intent is checked again under the lock, on the gateway's own state, when it is submitted.

        G-2, when there is no kept answer to give, and the read waits for the lock as it always did:
        none was built yet; the kept answers were dropped (the arming ended or changed: a disarm, a latch, the
        owner's withdrawal read by a poll, an arming taken or restored; a poll read a kill state other than the one
        in the kept answer; a poll raised); the arming the answer was built under is over by the clock (a poll ends
        an arming only at its own end, so a poll slow before that would leave `armed: true` past `arm_expires_at`);
        or the answer was built more than KEPT_MAX_AGE_S ago (a gateway that is stuck holding its lock stops
        answering after that long, and the engine's own alarm for a gateway it cannot reach fires). So no kept
        answer says `armed: true` after the gateway knows the arming ended."""
        if not self.lock.acquire(timeout=STATE_LOCK_S):
            answer = self._kept_answer(engine)
            if answer is not None:
                return answer
            self.lock.acquire()  # nothing kept that may be given: wait, as before there was a kept state
        try:
            doc = self._engine_state(engine)
            self._keep(engine, copy.deepcopy(doc))  # the caller owns `doc`; the kept one is never handed out
            return doc
        finally:
            self.lock.release()

    def _kept_answer(self, engine: str) -> dict[str, Any] | None:
        """The kept answer for a read that does not have the lock, or None when there is none that may be given
        (`engine_state`). Nothing of the gateway's state is read here but the kept answer itself, which is never
        changed once kept, only replaced or dropped."""
        kept = self._kept.get(engine)
        if kept is None or not 0 <= self.monotonic() - kept[0] <= KEPT_MAX_AGE_S:
            return None
        now = self.now()
        if kept[2] is not None and now >= kept[2]:
            return None  # the arming it was built under is over: `_poll` ends an arming by the same comparison
        answer = {**copy.deepcopy(kept[1]), "as_of": to_utc_iso(now)}
        # last, after the clocks were read and the answer was made: the lock holder may have dropped the kept
        # answers meanwhile (a disarm drops them before it takes its own time), and then this one is not given
        return answer if self._kept.get(engine) is kept else None

    def _engine_state(self, engine: str) -> dict[str, Any]:
        with self.lock:  # re-entrant: every caller holds it already
            arm = self.arming
            kill = self.kill.reading(engine, self.market_halt)
            trades = self.oms.active(engine)
            used = sum(((t.avg_entry or t.entry_limit) * (t.held or t.qty) * t.multiplier for t in trades), Decimal(0))
            budget = arm.budget_for(engine) if arm is not None else Decimal(0)
            mine = {leg.broker_id for leg in self.oms.s.ob.legs.values() if leg.engine == engine and leg.broker_id}
            stop_ids = {t.stop_broker_id for t in trades if t.stop_broker_id}
            positions = []
            for t in trades:
                if t.held <= 0:
                    continue
                stops = self.oms.stops_resting(t, self.open_orders)
                protected = sum(o.remaining for o in stops) >= t.held
                ids = [t.stop_broker_id] if t.stop_broker_id else []  # its own stop first, listed or not
                ids += [o.id for o in stops if o.id != t.stop_broker_id][:7]  # the snapshot's contract: 8 at most
                positions.append(
                    {
                        "intent_id": t.trade_id,
                        "asset_class": str(t.asset_class),
                        "symbol": t.underlying,
                        "occ": t.symbol if t.option else None,
                        "qty": t.held,
                        "avg_price": None if t.avg_entry is None else float(t.avg_entry),
                        "stop_price": float(t.stop_price),
                        "protected_at_broker": protected,
                        "stop_order_ids": ids,
                        **self._broker_mark(t.symbol),
                    }
                )
            working = []
            for o in self.open_orders:
                if (o.id in mine or o.id in stop_ids) and statuses.can_fill(o.status):
                    cid = self.oms.s.ob.by_broker_id.get(o.id)
                    leg = self.oms.s.ob.legs.get(cid) if cid else None
                    working.append(
                        {
                            "client_order_id": cid,
                            "broker_order_id": o.id,
                            "kind": leg.kind if leg is not None else "protect",
                            "side": o.side,
                            "type": o.type,
                            "qty": o.qty,
                            "filled_qty": o.filled_qty,
                            "limit_price": None if o.limit_price is None else float(o.limit_price),
                            "stop_price": None if o.stop_price is None else float(o.stop_price),
                            "broker_status": o.status,
                        }
                    )
            fills = [
                {
                    "client_order_id": leg.cid,
                    "kind": leg.kind,
                    "filled_qty": leg.filled_qty,
                    "avg_price": float(leg.avg_price) if leg.avg_price is not None else None,
                }
                for leg in self.oms.s.ob.legs.values()
                if leg.engine == engine and leg.filled_qty
            ][-20:]
            return {
                "schema": "quantdesk-execution/engine_state@1",
                "as_of": to_utc_iso(self.now()),
                "engine": engine,
                "armed": self.armed() and budget > 0,
                "arm_expires_at": to_utc_iso(arm.expires_at) if arm is not None else None,
                "disarmed_codes": sorted(self.disarmed),
                # P-CAL 12: with the pauses, so an engine sees why its entries are refused
                "entries_off_codes": sorted(
                    {
                        *self.entries_off,
                        *(() if self._clock_fresh() else ("BROKER_CLOCK_STALE",)),
                        *(("RESULT_UNKNOWN",) if self._result_unknown() else ()),  # FP-1
                        *(("CASH_FLOWS_UNREADABLE",) if self._flows_unread else ()),  # FF-2: no limit is judged
                    }
                ),
                "broker_rejected_entries": dict(sorted(self.entry_rejects.items())),  # F4: this session, by class
                "kill_state": int(kill.state) if kill.state is not None else 0,
                "kill_unreadable": kill.unreadable,
                "budget_usd": float(budget),
                "used_usd": float(used),
                "left_usd": float(budget - used),
                "positions": positions,
                # when the broker's positions were last really read; a read that fails leaves it, as it leaves them.
                # None until this process has a good read. Not in the snapshot: its contract refuses an unknown key
                "positions_read_at": to_utc_iso(self._positions_at) if self._positions_at is not None else None,
                "working_orders": working,
                "last_fills": fills,
                "ledger_ok": self.j.healthy,
                "reconcile": self.reconcile_state(),
            }

    def _broker_mark(self, symbol: str) -> dict[str, Any]:
        """T3x: the broker's own mark for a position (`Position.current_price`) exactly as the latest good positions
        read gave it, with the time that read came back. It is not the snapshot's `mark_price` (`_mark`: the middle
        of a market-data quote, missing exactly when quotes are) and takes nothing from it.

        `_view` and `_closing_view` alone write `positions` and `_positions_at`, together and only when every read came
        back, so
        the price is never stamped with the time of a later, failed read or of this answer. The time is taken when
        the positions read returns, not at the end of the view (`last_view`): the broker clock is read in between
        and may take as long as a read is allowed. Both are null when that read did not show the position, when the
        broker gave no price, or when the price is not one (negative, not finite, or too large for the float the
        answer carries, which would leave as `Infinity` and is not JSON): never a clamp, never a zero standing in. A
        real zero is passed on. Read-only: no order decision reads this."""
        p, at = self.positions.get(symbol), self._positions_at
        px = p.current_price if p is not None else None
        if px is None or at is None or not px.is_finite() or px < 0:
            return {"broker_mark": None, "broker_mark_at": None}
        if not math.isfinite(float(px)):  # G-3: finite as a decimal, not as the float the answer carries (1E+400)
            return {"broker_mark": None, "broker_mark_at": None}
        return {"broker_mark": float(px), "broker_mark_at": to_utc_iso(at)}

    # ---- publishing to quantdesk-api (every 60 s, and after an order event: jobs.EventPublisher) --------------
    def _mark(self, trade_id: str) -> dict[str, Any]:
        m = self.oms.marks.get(trade_id)
        if m is None:
            return {"mark_price": None, "mark_at": None}
        return {"mark_price": float(max(m[0], Decimal(0))), "mark_at": to_utc_iso(m[1])}

    def gross_usd(self) -> Decimal:
        """Gross exposure over every broker position, counted as the entry guard counts it (cost basis)."""
        return sum(
            (
                abs(p.qty) * p.avg_entry_price * (100 if p.asset_class is AssetClass.OPTION else 1)
                for p in self.positions.values()
            ),
            Decimal(0),
        )

    def snapshot_doc(self) -> dict[str, Any]:
        """snapshot@2 for the console: numbers and codes only. A delivery goes out by id, never by symbol."""
        engines = []
        for e in self.engines:
            st = self._engine_state(e)  # G-2: built from the state itself, and not kept: only an engine's own read is
            engines.append(
                {
                    "engine": e,
                    "armed": st["armed"],
                    "kill_state": st["kill_state"] or 0,
                    "budget_usd": st["budget_usd"],
                    "used_usd": st["used_usd"],
                    "left_usd": st["left_usd"],
                    "latches": [c.split(":")[0].upper()[:32] for c in self.latches.active(self.ny_date(), e)],
                    "entries_off_codes": _codes(st["entries_off_codes"]),
                    "disarmed_codes": _codes(st["disarmed_codes"]),
                    "positions": [
                        {
                            **{
                                k: p[k]
                                for k in (
                                    "asset_class",
                                    "symbol",
                                    "occ",
                                    "qty",
                                    "avg_price",
                                    "protected_at_broker",
                                    "stop_order_ids",
                                )
                            },
                            **self._mark(p["intent_id"]),
                        }
                        for p in st["positions"]
                    ],
                    "working_orders": [
                        {
                            k: w[k]
                            for k in (
                                "client_order_id",
                                "broker_order_id",
                                "kind",
                                "side",
                                "type",
                                "qty",
                                "limit_price",
                                "stop_price",
                                "broker_status",
                            )
                        }
                        for w in st["working_orders"]
                        if w["client_order_id"] is not None and w["type"] in ("limit", "stop_limit", "stop", "market")
                    ],
                    "health": {
                        "status": "ok" if st["ledger_ok"] and st["reconcile"]["clean"] else "degraded",
                        "codes": sorted(set(st["reconcile"]["codes"]))[:32],
                    },
                    "slo": self.slo(e),
                }
            )
        kill = max((x["kill_state"] for x in engines), default=0)
        return {
            "schema": "quantdesk/snapshot@2",
            "env": self.env.value,
            "as_of": to_utc_iso(self.now()),
            "account_ref": self.account_ref,
            "armed": self.armed(),
            "arm_expires_at": to_utc_iso(self.arming.expires_at) if self.arming is not None else None,
            "kill_state": kill,
            "engines": engines,
            "gross_usd": float(self.gross_usd()),
            "broker_position_count": sum(1 for p in self.positions.values() if p.qty != 0),
            "deliveries": deliveries.public(deliveries.load(self.data_dir)),
        }

    def slo(self, engine: str) -> dict[str, float | None]:
        """The four SLO numbers the console shows for one engine (snapshot@2 `slo`). Each is null until there is
        something to measure, and every number is clamped into the contract's range [0, 1e9]:

            order_ack_p95_ms  95th percentile, over today's legs of the engine, of sent -> the broker's first answer
                              (the outbox's `sent_at` and `acked_at`; a send whose answer was lost is left out)
            quote_age_ms      the age of the quote the engine's last entry was checked on, at that moment; null once
                              that check is older than QUOTE_AGE_HOLD_S (it would look live while it is not)
            journal_lag_ms    the journal's write time for the engine's records (p95 of the last 100), or the age
                              of the oldest of them still waiting in the backlog after a journal failure
            heartbeat_age_s   seconds since the engine's last heartbeat
        Only the quote-age capture runs inside an entry (the same `now - quote.ts` the quote guard computes); everything
        else here runs from the publish loop, which swallows its own errors and never reaches the send path."""

        def clamp(x: float | None) -> float | None:
            return None if x is None else round(min(max(x, 0.0), 1e9), 3)

        today = self.ny_date()
        acks = [
            (leg.acked_at - leg.sent_at).total_seconds() * 1000
            for leg in self.oms.s.ob.legs.values()
            if leg.engine == engine
            and leg.acked_at is not None
            and not leg.ack_unmeasured
            and leg.sent_at.astimezone(self.ny_now().tzinfo).date() == today
        ]
        return {
            "order_ack_p95_ms": clamp(p95(acks)),
            "journal_lag_ms": clamp(self.j.lag_ms(engine, self.now())),
            "quote_age_ms": clamp(self._quote_age_ms(engine)),
            "heartbeat_age_s": clamp(self.hb.age_s(engine)),
        }

    def _quote_age_ms(self, engine: str) -> float | None:
        got = self._quote_age.get(engine)
        if got is None or (self.now() - got[1]).total_seconds() > QUOTE_AGE_HOLD_S:
            return None
        return got[0]

    def new_order_events(self, limit: int = 500) -> list[dict[str, Any]]:
        """The oldest `limit` order events journalled and not yet published (`mark_published` takes them off).

        The journal file is read a part at a time and each byte once (`outbox.journal.Tail`): only the lines written
        since the last read, their chain checked against the last line read before. While the journal's seq is what
        it was at the last read to the end, the file is not opened. A read stops as soon as `limit` events wait, so
        after a restart (the place starts at the first line again) no read is longer than `TAIL_BYTES`. A journal
        that started with a broken chain is never written by this process: its readable lines are read once.
        Raises when the new part cannot be read or does not continue the chain; nothing is skipped."""
        with self._events_mu:
            while len(self._events) < limit:
                seq = self.j.seq  # before the read: a line written during it is found by the next one
                if self._tail_seq >= 0 and (self.j.problems or (seq == self._tail_seq and not self.j.read_only)):
                    break
                if self.j.problems:
                    new, done = list(enumerate(self.j.records())), True
                else:
                    new = self._tail.read()
                    done = not self._tail.more
                for line, r in new:
                    if r.get("schema") == "quantdesk/order_event@1":
                        self._events.append((line, {k: v for k, v in r.items() if k != ledger.CHAIN_KEY}))
                if done:
                    self._tail_seq = seq
                    break
            return [e for _, e in itertools.islice(self._events, limit)]

    def mark_published(self, events: list[dict[str, Any]]) -> None:
        """Take exactly these events off the waiting ones: the objects `new_order_events` returned, whatever their
        `seq` says. An event is one journal line; two lines may carry one seq (a journal written before the
        recovery gave each backlogged event its own), and neither is passed by when the other is marked."""
        gone = {id(e) for e in events}
        with self._events_mu:
            self._events = collections.deque(x for x in self._events if id(x[1]) not in gone)

    def feed_page(self, code: str) -> None:
        """A page about the order-event feed to the api (`FEED_PAGES`), once per New York day."""
        with self.lock:
            self._page_once(code)

    def reconcile_state(self) -> dict[str, Any]:
        """`as_of`: the time of the broker view the last reconcile judged, not that of a later view a poll read and did
        not come to reconcile (BG-6). Read first: this may be asked in the middle of a poll."""
        at = self._reconciled_view
        return {
            "clean": self.reconcile_clean,
            "codes": list(self.reconcile_codes),
            "as_of": to_utc_iso(at) if at is not None else None,
        }

    # ---- health --------------------------------------------------------------------------------------------------
    def health_doc(self, version: str) -> dict[str, Any]:
        with self.lock:
            ts = to_utc_iso(self.now())
            checks = [
                ("journal", self.j.healthy, "JOURNAL_FAILURE"),
                ("broker_view", self.view_fresh(), "BROKER_VIEW_STALE"),
                ("reconcile", self.reconcile_clean, "RECONCILE_UNCLEAN"),
                ("lease", self.lease.held(), "LEASE_NOT_HELD"),  # no store read under the lock (O2 review)
                ("stream", self.stream_healthy, "STREAM_DOWN_POLLING"),
                ("calendar", self._calendar_ok(), "CALENDAR_NOT_COVERED"),
                ("calendar_fresh", self._calendar_fresh(), "CALENDAR_STALE"),  # arming and 09:20 only (see there)
                ("broker_clock", self._clock_fresh(), "BROKER_CLOCK_STALE"),
                # W2/W3: no entry while a page may not reach the owner (PAGER_UNAVAILABLE named first when both hold)
                ("pager", not self.entries_off & set(PAGER_CODES), _pager_code(self.entries_off)),
            ]
            status = "ok" if all(ok for _, ok, _ in checks) else "degraded"
            if not self.j.healthy:
                status = "down"
            return {
                "schema": "quantdesk/health@1",
                "service": "execution",
                "version": version,
                "contracts_sha256": _bundle(),
                "status": status,
                "checks": [
                    {"name": n, "status": "ok" if ok else "degraded", "code": None if ok else c, "observed_at": ts}
                    for n, ok, c in checks
                ],
                "ts": ts,
            }


def _pager_code(off: set[str]) -> str:
    return "PAGER_UNAVAILABLE" if "PAGER_UNAVAILABLE" in off else "PAGE_LOST"


def _codes(xs: Any) -> list[str]:
    """Reason codes as the snapshot contract takes them ([A-Z0-9_]{2,32}); anything else is rewritten, never dropped."""
    out = set()
    for x in xs:
        c = re.sub(r"[^A-Z0-9_]", "_", str(x).upper())[:32]
        out.add(c if len(c) >= 2 else "UNKNOWN")
    return sorted(out)[:32]


def _bundle() -> str | None:
    try:
        return contracts.assert_lock()
    except FailClosedError:
        return None


def vendored_dir() -> Path:
    """The vendored bundle: inside the wheel as `_contracts`, or the repository's `contracts/` in a checkout."""
    here = Path(__file__).resolve().parent
    for c in (here / "_contracts", here.parent.parent / "contracts"):
        if (c / contracts.LOCK_NAME).is_file():
            return c
    return here / "_contracts"


def _contracts_ok() -> bool:
    """Core's bundle matches its lock, and (in a source checkout or the image) the vendored copy matches core's."""
    try:
        digest = contracts.assert_lock()
    except FailClosedError:
        return False
    v = vendored_dir()
    if v.is_dir():
        try:
            return contracts.assert_lock(v) == digest
        except FailClosedError:
            return False
    return True


__all__ = ["Gateway", "MarketView", "PagerUnavailable", "Result", "StopLoss"]
