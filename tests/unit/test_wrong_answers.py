"""Answers and failures that must not decide anything: a lookup answered with another order (LO-5), and an entry the
gateway already knows as filled while its lookups fail (LO-2)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.outbox.machine import S
from unit.test_entry_from_list import _covered, _entry
from unit.test_t1_t2_exit_and_restart import exit_intent, opened, polls


# ---- LO-5: an answer for another order is an unread answer ----------------------------------------------------------
@pytest.mark.parametrize("body", [{"id": "b2", "client_order_id": "ours-2", "status": "filled"}, {}, [], "x"])
def test_lo5_a_lookup_answered_with_another_order_is_unread(body: Any) -> None:
    b = verified_adapter(
        SecretStr("k"),
        SecretStr("s"),
        Environment.PAPER,
        transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body)),
    )
    asks: list[Callable[[], Any]] = [lambda: b.get("b1"), lambda: b.get_by_client_id("ours-1")]
    for ask in asks:
        with pytest.raises(TransportError, match="ANOTHER_ORDER"):
            ask()


def test_lo5_the_order_that_was_asked_for_is_read() -> None:
    body = {"id": "b1", "client_order_id": "ours-1", "status": "filled", "qty": "1", "filled_qty": "1"}
    b = verified_adapter(
        SecretStr("k"),
        SecretStr("s"),
        Environment.PAPER,
        transport=httpx.MockTransport(lambda q: httpx.Response(200, json=body)),
    )
    for o in (b.get("b1"), b.get_by_client_id("ours-1")):
        assert o is not None and o.id == "b1"


def test_lo5_a_stops_lookup_answered_with_the_filled_entry_closes_nothing(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    net = RealReads(r)
    stop, entry = t.stop_broker_id, r.b.rec(t.entry_cid)
    net.change = lambda kind, key, body: r.b.wire(entry) if kind == "id" and key == stop else body
    r.submit(exit_intent(r))
    polls(r, 20)
    assert t.state != "closed" and t.held == 1 and [x.type for x in r.b.working(OCC)] == ["stop"]
    net.change = lambda kind, key, body: body
    r.submit(exit_intent(r))
    polls(r, 30)
    assert t.held == r.b.held_qty(OCC)


def test_lo5_a_lost_stop_answered_with_another_order_counts_as_one_that_got_no_answer(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    RealReads(r).change = lambda kind, key, body: r.b.wire(r.b.rec(t.entry_cid)) if kind == "cid" else body
    leg = r.outbox.legs[t.stop_cid]
    r.oms.s.resolver.resolve(leg)
    assert r.oms.s.resolver.unanswered(leg) == 1


# ---- LO-2: a fill that is known, its lookups failing ----------------------------------------------------------------
@pytest.mark.parametrize("part", [None, 1])
def test_lo2_a_fill_the_stream_told_has_its_stop_though_no_lookup_answers(tmp_path: Path, part: int | None) -> None:
    r = Rig(tmp_path)
    t = _entry(r)
    net = RealReads(r)
    r.b.fill(t.entry_cid, "2.00", part)
    if part:
        r.b._cancel_now(r.b.rec(t.entry_cid))
    r.outbox.evidence(t.entry_cid, r.b.view(r.b.rec(t.entry_cid)), "STREAM")
    assert r.outbox.legs[t.entry_cid].state in (S.FILLED, S.CANCELED)
    net.dead = lambda kind, key: kind in ("id", "cid", "list")
    assert polls(r, 60, until=lambda: _covered(r)) <= 5
    assert "TRADE_SYNC_FAILED" not in r.pages


@pytest.mark.parametrize("step", ["_book_sell_legs", "_late_entry_fills"])
def test_lo2_a_step_of_the_poll_that_fails_leaves_no_open_trade_without_its_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    r, t = opened(tmp_path)
    r.b._cancel_now(r.b.orders[t.stop_broker_id])

    def broken(*a: Any) -> Any:
        raise ValueError

    monkeypatch.setattr(r.oms, step, broken)
    assert polls(r, 60, until=lambda: _covered(r)) <= 10 and "TRADE_SYNC_FAILED" in r.pages


@pytest.mark.parametrize("status", [401, 403, 422])
def test_lo2_a_lookup_the_broker_refuses_is_one_without_an_answer(tmp_path: Path, status: int) -> None:
    r, t = opened(tmp_path)

    def refused(*a: Any, **kw: Any) -> Any:
        raise BrokerRejected(status, "read refused")

    r.b.get = refused  # type: ignore[method-assign]
    with pytest.raises(TransportError):
        r.oms.s.read_id(t.stop_broker_id)
    assert r.oms.s.confirm_terminal(t.stop_broker_id) == (False, None)
