"""Was the automatic night clean? Judged once, by the end-of-day reconcile job, while the first night is pending.

Each clause has ONE durable source, and a source that cannot be read gives "not clean":

    flat               the job's own read of the broker's positions (every quantity zero)
    reconcile clean    the job's own result (exactly True)
    stop before exit   the journal's order rows: for every trade with an exit or flatten sent today, a `protected`
                       (or `rerested`) row of that trade earlier in the journal, with a time not after the send.
                       The gateway writes `protected` when it has SEEN the stop resting at the broker, which is
                       never before the broker accepted it: so the row is later than the broker's own
                       acknowledgement, and "row before the send" is the stricter test
    no disarm          the journal's control rows: no `disarm` dated today (New York); a time that cannot be read
                       counts as today. Every one is a stop of this service's own, whatever its reason; the owner's at the
                       console leaves no row (below)
    no stop missing    the journal's order rows: no `protect_missing` dated today (the broker ended a stop that this
                       service still needed)
    no kill, no stop   the suspended marker, and `suspended` in the night's record: a stop from the take to this
                       judgement stays there whatever ended the marker since (a new yes, the owner's own removal).
                       A kill is not a journal row in this service; the serving process writes the marker when the
                       kill folder shows a kill or changed, and at every other stop
    no lost page       no page of THIS service known lost today: its page ledger, the gateway's held loss and
                       the priority-5 markers in its two spools (`own_pages_lost`, which says what it cannot
                       see). True is a loss, None ("not known": a file or folder could not be read) is not clean

HELD. A clean first night has no disarm of the owner's either. That is his act and no fault: the night does not pass, the
one-contract test goes on, and no marker is written and nothing is paged. Three sources:

    he disarmed        `owner_disarmed` in the night's record: the api ended the arming before its time: the owner's
                       disarm or his kill (a night with a kill is not clean either: the marker says `KILL`)
    not known          the night's record does not say that the api served the arming up to its end (`seen_out`): the api
                       could not be read then, so he may have disarmed
    result unknown     a trade of today sold lots and the broker has not told for how much (`Trade.result_unknown`, the job's
                       own read of the trades): no fault of this service, and no night to pass on (FP-1)

A switch-off of the standing yes after the noted take is no disarm: the api goes on serving the arming. A fault outranks
all of it.

A trade, for "clean with a trade": an engine's entry dated today with a fill of at least one, sent under the automatic
arming this night's record names. A trade under the owner's own arming, before it or after it was withdrawn, passes
nothing.

A night is judged when it is over: at or after that day's close by the calendar (a half day's too; with no calendar at
or after 16:00 New York). The job run by hand before that judges nothing and writes nothing, no marker either. A record
still in force after the close was not seen to its end by the gateway: not clean.

`settle_night` is what the job calls. It judges only when tonight's record shows an automatic arming that was in
force today (or cannot be read) and the first night is still pending. Clean with a trade: `passed`. Clean with no
trade, or held: nothing changes. Not clean: the suspended marker. A write that fails is told to the caller.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from quantdesk_core.clock import ET, REGULAR_CLOSE, ClockError, parse_ts
from quantdesk_core.ids import CLIENT_ORDER_ID_RE, IdError, parse_intent_id

from quantdesk_execution.auto_arm import first_night, marker, night
from quantdesk_execution.auto_arm.take import ACTOR

NOT_CLEAN: Final = "AUTO_NIGHT_NOT_CLEAN"
ORDER: Final = "quantdesk/order_event@1"
CONTROL: Final = "quantdesk/control@1"
OWN_ENGINE: Final = "execution"  # the gateway's own trades (a delivery it protects): never an engine's entry
HIS: Final = "OWNER_DISARMED"
NOT_SEEN: Final = "NOT_SEEN_TO_ITS_END"
RESULT_UNKNOWN: Final = "RESULT_UNKNOWN"
MISSING: Final = "protect_missing"
RESTING: Final = ("protected", "rerested")
FILLS: Final = ("fill", "partial_fill")
EXITS: Final = ("x", "f")  # the client order id's leg letter: exit, flatten


@dataclass(frozen=True)
class Verdict:
    clean: bool  # no fault
    traded: bool
    reasons: tuple[str, ...]
    held: tuple[str, ...] = ()  # why it does not pass all the same: see HELD


@dataclass(frozen=True)
class Outcome:
    """`judged`: tonight was an automatic night under the first-night rule. `written`: every file the verdict
    called for was written (True when it called for none)."""

    judged: bool
    verdict: Verdict | None
    written: bool


class _Unreadable(Exception):
    pass


def _ny_day(value: object) -> dt.date:
    try:
        return parse_ts(value).astimezone(ET).date()  # type: ignore[arg-type]
    except (ClockError, TypeError, ValueError) as e:
        raise _Unreadable from e


def _orders(records: Sequence[object], day: dt.date, issued_at: object) -> tuple[bool, bool, bool]:
    """(a stop was seen resting before every exit sent today, no stop was found missing today, an engine's entry of
    today filled that was sent under the automatic arming issued at `issued_at`). The arming in force at a row is the
    journal's last `arm` row before it."""
    automatic = False
    under: dict[str, bool] = {}  # trade -> its entry's first row came under that arming
    resting: dict[str, dt.datetime] = {}  # trade -> the time of its first `protected` row so far
    ok, kept, traded = True, True, False
    for r in records:
        if not isinstance(r, Mapping):
            raise _Unreadable
        if r.get("schema") == CONTROL and r.get("type") == "arm":
            automatic = r.get("actor") == ACTOR and isinstance(issued_at, str) and r.get("issued_at") == issued_at
        if r.get("schema") != ORDER:
            continue
        tid, event, cid = r.get("intent_id"), r.get("event"), r.get("client_order_id")
        if not isinstance(tid, str) or not isinstance(event, str):
            raise _Unreadable
        try:
            engine, dated, _ = parse_intent_id(tid)
            at = parse_ts(r.get("ts"))  # type: ignore[arg-type]
        except (IdError, ClockError, TypeError, ValueError) as e:
            raise _Unreadable from e
        leg = None
        if cid is not None:
            m = CLIENT_ORDER_ID_RE.fullmatch(cid) if isinstance(cid, str) else None
            if m is None:
                raise _Unreadable
            leg = m.group(2)
        if leg == "e":
            under.setdefault(tid, automatic)
        if event in RESTING:
            resting.setdefault(tid, at)
        elif event == MISSING:
            kept = kept and at.astimezone(ET).date() != day
        elif event == "sent" and leg in EXITS and at.astimezone(ET).date() == day:
            seen = resting.get(tid)
            ok = ok and seen is not None and seen <= at
        elif event in FILLS and leg == "e" and dated == day and engine != OWN_ENGINE:
            qty = r.get("qty_filled")
            traded = traded or (under[tid] and isinstance(qty, int) and not isinstance(qty, bool) and qty >= 1)
    return ok, kept, traded


