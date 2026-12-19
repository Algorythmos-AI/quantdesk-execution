"""The outbox (outbox/store.py), pinned exactly: the request round-trip through the `sent` record, client order id
parts, the journal records each Outbox step writes (event names, reason codes, broker ids, fills), the evidence rules
(fill or partial fill, cancel and reject once, resolved FOUND_/LATE_), the read helpers, and `replay`, which must
rebuild every leg field from the journal alone."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.ids import client_order_id

from quantdesk_execution.outbox.journal import Journal, JournalError
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.store import Leg, Outbox, _cid_parts, _replayed, request_from_json, request_json
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, StopLoss

T0 = dt.datetime(2026, 12, 7, 15, 0, tzinfo=dt.UTC)
A = "qd-orb-20261207-0123456789abcdef"
B = "qd-orb-20261207-fedcba9876543210"
C = "qd-gap-20261207-00000000000000aa"


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> dt.datetime:
        return self.t

    def at(self, seconds: int) -> None:
        self.t = T0 + dt.timedelta(seconds=seconds)


def _req(cid: str, qty: int = 3, **kw: Any) -> OrderRequest:
    base: dict[str, Any] = {
        "client_order_id": cid,
        "symbol": "ABC",
        "side": "buy",
        "qty": qty,
        "type": "limit",
        "tif": "day",
        "asset_class": AssetClass.STOCK,
        "limit_price": Decimal("10"),
    }
    base.update(kw)
    return OrderRequest(**base)


def _bo(cid: str, status: str, filled: int = 0, avg: str | None = None, oid: str = "b-1", qty: int = 3) -> BrokerOrder:
    return BrokerOrder(
        id=oid,
        client_order_id=cid,
        symbol="ABC",
        side="buy",
        qty=qty,
        filled_qty=filled,
        type="limit",
        limit_price=Decimal("10"),
        stop_price=None,
        tif="day",
        status=status,
        filled_avg_price=None if avg is None else Decimal(avg),
    )


def _rig(tmp_path: Path) -> tuple[Journal, Outbox, Clock]:
    path = tmp_path / "j.jsonl"
    Journal.create(path, "live-main", T0)
    j = Journal(path)
    clock = Clock()
    return j, Outbox(j, "live-main", clock), clock


def _rows(j: Journal, cid: str) -> list[tuple[Any, ...]]:
    return [
        (r["event"], r["reason_code"], r["broker_order_id"], r["broker_status"], r["qty_filled"], r["avg_price"])
        for r in j.records()
        if r.get("client_order_id") == cid
    ]


def _tear(j: Journal) -> None:
    j.path.write_bytes(j.path.read_bytes() + b'{"torn":')


# ---- request round-trip and ids ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kind", "req", "by", "want"),
    [
        (
            "entry",
            _req(A + "-e0", stop_loss=StopLoss(Decimal("9.5"), Decimal("9.25"))),
            None,
            {
                "kind": "entry",
                "requested_by": None,
                "client_order_id": A + "-e0",
                "symbol": "ABC",
                "side": "buy",
                "qty": 3,
                "type": "limit",
                "tif": "day",
                "asset_class": "stock",
                "position_intent": None,
                "limit_price": "10",
                "stop_price": None,
                "stop_loss": {"stop_price": "9.5", "limit_price": "9.25"},
            },
        ),
        (
            "exit",
            _req(A + "-x1", type="stop_limit", stop_price=Decimal("8.5"), tif="gtc", side="sell"),
            B,
            {
                "kind": "exit",
                "requested_by": B,
                "client_order_id": A + "-x1",
                "symbol": "ABC",
                "side": "sell",
                "qty": 3,
                "type": "stop_limit",
                "tif": "gtc",
                "asset_class": "stock",
                "position_intent": None,
                "limit_price": "10",
                "stop_price": "8.5",
                "stop_loss": None,
            },
        ),
        (
            "protect",
            _req(A + "-p0", type="stop", limit_price=None, stop_price=Decimal("9"), stop_loss=None),
            A,
            {
                "kind": "protect",
                "requested_by": A,
                "client_order_id": A + "-p0",
                "symbol": "ABC",
                "side": "buy",
                "qty": 3,
                "type": "stop",
                "tif": "day",
                "asset_class": "stock",
                "position_intent": None,
                "limit_price": None,
                "stop_price": "9",
                "stop_loss": None,
            },
        ),
    ],
)
def test_a_request_round_trips_through_its_json_exactly(
    kind: str, req: OrderRequest, by: str | None, want: dict[str, Any]
) -> None:
    raw = request_json(kind, req, by)
    assert json.loads(raw) == want
    assert request_from_json(raw) == (kind, req, by)
    sl = request_from_json(raw)[1].stop_loss
    assert sl == req.stop_loss
    one_price = _req(A + "-e1", stop_loss=StopLoss(Decimal("9.5")))
    assert request_from_json(request_json("entry", one_price))[1].stop_loss == StopLoss(Decimal("9.5"), None)


@pytest.mark.parametrize(
    ("leg", "seq", "kind"),
    [("entry", 0, "entry"), ("protect", 1, "protect"), ("exit", 12, "exit"), ("flatten", 999, "flatten")],
)
def test_cid_parts_gives_the_intent_and_the_leg_kind(leg: str, seq: int, kind: str) -> None:
    assert _cid_parts(client_order_id(A, leg, seq)) == (A, kind)


@pytest.mark.parametrize("cid", ["abc", A, A + "-q0", A + "-e01"])
def test_cid_parts_refuses_anything_that_is_not_a_quantdesk_id(cid: str) -> None:
    with pytest.raises(ValueError, match=r"^not a QuantDesk client order id$"):
        _cid_parts(cid)


# ---- writing -------------------------------------------------------------------------------------------------------
def test_sent_writes_the_request_and_refuses_a_second_send_of_the_same_id(tmp_path: Path) -> None:
    j, ob, _ = _rig(tmp_path)
    req = _req(A + "-x0")
    leg = ob.sent("exit", A, "orb", req, must_journal=False, requested_by=B)
    assert leg.history == ["sent"]
    assert leg.state is S.SENT
    assert leg.requested_by == B
    (rec,) = [r for r in j.records() if r.get("client_order_id") == req.client_order_id]
    assert rec["event"] == "sent"
    assert rec["raw"] == request_json("exit", req, B)
    assert json.loads(rec["raw"])["requested_by"] == B
    with pytest.raises(ValueError, match=r"^a client order id is sent once$"):
        ob.sent("exit", A, "orb", req, must_journal=False)


def test_a_send_the_journal_cannot_record_is_dropped_only_when_it_must_be_journalled(tmp_path: Path) -> None:
    j, ob, _ = _rig(tmp_path)
    _tear(j)
    entry = _req(A + "-e0")
    with pytest.raises(JournalError):
        ob.sent("entry", A, "orb", entry, must_journal=True)
    assert entry.client_order_id not in ob.legs
    exit_ = _req(A + "-x0")
    leg = ob.sent("exit", A, "orb", exit_, must_journal=False)
    assert ob.legs[exit_.client_order_id] is leg
    assert leg.history == ["sent"]
    assert [d["event"] for d in j.backlog] == ["sent", "sent"]


def test_each_outbox_step_writes_its_exact_record(tmp_path: Path) -> None:
    j, ob, clock = _rig(tmp_path)
    u = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    clock.at(1)
    ob.unknown(u)
    clock.at(2)
    ob.pending(u)
    assert u.pending_since == T0 + dt.timedelta(seconds=2)
    clock.at(3)
    ob.absent(u)
    assert u.state is S.ABSENT
    assert _rows(j, u.cid) == [
        ("sent", None, None, None, None, None),
        ("broker_response", "TRANSPORT_UNKNOWN", None, None, None, None),
        ("pending_unresolved", "NOT_FOUND_AFTER_TIMEOUT", None, None, None, None),
        ("resolved", "ABSENT_AFTER_WINDOW", None, None, None, None),
    ]
    r = ob.sent("entry", B, "orb", _req(B + "-e0"), must_journal=True)
    code = "R" * 40
    ob.refused(r, code)
    assert r.reason == "R" * 32
    assert r.acked_at == T0 + dt.timedelta(seconds=3)
    assert _rows(j, r.cid)[-1] == ("rejected", "R" * 32, None, None, None, None)
    w = ob.sent("protect", A, "orb", _req(A + "-p0"), must_journal=True)
    ob.evidence(w.cid, _bo(w.cid, "new", oid="b-p"))
    ob.cancel_requested(w)
    assert w.state is S.CANCEL_REQUESTED
    assert _rows(j, w.cid)[-1] == ("cancel_requested", None, "b-p", None, None, None)


# ---- evidence ------------------------------------------------------------------------------------------------------
def test_evidence_books_partial_fills_then_the_fill_with_the_last_known_price(tmp_path: Path) -> None:
    j, ob, clock = _rig(tmp_path)
    leg = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    assert ob.evidence("nobody", _bo("nobody", "filled", 3, "1")) == 0
    clock.at(1)
    assert ob.evidence(leg.cid, _bo(leg.cid, "new")) == 0
    assert leg.acked_at == T0 + dt.timedelta(seconds=1)
    assert leg.status == "new"
    assert ob.evidence(leg.cid, _bo(leg.cid, "partially_filled", 1, "10.5")) == 1
    assert leg.status == "partially_filled"
    assert ob.evidence(leg.cid, _bo(leg.cid, "partially_filled", 1, "10.5")) == 0
    assert ob.evidence(leg.cid, _bo(leg.cid, "filled", 3, None)) == 2
    assert leg.avg_price == Decimal("10.5")
    assert _rows(j, leg.cid) == [
        ("sent", None, None, None, None, None),
        ("broker_response", None, "b-1", "new", 0, None),
        ("resolved", "FOUND_POLL", "b-1", "new", 0, None),
        ("partial_fill", None, "b-1", "partially_filled", 1, 10.5),
        ("fill", None, "b-1", "filled", 3, 10.5),
    ]
    assert leg.history == ["sent", "broker_response", "resolved", "partial_fill", "fill"]


def test_evidence_calls_a_full_quantity_a_fill_even_before_the_status_says_filled(tmp_path: Path) -> None:
    j, ob, _ = _rig(tmp_path)
    leg = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    ob.evidence(leg.cid, _bo(leg.cid, "new"))
    assert ob.evidence(leg.cid, _bo(leg.cid, "partially_filled", 3, "10")) == 3
    assert leg.state is S.PARTIAL
    assert _rows(j, leg.cid)[-1] == ("fill", None, "b-1", "partially_filled", 3, 10.0)


@pytest.mark.parametrize(
    ("status", "event", "reason"),
    [
        ("canceled", "cancel_confirmed", None),
        ("rejected", "rejected", "BROKER_REJECTED"),
        ("expired", "rejected", "BROKER_EXPIRED"),
    ],
)
def test_evidence_journals_an_end_once(tmp_path: Path, status: str, event: str, reason: str | None) -> None:
    j, ob, _ = _rig(tmp_path)
    leg = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    ob.evidence(leg.cid, _bo(leg.cid, "new"))
    assert ob.evidence(leg.cid, _bo(leg.cid, status)) == 0
    assert ob.evidence(leg.cid, _bo(leg.cid, status)) == 0
    assert _rows(j, leg.cid)[1:] == [
        ("broker_response", None, "b-1", "new", 0, None),
        ("resolved", "FOUND_POLL", "b-1", "new", 0, None),
        (event, reason, "b-1", status, 0, None),
    ]


def test_evidence_journals_a_status_change_no_other_record_explains(tmp_path: Path) -> None:
    j, ob, _ = _rig(tmp_path)
    leg = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    ob.evidence(leg.cid, _bo(leg.cid, "new"))
    assert ob.evidence(leg.cid, _bo(leg.cid, "partially_filled", 1, None)) == 1
    assert _rows(j, leg.cid)[1:] == [
        ("broker_response", None, "b-1", "new", 0, None),
        ("resolved", "FOUND_POLL", "b-1", "new", 0, None),
        ("broker_response", None, "b-1", "partially_filled", 1, None),
    ]


@pytest.mark.parametrize(
    ("source", "reason"), [(None, "FOUND_POLL"), ("STREAM", "FOUND_STREAM"), ("S" * 25, "FOUND_" + "S" * 20)]
)
def test_evidence_resolves_an_unknown_leg_naming_its_source(tmp_path: Path, source: str | None, reason: str) -> None:
    j, ob, _ = _rig(tmp_path)
    leg = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    ob.unknown(leg)
    o = _bo(leg.cid, "new", oid="b-7")
    if source is None:
        ob.evidence(leg.cid, o)
    else:
        ob.evidence(leg.cid, o, source)
    assert leg.state is S.WORKING
    assert leg.acked_at is None
    assert _rows(j, leg.cid)[2:] == [("resolved", reason, "b-7", "new", 0, None)]


def test_evidence_after_absent_reopens_the_leg_as_a_late_find(tmp_path: Path) -> None:
    j, ob, _ = _rig(tmp_path)
    leg = ob.sent("exit", A, "orb", _req(A + "-x0"), must_journal=True)
    ob.unknown(leg)
    ob.pending(leg)
    ob.absent(leg)
    assert ob.evidence(leg.cid, _bo(leg.cid, "filled", 3, "10.5", oid="b-x")) == 3
    assert leg.reopened is True
    assert _rows(j, leg.cid)[4:] == [
        ("fill", None, "b-x", "filled", 3, 10.5),
        ("resolved", "LATE_POLL", "b-x", "filled", 3, 10.5),
    ]


# ---- reading -------------------------------------------------------------------------------------------------------
def test_for_intent_and_next_seq_count_only_the_intents_own_legs(tmp_path: Path) -> None:
    _, ob, _ = _rig(tmp_path)
    a0 = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    a1 = ob.sent("entry", A, "orb", _req(A + "-e1"), must_journal=True)
    ax = ob.sent("exit", A, "orb", _req(A + "-x0"), must_journal=True)
    ob.sent("entry", B, "orb", _req(B + "-e0"), must_journal=True)
    assert ob.for_intent(A) == [a0, a1, ax]
    assert ob.next_seq(A, "entry") == 2
    assert ob.next_seq(A, "exit") == 1
    assert ob.next_seq(B, "exit") == 0


# ---- restart -------------------------------------------------------------------------------------------------------
def _leg_view(leg: Leg) -> dict[str, Any]:
    return {
        "intent_id": leg.intent_id,
        "engine": leg.engine,
        "kind": leg.kind,
        "request": leg.request,
        "sent_at": leg.sent_at,
        "state": leg.state,
        "acked_at": leg.acked_at,
        "ack_unmeasured": leg.ack_unmeasured,
        "broker_id": leg.broker_id,
        "filled_qty": leg.filled_qty,
        "avg_price": leg.avg_price,
        "status": leg.status,
        "pending_since": leg.pending_since,
        "reopened": leg.reopened,
        "requested_by": leg.requested_by,
        "history": leg.history,
    }


def test_replay_rebuilds_every_leg_from_the_journal(tmp_path: Path) -> None:
    j, ob, clock = _rig(tmp_path)
    unknown = ob.sent("entry", A, "orb", _req(A + "-e0"), must_journal=True)
    late = ob.sent("exit", A, "orb", _req(A + "-x0"), must_journal=True, requested_by=B)
    refused = ob.sent("entry", B, "orb", _req(B + "-e0"), must_journal=True)
    work = ob.sent("protect", A, "orb", _req(A + "-p0"), must_journal=True, requested_by=A)
    quiet = ob.sent("flatten", A, "orb", _req(A + "-f0"), must_journal=True)
    rej = ob.sent("entry", C, "gap", _req(C + "-e0"), must_journal=True)
    noid = ob.sent("entry", C, "gap", _req(C + "-e1"), must_journal=True)
    clock.at(1)
    ob.unknown(unknown)
    ob.unknown(late)
    ob.unknown(rej)
    ob.evidence(work.cid, _bo(work.cid, "new", oid="b-p"))
    ob.evidence(noid.cid, _bo(noid.cid, "accepted", oid=""))
    clock.at(2)
    ob.refused(refused, "BROKER_SAYS_NO")
    ob.pending(late)
    ob.evidence(rej.cid, _bo(rej.cid, "rejected", oid="b-r"))
    clock.at(3)
    ob.absent(late)
    ob.evidence(work.cid, _bo(work.cid, "partially_filled", 1, None, oid="b-p"))
    clock.at(4)
    ob.cancel_requested(work)
    ob.evidence(late.cid, _bo(late.cid, "filled", 3, "10.5", oid="b-x"))
    clock.at(5)
    ob.evidence(work.cid, _bo(work.cid, "canceled", 1, None, oid="b-p"))

    records = j.records()
    stray = {**records[-1], "schema": "quantdesk/intent@1", "client_order_id": work.cid, "broker_status": "filled"}
    fresh = Outbox(Journal(j.path), "live-main", clock)
    orphan = {**records[-1], "client_order_id": A + "-e9"}  # a leg whose `sent` is not in the journal
    records.insert(8, orphan)  # right after the genesis line and the seven `sent` records
    fresh.replay([*records, stray, {"schema": "quantdesk/order_event@1", "client_order_id": None, "event": "sent"}])

    assert set(fresh.legs) == set(ob.legs)
    assert fresh.by_broker_id == {"b-p": work.cid, "b-x": late.cid, "b-r": rej.cid}
    assert fresh.by_broker_id == ob.by_broker_id
    t = [T0 + dt.timedelta(seconds=s) for s in range(6)]
    want: dict[str, dict[str, Any]] = {
        unknown.cid: {"state": S.UNKNOWN, "acked_at": None, "history": ["broker_response"]},
        late.cid: {
            "state": S.FILLED,
            "reopened": True,
            "pending_since": t[2],
            "broker_id": "b-x",
            "filled_qty": 3,
            "avg_price": Decimal("10.5"),
            "status": "filled",
            "requested_by": B,
            "history": ["broker_response", "pending_unresolved", "resolved", "fill", "resolved"],
        },
        refused.cid: {"state": S.REFUSED, "acked_at": t[2], "history": ["rejected"]},
        work.cid: {
            "state": S.CANCELED,
            "acked_at": t[1],
            "broker_id": "b-p",
            "filled_qty": 1,
            "avg_price": None,
            "status": "canceled",
            "requested_by": A,
            "history": ["broker_response", "resolved", "broker_response", "cancel_requested", "cancel_confirmed"],
        },
        quiet.cid: {"state": S.SENT, "acked_at": None, "ack_unmeasured": True, "history": []},
        rej.cid: {"state": S.REJECTED, "acked_at": None, "broker_id": "b-r", "status": "rejected"},
        noid.cid: {"state": S.WORKING, "acked_at": t[1], "broker_id": None, "status": "accepted"},
    }
    for cid, fields in want.items():
        got = _leg_view(fresh.legs[cid])
        live = _leg_view(ob.legs[cid])
        assert {k: got[k] for k in fields} == fields, cid
        assert got["ack_unmeasured"] is (cid == quiet.cid), cid
        live["ack_unmeasured"] = got["ack_unmeasured"]
        live["history"] = live["history"][1:]  # the live leg also remembers its own `sent`
        assert got == live, cid


def _leg(broker_id: str | None = "b-1", filled: int = 0) -> Leg:
    leg = Leg(A + "-e0", A, "orb", "entry", _req(A + "-e0"), T0, broker_id=broker_id, filled_qty=filled)
    return leg


@pytest.mark.parametrize(
    ("cur", "ev", "reason", "status", "broker_id", "want"),
    [
        (S.SENT, "broker_response", "TRANSPORT_UNKNOWN", None, None, S.UNKNOWN),
        (S.SENT, "rejected", "TRANSPORT_UNKNOWN", None, "b-1", S.SENT),
        (S.SENT, "broker_response", None, "accepted", None, S.WORKING),
        (S.UNKNOWN, "pending_unresolved", "NOT_FOUND_AFTER_TIMEOUT", None, None, S.PENDING_UNRESOLVED),
        (S.PENDING_UNRESOLVED, "resolved", "ABSENT_AFTER_WINDOW", None, None, S.ABSENT),
        (S.PENDING_UNRESOLVED, "broker_response", "ABSENT_AFTER_WINDOW", None, None, S.PENDING_UNRESOLVED),
        (S.SENT, "rejected", "BROKER_SAYS_NO", None, None, S.REFUSED),
        (S.SENT, "rejected", "BROKER_REJECTED", "rejected", None, S.REJECTED),
        (S.WORKING, "rejected", "BROKER_REJECTED", None, "b-1", S.WORKING),
        (S.WORKING, "cancel_requested", None, None, "b-1", S.CANCEL_REQUESTED),
        (S.FILLED, "cancel_requested", None, None, "b-1", S.FILLED),
        (S.CANCEL_REQUESTED, "broker_response", None, "new", "b-1", S.CANCEL_REQUESTED),
        (S.WORKING, "partial_fill", None, "partially_filled", "b-1", S.PARTIAL),
        (S.FILLED, "broker_response", None, "new", "b-1", S.FILLED),
    ],
)
def test_replayed_maps_each_record_to_its_state(
    cur: S, ev: str, reason: str | None, status: str | None, broker_id: str | None, want: S
) -> None:
    leg = _leg(broker_id)
    assert _replayed(cur, ev, reason, status, leg) is want
    assert leg.reopened is False


@pytest.mark.parametrize(("status", "want"), [("filled", S.FILLED), ("new", S.WORKING)])
def test_replayed_evidence_after_absent_reopens_the_leg(status: str, want: S) -> None:
    leg = _leg()
    assert _replayed(S.ABSENT, "broker_response", None, status, leg) is want
    assert leg.reopened is True
