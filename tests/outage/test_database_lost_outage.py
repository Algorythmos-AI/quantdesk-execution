"""DB-2 and DB-3 from end to end, in real time, against a real Postgres that is paused or stopped: about two minutes
a test. The broker is the double; each of its calls takes 0.15 s and a cancel 0.5 s to land."""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path
from typing import Any

import pytest

from doubles import rig
from outage.conftest import Server
from quantdesk_execution import runtime
from quantdesk_execution.lease.lease import Held, Lease, PostgresLeaseStore
from unit.test_database_lost import WINDOW_S, Sim


class RealClock(rig.Clock):
    """The rig's clock on real time: moving it forward is waiting."""

    def __init__(self, t: dt.datetime) -> None:
        self._zero, self._start = t, time.monotonic()
        super().__init__(t)

    @property
    def t(self) -> dt.datetime:
        return self._zero + dt.timedelta(seconds=time.monotonic() - self._start)

    @t.setter
    def t(self, to: dt.datetime) -> None:
        time.sleep(max(0.0, (to - self.t).total_seconds()))


class Watched:
    """The store the gateway ships with, and when its last good renewal began."""

    def __init__(self, server: Server, clock: Any) -> None:
        self.inner = PostgresLeaseStore(server.execution)
        self.store = runtime.lease_store(self.inner)
        self.clock, self.good_at = clock, 0.0
        self.turn = self.store.turn

    def acquire(self, ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        at = self.clock().timestamp()
        got = self.store.acquire(ref, holder, ttl)
        self.good_at = at - self.late_s if got is not None else self.good_at
        return got

    @property
    def late_s(self) -> float:
        return self.store.late_s

    def current(self, ref: str) -> tuple[str, int, bool] | None:
        return self.store.current(ref)

    def attempt_s(self) -> float | None:
        """How long the call to the store that nobody waits for any more has been under way (None: there is none)."""
        call = self.store._call
        return None if call is None else time.monotonic() - call.started

    def end(self) -> None:
        """What the end of the gateway's process does to its connection, also to one that is just being made."""
        self.inner.cut()

    def again(self) -> None:
        """It may connect again."""
        until = time.monotonic() + 15
        while self.attempt_s() is not None and time.monotonic() < until:
            time.sleep(0.1)
        self.inner.discard()


def begin(server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sim:
    monkeypatch.setattr(rig, "Clock", RealClock)
    s = Sim(tmp_path, call_s=0.15)
    s.land_s = 0.5
    s.store = s.r.lease.store = Watched(server, s.r.clock)  # type: ignore[assignment]
    s.poll()
    s.poll()
    assert s.r.lease.token is not None and s.r.gw.armed() and s.stop_rests()
    s.log.clear()
    return s


def times(s: Sim, fault: str) -> None:
    stops = s.sent("place", "stop")
    print(
        f"\nTIMES {fault}: stop's cancels {[round(x, 1) for x in s.sent('cancel', 'stop')]}"
        f" sells {[round(x, 1) for x in s.sent('place', 'limit')]} stops {[round(x, 1) for x in stops]}"
        f" left {round(WINDOW_S - stops[-1], 1) if stops else None}"
    )


@pytest.mark.parametrize("fault", ["pause", "stop", "cut"])
def test_db3_a_real_outage_ends_with_the_stop_back_in_time_and_the_next_gateway_alone(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """The old gateway's process ends before the server is back. This scene once left it alive and never polled again,
    and the hand-over then hung on the moment of the return: the test after this one has that scene, on its own."""
    s = begin(server, tmp_path, monkeypatch)
    getattr(server, fault)()
    s.run(122)
    times(s, fault)
    assert 45 <= s.sent("cancel", "stop")[0] <= 55
    assert max(s.sent("cancel", "stop") + s.sent("place", "limit")) < 70
    assert s.stop_rests() and s.sent("place", "stop")[-1] <= WINDOW_S - 20
    assert max(a for a, _, _ in s.log) < WINDOW_S
    assert s.latched and s.paged("LATCH_DATABASE_LOST") == s.paged("DATABASE_LOST_STOP_KEPT") == 1
    s.store.end()  # type: ignore[attr-defined]
    {"pause": server.unpause, "stop": server.start, "cut": server.mend}[fault]()
    other = Lease(runtime.lease_store(PostgresLeaseStore(server.execution)), "live-main", "gw-2")
    # Our old session may hold the lock for a moment. A frozen server also carries out, once it runs again, the renewal
    # that lay in its socket: the row is ours for one more TTL, though this gateway never uses it.
    back = time.monotonic()
    while not other.acquire():
        assert time.monotonic() < back + (125 if fault == "pause" else 20)
        time.sleep(0.2)
    print(f"HAND-OVER {fault}: {round(time.monotonic() - back, 1)} s after the server's return")
    before = len(s.log)
    s.store.again()  # type: ignore[attr-defined]  # and if it did run on, it sends nothing
    for _ in range(4):
        s.poll()
    assert len(s.log) == before and s.r.lease.token is None and other.acquire()


def test_db1_a_gateway_that_hangs_after_a_freeze_keeps_the_next_one_out_for_as_long_as_it_lives(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Split from the test above, which now and then met this scene by chance: the frozen server runs again while the
    old gateway is just connecting. That attempt goes through and takes the lock and the row, and then the gateway
    hangs. Its session keeps the lock, also once the row has run out: the next gateway is refused, so there is never a
    second writer, and the stop rests, and nobody manages the trade until the old process has ended."""
    s = begin(server, tmp_path, monkeypatch)
    old: Any = s.store
    server.pause()
    s.run(122)
    assert s.stop_rests() and s.r.lease.token is None
    sent = len(s.log)
    until = time.monotonic() + 60
    while (under_way := old.attempt_s()) is None or under_way > 2.5:  # a connect is given up after 5 s
        assert time.monotonic() < until
        s.r.lease.acquire()
    server.unpause()  # and from here the old gateway asks nothing more
    locked = "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted"
    row = "SELECT holder, expires_at > now() FROM lease.qd_execution_lease"
    time.sleep(6)
    assert old.attempt_s() is None and server.admin(locked)[0][0] == 1
    assert server.admin(row) == [(s.r.lease.holder, True)]
    server.admin("UPDATE lease.qd_execution_lease SET expires_at = now() - interval '1 s'")  # its two minutes are over
    other = Lease(runtime.lease_store(PostgresLeaseStore(server.execution)), "live-main", "gw-2")
    for _ in range(5):
        assert not other.acquire() and other.token is None
        time.sleep(1)
    assert server.admin(row) == [(s.r.lease.holder, False)] and s.r.lease.token is None
    assert len(s.log) == sent and s.stop_rests()
    old.end()
    ended = time.monotonic()
    while not other.acquire():
        assert time.monotonic() < ended + 20
        time.sleep(0.2)
    print(f"\nHUNG: the next gateway {round(time.monotonic() - ended, 1)} s after the old process ended")
    assert server.admin(row) == [("gw-2", True)] and len(s.log) == sent and s.stop_rests()


def test_db2_a_real_outage_closes_the_trade_when_the_sell_fills_and_the_lease_is_renewed_after(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = begin(server, tmp_path, monkeypatch)
    s.sells_fill = True
    server.pause()
    s.run(58)
    times(s, "pause, filled")
    assert s.t.state == "closed" and s.t.exit_reason == "DATABASE_LOST" and s.working("stop") == []
    server.unpause()
    token = s.r.lease.token
    s.run_for(8)
    assert s.r.lease.held() and s.r.lease.token == token
    assert s.latched and not s.r.gw.armed()
