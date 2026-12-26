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

import contextlib
import datetime as dt
import socket
import threading
import time
import weakref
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
        except BaseException as e:  # handed to the test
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


def ended(store: Any) -> None:
    """The call given up last is over: its connection is closed and dropped."""
    until = time.monotonic() + SLACK_S
    while store._call is not None and time.monotonic() < until:
        time.sleep(0.002)
    assert store._call is None


def bounded(store: Any, limit_s: float = LIMIT_S, link_s: float = 10.0) -> Any:
    from quantdesk_execution.lease.bounded import BoundedStore

    return BoundedStore(store, limit_s=limit_s, link_s=link_s)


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
    store = bounded(PostgresLeaseStore(server.connect), link_s=3 * LIMIT_S)
    store.current(REF)
    server.frozen = True
    in_time(lambda: store.current(REF))
    in_time(lambda: store.current(REF))
    assert server.open == 1 and len(server.conns) == 1  # the store may only be slow: not ended yet, and no second one
    time.sleep(3 * LIMIT_S)
    with store._state:
        store._end_the_last(time.monotonic() + SLACK_S)  # what the next ask does first
    ended(store)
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
        c = Late()
        made.append(c)
        return c

    store = bounded(PostgresLeaseStore(connect), link_s=LIMIT_S)
    for _ in range(2):  # the second ask gives the first call up
        got, _ = in_time(lambda: store.current(REF))
        assert isinstance(got, ConnectionError)
    held.set()
    ended(store)
    assert made[0].closed
    assert store.current(REF) == ("gw", 7, True) and len(made) == 2  # the next call is a call of its own


def test_db0_a_call_right_after_one_given_up_is_made_not_refused(server: Silent) -> None:
    """The next intent may come within a millisecond: the few it takes to close the old connection are waited for."""
    store = bounded(PostgresLeaseStore(server.connect), 0.05, link_s=0.05)
    refused = 0
    for _ in range(20):
        server.frozen = False
        with contextlib.suppress(ConnectionError):
            store.current(REF)
        server.frozen = True
        with contextlib.suppress(ConnectionError):
            store.current(REF)
        server.frozen = False
        try:
            assert store.current(REF) == ("gw", 1, True)
        except ConnectionError:
            refused += 1
    assert refused <= 2  # a busy machine may miss the few milliseconds now and then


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
    store = bounded(PostgresLeaseStore(server.connect), 0.002, link_s=0.01)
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


def test_db0_a_connect_that_timed_out_leaves_no_socket_for_the_garbage_collector() -> None:
    """psycopg's connect keeps the errors of its attempts in a local list, and each error's traceback keeps that same
    frame, so a timed-out attempt's socket stays open until a garbage collection happens to run. Measured against a
    paused server: one more open socket for each failed connect."""
    import gc

    socks: list[socket.socket] = []

    def connect() -> Any:  # psycopg.Connection.connect in small: the same cycle
        near, _far = socket.socketpair()
        socks.append(near)
        errors = []

        def attempt() -> Any:
            keep = near  # noqa: F841 — the attempt's own hold on its socket
            yield

        gen = attempt()
        next(gen)
        try:
            raise TimeoutError("connection timeout expired")
        except TimeoutError as e:
            errors.append(e)
        raise errors[-1]

    alive = weakref.WeakSet[socket.socket]()
    store = PostgresLeaseStore(connect)
    gc.disable()
    try:
        for _ in range(5):
            with pytest.raises(TimeoutError):
                store.current(REF)
            alive.add(socks.pop())
        assert len(alive) == 0
    finally:
        gc.enable()


def test_db0_a_lock_held_by_an_old_session_is_an_answer_and_the_row_is_still_read_in_that_turn() -> None:
    from quantdesk_execution.lease.lease import LeaseLockHeld

    class Old:
        def acquire(self, *_: Any) -> Any:
            raise LeaseLockHeld(1)

        def current(self, ref: str) -> Any:
            return ("gw", 1, True)

    store = bounded(Old())
    with store.turn():
        with pytest.raises(LeaseLockHeld):
            store.acquire(REF, "gw", TTL)
        assert store.current(REF) == ("gw", 1, True)


def test_db0_an_error_of_any_kind_ends_the_asking_for_that_turn() -> None:
    asked: list[int] = []

    class Refusing:
        def current(self, ref: str) -> Any:
            asked.append(1)
            raise PermissionError("no such schema")

    store = bounded(Refusing())
    with store.turn():
        for _ in range(3):
            with pytest.raises(OSError):
                store.current(REF)
    assert len(asked) == 1


