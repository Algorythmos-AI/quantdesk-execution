"""O2 review: the health document is built under the gateway lock and, since O2, after every order event, so it must
not read the lease store (a slow or reconnecting database would hold the lock in front of a stop or a submit). It
reports the lease as the last poll left it, held by this gateway's own clock. And a lease query on a new connection
carries the statement timeout, whichever query comes first."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.config import Environment

from doubles.rig import Rig


def _lease_check(r: Rig) -> Any:
    return {c["name"]: c["code"] for c in r.gw.health_doc("v")["checks"]}["lease"]


def test_o2_the_health_document_reads_no_lease_store(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    reads: list[str] = []
    current, acquire = r.lease_store.current, r.lease_store.acquire

    def counted(ref: str) -> Any:
        reads.append("current")
        return current(ref)

    def counted_acquire(*a: Any, **k: Any) -> Any:
        reads.append("acquire")
        return acquire(*a, **k)

    setattr(r.lease_store, "current", counted)  # noqa: B010 — counting stand-ins
    setattr(r.lease_store, "acquire", counted_acquire)  # noqa: B010
    assert _lease_check(r) is None
    assert reads == []
    r.lease_store.down = True
    r.gw.poll()  # the renewal fails: the poll itself reads the store, the health document after it must not
    reads.clear()
    assert _lease_check(r) == "LEASE_NOT_HELD"
    r.clock.t += dt.timedelta(minutes=5)  # and past its window by the local clock
    assert _lease_check(r) == "LEASE_NOT_HELD"
    assert reads == []  # not held is when the store is likeliest to be slow


def test_o2_the_health_document_shows_the_lease_not_held_once_a_renewal_fails_and_held_again_after_one_is_granted(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    assert _lease_check(r) is None
    r.lease_store.down = True  # the renewal fails: health says not held at once, with no store read of its own
    r.gw.poll()
    assert _lease_check(r) == "LEASE_NOT_HELD"
    r.lease_store.down = False
    r.gw.poll()
    assert _lease_check(r) is None


def test_o2_a_lease_taken_by_another_writer_shows_not_held_once_a_store_check_or_a_poll_finds_it(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    r.lease_store.rows["live-main"] = ["other", 99, r.clock() + dt.timedelta(minutes=2)]
    assert not r.lease.ok()  # an entry's store check finds it fenced, before any poll: the token goes
    assert _lease_check(r) == "LEASE_NOT_HELD"
    r.gw.poll()  # and the renewal is refused
    assert _lease_check(r) == "LEASE_NOT_HELD"


def test_o2_the_health_document_shows_a_lease_run_out_by_its_own_clock_as_not_held(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    r.clock.t += dt.timedelta(minutes=5)  # no poll renewed it: past its life by this gateway's clock
    assert _lease_check(r) == "LEASE_NOT_HELD"


def test_o2_the_lease_is_held_up_to_the_end_of_its_local_window_and_not_after(tmp_path: Path) -> None:
    from quantdesk_execution.lease.lease import SAFETY_MARGIN_S

    r = Rig(tmp_path)
    r.gw.poll()
    window = r.lease.ttl - dt.timedelta(seconds=SAFETY_MARGIN_S)  # the window starts before the round trip
    r.clock.t += window - dt.timedelta(milliseconds=1)
    assert r.lease.held()
    r.clock.t += dt.timedelta(milliseconds=1)
    assert not r.lease.held()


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
    assert seen[0] == "SET statement_timeout = 2000"  # first, before the schema query: a catalog lock is bounded too
    assert sum("statement_timeout" in q for q in seen) == 1 and len(seen) >= 3  # then the schema, then the read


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
    pages = runtime.Pages(Recording(), lambda code: code, lambda e, **f: lines.append((e, f)), Environment.LIVE)  # type: ignore[arg-type]
    pages.held("BROKER_RATE_LIMITED")
    assert calls == [] and lines == [("page_held", {"code": "BROKER_RATE_LIMITED"})]


def test_o2_a_connection_whose_setup_failed_is_not_kept() -> None:
    from quantdesk_execution.lease.lease import PostgresLeaseStore

    class Conn:
        closed = False

        def __init__(self, fail: bool) -> None:
            self.fail = fail

        def execute(self, sql: str, params: Any = None) -> Any:
            if self.fail and "CREATE" in sql.upper():
                raise TimeoutError("statement timeout")

            class R:
                def fetchone(self) -> Any:
                    return ("h", 1, True)

            return R()

        def close(self) -> None:
            raise OSError("close failed")  # stays open: only dropping it keeps it from being used again

    made: list[Conn] = []

    def connect() -> Conn:
        made.append(Conn(fail=not made))  # the first connection's schema query times out
        return made[-1]

    store = PostgresLeaseStore(connect)
    with pytest.raises(TimeoutError):
        store.current("live-main")
    assert store.current("live-main") == ("h", 1, True)  # the next read set up a new connection
    assert len(made) == 2  # the half-set-up connection was dropped even though closing it failed
