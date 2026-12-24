"""T3x: the engine-state answer carries the broker's mark for each position.

An engine prices its position from a quote. When that quote read fails it has no second price: the answer to
`GET /v1/state/{engine}` lists each position without one. The gateway does hold one. Every poll reads the broker's
positions, and each carries the broker's own mark (`Position.current_price`).

Wanted: each position of the answer carries `broker_mark`, the broker's mark for that position as the latest broker
read gave it (a float, never negative; null when the broker gave none, or when that read did not show the position),
and `broker_mark_at`, the time of the broker read the price came from (UTC ISO-8601; null with a null price). It is
not the time of the answer: an engine must be able to tell how old its second price is.

The names are not `mark_price` and `mark_at`: the published snapshot already uses those for another price, the middle
of the last quote the gateway itself used (`Gateway._mark`), which is missing exactly when quotes are. That one stays
as it is.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import contracts
from quantdesk_core.clock import to_utc_iso

from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade

OPTIONS, STOCKS = "options_clone", "gap_hunter"
KEYS = ("broker_mark", "broker_mark_at")


def _held(tmp_path: Path) -> tuple[Rig, Trade, Trade]:
    """Armed, with an option position of one engine and a stock position of the other, each with its stop seen
    resting. The broker names the option by its contract and the stock by its symbol."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=OPTIONS, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    option = r.trade(doc)
    r.b.fill(option.entry_cid, "2.00")
    r.gw.poll()
    _, stock = r.entered(engine=STOCKS, symbol="DEF")
    r.gw.poll()
    assert r.pages == [] and r.gw.armed() and r.gw.reconcile_clean
    return r, option, stock


def _position(r: Rig, engine: str) -> dict[str, Any]:
    (pos,) = r.gw.engine_state(engine)["positions"]
    return dict(pos)


def _mark(pos: dict[str, Any]) -> tuple[Any, Any]:
    missing = [k for k in KEYS if k not in pos]
    assert not missing, f"the position in the engine-state answer carries no {' and no '.join(missing)}: {sorted(pos)}"
    return pos["broker_mark"], pos["broker_mark_at"]


def _later(r: Rig, seconds: float) -> None:
    r.clock.t += dt.timedelta(seconds=seconds)


# ---- (a) a position carries the broker's mark and the time of the read it came from -------------------------------
def test_t3x_each_position_of_the_engine_state_carries_the_brokers_mark_and_the_time_of_its_read(
    tmp_path: Path,
) -> None:
    r, option, stock = _held(tmp_path)
    r.b.marks[OCC], r.b.marks["DEF"] = Decimal("2.35"), Decimal("20.40")
    _later(r, 5)
    read_at = r.clock()
    r.gw.poll()
    assert r.gw.positions[OCC].current_price == Decimal("2.35")  # what the broker read of this poll gave
    assert r.gw.positions["DEF"].current_price == Decimal("20.40")
    _later(r, 3)  # the engine asks three seconds after that read
    for engine, t, want in ((OPTIONS, option, 2.35), (STOCKS, stock, 20.40)):
        st = r.gw.engine_state(engine)
        (pos,) = st["positions"]
        price, at = _mark(pos)
        assert pos["intent_id"] == t.trade_id
        assert isinstance(price, float) and price == want == float(r.gw.positions[t.symbol].current_price or 0)
        assert price >= 0
        assert at == to_utc_iso(read_at), "broker_mark_at is the time of the broker read the price came from"
        assert dt.datetime.fromisoformat(at).utcoffset() == dt.timedelta(0)
        assert st["as_of"] == to_utc_iso(read_at + dt.timedelta(seconds=3)) != at  # never the time of the answer


def test_t3x_after_a_read_that_failed_the_mark_is_still_the_last_read_one_with_that_reads_time(tmp_path: Path) -> None:
    """A poll whose broker read fails leaves the view as the last good read gave it. The mark is then that read's
    price under that read's time, so its age shows; it is never stamped with the time of the failed poll."""
    r, _, _ = _held(tmp_path)
    r.b.marks[OCC] = Decimal("2.35")
    _later(r, 5)
    read_at = r.clock()
    r.gw.poll()
    r.b.marks[OCC] = Decimal("9.99")  # the broker has moved on, but the next read does not come back
    _later(r, 2)
    r.b.fail_reads = 1
    r.gw.poll()
    _later(r, 1)
    assert _mark(_position(r, OPTIONS)) == (2.35, to_utc_iso(read_at))


# ---- (b) no mark: both keys are there, and null ------------------------------------------------------------------
def test_t3x_a_position_the_broker_gave_no_mark_for_carries_both_keys_as_null(tmp_path: Path) -> None:
    r, _, _ = _held(tmp_path)
    r.b.marks[OCC] = None  # type: ignore[assignment]  # the broker's row has no current price
    r.gw.poll()
    assert r.gw.positions[OCC].current_price is None
    assert _mark(_position(r, OPTIONS)) == (None, None)