def test_db0_a_call_waits_only_for_what_the_turn_has_left(server: Silent) -> None:
    store = bounded(PostgresLeaseStore(server.connect), 0.6)
    store.current(REF)
    with store.turn():
        server.delay_s = 0.45
        store.current(REF)
        server.delay_s, server.frozen = 0.0, True
        _, took = in_time(lambda: store.current(REF))
    assert took < 0.4  # 0.15 s are left, and not a limit of its own


def test_db0_a_connect_that_ends_after_it_was_given_up_is_closed_and_asked_nothing(server: Silent) -> None:
    server.connect_blocks = threading.Event()
    store = bounded(PostgresLeaseStore(server.connect), link_s=LIMIT_S)
    for _ in range(2):  # the second ask gives the first call up
        in_time(lambda: store.current(REF))
    server.connect_blocks.set()
    ended(store)
    assert server.conns[0].closed and server.conns[0].asked == []


class Timed:
    """A store whose calls take the times given, one after another (then none), and end as they are told to."""

    def __init__(self, *takes: float, error: BaseException | None = None, granted: bool = True) -> None:
        self.takes, self.error, self.granted = list(takes), error, granted
        self.asked: list[str] = []

    def _take(self, what: str) -> None:
        self.asked.append(what)
        if self.takes:
            time.sleep(self.takes.pop(0))

    def acquire(self, *_: Any) -> Held | None:
        self._take("acquire")
        error, self.error = self.error, None
        if error is not None:
            raise error
        return Held(1, dt.datetime(2026, 1, 1, tzinfo=dt.UTC)) if self.granted else None

    def current(self, ref: str) -> tuple[str, int, bool]:
        self._take("current")
        return ("gw", 1, True)


def test_db0_a_grant_that_came_late_is_still_there_after_the_row_was_read() -> None:
    inner = Timed(0.4)
    store = bounded(inner)
    assert isinstance(in_time(lambda: store.acquire(REF, "gw", TTL))[0], ConnectionError)
    time.sleep(0.6)
    assert store.current(REF) == ("gw", 1, True)
    assert store.acquire(REF, "gw", TTL) is not None and inner.asked == ["acquire", "current"]


def test_db0_a_row_read_that_came_late_is_never_a_renewal() -> None:
    inner = Timed(0.4)
    store = bounded(inner)
    assert isinstance(in_time(lambda: store.current(REF))[0], ConnectionError)
    time.sleep(0.6)
    assert isinstance(store.acquire(REF, "gw", TTL), Held) and inner.asked == ["current", "acquire"]


@pytest.mark.parametrize("granted", [True, False])
def test_db0_how_late_an_answer_is_is_told_anew_for_every_renewal(granted: bool) -> None:
    """Also for a refusal, after a grant that came late, and a prompt answer after either."""
    inner = Timed(0.4, granted=granted)
    store = bounded(inner)
    in_time(lambda: store.acquire(REF, "gw", TTL))
    time.sleep(0.6)
    assert (store.acquire(REF, "gw", TTL) is not None) is granted and store.late_s >= 0.6
    store.acquire(REF, "gw", TTL)
    assert store.late_s < 0.3 and inner.asked == ["acquire", "acquire"]


def test_db0_a_call_left_early_is_waited_for_until_it_has_had_a_turn_s_limit_and_no_longer_than_it_takes() -> None:
    inner = Timed(1.5, 1.0)
    store = bounded(inner, 2.0)
    with store.turn():
        store.current(REF)
        with pytest.raises(ConnectionError):  # what the turn has left, 0.5 s, is not enough for it
            store.acquire(REF, "gw", TTL)
    got, took = in_time(lambda: store.acquire(REF, "gw", TTL))
    assert isinstance(got, Held) and inner.asked == ["current", "acquire"]
    assert took < 1.2  # it ends after 0.5 s more, and the wait ends with it, not 1.5 s on


def test_db0_waiting_for_the_last_call_never_takes_more_than_the_turn_has_left() -> None:
    store = bounded(Timed(0.4, 6.0), 3.0)
    with store.turn():
        store.current(REF)
        store._left_s = 0.1  # the turn is nearly over: this call is left almost as soon as it began
        with pytest.raises(ConnectionError):
            store.current(REF)
    t0 = time.monotonic()
    with store._state, pytest.raises(ConnectionError):
        store._end_the_last(t0 + 0.2)
    assert time.monotonic() - t0 < 1.5  # and not the 2.9 s that call may still have


