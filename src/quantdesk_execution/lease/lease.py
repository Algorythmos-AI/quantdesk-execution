# Ported from trading-lab-research@96b66c09 src/wt/ops/lease.py; changes: Postgres row lease with a fencing token per account_ref instead of an R2 object, checked before every send, store time not host time, any doubt refuses.
"""The account lease (H2): at most one gateway may send orders for an account, and a gateway that has lost the lease
can never send one, even if it does not know yet.

Table `qd_execution_lease (account_ref text primary key, holder text, token bigint, expires_at timestamptz)`.

  * acquire: in one statement, take the row when it is absent, ours, or expired; the token goes up by one on every
    change of holder. Time is the database's (`now()`), never this host's clock.
  * check (before EVERY send): the row must still name us, with our token, unexpired. Anything else (another holder,
    a higher token, an expired row, the database unreachable) raises `LeaseError`: entries go off, nothing is sent.
  * A session-level advisory lock on the same account is held alongside, so two live connections cannot both
    believe they hold it even inside one TTL.

The store is behind a small protocol; the Postgres one ships, tests use a double under tests/.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import os
import re
import secrets
import socket
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, Protocol

from quantdesk_core.clock import to_utc_iso

TTL: Final = dt.timedelta(minutes=2)
LOST_S: Final = 45.0  # DB-2: from this long after the last good renewal began no entry goes out, whatever the row says
SAFETY_MARGIN_S: Final = 10.0  # the local close-only window ends this long before the row can be taken over
SCHEMA_SQL: Final = """
CREATE TABLE IF NOT EXISTS qd_execution_lease (
    account_ref text PRIMARY KEY,
    holder      text NOT NULL,
    token       bigint NOT NULL,
    expires_at  timestamptz NOT NULL
)"""
ACQUIRE_SQL: Final = """
INSERT INTO qd_execution_lease AS l (account_ref, holder, token, expires_at)
VALUES (%(ref)s, %(holder)s, 1, now() + %(ttl)s::interval)
ON CONFLICT (account_ref) DO UPDATE
   SET holder = EXCLUDED.holder,
       token = CASE WHEN l.holder = EXCLUDED.holder AND l.expires_at > now() THEN l.token ELSE l.token + 1 END,
       expires_at = EXCLUDED.expires_at
 WHERE l.holder = EXCLUDED.holder OR l.expires_at <= now()
