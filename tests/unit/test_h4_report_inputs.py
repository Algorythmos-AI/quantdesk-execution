"""H4 (design 19.0, D-032 PR 7b): the daily report's inputs.

- `protected`, `protect_missing` and `rerested` order events, journalled as contract documents, once each, and never
  in the way of the protective step that writes them;
- `eod/<date>.json`, written by every end-of-day run whatever its outcome, with an orphan count that is null (never 0)
  when the open orders could not be read;
- `pages.jsonl`, one line per page, resolve and loss, never claiming a channel took a page it cannot see."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import contracts, ledger
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment
from quantdesk_core.ids import CLIENT_ORDER_ID_RE, LEGS, client_order_id
from quantdesk_core.safety import DisarmReason

from doubles.rig import Rig
from quantdesk_execution import jobs, runtime
from quantdesk_execution.broker.alpaca import parse_order
from quantdesk_execution.broker.base import BrokerError, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.journal import BROKER_RAW_KEYS, Journal, JournalError, order_event
from quantdesk_execution.outbox.store import Outbox, _cid_parts
from quantdesk_execution.reconcile import eod
from quantdesk_execution.types import BrokerOrder

EOD_AT = dt.datetime(2026, 12, 4, 16, 45, tzinfo=ET)


# ---- helpers ---------------------------------------------------------------------------------------------------
def events(r: Rig, *names: str) -> list[dict[str, Any]]:
    return [d for d in r.journal.records() if d.get("event") in names]


def opened(tmp_path: Path, **kw: Any) -> tuple[Rig, Trade]:
    r = Rig(tmp_path, **kw)
    r.arm()
    _, t = r.entered()
    return r, t


def poll_protect(r: Rig, t: Trade) -> None:
    orders = r.b.open_orders()
    r.sender.snapshot(orders)
    r.oms.deadline = None
    r.oms.protect(t, {p.symbol: p for p in r.b.positions()}, orders)


def result(r: Rig, day: str = "2026-12-04") -> dict[str, Any]:
    out: dict[str, Any] = json.loads((r.data / "eod" / f"{day}.json").read_text())
    return out


# ---- protected / protect_missing / rerested ----------------------------------------------------------------------
def test_h4_protected_events_written(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    (p,) = events(r, "protected")
    assert (p["intent_id"], p["engine"], p["account_ref"]) == (t.trade_id, t.engine, "live-main")
    assert p["broker_order_id"] == t.stop_broker_id and p["broker_status"] in ("new", "accepted")
    assert t.protected_at and not t.rerest_due
    r.gw.poll()
    poll_protect(r, t)
    assert len(events(r, "protected")) == 1 and events(r, "rerested", "protect_missing") == []  # once a trade

    stop = t.stop_broker_id
    r.b.cancel(stop)  # the stop is gone at the broker
    poll_protect(r, t)
    (m,) = events(r, "protect_missing")
    assert (m["intent_id"], m["broker_order_id"], m["reason_code"]) == (t.trade_id, stop, "PROTECT_MISSING")
    assert t.rerest_due  # re-rested this poll, seen resting at the next
    poll_protect(r, t)
    (rr,) = events(r, "rerested")
    assert rr["intent_id"] == t.trade_id and rr["broker_order_id"] == t.stop_broker_id != stop
    assert rr["client_order_id"] == t.stop_cid  # our own stop: its client order id is ours
    poll_protect(r, t)
    assert len(events(r, "rerested")) == 1 and len(events(r, "protected")) == 1 and not t.rerest_due


def test_h4_protection_events_are_contract_documents_and_not_legs(tmp_path: Path) -> None:
    """Every one passed the journal's schema check (append validates); replay passes them over."""
    r, t = opened(tmp_path)
    r.b.cancel(t.stop_broker_id)
    poll_protect(r, t)
    poll_protect(r, t)
    docs = events(r, "protected", "protect_missing", "rerested")
    assert [d["event"] for d in docs] == ["protected", "protect_missing", "rerested"]
    assert docs[0]["client_order_id"] is None  # the OTO leg's client order id is the broker's, not ours

    def view(x: Any) -> tuple[Any, ...]:
        return (x.state, x.broker_id, x.filled_qty, x.status)

    legs = {cid: view(x) for cid, x in r.outbox.legs.items()}
    r.restart()
    assert {cid: view(x) for cid, x in r.outbox.legs.items()} == legs
    steps = {e for x in r.outbox.legs.values() for e in x.history}
    assert not steps & {"protected", "protect_missing", "rerested"}  # our re-rested stop's leg included


