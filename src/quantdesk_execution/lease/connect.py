"""The lease store's connection: autocommit, a 5 s connect timeout, and the `lease` schema first in the search path.

Infra's database init (quantdesk-infra `compose/postgres/initdb/01-roles.sh`) gives `qd_execution` its own schema,
`lease`, and takes `public` away from every role but the api's. The lease SQL names its table without a schema, so
without this search path its first statement has no schema it may create in, and the gateway never holds a lease
(F14)."""

from __future__ import annotations

from typing import Any, Final

LEASE_SCHEMA: Final = "lease"
OPTIONS: Final = f"-c search_path={LEASE_SCHEMA}"
CONNECT_TIMEOUT_S: Final = 5


def connect(*, host: str, dbname: str, user: str, password: str) -> Any:
    import psycopg

    return psycopg.connect(
        host=host,
        dbname=dbname,
        user=user,
        password=password,
        autocommit=True,
        connect_timeout=CONNECT_TIMEOUT_S,
        options=OPTIONS,
    )
