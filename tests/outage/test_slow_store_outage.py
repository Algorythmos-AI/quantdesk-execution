"""DB-0 against a real Postgres that is healthy and slow: it never stays lost, and nothing is latched or sent for it.
The delay is made in this process, by a relay in front of the server or by a wait before each statement. Real time."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from outage.conftest import Server
from outage.test_database_lost_outage import Watched, begin
from quantdesk_execution import runtime
from quantdesk_execution.lease.bounded import LIMIT_S
from quantdesk_execution.lease.lease import Lease, PostgresLeaseStore

SLACK_S = 1.0
GAP_S = 2.0  # between two polls


class Relay:
    """A link with a round trip of `rtt_s` to the server."""

    def __init__(self, to: int, rtt_s: float) -> None:
        self.to, self.rtt_s = to, rtt_s
        self.listening = socket.create_server(("127.0.0.1", 0))
        self.port = self.listening.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                near, _ = self.listening.accept()
            except OSError:
                return
            far = socket.create_connection(("127.0.0.1", self.to))
            for a, b in ((near, far), (far, near)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    def _pipe(self, a: socket.socket, b: socket.socket) -> None:
        try:
            while data := a.recv(65536):
                time.sleep(self.rtt_s / 2)
                b.sendall(data)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def polls(lease: Lease, n: int) -> list[bool]:
    out = []
    for _ in range(n):
        t0 = time.monotonic()
        with lease.turn():
            out.append(lease.acquire())
        assert time.monotonic() - t0 < LIMIT_S + SLACK_S
        time.sleep(GAP_S)
    return out


def drop(server: Server) -> None:
    server.admin("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'qd_execution'")


def through(server: Server, relay: Relay) -> Callable[[], Any]:
    def connect() -> Any:
        real, server.port = server.port, relay.port
        try:
            return server.execution()
        finally:
            server.port = real

    return connect


@pytest.mark.parametrize("rtt_s", [0.2, 0.5])
def test_db0_a_far_server_that_drops_the_session_once_is_renewed_again(server: Server, rtt_s: float) -> None:
    lease = Lease(
        runtime.lease_store(PostgresLeaseStore(through(server, Relay(server.port, rtt_s)))), "live-main", "gw"
    )
    first = polls(lease, 4)
    assert first[-1] and lease.held()
    token = lease.token
    drop(server)
    after = polls(lease, 5)
    print(f"\nSLOW rtt {rtt_s}: cold {first}, after a dropped session {after}")
    assert after[-2:] == [True, True] and lease.token == token
    assert server.sessions() == 1


def test_db0_a_name_lookup_of_more_than_the_limit_is_renewed(server: Server) -> None:
    def connect() -> Any:
        time.sleep(2.2)
        return server.execution()

    lease = Lease(runtime.lease_store(PostgresLeaseStore(connect)), "live-main", "gw")
    assert polls(lease, 2) == [False, True]
    drop(server)
    after = polls(lease, 4)
    print(f"\nSLOW lookup 2.2: after a dropped session {after}")
    assert after[-2:] == [True, True] and server.sessions() == 1


def test_db0_a_server_that_takes_most_of_the_limit_for_a_statement_keeps_the_lease_and_nothing_is_sent(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Slow:
        def __init__(self) -> None:
            time.sleep(1.5)
            self.c = server.execution()
            self.fileno = self.c.fileno

        closed = property(lambda self: self.c.closed)

        def execute(self, *a: Any) -> Any:
            time.sleep(1.5)
            return self.c.execute(*a)

        def close(self) -> None:
            self.c.close()

    s = begin(server, tmp_path, monkeypatch)
    slow = Watched(server, s.r.clock)
    slow.store = runtime.lease_store(PostgresLeaseStore(Slow))
    slow.turn = slow.store.turn
    drop(server)
    s.store = s.r.lease.store = slow  # type: ignore[assignment]
    held = []
    until = time.monotonic() + 70
    while time.monotonic() < until:
        s.poll()
        held.append(s.r.lease.held())
    print(f"\nSLOW 1.5 s a statement: held at {held.count(True)} of {len(held)} polls, first at {held.index(True) + 1}")
    assert held.index(True) <= 6 and all(held[held.index(True) :])
    assert not s.latched and s.r.gw.armed() and s.log == [] and s.stop_rests()
