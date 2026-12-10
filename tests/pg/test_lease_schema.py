"""F14 against a real Postgres 16 set up by infra's `01-roles.sh`: execution's own connection takes and reads the
lease, its table lands in the `lease` schema, and (the control) a connection without the search path cannot."""

from __future__ import annotations

import datetime as dt
import os
from typing import Any

import pytest

from quantdesk_execution.lease.connect import connect
from quantdesk_execution.lease.lease import PostgresLeaseStore


def _env(name: str) -> str:
    return os.environ[name]


def _execution() -> Any:
    return connect(
        host=_env("QD_TEST_PG_HOST"),
        dbname=_env("QD_TEST_PG_DB"),
        user="qd_execution",
        password=_env("QD_TEST_PG_EXECUTION_PASSWORD"),
    )


def _admin() -> Any:
    import psycopg

    return psycopg.connect(
        host=_env("QD_TEST_PG_HOST"),
        dbname=_env("QD_TEST_PG_DB"),
        user=_env("QD_TEST_PG_ADMIN_USER"),
        password=_env("QD_TEST_PG_ADMIN_PASSWORD"),
        autocommit=True,
    )


def test_f14_execution_takes_and_reads_the_lease_in_the_lease_schema() -> None:
    store = PostgresLeaseStore(_execution)
    held = store.acquire("f14-ref", "f14-holder", dt.timedelta(minutes=2))
    assert held is not None
    assert store.current("f14-ref") == ("f14-holder", held.token, True)
    with _admin() as a:
        where = a.execute(
            "SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE c.relname = 'qd_execution_lease'"
        ).fetchall()
    assert where == [("lease",)]


def test_f14_control_without_the_search_path_the_lease_cannot_be_set_up() -> None:
    import psycopg

    def plain() -> Any:
        return psycopg.connect(
            host=_env("QD_TEST_PG_HOST"),
            dbname=_env("QD_TEST_PG_DB"),
            user="qd_execution",
            password=_env("QD_TEST_PG_EXECUTION_PASSWORD"),
            autocommit=True,
            connect_timeout=5,
        )

    with pytest.raises(psycopg.Error):
        PostgresLeaseStore(plain).current("f14-ref")
