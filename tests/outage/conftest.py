"""Tests against a real Postgres that these tests start, pause, stop and start again (DB-0, DB-1). They need Docker and
the image `postgres:16`, take real seconds, and are skipped unless QD_TEST_POSTGRES=1:

    QD_TEST_POSTGRES=1 pytest -m postgres tests/outage

Each test has a server of its own, removed by its id when the test ends. The network guard of tests/conftest.py is
lifted here: these tests talk to that server, on this machine only."""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from collections.abc import Iterator
from typing import Any

import pytest

IMAGE = "postgres:16"


@pytest.fixture(autouse=True)
def _no_network() -> Iterator[None]:  # overrides the guard by name, for this directory only
    yield


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/outage/" in str(item.fspath).replace(os.sep, "/"):
            item.add_marker(pytest.mark.postgres)
            if os.environ.get("QD_TEST_POSTGRES") != "1":
                item.add_marker(pytest.mark.skip(reason="QD_TEST_POSTGRES is not 1: no server to stop and pause"))


def docker(*args: str, check: bool = True) -> str:
    r = subprocess.run(["docker", *args], capture_output=True, text=True, check=False, timeout=60)
    if check and r.returncode:
        raise RuntimeError(f"docker {args[0]}: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


class Server:
    """One Postgres 16 with execution's role and its `lease` schema, as the host's first start makes them."""

    def __init__(self) -> None:
        self._password = secrets.token_hex(12)  # made here, for this container's life
        self.id = docker(
            "run", "-d", "-e", "POSTGRES_USER=qd_admin", "-e", "POSTGRES_DB=quantdesk",
            "-e", f"POSTGRES_PASSWORD={self._password}", "-p", "127.0.0.1::5432", IMAGE,
        )  # fmt: skip

    def begin(self) -> None:
        self._ready()
        self.admin(f"CREATE ROLE qd_execution LOGIN PASSWORD '{self._password}'")
        self.admin("CREATE SCHEMA lease AUTHORIZATION qd_execution")

    def _ready(self) -> None:
        until = time.monotonic() + 60
        while time.monotonic() < until:
            try:
                self.port = int(docker("port", self.id, "5432/tcp").rsplit(":", 1)[1])
                self.admin("SELECT 1")
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("postgres did not start")

    def _connect(self, user: str) -> Any:
        import psycopg

        from quantdesk_execution.lease.connect import CONNECT_TIMEOUT_S, OPTIONS

        return psycopg.connect(
            host="127.0.0.1",
            port=self.port,
            dbname="quantdesk",
            user=user,
            password=self._password,
            autocommit=True,
            connect_timeout=CONNECT_TIMEOUT_S,
            options=OPTIONS if user == "qd_execution" else "",
        )

    def execution(self) -> Any:
        """The connection `lease/connect.py` makes (which names no port: this server's is not the usual one)."""
        return self._connect("qd_execution")

    def admin(self, sql: str) -> Any:
        with self._connect("qd_admin") as c:
            cur = c.execute(sql)
            return cur.fetchall() if cur.description else None

    def sessions(self) -> int:
        return int(self.admin("SELECT count(*) FROM pg_stat_activity WHERE usename = 'qd_execution'")[0][0])

    # ---- faults ------------------------------------------------------------------------------------------------
    def pause(self) -> None:
        """Frozen: every process stopped, the kernel still answering."""
        docker("pause", self.id)

    def unpause(self) -> None:
        docker("unpause", self.id)

    def stop(self) -> None:
        docker("stop", "-t", "10", self.id)

    def start(self) -> None:
        docker("start", self.id)
        self._ready()

    def cut(self) -> None:
        """Its network link gone: nothing is answered, not even by its kernel."""
        docker("network", "disconnect", "-f", "bridge", self.id)

    def mend(self) -> None:
        docker("network", "connect", "bridge", self.id)
        self._ready()

    def remove(self) -> None:
        docker("unpause", self.id, check=False)
        docker("rm", "-f", "-v", self.id)


@pytest.fixture
def server() -> Iterator[Server]:
    s = Server()
    try:
        s.begin()
        yield s
    finally:
        s.remove()
