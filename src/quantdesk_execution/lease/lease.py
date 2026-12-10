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
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, Protocol

from quantdesk_core.clock import to_utc_iso

TTL: Final = dt.timedelta(minutes=2)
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
CHECK_SQL: Final = "SELECT holder, token, expires_at > now() FROM qd_execution_lease WHERE account_ref = %(ref)s"


class LeaseError(RuntimeError):
    code = "LEASE_NOT_HELD"


@dataclass(frozen=True)
class Held:
    token: int
    expires_at: dt.datetime


class LeaseStore(Protocol):
    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        """Take or renew the lease. None when another holder has it."""
        ...

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        """(holder, token, unexpired) as stored, or None when there is no row."""
        ...


def advisory_key(account_ref: str) -> int:
    return int.from_bytes(hashlib.sha256(f"qd-lease|{account_ref}".encode()).digest()[:8], "big", signed=True)


class PostgresLeaseStore:
    """The lease in Postgres. `connect` returns a psycopg connection (autocommit) using the execution role."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect
        self._conn: Any = None

    def _c(self) -> Any:
        if self._conn is None or getattr(self._conn, "closed", True):
            c = self._connect()
            try:
                # E26 on every connection, before its first query: a read after a reconnect is bounded too
                c.execute("SET statement_timeout = 2000")
                c.execute(SCHEMA_SQL)
            except Exception:
                # a connection whose setup failed is not kept: the next read connects and sets it up again
                with contextlib.suppress(Exception):
                    c.close()
                raise
            self._conn = c
        return self._conn

    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        c = self._c()
        c.execute("SET statement_timeout = 2000")  # E26: a blocked lease query never hangs the poll
        got = c.execute("SELECT pg_try_advisory_lock(%(k)s)", {"k": advisory_key(account_ref)}).fetchone()
        if not got or not got[0]:
            return None
        row = c.execute(
            ACQUIRE_SQL, {"ref": account_ref, "holder": holder, "ttl": f"{int(ttl.total_seconds())} seconds"}
        ).fetchone()
        return None if row is None else Held(int(row[0]), row[1])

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

    `assert_held` before every entry: the store must name us, with our token, unexpired.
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

    def acquire(self) -> bool:
        started = self._mono()  # the local window starts BEFORE the round trip, less a margin (re-review B c)
        self._renewed = False
        try:
            h = self.store.acquire(self.account_ref, self.holder, self.ttl)
        except Exception:  # noqa: BLE001 — a store that cannot be reached renews nothing, and takes nothing away
            # The lease last granted still runs by this gateway's own clock (`_held_until`: the store grants it
            # to no one else before then), so risk reduction goes on until it has run out (`assert_may_reduce`).
            # Entries are checked against the store itself (`assert_held`): they are off while its read fails
            # too, and are let through when only this renewal failed and the row can be read, ours and unexpired.
            if started >= self._held_until:
                self.token = None  # run out: nothing is held any more
            return False
        # The store answered and did not grant it: the token goes at once, with no time of grace. Whether another
        # writer has the account is then for the row to say (`assert_may_reduce`), where it can be read.
        if h is None:
            self.token = None
            return False
        self.token = h.token
        self._held_until = started + self.ttl.total_seconds() - SAFETY_MARGIN_S
        self._renewed = True
        return True

    def assert_held(self) -> None:
        if self.token is None:
            raise LeaseError("LEASE_NOT_HELD")
        try:
            cur = self.store.current(self.account_ref)
        except Exception as e:
            raise LeaseError("LEASE_STORE_UNREACHABLE") from e
        if cur is None:
            raise LeaseError("LEASE_MISSING")
        holder, token, live = cur
        if holder != self.holder or token != self.token:
            self.token = None
            raise LeaseError("LEASE_FENCED")
        if not live:
            raise LeaseError("LEASE_EXPIRED")

    def assert_may_reduce(self) -> None:
        """Raises LeaseError only when another writer is known to hold the account (E11)."""
        try:
            cur = self.store.current(self.account_ref)
        except Exception:  # noqa: BLE001 — store unreachable: our own unexpired lease still allows risk reduction
            if self.token is not None and self._mono() < self._held_until:
                return
            raise LeaseError("LEASE_STORE_UNREACHABLE") from None
        if cur is None:
            if self.token is not None and self._mono() < self._held_until:
                return
            raise LeaseError("LEASE_MISSING")
        holder, token, _ = cur
        if holder != self.holder or (self.token is not None and token != self.token):
            self.token = None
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