def test_t3x_a_position_the_latest_broker_read_did_not_show_carries_both_keys_as_null(tmp_path: Path) -> None:
    """The trade holds its lot by its own fills, and the positions read lags: the position is still listed, with no
    mark, and never with a price from an older read under a newer time."""
    r, _, _ = _held(tmp_path)
    r.b.marks[OCC] = Decimal("2.35")
    r.gw.poll()
    r.b.pos[OCC][0] = 0  # the next positions read does not show it
    _later(r, 2)
    r.gw.poll()
    assert OCC not in r.gw.positions
    pos = _position(r, OPTIONS)
    assert (pos["occ"], pos["qty"]) == (OCC, 1)
    assert _mark(pos) == (None, None)


def test_t3x_a_mark_is_never_negative_and_its_time_is_null_only_with_a_null_price(tmp_path: Path) -> None:
    r, _, _ = _held(tmp_path)
    r.b.marks[OCC] = Decimal("-0.01")  # a price no engine may be handed as it is
    r.gw.poll()
    price, at = _mark(_position(r, OPTIONS))
    assert price is None or (isinstance(price, float) and price >= 0)
    assert (price is None) == (at is None)


# ---- (c) guard: everything the answer carries today is still there, unchanged -------------------------------------
def test_t3x_everything_the_engine_state_carries_today_is_still_there_with_the_same_value(tmp_path: Path) -> None:
    """Guard (true today, to be kept): the released engine reads this answer. A change may add keys; it may not drop
    or change one. The whole answer is spelled out for an option position with its stop resting."""
    r, t, _ = _held(tmp_path)
    r.b.marks[OCC] = Decimal("2.35")
    r.gw.poll()
    st = r.gw.engine_state(OPTIONS)
    budget = float(next(b["usd"] for b in r.arm_doc()["budgets"] if b["engine"] == OPTIONS))  # as the rig armed it
    used = 2.0 * 1 * 100  # the entry's price, its one contract and the contract multiplier
    position = {
        "intent_id": t.trade_id,
        "asset_class": "option",
        "symbol": "ABC",
        "occ": OCC,
        "qty": 1,
        "avg_price": 2.0,
        "stop_price": 1.5,
        "protected_at_broker": True,
        "stop_order_ids": [t.stop_broker_id],
    }
    answer = {
        "schema": "quantdesk-execution/engine_state@1",
        "as_of": "2026-12-01T15:30:00+00:00",
        "engine": OPTIONS,
        "armed": True,
        "arm_expires_at": "2026-12-01T21:30:00+00:00",
        "disarmed_codes": [],
        "entries_off_codes": [],
        "broker_rejected_entries": {},
        "kill_state": 0,
        "kill_unreadable": False,
        "budget_usd": budget,
        "used_usd": used,
        "left_usd": budget - used,
        "working_orders": [
            {
                "client_order_id": t.stop_cid,
                "broker_order_id": t.stop_broker_id,
                "kind": "protect",
                "side": "sell",
                "type": "stop",
                "qty": 1,
                "filled_qty": 0,
                "limit_price": None,
                "stop_price": 1.5,
                "broker_status": "new",
            }
        ],
        "last_fills": [{"client_order_id": t.entry_cid, "kind": "entry", "filled_qty": 1, "avg_price": 2.0}],
        "ledger_ok": True,
        "reconcile": {"clean": True, "codes": [], "as_of": "2026-12-01T15:30:00+00:00"},
    }
    assert {k: st[k] for k in answer} == answer
    (pos,) = st["positions"]
    assert {k: pos[k] for k in position} == position


def test_t3x_the_published_snapshot_keeps_its_own_mark_the_quotes(tmp_path: Path) -> None:
    """Guard (true today, to be kept): the snapshot's `mark_price` is the middle of the last quote the gateway used
    for the trade, as its schema says, whatever the broker's mark is. The snapshot still passes its schema."""
    r, t, _ = _held(tmp_path)
    r.b.marks[OCC] = Decimal("2.35")
    r.gw.poll()
    assert r.oms._quote(t) is not None  # the gateway uses a quote for the trade (bid 1.95, ask 2.05)
    doc = r.gw.snapshot_doc()
    assert not contracts.errors("snapshot", doc)
    (engine,) = [e for e in doc["engines"] if e["engine"] == OPTIONS]
    (pos,) = engine["positions"]
    assert pos["mark_price"] == 2.0 == r.gw._mark(t.trade_id)["mark_price"]
    assert pos["mark_at"] == r.gw._mark(t.trade_id)["mark_at"] is not None


@pytest.mark.parametrize("engine", [OPTIONS, STOCKS])
def test_t3x_an_engine_is_given_only_its_own_positions(tmp_path: Path, engine: str) -> None:
    """Guard (true today, to be kept): the mark comes from the broker's positions, which hold every engine's lots.
    An engine's answer still lists its own trade only."""
    r, option, stock = _held(tmp_path)
    mine = option if engine == OPTIONS else stock
    assert [p["intent_id"] for p in r.gw.engine_state(engine)["positions"]] == [mine.trade_id]
