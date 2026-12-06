"""The sender's exact behaviour, pinned where the mutation run found it loose.

Pins: `reject_class` words; the sender's defaults (20 confirm polls, 0.25 s apart, no deadline); the journal guard of
an entry; the exact leg state, reason and journal record of every broker answer to a send (ACK, terms differ,
duplicate id, rate limit, 4xx on an entry or an exit, transport errors); `budget_room` with and without a broker
budget; the 60 s window of `orders_last_minute`; `read`, `stream`, `_apply` (through `snapshot`), `view` and
`read_id` effects on `gone`, the snapshot/stream caches and the outbox evidence; `cancel` and `confirm_terminal`.
"""

from __future__ import annotations

import dataclasses
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.sender import EntryJournalRefused, Sender, reject_class
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.store import Leg
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, StopLoss

IID = "qd-gap_hunter-20261201-0123456789abcdef"


class _Lease:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls: list[str] = []

    def assert_held(self) -> None:
        self.calls.append("held")
        if not self.ok:
            raise RuntimeError("LEASE_NOT_HELD")

    def assert_may_reduce(self) -> None:
        self.calls.append("reduce")
        if not self.ok:
            raise RuntimeError("LEASE_NOT_HELD")


class _Kit:
    def __init__(self, tmp: Path, *, lease_ok: bool = True, **kw: Any) -> None:
        self.r = Rig(tmp)
        self.b = self.r.b
        self.ob = self.r.outbox
        self.pages: list[str] = []
        self.sleeps: list[float] = []
        self.lease = _Lease(lease_ok)
        self.on_sleep: list[Any] = []
        self.s = Sender(self.b, self.ob, self.lease, page=self.pages.append, sleep=self._sleep, **kw)

    def _sleep(self, x: float) -> None:
        self.sleeps.append(x)
        for f in self.on_sleep:
            f()

    def events(self, cid: str) -> list[tuple[str, str | None]]:
        return [(x["event"], x["reason_code"]) for x in self.r.journal.records() if x.get("client_order_id") == cid]

    def sent_leg(self, req: OrderRequest) -> Leg:
        """A leg recorded as sent (unresolved) without anything placed by the sender."""
        return self.ob.sent("entry", IID, "gap_hunter", req, must_journal=True)


def req(
    n: int = 0,
    *,
    kind: str = "e",
    side: str = "buy",
    qty: int = 10,
    limit: str = "20.00",
    stop_loss: StopLoss | None = None,
) -> OrderRequest:
    return OrderRequest(
        client_order_id=f"{IID}-{kind}{n}",
        symbol="ABC",
        side=side,  # type: ignore[arg-type]
        qty=qty,
        type="limit",
        tif="day",
        asset_class=AssetClass.STOCK,
        limit_price=Decimal(limit),
        stop_loss=stop_loss,
    )


def _raise(e: Exception) -> Any:
    def f(_: OrderRequest) -> None:
        raise e

    return f


# ---- reject_class ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("status", "text", "want"),
    [
        (403, "insufficient buying power", "FUNDS"),
        (403, "Insufficient Buying Power for options", "FUNDS"),
        (403, "forbidden", "403"),
        (422, "insufficient buying power", "422"),
        (422, "bad request", "422"),
        (404, "not found", "OTHER"),
        (None, "", "OTHER"),
        (500, "buying power", "OTHER"),
    ],
)
def test_reject_class_is_funds_only_for_a_403_on_buying_power_else_the_status_or_other(
    status: int | None, text: str, want: str
) -> None:
    assert reject_class(BrokerRejected(status, text)) == want


# ---- defaults and confirm_terminal ----------------------------------------------------------------------------
def test_a_default_sender_polls_twenty_times_a_quarter_second_apart_with_no_deadline_and_empty_caches(
    tmp_path: Path,
) -> None:
    k = _Kit(tmp_path)
    assert k.s.past_deadline() is False
    assert k.s.view("b-none") is None  # empty caches: one lookup, answered 404
    o = k.b.place(req())
    k.b.calls.clear()
    ok, last = k.s.confirm_terminal(o.id)
    assert (ok, last) == (False, dataclasses.replace(o, legs=()))
    assert k.b.calls["get"] == 20
    assert k.sleeps == [0.25] * 19


