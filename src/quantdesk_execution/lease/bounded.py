"""The lease store with a time limit kept on this side (DB-0).

The lease store's own limits are not enough. The statement timeout is enforced by the database server, so a server
that is frozen (its process stopped, its machine's kernel still answering) never enforces it, and a call on a
connection that is already open waits for as long as the server does. The connect timeout covers only the connect, each
address of the host by itself, and not the name lookup before it. The TCP keepalive and user timeouts see a dead link,
but not a frozen process, whose kernel still acknowledges. All that while the caller holds the gateway lock, so no
kill, no session end, no stop and no page runs.

So the calls are made by one thread of the store's own, and the caller waits for the answer no longer than it has time
left. That covers every step of a call alike: the name lookup, the connect, a statement, on Linux and on macOS.

  * The limit is for a whole TURN, not for a call: one poll, or one intent. Every call in it draws on the same
    `LIMIT_S`, and after one failure the store is not asked again in that turn: the calls after it fail at once. A
    call outside any turn is a turn of its own.
  * A call that takes longer goes on without its caller, on the store's own thread: a store that is only slow (a long
    way off, a slow name lookup) would otherwise lose its connection each time, start cold inside the same limit and
    stay lost. The next renewal has the answer of the one that went on, and `late_s` says how long before it that call
    began: the lease's window runs from there (`Lease.acquire`). A row read that ends late is dropped, since no check
    may pass on an old one; so is a late error.
  * A call is ended by its own limit, `LINK_S`, at the first ask after it: its connection's socket is shut down, which
    wakes the thread wherever it waits on it, and the thread closes and drops the connection.
  * There is one thread, one call at a time and at most one connection, however long the store is away. While the
    thread is still busy with a call older than the limit, a new one fails almost at once (`ENDING_S`) and starts
    nothing.

A call that fails here raises, like any other fault of the store: `Lease` then does what it does when the store cannot
be reached (entries stop, what reduces a position goes on for as long as the lease last granted runs)."""

from __future__ import annotations

import contextlib
import datetime as dt
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any, Final

from quantdesk_execution.lease.lease import Held, LeaseLockHeld, LeaseStore

LIMIT_S: Final = 2.0  # waiting for the lease store in one turn, all its calls together
LINK_S: Final = 10.0  # one call, its connect included: after that the link is taken for dead
ENDING_S: Final = 0.05  # of a turn, at most this long for a call that has already had a whole turn's limit


class StoreUnreachable(ConnectionError):
    """The lease store gave no answer in the time this turn had left, or already failed in it."""


class _Call:
    def __init__(self, ask: Callable[[], Any], renewal: tuple[Any, ...] | None) -> None:
        self.ask, self.renewal, self.started = ask, renewal, time.monotonic()
        self.done = threading.Event()
        self.answer: Any = None
        self.error: BaseException | None = None
        self.left = False  # its caller has gone on without it
        self.given_up = False  # past its own limit


