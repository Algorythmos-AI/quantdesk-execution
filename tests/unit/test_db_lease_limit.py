"""DB-0 and DB-1: a lease store that does not answer never holds the gateway.

DB-0. The statement timeout is the server's own: a server that is frozen (its process stopped, its kernel still
answering) never enforces it, and a call on a connection that is already open then waits for as long as the server
does. The limit tested here is kept on this side. `Silent` is such a server: a real socket pair whose far end reads
nothing and says nothing.

DB-1. A call given up can leave this gateway's own old session alive in the server, still holding the advisory lock.
The renewal is then not granted although the row still names this gateway: that is a store that cannot be used yet,
not another writer.

No test here can hang: whatever may block runs in a helper thread that is given a few seconds, and is let go after."""

from __future__ import annotations

import datetime as dt
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Clock, MemoryLeaseStore, Rig
from quantdesk_execution.lease.lease import Held, Lease, LeaseError, PostgresLeaseStore

LIMIT_S = 0.15  # the limit under test, made short; the shipped one is pinned by its own test
SLACK_S = 2.0  # what a busy machine may add before a test calls it a hang
TTL = dt.timedelta(minutes=2)
REF = "live-main"


def in_time(f: Callable[[], Any], limit_s: float = 5.0) -> tuple[Any, float]:
    """`f` in a helper thread: its answer (or its exception) and how long it took. Not back in time: a failure."""
    out: list[Any] = []

    def run() -> None:
        try:
            out.append(f())
        except BaseException as e:  # noqa: BLE001 — handed to the test
            out.append(e)

    t0 = time.monotonic()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(limit_s)
    took = time.monotonic() - t0
    assert out, f"still waiting for the lease store after {limit_s} s"
    return out[0], took


class Silent:
    """A server reached over a real socket: `frozen` and it answers nothing until it is thawed or the socket ends."""

    def __init__(self) -> None:
        self.frozen = False
        self.conns: list[SilentConn] = []
        self.connect_blocks: threading.Event | None = None  # set: connect waits for it (a name lookup that hangs)
        self.delay_s = 0.0

    def connect(self) -> SilentConn:
        if self.connect_blocks is not None:
            self.connect_blocks.wait(20.0)
        c = SilentConn(self)
        self.conns.append(c)
        return c

    @property
    def open(self) -> int:
        return sum(1 for c in self.conns if not c.closed)

    def end(self) -> None:
        if self.connect_blocks is not None:
            self.connect_blocks.set()
        for c in self.conns:
            c.end()


