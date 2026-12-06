"""The journal (outbox/journal.py), pinned exactly: the genesis record `create` writes, the `missing` and `healthy`
flags a journal starts with, the lenient reader of a broken chain, `append` (validation, return value, seq, write
times, failing closed once), `lag_ms`, `try_recover`, the nearest-rank `p95` and the fields `order_event` builds."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from quantdesk_core import ledger

from quantdesk_execution.outbox import journal as journal_mod
from quantdesk_execution.outbox.journal import Journal, JournalError, order_event, p95
from quantdesk_execution.types import BrokerOrder

T0 = dt.datetime(2026, 12, 7, 15, 0, tzinfo=dt.UTC)
INTENT = "qd-orb-20261207-0123456789abcdef"
CID = INTENT + "-e0"
TORN = "the journal ends with a torn line"


def _doc(engine: str = "orb", now: dt.datetime = T0, seq: int = 0) -> dict[str, Any]:
    return order_event(
        "sent", seq=seq, intent_id=INTENT, engine=engine, account_ref="live-main", client_order_id=CID, now=now
    )


def _new(tmp_path: Path, failures: list[str] | None = None) -> Journal:
    path = tmp_path / "j.jsonl"
    Journal.create(path, "live-main", T0)
    return Journal(path, None if failures is None else failures.append)


def _tear(j: Journal) -> bytes:
    """Leave a torn last line: every later ledger write fails. Returns the intact bytes (to recover)."""
    good = j.path.read_bytes()
    j.path.write_bytes(good + b'{"torn":')
    return good


def _order(**kw: Any) -> BrokerOrder:
    base: dict[str, Any] = {
        "id": "b-1",
        "client_order_id": CID,
        "symbol": "ABC",
        "side": "buy",
        "qty": 3,
        "filled_qty": 0,
        "type": "limit",
        "limit_price": Decimal("10"),
        "stop_price": None,
        "tif": "day",
        "status": "new",
    }
    base.update(kw)
    return BrokerOrder(**base)


def test_create_writes_one_exact_disarm_genesis_record(tmp_path: Path) -> None:
    j = Journal.create(tmp_path / "j.jsonl", "live-main", T0)
    assert j.records() == [
        {
            "schema": "quantdesk/control@1",
            "type": "disarm",
            "account_ref": "live-main",
            "reason_code": "OWNER",
            "actor": "execution",
            "ts": "2026-12-07T15:00:00+00:00",
            "prev_sha256": "0" * 64,
        }
    ]
    assert j.seq == 1
    assert j.healthy is True
    assert j.missing is False
    assert j.problems == []


def test_a_journal_is_missing_only_when_its_path_holds_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    absent = Journal(tmp_path / "none.jsonl")
    assert absent.missing is True
    assert absent.healthy is False
    assert absent.seq == 0
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    under_a_file = Journal(blocker / "j.jsonl")  # unreadable (not a directory), and nothing exists there
    assert under_a_file.problems != ["missing"]
    assert under_a_file.missing is True
    broken = tmp_path / "broken.jsonl"
    broken.write_bytes(b'{"a": 1}\n')
    jb = Journal(broken)
    assert jb.missing is False
    assert jb.healthy is False
    intact = _new(tmp_path)
    assert intact.missing is False
    # the chain check said "missing", but the journal was there by the time it was looked at
    monkeypatch.setattr(ledger, "verify_chain", lambda p: ["missing"])
    raced = Journal(intact.path)
    assert raced.missing is True
    assert raced.healthy is False


def test_a_broken_journal_is_read_leniently_line_by_line(tmp_path: Path) -> None:
    path = tmp_path / "broken.jsonl"
    path.write_bytes(b'{"a": 1}\nnot json\n[1, 2]\n{"b": 2}\n{"c": 3}\n{"torn": ')
    j = Journal(path)
    assert j.problems
    assert j.healthy is False
    assert j.records() == [{"a": 1}, {"b": 2}, {"c": 3}]
    assert j.seq == 3


def test_a_failed_write_fails_closed_once_and_keeps_every_record_in_the_backlog(tmp_path: Path) -> None:
    failures: list[str] = []
    j = _new(tmp_path, failures)
    _tear(j)
    first, second = _doc(seq=1), _doc(seq=2)
    with pytest.raises(JournalError) as e1:
        j.append(first)
    assert str(e1.value) == TORN
    assert j.healthy is False
    assert failures == [TORN]
    with pytest.raises(JournalError) as e2:
        j.append(second)
    assert str(e2.value) == "journal unhealthy"
    assert j.healthy is False
    assert failures == [TORN]
    assert j.backlog == [first, second]
    assert j.seq == 1


def test_append_refuses_an_invalid_document_with_its_contract_name(tmp_path: Path) -> None:
    j = _new(tmp_path)
    bad = {**_doc(), "seq": -1}
    with pytest.raises(ValueError, match=r"^not a valid order_event document$"):
        j.append(bad)
    with pytest.raises(ValueError, match=r"^not a valid journal document$"):
        j.append({"schema": "quantdesk/other@1"})
    assert j.seq == 1
    assert j.records()[-1]["schema"] == "quantdesk/control@1"


def test_append_returns_the_seq_of_each_record_and_counts_one_per_record(tmp_path: Path) -> None:
    j = _new(tmp_path)
    assert j.append(_doc(seq=1)) == 1
    assert j.seq == 2
    assert j.append(_doc(seq=2)) == 2
    assert j.seq == 3
    assert len(j.records()) == 3
    ro = Journal(j.path, read_only=True)
    assert ro.append(_doc(seq=3)) == 3
    assert len(j.records()) == 3


def test_append_records_the_write_time_in_milliseconds_and_keeps_the_last_100(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    j = _new(tmp_path)
    ticks = iter([10.0, 10.25])
    monkeypatch.setattr(journal_mod, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    j.append(_doc())
    assert list(j.write_ms["orb"]) == [250.0]
    monkeypatch.setattr(journal_mod, "time", SimpleNamespace(monotonic=lambda: 1.0))
    for i in range(100):
        j.append(_doc(seq=i))
    assert len(j.write_ms["orb"]) == 100
    assert list(j.write_ms["orb"]) == [0.0] * 100


@pytest.mark.parametrize(
    ("engine", "now", "want"),
    [
        ("orb", T0 + dt.timedelta(seconds=2.5), 2500.0),  # the oldest of the engine's waiting records
        ("orb", T0, 0.0),
        ("orb", T0 - dt.timedelta(seconds=1), 0.0),  # never negative
        ("gap", T0 + dt.timedelta(seconds=2.5), 1500.0),
        ("vwap", T0 + dt.timedelta(seconds=2.5), None),  # nothing waiting, nothing written
    ],
)
def test_lag_ms_is_the_age_of_the_engines_oldest_waiting_record(
    tmp_path: Path, engine: str, now: dt.datetime, want: float | None
) -> None:
    j = _new(tmp_path)
    _tear(j)
    for d in (_doc("orb", T0), _doc("gap", T0 + dt.timedelta(seconds=1)), _doc("orb", T0 + dt.timedelta(seconds=2))):
        with pytest.raises(JournalError):
            j.append(d)
    assert j.lag_ms(engine, now) == want


def test_try_recover_writes_the_backlog_in_order_and_turns_healthy(tmp_path: Path) -> None:
    j = _new(tmp_path)
    assert j.try_recover() is True
    good = _tear(j)
    docs = [_doc(seq=1), _doc(seq=2)]
    for d in docs:
        with pytest.raises(JournalError):
            j.append(d)
    assert j.try_recover() is False  # still torn
    assert j.healthy is False
    assert j.backlog == docs
    j.path.write_bytes(good)
    assert j.try_recover() is True
    assert j.healthy is True
    assert j.backlog == []
    assert j.seq == 3
    assert [{k: v for k, v in r.items() if k != "prev_sha256"} for r in j.records()[1:]] == docs
    assert j.append(_doc(seq=3)) == 3


def test_try_recover_never_writes_over_a_broken_chain(tmp_path: Path) -> None:
    path = tmp_path / "broken.jsonl"
    path.write_bytes(b'{"a": 1}\n')
    j = Journal(path)
    assert j.try_recover() is False
    assert j.healthy is False


@pytest.mark.parametrize(("n", "index"), [(1, 0), (20, 18), (101, 95)])
def test_p95_is_the_nearest_rank_value(n: int, index: int) -> None:
    xs = [float(i) for i in reversed(range(n))]
    assert p95(xs) == float(index)


def _ev(**kw: Any) -> dict[str, Any]:
    return order_event(
        "fill", seq=4, intent_id=INTENT, engine="orb", account_ref="live-main", client_order_id=CID, now=T0, **kw
    )


@pytest.mark.parametrize(
    ("kw", "field", "want"),
    [
        ({"order": _order()}, "broker_order_id", "b-1"),
        ({"order": _order(), "broker_order_id": "b-9"}, "broker_order_id", "b-9"),
        ({"order": _order(id="")}, "broker_order_id", None),
        ({"order": _order(filled_qty=2)}, "qty_filled", 2),
        ({"order": _order(filled_qty=2), "qty_filled": 3}, "qty_filled", 3),
        ({"order": _order(filled_avg_price=Decimal("10.5"))}, "avg_price", 10.5),
        ({"order": _order(filled_avg_price=Decimal("10.5")), "avg_price": 9.0}, "avg_price", 9.0),
        ({"order": _order(status="a" * 32)}, "broker_status", "a" * 32),
        ({"order": _order(status="a" * 33)}, "broker_status", None),
        ({"order": _order(status="")}, "broker_status", None),
        ({"avg_price": 0.0}, "avg_price", None),
        ({"avg_price": -1.0}, "avg_price", None),
        ({"avg_price": 0.5}, "avg_price", 0.5),
        ({"raw": "x" * 70000}, "raw", "x" * 65536),
        ({"raw": None}, "raw", None),
    ],
)
def test_order_event_takes_broker_fields_from_the_order_and_bounds_them(
    kw: dict[str, Any], field: str, want: object
) -> None:
    assert _ev(**kw)[field] == want
