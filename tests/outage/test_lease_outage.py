"""DB-0 and DB-1 against a real Postgres that is paused, stopped and started again. The time here is real time."""

from __future__ import annotations

import datetime as dt
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from outage.conftest import Server
from quantdesk_execution import runtime
from quantdesk_execution.lease.bounded import LIMIT_S
from quantdesk_execution.lease.lease import Lease, PostgresLeaseStore

SLACK_S = 1.5  # a busy machine's


def timed(f: Any) -> tuple[Any, float]:
    """`f`, in a helper thread so that a call that never comes back is a failure and not a hang."""
    out: list[Any] = []
    t0 = time.monotonic()
    t = threading.Thread(target=lambda: out.append(f()), daemon=True)
    t.start()
    t.join(15)
    took = time.monotonic() - t0
    assert out, "not back after 15 s"
    return out[0], took


def leased(server: Server) -> Lease:
    lease = Lease(runtime.lease_store(PostgresLeaseStore(server.execution)), "live-main", "gw")
    assert lease.acquire()
    return lease


def renewed_within(lease: Lease, limit_s: float) -> float:
    t0 = time.monotonic()
    while not lease.acquire():
        assert time.monotonic() - t0 < limit_s, "never renewed again"
        time.sleep(0.2)
    return time.monotonic() - t0


def open_files() -> int:
    return len(os.listdir("/dev/fd"))


def test_db0_a_paused_server_holds_a_renewal_no_longer_than_the_limit_and_the_lease_goes_on_after(
    server: Server,
) -> None:
    lease = leased(server)
    token = lease.token
    server.pause()  # on a connection that is open and good
    with lease.turn():
        ok, took = timed(lease.acquire)
        assert ok is False and took < LIMIT_S + SLACK_S
        _, again = timed(lease.assert_may_reduce)  # allowed, on the lease last granted, with no second wait
        assert again < 0.5
    server.unpause()
    renewed_within(lease, 10.0)
    assert lease.token == token  # the same lease: nobody else had it
    time.sleep(0.5)
    assert server.sessions() == 1


def test_db0_a_stopped_server_fails_at_once_and_a_started_one_renews(server: Server) -> None:
    lease = leased(server)
    token = lease.token
    server.stop()
    for _ in range(3):
        ok, took = timed(lease.acquire)
        assert ok is False and took < LIMIT_S + SLACK_S
    lease.assert_may_reduce()
    server.start()
    renewed_within(lease, 10.0)
    assert lease.token == token


def test_db0_half_a_minute_of_polls_against_a_paused_server_piles_nothing_up(server: Server) -> None:
    lease = leased(server)
    threads, files = threading.active_count(), open_files()
    server.pause()
    until = time.monotonic() + 30
    most_threads = most_files = polls = 0
    while time.monotonic() < until:
        with lease.turn():
            assert lease.acquire() is False
            assert not lease.ok()
        polls += 1
        most_threads = max(most_threads, threading.active_count())
        most_files = max(most_files, open_files())
        time.sleep(0.1)
    assert polls > 20
    assert most_threads == threads
    assert most_files <= files + 2  # one connect under way, and the wait on it
    server.unpause()
    renewed_within(lease, 15.0)
    time.sleep(1.0)
    assert server.sessions() == 1  # the server is left with the one session in use


def test_db1_a_lock_held_by_our_own_old_session_does_not_end_the_lease(server: Server) -> None:
    """The old session is kept alive here by hand; a dead link does the same until the server notices."""
    lease = leased(server)
    old = lease.store._store  # type: ignore[attr-defined]
    kept, old._conn = old._conn, None  # the gateway goes on with a new connection; the server still has the old one
    token = lease.token
    assert lease.acquire() is False
    assert lease.token == token
    lease.assert_may_reduce()
    kept.close()
    renewed_within(lease, 5.0)
    assert lease.token == token


def test_db1_another_gateway_is_still_refused_at_once(server: Server) -> None:
    first = leased(server)
    second = Lease(runtime.lease_store(PostgresLeaseStore(server.execution)), "live-main", "gw-2")
    assert second.acquire() is False and second.token is None
    assert first.acquire()


def test_db1_a_new_gateway_that_asks_first_after_the_old_ones_session_dropped_does_not_keep_the_lock(
    server: Server,
) -> None:
    old = leased(server)
    token = old.token
    new = Lease(runtime.lease_store(PostgresLeaseStore(server.execution)), "live-main", "gw-2")
    server.admin("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'qd_execution'")
    time.sleep(0.3)
    for _ in range(3):
        assert new.acquire() is False and new.token is None
        assert server.admin("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'") == [(0,)]
    renewed_within(old, 5.0)
    assert old.token == token and new.acquire() is False


def test_db1_the_server_was_asked_to_end_a_session_whose_link_dies(server: Server) -> None:
    lease = leased(server)
    c = lease.store._store._conn  # type: ignore[attr-defined]
    got = [
        c.execute(f"SHOW tcp_{name}").fetchone()[0]
        for name in ("keepalives_idle", "keepalives_interval", "keepalives_count", "user_timeout")
    ]
    assert got in (["5", "2", "3", "10000"], ["5", "2", "3", "10s"])


@pytest.mark.parametrize("fault", ["pause", "stop"])
def test_db0_with_a_real_server_gone_a_poll_ends_and_kill_3_sells(server: Server, tmp_path: Path, fault: str) -> None:
    r = Rig(tmp_path)
    r.lease.store = runtime.lease_store(PostgresLeaseStore(server.execution))
    r.gw.poll()
    r.arm()
    r.gw.poll()
    r.quotes.set(OCC, "1.95", "2.00")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    r.gw.poll()
    r.gw.poll()
    assert len(r.b.resting_stops(OCC)) == 1
    r.fill_sells_when_sleeping(OCC)
    getattr(server, fault)()
    _, took = timed(r.gw.poll)
    assert took < LIMIT_S + SLACK_S and len(r.b.resting_stops(OCC)) == 1
    r.clock.t += dt.timedelta(seconds=2)
    r.kill(3)
    _, took = timed(r.gw.poll)
    assert took < LIMIT_S + SLACK_S
    assert r.oms.active() == [] and r.b.held_qty(OCC) == 0
