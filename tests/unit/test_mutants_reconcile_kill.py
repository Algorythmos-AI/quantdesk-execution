"""Behaviour pins for the resolver, the end-of-day reconcile, the deliveries file and the kill controller, written
against the mutation survivors of CI run 47608762640. Each test asserts the exact boundary, code, field or count a
surviving mutant changed: the resolver's window and back-off, the journal-fill sums, the delivery ids and the kill
controller's cancels per state."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from quantdesk_core.kill import KillReading, KillState

from doubles.rig import DAY, OCC, T0, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.kill.controller import Heartbeats
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.resolver import Resolver
from quantdesk_execution.outbox.store import Leg
from quantdesk_execution.reconcile import deliveries, eod
from quantdesk_execution.types import AssetClass, BrokerOrder, Fill, OrderRequest

D = Decimal


# ---- outbox.resolver ----------------------------------------------------------------------------------------------


def sent_leg(r: Rig, place: bool = False) -> Leg:
    """A stock entry leg recorded as SENT. With `place`, the broker also holds the order (a lost response)."""
    req = OrderRequest(
        "qd-gap_hunter-20261201-aaaaaaaaaaaaaaaa-e1", "ABC", "buy", 10, "limit", "day", AssetClass.STOCK, D(20)
    )
    leg = r.outbox.sent("entry", "qd-gap_hunter-20261201-aaaaaaaaaaaaaaaa", "gap_hunter", req, must_journal=True)
    if place:
        r.b.place(req)
    return leg


def test_a_lookup_that_finds_the_order_journals_it_as_found_by_lookup(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r, place=True)
    r.outbox.unknown(leg)
    res = Resolver(r.b, r.outbox)
    assert res.resolve(leg) is S.WORKING
    assert leg.lookups == 0 and leg.history[-1] == "resolved"
    assert r.journal.records()[-1]["reason_code"] == "FOUND_LOOKUP"


def test_each_404_counts_one_lookup_and_absent_needs_the_window_and_exactly_three(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r)
    res = Resolver(r.b, r.outbox)
    assert res.resolve(leg) is S.PENDING_UNRESOLVED and leg.lookups == 1 and leg.pending_since == T0
    r.clock.sleep(60)
    assert res.resolve(leg) is S.PENDING_UNRESOLVED and leg.lookups == 2
    r.clock.sleep(60)  # 120 s since pending: the window is met, but only two lookups said 404 so far
    assert res.resolve(leg) is S.ABSENT and leg.lookups == 3  # the third lookup, at the window, settles it


def test_the_window_runs_from_pending_not_from_the_send(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r)
    res = Resolver(r.b, r.outbox)
    r.clock.sleep(100)
    for _ in range(3):
        res.resolve(leg)
    assert leg.lookups == 3 and leg.pending_since == T0 + dt.timedelta(seconds=100)
    r.clock.sleep(25)  # 125 s after the send, 25 s after pending
    assert res.resolve(leg) is S.PENDING_UNRESOLVED
    r.clock.sleep(95)  # 120 s after pending
    assert res.resolve(leg) is S.ABSENT


def test_a_history_search_that_fails_does_not_stop_the_absent_decision(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r)

    def boom(after: dt.datetime) -> list[BrokerOrder]:
        raise TransportError("down")

    res = Resolver(SimpleNamespace(get_by_client_id=r.b.get_by_client_id, orders_since=boom), r.outbox)
    res.resolve(leg)
    res.resolve(leg)
    r.clock.sleep(120)
    assert res.resolve(leg) is S.ABSENT


def test_the_history_search_takes_only_our_id_with_our_terms(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r)
    other = BrokerOrder("b9", leg.cid, "ABC", "buy", 99, 0, "limit", D(20), None, "day", "new")
    found = [other]
    broker = SimpleNamespace(get_by_client_id=lambda cid, **_kw: None, orders_since=lambda after: list(found))
    res = Resolver(broker, r.outbox)
    res.resolve(leg)
    res.resolve(leg)
    r.clock.sleep(120)
    assert res.resolve(leg) is S.ABSENT and leg.broker_id is None  # other terms under our id are not evidence
    leg2 = r.outbox.sent(
        "entry",
        "qd-gap_hunter-20261201-bbbbbbbbbbbbbbbb",
        "gap_hunter",
        OrderRequest(
            "qd-gap_hunter-20261201-bbbbbbbbbbbbbbbb-e1", "ABC", "buy", 10, "limit", "day", AssetClass.STOCK, D(20)
        ),
        must_journal=True,
    )
    res.resolve(leg2)
    res.resolve(leg2)
    r.clock.sleep(120)
    found[:] = [BrokerOrder("b7", leg2.cid, "ABC", "buy", 10, 0, "limit", D(20), None, "day", "new")]
    assert res.resolve(leg2) is S.WORKING and leg2.broker_id == "b7"  # found in the history: settled, not absent
    assert r.journal.records()[-1]["reason_code"] == "FOUND_HISTORY"


def test_due_at_exactly_the_next_time_and_the_minute_s_budget_drops_entries_a_minute_old(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r)
    res = Resolver(r.b, r.outbox)
    res._next[leg.cid] = T0 + dt.timedelta(seconds=10)
    assert res.due(leg) is False
    r.clock.sleep(10)
    assert res.due(leg) is True
    res._recent = [r.clock()] * 5
    assert res.due(leg) is False
    r.clock.sleep(59)
    assert res.due(leg) is False
    r.clock.sleep(1)
    assert res.due(leg) is True  # entries exactly 60 s old no longer count


@pytest.mark.parametrize(
    ("state", "lookups", "step_s"),
    [
        (S.PENDING_UNRESOLVED, 0, 2.0),
        (S.PENDING_UNRESOLVED, 3, 8.0),
        (S.PENDING_UNRESOLVED, 10, 60.0),
        (S.ABSENT, 3, 60.0),
    ],
)
def test_the_back_off_doubles_per_lookup_capped_at_a_minute_and_absent_legs_wait_a_minute(
    tmp_path: Path, state: S, lookups: int, step_s: float
) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r)
    leg.state, leg.lookups = state, lookups
    res = Resolver(r.b, r.outbox)
    res._booked(leg)
    assert res._next[leg.cid] == T0 + dt.timedelta(seconds=step_s) and res._recent == [T0]


def test_the_sweep_takes_unresolved_legs_and_absent_legs_inside_eight_hours_only(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    leg = sent_leg(r, place=True)
    res = Resolver(r.b, r.outbox)
    assert res.sweep() == [leg] and leg.state is S.WORKING
    assert res.sweep() == []  # settled: not looked up again
    absent = sent_leg_absent(r)
    r.clock.sleep(8 * 3600 - 1)
    assert res.sweep() == [absent]
    r.clock.sleep(1)
    res.wake()
    assert res.sweep() == []  # exactly eight hours after the send the watch ends


def sent_leg_absent(r: Rig) -> Leg:
    req = OrderRequest(
        "qd-gap_hunter-20261201-cccccccccccccccc-e1", "ABC", "buy", 10, "limit", "day", AssetClass.STOCK, D(20)
    )
    leg = r.outbox.sent("entry", "qd-gap_hunter-20261201-cccccccccccccccc", "gap_hunter", req, must_journal=True)
    r.outbox.unknown(leg)
    r.outbox.pending(leg)
    r.outbox.absent(leg)
    return leg


# ---- reconcile.eod ------------------------------------------------------------------------------------------------


def leg(cid: str, broker_id: str | None, filled: int, intent: str = "qd-gap_hunter-20261201-aaaaaaaaaaaaaaaa") -> Leg:
    req = OrderRequest(cid, "ABC", "buy", 10, "limit", "day", AssetClass.STOCK, D(20))
    return Leg(cid, intent, "gap_hunter", "entry", req, T0, S.WORKING, broker_id=broker_id, filled_qty=filled)


def trade(date: str, sells: dict[str, list[str]]) -> Trade:
    return Trade(
        "qd-gap_hunter-20261201-dddddddddddddddd",
        "gap_hunter",
        AssetClass.STOCK,
        "ABC",
        "ABC",
        date,
        10,
        "c",
        D(20),
        D(19),
        None,
        60,
        T0.isoformat(),
        sells=sells,
    )


def test_journal_fills_sums_the_day_s_legs_and_trade_sells_per_broker_id() -> None:
    legs = {
        "e1": leg("e1", "b1", 3),
        "e2": leg("e2", "b2", 0),  # unfilled: not a fill
        "e3": leg("e3", None, 5),  # no broker id: nothing to compare with
        "e4": leg("e4", "b4", 4, intent="qd-gap_hunter-20261130-aaaaaaaaaaaaaaaa"),  # another day
        "e5": leg("e5", "b7", 2),  # a leg no trade knows: only the day filter decides whether it counts
    }
    outbox = SimpleNamespace(legs=legs)
    trades = [trade("2026-11-30", {"b9": ["9", "20"]}), trade("2026-12-01", {"b1": ["4", "21"], "b5": ["2", "21"]})]
    assert eod.journal_fills(outbox, trades, DAY) == {"b1": 4, "b5": 2, "b7": 2}  # type: ignore[arg-type]


def fill(oid: str, qty: int) -> Fill:
    return Fill(oid, "ABC", "sell", qty, D(21), T0)


def test_compare_sums_the_broker_s_fills_per_order_and_lists_every_difference_either_way() -> None:
    res = eod.compare({"o1": 7, "o2": 1, "o3": 0}, [fill("o1", 3), fill("o1", 4), fill("o4", 0), fill("o5", 2)], DAY)
    assert res.mismatches == ["o2", "o5"] and res.ok is False
    assert eod.compare({"o1": 7}, [fill("o1", 7)], DAY).ok is True


def test_the_reconcile_block_file_names_the_date_the_count_and_the_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    res = eod.EodResult(DAY, ["o1", "o2"])
    eod.write_block(tmp_path, res)
    assert json.loads((tmp_path / "reconcile_block.json").read_text()) == {
        "date": "2026-12-01",
        "mismatches": 2,
        "code": "RECONCILE_MISMATCH",
    }
    assert eod.blocked(tmp_path) is True
    assert eod.blocked(tmp_path / "other") is False

    def unreadable(self: Path) -> bool:
        raise OSError("EIO")

    monkeypatch.setattr(Path, "exists", unreadable)
    assert eod.blocked(tmp_path) is True  # a folder that cannot be read fails closed


# ---- reconcile.deliveries -----------------------------------------------------------------------------------------


def test_from_events_sums_optrd_shares_per_symbol_and_skips_what_it_cannot_read() -> None:
    rows = [
        {"type": "OPTRD", "symbol": "ABC", "qty": "abc"},
        {"type": "OPTRD", "symbol": "ABC"},
        {"type": "OPTRD", "qty": "100"},
        {"type": "OPTRD", "symbol": "XYZ", "qty": "0"},
        {"type": "OPEXC", "symbol": OCC, "qty": "1"},
        {"type": "OPTRD", "symbol": "ABC", "qty": "100"},
        {"type": "OPTRD", "symbol": "ABC", "qty": "50"},
        {"type": "OPTRD", "symbol": "DEF", "qty": "-100"},
    ]
    assert deliveries.from_events(rows) == {"ABC": 150, "DEF": -100}


def test_kinds_needs_both_an_exercise_or_assignment_row_and_an_occ_symbol() -> None:
    assert deliveries.kinds([{"type": "OPEXC", "symbol": "ABC"}, {"type": "OPEXC"}, {"symbol": OCC}]) == {}
    assert deliveries.kinds([{"type": "OPASN", "symbol": OCC}]) == {"ABC": "assignment"}


def test_a_deliveries_file_that_is_not_an_object_reads_as_empty(tmp_path: Path) -> None:
    (tmp_path / "deliveries.json").write_text("[]")
    assert deliveries.load(tmp_path) == {}


def test_by_symbol_sums_the_open_deliveries_of_a_symbol() -> None:
    known = {
        "dlv-20261204-0001": {"symbol": "ABC", "qty": 100, "date": "2026-12-04", "closed": True},
        "dlv-20261204-0002": {"symbol": "ABC", "qty": 100, "date": "2026-12-04", "closed": False},
        "dlv-20261204-0003": {"symbol": "ABC", "qty": 50, "date": "2026-12-04"},
    }
    assert deliveries.by_symbol(known) == {"ABC": 150}


def test_prune_drops_closed_deliveries_only_once_they_are_older_than_thirty_days() -> None:
    today = dt.date(2026, 12, 31)
    known = {
        "a": {"symbol": "ABC", "qty": 1, "date": "2026-12-01", "closed": True},  # exactly 30 days
        "b": {"symbol": "ABC", "qty": 1, "date": "2026-11-30", "closed": True},  # 31 days
        "c": {"symbol": "ABC", "qty": 1, "date": "2026-11-01", "closed": False},
    }
    assert deliveries.prune(known, today) is True and sorted(known) == ["a", "c"]
    assert deliveries.prune(known, today) is False


def test_public_keeps_only_the_two_known_kinds_and_the_last_64_entries() -> None:
    known = {
        f"dlv-20261204-{n:04d}": {"symbol": "ABC", "qty": 1, "date": "2026-12-04", "kind": "bogus"} for n in range(65)
    }
    out = deliveries.public(known)
    assert len(out) == 64 and out[0]["id"] == "dlv-20261204-0001" and out[0]["kind"] is None
    assert out[0] == {
        "id": "dlv-20261204-0001",
        "symbol_ref_only": False,
        "qty": 1,
        "kind": None,
        "date": "2026-12-04",
        "closed": False,
    }


def test_record_numbers_the_day_s_deliveries_in_order_skipping_what_is_already_recorded(tmp_path: Path) -> None:
    day = dt.date(2026, 12, 4)
    assert deliveries.record(tmp_path, day, {"ABC": 100}, {"ABC": "exercise"}) == ["dlv-20261204-0001"]
    assert deliveries.record(tmp_path, day, {"ABC": 100, "XYZ": 50}) == ["dlv-20261204-0002"]
    known = deliveries.load(tmp_path)
    assert known["dlv-20261204-0001"] == {
        "symbol": "ABC",
        "qty": 100,
        "date": "2026-12-04",
        "kind": "exercise",
        "closed": False,
    }
    assert known["dlv-20261204-0002"]["symbol"] == "XYZ" and known["dlv-20261204-0002"]["kind"] is None
    assert deliveries.record(tmp_path, dt.date(2026, 12, 7), {"ABC": 100}) == ["dlv-20261207-0001"]


def test_save_writes_sorted_json(tmp_path: Path) -> None:
    known = {"dlv-b": {"symbol": "ABC", "qty": 1}, "dlv-a": {"symbol": "XYZ", "qty": 2}}
    deliveries.save(tmp_path, known)
    text = (tmp_path / "deliveries.json").read_text()
    assert text == json.dumps(known, sort_keys=True) and text.startswith('{"dlv-a"')


# ---- kill.controller ----------------------------------------------------------------------------------------------


def test_a_heartbeat_is_fresh_up_to_and_including_its_maximum_age() -> None:
    now = [100.0]
    hb = Heartbeats(30.0, monotonic=lambda: now[0])
    assert hb.ok("e") is False and hb.age_s("e") is None
    hb.beat("e")
    now[0] = 130.0
    assert hb.ok("e") is True and hb.age_s("e") == 30.0
    now[0] = 130.001
    assert hb.ok("e") is False


def test_the_reading_floors_at_no_entries_from_the_gateway_on_a_lost_heartbeat_or_a_halt(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.beat()
    assert r.gw.kill.reading("gap_hunter") == KillReading(None, "none", False)
    assert r.gw.kill.reading("gap_hunter", market_halt=True) == KillReading(KillState.NO_ENTRIES, "gateway", False)
    assert r.gw.kill.reading("options_clone", True) == KillReading(KillState.NO_ENTRIES, "gateway", False)
    r.kill(2, "gap_hunter")
    assert r.gw.kill.reading("gap_hunter", market_halt=True) == KillReading(KillState.CANCEL_ALL, "engine", False)


def two_working_entries(r: Rig) -> tuple[Trade, Trade]:
    r.arm()
    _, t1 = r.entered(fill=False)
    _, t2 = r.entered(fill=False, symbol="XYZ")
    return t1, t2


def test_cancel_counts_the_engine_s_working_orders_of_the_kinds_asked_for(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t1, t2 = two_working_entries(r)
    _, t3 = r.entered(fill=False, symbol="DEF", engine="options_clone")
    _, t4 = r.entered(fill=False, symbol="GHI")
    r.b.fill(t4.entry_cid, "20.00")
    orders = [r.b.view(r.b.rec(t.entry_cid)) for t in (t4, t3, t1, t2)]  # a filled one first, then another engine's
    assert r.gw.kill._cancel("gap_hunter", orders, {"exit"}) == 0
    assert r.gw.kill._cancel("gap_hunter", orders, {"entry"}) == 2
    assert {r.b.rec(t.entry_cid).status for t in (t1, t2)} == {"canceled"}
    assert r.b.rec(t3.entry_cid).status == "new" and r.b.rec(t4.entry_cid).status == "filled"
    assert r.gw.kill._cancel("options_clone", orders, {"entry"}) == 1


def positions(r: Rig) -> dict[str, Any]:
    return {p.symbol: p for p in r.b.positions()}


def test_state_one_cancels_the_engine_s_entries_through_the_open_orders_or_the_trade_s_own_leg(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t1, t2 = two_working_entries(r)
    r.b.fill(t2.entry_cid, "20.00", qty=1)  # a partial: the trade loop leaves it, the order list catches it
    out = r.gw.kill.apply(["gap_hunter", "options_clone"], positions(r), r.b.open_orders(), market_halt=True)
    assert out == {e: KillReading(KillState.NO_ENTRIES, "gateway", False) for e in ("gap_hunter", "options_clone")}
    assert {r.b.rec(t.entry_cid).status for t in (t1, t2)} == {"canceled"}
    r2 = Rig(tmp_path / "b")
    t1, t2 = two_working_entries(r2)
    t2.filled_qty = 1  # the trade knows of a partial fill
    r2.kill(1, "gap_hunter")
    r2.gw.kill.apply(["gap_hunter"], positions(r2), [], market_halt=False)  # no order list: the trade's leg
    assert r2.b.rec(t1.entry_cid).status == "canceled"
    assert r2.b.rec(t2.entry_cid).status == "new"  # a partly filled entry is not cancelled blind
    r2.gw.kill.apply(["gap_hunter"], positions(r2), r2.b.open_orders(), market_halt=False)
    assert r2.b.rec(t2.entry_cid).status == "canceled"  # the order list catches it: an entry of this engine


def test_an_engine_without_a_kill_state_does_not_stop_the_other_engines_from_being_read(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.beat()
    r.kill(1, "gap_hunter")
    out = r.gw.kill.apply(["options_clone", "gap_hunter"], {}, [], market_halt=False)
    assert out == {
        "options_clone": KillReading(None, "none", False),
        "gap_hunter": KillReading(KillState.NO_ENTRIES, "engine", False),
    }


def test_a_trade_whose_entry_leg_is_gone_from_the_outbox_is_skipped_not_an_error(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    t1, _ = two_working_entries(r)
    del r.outbox.legs[t1.entry_cid]
    r.kill(1, "gap_hunter")
    r.gw.kill.apply(["gap_hunter"], positions(r), [], market_halt=False)
    assert r.b.rec(t1.entry_cid).status == "new"


def test_an_unreadable_kill_file_pages_once_per_engine_and_every_engine_is_still_read(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.beat()
    (r.control / "ROOT").write_text("not json")
    out = r.gw.kill.apply(["gap_hunter", "options_clone"], {}, [], market_halt=False)
    assert set(out) == {"gap_hunter", "options_clone"} and r.pages == ["KILL_FILE_UNREADABLE"] * 2
    assert out["gap_hunter"] == KillReading(KillState.NO_ENTRIES, "root", True)


def test_state_two_cancels_the_engine_s_working_exits_and_state_one_does_not(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.quotes.set("ABC", "19.99", "20.01")

    def slow_once_the_sell_is_out() -> (
        None
    ):  # the exit's own cancel after its timeout never settles: the sell stays live
        r.b.slow_cancel = any(x.type == "limit" for x in r.b.working("ABC"))

    r.clock.on_sleep.append(slow_once_the_sell_is_out)
    assert r.submit(r.intent("exit", qty=10, limit=25.0, stop=None)).status == "accepted"
    (sell,) = [x for x in r.b.working("ABC") if x.type == "limit"]
    assert sell.status == "new" and sell.id in r.b.pending_cancel

    def cancels() -> int:
        return sum(
            1
            for rec in r.journal.records()
            if rec.get("event") == "cancel_requested" and rec["client_order_id"] == sell.cid
        )

    n = cancels()
    r.kill(1, "gap_hunter")
    r.gw.kill.apply(["gap_hunter"], positions(r), r.b.open_orders(), market_halt=False)
    assert cancels() == n
    r.kill(2, "gap_hunter")
    r.gw.kill.apply(["gap_hunter"], positions(r), r.b.open_orders(), market_halt=False)
    assert cancels() == n + 1
    r.b.settle()
    assert sell.status == "canceled"


def test_state_three_flattens_every_trade_of_the_engine_with_the_kill_reason(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.99", "20.01")
    r.fill_sells_when_sleeping("ABC")
    r.kill(3, "gap_hunter")
    r.gw.kill.apply(["gap_hunter"], positions(r), r.b.open_orders(), market_halt=False)
    assert t.state == "closed" and t.exit_reason == "KILL_3" and r.b.held_qty("ABC") == 0
    assert "FLATTEN_FAILED" not in r.pages


def test_a_state_three_sell_that_never_fills_is_cancelled_and_the_stop_goes_back_without_a_page(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.99", "20.01")
    r.kill(3, "gap_hunter")
    r.gw.kill.apply(["gap_hunter"], positions(r), r.b.open_orders(), market_halt=False)
    assert t.state == "open" and t.exit_reason == "KILL_3" and t.flatten_attempts == 1
    assert [(x.type, x.status, x.qty) for x in r.b.working("ABC")] == [("stop", "new", 10)]
    assert r.pages == []  # the positions map and the order list reached the re-protect: nothing failed
