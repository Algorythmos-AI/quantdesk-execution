"""Tests against a real Postgres set up with infra's roles script (CI job `lease-db`). Skipped unless
QD_TEST_PG_HOST is set. The network guard of tests/conftest.py is lifted here: these tests talk to that server."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _no_network() -> Iterator[None]:  # overrides the guard by name, for this directory only
    yield


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get("QD_TEST_PG_HOST"):
        return
    skip = pytest.mark.skip(reason="QD_TEST_PG_HOST not set: no Postgres for the lease-db tests")
    for item in items:
        if "tests/pg/" in str(item.fspath).replace(os.sep, "/"):
            item.add_marker(skip)
