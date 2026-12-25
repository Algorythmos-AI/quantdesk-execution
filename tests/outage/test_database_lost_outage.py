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
        self.store = runtime.lease_store(PostgresLeaseStore(server.execution))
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
    s = begin(server, tmp_path, monkeypatch)
    getattr(server, fault)()
    s.run(122)
    times(s, fault)
    assert 45 <= s.sent("cancel", "stop")[0] <= 55
    assert max(s.sent("cancel", "stop") + s.sent("place", "limit")) < 70
    assert s.stop_rests() and s.sent("place", "stop")[-1] <= WINDOW_S - 20
    assert max(a for a, _, _ in s.log) < WINDOW_S
    assert s.latched and s.paged("LATCH_DATABASE_LOST") == s.paged("DATABASE_LOST_STOP_KEPT") == 1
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
    for _ in range(4):
        s.poll()
    assert len(s.log) == before and s.r.lease.token is None and other.acquire()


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
