"""Pins the OMS's entry path (open_trade, _book_entry, _sync_entry, _partial, _late_entry_fills), the per-poll sync
and sell booking, and the flatten ladder (flatten, flatten_isolated, _flatten): exact notes, pages, states, the TTL
and 5-minute boundaries and the collar prices, so that a changed condition or code is seen."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.protect.orders import sell_request, stop_request
from quantdesk_execution.types import BrokerOrder, Position


def _codes(t: Trade) -> list[list[Any]]:
    return [n[1:] for n in t.notes]


def _book(r: Rig) -> tuple[dict[str, Position], list[BrokerOrder]]:
    return {p.symbol: p for p in r.b.positions()}, r.b.open_orders()


def _entering(r: Rig, **kw: Any) -> Trade:
    r.arm()
    return r.entered(fill=False, **kw)[1]


def _option(r: Rig, *, qty: int = 1, fill: bool = True, limit: float = 2.0) -> Trade:
    r.arm()
    r.quotes.set(OCC, f"{limit - 0.05:.2f}", f"{limit + 0.05:.2f}")
    r.quotes.set("ABC", "19.99", "20.01")
    doc = r.intent(
        engine="options_clone", option=True, qty=qty, limit=limit, stop=limit * 0.75, max_loss=300, symbol="ABC"
    )
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    if fill:
        r.b.fill(t.entry_cid, f"{limit:.2f}")
        r.gw.poll()
    return t


def _sells(r: Rig, symbol: str = "ABC") -> list[Any]:
    return [x for x in r.b.orders.values() if x.side == "sell" and x.symbol == symbol and x.type in ("limit", "market")]


# ---- open_trade and _book_entry ----------------------------------------------------------------------------------
def test_an_entry_refused_at_send_aborts_the_trade_with_entry_refused(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.local_budget_refusals = 1  # refused before anything is sent: the leg is REFUSED
    doc = r.intent()
    r.submit(doc)
    t = r.trade(doc)
    assert r.outbox.legs[t.entry_cid].state is S.REFUSED
    assert t.state == "aborted"
    assert _codes(t) == [["ENTRY_REFUSED"]]


def test_book_entry_books_only_when_the_legs_filled_quantity_grew(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    leg = r.outbox.legs[t.entry_cid]
    assert r.oms._book_entry(t) is False  # nothing filled: equal quantities
    leg.filled_qty, leg.avg_price = 4, Decimal("20.00")
    assert r.oms._book_entry(t) is True
    assert (t.filled_qty, t.avg_entry) == (4, Decimal("20.00"))
    assert r.oms._book_entry(t) is False  # the same quantity again books nothing
    t.entry_cid = "missing-cid"
    assert r.oms._book_entry(t) is False  # no leg at all


# ---- _sync_entry: the leg's own state --------------------------------------------------------------------------
def test_sync_entry_without_its_outbox_leg_aborts_the_trade(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    del r.outbox.legs[t.entry_cid]
    r.oms._sync_entry(t)
    assert t.state == "aborted"
    assert _codes(t)[-1] == ["ENTRY_NOT_IN_OUTBOX"]


def test_an_entry_absent_after_the_window_is_noted_once(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place = "never_arrived"
    doc = r.intent()
    r.submit(doc)
    t = r.trade(doc)
    for _ in range(3):
        r.clock.sleep(65)
        r.beat()
        r.gw.poll()
    assert r.outbox.legs[t.entry_cid].state is S.ABSENT
    r.oms._sync_entry(t)
    r.oms._sync_entry(t)
    assert t.state == "absent"
    assert _codes(t) == [["ENTRY_ABSENT_AFTER_WINDOW"]]


def test_evidence_on_an_absent_trade_reopens_it_as_entering_and_pages(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    t.state = "absent"  # the leg itself has evidence: the broker knows the order
    r.oms._sync_entry(t)
    assert t.state == "entering"
    assert _codes(t) == [["ENTRY_LATE_EVIDENCE"]]
    assert "LATE_FILL_AFTER_ABSENT" in r.pages


def test_a_refused_entry_leg_without_a_broker_id_is_read_by_client_id_and_ends_unfilled(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.local_budget_refusals = 1
    doc = r.intent()
    r.submit(doc)
    t = r.trade(doc)
    t.state, t.notes = "entering", []
    before = dict(r.b.calls)
    r.oms._sync_entry(t)
    assert r.b.calls.get("get_by_client_id", 0) == before.get("get_by_client_id", 0) + 1
    assert r.b.calls.get("get", 0) == before.get("get", 0)
    assert t.state == "aborted"
    assert _codes(t) == [["ENTRY_ENDED_UNFILLED", "refused"]]


@pytest.mark.parametrize("status", ["expired", "rejected", "canceled", "replaced"])
def test_an_entry_that_ended_unfilled_aborts_with_the_brokers_status(tmp_path: Path, status: str) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.rec(t.entry_cid).status = status
    r.oms._sync_entry(t)
    assert t.state == "aborted"
    assert _codes(t) == [["ENTRY_ENDED_UNFILLED", status]]


@pytest.mark.parametrize(("preset", "expected"), [("", "g-b-00001"), ("kept", "kept")])
def test_the_entrys_group_id_is_taken_only_when_the_trade_has_none(tmp_path: Path, preset: str, expected: str) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    t.group_id = preset
    r.oms._sync_entry(t)
    assert t.state == "entering"
    assert t.group_id == expected


def test_an_option_entry_without_a_group_keeps_an_empty_group_id(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _option(r, fill=False)
    r.oms._sync_entry(t)
    assert t.state == "entering"
    assert t.group_id == ""


# ---- _sync_entry: complete fills ---------------------------------------------------------------------------------
def test_a_complete_fill_opens_the_trade_on_its_oto_leg(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    sl = r.b.stop_leg(t.entry_cid)
    r.b.fill(t.entry_cid, "20.00")
    r.oms._sync_entry(t)
    assert t.state == "open"
    assert (t.stop_broker_id, t.stop_is_leg, t.group_id) == (sl.id, True, sl.group_id)
    assert _codes(t) == [["ENTRY_FILLED", "10"]]


def test_an_oto_leg_without_a_group_id_leaves_the_trades_group_id_empty(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    sl = r.b.stop_leg(t.entry_cid)
    r.b.fill(t.entry_cid, "20.00")
    sl.group_id = None
    t.group_id = "before"
    r.oms._sync_entry(t)
    assert (t.state, t.stop_broker_id, t.group_id) == ("open", sl.id, "")


def test_a_full_quantity_on_a_parent_not_yet_filled_is_handled_as_a_partial(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.fill(t.entry_cid, "20.00")
    r.b.rec(t.entry_cid).status = "partially_filled"
    r.oms._sync_entry(t)
    codes = [c[0] for c in _codes(t)]
    assert "ENTRY_FILLED" not in codes
    assert codes[-1] == "H1_PARENT_CANCEL_CONFIRMED"


def test_a_filled_stock_entry_whose_parent_cannot_be_read_opens_without_a_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.fill(t.entry_cid, "20.00")
    bid = r.b.rec(t.entry_cid).id
    r.sender.read_id(bid)  # the leg is FILLED in the outbox
    del r.b.orders[bid]  # and the broker no longer returns the parent
    r.sender._done.pop(bid, None)
    r.sender._open.pop(bid, None)
    r.oms._sync_entry(t)
    assert (t.state, t.stop_broker_id, t.stop_is_leg) == ("open", "", False)


# ---- _sync_entry: the entry's TTL -------------------------------------------------------------------------------
@pytest.mark.parametrize(("wait_s", "state"), [(4.999, "entering"), (5.0, "aborted")])
def test_an_unfilled_entry_is_cancelled_at_exactly_its_ttl(tmp_path: Path, wait_s: float, state: str) -> None:
    r = Rig(tmp_path)
    t = _entering(r, ttl=5)
    r.clock.sleep(wait_s)
    r.oms._sync_entry(t)
    assert t.state == state
    assert r.b.rec(t.entry_cid).status == ("canceled" if state == "aborted" else "new")
    assert _codes(t) == ([["ENTRY_TTL_EXPIRED"]] if state == "aborted" else [])


def test_an_entry_without_a_ttl_is_never_cancelled_by_time(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r, ttl=5)
    t.ttl_s = None  # a trade kept from before TTLs were required
    r.clock.sleep(10_000)
    r.oms._sync_entry(t)
    assert t.state == "entering"
    assert r.b.rec(t.entry_cid).status == "new"


def test_a_ttl_cancel_that_is_not_confirmed_leaves_the_entry_entering(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r, ttl=5)
    r.b.slow_cancel = True
    r.clock.sleep(5)
    r.oms._sync_entry(t)
    assert t.state == "entering"
    assert _codes(t) == []
    assert r.b.pending_cancel == {r.b.rec(t.entry_cid).id}


def test_a_fill_found_by_the_ttl_cancel_starts_h1_with_that_fill(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r, ttl=5)
    r.gw.poll()  # this poll's snapshot shows the entry unfilled
    r.b.fill(t.entry_cid, "20.00", qty=1)  # filled once, seen only by the cancel's own read
    r.clock.sleep(5)
    r.oms._sync_entry(t)
    assert t.state == "open"
    assert _codes(t) == [["H1_PARTIAL_FILL", "1", "10"], ["H1_PARENT_CANCEL_CONFIRMED", "1"]]
    assert (t.stop_broker_id, t.stop_is_leg) == ("", False)


# ---- _partial (H1) ---------------------------------------------------------------------------------------------
def test_a_partial_whose_parent_cancel_is_unconfirmed_waits_on_the_h1_timer(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.fill(t.entry_cid, "20.00", qty=3)
    r.b.slow_cancel = True
    r.oms._sync_entry(t)
    assert t.state == "entering"
    assert _codes(t) == [["H1_PARTIAL_FILL", "3", "10"]]
    assert t.h1_started_at == "2026-12-01T15:30:00+00:00"


def test_a_partial_whose_cancel_confirms_reads_the_parent_once_more_and_not_its_ended_leg(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.fill(t.entry_cid, "20.00", qty=3)
    before = r.b.calls.get("get", 0)
    r.oms._sync_entry(t)
    assert t.state == "open"
    assert _codes(t) == [["H1_PARTIAL_FILL", "3", "10"], ["H1_PARENT_CANCEL_CONFIRMED", "3"]]
    assert (t.stop_broker_id, t.stop_is_leg) == ("", False)
    assert r.b.calls["get"] - before == 3  # the entry's view, the cancel's confirmation, the re-read for its leg


def _leg_survives_cancel(r: Rig, t: Trade, monkeypatch: pytest.MonkeyPatch) -> Any:
    sl = r.b.stop_leg(t.entry_cid)
    real = r.b.cancel

    def cancel(oid: str) -> None:
        real(oid)
        if oid != sl.id:
            sl.status = "new"  # the held leg did not go with its parent

    monkeypatch.setattr(r.b, "cancel", cancel)
    return sl


def test_a_partial_whose_oto_leg_outlives_the_parent_is_not_called_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.fill(t.entry_cid, "20.00", qty=3)
    _leg_survives_cancel(r, t, monkeypatch)
    r.oms._sync_entry(t)
    assert t.state == "entering"
    assert _codes(t) == [["H1_PARTIAL_FILL", "3", "10"]]


def test_a_partial_whose_oto_leg_ends_a_moment_later_is_confirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.fill(t.entry_cid, "20.00", qty=3)
    sl = _leg_survives_cancel(r, t, monkeypatch)

    def end_leg() -> None:
        sl.status = "canceled"

    r.clock.on_sleep.append(end_leg)
    r.oms._sync_entry(t)
    assert t.state == "open"
    assert _codes(t)[-1] == ["H1_PARENT_CANCEL_CONFIRMED", "3"]


def test_an_option_partial_has_no_oto_leg_to_confirm(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _option(r, qty=2, fill=False, limit=1.0)  # a premium of $100 a contract: two fit the $200 loss cap
    r.b.fill(t.entry_cid, "1.00", qty=1)
    r.oms._sync_entry(t)
    assert t.state == "open"
    assert _codes(t) == [["H1_PARTIAL_FILL", "1", "2"], ["H1_PARENT_CANCEL_CONFIRMED", "1"]]


# ---- _late_entry_fills -------------------------------------------------------------------------------------------
def test_an_open_trade_keeps_cancelling_its_unended_entry_and_books_its_late_fills(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    t.state = "open"  # the H1 timer ran out before the cancel was confirmed
    r.b.fill(t.entry_cid, "20.00", qty=3)
    r.oms._late_entry_fills(t)
    assert r.b.rec(t.entry_cid).status == "canceled"
    assert t.filled_qty == 3
    assert _codes(t) == [["ENTRY_FILL_AFTER_OPEN", "3"]]


def test_a_parent_completed_after_the_h1_timer_adopts_its_live_oto_leg(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    t.state = "open"
    sl = r.b.stop_leg(t.entry_cid)
    r.b.fill(t.entry_cid, "20.00")
    r.oms._late_entry_fills(t)
    assert (t.stop_broker_id, t.stop_is_leg, t.group_id) == (sl.id, True, sl.group_id)
    assert _codes(t) == [["ENTRY_FILL_AFTER_OPEN", "10"], ["OTO_LEG_ADOPTED"]]


def test_a_completed_parent_that_cannot_be_read_again_adopts_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    t.state = "open"
    r.b.fill(t.entry_cid, "20.00")
    real = r.b.get
    answers: list[Callable[[str], BrokerOrder | None]] = [real, lambda _oid: None]

    def get(oid: str, **_kw: object) -> BrokerOrder | None:
        return answers.pop(0)(oid) if answers else real(oid)

    monkeypatch.setattr(r.b, "get", get)
    r.oms._late_entry_fills(t)
    assert (t.stop_broker_id, t.stop_is_leg) == ("", False)
    assert _codes(t) == [["ENTRY_FILL_AFTER_OPEN", "10"]]


@pytest.mark.parametrize("option", [True, False])
def test_an_open_trade_books_the_fills_of_an_entry_whose_end_is_known_already(tmp_path: Path, option: bool) -> None:
    """The last fill came over the stream: the outbox knows it and that the buy has ended, so nothing is looked up."""
    r = Rig(tmp_path)
    t = _option(r, qty=2, fill=False, limit=1.0) if option else _entering(r)
    t.state = "open"
    r.b.fill(t.entry_cid, "1.00" if option else "20.00")
    r.outbox.evidence(t.entry_cid, r.b.view(r.b.rec(t.entry_cid)), "STREAM")
    assert r.outbox.legs[t.entry_cid].terminal and t.held == 0
    asked = dict(r.b.calls)
    r.oms._late_entry_fills(t)
    assert t.held == t.qty and t.avg_entry == Decimal("1.00" if option else "20.00")
    late = [["ENTRY_FILL_AFTER_OPEN", str(t.qty)]]
    if option:
        assert _codes(t) == late and r.b.calls == asked
    else:  # its stop is the leg that went live with the last fill, never a second one beside it
        assert _codes(t) == [*late, ["OTO_LEG_ADOPTED"]] and t.stop_broker_id == r.b.stop_leg(t.entry_cid).id
    t.stop_broker_id = ""  # and with no stop of its own nothing is read for it again at every poll
    asked, n = dict(r.b.calls), len(t.notes)
    r.oms._late_entry_fills(t)
    assert r.b.calls == asked and len(t.notes) == n  # once


# ---- sync and _book_sell_legs ----------------------------------------------------------------------------------
def _working_exit(r: Rig) -> Trade:
    """An open stock trade with a far exit sell left working (its stop cancelled), past the sell timeout."""
    r.arm()
    _, t = r.entered()
    pos, oo = _book(r)
    r.oms.deadline = r.clock()  # the poll's budget is spent: the exit leaves its sell working
    assert r.oms.exit(t, 10, Decimal("25.00"), "TEST", pos, oo) is False
    r.oms.deadline = None
    assert [x.status for x in _sells(r)] == ["new"]
    r.clock.sleep(3)
    return t


def test_sync_follows_a_working_sell_past_its_timeout_and_puts_the_stop_back(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _working_exit(r)
    pos, oo = _book(r)
    r.oms.sync(t, pos, oo)
    assert [x.status for x in _sells(r)] == ["canceled"]
    assert t.state == "open"
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10]


def test_book_sell_legs_books_every_leg_past_gaps_and_failed_reads_then_closes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.pos["ABC"][0] = 100  # room at the broker for every sell below

    def send(kind: str, qty: int) -> str:
        cid = r.oms._cid(t, kind)
        req = (
            stop_request(cid, "ABC", qty, t.asset_class, Decimal("18.00"), None)
            if kind == "protect"
            else sell_request(cid, "ABC", qty, t.asset_class, Decimal("25.00"))
        )
        return r.sender.send(kind, t.trade_id, t.engine, req, entry=False).cid

    a, b, c = send("exit", 2), send("exit", 5), send("protect", 5)
    r.b.fill(b, "25.00")
    r.b.fill(c, "18.00")
    t.exit_cids, t.protect_cids = ["no-such-leg", a, b], [c]
    r.b.fail_gets = 1  # the first read (leg a) fails: the next legs are still read
    r.oms._book_sell_legs(t)
    assert _codes(t)[-3:] == [
        ["SELL_FILL_BOOKED", "exit", "5"],
        ["SELL_FILL_BOOKED", "protect", "5"],
        ["CLOSED", "exit"],
    ]
    assert (t.state, t.exit_reason, t.held) == ("closed", "exit", 0)


# ---- flatten and flatten_isolated ------------------------------------------------------------------------------
def test_flatten_marks_the_trade_closing_while_it_runs_and_passes_the_requester(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    seen: list[tuple[bool, str | None]] = []

    def fake(tt: Trade, reason: str, positions: object, oo: object, requester: str | None) -> bool:
        seen.append((tt.trade_id in r.oms._closing, requester))
        return True

    monkeypatch.setattr(r.oms, "_flatten", fake)
    assert r.oms.flatten(t, "KILL", {}, [], "owner") is True
    assert seen == [(True, "owner")]
    assert t.trade_id not in r.oms._closing
    r.oms._closing.add(t.trade_id)
    assert r.oms.flatten(t, "KILL", {}, []) is False
    assert len(seen) == 1


class _Boom(Exception):
    def __init__(self, code: object) -> None:
        super().__init__("boom")
        self.code = code


@pytest.mark.parametrize(
    ("code", "paged"), [("LEASE_NOT_HELD", "LEASE_NOT_HELD"), (7, "FLATTEN_FAILED"), ("", "FLATTEN_FAILED")]
)
def test_flatten_isolated_journals_and_pages_the_failures_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: object, paged: str
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()

    def boom(*a: object, **k: object) -> bool:
        raise _Boom(code)

    monkeypatch.setattr(r.oms, "_flatten", boom)
    r.pages.clear()
    assert r.oms.flatten_isolated(t, "KILL", {}, []) is False
    assert _codes(t)[-1] == ["FLATTEN_FAILED", paged]
    assert r.pages == [f"{paged}_T1", paged]


def test_flatten_isolated_still_pages_when_the_note_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()

    def boom(*a: object, **k: object) -> bool:
        raise RuntimeError("x")

    def no_note(*a: object, **k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(r.oms, "_flatten", boom)
    monkeypatch.setattr(r.oms, "note", no_note)
    r.pages.clear()
    assert r.oms.flatten_isolated(t, "KILL", {}, []) is False
    assert r.pages == ["FLATTEN_FAILED_T1", "FLATTEN_FAILED"]


def test_flatten_isolated_pages_the_bare_code_when_the_trade_page_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()

    def boom(*a: object, **k: object) -> bool:
        raise RuntimeError("x")

    def no_tpage(*a: object, **k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(r.oms, "_flatten", boom)
    monkeypatch.setattr(r.oms, "_tpage", no_tpage)
    r.pages.clear()
    assert r.oms.flatten_isolated(t, "KILL", {}, []) is False
    assert r.pages == ["FLATTEN_FAILED"]


# ---- _flatten: an entry still entering --------------------------------------------------------------------------
def test_flatten_of_an_unfilled_entry_cancels_it_and_reports_the_trade_done(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.gw.poll()  # this poll's snapshot shows the entry working: only the cancel's own read sees it end
    pos, oo = _book(r)
    assert r.oms.flatten(t, "KILL", pos, oo) is True
    assert r.b.rec(t.entry_cid).status == "canceled"
    assert t.state == "aborted"
    assert _codes(t) == [["ENTRY_ENDED_UNFILLED", "canceled"]]
    assert t.flatten_attempts == 0


def test_flatten_of_an_absent_entry_waits_without_reading_or_selling(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place = "never_arrived"
    doc = r.intent()
    r.submit(doc)
    t = r.trade(doc)
    for _ in range(3):
        r.clock.sleep(65)
        r.beat()
        r.gw.poll()
    assert t.state == "absent"
    start, gets = r.clock(), r.b.calls.get("get", 0)
    assert r.oms.flatten(t, "KILL", *_book(r)) is False
    assert (t.state, t.flatten_attempts) == ("absent", 0)
    assert (r.clock(), r.b.calls.get("get", 0)) == (start, gets)


def test_flatten_of_an_entry_whose_cancel_is_unconfirmed_starts_no_h1(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.slow_cancel = True
    assert r.oms.flatten(t, "KILL", *_book(r)) is False
    assert t.state == "entering"
    assert _codes(t) == []
    assert not _sells(r)


def test_flatten_of_a_partial_entry_retries_h1_and_sells_once_the_cancel_confirms(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r)
    r.b.fill(t.entry_cid, "20.00", qty=1)
    r.b.slow_cancel = True
    sleeps = [0]

    def settle_on_the_seventh_sleep() -> None:
        sleeps[0] += 1
        if sleeps[0] == 7:  # inside flatten's own second H1 attempt (3 sleeps per unconfirmed cancel before it)
            r.b.slow_cancel = False
            r.b.settle()

    r.clock.on_sleep.append(settle_on_the_seventh_sleep)
    r.oms.flatten(t, "KILL", *_book(r))
    assert _codes(t)[:2] == [["H1_PARTIAL_FILL", "1", "10"], ["H1_PARENT_CANCEL_CONFIRMED", "1"]]
    assert [(x.qty, x.limit) for x in _sells(r)] == [(1, Decimal("19.89"))]


def test_flatten_follows_a_working_sell_and_re_protects_after_its_timeout(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _working_exit(r)
    assert r.oms.flatten(t, "KILL", *_book(r)) is False
    assert [x.status for x in _sells(r)] == ["canceled"]
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10]
    assert t.flatten_attempts == 0


# ---- _flatten: quotes, halts and the 5-minute bound --------------------------------------------------------------
def _open_stock(r: Rig) -> Trade:
    r.arm()
    _, t = r.entered()
    r.pages.clear()
    return t


def test_an_option_bid_under_a_dollar_is_still_a_bid(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _option(r)
    r.quotes.set(OCC, "0.50", "0.60")
    r.oms.flatten(t, "KILL", *_book(r))
    assert "FLATTEN_NO_BID" not in [c[0] for c in _codes(t)]
    assert [x.limit for x in _sells(r, OCC)] == [Decimal("0.45")]


def test_a_trading_quote_ends_the_unknown_episode_and_sells_at_the_first_collar(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _open_stock(r)
    t.halt_unknown_since = "2026-12-01T15:00:00+00:00"
    r.oms.flatten(t, "KILL", *_book(r), "owner")
    assert r.oms.store.load_all()[0].halt_unknown_since == ""
    assert t.halt_unknown_since == ""
    assert [x.limit for x in _sells(r)] == [Decimal("19.89")]


@pytest.mark.parametrize(
    ("setup", "why", "unknown"),
    [("unknown", "HALT_UNKNOWN", True), ("halted", "HALT", False), ("none", "NO_QUOTE", True)],
)
def test_a_flatten_without_a_trading_quote_is_deferred_and_paged(
    tmp_path: Path, setup: str, why: str, unknown: bool
) -> None:
    r = Rig(tmp_path)
    t = _open_stock(r)
    if setup == "none":
        r.quotes.q.pop("ABC")
    else:
        r.quotes.set("ABC", "19.99", "20.01", halt_state=setup)
    first = "2026-12-01T15:30:00+00:00"
    assert r.oms.flatten(t, "KILL", *_book(r)) is False
    assert _codes(t)[-1] == ["FLATTEN_DEFERRED", why]
    assert r.pages == ["FLATTEN_DEFERRED_T1", "FLATTEN_DEFERRED"]
    assert (t.flatten_deferred_since, t.halt_unknown_since) == (first, first if unknown else "")
    r.clock.sleep(60)
    assert r.oms.flatten(t, "KILL", *_book(r)) is False
    assert (t.flatten_deferred_since, t.halt_unknown_since) == (first, first if unknown else "")
    assert not _sells(r)


@pytest.mark.parametrize(("wait_s", "late"), [(299.999, False), (300.0, True)])
def test_an_unknown_halt_state_is_bounded_at_exactly_five_minutes(tmp_path: Path, wait_s: float, late: bool) -> None:
    r = Rig(tmp_path)
    t = _open_stock(r)
    r.quotes.set("ABC", "19.99", "20.01", halt_state="unknown")
    r.oms.flatten(t, "KILL", *_book(r))
    r.clock.sleep(wait_s)
    r.oms.deadline = None
    r.oms.flatten(t, "KILL", *_book(r))
    codes = [c[0] for c in _codes(t)]
    assert ("FLATTEN_HALT_UNKNOWN_EXPIRED" in codes) is late
    assert "FLATTEN_LADDER_EXHAUSTED" not in codes
    assert [x.limit for x in _sells(r)] == ([Decimal("19.89")] if late else [])


@pytest.mark.parametrize(("to_close_s", "late"), [(301.0, False), (300.0, True)])
def test_an_unknown_halt_state_is_bounded_at_five_minutes_before_the_close(
    tmp_path: Path, to_close_s: float, late: bool
) -> None:
    r = Rig(tmp_path)
    t = _open_stock(r)
    close = r.clock() + dt.timedelta(seconds=to_close_s)
    r.oms.session_close = lambda: close
    r.quotes.set("ABC", "19.99", "20.01", halt_state="unknown")
    r.oms.flatten(t, "KILL", *_book(r))
    assert ("FLATTEN_HALT_UNKNOWN_EXPIRED" in [c[0] for c in _codes(t)]) is late
    assert len(_sells(r)) == (1 if late else 0)


# ---- _flatten: no quote after the bound: the broker's mark -------------------------------------------------------
def _past_bound_without_quote(r: Rig) -> Trade:
    t = _open_stock(r)
    r.quotes.q.pop("ABC")
    r.oms.flatten(t, "KILL", *_book(r))
    r.clock.sleep(300)
    r.oms.deadline = None  # no poll budget: a sell is followed to its timeout here
    return t


@pytest.mark.parametrize("case", ["read_fails", "no_position", "zero_mark"])
def test_no_quote_and_no_broker_price_sells_nothing(tmp_path: Path, case: str) -> None:
    r = Rig(tmp_path)
    t = _past_bound_without_quote(r)
    pos, oo = _book(r)
    if case == "read_fails":
        r.b.fail_reads = 1
    elif case == "no_position":
        del r.b.pos["ABC"]
    else:
        r.b.marks["ABC"] = Decimal(0)
    assert r.oms.flatten(t, "KILL", pos, oo) is False
    assert _codes(t)[-1] == ["FLATTEN_NO_PRICE"]
    assert not _sells(r)


@pytest.mark.parametrize(("mark", "limit"), [("20.00", "19.60"), ("0.50", "0.49")])
def test_no_quote_after_the_bound_sells_at_the_widest_collar_off_the_brokers_mark(
    tmp_path: Path, mark: str, limit: str
) -> None:
    r = Rig(tmp_path)
    t = _past_bound_without_quote(r)
    r.b.marks["ABC"] = Decimal(mark)
    assert r.oms.flatten(t, "KILL", *_book(r), "owner") is False
    assert "FLATTEN_ON_BROKER_MARK" in [c[0] for c in _codes(t)]
    assert [(x.type, x.limit) for x in _sells(r)] == [("limit", Decimal(limit))]
    leg = r.outbox.legs[t.exit_cids[-1]]
    assert (leg.kind, leg.requested_by, t.exit_reason) == ("flatten", "owner", "KILL")
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10]  # the unfilled sell ended and the stop went back


# ---- _flatten: the collar ladder ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("attempts", "otype", "limit"),
    [
        (0, "limit", Decimal("19.89")),
        (1, "limit", Decimal("19.79")),
        (2, "limit", Decimal("19.59")),
        (3, "market", None),
    ],
)
def test_a_stock_flatten_widens_the_collar_each_attempt_then_sends_a_market_order(
    tmp_path: Path, attempts: int, otype: str, limit: Decimal | None
) -> None:
    r = Rig(tmp_path)
    t = _open_stock(r)
    t.flatten_attempts = attempts
    assert r.oms.flatten(t, "KILL", *_book(r), "owner") is False
    assert t.flatten_attempts == attempts + 1
    assert [(x.type, x.limit) for x in _sells(r)] == [(otype, limit)]
    leg = r.outbox.legs[t.exit_cids[-1]]
    assert (leg.kind, leg.requested_by, t.exit_reason) == ("flatten", "owner", "KILL")
    assert "FLATTEN_LADDER_EXHAUSTED" not in [c[0] for c in _codes(t)]
    assert [s.qty for s in r.b.resting_stops("ABC")] == [10]


def test_an_option_past_the_ladder_stays_on_the_widest_collar(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _option(r)
    r.quotes.set(OCC, "2.95", "3.05")
    t.flatten_attempts = 3
    r.oms.flatten(t, "KILL", *_book(r))
    assert [(x.type, x.limit) for x in _sells(r, OCC)] == [("limit", Decimal("2.85"))]
    assert "FLATTEN_LADDER_EXHAUSTED" not in [c[0] for c in _codes(t)]


def test_a_stock_past_the_ladder_while_unknown_notes_every_time_and_pages_once(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _open_stock(r)
    r.quotes.set("ABC", "19.99", "20.01", halt_state="unknown")
    r.oms.flatten(t, "KILL", *_book(r))
    r.clock.sleep(300)
    r.oms.deadline = None
    t.flatten_attempts = 3
    r.oms.flatten(t, "KILL", *_book(r))
    r.oms.flatten(t, "KILL", *_book(r))
    assert [c[0] for c in _codes(t)].count("FLATTEN_LADDER_EXHAUSTED") == 2
    assert r.pages.count("FLATTEN_LADDER_EXHAUSTED") == 1
    assert [(x.type, x.limit) for x in _sells(r)] == [("limit", Decimal("19.59"))] * 2


def test_a_ttl_cancel_confirmed_only_inside_h1_opens_the_trade(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t = _entering(r, ttl=5)
    r.gw.poll()
    r.b.fill(t.entry_cid, "20.00", qty=1)
    r.b.slow_cancel = True
    sleeps = [0]

    def settle_on_the_fourth_sleep() -> None:
        sleeps[0] += 1
        if sleeps[0] == 4:  # after the TTL cancel's own 3 unconfirmed sleeps: inside H1's confirmation
            r.b.slow_cancel = False
            r.b.settle()

    r.clock.on_sleep.append(settle_on_the_fourth_sleep)
    r.clock.sleep(5)
    sleeps[0] = 0
    r.oms.deadline = None
    r.oms._sync_entry(t)
    assert t.state == "open"
    assert _codes(t) == [["H1_PARTIAL_FILL", "1", "10"], ["H1_PARENT_CANCEL_CONFIRMED", "1"]]
