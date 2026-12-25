"""What the unattended-night tests share (tests only): the rig with its heartbeats on the rig's own clock from the
gateway's first moment, and the few things those tests read back: the standing latches, the journal's disarm rows, the
sells the broker double was asked for, and a clock that is stepped poll by poll."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

from quantdesk_core.clock import ET

import doubles.rig as rig_module
from doubles.fake_broker import Rec
from doubles.rig import OCC, Rig
from quantdesk_execution import runtime
from quantdesk_execution.kill.controller import Heartbeats
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.risk.limits import Limits

WAKING = 5  # the priority of the gateway's most urgent pages (`runtime.page_priority`): the one that wakes the owner
ENGINES = ("gap_hunter", "options_clone")


class NightRig(Rig):
    """The rig, with every gateway it builds (a restart's too) given heartbeats that age on the rig's clock. The
    gateway's own `heartbeats=` argument is used, so the clock is the rig's before the gateway's first line runs: a
    time counted from the gateway's start and one counted from a heartbeat are on the same clock, whichever clock of
    the gateway a rule reads (`now`, `monotonic`, or the heartbeats' own). The trade stream is up, so its own page
    (five minutes down) stays out of what these tests count.

    The heartbeats' monotonic clock follows the rig's wall clock second for second, except for what `jump_wall_clock`
    moves the wall clock alone."""

    wall_only: float = 0.0  # seconds the wall clock was moved that the heartbeats' monotonic clock did not see

    def jump_wall_clock(self, seconds: float, *, monotonic: float = 0.0) -> None:
        """The wall clock moves `seconds` on while the monotonic clock moves `monotonic` (a clock that was set, a host
        that was suspended)."""
        self.clock.t += dt.timedelta(seconds=seconds)
        self.wall_only += seconds - monotonic

    def build(self, job: bool = False) -> None:
        names = vars(rig_module)  # the rig builds its gateway by this module's name for it
        real = names["Gateway"]

        def gateway(**kw: Any) -> Any:
            lim = kw.get("limits") or Limits()
            beats = Heartbeats(lim.heartbeat_max_s, monotonic=lambda: self.clock().timestamp() - self.wall_only)
            return real(**kw, heartbeats=beats)

        names["Gateway"] = gateway
        try:
            super().build(job)
        finally:
            names["Gateway"] = real
        self.gw.on_stream_state(True)


def latched(r: Rig, kind: str) -> bool:
    """The standing latch `kind` is in force today, read as the gateway reads it (`Latches.active`)."""
    return kind in r.gw.latches.active(r.gw.ny_date())


def nothing_latched(r: Rig) -> bool:
    """No latch of any kind is in force and no latch was paged."""
    return not r.gw.latches.active(r.gw.ny_date()) and not any(p.startswith("LATCH_") for p in r.pages)


def latch_page(kind: str) -> str:
    """The page a latch sends when it trips, as `unprotected` sends LATCH_UNPROTECTED."""
    return f"LATCH_{kind.upper()}"


def holds_into_the_next_day(r: Rig, kind: str) -> bool:
    """The latch is standing: on the next New York day it is still in force, and an arming issued that day is
    refused for it. Moves the rig's clock to that day."""
    day = r.gw.ny_date() + dt.timedelta(days=1)
    r.clock.t = dt.datetime.combine(day, dt.time(10, 0), tzinfo=ET)
    r.arm()
    return kind in r.gw.latches.active(day) and not r.gw.armed() and "LATCHED" in r.gw.arm_refused


def disarm_rows(r: Rig) -> list[dict[str, Any]]:
    """The journal's disarm rows (control@1), oldest first."""
    return [x for x in r.journal.records() if x.get("schema") == "quantdesk/control@1" and x.get("type") == "disarm"]


def disarm_codes(r: Rig) -> list[str]:
    return [str(x["reason_code"]) for x in disarm_rows(r)]


def sells(r: Rig, symbol: str) -> list[Rec]:
    """Every limit or market sell the broker double took for `symbol`, oldest first (stops are not sells here)."""
    return [x for x in r.b.orders.values() if x.symbol == symbol and x.side == "sell" and x.type in ("limit", "market")]


def working_sells(r: Rig, symbol: str) -> list[Rec]:
    return [x for x in r.b.working(symbol) if x.type in ("limit", "market")]


def option_trade(r: Rig, *, engine: str = "options_clone", occ: str = OCC, stop: float = 1.5) -> Trade:
    """One option contract of `engine`, filled, with its stop resting at the broker."""
    r.clock.sleep(1)  # a later decision: a new intent id
    r.quotes.set(occ, "1.95", "2.05")
    doc = r.intent(engine=engine, option=True, occ=occ, qty=1, limit=2.0, stop=stop, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    assert t.state == "open" and t.held == 1 and len(r.b.resting_stops(occ)) == 1
    return t


def run(r: Rig, seconds: float, *, every: float = 5.0, beat: Iterable[str] = ENGINES) -> None:
    """Step the clock to `seconds` from now, one poll every `every` seconds, the engines in `beat` beating before
    each poll. Time a poll itself takes (a sell it waits on) counts."""
    run_until(r, r.clock() + dt.timedelta(seconds=seconds), every=every, beat=beat)


def run_until(r: Rig, when: dt.datetime, *, every: float = 5.0, beat: Iterable[str] = ENGINES) -> None:
    """As `run`, to the time `when`: the last poll is the first at or after it."""
    engines = tuple(beat)
    while r.clock() < when:
        r.clock.sleep(min(every, max((when - r.clock()).total_seconds(), 0.001)))
        for e in engines:
            r.gw.heartbeat(e)
        r.gw.poll()


def wakes(code: str) -> bool:
    """`code` goes out at the priority that wakes the owner."""
    return runtime.page_priority(code) == WAKING