def _disarmed(records: Sequence[object], day: dt.date) -> bool:
    for r in records:
        if isinstance(r, Mapping) and r.get("schema") == CONTROL and r.get("type") == "disarm":
            try:
                if _ny_day(r.get("ts")) == day:
                    return True
            except _Unreadable:
                return True
    return False


def judge(
    day: dt.date,
    *,
    positions: Sequence[Any] | None,
    reconcile_ok: object,
    journal_ok: object,
    records: Sequence[object] | None,
    suspended: object,
    lost_page: object,
    issued_at: object,
    seen_out: object,
    owner_disarmed: object,
    result_unknown: object = False,
) -> Verdict:
    """The verdict for `day`. `positions` None: the broker could not be read. `records`: the journal's rows, None
    when they could not be read. `suspended`: the marker is there or cannot be read, or a stop came in the night. `lost_page`: True, False, or
    None for "not known". Only exactly True and exactly False are answers.
    `issued_at`: the arming this chain took tonight, as its record names it; None when it took none.
    `seen_out`: the api was seen to serve it up to its end. `owner_disarmed`: it was seen to end it before:
    the owner's disarm or his kill. `result_unknown`: a trade of the day was sold for a price that is not known."""
    why: list[str] = []
    if positions is None:
        why.append("POSITIONS_UNREADABLE")
    elif any(getattr(p, "qty", None) != 0 for p in positions):
        why.append("NOT_FLAT")
    if reconcile_ok is not True:
        why.append("RECONCILE_NOT_CLEAN")
    traded = False
    if journal_ok is not True or records is None:
        why.append("JOURNAL_UNREADABLE")
    else:
        try:
            stops_ok, kept, traded = _orders(records, day, issued_at)
        except _Unreadable:
            why.append("JOURNAL_UNREADABLE")
        else:
            if not stops_ok:
                why.append("STOP_NOT_BEFORE_EXIT")
            if not kept:
                why.append("PROTECT_MISSING")
        if _disarmed(records, day):
            why.append("DISARMED")
    if suspended is not False:
        why.append("SUSPENDED")
    if lost_page is True:
        why.append("PAGE_LOST")
    elif lost_page is not False:
        why.append("PAGE_LOSS_NOT_KNOWN")
    held = (HIS,) if owner_disarmed is not False else (NOT_SEEN,) if seen_out is not True else ()
    if result_unknown is not False:
        held = (*held, RESULT_UNKNOWN)
    return Verdict(not why, traded, tuple(why), held)


