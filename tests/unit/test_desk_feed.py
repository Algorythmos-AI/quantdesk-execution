"""The snapshot's desk-feed fields (core 0.2.0): marks, entries-off and disarm codes, gross, broker position count and
deliveries by id. Every snapshot here is validated against core's contract, and no delivery carries its symbol."""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from quantdesk_core import contracts
from quantdesk_core.clock import ET
from quantdesk_core.safety import DisarmReason

from doubles.rig import OCC, Rig
from quantdesk_execution import jobs
from quantdesk_execution.reconcile import deliveries
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.types import AssetClass


def _snap(r: Rig) -> dict[str, Any]:
    doc = r.gw.snapshot_doc()
    contracts.validate("snapshot", doc)
    return doc


def _engine(doc: dict[str, Any], engine: str) -> dict[str, Any]:
    return next(e for e in doc["engines"] if e["engine"] == engine)


def test_snapshot_carries_gross_and_the_broker_position_count_from_the_fresh_read(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, _t = r.entered()
    r.b.pos["XYZ"] = [5, Decimal(10), AssetClass.STOCK]  # a position no engine holds still counts at the broker
    r.gw.poll()
    doc = _snap(r)
    want = sum(abs(p.qty) * p.avg_entry_price for p in r.gw.positions.values())
    assert doc["gross_usd"] == float(want) and doc["gross_usd"] > 0
    assert doc["broker_position_count"] == len([p for p in r.gw.positions.values() if p.qty]) == 2


def test_a_position_no_quote_was_used_for_has_no_mark(tmp_path: Path) -> None:
    r = Rig(tmp_path)  # a stock under a plain stop: the gateway reads no quote while it is protected
    r.arm()
    _, t = r.entered()
    r.gw.poll()
    pos = _engine(_snap(r), "gap_hunter")["positions"][0]
    assert t.trade_id not in r.oms.marks
    assert pos["mark_price"] is None and pos["mark_at"] is None  # no mark, never a guess


def test_a_position_is_marked_by_the_last_quote_the_gateway_used(tmp_path: Path) -> None:
    r = Rig(tmp_path, limits=Limits(stock_stop_limit=True))
    r.arm()
    _, _t = r.entered(stop_limit=18.8)
    stamp = r.clock()
    r.quotes.set("ABC", "19.40", "19.60", ts=stamp)
    r.gw.poll()  # the stop-limit watch reads a quote for the position
    pos = _engine(_snap(r), "gap_hunter")["positions"][0]
    assert pos["mark_price"] == 19.5
    assert dt.datetime.fromisoformat(pos["mark_at"]) == stamp


def test_a_zero_mid_is_a_mark_of_zero_not_a_refused_snapshot(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.oms.marks[t.trade_id] = (Decimal(0), r.clock())
    assert _engine(_snap(r), "gap_hunter")["positions"][0]["mark_price"] == 0.0


def test_entries_off_and_disarm_codes_reach_the_snapshot(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    e = _engine(_snap(r), "options_clone")
    assert e["entries_off_codes"] == [] and e["disarmed_codes"] == []
    r.market.entitled = False
    for _ in range(4):  # three failed reads spanning 90 s turn entries off (E8)
        r.clock.sleep(31)
        r.beat()
        r.gw.poll()
    r.gw.disarm(DisarmReason.RECONCILE_MISMATCH)
    e = _engine(_snap(r), "options_clone")
    assert "ENTITLEMENT_LOST" in e["entries_off_codes"]
    assert "RECONCILE_MISMATCH" in e["disarmed_codes"]


def test_codes_that_do_not_fit_the_contract_are_rewritten_never_dropped(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.entries_off.add("lost page: x")
    assert "LOST_PAGE__X" in _engine(_snap(r), "gap_hunter")["entries_off_codes"]


def test_a_delivery_is_published_by_id_with_its_kind_and_never_its_symbol(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 16, 45, tzinfo=ET))
    r.b.nta = [{"type": "OPEXC", "symbol": OCC, "qty": "-1"}, {"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    r.gw.poll()
    doc = _snap(r)
    (d,) = doc["deliveries"]
    assert d == {
        "id": d["id"],
        "symbol_ref_only": False,
        "qty": 100,
        "kind": "exercise",
        "date": "2026-12-04",
        "closed": False,
    }
    assert d["id"].startswith("dlv-20261204-")
    assert "ABC" not in json.dumps(doc["deliveries"]) and OCC not in json.dumps(doc["deliveries"])


def test_a_flat_delivery_is_closed_kept_and_no_longer_a_known_position(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 4, 16, 45, tzinfo=ET))
    r.b.nta = [{"type": "OPASN", "symbol": OCC, "qty": "1"}, {"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]
    jobs.eod_reconcile(r.gw, r.b, r.data)
    (did,) = deliveries.load(r.data)
    del r.b.pos["ABC"]
    r.gw.poll()
    (d,) = _snap(r)["deliveries"]
    assert (d["id"], d["kind"], d["closed"]) == (did, "assignment", True)
    assert deliveries.by_symbol(deliveries.load(r.data)) == {}
    # the same day's activities read again (the 07:00 read) add nothing, and a new id never reuses a closed one
    assert deliveries.record(r.data, dt.date(2026, 12, 4), {"ABC": 100}) == []
    (new,) = deliveries.record(r.data, dt.date(2026, 12, 4), {"XYZ": 50})
    assert new != did


def test_a_close_request_for_a_closed_delivery_closes_nothing(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 7, 10, 0, tzinfo=ET))
    (r.data / "deliveries.json").write_text(
        json.dumps({"dlv-20261204-0001": {"symbol": "ABC", "qty": 100, "date": "2026-12-04", "closed": True}})
    )
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]  # held again, but not as that delivery
    r.arm()
    r.close_requests = [{"seq": 7, "hash": "h", "engine": "execution", "symbol_ref": "dlv-20261204-0001", "qty": 100}]
    r.gw.poll()
    assert not [o for o in r.b.orders.values() if o.side == "sell"]


def test_closed_deliveries_are_dropped_after_the_keep_window(tmp_path: Path) -> None:
    known: dict[str, dict[str, Any]] = {
        "dlv-20261001-0001": {"symbol": "A", "qty": 1, "date": "2026-10-01", "closed": True},
        "dlv-20261001-0002": {"symbol": "B", "qty": 1, "date": "2026-10-01", "closed": False},
        "dlv-20261201-0001": {"symbol": "C", "qty": 1, "date": "2026-12-01", "closed": True},
    }
    assert deliveries.prune(known, dt.date(2026, 12, 4))
    assert sorted(known) == ["dlv-20261001-0002", "dlv-20261201-0001"]  # an open one is never dropped


def test_kind_is_null_when_the_activities_do_not_say_which() -> None:
    both = [{"type": "OPEXC", "symbol": OCC, "qty": "-1"}, {"type": "OPASN", "symbol": OCC, "qty": "1"}]
    assert deliveries.kinds(both) == {OCC[: len(OCC) - 15]: None}
    assert deliveries.kinds([{"type": "OPTRD", "symbol": "ABC", "qty": "100"}]) == {}
    legacy = {"dlv-20261130-0001": {"symbol": "ABC", "qty": -100, "date": "2026-11-30"}}
    (p,) = deliveries.public(legacy)  # a record written before kinds were kept
    assert p["kind"] is None and p["closed"] is False
    contracts.validate("snapshot", {**_minimal(), "deliveries": [p]})


def _minimal() -> dict[str, Any]:
    return {
        "schema": "quantdesk/snapshot@2",
        "env": "live",
        "as_of": "2026-12-04T15:00:00+00:00",
        "account_ref": "live-main",
        "armed": False,
        "arm_expires_at": None,
        "kill_state": 0,
        "engines": [],
    }