def test_h4_a_trade_remembers_it_was_protected_across_a_restart(tmp_path: Path) -> None:
    r, t = opened(tmp_path)
    r.restart()
    t2 = r.oms.trades[t.trade_id]
    assert t2.protected_at == t.protected_at
    poll_protect(r, t2)
    assert len(events(r, "protected")) == 1


@pytest.mark.parametrize("fault", [JournalError("disk"), ValueError("bug")])
def test_h4_evidence_that_cannot_be_written_never_stops_protection(tmp_path: Path, fault: Exception) -> None:
    r, t = opened(tmp_path)
    stop = t.stop_broker_id
    r.b.cancel(stop)

    real = r.journal.append

    def refuse(doc: Any) -> int:
        if doc.get("event") in ("protected", "protect_missing", "rerested"):
            raise fault
        return real(doc)

    r.journal.append = refuse  # type: ignore[method-assign]
    poll_protect(r, t)
    assert "PROTECT_MISSING" in r.pages and t.rerests == 1  # paged and counted
    assert t.stop_broker_id and t.stop_broker_id != stop  # and re-rested
    assert [s.id for s in r.b.resting_stops("ABC")] == [t.stop_broker_id]
    poll_protect(r, t)  # seen resting: the `rerested` append fails too, and the trade goes on
    assert [s.id for s in r.b.resting_stops("ABC")] == [t.stop_broker_id] and not t.rerest_due


# ---- the end-of-day result file ------------------------------------------------------------------------------------
def test_h4_eod_result_written_every_run(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=EOD_AT)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    got = result(r)
    assert got == {
        "date": "2026-12-04",
        "ran_at": got["ran_at"],
        "compared": 0,
        "mismatches": 0,
        "orphans": 0,
        "code": "OK",
    }
    assert dt.datetime.fromisoformat(got["ran_at"]) == r.clock()


def at_close(r: Rig) -> None:
    r.clock.t = r.clock.t.replace(hour=16, minute=45)


