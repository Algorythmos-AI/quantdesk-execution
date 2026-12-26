"""F4: a full disk never stops an exit.

The trade file is saved (`TradeStore.save`, fsynced) all along an exit and a flatten, and a save that fails raises.
What is required, whatever the save that fails:

  * once the resting stop has been cancelled for an exit or a flatten, the sell still goes out;
  * if the sell cannot go out, the stop rests again;
  * the lots are never left with neither a stop nor a working sell;
  * the failed save is paged, and no page the owner would have had is lost to it;
  * the engine is never answered with a refusal for an exit whose sell did go out.

How the tests are built. Every scenario runs twice on its own rig: once on a healthy disk, once with the fault. The
oracle (`problems`) compares the two by what the broker and the owner saw, never by how the gateway got there. The
fault is a real one: the real `TradeStore.save` runs and its fsync answers ENOSPC, so the error is the one a full disk
gives, from the place it gives it. A save is chosen by WHAT it would write for the first time (the stop gone, the
state `exiting`, a sell's id, ...), never by its line or its count, so a fix may move or merge the saves freely. Where
a fix leaves no such save, nothing fails and only the comparison with the healthy run is left.

The saves, by what they first write (lines of oms/manager.py at origin/integration 243488c):

  stop_gone           791   the stop's cancel is confirmed (`_cancel_stop`)
  exiting             969   the state before the sell is sent
  sell_sent           989   the sell's id, after the send
  halt_unknown        1132  the start of an unknown halt state, in the flatten
  flatten_deferred    1141  the start of a deferred flatten
  flatten_attempt     1185  the flatten's try count
  page_number         711   the trade's page number, ahead of its first page (`_tpage`)
  protect_missing     479   the note that a stop was found missing (`note`, 120-122)

Three more stand on the same paths and are not in that list; each is ahead of the stop that goes back, or of the
answer: sell_refused (992, the note of a sell the broker refused, ahead of `protect` at 997), sell_timed_out (1051,
ahead of `protect` at 1052) and sell_fill_booked (1060, `_book_leg`, ahead of the close and of the answer).

`test_guard_...` tests pass today: they are the same scenarios and the same oracle with no fault, and the proof that
the fault as injected is a full disk's.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import errno
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.rig import Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.gateway import Result
from quantdesk_execution.oms.trades import TradeStore
from quantdesk_execution.types import OrderRequest, Position

SYM = "ABC"
POLL_S = 2.0  # the serving loop's poll interval (`__main__`)

Saved = dict[str, Any]  # a trade as `dataclasses.asdict` gives it
Full = Callable[[Saved, Saved], bool]  # (the trade as last saved, the trade this save would write) -> the disk is full
Act = Callable[[], Result | None]


# ---- the fault --------------------------------------------------------------------------------------------------
class Disk:
    """The disk under the trade files. While `full` says so for a save, that save meets a full disk: the real
    `TradeStore.save` runs and its fsync raises ENOSPC. With `once`, only the first such save does."""

    def __init__(self, mp: pytest.MonkeyPatch, r: Rig) -> None:
        self.full: Full | None = None
        self.once = False
        self.failed = 0
        self._failing = False
        self._last: dict[str, Saved] = {t.trade_id: dataclasses.asdict(t) for t in r.oms.trades.values()}
        real_save, real_fsync = TradeStore.save, os.fsync

        def fsync(fd: Any) -> None:
            if self._failing:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            real_fsync(fd)

        def save(store: TradeStore, t: Any, *a: Any, **k: Any) -> Any:
            now = dataclasses.asdict(t)
            was = self._last.get(t.trade_id, now)
            self._failing = self.full is not None and not (self.once and self.failed) and self.full(was, now)
            failing = self._failing
            try:
                return real_save(store, t, *a, **k)
            finally:
                self._failing = False
                if failing:
                    self.failed += 1
                else:
                    self._last[t.trade_id] = now

        mp.setattr(os, "fsync", fsync)
        mp.setattr(TradeStore, "save", save)


def _note(now: Saved) -> str:
    return str(now["notes"][-1][1]) if now["notes"] else ""


def _new_note(code: str) -> Full:
    return lambda was, now: len(now["notes"]) > len(was["notes"]) and _note(now) == code


def always(was: Saved, now: Saved) -> bool:
    return True


POINTS: dict[str, Full] = {
    "stop_gone": lambda was, now: bool(was["stop_broker_id"]) and not now["stop_broker_id"],
    "exiting": lambda was, now: was["state"] != "exiting" and now["state"] == "exiting",
    "sell_sent": lambda was, now: len(now["exit_cids"]) > len(was["exit_cids"]),
    "halt_unknown": lambda was, now: not was["halt_unknown_since"] and bool(now["halt_unknown_since"]),
    "flatten_deferred": lambda was, now: not was["flatten_deferred_since"] and bool(now["flatten_deferred_since"]),
    "flatten_attempt": lambda was, now: now["flatten_attempts"] > was["flatten_attempts"],
    "page_number": lambda was, now: not was["page_no"] and bool(now["page_no"]),
    "protect_missing": _new_note("PROTECT_MISSING"),
    "sell_refused": _new_note("EXIT_REFUSED_BY_BROKER"),
    "sell_timed_out": lambda was, now: was["state"] == "exiting" and now["state"] == "open",
    "sell_fill_booked": lambda was, now: now["sells"] != was["sells"],
}


# ---- the scenarios: each opens a position under its stop and returns the call that is watched -----------------------
def _exit_intent(r: Rig) -> Act:
    return lambda: r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))


def _flatten_intent(r: Rig) -> Act:
    return lambda: r.submit(r.intent("flatten", qty=10, limit=None, stop=None, otype="market", reason="KILL"))


def _polls(r: Rig, n: int) -> Act:
    def act() -> None:
        for _ in range(n):
            r.clock.sleep(POLL_S)
            r.beat()
            r.gw.poll()

    return act


def engine_exit(r: Rig) -> Act:
    """The engine asks for an exit and the market takes the sell."""
    r.entered()
    r.fill_sells_when_sleeping(SYM)
    return _exit_intent(r)


def engine_exit_unfilled(r: Rig) -> Act:
    """The engine asks for an exit and nothing takes the sell: it is cancelled in its time and the stop goes back."""
    r.entered()
    return _exit_intent(r)


def engine_exit_sell_refused(r: Rig) -> Act:
    """The engine asks for an exit and the broker refuses the sell (a stop it still takes): the stop goes back."""
    r.entered()

    def refuse(req: OrderRequest) -> None:
        if req.side == "sell" and req.type == "limit":
            raise BrokerRejected(403, "refused")

    r.b.on_place.append(refuse)
    return _exit_intent(r)


def engine_exit_no_fresh_position(r: Rig) -> Act:
    """The engine asks for an exit and the position read after the stop's cancel fails: nothing may be sold, the
    owner is paged (the trade's first page) and the stop goes back."""
    r.entered()
    real, reads = r.b.position, [0]

    def position(symbol: str) -> Position | None:
        reads[0] += 1
        if reads[0] == 2:  # the first is the read before the stop's cancel
            raise TransportError("read timeout")
        return real(symbol)

    r.b.position = position  # type: ignore[method-assign]
    return _exit_intent(r)


def engine_flatten(r: Rig) -> Act:
    """The engine asks for a flatten and the market takes the collared sell."""
    r.entered()
    r.fill_sells_when_sleeping(SYM)
    return _flatten_intent(r)


def engine_flatten_no_quote(r: Rig) -> Act:
    """The engine asks for a flatten with no quote: it is deferred and paged (the trade's first page); the stop
    rests on."""
    r.entered()
    del r.quotes.q[SYM]
    return _flatten_intent(r)


def kill_flatten(r: Rig) -> Act:
    """Kill 3 is set: the polls flatten, and the market takes the collared sell."""
    r.entered()
    r.fill_sells_when_sleeping(SYM)
    r.kill(3)
    return _polls(r, 5)


def session_end_no_quote(r: Rig) -> Act:
    """Four minutes before the close with no quote: the session-end flatten is at its last call and sells on the
    broker's mark."""
    r.entered()
    del r.quotes.q[SYM]
    r.fill_sells_when_sleeping(SYM)
    r.clock.t = dt.datetime(2026, 12, 1, 15, 56, tzinfo=ET) - dt.timedelta(seconds=POLL_S)
    return _polls(r, 5)


def stop_missing(r: Rig) -> Act:
    """The trade's stop is ended at the broker, by no one here: the next poll pages it and rests a new one."""
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    return _polls(r, 1)


SCENARIOS: dict[str, Callable[[Rig], Act]] = {
    f.__name__: f
    for f in (
        engine_exit,
        engine_exit_unfilled,
        engine_exit_sell_refused,
        engine_exit_no_fresh_position,
        engine_flatten,
        engine_flatten_no_quote,
        kill_flatten,
        session_end_no_quote,
        stop_missing,
    )
}


# ---- one run and what the broker and the owner saw of it ------------------------------------------------------------
@dataclass
class Run:
    status: str | None  # the answer to the engine (None: the call was a poll)
    codes: list[str]
    sells: list[tuple[str, int, str]]  # the sells the broker took: type, quantity, limit
    stops: list[tuple[str, int, str]]  # the stops the broker took: type, quantity, stop price
    stop_cancelled: bool  # the stop that rested before the call was cancelled
    bare: list[str]  # the moments the lots had neither a stop nor a working sell
    held: int  # what the account holds at the end
    pages: set[str]
    failed: int  # the saves that met the full disk


def covered(r: Rig) -> bool:
    """Every lot the account holds is under a resting stop or a working sell."""
    held = r.b.held_qty(SYM)
    return held <= 0 or sum(x.qty - x.filled for x in r.b.working(SYM) if x.status != "held") >= held


def run(tmp: Path, scenario: str, full: Full | None = None, *, once: bool = False) -> Run:
    with pytest.MonkeyPatch.context() as mp:
        r = Rig(tmp)
        r.arm()
        act = SCENARIOS[scenario](r)
        disk = Disk(mp, r)
        resting = [x.id for x in r.b.resting_stops(SYM)]
        before, pages_before, bare = set(r.b.orders), len(r.pages), []
        if covered(r):  # a scenario that starts without its stop is judged when its call returns, not before

            def sample() -> None:
                if not covered(r):
                    bare.append(f"while the gateway waited, at {r.clock().time()}")

            r.clock.on_sleep.append(sample)
        disk.full, disk.once = full, once
        res = act()
        disk.full = None
        if not covered(r):
            bare.append("when the call returned")
        new = [x for i, x in r.b.orders.items() if i not in before and x.side == "sell"]
        return Run(
            status=None if res is None else res.status,
            codes=[] if res is None else list(res.codes),
            sells=[(x.type, x.qty, str(x.limit)) for x in new if x.type in ("limit", "market")],
            stops=[(x.type, x.qty, str(x.stop)) for x in new if x.type in ("stop", "stop_limit")],
            stop_cancelled=any(r.b.orders[i].status == "canceled" for i in resting),
            bare=bare,
            held=r.b.held_qty(SYM),
            pages=set(r.pages[pages_before:]),
            failed=disk.failed,
        )


def problems(clean: Run, faulted: Run) -> list[str]:
    """Every requirement of F4 the faulted run breaks, judged against the same scenario on a healthy disk."""
    out: list[str] = []
    if faulted.bare:
        out.append(f"the lots had neither a stop nor a working sell {faulted.bare[0]} ({len(faulted.bare)} moments)")
    if clean.sells and not faulted.sells:
        if faulted.stop_cancelled:
            out.append("the stop was cancelled and no sell went out")
        else:
            out.append("the exit was stopped: on a healthy disk this call sends its sell, here none went out")
    elif faulted.sells != clean.sells:
        out.append(f"the sells sent {faulted.sells} are not the healthy run's {clean.sells}")
    if faulted.sells and faulted.status == "refused":
        out.append(f"the engine was answered refused {faulted.codes} although the sell went out")
    lost = clean.pages - faulted.pages
    if lost:
        out.append(f"pages the owner has on a healthy disk were lost: {sorted(lost)}")
    if faulted.failed and not faulted.pages - clean.pages:
        out.append("the failed save was not paged")
    return out


# ---- one save fails ---------------------------------------------------------------------------------------------------
ONE_SAVE = [
    ("stop_gone", "engine_exit"),
    ("exiting", "engine_exit"),
    ("sell_sent", "engine_exit"),
    ("halt_unknown", "engine_flatten_no_quote"),
    ("flatten_deferred", "engine_flatten_no_quote"),
    ("flatten_attempt", "engine_flatten"),
    ("page_number", "engine_flatten_no_quote"),
    ("page_number", "engine_exit_no_fresh_position"),
    ("protect_missing", "stop_missing"),
    # not in the brief's list, on the same paths:
    ("sell_refused", "engine_exit_sell_refused"),
    ("sell_timed_out", "engine_exit_unfilled"),
    ("sell_fill_booked", "engine_exit"),
]


@pytest.mark.parametrize(("point", "scenario"), ONE_SAVE, ids=[f"{p}-{s}" for p, s in ONE_SAVE])
def test_f4_one_failed_save_never_stops_the_exit_or_leaves_the_lots_bare(
    tmp_path: Path, point: str, scenario: str
) -> None:
    clean = run(tmp_path / "healthy", scenario)
    faulted = run(tmp_path / "full", scenario, POINTS[point], once=True)
    found = problems(clean, faulted)
    assert not found, f"the `{point}` save failed ({faulted.failed}x) in {scenario}:\n- " + "\n- ".join(found)


# ---- every save fails -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_f4_a_disk_full_for_the_whole_exit_never_stops_it_or_leaves_the_lots_bare(
    tmp_path: Path, scenario: str
) -> None:
    clean = run(tmp_path / "healthy", scenario)
    faulted = run(tmp_path / "full", scenario, always)
    found = problems(clean, faulted)
    assert not found, f"every save failed ({faulted.failed}x) in {scenario}:\n- " + "\n- ".join(found)