@pytest.mark.parametrize("polls", [1, 2, 4])
def test_confirm_terminal_reads_every_poll_and_sleeps_only_between_reads(tmp_path: Path, polls: int) -> None:
    k = _Kit(tmp_path, confirm_polls=polls, poll_s=0.5)
    o = k.b.place(req())
    k.b.calls.clear()
    ok, last = k.s.confirm_terminal(o.id)
    assert ok is False and last is not None and last.id == o.id and last.status == "new"
    assert k.b.calls["get"] == polls
    assert k.sleeps == [0.5] * (polls - 1)


def test_confirm_terminal_stops_at_the_deadline_unconfirmed_with_the_last_read(tmp_path: Path) -> None:
    k = _Kit(tmp_path, confirm_polls=4)
    o = k.b.place(req())
    k.s.past_deadline = lambda: True
    k.b.calls.clear()
    res = k.s.confirm_terminal(o.id)
    assert isinstance(res, tuple)
    ok, last = res
    assert ok is False and last is not None and last.id == o.id
    assert k.b.calls["get"] == 1 and k.sleeps == []


@pytest.mark.parametrize("fail_gets", [0, 2, 9])
def test_a_404_or_a_failed_read_is_never_a_confirmation_and_leaves_no_last_order(
    tmp_path: Path, fail_gets: int
) -> None:
    k = _Kit(tmp_path, confirm_polls=3)
    k.b.fail_gets = fail_gets
    assert k.s.confirm_terminal("b-unknown") == (False, None)
    assert k.sleeps == [0.25, 0.25]


