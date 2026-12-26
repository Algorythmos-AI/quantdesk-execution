"""DB-2 to DB-5 at the edges, in real time, against a real Postgres that is stopped and started again, or paused, while
a trade is open under its stop: a server back before the rule begins, and back at each moment at which the rule does
something else. About one to two and a half minutes a test; the broker is the double, as in the test beside this one.

No edge is hit by luck. Where the edge is an event (the latch, the stop's cancel, the sell, the stop read back) the
server returns after that event. Where it is a time, it returns MARGIN_S before it, and a machine that is slower still
fails with SCENE MISSED: that says nothing about the rule, run it again. What is asked of the rule itself is counted from
the first renewal that was granted, whenever that was."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles import rig
from doubles.rig import OCC
from outage.conftest import Server
from outage.test_database_lost_outage import RealClock, Watched
from quantdesk_execution.broker import statuses
from quantdesk_execution.lease.lease import Held
from unit.test_database_lost import WINDOW_S, Sim

START_S, CUT_OFF_S = 45.0, 70.0  # the cut-off of one trade with this broker, up to 3 s a call
MARGIN_S = 3.0  # between the first renewal that is expected to be granted and the edge that it has to come before
BACK_S = {"pause": 0.5, "stop": 4.0}  # what the server's return itself is given
LONGEST_S = 20.0  # with neither a stop nor a sell; measured: see the TIMES line
KEPT, NO_STOP, SOLD = "DATABASE_LOST_STOP_KEPT", "DATABASE_LOST_NO_STOP", "DATABASE_LOST_SOLD"
FAULTS = pytest.mark.parametrize("fault", ["pause", "stop"])


class Timed(Watched):
    """And when each answer that granted a renewal came."""

    def __init__(self, server: Server, clock: Any) -> None:
        super().__init__(server, clock)
        self.granted: list[float] = []

    def acquire(self, ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        got = super().acquire(ref, holder, ttl)
        if got is not None:
            self.granted.append(self.clock().timestamp())
        return got


class Edge(Sim):
    """One contract under its stop. `age` counts from the last good renewal before the outage and runs on after it."""

    def __init__(self, server: Server, tmp: Path, fault: str) -> None:
        self.server, self.fault = server, fault
        self.bare: list[list[float]] = []  # (from, to) of every time with neither a stop nor a sell
        self.stopless: list[list[float]] = []  # and of every time without a stop, a sell or not
        self.ended: dict[int, bool] = {}
        self.beside: list[tuple[float, str]] = []  # an order sent for lots that another could still sell
        self.longest_poll = 0.0
        super().__init__(tmp, call_s=0.15)
        self.land_s = 0.5
        real = self.r.b.place

        def place(req: Any) -> Any:
            self.land()
            if req.side == "sell" and self.offered() + req.qty > self.r.b.held_qty(OCC):
                self.beside.append((self.age, req.type))  # raised here it would be one more error the poll survives
            try:
                return real(req)
            finally:
                self.look(self.age)

        self.r.b.place = place  # type: ignore[method-assign]
        self.store = self.r.lease.store = Timed(server, self.r.clock)  # type: ignore[assignment]
        self.poll()
        self.poll()
        assert self.r.lease.token is not None and self.r.gw.armed() and self.stop_rests()
        self.token = self.r.lease.token
        self.log.clear()

    # ---- what is measured
    @property
    def age(self) -> float:
        return super().age if self.lost_at is None else self.r.clock().timestamp() - self.lost_at

    def offered(self) -> int:
        """The lots that an order at the broker can still sell, a cancel that has not landed or not."""
        return sum(
            x.qty - x.filled
            for x in self.r.b.orders.values()
            if x.symbol == OCC and x.side == "sell" and statuses.can_fill(x.status)
        )

    def look(self, at: float) -> None:
        held = self.r.b.held_qty(OCC)
        stops = sum(x.qty - x.filled for x in self.r.b.resting_stops(OCC))
        for spans, now in ((self.bare, held > self.offered()), (self.stopless, held > stops)):
            was = self.ended.get(id(spans), False)
            self.ended[id(spans)] = now
            if now and not was:
                spans.append([at, at])
            elif was:
                spans[-1][1] = at
        if held < 0 or self.offered() > held:
            self.beside.append((at, f"{self.offered()} offered, {held} held"))

    def land(self) -> None:
        due = [a for a, _ in self._landing if a <= self.age]
        super().land()
        self.look(min(due) if due else self.age)  # from when it landed, not from when that is looked at

    def poll(self) -> None:
        start = self.age
        super().poll()
        self.longest_poll = max(self.longest_poll, self.age - start)
        assert self.beside == []

    # ---- the outage
    def gone(self) -> None:
        getattr(self.server, self.fault)()
        self.lost_at = self.store.good_at
        self.before = len(self.store.granted)  # type: ignore[attr-defined]
        self.longest_poll = 0.0

    def back(self) -> None:
        {"pause": self.server.unpause, "stop": self.server.start}[self.fault]()
        until = self.age + 3
        while self.store.attempt_s() is not None and self.age < until:  # type: ignore[attr-defined]
            self.r.clock.t += dt.timedelta(seconds=0.1)  # a call that lay in the frozen server ends now

    def back_before(self, edge: float) -> None:
        """Back so that the next poll, MARGIN_S before the edge, is granted its renewal."""
        at = edge - MARGIN_S - BACK_S[self.fault]
        while self.age + self.longest_poll < at:
            self.poll()
        self.r.clock.t += dt.timedelta(seconds=max(at - self.age, 0))
        self.back()

    @property
    def granted(self) -> float | None:
        """The age at which the first renewal since the outage began was granted."""
        assert self.lost_at is not None
        since = self.store.granted[self.before :]  # type: ignore[attr-defined]
        return since[0] - self.lost_at if since else None

    def after(self, what: str = "", how: str = "") -> list[tuple[float, str, str]]:
        """What was sent since then."""
        assert self.granted is not None
        return [x for x in self.log if x[0] > self.granted and x[1].startswith(what) and x[2].startswith(how)]

    def wait(self, seen: Callable[[], bool], seconds: float = 60.0) -> None:
        end = self.age + seconds
        while not seen():
            assert self.age < end, f"not seen in {seconds} s: {self.log} {self.r.pages}"
            self.poll()

    def settle(self, scene: str, edge: float | None = None) -> None:
        """The lease is granted again and the trade is where it stays: what holds at every edge."""
        self.wait(lambda: self.granted is not None and self.r.lease.held())
        granted = self.granted
        assert granted is not None
        if edge is not None and granted >= edge:
            pytest.fail(f"SCENE MISSED: the renewal was granted at {granted:.1f} s, not before {edge:.0f} s")
        self.wait(self.stop_rests)
        self.run_for(12)
        longest, no_stop = (max((b - a for a, b in x), default=0.0) for x in (self.bare, self.stopless))
        print(
            f"\nTIMES {scene}, {self.fault}: granted {granted:.1f}"
            f" stop's cancels {[round(x, 1) for x in self.sent('cancel', 'stop')]}"
            f" sells {[round(x, 1) for x in self.sent('place', 'limit')]}"
            f" stops {[round(x, 1) for x in self.sent('place', 'stop')]}"
            f" without a stop {[(round(a, 1), round(b - a, 1)) for a, b in self.stopless]} longest {no_stop:.1f}"
            f" with neither {[(round(a, 1), round(b - a, 1)) for a, b in self.bare]} longest {longest:.1f}"
        )
        assert self.beside == [] and longest < LONGEST_S
        assert self.stop_rests() and self.t.active and self.t.held == self.r.b.held_qty(OCC) == 1
        assert self.after("cancel", "stop") == [] and self.after("place", "limit") == []  # the close has ended
        assert [x for x in self.log if WINDOW_S <= x[0] < granted] == []
        assert self.r.lease.held()
        assert not [p for p in self.r.pages if p.startswith((NO_STOP, SOLD))]

    def stays(self) -> None:
        """Last in each test, so that the rest is known first: the stop of a trade left `exiting` cannot be raised, and
        `unprotected` does not count that trade."""
        assert self.t.state == "open", f"the stop rests, and the trade was left {self.t.state}"

    def off(self) -> bool:
        return self.latched and self.paged("LATCH_DATABASE_LOST") == 1 and not self.r.gw.armed()


@pytest.fixture
def edge(server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Edge]:
    monkeypatch.setattr(rig, "Clock", RealClock)
    return lambda fault: Edge(server, tmp_path, fault)


# ---- a short outage ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("down", ["a few seconds", "just under 45 s"])
def test_db2_a_real_server_stopped_and_started_again_leaves_the_trade_alone(
    edge: Callable[[str], Edge], down: str
) -> None:
    s = edge("stop")
    s.gone()
    s.poll()
    assert s.r.lease.outage_s() is not None  # a renewal did fail
    if down == "a few seconds":
        s.back()
    else:
        s.back_before(START_S)
    s.settle(f"restart, {down}", START_S)
    assert s.log == [] and s.stopless == [] and s.r.lease.token == s.token
    assert not s.latched and s.r.gw.armed()
    assert not [p for p in s.r.pages if "DATABASE_LOST" in p]
    s.stays()


# ---- the edges ---------------------------------------------------------------------------------------------------
@FAULTS
def test_db2_a_real_server_back_just_before_the_start_closes_nothing(edge: Callable[[str], Edge], fault: str) -> None:
    s = edge(fault)
    s.gone()
    s.back_before(START_S)
    s.settle("just before the start", START_S)
    assert s.log == [] and s.stopless == [] and not s.latched and s.r.gw.armed()
    s.stays()


@FAULTS
def test_db2_a_real_server_back_just_after_the_start_with_the_stop_not_touched_closes_nothing(
    edge: Callable[[str], Edge], fault: str
) -> None:
    s = edge(fault)
    s.gone()
    s.r.quotes.q.pop(OCC)  # no price, so the stop is left alone (DB-4)
    s.wait(lambda: s.latched)
    assert s.log == [] and s.age >= START_S
    s.back()
    s.wait(lambda: s.granted is not None)
    s.r.quotes.set(OCC, "1.95", "2.05")
    s.settle("just after the start")
    assert s.log == [] and s.stopless == [] and s.off()
    s.stays()


@FAULTS
def test_db3_a_real_server_back_between_the_stops_cancel_and_the_sell_puts_the_stop_back(
    edge: Callable[[str], Edge], fault: str
) -> None:
    s = edge(fault)
    s.land_s = 10_000.0  # it lands when this test says so
    s.gone()
    s.wait(lambda: bool(s.sent("cancel", "stop")))
    s.back()
    s.wait(lambda: s.granted is not None)
    assert s.sent("place") == [] and s.offered() == 1
    s.land_s = 0.5
    s._landing = [(s.age, oid) for _, oid in s._landing]
    s.land()
    assert s.offered() == 0
    s.settle("between the stop's cancel and the sell")
    assert s.sent("place", "limit") == [] and len(s.sent("place", "stop")) == 1 and s.off()
    s.stays()


@FAULTS
def test_db3_a_real_server_back_while_the_sell_works_ends_the_close_and_the_stop_goes_back(
    edge: Callable[[str], Edge], fault: str
) -> None:
    s = edge(fault)
    s.gone()
    s.wait(lambda: bool(s.sent("place", "limit")))
    s.back()
    s.settle("the sell is out")
    assert s.off()
    s.stays()


@FAULTS
def test_db3_a_real_server_back_just_before_the_cut_off_ends_the_close(edge: Callable[[str], Edge], fault: str) -> None:
    s = edge(fault)
    s.gone()
    s.back_before(CUT_OFF_S)
    s.settle("just before the cut-off", CUT_OFF_S)
    assert s.sent("place", "limit") and s.paged(KEPT) == 0 and s.off()
    s.stays()


@FAULTS
def test_db3_a_real_server_back_just_after_the_cut_off_leaves_the_stop_resting(
    edge: Callable[[str], Edge], fault: str
) -> None:
    s = edge(fault)
    s.gone()
    s.run(CUT_OFF_S)
    s.back()
    s.settle("just after the cut-off")
    assert max(s.sent("cancel", "stop") + s.sent("place", "limit")) < CUT_OFF_S and s.off()
    s.stays()


@FAULTS
@pytest.mark.parametrize("when", ["the stop read back", "just before the window's end", "after the window's end"])
def test_db3_a_real_server_back_once_the_stop_was_put_back_changes_nothing(
    edge: Callable[[str], Edge], fault: str, when: str
) -> None:
    s = edge(fault)
    s.gone()
    s.wait(lambda: s.paged(KEPT) == 1, 100)
    assert s.sent("place", "stop")[-1] <= WINDOW_S - 20 and s.stop_rests()
    before = list(s.log)
    if when == "just before the window's end":
        s.back_before(WINDOW_S)
    elif when == "after the window's end":
        s.run(WINDOW_S + 2)
        s.back()
    else:
        s.back()
    s.settle(when, WINDOW_S if when == "just before the window's end" else None)
    assert s.log == before and s.paged(KEPT) == 1 and s.off()
    s.stays()