def test_db0_a_call_that_has_had_its_turn_holds_the_next_one_up_for_a_moment_only() -> None:
    inner = Timed(6.0)
    store = bounded(inner, 1.0)
    in_time(lambda: store.current(REF))
    got, took = in_time(lambda: store.current(REF))
    assert isinstance(got, ConnectionError) and took < 0.7 and inner.asked == ["current"]


def test_db0_a_late_word_of_our_own_old_session_is_the_answer_of_the_next_renewal() -> None:
    from quantdesk_execution.lease.lease import LeaseLockHeld

    inner = Timed(0.4, error=LeaseLockHeld(1))
    store = bounded(inner)
    in_time(lambda: store.acquire(REF, "gw", TTL))
    time.sleep(0.6)
    with pytest.raises(LeaseLockHeld):
        store.acquire(REF, "gw", TTL)
    assert inner.asked == ["acquire"]


# ---- DB-0: a store that is slow and not away ----------------------------------------------------------------------


class Slow:
    """A healthy server a round trip of `d` s away: every statement, and the connect, takes that long."""

    def __init__(self, d: float = 0.0) -> None:
        self.d, self.connect_s = d, d
        self.row: list[Any] | None = None  # holder, token
        self.conns: list[Any] = []
        self.asked: list[str] = []
        self.inside = self.most = 0

    def connect(self) -> Any:
        me = self
        time.sleep(self.connect_s)

        class Conn:
            closed = False

            def execute(self, sql: str, params: Any = None) -> Any:
                me.inside += 1
                me.most = max(me.most, me.inside)
                time.sleep(me.d)
                me.inside -= 1
                if self.closed:
                    raise ConnectionError("server closed the connection unexpectedly")
                me.asked.append(sql)
                out: Any = None
                if "advisory" in sql:
                    out = (True,)
                elif "INSERT" in sql:
                    if me.row is None or me.row[0] == params["holder"]:
                        me.row = me.row or [params["holder"], 1]
                        out = (me.row[1], dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
                elif "SELECT holder" in sql:
                    out = None if me.row is None else (*me.row, True)
                return type("R", (), {"fetchone": lambda _: out})()

            def close(self) -> None:
                self.closed = True

        self.conns.append(Conn())
        return self.conns[-1]


def polls_until_held(lease: Lease, gap_s: float = 0.1, limit_s: float = 5.0) -> int:
    until, n = time.monotonic() + limit_s, 1
    while not lease.acquire():
        assert time.monotonic() < until, "a healthy store stayed lost"
        time.sleep(gap_s)
        n += 1
    return n


def test_db0_a_connect_and_its_setup_that_take_longer_than_the_limit_still_end_in_a_renewal() -> None:
    slow = Slow(0.05)  # six steps of 0.05 s before the first grant, and a limit of 0.15 s
    lease = Lease(bounded(PostgresLeaseStore(slow.connect)), REF, "gw")
    t0 = time.monotonic()
    assert lease.acquire() is False and time.monotonic() - t0 < LIMIT_S + SLACK_S
    polls_until_held(lease)
    assert len(slow.conns) == 1 and slow.most == 1  # one connection, and never two calls at once
    slow.conns[0].closed = True  # the server ended the session once
    polls_until_held(lease)
    assert len(slow.conns) == 2 and slow.most == 1 and lease.token == 1


def test_db0_a_name_lookup_longer_than_the_limit_still_ends_in_a_renewal() -> None:
    slow = Slow()
    slow.connect_s = 0.3
    lease = Lease(bounded(PostgresLeaseStore(slow.connect)), REF, "gw")
    assert lease.acquire() is False
    polls_until_held(lease)
    assert len(slow.conns) == 1


def test_db0_a_renewal_on_a_good_connection_is_one_statement() -> None:
    slow = Slow()
    lease = Lease(bounded(PostgresLeaseStore(slow.connect)), REF, "gw")
    assert lease.acquire()
    slow.asked.clear()
    assert lease.acquire() and len(slow.asked) == 1 and "INSERT" in slow.asked[0]
    slow.conns[0].closed = True
    assert lease.acquire()  # a new session holds no lock before it has asked for it
    assert sum("advisory" in q for q in slow.asked) == 1


def test_db0_the_window_of_a_renewal_picked_up_later_runs_from_the_start_of_its_call() -> None:
    slow = Slow()
    slow.connect_s = 0.4
    lease = Lease(bounded(PostgresLeaseStore(slow.connect)), REF, "gw")
    before = time.monotonic()
    assert lease.acquire() is False
    time.sleep(0.6)
    assert lease.acquire()
    assert lease._good_at is not None and lease._good_at <= before + 0.05
    assert lease._held_until <= before + 0.05 + lease.window_s
    assert lease.acquire()  # and one answered in its own turn from its own
    assert lease._good_at > before + 0.5


class Kept:
    """A store whose next answer comes from a call that began `late_s` before it is asked for."""

    def __init__(self) -> None:
        self.late_s = 0.0
        self.down = self.refuses = False
        self.row: tuple[str, int, bool] = ("gw", 1, True)

    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        if self.down:
            raise ConnectionError("away")
        return None if self.refuses else Held(1, dt.datetime(2026, 1, 1, tzinfo=dt.UTC))

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        if self.down:
            raise ConnectionError("away")
        return self.row


def test_db2_a_row_that_cannot_be_read_between_two_renewals_begins_the_outage_and_another_writer_ends_it() -> None:
    mono, store = Mono(), Kept()
    lease = Lease(store, REF, "gw", monotonic=mono)
    for check in (lease.assert_held, lease.assert_may_reduce):
        store.down = False
        assert lease.acquire() and lease.unrenewed_s() is None
        store.down = True
        mono.t += 5
        with contextlib.suppress(LeaseError):
            check()
        assert lease.unrenewed_s() == lease.outage_s() == 5
    store.down, store.row = False, ("other", 2, True)
    with pytest.raises(LeaseError):
        lease.assert_may_reduce()
    assert lease.unrenewed_s() is None and lease.outage_s() is None


def test_db0_a_renewal_picked_up_after_its_own_window_grants_nothing() -> None:
    mono, store = Mono(), Kept()
    lease = Lease(store, REF, "gw", monotonic=mono)
    store.late_s = 109.0
    assert lease.acquire() and lease.held()
    mono.t += 1.0
    assert not lease.held()
    store.late_s = 110.0
    assert lease.acquire() is False and lease.token is None and not lease.held()


def test_db0_a_refusal_is_a_refusal_however_old() -> None:
    mono, store = Mono(), Kept()
    lease = Lease(store, REF, "gw", monotonic=mono)
    assert lease.acquire()
    mono.t += 300
    store.refuses, store.late_s = True, 200.0
    assert lease.acquire() is False and lease.token is None
    assert lease.outage_s() is None  # another writer, and no outage


@pytest.mark.parametrize("refuses", [False, True])
def test_db2_an_outage_counts_from_the_start_of_the_last_call_answered(refuses: bool) -> None:
    mono, store = Mono(), Kept()
    lease = Lease(store, REF, "gw", monotonic=mono)
    mono.t += 50
    store.refuses, store.late_s = refuses, 6.0
    assert lease.acquire() is not refuses
    mono.t += 10
    store.down = True
    assert lease.acquire() is False and lease.outage_s() == 16


def test_db0_a_renewal_that_began_before_another_writer_was_seen_is_not_used() -> None:
    mono, store = Mono(), Kept()
    lease = Lease(store, REF, "gw", monotonic=mono)
    assert lease.acquire()
    mono.t += 10
    store.row = ("other", 2, True)
    with pytest.raises(LeaseError):
        lease.assert_may_reduce()
    mono.t += 2
    store.late_s = 5.0  # this renewal was granted before the row was read
    assert lease.acquire() is False and lease.token is None
    store.late_s = 1.0
    assert lease.acquire()


def test_db0_a_row_read_that_comes_late_is_never_the_answer_to_a_later_check() -> None:
    slow = Slow()
    slow.row = ["gw", 1]
    store = bounded(PostgresLeaseStore(slow.connect))
    assert store.current(REF) == ("gw", 1, True)
    slow.d = 0.25
    with pytest.raises(ConnectionError):
        store.current(REF)
    time.sleep(0.3)
    slow.d, slow.row = 0.0, ["other", 2]
    assert store.current(REF) == ("other", 2, True)
    assert len(slow.conns) == 1  # its connection is good, and kept


def test_db0_a_refusal_that_comes_late_is_a_refusal_and_not_an_outage() -> None:
    slow = Slow(0.2)  # no statement ever ends inside the turn that asked it
    slow.row, slow.connect_s = ["other", 5], 0.0
    lease = Lease(bounded(PostgresLeaseStore(slow.connect)), REF, "gw")
    assert lease.acquire() is False and lease.outage_s() is not None
    time.sleep(1.5)
    assert lease.acquire() is False and lease.outage_s() is None


def test_db0_a_late_error_is_not_the_answer_of_the_next_call() -> None:
    slow = Slow()
    inner = PostgresLeaseStore(slow.connect)
    bad, fails = [True], threading.Event()

    class Once:
        def acquire(self, *a: Any) -> Any:
            if bad.pop() if bad else False:
                fails.wait(20.0)
                raise ConnectionError("connection timeout expired")
            return inner.acquire(*a)

    store = bounded(Once())
    lease = Lease(store, REF, "gw")
    assert lease.acquire() is False and store._call is not None  # its caller has gone on, the call has not ended
    fails.set()
    ended(store)  # the late error is there: waited for, however busy the machine is
    store._limit_s = SLACK_S  # and time for a good answer on a busy machine; an old failure is told at once
    assert lease.acquire()  # asked again at once, not told of the old failure


def test_db0_the_shipped_limit_of_a_call_is_ten_seconds() -> None:
    from quantdesk_execution.lease import bounded as mod

    assert mod.LINK_S == 10.0


def test_db0_with_a_slow_healthy_store_the_lease_is_held_nothing_latches_and_nothing_is_sent(tmp_path: Path) -> None:
    r, _ = rig(tmp_path)
    bought(r)
    slow = Slow(0.11)  # of a limit of 0.15 s, as 1.5 s of 2 s
    slow.row = ["gw", r.lease.token]
    r.lease.holder = "gw"
    r.lease.store = bounded(PostgresLeaseStore(slow.connect))
    sent, held = len(r.b.placed), []
    for _ in range(40):
        assert poll(r) < LIMIT_S + SLACK_S
        held.append(r.lease.held())
        time.sleep(0.15)
        r.clock.t += dt.timedelta(seconds=4)
    assert all(held[8:]) and not r.gw.latches.active(r.gw.ny_date()) and r.gw.armed()
    assert len(r.b.placed) == sent and len(slow.conns) == 1 and slow.most == 1


def test_db0_a_thread_that_could_not_be_started_is_a_failed_call_and_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real, refuse = threading.Thread.start, [True, True]

    def start(self: threading.Thread) -> None:
        if self.name == "lease-store" and refuse:
            refuse.pop()
            raise RuntimeError("can't start new thread")
        real(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    lease = Lease(bounded(PostgresLeaseStore(Slow().connect)), REF, "gw")
    t0 = time.monotonic()
    assert [lease.acquire() for _ in range(3)] == [False, False, True]
    assert time.monotonic() - t0 < LIMIT_S  # and nobody waited for a call that was never begun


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
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    r.gw.poll()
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
            assert inner.calls <= asked + 1  # none at all when the call given up before is still closing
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


def test_db0_a_poll_asks_a_store_that_fails_at_once_only_once(tmp_path: Path) -> None:
    r, inner = rig(tmp_path)
    bought(r)
    r.fill_sells_when_sleeping(OCC)
    inner.down = True
    r.kill(3)
    asked = inner.calls
    poll(r)
    assert r.oms.active() == [] and inner.calls == asked + 1  # not again before the cancel and before the sell


def test_db0_with_the_store_frozen_kill_3_sells(tmp_path: Path) -> None:
    r, inner = rig(tmp_path)
    bought(r)
    r.fill_sells_when_sleeping(OCC)
    inner.frozen = True
    try:
        r.kill(3)
        asked = inner.calls
        assert poll(r) < LIMIT_S + SLACK_S
        assert r.oms.active() == [] and r.b.working(OCC) == []
        assert inner.calls == asked + 1  # the renewal; the checks before the cancel and the sell do not wait again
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
    r.fill_sells_when_sleeping(OCC)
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

    assert "Lease(lease_store(PostgresLeaseStore(connect))," in inspect.getsource(runtime.build)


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
    lease.store._conn = None  # type: ignore[attr-defined]  # and the next renewal comes on a new one
    return lease, c, mono


def test_db1_a_lock_our_own_old_session_still_holds_is_a_store_that_cannot_be_reached_not_a_refusal() -> None:
    lease, c, mono = orphaned()
    mono.t += 30
    assert lease.acquire() is False and not lease.held()
    assert lease.token == 1  # what reduces a position goes on for as long as the lease last granted runs
    lease.assert_may_reduce()
    assert c.inserts == 1  # nothing was renewed without the lock


def test_db1_it_adds_nothing_to_the_local_window() -> None:
    lease, _, mono = orphaned()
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
    if row is not None and row[0] == "other":
        with pytest.raises(LeaseError):
            lease.assert_may_reduce()


def test_db1_a_row_that_cannot_be_read_is_a_store_that_failed_and_adds_nothing_to_the_local_window() -> None:
    lease, c, mono = orphaned()
    c.row_error = True
    mono.t += 30
    assert lease.acquire() is False and lease.token == 1 and not lease.held()
    lease.assert_may_reduce()  # ours by our own clock: nobody can have taken the row before it has run out
    mono.t += 80.1
    with pytest.raises(LeaseError):
        lease.assert_may_reduce()


def test_db1_a_process_that_never_held_the_lease_is_refused_by_a_row_in_its_own_name() -> None:
    c = Orphaned()
    c.lock_free = False
    lease = Lease(PostgresLeaseStore(lambda: c), REF, "gw", monotonic=Mono())
    assert lease.acquire() is False and lease.token is None and c.inserts == 0


class Locks:
    """Sessions that share one advisory lock, counted as Postgres counts it, and one row."""

    def __init__(self) -> None:
        self.held: dict[int, int] = {}
        self.row = ("gw-old", True)
        self.fail_unlock = False

    def connect(self) -> Any:
        me = self

        class Conn:
            closed = False

            def execute(self, sql: str, params: Any = None) -> Any:
                out: Any = None
                if "pg_advisory_unlock" in sql:
                    if me.fail_unlock:
                        raise ConnectionError("no answer")
                    me.held.pop(id(self), None)
                elif "advisory" in sql:
                    out = (not me.held or id(self) in me.held,)
                    if out[0]:
                        me.held[id(self)] = me.held.get(id(self), 0) + 1
                elif "INSERT" in sql and (me.row[0] == params["holder"] or not me.row[1]):
                    me.row = (params["holder"], True)
                    out = (1, dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
                elif "SELECT holder" in sql:
                    out = (me.row[0], 1, me.row[1])
                return type("R", (), {"fetchone": lambda _: out})()

            def close(self) -> None:
                self.closed = True
                me.held.pop(id(self), None)

        return Conn()


@pytest.mark.parametrize("fail_unlock", [False, True])
def test_db1_a_gateway_that_got_the_lock_and_not_the_row_lets_the_lock_go_at_once(fail_unlock: bool) -> None:
    """A deploy: the old gateway's session drops, the new one asks first. With the lock kept neither could renew."""
    server = Locks()
    server.fail_unlock = fail_unlock
    old = Lease(PostgresLeaseStore(server.connect), REF, "gw-old", monotonic=Mono())
    new = Lease(PostgresLeaseStore(server.connect), REF, "gw-new", monotonic=Mono())
    assert old.acquire() and not new.acquire()
    old.store._conn.close()  # type: ignore[attr-defined]
    for _ in range(3):
        assert new.acquire() is False and new.outage_s() is None  # refused by the row: another writer
        assert server.held == {}
    assert old.acquire() and old.token == 1
    server.row = ("gw-old", False)
    old.store._conn.close()  # type: ignore[attr-defined]
    assert new.acquire() and len(server.held) == 1


def test_db1_the_store_itself_still_answers_none_for_another_holder() -> None:
    c = Orphaned()
    c.lock_free, c.row = False, ("other", 4, True)
    assert PostgresLeaseStore(lambda: c).acquire(REF, "gw", TTL) is None


def test_db1_every_connection_asks_the_server_to_end_it_soon_after_its_link_dies(server: Silent) -> None:
    """Measured: after a link that was dead for 60 s the server kept our old session, and the lock, for 22 s more; after
    150 s, for longer than a minute. With these settings the server ends the session while the link is still dead."""
    store = PostgresLeaseStore(server.connect)
    store.current(REF)
    store.current(REF)
    asked = [q for q in server.conns[0].asked if "tcp_keepalives" in q]
    assert len(asked) == 1  # once a connection
    for name, value in (("idle", 5), ("interval", 2), ("count", 3)):
        assert f"set_config('tcp_keepalives_{name}', '{value}', false)" in asked[0]
    # with an answer of its own still unacknowledged a server sends no keepalive: that wait has a limit of its own
    assert "set_config('tcp_user_timeout', '10000', false)" in asked[0]