# ---- guards: the scenarios and the fault are what they say ------------------------------------------------------------
EXPECTED: dict[str, dict[str, Any]] = {
    # scenario -> what a healthy disk gives: the sells the broker took, the stops, the answer, the pages, lots left
    "engine_exit": {"sells": [("limit", 10, "19.98")], "stops": [], "status": "accepted", "pages": set(), "held": 0},
    "engine_exit_unfilled": {
        "sells": [("limit", 10, "19.98")],
        "stops": [("stop", 10, "19.00")],
        "status": "accepted",
        "pages": set(),
        "held": 10,
    },
    "engine_exit_sell_refused": {
        "sells": [],
        "stops": [("stop", 10, "19.00")],
        "status": "accepted",
        "pages": set(),
        "held": 10,
    },
    "engine_exit_no_fresh_position": {
        "sells": [],
        "stops": [("stop", 10, "19.00")],
        "status": "accepted",
        "pages": {"SELL_NO_FRESH_POSITION", "SELL_NO_FRESH_POSITION_T1"},
        "held": 10,
    },
    "engine_flatten": {
        "sells": [("limit", 10, "19.89")],
        "stops": [],
        "status": "accepted",
        "pages": set(),
        "held": 0,
    },
    "engine_flatten_no_quote": {
        "sells": [],
        "stops": [],
        "status": "accepted",
        "pages": {"FLATTEN_DEFERRED", "FLATTEN_DEFERRED_T1"},
        "held": 10,
    },
    "kill_flatten": {"sells": [("limit", 10, "19.89")], "stops": [], "status": None, "pages": set(), "held": 0},
    "session_end_no_quote": {
        "sells": [("limit", 10, "19.60")],
        "stops": [],
        "status": None,
        "pages": {"FLATTEN_DEFERRED", "FLATTEN_DEFERRED_T1", "TRADE_STREAM_DOWN"},
        "held": 0,
    },
    "stop_missing": {
        "sells": [],
        "stops": [("stop", 10, "19.00")],
        "status": None,
        "pages": {"PROTECT_MISSING", "PROTECT_MISSING_T1"},
        "held": 10,
    },
}


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_guard_f4_on_a_healthy_disk_each_scenario_does_what_it_says_and_meets_the_oracle(
    tmp_path: Path, scenario: str
) -> None:
    clean, again = run(tmp_path / "a", scenario), run(tmp_path / "b", scenario)
    seen = {"sells": clean.sells, "stops": clean.stops, "status": clean.status, "pages": clean.pages}
    assert {**seen, "held": clean.held} == EXPECTED[scenario]
    assert clean.bare == [] and clean.failed == 0
    assert problems(clean, again) == []  # the oracle finds nothing between two healthy runs


def test_guard_f4_the_fault_is_a_full_disk_s_error_out_of_the_real_save(tmp_path: Path) -> None:
    with pytest.MonkeyPatch.context() as mp:
        r = Rig(tmp_path)
        r.arm()
        _, t = r.entered()
        disk = Disk(mp, r)
        file = r.oms.store.path(t.trade_id)
        on_disk = file.read_text(encoding="utf-8")
        t.exit_reason = "CHANGED"
        disk.full = always
        try:
            r.oms.store.save(t)
        except OSError as e:  # today it raises; whatever a fix does with it, it is this error
            assert e.errno == errno.ENOSPC
        assert disk.failed == 1
        assert file.read_text(encoding="utf-8") == on_disk  # nothing was written: the file keeps the last save
        disk.full = None
        r.oms.store.save(t)  # the disk has room again: the same save goes through
        assert '"exit_reason": "CHANGED"' in file.read_text(encoding="utf-8")