RETURNING token, expires_at"""
# DB-1: how soon the server ends this session once its link has died. Until it does, the session keeps the advisory lock
# and the lease cannot be renewed; by default that is two hours. Probed after 5 s of silence, every 2 s, ended after 3
# without an answer; and, for an answer the server sent just as the link died (it sends no probe while one is not
# acknowledged), 10 s. About 11 s either way. A client that is only slow or stopped still answers: its kernel does.
DEAD_LINK_SQL: Final = """
SELECT set_config('tcp_keepalives_idle', '5', false),
       set_config('tcp_keepalives_interval', '2', false),
       set_config('tcp_keepalives_count', '3', false),
       set_config('tcp_user_timeout', '10000', false)"""
CHECK_SQL: Final = "SELECT holder, token, expires_at > now() FROM qd_execution_lease WHERE account_ref = %(ref)s"


class LeaseError(RuntimeError):
    code = "LEASE_NOT_HELD"


class LeaseLockHeld(RuntimeError):
    """The advisory lock was not granted, and yet the row names the holder that asks, unexpired, under `token` (DB-1):
    the lock is held by an old session of that same holder, which the server has not ended yet."""

    def __init__(self, token: int) -> None:
        super().__init__("the lease lock is held by an old session")
        self.token = token


@dataclass(frozen=True)
class Held:
    token: int
    expires_at: dt.datetime


class LeaseStore(Protocol):
    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        """Take or renew the lease. None when another holder has it. Raises LeaseLockHeld when only an old session of
        this same holder stands in the way."""
        ...

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        """(holder, token, unexpired) as stored, or None when there is no row."""
        ...


def advisory_key(account_ref: str) -> int:
    return int.from_bytes(hashlib.sha256(f"qd-lease|{account_ref}".encode()).digest()[:8], "big", signed=True)


class PostgresLeaseStore:
    """The lease in Postgres. `connect` returns a psycopg connection (autocommit) using the execution role."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._new = connect
        self._conn: Any = None
        # DB-0: a second handle on the connection's socket, for `cut`. The connection itself is only ever touched by
        # the thread that makes the calls: libpq closes its own handle whenever it likes, and the number is used again
        self._line: socket.socket | None = None
        self._line_lock = threading.Lock()
        self._cut_asked = False
        self._locked = False  # this connection's session holds the advisory lock: for as long as it lives

    def _c(self) -> Any:
        if self._conn is None or getattr(self._conn, "closed", True):
            c = self._connect()
            try:
                self._hold_line(c)
                # E26 on every connection, before its first query: a read after a reconnect is bounded too
                c.execute("SET statement_timeout = 2000")
                c.execute(SCHEMA_SQL)
                c.execute(DEAD_LINK_SQL)
            except Exception:
                # a connection whose setup failed is not kept: the next read connects and sets it up again
                with contextlib.suppress(Exception):
                    c.close()
                raise
            self._conn, self._locked = c, False
        return self._conn

    def _connect(self) -> Any:
        """A new connection. psycopg's connect keeps a failed attempt, and with it the attempt's open socket, in a cycle
        between its own frame and the error it raises: one more socket for every failed try until the garbage
        collector runs. The frames it left are cleared here instead, so the socket closes with the error."""
        try:
            return self._new()
        except Exception as e:
            traceback.clear_frames(e.__traceback__)
            raise

    # ---- a call given up (lease/bounded.py) --------------------------------------------------------------------------
    def _hold_line(self, c: Any) -> None:
        """Keep a handle on the new connection's socket. A connect that was given up while it ran ends here."""
        fileno = getattr(c, "fileno", None)
        line = None if fileno is None else socket.socket(fileno=os.dup(fileno()))
        with self._line_lock:
            old, self._line = self._line, line
            cut = self._cut_asked
        if old is not None:
            old.close()
        if cut:
            raise ConnectionError("given up while connecting")

    def cut(self) -> None:
        """From another thread than the one that makes the calls: end the call under way. The socket is shut down, so
        the thread that waits on it reads its end at once, frozen server or not."""
        with self._line_lock:
            self._cut_asked = True
            if self._line is not None:
                with contextlib.suppress(OSError):  # already ended
                    self._line.shutdown(socket.SHUT_RDWR)

    def discard(self) -> None:
        """On the thread that makes the calls, once the call that was cut is over: close and drop the connection."""
        c, self._conn = self._conn, None
        with self._line_lock:
            line, self._line, self._cut_asked = self._line, None, False
        if line is not None:
            line.close()
        if c is not None:
            with contextlib.suppress(Exception):
                c.close()

    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        c = self._c()
        if not self._locked:  # once a connection: a renewal is then one round trip, which a slow link has time for
            got = c.execute("SELECT pg_try_advisory_lock(%(k)s)", {"k": advisory_key(account_ref)}).fetchone()
            if not got or not got[0]:
                # DB-1: another gateway's session holds the lock, or our own old one that the server has not ended yet
                # (a call given up while the server was frozen, a link that died). Only the row tells them apart
                cur = c.execute(CHECK_SQL, {"ref": account_ref}).fetchone()
                if cur is not None and str(cur[0]) == holder and cur[2] is True:
                    raise LeaseLockHeld(int(cur[1]))
                return None
            self._locked = True
        row = c.execute(
            ACQUIRE_SQL, {"ref": account_ref, "holder": holder, "ttl": f"{int(ttl.total_seconds())} seconds"}
        ).fetchone()
        if row is None:
            self._unlock()
            return None
        return Held(int(row[0]), row[1])

    def _unlock(self) -> None:
        """The lock without the row: another gateway's lease still runs, and it must be able to renew it (a deploy: the
        old one's session dropped, the new one asked first). All of this session's locks at once, since Postgres counts
        each grant; a session that did not confirm it is ended, which frees them too."""
        self._locked = False
        try:
            self._conn.execute("SELECT pg_advisory_unlock_all()")
        except Exception:  # noqa: BLE001 — the refusal stands either way
            self.discard()

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        row = self._c().execute(CHECK_SQL, {"ref": account_ref}).fetchone()
        return None if row is None else (str(row[0]), int(row[1]), bool(row[2]))


