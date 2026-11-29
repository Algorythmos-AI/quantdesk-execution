"""Hypothesis on the order-leg state machine and the outbox: whatever order broker evidence arrives in, a leg never
moves backwards, never leaves a terminal state, books each fill once, and replays to the same state."""

from __future__ import annotations

import datetime as dt
import tempfile
from decimal import Decimal
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from quantdesk_execution.outbox.journal import Journal
from quantdesk_execution.outbox.machine import EVIDENCE, TERMINAL, TRANSITIONS, S, allowed, merge
from quantdesk_execution.outbox.store import Outbox
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest

CID = "qd-gap_hunter-20261201-0123456789abcdef-e0"
REQ = OrderRequest(CID, "ABC", "buy", 10, "limit", "day", AssetClass.STOCK, limit_price=Decimal(20))
STATUSES = [
    "new",
    "accepted",
    "pending_new",
    "partially_filled",
    "filled",
    "canceled",
    "expired",
    "rejected",
    "pending_cancel",
    "done_for_day",
    "held",
    "a_word_nobody_documented",
]
NOW = dt.datetime(2026, 12, 1, 15, 0, tzinfo=dt.UTC)


def order(status: str, filled: int) -> BrokerOrder:
    if status == "filled":
        filled = 10
    return BrokerOrder(
        "b-1",
        CID,
        "ABC",
        "buy",
        10,
        filled,
        "limit",
        Decimal(20),
        None,
        "day",
        status,
        filled_avg_price=Decimal(20) if filled else None,
    )


evidence = st.lists(st.tuples(st.sampled_from(STATUSES), st.integers(0, 10)), max_size=25)


def test_the_transition_table_is_closed_and_terminal_states_are_absorbing() -> None:
    assert set(TRANSITIONS) == set(S)
    for t in TERMINAL:
        assert TRANSITIONS[t] == {t}
    assert TRANSITIONS[S.PLANNED] == {S.SENT}  # a leg is sent once
    assert S.ABSENT not in TRANSITIONS[S.UNKNOWN]  # never absent on one 404 (C1)


@given(st.sampled_from(list(S)), st.sampled_from(sorted(EVIDENCE)))
def test_merge_never_leaves_a_terminal_state_and_never_moves_back(cur: S, ev: S) -> None:
    if cur in TERMINAL:
        assert merge(cur, ev) is cur
    elif cur is S.PLANNED:
        return
    else:
        out = merge(cur, ev)
        assert allowed(cur, out) or out is cur
        if cur is S.CANCEL_REQUESTED:
            assert out is not S.WORKING


@settings(max_examples=150, deadline=None)
@given(evidence, st.booleans())
def test_any_evidence_sequence_books_each_fill_once_and_replays_identically(
    seq: list[tuple[str, int]], lost: bool
) -> None:
    with tempfile.TemporaryDirectory() as d:
        j = Journal.create(Path(d) / "j.jsonl", "live-main", NOW)
        ob = Outbox(j, "live-main", lambda: NOW)
        leg = ob.sent("entry", CID[:-3], "gap_hunter", REQ, must_journal=True)
        if lost:
            ob.unknown(leg)
            ob.pending(leg)
        booked, high, was_terminal = 0, 0, None
        for status, filled in seq:
            booked += ob.evidence(CID, order(status, filled))
            high = max(high, 10 if status == "filled" else filled)
            assert leg.filled_qty <= 10
            if was_terminal is not None:
                assert leg.state is was_terminal  # terminal is absorbing
            if leg.state in TERMINAL:
                was_terminal = leg.state
        assert booked == leg.filled_qty <= high
        fills = [r for r in j.records() if r.get("event") in ("fill", "partial_fill")]
        assert len({r["qty_filled"] for r in fills}) == len(fills)  # no fill quantity journalled twice
        again = Outbox(Journal(j.path), "live-main", lambda: NOW)
        again.replay(j.records())
        assert again.legs[CID].state is leg.state and again.legs[CID].filled_qty == leg.filled_qty