class SilentConn:
    def __init__(self, server: Silent) -> None:
        self.server, self.closed = server, False
        self.near, self.far = socket.socketpair()
        self.asked: list[str] = []

    def fileno(self) -> int:
        return self.near.fileno()

    def execute(self, sql: str, params: Any = None) -> Any:
        self.asked.append(sql)
        if self.server.delay_s:
            time.sleep(self.server.delay_s)
        if self.server.frozen and self.near.recv(1) == b"":
            raise ConnectionError("server closed the connection unexpectedly")

        class R:
            def fetchone(self) -> Any:
                if "advisory" in sql:
                    return (True,)
                if "INSERT" in sql:
                    return (1, dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
                return ("gw", 1, True)

        return R()

    def close(self) -> None:
        self.closed = True
        self.near.close()

    def end(self) -> None:
        for s in (self.near, self.far):
            try:
                s.close()
            except OSError:
                pass


def bounded(store: Any, limit_s: float = LIMIT_S) -> Any:
    from quantdesk_execution.lease.bounded import BoundedStore

    return BoundedStore(store, limit_s=limit_s)


@pytest.fixture
def server() -> Any:
    s = Silent()
    yield s
    s.end()


# ---- DB-0: one call -----------------------------------------------------------------------------------------------


def test_db0_a_call_on_an_open_connection_to_a_frozen_server_comes_back_inside_the_limit(server: Silent) -> None:
    store = bounded(PostgresLeaseStore(server.connect))
    assert store.acquire(REF, "gw", TTL) is not None
    server.frozen = True  # the connection is open and good; the server no longer answers on it
    got, took = in_time(lambda: store.acquire(REF, "gw", TTL))
    assert isinstance(got, ConnectionError)
    assert LIMIT_S <= took < LIMIT_S + SLACK_S


def test_db0_the_limit_covers_a_connect_that_hangs_too(server: Silent) -> None:
    server.connect_blocks = threading.Event()  # before any socket exists: a name lookup, a dead link
    store = bounded(PostgresLeaseStore(server.connect))
    got, took = in_time(lambda: store.current(REF))
    assert isinstance(got, ConnectionError) and took < LIMIT_S + SLACK_S


def test_db0_a_call_given_up_closes_its_connection_and_the_next_one_makes_a_new_one(server: Silent) -> None:
    store = bounded(PostgresLeaseStore(server.connect))
    store.current(REF)
    server.frozen = True
    in_time(lambda: store.current(REF))
    until = time.monotonic() + SLACK_S
    while server.open and time.monotonic() < until:
        time.sleep(0.005)
    assert server.open == 0  # closed by the thread that was using it, not left for the garbage collector
    server.frozen = False
    got, _ = in_time(lambda: store.current(REF))
    assert got == ("gw", 1, True) and len(server.conns) == 2


def test_db0_an_answer_that_comes_after_the_call_was_given_up_is_not_used_and_its_connection_is_closed() -> None:
    held = threading.Event()
    made: list[Any] = []

    class Late:
        closed = False

        def execute(self, sql: str, params: Any = None) -> Any:
            held.wait(10.0)  # no socket to shut down: the answer comes when it comes

            class R:
                def fetchone(self) -> Any:
                    return ("gw", 7, True)

            return R()

        def close(self) -> None:
            self.closed = True

    def connect() -> Late:
        made.append(Late())
        return made[-1]

    store = bounded(PostgresLeaseStore(connect))
    got, _ = in_time(lambda: store.current(REF))
    assert isinstance(got, ConnectionError)
    held.set()
    until = time.monotonic() + SLACK_S
    while not made[0].closed and time.monotonic() < until:
        time.sleep(0.005)
    assert made[0].closed
    assert store.current(REF) == ("gw", 7, True) and len(made) == 2  # the next call is a call of its own


def test_db0_the_store_s_own_error_reaches_the_caller_as_it_is(server: Silent) -> None:
    class Refusing:
        def current(self, ref: str) -> Any:
            raise PermissionError("no such schema")

    with pytest.raises(PermissionError):
        bounded(Refusing()).current(REF)


def test_db0_the_shipped_limit_is_two_seconds() -> None:
    from quantdesk_execution.lease import bounded as mod

    assert mod.LIMIT_S == 2.0


# ---- DB-0: one turn (a poll, an intent) ---------------------------------------------------------------------------


def test_db0_after_one_failure_in_a_turn_the_store_is_not_asked_again_until_the_next_turn() -> None:
    asked: list[int] = []

    class Down:
        def current(self, ref: str) -> Any:
            asked.append(1)
            raise ConnectionError("refused")

    store = bounded(Down())
    with store.turn():
        for _ in range(4):
            with pytest.raises(ConnectionError):
                store.current(REF)
        assert len(asked) == 1
    with store.turn(), pytest.raises(ConnectionError):
        store.current(REF)
    assert len(asked) == 2


def test_db0_the_limit_is_for_the_whole_turn_not_for_each_call(server: Silent) -> None:
    server.delay_s = 0.02  # every statement answers, slowly
    store = bounded(PostgresLeaseStore(server.connect), 0.4)

    def turn() -> int:
        good = 0
        with store.turn():
            for _ in range(60):
                try:
                    store.current(REF)
                    good += 1
                except ConnectionError:
                    pass
        return good

    good, took = in_time(turn)
    assert 0 < good < 60 and took < 0.4 + SLACK_S / 2


def test_db0_a_turn_inside_a_turn_does_not_start_the_limit_again() -> None:
    class Down:
        asked = 0

        def current(self, ref: str) -> Any:
            self.asked += 1
            raise ConnectionError("refused")

    down = Down()
    store = bounded(down)
    with store.turn():
        with pytest.raises(ConnectionError):
            store.current(REF)
        with store.turn(), pytest.raises(ConnectionError):
            store.current(REF)
    assert down.asked == 1


# ---- DB-0: an hour of it ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["open connection", "connect"])
def test_db0_an_hour_of_polls_against_a_frozen_server_leaves_one_thread_and_no_connection(
    server: Silent, where: str
) -> None:
    polls = 1800  # an hour at one poll every 2 s
    store = bounded(PostgresLeaseStore(server.connect), 0.002)
    before = threading.active_count()
    if where == "connect":
        server.connect_blocks = threading.Event()
    server.frozen = True
    most_threads = most_open = 0

    def hour() -> None:
        nonlocal most_threads, most_open
        for _ in range(polls):
            with store.turn():
                for _ in range(3):
                    with pytest.raises(ConnectionError):
                        store.current(REF)
            most_threads = max(most_threads, threading.active_count())
            most_open = max(most_open, server.open)

    got, _ = in_time(hour, 60.0)
    assert got is None
    assert most_threads <= before + 2  # the store's one thread, and this test's helper
    assert most_open <= 1
    if where == "connect":
        assert len(server.conns) == 0  # one connect hangs; no second is begun beside it


# ---- DB-0: the gateway --------------------------------------------------------------------------------------------


class FrozenMemory(MemoryLeaseStore):
    """The rig's lease store, which can stop answering: a call waits until it is cut off or the test ends."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.frozen = False
        self.calls = 0
        self._go = threading.Event()

    def _wait(self) -> None:
        self.calls += 1
        if self.frozen:
            self._go.wait(20.0)
            self._go.clear()
            raise ConnectionError("cut off")

    def cut(self) -> None:
        self._go.set()

    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        self._wait()
        return super().acquire(account_ref, holder, ttl)

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        self._wait()
        return super().current(account_ref)


def rig(tmp_path: Path, **kw: Any) -> tuple[Rig, FrozenMemory]:
    """The rig with a lease store that can freeze, behind the store wrapper `runtime.build` puts there."""
    r = Rig(tmp_path, **kw)
    inner = FrozenMemory(r.clock)
    r.lease_store = inner
    from quantdesk_execution import runtime

    r.lease.store = runtime.lease_store(inner, limit_s=LIMIT_S)
    r.gw.poll()
    r.arm()
    r.gw.poll()
    assert r.gw.armed()
    return r, inner


def bought(r: Rig) -> Any:
    r.quotes.set(OCC, "1.95", "2.00")
    res = r.gw.submit(
        r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300), "options_clone"
    )
    assert res.status == "accepted", res
    r.b.fill(r.b.working(OCC)[0].id)
    r.gw.poll()
    r.gw.poll()
    (t,) = r.oms.active()
    assert [o.type for o in r.b.working(OCC)] == ["stop"]
    return t


def poll(r: Rig) -> float:
    got, took = in_time(r.gw.poll)
    assert got is None, repr(got)
    return took


def test_db0_every_poll_of_a_frozen_store_ends_inside_the_limit_and_asks_the_store_once(tmp_path: Path) -> None:
    r, inner = rig(tmp_path)
    bought(r)
    inner.frozen = True
    try:
        for _ in range(5):
            asked = inner.calls
            assert poll(r) < LIMIT_S + SLACK_S
            assert inner.calls == asked + 1
            r.clock.t += dt.timedelta(seconds=2)
        assert "LEASE_LOST" in r.pages
        assert [o.type for o in r.b.working(OCC)] == ["stop"]
    finally:
        inner.cut()


def test_db0_with_the_store_frozen_a_missing_stop_is_put_back(tmp_path: Path) -> None:
    r, inner = rig(tmp_path)
    bought(r)
    inner.frozen = True
    try:
        r.b.cancel(r.b.working(OCC)[0].id)  # taken off at the broker, not by us
        r.b.settle()
        for _ in range(3):
            poll(r)
            r.clock.t += dt.timedelta(seconds=2)
        assert [o.type for o in r.b.working(OCC)] == ["stop"]
    finally:
        inner.cut()


def test_db0_with_the_store_frozen_kill_3_sells(tmp_path: Path) -> None:
    r, inner = rig(tmp_path)
    bought(r)
    r.fill_sells_when_sleeping()
    inner.frozen = True
    try:
        r.kill(3)
        poll(r)
        assert r.oms.active() == [] and r.b.working(OCC) == []
    finally:
        inner.cut()


@pytest.mark.parametrize(
    ("at", "reason"), [("15:50", "SESSION_END"), ("14:45", "EXPIRY_FLAT")], ids=["session end", "expiry"]
)
def test_db0_with_the_store_frozen_the_day_s_own_ends_still_sell(tmp_path: Path, at: str, reason: str) -> None:
    from quantdesk_core.clock import ET

    day = dt.date(2026, 12, 4) if reason == "EXPIRY_FLAT" else dt.date(2026, 12, 1)  # OCC expires on the 4th
    h, m = (int(x) for x in at.split(":"))
    end = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=ET)
    r, inner = rig(tmp_path, now=end - dt.timedelta(minutes=20))
    t = bought(r)
    r.fill_sells_when_sleeping()
    r.clock.t = end - dt.timedelta(seconds=10)
    r.gw.poll()  # the last good renewal
    assert r.oms.active()
    inner.frozen = True
    try:
        r.clock.t = end + dt.timedelta(seconds=1)
        r.quotes.set(OCC, "1.95", "2.00")
        poll(r)
        assert r.oms.active() == [] and t.exit_reason == reason
    finally:
        inner.cut()


def test_db0_with_the_store_frozen_an_intent_is_answered_and_an_entry_is_refused(tmp_path: Path) -> None:
    r, inner = rig(tmp_path)
    inner.frozen = True
    r.quotes.set(OCC, "1.95", "2.00")
    try:
        body = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
        res, took = in_time(lambda: r.gw.submit(body, "options_clone"))
        assert res.status == "refused" and "LEASE_NOT_HELD" in res.codes
        assert took < LIMIT_S + SLACK_S and r.b.working(OCC) == []
    finally:
        inner.cut()


def test_db0_the_gateway_is_built_on_a_store_with_the_limit() -> None:
    import inspect

    from quantdesk_execution import runtime

    assert "Lease(lease_store(PostgresLeaseStore(connect))" in inspect.getsource(runtime.build)


# ---- DB-1 ---------------------------------------------------------------------------------------------------------


class Orphaned:
    """A server that came back: the advisory lock is still held by some session, and the row says what it says."""

    def __init__(self) -> None:
        self.lock_free = True
        self.row: tuple[str, int, bool] | None = ("gw", 1, True)
        self.row_error = False
        self.inserts = 0
        self.closed = False

    def execute(self, sql: str, params: Any = None) -> Any:
        me = self

        class R:
            def fetchone(self) -> Any:
                if "advisory" in sql:
                    return (me.lock_free,)
                if "INSERT INTO" in sql:
                    me.inserts += 1
                    return (1, dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
                if me.row_error:
                    raise TimeoutError("statement timeout")
                return me.row

        return R()

    def close(self) -> None:
        self.closed = True


class Mono:
    t = 1000.0

    def __call__(self) -> float:
        return self.t


def orphaned() -> tuple[Lease, Orphaned, Mono]:
    c, mono = Orphaned(), Mono()
    lease = Lease(PostgresLeaseStore(lambda: c), REF, "gw", monotonic=mono)
    assert lease.acquire() and lease.token == 1
    c.lock_free = False  # our session was given up; its server side still holds the lock
    return lease, c, mono


def test_db1_a_lock_our_own_old_session_still_holds_is_a_store_that_cannot_be_reached_not_a_refusal() -> None:
    lease, c, mono = orphaned()
    mono.t += 30
    assert lease.acquire() is False and not lease.held()
    assert lease.token == 1  # what reduces a position goes on for as long as the lease last granted runs
    lease.assert_may_reduce()
    assert c.inserts == 1  # nothing was renewed without the lock


def test_db1_it_adds_nothing_to_the_local_window() -> None:
    lease, c, mono = orphaned()
    mono.t += 109.9
    lease.acquire()
    assert lease.token == 1
    mono.t += 0.2  # 110.1 s after the start of the last good renewal
    lease.acquire()
    assert lease.token is None
    with pytest.raises(LeaseError):
        lease.assert_may_reduce()


@pytest.mark.parametrize(
    "row",
    [("other", 2, True), ("other", 1, True), ("gw", 2, True), ("gw", 1, False), None],
    ids=["another holder, higher token", "another holder", "our name, higher token", "ours but expired", "no row"],
)
def test_db1_any_other_row_is_a_refusal_at_once(row: tuple[str, int, bool] | None) -> None:
    lease, c, mono = orphaned()
    c.row = row
    mono.t += 30
    assert lease.acquire() is False
    assert lease.token is None
    if row is not None and row[2]:
        if row[0] == "other":
            with pytest.raises(LeaseError):
                lease.assert_may_reduce()


def test_db1_a_row_that_cannot_be_read_is_a_refusal_as_before() -> None:
    lease, c, mono = orphaned()
    c.row_error = True
    mono.t += 30
    assert lease.acquire() is False and lease.token is None


def test_db1_a_process_that_never_held_the_lease_is_refused_by_a_row_in_its_own_name() -> None:
    c = Orphaned()
    c.lock_free = False
    lease = Lease(PostgresLeaseStore(lambda: c), REF, "gw", monotonic=Mono())
    assert lease.acquire() is False and lease.token is None and c.inserts == 0


def test_db1_the_store_itself_still_answers_none_for_another_holder() -> None:
    c = Orphaned()
    c.lock_free, c.row = False, ("other", 4, True)
    assert PostgresLeaseStore(lambda: c).acquire(REF, "gw", TTL) is None