def holder_id(base: str = "execution") -> str:
    """E11: unique per process (host, pid and a random suffix), so a second gateway can never pass as the first
    and every new process takes a new fencing token."""
    host = re.sub(r"[^a-z0-9.-]", "-", socket.gethostname().lower())[:24] or "host"
    return f"{base}.{host}.{os.getpid()}.{secrets.token_hex(3)}"[:64]


class Lease:
    """This gateway's hold on one account's lease.

    `assert_held` before every entry: the store must name us, with our token, unexpired, and the last good renewal
    must have begun less than LOST_S ago.
    `assert_may_reduce` before every exit, stop and cancel: refused only when the store shows ANOTHER writer (a
    different holder or a higher token). When the store cannot be read, a gateway whose own lease has not yet run out
    by its own clock keeps reducing risk (close-only mode, E11): entries stop, stops and exits still go out. A
    renewal that fails because the store cannot be reached leaves that lease as it was; one the store refuses ends
    it at once."""

    def __init__(
        self,
        store: LeaseStore,
        account_ref: str,
        holder: str,
        ttl: dt.timedelta = TTL,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.store, self.account_ref, self.holder, self.ttl = store, account_ref, holder, ttl
        self.token: int | None = None
        self._mono = monotonic
        self._held_until = 0.0
        self._renewed = False  # the last renewal was granted (`held`)
        self._good_at: float | None = None  # when the last good renewal began
        self._lost = False  # the store could not be reached since then (`unrenewed_s`)
        self._fenced_at = float("-inf")  # when a row read last showed another writer
        self._answered_at = monotonic()  # the start of the last renewal the store answered, or of this process

    def acquire(self) -> bool:
        started = self._mono()  # the local window starts BEFORE the round trip, less a margin (re-review B c)
        self._renewed = False
        try:
            h = self._ask_store()
            # the answer may be that of a call which began before this one was asked for (lease/bounded.py): the store
            # counts the lease from then at the earliest, and so does the window here
            began = started - getattr(self.store, "late_s", 0.0)
            if h is not None and started >= began + self.window_s:
                raise LeaseError("LEASE_ANSWER_TOO_OLD")
        except Exception:  # noqa: BLE001 — a store that cannot be reached renews nothing, and takes nothing away
            # The lease last granted still runs by this gateway's own clock (`_held_until`: the store grants it
            # to no one else before then), so risk reduction goes on until it has run out (`assert_may_reduce`).
            # Entries are checked against the store itself (`assert_held`): they are off while its read fails
            # too, and are let through when only this renewal failed and the row can be read, ours and unexpired.
            self._lost = True
            if started >= self._held_until:
                self.token = None  # run out: nothing is held any more
            return False
        if began < self._fenced_at:
            h = None  # granted before the row was seen under another writer: it says nothing about now
        # The store answered and did not grant it: the token goes at once, with no time of grace. Whether another
        # writer has the account is then for the row to say (`assert_may_reduce`), where it can be read.
        self._good_at, self._lost = began if h is not None else None, False
        self._answered_at = began
        if h is None:
            self.token = None
            return False
        self.token = h.token
        self._held_until = began + self.window_s
        self._renewed = True
        return True

    def _ask_store(self) -> Held | None:
        """The store's answer, None when it refuses. DB-1: a lock that is held, with the row still ours under our own
        token and unexpired, is no refusal: nobody else has the account, the store only cannot renew it yet. It is
        raised, as a store that cannot be reached. Any other row is a refusal. (A row that cannot be read is a store
        that failed, like any other query of it: nobody can have taken it before our own window has ended.)"""
        try:
            return self.store.acquire(self.account_ref, self.holder, self.ttl)
        except LeaseLockHeld as e:
            if self.token is None or e.token != self.token:
                return None
            raise

    def turn(self) -> contextlib.AbstractContextManager[None]:
        """One poll or one intent (DB-0): a store with a limit of its own (lease/bounded.py) keeps it over all the
        calls made inside, and asks nothing more of a store that failed once."""
        turn = getattr(self.store, "turn", None)
        return contextlib.nullcontext() if turn is None else turn()

    def _fenced(self) -> None:
        """The store answered, and the account is not ours: an end, not an outage."""
        self.token, self._good_at, self._lost = None, None, False
        self._fenced_at = self._mono()

    @property
    def window_s(self) -> float:
        """How long after the start of a good renewal this gateway may still reduce risk with the store lost."""
        return self.ttl.total_seconds() - SAFETY_MARGIN_S

    def outage_s(self) -> float | None:
        """DB-5: as `unrenewed_s`, also for a process with no good renewal: from the store's last answer, a refusal
        too, or with none from this process's own start."""
        return self._mono() - self._answered_at if self._lost else None

    def unrenewed_s(self) -> float | None:
        """DB-2: the seconds since the last good renewal began, while the store cannot be reached (the last renewal,
        or a check made since, failed). None with a store that answered: it renewed, or it refused."""
        return self._mono() - self._good_at if self._lost and self._good_at is not None else None

    def renewal_age_s(self) -> float | None:
        """The seconds since the last good renewal began, whether or not the store was asked since."""
        return None if self._good_at is None else self._mono() - self._good_at

    def assert_held(self) -> None:
        if self.token is None:
            raise LeaseError("LEASE_NOT_HELD")
        try:
            cur = self.store.current(self.account_ref)
        except Exception as e:
            self._lost = True
            raise LeaseError("LEASE_STORE_UNREACHABLE") from e
        if cur is None:
            raise LeaseError("LEASE_MISSING")
        holder, token, live = cur
        if holder != self.holder or token != self.token:
            self._fenced()
            raise LeaseError("LEASE_FENCED")
        if not live:
            raise LeaseError("LEASE_EXPIRED")
        if (self.renewal_age_s() or 0.0) >= LOST_S:  # after the read, which can take its time
            raise LeaseError("LEASE_RENEWAL_TOO_OLD")

    def assert_may_reduce(self) -> None:
        """Raises LeaseError only when another writer is known to hold the account (E11)."""
        try:
            cur = self.store.current(self.account_ref)
        except Exception:  # noqa: BLE001 — store unreachable: our own unexpired lease still allows risk reduction
            self._lost = True
            if self.token is not None and self._mono() < self._held_until:
                return
            raise LeaseError("LEASE_STORE_UNREACHABLE") from None
        if cur is None:
            if self.token is not None and self._mono() < self._held_until:
                return
            raise LeaseError("LEASE_MISSING")
        holder, token, _ = cur
        if holder != self.holder or (self.token is not None and token != self.token):
            self._fenced()
            raise LeaseError("LEASE_FENCED")
        if self.token is None and self._mono() >= self._held_until:
            raise LeaseError("LEASE_NOT_HELD")

    def held(self) -> bool:
        """Held as the last renewal left it, by this gateway's own clock: no store read. The last renewal was granted
        and has not run out. A renewal that failed shows as not held at once, even where an entry's own store check
        (`assert_held`) can still pass. Between polls it can still say held while entries are refused (the store went
        down, or another writer took the row): that shows at the next poll. For reports built under the gateway lock
        (the health document)."""
        return self._renewed and self.token is not None and self._mono() < self._held_until

    def ok(self) -> bool:
        try:
            self.assert_held()
        except LeaseError:
            return False
        return True

    def record(self) -> dict[str, Any] | None:
        """The control@1 `lease` record for the journal."""
        if self.token is None:
            return None
        return {
            "schema": "quantdesk/control@1",
            "type": "lease",
            "account_ref": self.account_ref,
            "holder": self.holder,
            "token": self.token,
            "expires_at": to_utc_iso(dt.datetime.now(dt.UTC) + self.ttl),
        }
