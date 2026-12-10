"""O2 review: the health document is built under the gateway lock and, since O2, after every order event, so it must
not read the lease store (a slow or reconnecting database would hold the lock in front of a stop or a submit). It
reports the lease as the last poll left it, held by this gateway's own clock. And a lease query on a new connection
carries the statement timeout, whichever query comes first."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from doubles.rig import Rig


def _lease_check(r: Rig) -> Any:
    return {c["name"]: c["code"] for c in r.gw.health_doc("v")["checks"]}["lease"]


def test_o2_the_health_document_reads_no_lease_store(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    reads: list[str] = []
    current = r.lease_store.current

    def counted(ref: str) -> Any:
        reads.append(ref)
        return current(ref)

    setattr(r.lease_store, "current", counted)  # noqa: B010 — a counting stand-in
    assert _lease_check(r) is None
    assert reads == []


def test_o2_the_health_document_shows_the_lease_ok_while_the_store_is_down_and_the_lease_still_runs(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    r.lease_store.down = True  # health no longer asks the store; the poll's renewal fails, the lease still runs
    r.gw.poll()
    assert _lease_check(r) is None


def test_o2_the_health_document_shows_a_lease_taken_by_another_writer_as_not_held(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    r.lease_store.rows["live-main"] = ["other", 99, r.clock() + dt.timedelta(minutes=2)]
    r.gw.poll()  # the renewal is refused: the token goes
    assert _lease_check(r) == "LEASE_NOT_HELD"


def test_o2_the_health_document_shows_a_lease_run_out_by_its_own_clock_as_not_held(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    r.clock.t += dt.timedelta(minutes=5)  # no poll renewed it: past its life by this gateway's clock
    assert _lease_check(r) == "LEASE_NOT_HELD"


def test_o2_a_lease_read_on_a_new_connection_carries_the_statement_timeout() -> None:
    from quantdesk_execution.lease.lease import PostgresLeaseStore

    seen: list[str] = []

    class Conn:
        closed = False

        def execute(self, sql: str, params: Any = None) -> Any:
            seen.append(sql)

            class R:
                def fetchone(self) -> Any:
                    return ("h", 1, True)

            return R()

    PostgresLeaseStore(Conn).current("live-main")
    first_read = next(i for i, s in enumerate(seen) if "SELECT" in s.upper() and "holder" in s.lower())
    assert any("statement_timeout" in s for s in seen[:first_read])


def test_o2_a_held_page_is_only_logged_even_with_a_pager() -> None:
    from quantdesk_execution import runtime

    calls: list[str] = []

    class Recording:
        def __getattr__(self, name: str) -> Any:
            def call(*a: Any, **k: Any) -> bool:
                calls.append(name)
                return True

            return call

    lines: list[tuple[str, dict[str, Any]]] = []
    pages = runtime.Pages(Recording(), lambda code: code, lambda e, **f: lines.append((e, f)))  # type: ignore[arg-type]
    pages.held("BROKER_RATE_LIMITED")
    assert calls == [] and lines == [("page_held", {"code": "BROKER_RATE_LIMITED"})]