class BoundedStore:
    """A `LeaseStore` in front of another. The inner store may have `cut()` (called from the caller's thread: end the
    call under way as soon as it can be) and `discard()` (called on the store's thread once that call is over: close
    and drop its connection)."""

    def __init__(self, store: LeaseStore, *, limit_s: float = LIMIT_S, link_s: float = LINK_S) -> None:
        self._store, self._limit_s, self._link_s = store, limit_s, link_s
        self.late_s = 0.0  # the last renewal's answer: how long before it was asked for its call began
        self._callers = threading.Lock()  # one call at a time; the gateway lock already sees to it, a job has no lock
        self._state = threading.Condition()  # `_call`, and each call's `given_up` against its `done`
        self._call: _Call | None = None  # the call the thread is on, with its caller waiting or not
        self._kept: _Call | None = None  # a renewal that ended after its caller had gone on: for the next one
        self._thread: threading.Thread | None = None
        self._depth = 0  # turns open, one inside the other
        self._left_s = limit_s
        self._failed = False

    # ---- turns -----------------------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def turn(self) -> Iterator[None]:
        """One poll or one intent: its calls share one limit and one failure. A turn inside a turn is part of it. For
        the thread that holds the gateway lock."""
        if self._depth == 0:
            self._left_s, self._failed = self._limit_s, False
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1

    # ---- the store's two calls -------------------------------------------------------------------------------------
    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        got: Held | None = self._ask(lambda: self._store.acquire(account_ref, holder, ttl), (account_ref, holder, ttl))
        return got

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        got: tuple[str, int, bool] | None = self._ask(lambda: self._store.current(account_ref))
        return got

    def _ask(self, ask: Callable[[], Any], renewal: tuple[Any, ...] | None = None) -> Any:
        with self.turn():
            if self._failed or self._left_s <= 0:
                raise StoreUnreachable("the lease store already failed in this turn")
            started = time.monotonic()
            try:
                return self._answer(ask, renewal, started + self._left_s)
            except LeaseLockHeld:
                raise  # the store answered: the row may still be read in this turn
            except BaseException:
                self._failed = True
                raise
            finally:
                self._left_s -= time.monotonic() - started

    def _answer(self, ask: Callable[[], Any], renewal: tuple[Any, ...] | None, until: float) -> Any:
        if not self._callers.acquire(timeout=max(until - time.monotonic(), 0)):
            raise StoreUnreachable("another call is under way")
        try:
            asked = time.monotonic()
            with self._state:
                self._end_the_last(until)
                call = None
                if renewal is not None:
                    call, self._kept = self._kept, None
                if call is None or call.renewal != renewal:
                    call = _Call(ask, renewal)
                    if self._thread is None:
                        thread = threading.Thread(target=self._serve, name="lease-store", daemon=True)
                        thread.start()  # refused (no memory, too many threads): a failed call, tried again at the next
                        self._thread = thread
                    self._call = call
                    self._state.notify_all()
            try:
                call.done.wait(max(until - time.monotonic(), 0))
            finally:
                with self._state:  # the answer and the leaving cannot cross: one of them is first
                    call.left = not call.done.is_set()
            if call.left:
                raise StoreUnreachable("no answer in time")
            if renewal is not None:
                self.late_s = max(asked - call.started, 0.0)
            if call.error is not None:
                raise call.error
            return call.answer
        finally:
            self._callers.release()

    def _end_the_last(self, until: float) -> None:
        """Under `_state`: a call that went on without its caller is waited for until it has had one turn's limit, and
        ended once it has had its own. Raises while it is still under way: there are never two at once."""
        last, now = self._call, time.monotonic()
        if last is None:
            return
        if now - last.started >= self._link_s and not last.given_up:
            last.given_up = True
            self._cut()  # under the lock: the thread cannot be past this call while it is cut
        wait_s = min(max(ENDING_S, last.started + self._limit_s - now), until - now)
        if not self._state.wait_for(lambda: self._call is None, max(wait_s, 0)):
            raise StoreUnreachable("the last call has not ended yet")

    def _cut(self) -> None:
        cut = getattr(self._store, "cut", None)
        if cut is not None:
            with contextlib.suppress(Exception):
                cut()

    # ---- the store's thread ----------------------------------------------------------------------------------------
    def _serve(self) -> None:
        while True:
            with self._state:
                while self._call is None:
                    self._state.wait()
                call = self._call
            try:
                call.answer = call.ask()
            except BaseException as e:  # noqa: BLE001 — handed to the caller, never the end of this thread
                call.error = e
            with self._state:
                if not call.given_up:
                    self._call = None
                    if (
                        call.left
                        and call.renewal is not None
                        and (call.error is None or isinstance(call.error, LeaseLockHeld))
                    ):
                        self._kept = call
                    call.done.set()
                    self._state.notify_all()
                    continue
            discard = getattr(self._store, "discard", None)
            if discard is not None:
                with contextlib.suppress(Exception):
                    discard()
            with self._state:
                self._call = None
                self._state.notify_all()
