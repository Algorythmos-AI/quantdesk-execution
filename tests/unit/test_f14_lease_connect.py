"""F14: execution's lease connection puts the `lease` schema first in its search path (infra's roles give
`qd_execution` that schema and no rights in `public`), with autocommit and a 5 s connect timeout."""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from quantdesk_execution.lease import connect as lease_connect


def test_f14_the_lease_connection_searches_the_lease_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    fake = types.ModuleType("psycopg")
    fake.connect = lambda **kw: seen.update(kw) or "conn"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    assert lease_connect.connect(host="h", dbname="d", user="u", password="p") == "conn"
    assert seen["options"] == "-c search_path=lease"
    assert seen["autocommit"] is True and seen["connect_timeout"] == 5
    assert (seen["host"], seen["dbname"], seen["user"], seen["password"]) == ("h", "d", "u", "p")