def own_pages_lost(data_dir: Path, day: dt.date) -> bool | None:
    """ "No lost page", as far as this service can know it: what its own files say about `day`. True when a
    priority-5 page was lost or is still spooled, False when none is known lost, None when a file or a folder could
    not be read (which is not clean).

    It reads the page ledger (`pages.jsonl`: a `lost` line dated `day`), the held loss (`page-lost.json` for `day`)
    and the priority-5 markers raised on `day` and still in either spool (`alerts` and `alerts-jobs`). A file that is
    not there, in a folder that could be listed, is no loss. What is dated another day says nothing about `day`; a line
    or a marker that cannot be dated may be of `day`, unless a line of an earlier day comes after it.

    It CANNOT see: a page of the api or of the host (their own records, in their own services); whether a page the
    pager took was delivered to a phone (the ledger says queued, not read); a loss whose ledger line could not be
    written; and the loss of a page the end-of-day job itself sends after this is read (the job learns of it only
    when it closes its pager, at its exit). So the answer False is "none known lost", never "none lost"."""
    try:
        names = _names(data_dir)  # no folder, or one that cannot be listed, proves nothing
        if "page-lost.json" in names:
            doc = json.loads((data_dir / "page-lost.json").read_text(encoding="utf-8"))
            if dt.date.fromisoformat(doc["ny_date"]) == day:
                return True
        for root in ("alerts", "alerts-jobs"):
            if root in names and _spooled(data_dir / root, day):
                return True
        if "pages.jsonl" not in names:
            return False
        return _ledger_lost((data_dir / "pages.jsonl").read_bytes(), day)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, _Unreadable):
        return None


def _ledger_lost(raw: bytes, day: dt.date) -> bool | None:
    """The ledger's word for `day`: True, a line says lost; None, a line that may be `day`'s cannot be read. The file is
    only ever added to: what stands before a line of an earlier day is of that day or older, readable or not."""
    lines = raw.split(b"\n")
    if not lines[-1]:
        lines.pop()  # the end of the last whole line
    unread = False
    for line in lines:
        try:
            row = json.loads(line.decode("utf-8"))
            at = _ny_day(row["ts"])
            if at < day:
                unread = False
            elif row["event"] == "lost" and at == day:
                return True
        except (ValueError, KeyError, TypeError, RecursionError, _Unreadable):
            unread = True
    return None if unread else False


def _spooled(root: Path, day: dt.date) -> bool:
    """A priority-5 page raised on `day` still waits in this alerts root's spool. Raises when a folder cannot be listed or
    a page's time cannot be read."""
    if "spool" not in _names(root) or ".p5" not in _names(root / "spool"):
        return False
    folder = root / "spool" / ".p5"
    days = set()
    for name in sorted(n for n in _names(folder) if n.endswith(".json")):
        try:
            raised = json.loads((folder / name).read_text(encoding="utf-8"))["raised"]  # seconds, by the pager
        except FileNotFoundError:
            continue  # sent since the folder was listed
        if isinstance(raised, bool) or not isinstance(raised, int | float):
            raise _Unreadable
        days.add(dt.datetime.fromtimestamp(raised, ET).date())
    return day in days


def _names(folder: Path) -> set[str]:
    """What the folder holds. Raises OSError when it is not there or cannot be listed."""
    return {f.name for f in folder.iterdir()}


def due(data_dir: Path, day: dt.date) -> bool:
    """Tonight is to be judged: the first night is pending, and tonight's record shows an automatic arming that was in
    force on `day`, or cannot be read. When: `over`."""
    n = night.read(data_dir)
    in_force = n.ny_date == day.isoformat() and n.status in (night.JUDGING, night.TAKEN, night.ENDED)
    return (n.status == night.UNREADABLE or in_force) and first_night.pending(data_dir)


def over(day: dt.date, now: dt.datetime, close: dt.datetime | None) -> bool:
    """`day`'s session is over. `close`: its close by the calendar; None (no calendar, or no session in it) is 16:00."""
    return now >= (close if close is not None else dt.datetime.combine(day, REGULAR_CLOSE, tzinfo=ET))


def settle_night(
    data_dir: Path,
    day: dt.date,
    now: dt.datetime,
    *,
    positions: Sequence[Any] | None,
    reconcile_ok: object,
    journal_ok: object,
    records: Sequence[object] | None,
    lost_page: object,
    close: dt.datetime | None,
    result_unknown: object = False,
) -> Outcome:
    """Judge tonight and write what the verdict calls for. `close`: see `over`. Never raises."""
    if not due(data_dir, day) or not over(day, now, close):
        return Outcome(False, None, True)
    n = night.read(data_dir)
    unreadable = n.status == night.UNREADABLE
    v = judge(
        day,
        positions=positions,
        reconcile_ok=reconcile_ok,
        journal_ok=journal_ok,
        records=records,
        suspended=marker.read(data_dir).present or n.suspended,
        lost_page=lost_page,
        issued_at=n.issued_at if n.status in (night.TAKEN, night.ENDED) else None,
        seen_out=n.seen_out,
        owner_disarmed=n.owner_disarmed,
        result_unknown=result_unknown,
    )
    if unreadable:
        v = Verdict(False, v.traded, (*v.reasons, "NIGHT_UNREADABLE"), v.held)
    elif n.in_force:
        v = Verdict(False, v.traded, (*v.reasons, "NIGHT_NOT_ENDED"), v.held)
    try:
        if not v.clean:
            marker.write(data_dir, NOT_CLEAN, now)
            return Outcome(True, v, marker.read(data_dir).present)
        if v.traded and not v.held:
            first_night.write(data_dir, first_night.PASSED, now, day)
    except (OSError, ValueError):
        return Outcome(True, v, False)
    return Outcome(True, v, True)