def test_h4_eod_result_on_a_mismatch(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    at_close(r)
    r.b.fill_log.append(r.b.fill_log[-1].__class__("b-99999", "ABC", "buy", 1, Decimal(20), r.clock(), "x"))
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    got = result(r, "2026-12-01")
    assert (got["code"], got["mismatches"], got["compared"]) == ("RECONCILE_MISMATCH", 1, 2)
    assert (r.data / eod.BLOCK_FILE).exists()


@pytest.mark.parametrize("err", [TransportError("down"), BrokerError("refused")])
def test_h4_eod_result_when_the_broker_cannot_be_read(tmp_path: Path, err: Exception) -> None:
    r = Rig(tmp_path, now=EOD_AT)

    def fills(_d: dt.date) -> list[Any]:
        raise err

    r.b.fills = fills  # type: ignore[method-assign,assignment]
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.FAILED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == ("EOD_RECONCILE_BROKER_UNREADABLE", None, None)
    assert "EOD_RECONCILE_BROKER_UNREADABLE" in r.pages


def test_h4_eod_result_written_when_the_run_raises(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=EOD_AT)

    def boom(*_a: Any) -> None:
        raise OSError("latches")

    r.gw.latches.record_day = boom  # type: ignore[method-assign,assignment]
    with pytest.raises(OSError):
        jobs.eod_reconcile(r.gw, r.b, r.data)
    got = result(r)
    assert (got["code"], got["mismatches"]) == ("EOD_RECONCILE_FAILED", 0)


def test_h4_eod_orphans_unreadable_is_null_never_zero(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=EOD_AT)

    def down() -> list[BrokerOrder]:
        raise TransportError("down")

    r.b.open_orders = down  # type: ignore[method-assign]
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK
    assert result(r)["orphans"] is None


def test_h4_eod_counts_open_orders_the_journal_does_not_hold(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()  # its OTO stop rests: a leg of ours, not an orphan
    at_close(r)
    ours = r.b.open_orders()

    def strangers(cid: str) -> BrokerOrder:
        return BrokerOrder("b-x" + cid[-1], cid, "XYZ", "buy", 1, 0, "limit", Decimal(1), None, "day", "new")

    extra = [strangers("other-1"), strangers("qd-gap_hunter-20261204-0000000000000000-e9")]
    r.b.open_orders = lambda: ours + extra  # type: ignore[method-assign]
    assert jobs.eod_reconcile(r.gw, r.b, r.data) in (jobs.OK, jobs.REFUSED)
    assert result(r, "2026-12-01")["orphans"] == 2  # not ours, and ours by prefix but unknown to the journal


def test_h4_eod_result_unwritten_is_paged_and_fails_an_ok_run(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=EOD_AT)
    (r.data / "eod").write_text("not a folder")
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.FAILED
    assert "EOD_RESULT_UNWRITTEN" in r.pages
    assert runtime.page_priority("EOD_RESULT_UNWRITTEN") == 4  # evidence: a lost one never disarms


# ---- the page ledger ---------------------------------------------------------------------------------------------
class FakePager:
    def __init__(self) -> None:
        self.fired: list[tuple[str, int]] = []

    def fire(self, key: str, title: str, message: str, priority: int = 4) -> None:
        self.fired.append((key, priority))

    def resolve(self, key: str, title: str, message: str) -> None:
        pass


def _lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text().splitlines()]


def test_h4_page_ledger_line_per_page(tmp_path: Path) -> None:
    pager = FakePager()
    at = dt.datetime(2026, 12, 4, 15, 0, tzinfo=dt.UTC)
    path = tmp_path / runtime.PAGE_LEDGER
    pages = runtime.Pages(
        pager,  # type: ignore[arg-type]
        lambda c: c,
        lambda *_a, **_k: None,
        Environment.LIVE,
        ledger=path,
        proc="job",
        now=lambda: at,
    )
    pages.page("KILL_ENGAGED")
    pages.page("STOP_UNDERSIZED_T2")
    pages.resolve("KILL_ENGAGED")
    pages.lapsed("LEASE_LOST")
    got = _lines(path)
    assert [(x["event"], x["code"], x["priority"]) for x in got] == [
        ("page", "KILL_ENGAGED", 5),
        ("page", "STOP_UNDERSIZED_T2", 3),
        ("resolve", "KILL_ENGAGED", 2),
        ("lapsed", "LEASE_LOST", 2),
    ]
    # core's pager tells no caller which channel took a page: the ledger never claims one
    assert {(x["channel"], x["outcome"], x["proc"], x["ts"]) for x in got} == {(None, "queued", "job", at.isoformat())}
    assert len(pager.fired) == 2


def test_h4_page_ledger_records_a_loss_and_no_pager(tmp_path: Path) -> None:
    path = tmp_path / runtime.PAGE_LEDGER

    class Losing(FakePager):
        def fire(self, key: str, title: str, message: str, priority: int = 4) -> None:
            raise RuntimeError("an earlier page was lost")

    pages = runtime.Pages(Losing(), lambda c: c, lambda *_a, **_k: None, Environment.LIVE, ledger=path)  # type: ignore[arg-type]
    pages.page("DISARMED")
    none = runtime.Pages(None, lambda c: c, lambda *_a, **_k: None, Environment.LIVE, ledger=path)
    none.page("DISARMED")
    assert [(x["event"], x["code"], x["outcome"]) for x in _lines(path)] == [
        ("page", "DISARMED", "queued"),
        ("lost", None, "lost"),  # core does not say which page was lost: never the one that heard of it
        ("page", "DISARMED", "no_pager"),
    ]


def test_h4_page_ledger_that_cannot_be_written_never_stops_a_page(tmp_path: Path) -> None:
    pager, logged = FakePager(), []
    path = tmp_path / "missing" / runtime.PAGE_LEDGER
    pages = runtime.Pages(pager, lambda c: c, lambda e, **k: logged.append(e), Environment.LIVE, ledger=path)  # type: ignore[arg-type]
    pages.page("KILL_ENGAGED")
    assert pager.fired == [("KILL_ENGAGED", 5)] and "page_ledger_unwritten" in logged


def test_h4_page_ledger_carries_no_symbol_price_or_number(tmp_path: Path) -> None:
    path = tmp_path / runtime.PAGE_LEDGER
    pages = runtime.Pages(FakePager(), lambda c: c, lambda *_a, **_k: None, Environment.LIVE, ledger=path)  # type: ignore[arg-type]
    pages.page("PROTECT_MISSING_T1")
    (x,) = _lines(path)
    assert set(x) == {"ts", "proc", "event", "code", "priority", "channel", "outcome"}


def test_h4_eod_an_oto_leg_is_known_by_its_group_or_as_a_trades_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    assert t.group_id and t.stop_broker_id
    trades = list(r.oms.trades.values())

    def leg(oid: str, group: str | None) -> BrokerOrder:
        return BrokerOrder(
            oid, "broker-made", "ABC", "sell", 10, 0, "stop", None, Decimal(19), "gtc", "new", group_id=group
        )

    assert eod.orphans(r.outbox, trades, [leg("b-other", t.group_id)]) == 0  # by its group alone
    assert eod.orphans(r.outbox, trades, [leg(t.stop_broker_id, None)]) == 0  # as the trade's stop alone
    assert eod.orphans(r.outbox, trades, [leg("b-other", "g-unknown")]) == 1
    assert (
        eod.orphans(
            r.outbox, trades, [leg("b-done", None).__class__(**{**leg("b-done", None).__dict__, "status": "filled"})]
        )
        == 0
    )


# ---- reason_codes: every code of a refusal (QD-EXP-0004's scorer reads them all) -------------------------------
def _rejected(r: Rig, intent_id: str) -> list[dict[str, Any]]:
    return [x for x in r.gw.j.records() if x.get("event") == "rejected" and x.get("intent_id") == intent_id]


def test_h4_a_refusal_journals_and_replays_every_code(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.kill(1)  # not armed, killed, no quote: a refusal with many codes
    doc = r.intent()
    res = r.submit(doc)
    assert res.status == "refused" and len(res.codes) >= 3
    (row,) = _rejected(r, doc["intent_id"])
    assert row["reason_codes"] == res.codes and row["reason_code"] == res.codes[0]
    contracts.validate("order_event", {k: v for k, v in row.items() if k != ledger.CHAIN_KEY})
    r.restart()
    replayed = r.gw.results[doc["intent_id"]]
    assert replayed.status == "refused" and replayed.codes == res.codes  # the whole list, not the first code


def test_h4_a_legacy_refusal_row_replays_as_its_one_code(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    iid = r.intent()["intent_id"]
    row = order_event(
        "rejected",
        seq=r.gw.j.seq,
        intent_id=iid,
        engine="gap_hunter",
        account_ref=r.gw.account_ref,
        client_order_id=None,
        now=r.gw.now(),
        reason_code="KILL_1",
    )
    del row["reason_codes"]  # a row written before reason_codes existed
    r.gw.j.append(row)
    r.restart()
    replayed = r.gw.results[iid]
    assert replayed.status == "refused" and replayed.codes == ["KILL_1"]


def test_h4_order_event_keeps_reason_code_the_first_of_reason_codes(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    at = dt.datetime(2026, 12, 23, 15, tzinfo=dt.UTC)
    iid, ref = r.intent()["intent_id"], r.gw.account_ref
    kw: dict[str, Any] = {
        "seq": 1,
        "intent_id": iid,
        "engine": "gap_hunter",
        "account_ref": ref,
        "client_order_id": None,
    }
    many = [f"CODE_{n:02d}" for n in range(20)]
    doc = order_event("rejected", now=at, reason_code="IGNORED", reason_codes=["A_" + "X" * 40, *many, "CODE_00"], **kw)
    assert doc["reason_codes"][0] == "A_" + "X" * 30 and doc["reason_code"] == doc["reason_codes"][0]
    assert len(doc["reason_codes"]) == 16 and len(set(doc["reason_codes"])) == 16
    contracts.validate("order_event", doc)
    one = order_event("rejected", now=at, reason_code="BROKER_REJECTED", **kw)
    assert one["reason_codes"] == ["BROKER_REJECTED"] and one["reason_code"] == "BROKER_REJECTED"
    assert "reason_codes" not in order_event("broker_response", now=at, reason_code="TRANSPORT_UNKNOWN", **kw)


# ---- raw: the broker's order on every row a broker answer produced (the scorer reads the broker's filled_at) -----
def test_h4_a_fill_row_carries_the_brokers_filled_at(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    (row,) = [x for x in r.gw.j.records() if x.get("event") == "fill" and x["client_order_id"] == t.entry_cid]
    wire = r.b.wire(r.b.rec(t.entry_cid))
    raw = json.loads(row["raw"])
    assert raw["filled_at"] is not None and raw["filled_at"] == wire["filled_at"]  # the broker's time, not ours
    assert raw["id"] == row["broker_order_id"] and set(raw) <= BROKER_RAW_KEYS and "legs" not in raw
    contracts.validate("order_event", {k: v for k, v in row.items() if k != ledger.CHAIN_KEY})
    assert not any(raw["filled_at"] in p or raw["id"] in p for p in r.pages)  # never on a page


_IID = "qd-orb-20261223-0123456789abcdef"


@pytest.mark.parametrize(("status", "event", "at"), [("canceled", "cancel_confirmed", "canceled_at"),
                                                     ("rejected", "rejected", "failed_at"),
                                                     ("expired", "rejected", "expired_at")])  # fmt: skip
def test_h4_an_end_row_carries_the_brokers_order(tmp_path: Path, status: str, event: str, at: str) -> None:
    Journal.create(tmp_path / "j.jsonl", "desk-main", dt.datetime(2026, 12, 23, 15, tzinfo=dt.UTC))
    j = Journal(tmp_path / "j.jsonl")
    ob = Outbox(j, "desk-main", lambda: dt.datetime(2026, 12, 23, 15, 1, tzinfo=dt.UTC))
    cid = client_order_id(_IID, "entry", 0)
    from quantdesk_execution.types import AssetClass, OrderRequest

    req = OrderRequest(client_order_id=cid, symbol="ABC", side="buy", qty=3, type="limit", tif="day",
                       asset_class=AssetClass.STOCK, limit_price=Decimal("10"))  # fmt: skip
    leg = ob.sent("entry", _IID, "orb", req, must_journal=True)
    wire = {"id": "b-1", "client_order_id": cid, "symbol": "ABC", "side": "buy", "qty": "3", "filled_qty": "0",
            "type": "limit", "time_in_force": "day", "status": "new", "submitted_at": "2026-12-23T15:00:01Z"}  # fmt: skip
    ob.evidence(leg.cid, parse_order(wire))
    end = {**wire, "status": status, at: "2026-12-23T15:00:59.123Z", "legs": [{"id": "b-2"}],
           "a_field_the_broker_adds_later": "x", "replaced_by": {"id": "b-3"}}  # fmt: skip
    ob.evidence(leg.cid, parse_order(end))
    (row,) = [x for x in j.records() if x.get("event") == event]
    raw = json.loads(row["raw"])
    assert raw[at] == "2026-12-23T15:00:59.123Z" and raw["status"] == status
    assert "legs" not in raw and "a_field_the_broker_adds_later" not in raw and "replaced_by" not in raw


def test_h4_every_leg_kind_is_told_apart_by_its_client_order_id(tmp_path: Path) -> None:
    for kind in LEGS:
        assert _cid_parts(client_order_id(_IID, kind, 3)) == (_IID, kind)
    r = Rig(tmp_path)
    r.arm()
    r.fill_sells_when_sleeping("ABC")
    r.entered()
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status == "accepted"  # our own stop: -p
    r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))
    cids = {x["client_order_id"] for x in r.gw.j.records() if x.get("client_order_id")}
    assert all(CLIENT_ORDER_ID_RE.fullmatch(c) for c in cids)
    assert {_cid_parts(c)[1] for c in cids} >= {"entry", "protect", "exit"}


def test_h4_a_broker_made_stop_leg_fill_is_journaled_under_its_trade(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered()
    stop_id = t.stop_broker_id
    assert stop_id and not CLIENT_ORDER_ID_RE.fullmatch(r.b.rec(stop_id).cid)  # the OTO leg: the broker's id
    r.b.fill(stop_id, "18.9", qty=4)
    r.gw.poll()
    r.b.fill(stop_id, "18.8")
    r.gw.poll()
    rows = [
        x
        for x in r.gw.j.records()
        if x.get("broker_order_id") == stop_id and x.get("event") in ("fill", "partial_fill")
    ]
    assert [(x["event"], x["qty_filled"]) for x in rows] == [("partial_fill", 4), ("fill", 10)]
    wire = r.b.wire(r.b.rec(stop_id))
    for x in rows:
        assert x["client_order_id"] is None and x["intent_id"] == doc["intent_id"] and x["engine"] == "gap_hunter"
        contracts.validate("order_event", {k: v for k, v in x.items() if k != ledger.CHAIN_KEY})
    assert json.loads(rows[-1]["raw"])["filled_at"] == wire["filled_at"] and rows[-1]["avg_price"] is not None
    r.restart()
    r.gw.poll()
    again = [
        x
        for x in r.gw.j.records()
        if x.get("broker_order_id") == stop_id and x.get("event") in ("fill", "partial_fill")
    ]
    assert len(again) == 2  # booked once: a restart and a poll write it again never


def test_h4_our_own_stops_fill_is_journaled_once_by_its_leg(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, _ = r.entered()
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status == "accepted"
    r.gw.poll()
    t = r.trade(doc)
    assert CLIENT_ORDER_ID_RE.fullmatch(t.stop_cid) and t.stop_broker_id  # our own -p stop now rests
    r.b.fill(t.stop_broker_id, "19.4")
    r.gw.poll()
    rows = [x for x in r.gw.j.records() if x.get("broker_order_id") == t.stop_broker_id and x.get("event") == "fill"]
    assert [x["client_order_id"] for x in rows] == [t.stop_cid]  # its leg's row only, never a second one


def test_h4_only_this_trades_broker_made_stop_is_journaled_as_its_child(tmp_path: Path) -> None:
    import dataclasses

    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered()
    stop = r.b.view(r.b.rec(t.stop_broker_id))
    before = len(r.gw.j.records())
    ours = dataclasses.replace(stop, client_order_id=client_order_id(doc["intent_id"], "protect", 1), filled_qty=1,
                               filled_avg_price=Decimal("18.9"))  # fmt: skip
    r.gw.oms._book_sell(t, ours)  # our own leg: its row comes from its leg, never from here
    other = dataclasses.replace(stop, id="b-99999", group_id="g-other", filled_qty=2, filled_avg_price=Decimal("18.9"))
    r.gw.oms._book_sell(t, other)  # a broker-made order of no group of this trade
    assert len(r.gw.j.records()) == before
    r.gw.oms._book_sell(t, dataclasses.replace(stop, filled_qty=3, filled_avg_price=Decimal("18.9")))
    assert [x["event"] for x in r.gw.j.records()[before:]] == ["partial_fill"]


def test_h4_a_stop_that_fills_before_a_poll_sees_it_resting_is_protected_first(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00")
    parent = r.b.rec(t.entry_cid)
    (stop_id,) = parent.legs
    r.b.fill(stop_id, "18.9")  # the gap: the stop fills before any poll sees it resting
    r.gw.poll()
    rows = [x for x in r.gw.j.records() if x.get("broker_order_id") == stop_id]
    assert [x["event"] for x in rows] == ["protected", "fill"]
    raw = json.loads(rows[0]["raw"])
    assert raw["submitted_at"] == r.b.wire(r.b.rec(stop_id))["submitted_at"] is not None
    contracts.validate("order_event", {k: v for k, v in rows[0].items() if k != ledger.CHAIN_KEY})
    assert r.trade(doc).protected_at


# ---- a disarm reason core does not know is a fault, never the owner's ----------------------------------------
def test_h4_an_unknown_disarm_reason_is_journaled_and_read_back_as_a_fault(tmp_path: Path) -> None:
    from quantdesk_execution.gateway import fault_code

    r = Rig(tmp_path)
    r.arm()
    r.gw.disarm("NOT_A_REASON")  # type: ignore[arg-type]  # a caller's slip
    (row,) = [x for x in r.gw.j.records() if x.get("schema") == "quantdesk/control@1" and x.get("type") == "disarm"][
        -1:
    ]
    assert row["reason_code"] == "CONTRACT_MISMATCH" and "DISARMED_CONTRACT_MISMATCH" in r.pages
    assert "DISARMED_OWNER" not in r.pages and "DISARMED_LATCH" not in r.pages
    r.restart()
    assert set(r.gw._journal_disarms) == {"CONTRACT_MISMATCH"}  # a fault, never DISARMED_OWNER nor LATCH
    r.gw.poll()
    assert not r.gw.armed()
    assert fault_code("SOMETHING_NEWER") == "CONTRACT_MISMATCH" and fault_code(DisarmReason.LATCH) == "LATCH"


def test_h4_a_journaled_disarm_reason_core_does_not_know_replays_as_a_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    recs = r.gw.j.records()
    odd = [{**x, "reason_code": "FROM_A_NEWER_CORE"} if x.get("reason_code") == "CLOCK_SKEW" else x for x in recs]
    monkeypatch.setattr(r.gw.j, "records", lambda: odd)  # a row the contract of this build would not write
    r.gw._replay()
    assert set(r.gw._journal_disarms) == {"CONTRACT_MISMATCH"}