# ---- send: journal guard --------------------------------------------------------------------------------------
def test_an_entry_is_refused_when_its_sent_record_cannot_be_journalled_but_an_exit_still_goes(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    k.r.journal.healthy = False
    with pytest.raises(EntryJournalRefused) as ei:
        k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert str(ei.value) == "JOURNAL_FAILURE" and ei.value.code == "JOURNAL_FAILURE"
    assert k.b.placed == [] and req().client_order_id not in k.ob.legs
    k.b.on_place.append(_raise(BrokerRejected(403, "refused")))
    leg = k.s.send("exit", IID, "gap_hunter", req(kind="x", side="sell"), entry=False)
    assert leg.state is S.REFUSED and k.lease.calls == ["held", "reduce"]


# ---- send: broker answers -------------------------------------------------------------------------------------
def test_a_plain_ack_with_our_terms_makes_the_leg_working_found_by_ack(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.state is S.WORKING and leg.broker_id is not None
    assert ("resolved", "FOUND_ACK") in k.events(leg.cid)
    assert k.pages == []


def test_an_ack_with_other_terms_is_no_answer_the_leg_is_unknown_and_paged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _Kit(tmp_path)
    orig = k.b.place
    monkeypatch.setattr(k.b, "place", lambda r: dataclasses.replace(orig(r), qty=r.qty + 1))
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.state is S.UNKNOWN and leg.broker_id is None
    assert k.pages == ["BROKER_ACK_TERMS_DIFFER"]


def test_a_local_rate_limit_refuses_the_leg_with_broker_rate_limited(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    k.b.local_budget_refusals = 1
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.state is S.REFUSED and leg.reason == "BROKER_RATE_LIMITED"
    assert k.events(leg.cid)[-1] == ("rejected", "BROKER_RATE_LIMITED")
    assert k.b.placed == []


def test_a_4xx_on_an_order_that_was_placed_with_our_terms_is_the_duplicate_not_a_refusal(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    k.b.fail_next_place = "403_placed"
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.state is S.WORKING and leg.broker_id == k.b.by_cid[leg.cid]
    assert leg.reason == "" and k.s.reject_classes == {}
    assert ("resolved", "FOUND_DUPLICATE") in k.events(leg.cid)


@pytest.mark.parametrize(
    ("status", "text", "reason", "klass"),
    [
        (403, "insufficient buying power", "BROKER_REJECTED_403", "FUNDS"),
        (422, "bad", "BROKER_REJECTED_422", "422"),
        (None, "", "BROKER_REJECTED_0", "OTHER"),
    ],
)
def test_an_entry_refused_with_a_4xx_and_not_found_is_resolved_by_id_and_classed(
    tmp_path: Path, status: int | None, text: str, reason: str, klass: str
) -> None:
    k = _Kit(tmp_path)
    k.b.on_place.append(_raise(BrokerRejected(status, text)))
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.reason == reason
    assert k.s.reject_classes == {leg.cid: klass}
    assert leg.state is S.PENDING_UNRESOLVED  # unknown, then one lookup said 404


def test_an_entry_refused_while_the_duplicate_lookup_fails_is_still_resolved_by_id(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    k.b.fail_next_place = "403_placed"
    k.b.fail_gets = 1  # the duplicate lookup times out; the resolver's lookup finds the order
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.reason == "BROKER_REJECTED_403" and k.s.reject_classes == {leg.cid: "403"}
    assert leg.state is S.WORKING
    assert ("resolved", "FOUND_LOOKUP") in k.events(leg.cid)


@pytest.mark.parametrize(("status", "reason"), [(403, "BROKER_REJECTED_403"), (None, "BROKER_REJECTED_0")])
def test_an_exit_refused_with_a_4xx_is_refused_with_the_status_in_its_reason(
    tmp_path: Path, status: int | None, reason: str
) -> None:
    k = _Kit(tmp_path)
    k.b.on_place.append(_raise(BrokerRejected(status, "nope")))
    leg = k.s.send("exit", IID, "gap_hunter", req(kind="x", side="sell"), entry=False)
    assert leg.state is S.REFUSED and leg.reason == reason
    assert k.events(leg.cid)[-1] == ("rejected", reason)


def test_a_transport_error_keeps_the_first_32_characters_of_its_text_as_the_reason(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    text = "0123456789abcdefghijklmnopqrstuvwxyz"
    k.b.on_place.append(_raise(TransportError(text)))
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.reason == text[:32]
    assert leg.state is S.PENDING_UNRESOLVED


# ---- send: duplicate client id --------------------------------------------------------------------------------
def test_a_duplicate_id_with_our_terms_is_our_order(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    o = k.b.place(req())  # already at the broker (a send before a crash)
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.state is S.WORKING and leg.broker_id == o.id
    assert ("resolved", "FOUND_DUPLICATE") in k.events(leg.cid)
    assert k.pages == []


def test_a_duplicate_id_with_other_terms_is_refused_and_paged(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    k.b.place(req(qty=7))
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.state is S.REFUSED and leg.reason == "DUPLICATE_TERMS_DIFFER"
    assert k.events(leg.cid)[-1] == ("rejected", "DUPLICATE_TERMS_DIFFER")
    assert k.pages == ["DUPLICATE_TERMS_DIFFER"]


def test_a_duplicate_id_whose_lookup_fails_leaves_the_leg_unknown(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    k.b.place(req())
    k.b.fail_gets = 1
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.state is S.UNKNOWN and k.pages == []


# ---- budget and rate ------------------------------------------------------------------------------------------
class _Budget:
    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.calls: list[tuple[int, bool]] = []

    def room(self, n: int, *, protective: bool) -> bool:
        self.calls.append((n, protective))
        return self.answer


@pytest.mark.parametrize("answer", [True, False])
def test_budget_room_asks_the_brokers_budget_for_protective_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: bool
) -> None:
    k = _Kit(tmp_path)
    assert k.s.budget_room(3) is True  # no budget at this broker: room
    budget = _Budget(answer)
    monkeypatch.setattr(k.b, "budget", budget, raising=False)
    assert k.s.budget_room(3) is answer
    assert budget.calls == [(3, True)]


def test_orders_last_minute_counts_sends_at_or_after_sixty_seconds_ago(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = _Kit(tmp_path)
    monkeypatch.setattr(time, "monotonic", lambda: 200.0)  # the module reads time.monotonic()
    k.s.sent_times = [139.5, 140.0, 141.0, 199.0]
    assert k.s.orders_last_minute() == 3
    assert k.s.sent_times == [140.0, 141.0, 199.0]


# ---- reads ----------------------------------------------------------------------------------------------------
def test_read_applies_the_order_with_our_terms_as_poll_evidence_and_marks_a_terminal_one_gone(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    leg = k.sent_leg(req())
    assert k.s.read(leg) is None and leg.state is S.SENT
    o = k.b.place(req())
    got = k.s.read(leg)
    assert got is not None and got.id == o.id
    assert leg.state is S.WORKING and leg.broker_id == o.id
    assert ("resolved", "FOUND_POLL") in k.events(leg.cid)
    assert k.s.gone == set()
    k.b.cancel(o.id)
    k.s.read(leg)
    assert leg.state is S.CANCELED and k.s.gone == {o.id}


def test_read_of_an_order_with_other_terms_is_not_evidence(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    leg = k.sent_leg(req())
    o = k.b.place(req(qty=3))
    k.b.cancel(o.id)
    got = k.s.read(leg)
    assert got is not None and got.qty == 3
    assert leg.state is S.SENT and leg.broker_id is None and k.s.gone == set()


def test_a_streamed_order_is_the_view_until_terminal_then_kept_after_the_next_snapshot(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    o = BrokerOrder("b-x", "uuid-x", "ABC", "sell", 10, 0, "stop", None, Decimal(19), "gtc", "new")
    k.s.stream(o)
    assert k.s.view("b-x") == o
    done = dataclasses.replace(o, status="canceled")
    k.s.stream(done)
    assert "b-x" not in k.s._open  # the gateway reads the open cache first
    k.s.snapshot([])
    k.b.calls.clear()
    assert k.s.view("b-x") == done
    assert k.b.calls == {} and k.s.gone == {"b-x"}


def test_snapshot_applies_an_order_by_its_client_id_to_a_leg_with_no_broker_id_yet(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    leg = k.sent_leg(req())
    o = BrokerOrder("b-9", leg.cid, "ABC", "buy", 10, 0, "limit", Decimal("20.00"), None, "day", "new")
    k.s.snapshot([o])
    assert leg.state is S.WORKING and leg.broker_id == "b-9"
    assert ("resolved", "FOUND_POLL") in k.events(leg.cid)
    assert k.s.view("b-9") == o and k.s.gone == set()


def test_an_order_under_one_legs_broker_id_with_another_legs_client_id_is_not_evidence(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    one = k.sent_leg(req(0))
    other = k.sent_leg(req(1))
    k.s.snapshot([BrokerOrder("b-1", one.cid, "ABC", "buy", 10, 0, "limit", Decimal("20.00"), None, "day", "new")])
    assert one.broker_id == "b-1"
    mixed = BrokerOrder("b-1", other.cid, "ABC", "buy", 10, 0, "limit", Decimal("20.00"), None, "day", "new")
    k.s.snapshot([mixed])
    assert other.state is S.SENT and other.broker_id is None


def test_a_streamed_terminal_order_nobody_knows_is_gone_by_its_id(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    o = BrokerOrder("b-7", "uuid-7", "ABC", "sell", 10, 10, "stop", None, Decimal(19), "gtc", "filled")
    k.s.stream(o)
    assert k.s.gone == {"b-7"}


def test_read_id_keeps_a_terminal_order_and_marks_it_and_its_terminal_legs_gone(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    o = k.b.place(req(stop_loss=StopLoss(Decimal("19.00"))))
    leg_id = k.b.orders[o.id].legs[0]
    k.s.snapshot([o])
    k.b.cancel(o.id)  # the whole OTO group is cancelled
    got = k.s.read_id(o.id)
    assert got is not None and got.status == "canceled"
    assert k.s.gone == {o.id, leg_id}
    assert o.id not in k.s._open
    k.b.fail_gets = 5
    assert k.s.view(o.id) == got  # kept: no further lookup


def test_read_id_applies_poll_evidence_to_the_leg_mapped_to_the_broker_id(tmp_path: Path) -> None:
    k = _Kit(tmp_path)
    leg = k.sent_leg(req())
    o = k.b.place(req())
    k.ob.by_broker_id[o.id] = leg.cid  # known by broker id (a replayed record), still unresolved
    k.s.read_id(o.id)
    assert leg.state is S.WORKING
    assert ("resolved", "FOUND_POLL") in k.events(leg.cid)


# ---- cancel ---------------------------------------------------------------------------------------------------
def test_cancel_marks_the_mapped_leg_cancel_requested_and_reports_whether_the_request_went(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    no_lease = _Kit(tmp_path / "a", lease_ok=False)
    o = no_lease.b.place(req())
    assert no_lease.s.cancel(o.id) is False  # another writer holds the account: nothing is sent
    assert no_lease.b.orders[o.id].status == "new"
    k = _Kit(tmp_path / "b")
    k.b.slow_cancel = True
    leg = k.s.send("entry", IID, "gap_hunter", req(), entry=True)
    assert leg.broker_id is not None
    assert k.s.cancel(leg.broker_id) is True
    assert leg.state is S.CANCEL_REQUESTED and k.events(leg.cid)[-1] == ("cancel_requested", None)
    for e in (TransportError("down"), BrokerRejected(422, "no")):
        monkeypatch.setattr(k.b, "cancel", _raise(e))
        assert k.s.cancel(leg.broker_id) is False
