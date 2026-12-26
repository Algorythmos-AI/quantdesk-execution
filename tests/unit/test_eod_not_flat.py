"""EODF: a session that does not end flat is not OK at the end-of-day reconcile.

The 16:45 run compared the journal's fills with the broker's and nothing else, so a night that ended still holding a
contract, or with one of the gateway's own trades still active, was written `OK` whenever the fills agreed. `OK` is
read as "the night closed clean": the next arming is allowed and the night is scored clean.

Here, with the fills agreeing every time:

- a position the broker still holds, or a trade of the gateway's still active, is `EOD_NOT_FLAT`: paged once, the
  next arming refused by the block a fill mismatch writes, and the exit code a mismatch returns;
- a positions read that fails is a failed run with its own code and page, never `OK`;
- a fill mismatch keeps its code, its page and its block, whatever is held;
- a flat night stays `OK`;
- the day's result for the week latch, the cash flows, the option events, the deliveries and the orphan count are
  still done in every case.

The run is made as the host makes it: a job process on the same disk as the serving gateway."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET, Calendar
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.rig import Rig
from quantdesk_execution import jobs, runtime
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import AlpacaBroker, parse_position
from quantdesk_execution.broker.base import BrokerError, BrokerRejected, DuplicateOrder, PositionRows, TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox import store
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.outbox.resolver import LATE_WATCH
from quantdesk_execution.reconcile import deliveries, eod
from quantdesk_execution.risk.latches import durable_write
from quantdesk_execution.types import AssetClass, BrokerOrder, Fill, OrderRequest, Position

SESSION = dt.datetime(2026, 12, 22, 10, 30, tzinfo=ET)  # a Tuesday, a full session
DAY = "2026-12-22"
NEXT_SESSION = dt.datetime(2026, 12, 23, 10, 0, tzinfo=ET)
CONTRACT = "ABC261231C00020000"  # an option on the rig's own symbol that outlives the session
NOT_FLAT = "EOD_NOT_FLAT"
UNREADABLE = "EOD_POSITIONS_UNREADABLE"
D = Decimal


# ---- helpers -----------------------------------------------------------------------------------------------------
def armed(tmp_path: Path) -> Rig:
    r = Rig(tmp_path, now=SESSION)
    r.arm()
    return r


def round_trip(r: Rig) -> Trade:
    """A stock trade opened and stopped out: two fills, booked on both sides, nothing held, nothing active."""
    _, t = r.entered()
    r.b.fill(t.stop_broker_id, "19.00")
    r.gw.poll()
    assert t.state == "closed" and r.b.positions() == [] and r.oms.active() == []
    return t


def option_entered(r: Rig) -> Trade:
    """One option contract bought through the gateway: held at the broker, its trade open."""
    r.quotes.set(CONTRACT, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, occ=CONTRACT, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    assert t.state == "open" and r.b.held_qty(CONTRACT) == 1
    return t


def hold_a_contract(r: Rig) -> None:
    """The broker still holds one option contract that no trade of the gateway's accounts for."""
    r.b.pos[CONTRACT] = [1, D("2.00"), AssetClass.OPTION]


def run(r: Rig) -> int:
    """16:45 New York, a job process on the same disk (`docker compose run --rm job eod-reconcile`)."""
    r.clock.t = r.clock.t.replace(hour=16, minute=45)
    r.build(job=True)
    return jobs.eod_reconcile(r.gw, r.b, r.data)


def result(r: Rig) -> dict[str, Any]:
    out: dict[str, Any] = json.loads((r.data / eod.RESULT_DIR / f"{DAY}.json").read_text())
    return out


def block(r: Rig) -> dict[str, Any] | None:
    path = r.data / eod.BLOCK_FILE
    if not path.exists():
        return None
    out: dict[str, Any] = json.loads(path.read_text())
    return out


def arm_codes_next_session(r: Rig) -> list[str]:
    """The serving gateway the next morning: what an arming would be refused for."""
    r.build()
    r.clock.t = NEXT_SESSION
    return r.gw.common_arm_codes(r.b.account(), calendar_covered=True)


def no_positions_read(r: Rig, err: Exception) -> None:
    def down() -> list[Position]:
        raise err

    r.b.positions = down  # type: ignore[method-assign]


# ---- not flat is not OK ------------------------------------------------------------------------------------------
def test_eodflat_a_contract_still_held_is_not_ok_though_the_fills_agree(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    hold_a_contract(r)
    assert run(r) == jobs.REFUSED  # the exit code a mismatch returns
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == (NOT_FLAT, 2, 0)
    assert r.pages.count(NOT_FLAT) == 1 and "RECONCILE_MISMATCH" not in r.pages
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}
    assert "RECONCILE_BLOCK" in arm_codes_next_session(r)


def test_eodflat_a_trade_still_active_is_not_ok_though_the_broker_is_flat(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    _, t = r.entered(fill=False, reason="SECOND")  # its entry never filled and was never brought to an end
    assert t.state == "entering" and r.b.positions() == []
    assert run(r) == jobs.REFUSED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == (NOT_FLAT, 2, 0)
    assert r.pages.count(NOT_FLAT) == 1 and "RECONCILE_MISMATCH" not in r.pages
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}
    assert "RECONCILE_BLOCK" in arm_codes_next_session(r)


def test_eodflat_a_contract_held_and_its_trade_active_is_not_ok_and_paged_once(tmp_path: Path) -> None:
    r = armed(tmp_path)
    option_entered(r)
    assert run(r) == jobs.REFUSED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == (NOT_FLAT, 1, 0)
    assert r.pages.count(NOT_FLAT) == 1  # one page for the night, not one for each reason
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}
    assert "RECONCILE_BLOCK" in arm_codes_next_session(r)


def test_eodflat_the_page_is_urgent_like_a_mismatch_s(tmp_path: Path) -> None:
    assert runtime.page_priority(NOT_FLAT) == runtime.page_priority("RECONCILE_MISMATCH") == 5
    assert runtime.page_priority(UNREADABLE) == runtime.page_priority("EOD_RECONCILE_BROKER_UNREADABLE") == 5
    r = armed(tmp_path)
    hold_a_contract(r)
    run(r)
    assert NOT_FLAT in r.pages


# ---- the two faulted nights that found it ------------------------------------------------------------------------
class ProcessDied(BaseException):
    """The process ends here: nothing in the gateway may catch it."""


def exit_intent(r: Rig) -> dict[str, Any]:
    return r.intent(
        "exit", engine="options_clone", option=True, occ=CONTRACT, qty=1, limit=1.9, stop=None, reason="OUT"
    )


def test_eodflat_holding_a_sell_the_broker_took_before_a_restart_and_never_filled(tmp_path: Path) -> None:
    """HOLDING. The process ended just after the broker took the exit's sell; a new one took over; the sell never
    filled. At 16:45 the broker still holds the contract and the fills agree: it was written OK."""
    r = armed(tmp_path)
    t = option_entered(r)
    place = r.b.place

    def dies(req: OrderRequest) -> BrokerOrder:
        o = place(req)
        if req.side == "sell" and req.type == "limit":
            r.b.place = place  # type: ignore[method-assign]
            raise ProcessDied
        return o

    r.b.place = dies  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        r.submit(exit_intent(r))
    assert [x.type for x in r.b.working(CONTRACT)] == ["limit"]  # the broker took it
    r.holder = "execution.serve.2"
    r.restart()
    for _ in range(3):
        r.clock.sleep(5)
        r.beat()
        r.gw.poll()
    assert r.b.held_qty(CONTRACT) == 1 and r.oms.trades[t.trade_id].active
    assert run(r) == jobs.REFUSED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == (NOT_FLAT, 1, 0)  # the fills agree
    assert r.pages.count(NOT_FLAT) == 1 and block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}


def test_eodflat_unbooked_a_sell_that_filled_and_was_never_booked_to_its_trade(tmp_path: Path) -> None:
    """UNBOOKED. The process ended just after the broker took the exit's sell, and the sell filled. The new process
    found the order by lookup, so the fill is in the journal (the outbox's leg) and the fills agree; but the trade's
    file never named that leg, so the fill was never booked to the trade. At 16:45 the broker is flat and the trade
    is still active: it was written OK. The end state is put together here as that night left it."""
    r = armed(tmp_path)
    t = option_entered(r)
    r.fill_sells_when_sleeping(CONTRACT)
    assert r.submit(exit_intent(r)).status == "accepted"
    assert t.state == "closed" and r.b.positions() == []
    (sell_id,) = t.sells
    t.sells, t.exit_cids, t.state = {}, [], "exiting"  # what the trade's file held when the first process ended
    r.oms.store.save(t)
    assert run(r) == jobs.REFUSED
    journal = eod.journal_fills(r.outbox, list(r.oms.trades.values()), dt.date(2026, 12, 22))
    assert journal[sell_id] == 1  # in the journal by its leg, which is why the fills agree
    assert r.b.positions() == [] and [x.held for x in r.oms.active()] == [1]  # flat at the broker, held in the books
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == (NOT_FLAT, 2, 0)
    assert r.pages.count(NOT_FLAT) == 1 and block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}


# ---- whose trade, of which day, and what is held ----------------------------------------------------------------
@pytest.mark.parametrize("state", ["entering", "open", "exiting"])
def test_eodflat_a_trade_of_an_earlier_day_still_active_is_not_flat(tmp_path: Path, state: str) -> None:
    r = armed(tmp_path)
    round_trip(r)
    _, t = r.entered(fill=False, reason="SECOND")
    r.oms.store.save(dataclasses.replace(t, date="2026-12-21", state=state))
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize("engine", ["execution", "gap_hunter", "options_clone"])
def test_eodflat_a_trade_still_active_counts_whichever_engine_it_is_of(tmp_path: Path, engine: str) -> None:
    """`execution` is the gateway itself: the close of a delivery that the owner asked for."""
    r = armed(tmp_path)
    t = round_trip(r)
    r.oms.store.save(dataclasses.replace(t, engine=engine, state="exiting"))
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize(("qty", "asset"), [(100, AssetClass.STOCK), (-100, AssetClass.STOCK), (-1, AssetClass.OPTION)])
def test_eodflat_whatever_the_broker_holds_is_not_flat(tmp_path: Path, qty: int, asset: AssetClass) -> None:
    r = armed(tmp_path)
    round_trip(r)
    r.b.pos["XYZ"] = [qty, D(5), asset]
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1 and block(r) is not None


# ---- the flat night ----------------------------------------------------------------------------------------------
def test_eodflat_a_flat_night_stays_ok_and_blocks_nothing(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    assert run(r) == jobs.OK
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == ("OK", 2, 0)
    assert NOT_FLAT not in r.pages and UNREADABLE not in r.pages and block(r) is None
    assert "RECONCILE_BLOCK" not in arm_codes_next_session(r)
    r.arm()
    assert r.gw.armed()


# ---- a positions read that fails ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "err",
    [
        TransportError("down"),
        BrokerError("refused"),
        ValueError("a row that does not parse"),
        RuntimeError("anything else"),
    ],
)
def test_eodflat_a_positions_read_that_fails_is_a_failed_run_never_ok(tmp_path: Path, err: Exception) -> None:
    r = armed(tmp_path)
    round_trip(r)
    no_positions_read(r, err)
    assert run(r) == jobs.FAILED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == (UNREADABLE, 2, 0)
    assert r.pages.count(UNREADABLE) == 1 and NOT_FLAT not in r.pages
    assert block(r) is None  # as when the fills cannot be read: the run fails and pages, and blocks nothing


def test_eodflat_a_trade_still_active_is_not_flat_whether_or_not_the_positions_read(tmp_path: Path) -> None:
    r = armed(tmp_path)
    r.entered()  # held, and its trade open
    no_positions_read(r, TransportError("down"))
    assert run(r) == jobs.REFUSED  # what is known decides: a trade is active
    assert result(r)["code"] == NOT_FLAT
    assert r.pages.count(NOT_FLAT) == 1 and r.pages.count(UNREADABLE) == 1  # both are true, and both are told
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}


# ---- the broker's own rows, through the real adapter -------------------------------------------------------------
ROW = {"symbol": CONTRACT, "qty": "1", "qty_available": "1", "avg_entry_price": "2", "asset_class": "us_option"}


def positions_answer(r: Rig, body: Any) -> None:
    """The positions as the real adapter reads them from this answer; everything else is the double's."""
    key = SecretStr("k" * 20)
    wire = httpx.MockTransport(lambda _req: httpx.Response(200, json=body))
    r.b.positions = verified_adapter(key, key, Environment.LIVE, transport=wire).positions  # type: ignore[method-assign]


def test_eodflat_a_row_of_quantity_zero_is_not_a_holding(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    positions_answer(r, [{**ROW, "qty": "0"}, {**ROW, "symbol": "ABC", "qty": "0.000"}])
    assert run(r) == jobs.OK
    assert result(r)["code"] == "OK" and NOT_FLAT not in r.pages and block(r) is None


@pytest.mark.parametrize(
    "row",
    [
        {**ROW, "symbol": "ABC", "qty": "0.5", "asset_class": "us_equity"},
        {**ROW, "symbol": "ABC", "qty": "0.5", "side": "short", "asset_class": "us_equity"},
        {**ROW, "qty": "-1"},
        {**ROW, "symbol": "", "qty": "1"},
    ],
    ids=["a-fraction", "a-short-fraction", "a-short", "no-symbol"],
)
def test_eodflat_any_other_quantity_is_a_holding(tmp_path: Path, row: dict[str, str]) -> None:
    """A fraction of a share is held, though the whole number the gateway trades in is zero."""
    r = armed(tmp_path)
    round_trip(r)
    positions_answer(r, [row])
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1 and block(r) is not None


MALFORMED: list[tuple[str, Any]] = [
    ("null", None),
    ("text", "XYZ"),
    ("list", [ROW]),
    ("empty", {}),
    ("no-quantity", {k: v for k, v in ROW.items() if k != "qty"}),
    ("quantity-null", {**ROW, "qty": None}),
    ("quantity-text", {**ROW, "qty": "abc"}),
    ("quantity-nan", {**ROW, "qty": "NaN"}),
]


@pytest.mark.parametrize("row", [x for _, x in MALFORMED], ids=[n for n, _ in MALFORMED])
def test_eodflat_a_malformed_positions_row_is_unreadable_never_flat(tmp_path: Path, row: Any) -> None:
    r = armed(tmp_path)
    round_trip(r)
    positions_answer(r, [row])
    assert run(r) == jobs.FAILED
    assert result(r)["code"] == UNREADABLE and r.pages.count(UNREADABLE) == 1
    assert NOT_FLAT not in r.pages and block(r) is None


@pytest.mark.parametrize("body", [[ROW, None], [None, ROW], [{**ROW, "qty": "abc"}, ROW]])
def test_eodflat_a_row_that_reads_beside_one_that_does_not_is_still_held(tmp_path: Path, body: Any) -> None:
    r = armed(tmp_path)
    round_trip(r)
    positions_answer(r, body)
    assert run(r) == jobs.REFUSED  # what is known decides: this contract is held
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}


def test_eodflat_a_malformed_row_is_said_and_the_rows_themselves_read_as_before(tmp_path: Path) -> None:
    """The serving gateway makes the same read: what it is given for these rows does not change."""
    r = armed(tmp_path)
    positions_answer(r, [None, ROW, {**ROW, "qty": "abc"}])
    rows = r.b.positions()
    assert rows == [parse_position(ROW), parse_position({**ROW, "qty": "abc"})]
    assert getattr(rows, "malformed", None) == 2
    positions_answer(r, [ROW])
    assert getattr(r.b.positions(), "malformed", None) == 0


# ---- a fills row that says no whole quantity ---------------------------------------------------------------------
BROKER_UNREADABLE = "EOD_RECONCILE_BROKER_UNREADABLE"
FILL = {
    "id": "a1",
    "order_id": "b-77777",
    "symbol": "ABC",
    "side": "buy",
    "qty": "5",
    "price": "20",
    "transaction_time": "2026-12-22T15:40:00Z",
}


def fills_answer(r: Rig, body: Any) -> None:
    """The fills as the real adapter reads them from this answer; everything else is the double's."""
    key = SecretStr("k" * 20)
    wire = httpx.MockTransport(lambda _req: httpx.Response(200, json=body))
    r.b.fills = verified_adapter(key, key, Environment.LIVE, transport=wire).fills  # type: ignore[method-assign]


BAD_FILLS: list[tuple[str, Any]] = [
    ("missing", {k: v for k, v in FILL.items() if k != "qty"}),
    ("null", {**FILL, "qty": None}),
    ("text", {**FILL, "qty": "abc"}),
    ("nan", {**FILL, "qty": "NaN"}),
    ("not-whole", {**FILL, "qty": "0.4"}),
    ("more-than-one-not-whole", {**FILL, "qty": "5.5"}),
    ("zero", {**FILL, "qty": "0"}),
    ("negative", {**FILL, "qty": "-5"}),
    ("true", {**FILL, "qty": True}),
    ("no-object", None),
    ("only-text", "x"),
]


@pytest.mark.parametrize("row", [x for _, x in BAD_FILLS], ids=[n for n, _ in BAD_FILLS])
def test_eodflat_a_fills_row_without_a_whole_quantity_is_unreadable_never_dropped(tmp_path: Path, row: Any) -> None:
    r = armed(tmp_path)
    fills_answer(r, [row])
    assert run(r) == jobs.FAILED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == (BROKER_UNREADABLE, None, None)
    assert r.pages.count(BROKER_UNREADABLE) == 1 and block(r) is None


def test_eodflat_our_own_fills_are_never_cut_to_a_whole_number(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    rows = [{**FILL, "id": f.activity_id, "order_id": f.order_id, "qty": f"{f.qty}.9"} for f in r.b.fill_log]
    fills_answer(r, rows)
    assert run(r) == jobs.FAILED and result(r)["code"] == BROKER_UNREADABLE


def test_eodflat_a_bad_fills_row_never_hides_a_night_not_flat(tmp_path: Path) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    fills_answer(r, [{**FILL, "qty": "abc"}])
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None
    assert r.pages[-2:] == [NOT_FLAT, BROKER_UNREADABLE]


def test_eodflat_a_bad_fills_row_is_counted_and_the_rows_themselves_read_as_before(tmp_path: Path) -> None:
    """`fills()` gives any other reader what it always gave: this only lets the end-of-day run see such a row."""
    r = armed(tmp_path)
    fills_answer(r, [FILL, {**FILL, "qty": "abc"}, {**FILL, "qty": "5.5"}, {**FILL, "qty": "7.0"}])
    rows = r.b.fills(dt.date(2026, 12, 22))
    assert isinstance(rows, list) and [f.qty for f in rows] == [5, 0, 5, 7]
    assert all((f.order_id, f.symbol, f.side, f.price) == ("b-77777", "ABC", "buy", D(20)) for f in rows)
    assert getattr(rows, "malformed", None) == 2
    fills_answer(r, [FILL])
    assert getattr(r.b.fills(dt.date(2026, 12, 22)), "malformed", None) == 0


# ---- never judged by what memory held ----------------------------------------------------------------------------
def flat_in_memory(tmp_path: Path) -> tuple[Rig, Any]:
    """The serving gateway's last good view is flat, and since then a contract is in fact held at the broker."""
    r = armed(tmp_path)
    round_trip(r)
    r.gw.poll()
    assert r.gw.positions == {} and r.gw.open_orders == []
    hold_a_contract(r)
    r.clock.t = r.clock.t.replace(hour=16, minute=45)
    return r, r.gw


def _nothing_reads(r: Rig) -> None:
    r.b.fail_reads = 10**6


def _positions_and_orders_do_not_read(r: Rig) -> None:
    def down() -> list[Any]:
        raise TransportError("down")

    r.b.positions = r.b.open_orders = down  # type: ignore[method-assign]


@pytest.mark.parametrize(
    ("fault", "code"),
    [(_nothing_reads, "EOD_RECONCILE_BROKER_UNREADABLE"), (_positions_and_orders_do_not_read, UNREADABLE)],
    ids=["nothing", "positions"],
)
def test_eodflat_a_flat_view_held_in_memory_is_never_a_flat_night(tmp_path: Path, fault: Any, code: str) -> None:
    """When the broker cannot be read the gateway keeps its last positions and orders and goes on answering from
    them, stamped now. The end-of-day run is made here by that very gateway: it must not judge by them."""
    r, serve = flat_in_memory(tmp_path)
    fault(r)
    r.beat()
    serve.poll()
    assert serve.positions == {} and serve.open_orders == []  # memory still says flat
    assert jobs.eod_reconcile(serve, r.b, r.data) == jobs.FAILED
    got = result(r)
    assert got["code"] == code and r.pages.count(code) == 1
    assert runtime.page_priority(code) == runtime.page_priority("RECONCILE_MISMATCH")
    assert NOT_FLAT not in r.pages and block(r) is None


def held_in_memory(tmp_path: Path) -> tuple[Rig, Any]:
    """The other way round: the serving gateway's last good view holds a contract that no trade of its own covers."""
    r = armed(tmp_path)
    round_trip(r)
    hold_a_contract(r)
    r.gw.poll()
    assert list(r.gw.positions) == [CONTRACT] and r.oms.active() == []
    r.clock.t = r.clock.t.replace(hour=16, minute=45)
    return r, r.gw


def test_eodflat_a_contract_held_in_memory_never_stands_in_for_a_read_that_failed(tmp_path: Path) -> None:
    """The owner is told what is true: the positions were not read. Not that a contract is held, on an old view."""
    r, serve = held_in_memory(tmp_path)
    no_positions_read(r, DOWN)
    assert jobs.eod_reconcile(serve, r.b, r.data) == jobs.FAILED
    assert result(r)["code"] == UNREADABLE and r.pages.count(UNREADABLE) == 1
    assert NOT_FLAT not in r.pages and block(r) is None


def test_eodflat_a_contract_held_in_memory_and_gone_at_the_broker_is_a_flat_night(tmp_path: Path) -> None:
    r, serve = held_in_memory(tmp_path)
    r.b.pos.clear()
    assert jobs.eod_reconcile(serve, r.b, r.data) == jobs.OK and block(r) is None


def test_eodflat_the_run_reads_the_broker_itself_and_judges_that_read(tmp_path: Path) -> None:
    r, serve = flat_in_memory(tmp_path)  # no poll since the contract: memory says flat, the broker does not
    before = dict(r.b.calls)
    assert jobs.eod_reconcile(serve, r.b, r.data) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1
    assert serve.positions == {}  # never refreshed, and never asked
    assert {k: r.b.calls[k] - before.get(k, 0) for k in ("positions", "open_orders")} == {
        "positions": 1,
        "open_orders": 1,
    }


# ---- a fill mismatch keeps precedence ----------------------------------------------------------------------------
def test_eodflat_a_fill_mismatch_with_a_position_held_is_still_a_mismatch(tmp_path: Path) -> None:
    r = armed(tmp_path)
    r.entered()  # held, and its trade open
    r.b.fill_log.append(r.b.fill_log[-1].__class__("b-99999", "ABC", "buy", 1, D(20), r.clock(), "x"))
    assert run(r) == jobs.REFUSED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"]) == ("RECONCILE_MISMATCH", 2, 1)
    assert r.pages[-2:] == [NOT_FLAT, "RECONCILE_MISMATCH"] and got["not_flat"] is True  # both are true and told
    assert block(r) == {"date": DAY, "mismatches": 1, "code": "RECONCILE_MISMATCH"}


@pytest.mark.parametrize("err", [TransportError("down"), BrokerError("refused")])
def test_eodflat_fills_that_cannot_be_read_stay_their_own_failure(tmp_path: Path, err: Exception) -> None:
    r = armed(tmp_path)
    round_trip(r)  # nothing held, nothing active: with either, what is known decides (the next section)

    def fills(_d: dt.date) -> list[Any]:
        raise err

    r.b.fills = fills  # type: ignore[method-assign,assignment]
    assert run(r) == jobs.FAILED
    assert result(r)["code"] == "EOD_RECONCILE_BROKER_UNREADABLE"
    assert "EOD_RECONCILE_BROKER_UNREADABLE" in r.pages and NOT_FLAT not in r.pages and block(r) is None


# ---- known not flat: nothing read or written later loses it ------------------------------------------------------
def _held(r: Rig) -> None:
    hold_a_contract(r)


def _active_only(r: Rig) -> None:
    r.entered(fill=False)
    r.gw.poll()  # the serving gateway has seen its order resting, as it does within seconds


def boom(err: BaseException) -> Any:
    def raises(*_a: Any, **_k: Any) -> Any:
        raise err

    return raises


DOWN, REFUSED_READ, DISK = TransportError("down"), BrokerError("refused"), OSError(28, "No space left on device")
LATER_FAULTS = [
    ("fills", DOWN),
    ("fills", REFUSED_READ),
    ("fills", ValueError("a row that does not parse")),
    ("account", DOWN),
    ("account", REFUSED_READ),
    ("cash_flows", DOWN),
    ("cash_flows", REFUSED_READ),
    ("cash_flows", DISK),
    ("option_events", DOWN),
    ("option_events", REFUSED_READ),
    ("record_day", DISK),
    ("deliveries", DISK),
]


def fault(r: Rig, mp: pytest.MonkeyPatch, what: str, err: Exception) -> None:
    if what == "record_day":
        mp.setattr("quantdesk_execution.risk.latches.Latches.record_day", boom(err))
    elif what == "deliveries":
        mp.setattr(deliveries, "record", boom(err))
    else:
        mp.setattr(r.b, what, boom(err))


@pytest.mark.parametrize("state", [_held, _active_only], ids=["held", "active"])
@pytest.mark.parametrize(("what", "err"), LATER_FAULTS, ids=[f"{w}-{type(e).__name__}" for w, e in LATER_FAULTS])
def test_eodflat_known_not_flat_is_never_lost_to_a_later_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: Any, what: str, err: Exception
) -> None:
    r = armed(tmp_path)
    state(r)
    with monkeypatch.context() as mp:
        fault(r, mp, what, err)
        assert run(r) == jobs.REFUSED  # the run ends by itself: nothing is raised out of it
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}
    assert "RECONCILE_BLOCK" in arm_codes_next_session(r)


def test_eodflat_the_block_is_there_before_anything_else_is_read(tmp_path: Path) -> None:
    """A run killed at any later read (its time ran out, the host went down) has already refused the next arming."""
    r = armed(tmp_path)
    hold_a_contract(r)
    seen: dict[str, bool] = {}

    def spied(name: str, read: Any) -> Any:
        def spy(*a: Any) -> Any:
            seen[name] = seen.get(name, True) and block(r) is not None  # every read of it, not the last
            return read(*a)

        return spy

    for name in ("open_orders", "fills", "account", "cash_flows", "option_events"):
        setattr(r.b, name, spied(name, getattr(r.b, name)))
    r.clock.t = r.clock.t.replace(hour=16, minute=45)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    assert seen == dict.fromkeys(("open_orders", "fills", "account", "cash_flows", "option_events"), True)


def test_eodflat_a_run_ended_in_the_middle_leaves_the_block_and_the_night_s_code(tmp_path: Path) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    r.b.fills = boom(ProcessDied())  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        run(r)
    assert result(r)["code"] == NOT_FLAT
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}


@pytest.mark.parametrize("dies_in", ["open_orders", "fills", "account", "cash_flows", "option_events"])
def test_eodflat_the_owner_is_told_before_anything_else_is_read(tmp_path: Path, dies_in: str) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    setattr(r.b, dies_in, boom(ProcessDied()))
    with pytest.raises(ProcessDied):
        run(r)
    assert r.pages[-1] == NOT_FLAT and block(r) is not None


def test_eodflat_the_page_follows_its_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner who reads the page finds the block it speaks of."""
    r = armed(tmp_path)
    hold_a_contract(r)
    r.clock.t = r.clock.t.replace(hour=16, minute=45)
    r.build(job=True)
    page, there = r.gw.page, []

    def paged(code: str, *a: Any, **kw: Any) -> None:
        if code == NOT_FLAT:
            there.append(block(r) is not None)
        page(code, *a, **kw)

    monkeypatch.setattr(r.gw, "page", paged)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED and there == [True]


@pytest.mark.parametrize("fills", ["agree", "mismatch", "unreadable"])
@pytest.mark.parametrize("positions", ["flat", "held", "unreadable"])
def test_eodflat_each_thing_that_is_true_is_paged_once(tmp_path: Path, positions: str, fills: str) -> None:
    """The file has one code, the first of the order; the owner is told of every one."""
    r = armed(tmp_path)
    round_trip(r)
    before = len(r.pages)
    want: set[str] = set()
    code = "OK"
    if positions == "unreadable":
        no_positions_read(r, DOWN)
        want, code = {UNREADABLE}, UNREADABLE
    if fills == "unreadable":
        r.b.fills = boom(DOWN)  # type: ignore[method-assign]
        want, code = want | {BROKER_UNREADABLE}, BROKER_UNREADABLE
    if positions == "held":
        hold_a_contract(r)
        want, code = want | {NOT_FLAT}, NOT_FLAT
    if fills == "mismatch":
        r.b.fill_log.append(Fill("b-99999", "ABC", "buy", 1, D(20), r.clock(), "x"))
        want, code = want | {"RECONCILE_MISMATCH"}, "RECONCILE_MISMATCH"
    run(r)
    got = result(r)
    assert sorted(r.pages[before:]) == sorted(want) and got["code"] == code
    assert got.get("not_flat") == (True if positions == "held" and code != NOT_FLAT else None)


def test_eodflat_positions_not_read_are_told_with_a_trade_open_before_the_close(tmp_path: Path) -> None:
    r = armed(tmp_path)
    option_entered(r)
    no_positions_read(r, DOWN)
    r.clock.t = r.clock.t.replace(hour=11)
    r.build(job=True)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    assert r.pages.count(UNREADABLE) == 1 and NOT_FLAT not in r.pages and block(r) is None
    assert "not_flat" not in result(r)  # nothing is judged yet


@pytest.mark.parametrize(
    ("what", "err", "also"),
    [
        ("fills", DOWN, "EOD_RECONCILE_BROKER_UNREADABLE"),
        ("account", REFUSED_READ, "EOD_RECONCILE_BROKER_UNREADABLE"),
        ("cash_flows", REFUSED_READ, "EOD_RECONCILE_FAILED"),
        ("record_day", DISK, "EOD_RECONCILE_FAILED"),
        ("deliveries", DISK, "EOD_RECONCILE_FAILED"),
    ],
)
def test_eodflat_the_owner_is_also_told_what_a_not_flat_run_could_not_do(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str, err: Exception, also: str
) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    fault(r, monkeypatch, what, err)
    assert run(r) == jobs.REFUSED
    assert r.pages[-2:] == [NOT_FLAT, also]  # the night first, then what is missing from its record
    assert runtime.page_priority(also) == 5


def test_eodflat_a_part_that_fails_does_not_stop_the_next_one(tmp_path: Path) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    r.b.cash_flows = boom(REFUSED_READ)  # type: ignore[method-assign]
    r.b.nta = [{"type": "OPEXC", "symbol": CONTRACT, "qty": "-1"}, {"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    assert run(r) == jobs.REFUSED
    assert r.gw.latches.closed_days() == {}  # no figure for the day: never one without its cash flows
    assert len(deliveries.load(r.data)) == 1 and "OPTION_DELIVERY" in r.pages


@pytest.mark.parametrize(
    ("what", "err"),
    [
        ("account", DOWN),
        ("cash_flows", REFUSED_READ),
        ("option_events", REFUSED_READ),
        ("record_day", DISK),
        ("deliveries", DISK),
    ],
)
@pytest.mark.parametrize("held", [True, False], ids=["held", "flat"])
def test_eodflat_a_mismatch_outranks_all_and_is_never_lost_to_a_later_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: bool, what: str, err: Exception
) -> None:
    r = armed(tmp_path)
    round_trip(r)
    if held:
        hold_a_contract(r)
    r.b.fill_log.append(r.b.fill_log[-1].__class__("b-99999", "ABC", "buy", 1, D(20), r.clock(), "x"))
    fault(r, monkeypatch, what, err)
    assert run(r) == jobs.REFUSED
    got = result(r)
    assert (got["code"], got["mismatches"], got.get("not_flat", False)) == ("RECONCILE_MISMATCH", 1, held)
    assert r.pages.count("RECONCILE_MISMATCH") == 1 and r.pages.count(NOT_FLAT) == int(held)
    assert block(r) == {"date": DAY, "mismatches": 1, "code": "RECONCILE_MISMATCH"}


@pytest.mark.parametrize(("what", "err"), [("cash_flows", REFUSED_READ), ("record_day", DISK), ("deliveries", DISK)])
def test_eodflat_positions_not_read_are_still_paged_when_a_later_part_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str, err: Exception
) -> None:
    r = armed(tmp_path)
    round_trip(r)
    no_positions_read(r, DOWN)
    fault(r, monkeypatch, what, err)
    assert run(r) == jobs.FAILED
    assert result(r)["code"] == UNREADABLE and r.pages.count(UNREADABLE) == 1 and block(r) is None


# ---- a block that cannot be written --------------------------------------------------------------------------------
UNWRITTEN = "EOD_BLOCK_UNWRITTEN"


def block_cannot_be_written(mp: pytest.MonkeyPatch) -> None:
    def write(path: Path, text: str) -> None:
        if path.name == eod.BLOCK_FILE:
            raise DISK
        durable_write(path, text)

    mp.setattr(eod, "durable_write", write)


@pytest.mark.parametrize("state", [_held, _active_only], ids=["held", "active"])
def test_eodflat_the_page_goes_out_when_the_block_cannot_be_written_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: Any
) -> None:
    r = armed(tmp_path)
    state(r)
    block_cannot_be_written(monkeypatch)
    assert run(r) == jobs.REFUSED
    assert r.pages[-2:] == [NOT_FLAT, UNWRITTEN]  # not flat, and the next arming is not refused: the owner must act
    assert runtime.page_priority(UNWRITTEN) == 5
    got = result(r)
    assert got["code"] == NOT_FLAT and got["block_unwritten"] is True and block(r) is None
    assert r.gw.latches.closed_days() == {DAY: "0"}  # and the rest of the run is still done


def test_eodflat_a_data_folder_that_cannot_be_read_is_not_taken_for_a_block_already_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Arming reads such a folder as blocked (fail closed), but once it reads again there is no block in it."""
    r = armed(tmp_path)
    hold_a_contract(r)
    real = Path.exists

    def exists(self: Path, **kw: Any) -> bool:
        if self.name == eod.BLOCK_FILE:
            raise PermissionError(13, "Permission denied")
        return real(self, **kw)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "exists", exists)
        assert eod.blocked(r.data)
        assert run(r) == jobs.REFUSED
    assert r.pages[-2:] == [NOT_FLAT, UNWRITTEN] and result(r)["block_unwritten"] is True


def test_eodflat_a_mismatch_s_page_goes_out_too_when_its_block_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path)
    round_trip(r)
    r.b.fill_log.append(r.b.fill_log[-1].__class__("b-99999", "ABC", "buy", 1, D(20), r.clock(), "x"))
    block_cannot_be_written(monkeypatch)
    assert run(r) == jobs.REFUSED
    assert r.pages[-2:] == ["RECONCILE_MISMATCH", UNWRITTEN]
    got = result(r)
    assert got["code"] == "RECONCILE_MISMATCH" and got["block_unwritten"] is True and block(r) is None


def test_eodflat_a_block_not_written_and_a_later_fault_are_all_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full disk: neither the block nor the day's figures can be written."""
    r = armed(tmp_path)
    hold_a_contract(r)
    block_cannot_be_written(monkeypatch)
    fault(r, monkeypatch, "record_day", DISK)
    assert run(r) == jobs.REFUSED
    assert r.pages[-3:] == [NOT_FLAT, UNWRITTEN, "EOD_RECONCILE_FAILED"]


def test_eodflat_a_run_ended_after_a_block_it_could_not_write_has_said_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    block_cannot_be_written(monkeypatch)
    r.b.fills = boom(ProcessDied())  # type: ignore[method-assign]
    with pytest.raises(ProcessDied):
        run(r)
    assert r.pages[-2:] == [NOT_FLAT, UNWRITTEN]


def test_eodflat_two_blocks_not_written_are_told_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = armed(tmp_path)
    round_trip(r)
    hold_a_contract(r)
    r.b.fill_log.append(Fill("b-99999", "ABC", "buy", 1, D(20), r.clock(), "x"))
    block_cannot_be_written(monkeypatch)
    assert run(r) == jobs.REFUSED
    assert r.pages[-3:] == [NOT_FLAT, UNWRITTEN, "RECONCILE_MISMATCH"] and r.pages.count(UNWRITTEN) == 1
    assert result(r)["block_unwritten"] is True and result(r)["not_flat"] is True


def test_eodflat_the_result_file_says_nothing_of_a_block_that_was_written_or_not_owed(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    assert run(r) == jobs.OK and "block_unwritten" not in result(r)
    hold_a_contract(r)
    assert run(r) == jobs.REFUSED and "block_unwritten" not in result(r) and UNWRITTEN not in r.pages


# ---- before the session's close ---------------------------------------------------------------------------------
HALF_DAY = dt.datetime(2026, 12, 24, 10, 30, tzinfo=ET)  # closes at 13:00
HOLIDAY = dt.datetime(2026, 12, 25, 10, 30, tzinfo=ET)


def run_at(r: Rig, hour: int, minute: int) -> tuple[int, str]:
    r.clock.t = r.clock.t.replace(hour=hour, minute=minute, second=0)
    r.build(job=True)
    exit_code = jobs.eod_reconcile(r.gw, r.b, r.data)
    path = r.data / eod.RESULT_DIR / f"{r.clock.t.date().isoformat()}.json"
    return exit_code, json.loads(path.read_text())["code"]


@pytest.mark.parametrize(("start", "at"), [(SESSION, (11, 0)), (SESSION, (15, 59)), (HALF_DAY, (12, 59))])
def test_eodflat_a_trade_open_before_the_close_is_not_judged_and_never_ok(tmp_path: Path, start: Any, at: Any) -> None:
    """A run by hand, or by a timer that is wrong, with a healthy trade open: no page and no block for it. Nor is it
    OK."""
    r = Rig(tmp_path, now=start)
    r.arm()
    option_entered(r)
    before = list(r.pages)
    assert run_at(r, *at) == (jobs.REFUSED, "EOD_RECONCILE_FAILED")
    assert r.pages == before and block(r) is None


def test_eodflat_a_flat_account_before_the_close_ends_clean_and_the_night_is_judged_after_it(tmp_path: Path) -> None:
    """The first-contract runbook runs the job by hand once the contract is sold, and takes exit 0 for clean."""
    r = armed(tmp_path)
    round_trip(r)
    before = list(r.pages)
    assert run_at(r, 11, 0) == (jobs.OK, "OK")
    assert r.pages == before and block(r) is None
    hold_a_contract(r)
    assert run_at(r, 16, 45) == (jobs.REFUSED, NOT_FLAT)  # the run after the close writes over it


def test_eodflat_positions_not_read_before_the_close_are_told_as_at_any_hour(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    no_positions_read(r, DOWN)
    assert run_at(r, 11, 0) == (jobs.FAILED, UNREADABLE) and r.pages.count(UNREADABLE) == 1


@pytest.mark.parametrize(("start", "at"), [(SESSION, (16, 0)), (HALF_DAY, (13, 0)), (HOLIDAY, (11, 0))])
def test_eodflat_from_the_close_on_a_night_not_flat_is_judged(tmp_path: Path, start: Any, at: Any) -> None:
    r = Rig(tmp_path, now=start)
    hold_a_contract(r)
    assert run_at(r, *at) == (jobs.REFUSED, NOT_FLAT)
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize("cal", ["none", "raises", "not-covered"])
def test_eodflat_with_no_calendar_to_say_the_session_is_open_the_night_is_judged(tmp_path: Path, cal: str) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    far = dt.date(2027, 3, 1)
    r.market.calendar = {  # type: ignore[method-assign]
        "none": lambda: None,
        "raises": boom(RuntimeError("calendar")),
        "not-covered": lambda: Calendar([], far, far),
    }[cal]
    assert run_at(r, 11, 0) == (jobs.REFUSED, NOT_FLAT) and block(r) is not None


def test_eodflat_the_1645_run_does_not_wait_on_a_calendar(tmp_path: Path) -> None:
    r = armed(tmp_path)
    hold_a_contract(r)
    r.clock.t = r.clock.t.replace(hour=16, minute=45)
    r.build(job=True)
    asked: list[int] = []
    r.market.calendar = lambda: asked.append(1)  # type: ignore[method-assign]
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    assert asked == [] and block(r) is not None  # no session closes later than 16:00


def test_eodflat_a_mismatch_and_a_broker_not_read_are_told_before_the_close_as_ever(tmp_path: Path) -> None:
    r = armed(tmp_path)
    round_trip(r)
    r.b.fill_log.append(r.b.fill_log[-1].__class__("b-99999", "ABC", "buy", 1, D(20), r.clock(), "x"))
    assert run_at(r, 11, 0) == (jobs.REFUSED, "RECONCILE_MISMATCH")
    assert r.pages.count("RECONCILE_MISMATCH") == 1 and block(r) is not None
    r.b.fills = boom(DOWN)  # type: ignore[method-assign]
    assert run_at(r, 11, 1) == (jobs.FAILED, "EOD_RECONCILE_BROKER_UNREADABLE")
    assert r.pages.count("EOD_RECONCILE_BROKER_UNREADABLE") == 1


# ---- the run's day and hour are those of its start ---------------------------------------------------------------
READS = ["positions", "open_orders", "fills", "account", "cash_flows", "option_events"]


def slow(r: Rig, name: str, by: dt.timedelta) -> None:
    """This read of the broker takes so long."""
    read = getattr(r.b, name)

    def takes(*a: Any) -> Any:
        r.clock.t += by
        return read(*a)

    setattr(r.b, name, takes)


@pytest.mark.parametrize("name", READS)
def test_eodflat_midnight_during_a_read_changes_nothing(tmp_path: Path, name: str) -> None:
    """The night judged is the one the run began in: its file, its block and its page, not the next morning's."""
    r = armed(tmp_path)
    round_trip(r)
    hold_a_contract(r)
    r.clock.t = SESSION.replace(hour=23, minute=59, second=58)
    r.build(job=True)
    slow(r, name, dt.timedelta(seconds=5))
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    assert r.clock.t.date() == dt.date(2026, 12, 23)
    assert result(r)["code"] == NOT_FLAT and result(r)["compared"] == 2 and r.pages.count(NOT_FLAT) == 1
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}
    assert list(r.gw.latches.closed_days()) == [DAY]
    assert [p.name for p in (r.data / eod.RESULT_DIR).iterdir()] == [f"{DAY}.json"]


def test_eodflat_a_run_begun_before_the_close_is_one_whenever_it_ends(tmp_path: Path) -> None:
    """It does not judge what was still open when it began, and its file says when it began: a reader that takes only
    a run from the close on does not take this one."""
    r = armed(tmp_path)
    option_entered(r)
    r.clock.t = SESSION.replace(hour=15, minute=59, second=58)
    r.build(job=True)
    slow(r, "positions", dt.timedelta(seconds=5))
    slow(r, "fills", dt.timedelta(seconds=5))
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.REFUSED
    got = result(r)
    assert got["code"] == "EOD_RECONCILE_FAILED" and block(r) is None and NOT_FLAT not in r.pages
    assert got["ran_at"] == "2026-12-22T20:59:58+00:00"


# ---- an entry that never reached the broker ----------------------------------------------------------------------
NEXT_NIGHT = dt.datetime(2026, 12, 23, 16, 45, tzinfo=ET)


def never_reached(tmp_path: Path) -> tuple[Rig, Trade]:
    """An entry whose send was lost before the broker had it: looked for, not found, and given up as absent."""
    r = armed(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place = "never_arrived"
    doc = r.intent()
    r.submit(doc)
    for _ in range(40):
        r.clock.sleep(5)
        r.beat()
        r.gw.poll()
    t = r.trade(doc)
    assert t.state == "absent" and r.b.orders == {} and r.b.positions() == []
    assert r.outbox.legs[t.entry_cid].state is S.ABSENT
    return r, t


def night(r: Rig, at: dt.datetime) -> tuple[int, str]:
    r.clock.t = at
    return run_at(r, at.hour, at.minute)


def test_eodflat_an_entry_that_never_reached_the_broker_does_not_block_every_night(tmp_path: Path) -> None:
    r, _ = never_reached(tmp_path)
    assert night(r, SESSION) == (jobs.REFUSED, "EOD_RECONCILE_FAILED")
    assert night(r, SESSION.replace(hour=16, minute=45)) == (jobs.REFUSED, NOT_FLAT)  # still looked for: 8 hours
    (r.data / eod.BLOCK_FILE).unlink()  # the owner has looked, and removed it
    assert night(r, NEXT_NIGHT) == (jobs.OK, "OK")
    assert block(r) is None and "RECONCILE_BLOCK" not in arm_codes_next_session(r)


@pytest.mark.parametrize(("early_s", "code"), [(1, NOT_FLAT), (0, "OK")])
def test_eodflat_an_absent_entry_is_open_until_its_late_watch_is_over(tmp_path: Path, early_s: int, code: str) -> None:
    r, t = never_reached(tmp_path)
    over = r.outbox.legs[t.entry_cid].sent_at + LATE_WATCH
    r.clock.t = over.astimezone(ET) - dt.timedelta(seconds=early_s)
    r.build(job=True)
    jobs.eod_reconcile(r.gw, r.b, r.data)
    assert result(r)["code"] == code


def _its_contract_is_held(r: Rig, t: Trade) -> None:
    r.b.pos[t.symbol] = [1, D(20), AssetClass.STOCK]


def _positions_not_read(r: Rig, t: Trade) -> None:
    no_positions_read(r, DOWN)


def _positions_not_read_whole(r: Rig, t: Trade) -> None:
    positions_answer(r, [None])


def _something_filled(r: Rig, t: Trade) -> None:
    t.filled_qty = 1
    r.oms.store.save(t)


def _something_sold(r: Rig, t: Trade) -> None:
    t.sells = {"b-1": ["1", "19.00"]}
    r.oms.store.save(t)


def _still_entering(r: Rig, t: Trade) -> None:
    t.state = "entering"
    r.oms.store.save(t)


def _still_open(r: Rig, t: Trade) -> None:
    t.state = "open"
    r.oms.store.save(t)


def _no_such_leg(r: Rig, t: Trade) -> None:
    t.entry_cid = "unknown"
    r.oms.store.save(t)


def _another_trade_open(r: Rig, t: Trade) -> None:
    r.oms.store.save(dataclasses.replace(t, trade_id=t.trade_id[:-1] + "x", state="open"))


@pytest.mark.parametrize(
    "but",
    [
        _its_contract_is_held,
        _positions_not_read,
        _positions_not_read_whole,
        _something_filled,
        _something_sold,
        _still_entering,
        _still_open,
        _no_such_leg,
        _another_trade_open,
    ],
)
def test_eodflat_everything_else_about_an_open_trade_stays_strict(tmp_path: Path, but: Any) -> None:
    r, t = never_reached(tmp_path)
    but(r, t)
    assert night(r, NEXT_NIGHT) == (jobs.REFUSED, NOT_FLAT)
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


# ---- an entry the broker refused ---------------------------------------------------------------------------------
def answered(tmp_path: Path, err: Exception) -> tuple[Rig, Trade]:
    """An entry whose send ended in `err`, looked for by id, not found, and given up as absent."""
    r = armed(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")
    place = r.b.place
    r.b.place = boom(err)  # type: ignore[method-assign]
    doc = r.intent()
    r.submit(doc)
    r.b.place = place  # type: ignore[method-assign]
    for _ in range(40):
        r.clock.sleep(5)
        r.beat()
        r.gw.poll()
    t = r.trade(doc)
    assert t.state == "absent" and r.outbox.legs[t.entry_cid].state is S.ABSENT
    return r, t


NO_FUNDS = BrokerRejected(403, "insufficient buying power")
PROVES_NOTHING = (402, 404, 407, 409, 410, 418, 423, 425, 451, 499)  # a 4xx that does not say "not placed"


@pytest.mark.parametrize("status", [400, 401, 403, 422])
def test_eodflat_an_entry_the_broker_refused_does_not_cost_the_next_night(tmp_path: Path, status: int) -> None:
    """The run is another process: it knows of the refusal what the journal says."""
    r, _ = answered(tmp_path, BrokerRejected(status, "insufficient buying power"))
    assert run(r) == jobs.OK
    assert result(r)["code"] == "OK" and NOT_FLAT not in r.pages and block(r) is None
    assert "RECONCILE_BLOCK" not in arm_codes_next_session(r)


@pytest.mark.parametrize(
    "err",
    [
        TransportError("ReadTimeout"),
        TransportError("HTTP 429"),
        TransportError("HTTP 503"),
        BrokerRejected(None, "no status"),
        BrokerRejected(408, "request timeout"),
        BrokerRejected(429, "too many requests"),
        BrokerRejected(500, "not a refusal"),
        *(BrokerRejected(s, "it proves nothing") for s in PROVES_NOTHING),
    ],
    ids=["timeout", "http-429", "http-503", "no-status", "408", "429", "500", *map(str, PROVES_NOTHING)],
)
def test_eodflat_any_answer_that_is_no_refusal_stays_open_for_the_late_watch(tmp_path: Path, err: Exception) -> None:
    r, _ = answered(tmp_path, err)
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None


def test_eodflat_a_row_kept_under_a_wider_rule_reads_as_not_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A journal written before the list was cut to its four answers holds rows that name another one."""
    monkeypatch.setattr(store, "REFUSED_BY_BROKER", frozenset({"BROKER_REJECTED_409"}))
    r, t = answered(tmp_path, BrokerRejected(409, "conflict"))
    monkeypatch.undo()
    rows = [json.loads(x) for x in (r.data / "journal" / "execution.jsonl").read_text().splitlines()]
    assert '{"refused": "BROKER_REJECTED_409"}' in [x.get("raw") for x in rows]
    r.restart()
    assert r.outbox.legs[t.entry_cid].broker_refused is False
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT


# ---- an entry given up as absent, and there after all ------------------------------------------------------------
def placed_after_all(tmp_path: Path, err: Exception) -> tuple[Rig, Trade]:
    """The broker answered `err` and took the entry all the same; no lookup showed it, and it was given up as absent.
    By the end of the day its order is among the open ones."""
    r = armed(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.lookup_lag, r.b.hide_new = 10**6, True
    place = r.b.place

    def both(req: OrderRequest) -> BrokerOrder:
        place(req)
        raise err

    r.b.place = both  # type: ignore[method-assign]
    doc = r.intent()
    r.submit(doc)
    r.b.place = place  # type: ignore[method-assign]
    for _ in range(40):
        r.clock.sleep(5)
        r.beat()
        r.gw.poll()
    t = r.trade(doc)
    assert t.state == "absent" and r.outbox.legs[t.entry_cid].state is S.ABSENT
    r.b.rec(t.entry_cid).hidden = False
    assert t.entry_cid in [o.client_order_id for o in r.b.open_orders()] and r.b.positions() == []
    return r, t


@pytest.mark.parametrize("status", [400, 401, 403, 409, 422])
def test_eodflat_a_refused_entry_that_is_working_after_all_is_not_flat(tmp_path: Path, status: int) -> None:
    r, _ = placed_after_all(tmp_path, BrokerRejected(status, "refused"))
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}


def test_eodflat_an_entry_working_after_its_late_watch_is_not_flat(tmp_path: Path) -> None:
    """The other way out: nothing is looked for any more, and the open orders show it."""
    r, _ = placed_after_all(tmp_path, TransportError("ReadTimeout"))
    assert night(r, NEXT_NIGHT) == (jobs.REFUSED, NOT_FLAT)
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize(("status", "code"), [("done_for_day", NOT_FLAT), ("a_new_word", NOT_FLAT), ("canceled", "OK")])
def test_eodflat_only_an_order_that_is_over_lets_its_entry_go(tmp_path: Path, status: str, code: str) -> None:
    r, t = answered(tmp_path, NO_FUNDS)
    o = BrokerOrder("b-x1", t.entry_cid, t.symbol, "buy", 10, 0, "limit", D(20), None, "day", status)
    r.b.open_orders = lambda: [o]  # type: ignore[method-assign]
    run(r)
    assert result(r)["code"] == code


@pytest.mark.parametrize("late", [False, True], ids=["refused", "late-watch"])
@pytest.mark.parametrize("err", [TransportError("down"), BrokerRejected(403, "read refused"), ValueError("a bad row")])
def test_eodflat_an_absent_entry_is_open_when_the_open_orders_cannot_be_read(
    tmp_path: Path, late: bool, err: Exception
) -> None:
    r, _ = never_reached(tmp_path) if late else answered(tmp_path, NO_FUNDS)
    r.b.open_orders = boom(err)  # type: ignore[method-assign]
    assert night(r, NEXT_NIGHT if late else r.clock.t.replace(hour=16, minute=45)) == (jobs.REFUSED, NOT_FLAT)
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize("err", [TransportError("down"), BrokerRejected(403, "read refused"), ValueError("a bad row")])
def test_eodflat_a_flat_night_is_judged_as_ever_when_the_open_orders_cannot_be_read(
    tmp_path: Path, err: Exception
) -> None:
    r = armed(tmp_path)
    round_trip(r)
    r.b.open_orders = boom(err)  # type: ignore[method-assign]
    assert run(r) == jobs.OK
    assert (result(r)["code"], result(r)["orphans"]) == ("OK", None) and block(r) is None


def orders_answer(r: Rig, body: Any) -> None:
    """The open orders as the real adapter reads them from this answer; everything else is the double's."""
    key = SecretStr("k" * 20)
    wire = httpx.MockTransport(lambda _req: httpx.Response(200, json=body))
    r.b.open_orders = verified_adapter(key, key, Environment.LIVE, transport=wire).open_orders  # type: ignore[method-assign]


@pytest.mark.parametrize("row", [None, "x", {}, {"id": "b-1", "status": "new"}, {"id": "b-1", "client_order_id": 7}])
def test_eodflat_an_open_order_that_names_no_client_id_is_not_a_read_to_let_an_entry_go_by(
    tmp_path: Path, row: Any
) -> None:
    r, _ = answered(tmp_path, NO_FUNDS)
    orders_answer(r, [row])
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None


def test_eodflat_a_bad_open_orders_row_is_counted_and_the_rows_themselves_read_as_before(tmp_path: Path) -> None:
    """The serving gateway reads the same rows; and a flat night with no such trade is judged as ever."""
    r = armed(tmp_path)
    orders_answer(r, [None, {"id": "b-1", "status": "new"}, {"id": "b-2", "client_order_id": "c-2", "status": "new"}])
    got = r.b.open_orders()
    assert [(o.id, o.client_order_id) for o in got] == [("b-1", ""), ("b-2", "c-2")]
    assert got.malformed == 2  # type: ignore[attr-defined]
    assert run(r) == jobs.OK and result(r)["orphans"] == 2


def test_eodflat_the_open_orders_are_read_once_for_the_decision_and_the_orphans(tmp_path: Path) -> None:
    r, _ = placed_after_all(tmp_path, NO_FUNDS)
    before = r.b.calls["open_orders"]
    assert run(r) == jobs.REFUSED and r.b.calls["open_orders"] == before + 1
    assert result(r)["orphans"] == 1  # the entry's own stop: the journal never learned its group


@pytest.mark.parametrize("dies_in", ["fills", "account", "cash_flows", "option_events"])
def test_eodflat_a_night_not_flat_by_its_open_orders_is_told_before_the_rest_is_read(
    tmp_path: Path, dies_in: str
) -> None:
    r, _ = placed_after_all(tmp_path, NO_FUNDS)
    setattr(r.b, dies_in, boom(ProcessDied()))
    with pytest.raises(ProcessDied):
        run(r)
    assert r.pages[-1] == NOT_FLAT and block(r) is not None and result(r)["code"] == NOT_FLAT


def test_eodflat_a_refused_entry_working_before_the_close_is_not_judged_and_not_ok(tmp_path: Path) -> None:
    r, _ = placed_after_all(tmp_path, NO_FUNDS)
    assert run_at(r, 11, 0) == (jobs.REFUSED, "EOD_RECONCILE_FAILED")
    assert NOT_FLAT not in r.pages and block(r) is None


# ---- an open order of ours, whatever we hold of it ---------------------------------------------------------------
def taken_as_a_duplicate(tmp_path: Path) -> tuple[Rig, Trade]:
    """The entry was placed, the broker answered that its client id is taken, and the lookup did not show it yet: the
    leg is refused and the trade aborted. By the end of the day its order is among the open ones."""
    r = armed(tmp_path)
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.lookup_lag, r.b.hide_new = 10**6, True
    place = r.b.place

    def both(req: OrderRequest) -> BrokerOrder:
        place(req)
        raise DuplicateOrder(422, "client_order_id must be unique")

    r.b.place = both  # type: ignore[method-assign]
    doc = r.intent()
    r.submit(doc)
    r.b.place = place  # type: ignore[method-assign]
    t = r.trade(doc)
    leg = r.outbox.legs[t.entry_cid]
    assert (t.state, leg.state, leg.reason) == ("aborted", S.REFUSED, "DUPLICATE_TERMS_DIFFER")
    r.b.rec(t.entry_cid).hidden = False
    return r, t


def test_eodflat_an_entry_refused_as_a_duplicate_and_working_is_not_flat(tmp_path: Path) -> None:
    r, _ = taken_as_a_duplicate(tmp_path)
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1
    assert block(r) == {"date": DAY, "mismatches": 0, "code": NOT_FLAT}


@pytest.mark.parametrize("refused_as", [NO_FUNDS, None], ids=["refused", "duplicate"])
def test_eodflat_a_working_order_of_the_journal_s_is_not_flat_with_its_trade_file_gone(
    tmp_path: Path, refused_as: Exception | None
) -> None:
    r, t = taken_as_a_duplicate(tmp_path) if refused_as is None else placed_after_all(tmp_path, refused_as)
    r.oms.store.path(t.trade_id).unlink()
    assert run(r) == jobs.REFUSED and t.trade_id not in r.oms.trades
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize("row", ["ours", "ours-and-a-bad-row", "done_for_day", "a_new_word"])
def test_eodflat_any_open_order_the_journal_knows_is_not_flat(tmp_path: Path, row: str) -> None:
    """Its trade closed, its leg filled: whatever we hold of it, the broker says that it is open."""
    r = armed(tmp_path)
    t = round_trip(r)
    status = "new" if row.startswith("ours") else row
    rows: list[Any] = [{"id": "b-9", "client_order_id": t.entry_cid, "symbol": "ABC", "side": "buy", "status": status}]
    orders_answer(r, [*rows, None] if row == "ours-and-a-bad-row" else rows)
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None


def listed(r: Rig, cid: str, status: str, **quantities: Any) -> None:
    """The open orders show this one order of ours."""
    row = {"id": "b-9", "client_order_id": cid, "symbol": "ABC", "side": "buy", "status": status}
    orders_answer(r, [{**row, **quantities}])


NOT_OVER = [*sorted(statuses.ALL - statuses.TERMINAL), "a_new_word"]


@pytest.mark.parametrize("status", NOT_OVER)
def test_eodflat_an_order_of_ours_filled_completely_and_still_listed_changes_nothing(
    tmp_path: Path, status: str
) -> None:
    """The list is behind: nothing of it is left to fill, and what it bought was sold."""
    r = armed(tmp_path)
    t = round_trip(r)
    listed(r, t.entry_cid, status, qty="10", filled_qty="10")
    assert run(r) == jobs.OK and result(r)["code"] == "OK"
    assert NOT_FLAT not in r.pages and block(r) is None


@pytest.mark.parametrize(
    "quantities",
    [
        {"qty": "10", "filled_qty": "9"},
        {"qty": "10", "filled_qty": "0"},
        {"qty": "10"},
        {"qty": "10", "filled_qty": "x"},
        {"filled_qty": "10"},
        {"qty": None, "filled_qty": "10"},
        {"qty": "x", "filled_qty": "10"},
        {"qty": "0", "filled_qty": "0"},
        {"qty": "0", "filled_qty": "10"},
        {"qty": "10.5", "filled_qty": "10"},
        {"qty": "-10", "filled_qty": "10"},
    ],
    ids=lambda q: ",".join(f"{k[0]}={v}" for k, v in q.items()),
)
@pytest.mark.parametrize("status", ["new", "calculated"])
def test_eodflat_an_order_of_ours_not_known_to_be_filled_completely_is_not_flat(
    tmp_path: Path, status: str, quantities: dict[str, Any]
) -> None:
    r = armed(tmp_path)
    t = round_trip(r)
    listed(r, t.entry_cid, status, **quantities)
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize("what", ["trade-open", "shares-held", "absent"])
def test_eodflat_an_entry_filled_completely_does_not_hide_what_is_open(tmp_path: Path, what: str) -> None:
    """Its trade still open, its shares still held, or an entry given up as absent: judged as ever."""
    if what == "absent":
        r, t = answered(tmp_path, NO_FUNDS)
    else:
        r = armed(tmp_path)
        t = round_trip(r)
    if what == "trade-open":
        r.oms.store.save(dataclasses.replace(t, state="open"))
    if what == "shares-held":
        positions_answer(r, [{**ROW, "symbol": "ABC", "qty": "10"}])
    listed(r, t.entry_cid, "calculated", qty="10", filled_qty="10")
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None


def polls(r: Rig, n: int = 3) -> None:
    for _ in range(n):
        r.clock.sleep(5)
        r.beat()
        r.gw.poll()


def sold_by_our_own_sell(r: Rig) -> Trade:
    """Ten shares bought and sold again by the gateway: both orders are legs of the journal's."""
    _, t = r.entered()
    r.fill_sells_when_sleeping("ABC")
    r.oms.flatten(t, "TEST", r.gw.positions, r.gw.open_orders)
    polls(r)
    assert t.state == "closed" and r.b.positions() == []
    return t


def filled_in_part(r: Rig) -> Trade:
    """Six of ten were filled, the rest cancelled, and the six stopped out."""
    _, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00", 6)
    polls(r)
    r.b.fill(r.b.resting_stops("ABC")[0].id, "19.00")
    polls(r)
    assert t.state == "closed" and r.b.positions() == [] and r.outbox.legs[t.entry_cid].filled_qty == 6
    return t


def an_option_s_exit(r: Rig) -> Trade:
    t = option_entered(r)
    r.fill_sells_when_sleeping(CONTRACT)
    assert r.submit(exit_intent(r)).status == "accepted"
    polls(r)
    assert t.state == "closed"
    return t


def an_option_s_stop(r: Rig) -> Trade:
    t = option_entered(r)
    polls(r)
    r.b.fill(r.b.resting_stops(CONTRACT)[0].id, "1.50")
    polls(r)
    assert t.state == "closed"
    return t


@pytest.mark.parametrize(
    "night_of", [round_trip, sold_by_our_own_sell, filled_in_part, an_option_s_exit, an_option_s_stop]
)
def test_eodflat_the_journal_knows_every_fill_of_an_ordinary_night(tmp_path: Path, night_of: Any) -> None:
    """Each order of ours that was filled completely is still listed as `new`: the job, a process that knows only the
    journal, has its fill, and the night is OK."""
    r = armed(tmp_path)
    night_of(r)
    ours = [x for x in r.b.orders.values() if x.cid in r.outbox.legs and x.filled == x.qty]
    assert ours or night_of is filled_in_part
    rows = [
        {
            "id": x.id,
            "client_order_id": x.cid,
            "side": x.side,
            "status": "new",
            "qty": str(x.qty),
            "filled_qty": str(x.filled),
        }
        for x in ours
    ]
    orders_answer(r, rows)
    assert run(r) == jobs.OK and result(r)["code"] == "OK" and block(r) is None
    assert [r.outbox.legs[x.cid].filled_qty for x in ours] == [x.qty for x in ours]


def test_eodflat_a_fill_after_the_gateway_s_last_poll_was_never_an_ok_night(tmp_path: Path) -> None:
    """The one way a leg is behind: nothing polled after the fill. Its trade is then open and its fill a mismatch."""
    r = armed(tmp_path)
    t = option_entered(r)
    polls(r)
    r.b.fill(r.b.resting_stops(CONTRACT)[0].id, "1.50")
    assert r.b.positions() == [] and t.state == "open"
    assert run(r) == jobs.REFUSED and result(r)["code"] == "RECONCILE_MISMATCH" and r.pages.count(NOT_FLAT) == 1


@pytest.mark.parametrize("status", ["new", "calculated"])
@pytest.mark.parametrize("leg", ["duplicate", "refused", "unknown", "in-part"])
def test_eodflat_a_full_fill_our_own_leg_does_not_know_is_not_flat(tmp_path: Path, leg: str, status: str) -> None:
    """The broker shows 10 of 10 and the account flat; the leg says refused, given up, unknown, or six: news to us."""
    if leg == "duplicate":
        r, t = taken_as_a_duplicate(tmp_path)
    elif leg == "refused":
        r, t = answered(tmp_path, NO_FUNDS)
        r.oms.store.path(t.trade_id).unlink()
    elif leg == "unknown":
        r = armed(tmp_path)
        r.b.lookup_lag, r.b.hide_new, r.b.fail_next_place = 10**6, True, "never_arrived"
        r.quotes.set("ABC", "19.99", "20.01")
        doc = r.intent()
        r.submit(doc)
        t = r.trade(doc)
        assert r.outbox.legs[t.entry_cid].unresolved
        r.oms.store.path(t.trade_id).unlink()
    else:
        r = armed(tmp_path)
        t = filled_in_part(r)
    listed(r, t.entry_cid, status, qty="10", filled_qty="10")
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


@pytest.mark.parametrize("known", [True, False])
def test_eodflat_with_the_trade_file_gone_the_leg_says_whether_the_fill_is_known(tmp_path: Path, known: bool) -> None:
    if known:
        r = armed(tmp_path)
        t = sold_by_our_own_sell(r)
    else:
        r, t = taken_as_a_duplicate(tmp_path)
    r.oms.store.path(t.trade_id).unlink()
    listed(r, t.entry_cid, "new", qty="10", filled_qty="10")
    assert (run(r), result(r)["code"]) == ((jobs.OK, "OK") if known else (jobs.REFUSED, NOT_FLAT))
    assert (block(r) is None) is known


@pytest.mark.parametrize("trade_file", ["there", "gone"])
def test_eodflat_an_aborted_entry_filled_between_the_two_reads_and_still_listed_is_not_flat(
    tmp_path: Path, trade_file: str
) -> None:
    """The positions were read before its fill, its FILL activity is late: only the list shows it, as filled."""
    r, t = taken_as_a_duplicate(tmp_path)
    if trade_file == "gone":
        r.oms.store.path(t.trade_id).unlink()
    real = r.b.open_orders

    def open_orders() -> list[BrokerOrder]:
        if r.b.rec(t.entry_cid).status == "new":
            r.b.fill(t.entry_cid, "20.00")
            r.b.rec(t.entry_cid).status = "calculated"  # filled, and not yet called so
        return real()

    r.b.open_orders = open_orders  # type: ignore[method-assign]
    r.b.fills = lambda _d: []  # type: ignore[method-assign,assignment]
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


def test_eodflat_an_open_order_that_is_over_or_not_of_the_journal_s_changes_nothing(tmp_path: Path) -> None:
    """An order that is not ours is counted as an orphan and blocks nothing: a named limit."""
    r = armed(tmp_path)
    t = round_trip(r)
    ours = {"id": "b-9", "client_order_id": t.entry_cid, "symbol": "ABC", "side": "buy", "status": "canceled"}
    orders_answer(r, [ours, {**ours, "id": "b-8", "client_order_id": "other-1", "status": "new"}])
    assert run(r) == jobs.OK and (result(r)["code"], result(r)["orphans"]) == ("OK", 1) and block(r) is None


def test_eodflat_an_open_order_of_ours_before_the_close_is_not_judged_and_not_ok(tmp_path: Path) -> None:
    r, _ = taken_as_a_duplicate(tmp_path)
    assert run_at(r, 11, 0) == (jobs.REFUSED, "EOD_RECONCILE_FAILED")
    assert NOT_FLAT not in r.pages and block(r) is None


@pytest.mark.parametrize("dies_in", ["fills", "account", "cash_flows", "option_events"])
def test_eodflat_an_open_order_of_ours_is_told_before_the_rest_is_read(tmp_path: Path, dies_in: str) -> None:
    r, _ = taken_as_a_duplicate(tmp_path)
    setattr(r.b, dies_in, boom(ProcessDied()))
    with pytest.raises(ProcessDied):
        run(r)
    assert r.pages[-1] == NOT_FLAT and block(r) is not None


# ---- filled between the two reads --------------------------------------------------------------------------------
def fills_between(r: Rig, t: Trade) -> None:
    """The order works while the positions are read, and is filled when the open orders are; its FILL activity is
    late."""
    real = r.b.open_orders

    def open_orders() -> list[BrokerOrder]:
        if r.b.rec(t.entry_cid).status == "new":
            r.b.fill(t.entry_cid, "20.00")
        return [o for o in real() if o.client_order_id != t.entry_cid]

    r.b.open_orders = open_orders  # type: ignore[method-assign]
    r.b.fills = lambda _d: []  # type: ignore[method-assign,assignment]


@pytest.mark.parametrize("late", [False, True], ids=["refused", "late-watch"])
def test_eodflat_an_absent_entry_filled_between_the_two_reads_is_not_flat(tmp_path: Path, late: bool) -> None:
    r, t = placed_after_all(tmp_path, TransportError("ReadTimeout") if late else NO_FUNDS)
    fills_between(r, t)
    assert night(r, NEXT_NIGHT if late else r.clock.t.replace(hour=16, minute=45)) == (jobs.REFUSED, NOT_FLAT)
    assert r.pages.count(NOT_FLAT) == 1 and block(r) is not None


def second_positions(r: Rig, then: Any) -> list[int]:
    """The first read of the positions is the double's; `then` answers from the second on. Returns the reads made."""
    real, reads = r.b.positions, [0]

    def positions() -> list[Position]:
        reads[0] += 1
        got: list[Position] = real() if reads[0] == 1 else then()
        return got

    r.b.positions = positions  # type: ignore[method-assign]
    return reads


def _bad_row() -> list[Position]:
    rows = PositionRows()
    rows.malformed = 1
    return rows


@pytest.mark.parametrize("then", [boom(TransportError("down")), boom(ValueError("a row")), _bad_row])
def test_eodflat_an_absent_entry_is_open_when_the_second_look_at_the_positions_cannot_be_read(
    tmp_path: Path, then: Any
) -> None:
    r, _ = answered(tmp_path, NO_FUNDS)
    before = len(r.pages)
    second_positions(r, then)
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None
    assert r.pages[before:] == [NOT_FLAT, UNREADABLE]


def test_eodflat_whatever_the_second_look_shows_held_is_not_flat(tmp_path: Path) -> None:
    r, _ = answered(tmp_path, NO_FUNDS)
    second_positions(r, lambda: [parse_position({**ROW, "symbol": "XYZ"})])
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None


@pytest.mark.parametrize(("state", "reads"), [("absent", 2), ("flat", 1), ("held", 1)])
def test_eodflat_the_positions_are_read_twice_only_to_let_an_absent_entry_go(
    tmp_path: Path, state: str, reads: int
) -> None:
    if state == "absent":
        r, _ = answered(tmp_path, NO_FUNDS)
    else:
        r = armed(tmp_path)
        round_trip(r)
    if state == "held":
        hold_a_contract(r)
    before = r.b.calls["positions"]
    assert run(r) == (jobs.REFUSED if state == "held" else jobs.OK)
    assert r.b.calls["positions"] == before + reads


def _something_sold_under_another_date(r: Rig, t: Trade) -> None:
    t.date = "2026-12-21"  # so that the day's fills agree, and only the trade itself speaks
    _something_sold(r, t)


@pytest.mark.parametrize(
    "but",
    [
        _its_contract_is_held,
        _positions_not_read,
        _positions_not_read_whole,
        _something_filled,
        _something_sold_under_another_date,
        _still_entering,
        _still_open,
        _no_such_leg,
        _another_trade_open,
    ],
)
def test_eodflat_a_refused_entry_is_let_go_on_nothing_less_than_all_the_conditions(tmp_path: Path, but: Any) -> None:
    r, t = answered(tmp_path, NO_FUNDS)
    but(r, t)
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None


def test_eodflat_a_fill_of_a_refused_entry_that_shows_up_is_a_mismatch(tmp_path: Path) -> None:
    r, _ = answered(tmp_path, NO_FUNDS)
    r.b.fill_log.append(Fill("b-late", "ABC", "buy", 10, D(20), r.clock(), "z"))
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == "RECONCILE_MISMATCH" and r.pages.count("RECONCILE_MISMATCH") == 1
    assert block(r) == {"date": DAY, "mismatches": 1, "code": "RECONCILE_MISMATCH"}


def test_eodflat_the_refusal_is_all_a_restart_learns_from_its_new_journal_field(tmp_path: Path) -> None:
    """The serving gateway answers a re-post after a restart as it did before the journal kept the refusal."""
    r, t = answered(tmp_path, NO_FUNDS)
    assert r.outbox.legs[t.entry_cid].reason == "BROKER_REJECTED_403"
    r.restart()
    leg = r.outbox.legs[t.entry_cid]
    assert (leg.state, leg.reason, leg.broker_refused) == (S.ABSENT, "", True)


# ---- the account the key opened ----------------------------------------------------------------------------------
def job_adapter(r: Rig, *, codes: list[str], accounts: list[Any], body: Any) -> AlpacaBroker:
    """The adapter as a job has it: unverified until its own read of the account. `accounts`: the answers to that
    read, one after the other (an int: that HTTP status); the last one stays. `body`: every other answer."""
    left = list(accounts)

    def wire(req: httpx.Request) -> httpx.Response:
        if req.url.path != "/v2/account":
            got = body.get(req.url.path, []) if isinstance(body, dict) else body
            return httpx.Response(200, json=got)
        a = left.pop(0) if len(left) > 1 else left[0]
        return httpx.Response(a) if isinstance(a, int) else httpx.Response(200, json=a)

    key = SecretStr("k" * 20)
    b = AlpacaBroker(
        key, key, Environment.LIVE, transport=httpx.MockTransport(wire), account_check=lambda _n: list(codes)
    )
    assert not b.account_verified
    r.b = b  # type: ignore[assignment]
    return b


ACCT = {"account_number": "A-1", "equity": "1000", "last_equity": "990"}
HELD_ROWS = {"/v2/positions": [ROW]}


def test_eodflat_a_job_that_reads_its_own_account_and_finds_it_flat_is_ok(tmp_path: Path) -> None:
    r = armed(tmp_path)
    b = job_adapter(r, codes=[], accounts=[ACCT], body={})
    assert run(r) == jobs.OK and result(r)["code"] == "OK" and b.account_verified
    assert r.gw.latches.closed_days() == {DAY: "10"}


@pytest.mark.parametrize("body", [{}, HELD_ROWS], ids=["flat", "holding"])
def test_eodflat_the_key_opens_another_account_is_never_ok(tmp_path: Path, body: Any) -> None:
    """Nothing of another account is judged: not its positions, not its fills, not its day's result."""
    r = armed(tmp_path)
    before = len(r.pages)
    job_adapter(r, codes=["ACCOUNT_MISMATCH"], accounts=[ACCT], body=body)
    assert run(r) == jobs.FAILED
    got = result(r)
    assert (got["code"], got["compared"], got["mismatches"], got["orphans"]) == (BROKER_UNREADABLE, None, None, None)
    assert r.pages[before:] == ["ACCOUNT_MISMATCH", BROKER_UNREADABLE] and block(r) is None
    assert r.gw.latches.closed_days() == {}


def test_eodflat_the_other_account_is_found_out_by_a_later_read_of_the_run(tmp_path: Path) -> None:
    r = armed(tmp_path)
    fills = {"/v2/account/activities/FILL": [FILL]}  # of an order the journal does not know: not ours to judge
    job_adapter(r, codes=["ACCOUNT_MISMATCH"], accounts=[404, ACCT], body=fills)
    assert run(r) == jobs.FAILED
    assert (result(r)["code"], result(r)["compared"]) == (BROKER_UNREADABLE, None) and block(r) is None
    assert "ACCOUNT_MISMATCH" in r.pages and r.gw.latches.closed_days() == {}


def test_eodflat_an_account_that_cannot_be_read_is_never_ok(tmp_path: Path) -> None:
    r = armed(tmp_path)
    job_adapter(r, codes=[], accounts=[503], body={})
    assert run(r) == jobs.FAILED and result(r)["code"] == BROKER_UNREADABLE
    assert r.pages.count(BROKER_UNREADABLE) == 1 and block(r) is None


def test_eodflat_an_account_that_cannot_be_read_does_not_hide_what_its_key_holds(tmp_path: Path) -> None:
    r = armed(tmp_path)
    job_adapter(r, codes=[], accounts=[503], body=HELD_ROWS)
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None
    assert r.pages[-2:] == [NOT_FLAT, BROKER_UNREADABLE]


def test_eodflat_an_account_read_at_the_second_try_is_verified_for_the_whole_run(tmp_path: Path) -> None:
    r = armed(tmp_path)
    job_adapter(r, codes=[], accounts=[404, ACCT], body={})
    assert run(r) == jobs.OK and result(r)["code"] == "OK"


@pytest.mark.parametrize(("codes", "accounts"), [(["ACCOUNT_MISMATCH"], [ACCT]), ([], [503])])
def test_eodflat_an_empty_account_that_is_not_known_to_be_ours_closes_no_trade(
    tmp_path: Path, codes: list[str], accounts: list[Any]
) -> None:
    """An entry given up as absent is let go only when our own positions show none of it."""
    r, _ = answered(tmp_path, NO_FUNDS)
    job_adapter(r, codes=codes, accounts=accounts, body={})
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT and block(r) is not None
    assert BROKER_UNREADABLE in r.pages


# ---- one second try of each read ---------------------------------------------------------------------------------
ACCOUNT, POSITIONS, ORDERS, FILLS = "/v2/account", "/v2/positions", "/v2/orders", "/v2/account/activities/FILL"
FOUR = [ACCOUNT, POSITIONS, ORDERS, FILLS]
HANGS = "hangs"


class Wire:
    """The broker's side of a job: every request with its time, and for each path the answers still to come (an HTTP
    status, a response, HANGS: no answer until the call's own limits are over, or an error); then the healthy one."""

    def __init__(self, r: Rig, faults: dict[str, list[Any]], body: dict[str, Any] | None = None) -> None:
        self.r, self.faults, self.body = r, faults, body or {}
        self.asked: list[tuple[str, dt.datetime]] = []
        self.on_ask: Any = lambda _path: None
        key = SecretStr("k" * 20)
        self.b = AlpacaBroker(
            key,
            key,
            Environment.LIVE,
            transport=httpx.MockTransport(self.answer),
            account_check=lambda _n: [],
            monotonic=lambda: r.clock().timestamp(),
        )
        r.b = self.b  # type: ignore[assignment]

    def answer(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.asked.append((path, self.r.clock()))
        self.on_ask(path)
        left = self.faults.get(path, [])
        if left:
            f = left.pop(0)
            if f == HANGS:  # the slowest way to fail: a connection only just made, then no answer
                limits = req.extensions["timeout"]
                self.r.clock.t += dt.timedelta(seconds=limits["connect"] + limits["read"])
                raise httpx.ReadTimeout("hangs")
            if isinstance(f, Exception):
                raise f
            return f if isinstance(f, httpx.Response) else httpx.Response(f)
        return httpx.Response(200, json=ACCT if path == ACCOUNT else self.body.get(path, []))

    def times(self, path: str) -> list[dt.datetime]:
        return [at for p, at in self.asked if p == path]


NO_ANSWER = [
    503,
    500,
    429,
    httpx.Response(429, headers={"retry-after": "60"}),
    httpx.ReadTimeout("x"),
    httpx.ConnectTimeout("x"),
    httpx.ConnectError("x"),
    httpx.ReadError("x"),
    httpx.ProxyError("503 Service Unavailable"),
    httpx.RemoteProtocolError("Server disconnected without sending a response."),
]
NO_ANSWER_IDS = ["503", "500", "429", "429-for-a-minute", "read-timeout", "connect-timeout", "no-connection"]
NO_ANSWER_IDS += ["read-error", "proxy", "disconnected"]


@pytest.mark.parametrize("fault", NO_ANSWER, ids=NO_ANSWER_IDS)
@pytest.mark.parametrize("path", FOUR)
def test_eodflat_a_read_with_no_answer_is_asked_once_more_after_two_seconds(
    tmp_path: Path, path: str, fault: Any
) -> None:
    r = armed(tmp_path)
    w = Wire(r, {path: [fault]})
    before = len(r.pages)
    assert run(r) == jobs.OK
    got = result(r)
    assert (got["code"], got["orphans"]) == ("OK", 0) and r.pages[before:] == [] and block(r) is None
    first, second, *rest = w.times(path)
    assert 2 <= (second - first).total_seconds() < 3
    assert len(rest) == int(path == ACCOUNT)  # the account is read again for the day's figures, as ever


@pytest.mark.parametrize("fault", NO_ANSWER, ids=NO_ANSWER_IDS)
def test_eodflat_no_read_is_asked_a_third_time_and_none_is_refused_for_another_s_fault(
    tmp_path: Path, fault: Any
) -> None:
    """Neither a back-off nor a 429's cool-down of an earlier read keeps a later one from being asked."""
    r = armed(tmp_path)
    w = Wire(r, {p: [fault] * 99 for p in FOUR})
    assert run(r) == jobs.FAILED
    assert [p for p, _ in w.asked] == [ACCOUNT, ACCOUNT, POSITIONS, POSITIONS, ORDERS, ORDERS, FILLS, FILLS]
    assert result(r)["code"] == BROKER_UNREADABLE and block(r) is None
    assert r.pages.count(BROKER_UNREADABLE) == 1 and r.pages.count(UNREADABLE) == 1


@pytest.mark.parametrize(
    "fault",
    [
        401,
        403,
        404,
        422,
        httpx.Response(302, headers={"location": "https://elsewhere.test/"}),
        httpx.Response(200, text="{"),
        httpx.Response(200, json="no list, no object"),
        httpx.Response(200, json=["no object"]),
    ],
    ids=["401", "403", "404", "422", "redirect", "no-json", "wrong-shape", "wrong-row"],
)
@pytest.mark.parametrize("path", FOUR)
def test_eodflat_an_answer_that_refuses_or_is_malformed_is_never_asked_again(
    tmp_path: Path, path: str, fault: Any
) -> None:
    r = armed(tmp_path)
    w = Wire(r, {path: [fault]})
    start = r.clock.t.replace(hour=16, minute=45)
    run(r)
    assert len(w.times(path)) == 1 + int(path == ACCOUNT)  # the account's second read is the one of every run
    assert r.clock.t == start  # nothing was waited for


CALL = 3.05 + 10.0  # one call at its limits: a connection only just made, then an answer only just in time, or none


class Slow(Wire):
    """Every call takes all the time it has. `hung`: the paths whose first call is never answered; `dead`: those
    never answered at all."""

    def __init__(self, r: Rig, *, hung: list[str], dead: list[str]) -> None:
        super().__init__(r, {**{p: [HANGS] for p in hung}, **{p: [HANGS] * 99 for p in dead}})

    def answer(self, req: httpx.Request) -> httpx.Response:
        before = self.r.clock.t
        got = super().answer(req)
        limits = req.extensions["timeout"]
        self.r.clock.t = before + dt.timedelta(seconds=limits["connect"] + limits["read"])
        return got


def took(r: Rig) -> float:
    start = r.clock.t.replace(hour=16, minute=45)
    run(r)
    return (r.clock.t - start).total_seconds()


def each_of_the_first_four_hangs_once(tmp_path: Path, *, dead: list[str]) -> tuple[Rig, Slow]:
    """An absent entry's night: the account, the positions, the open orders and the positions again, each answered
    only at its second try."""
    r, _ = answered(tmp_path, NO_FUNDS)
    w = Slow(r, hung=[ACCOUNT, POSITIONS, ORDERS], dead=dead)
    second_look: list[Any] = [HANGS]
    w.on_ask = lambda path: w.faults[POSITIONS].append(second_look.pop()) if path == ORDERS and second_look else None
    return r, w


FIRST_FOUR = [ACCOUNT, ACCOUNT, POSITIONS, POSITIONS, ORDERS, ORDERS, POSITIONS, POSITIONS]


def test_eodflat_the_slowest_run_is_under_three_minutes(tmp_path: Path) -> None:
    """The longest way through: the first four reads answered at their second try and the others at their first, every
    call at its limits, the cash flows and the option events included. docs/reconcile.md section 2 has the figure."""
    r, w = each_of_the_first_four_hangs_once(tmp_path, dead=[])
    seconds = took(r)
    activities = "/v2/account/activities"
    assert [p for p, _ in w.asked] == [*FIRST_FOUR, FILLS, ACCOUNT, activities, activities]
    assert result(r)["code"] == "OK"
    assert seconds == pytest.approx(4 * (2 * CALL + 2) + 4 * CALL) and round(seconds, 1) == 164.6 and seconds < 180
    doc = (Path(__file__).resolve().parents[2] / "docs" / "reconcile.md").read_text(encoding="utf-8")
    assert "164.6 s" in doc


def test_eodflat_no_second_try_begins_so_late_that_the_run_could_pass_three_minutes(tmp_path: Path) -> None:
    """From the last moment a second try may begin, five calls at their limits still end in time. After it a read is
    asked once: here the fills, which are then not read."""
    assert jobs.EOD_AGAIN_BY_S + 5 * CALL < 180
    r, w = each_of_the_first_four_hangs_once(tmp_path, dead=[FILLS])
    assert took(r) < 180 and result(r)["code"] == BROKER_UNREADABLE
    assert [p for p, _ in w.asked][:9] == [*FIRST_FOUR, FILLS] and len(w.times(FILLS)) == 1


@pytest.mark.parametrize("absent", [False, True], ids=["flat", "absent-entry"])
def test_eodflat_every_read_hanging_twice_is_told_in_time(tmp_path: Path, absent: bool) -> None:
    r = answered(tmp_path, NO_FUNDS)[0] if absent else armed(tmp_path)
    w = Slow(r, hung=[], dead=[*FOUR, "/v2/account/activities"])
    assert took(r) < 180
    assert [len(w.times(p)) for p in FOUR] == [2, 2, 2, 2]
    assert result(r)["code"] == (NOT_FLAT if absent else BROKER_UNREADABLE) and BROKER_UNREADABLE in r.pages


@pytest.mark.parametrize("seconds", [4.9, 6.0, 9.0])
@pytest.mark.parametrize("path", [*FOUR, "all"])
def test_eodflat_a_flat_night_whose_answers_are_slow_is_ok(tmp_path: Path, path: str, seconds: float) -> None:
    r = armed(tmp_path)
    w = Wire(r, {})
    plain = w.answer

    def answer(req: httpx.Request) -> httpx.Response:
        if path in (req.url.path, "all"):
            limit = req.extensions["timeout"]["read"]
            r.clock.t += dt.timedelta(seconds=min(seconds, limit))
            if seconds > limit:
                raise httpx.ReadTimeout("slow")
        return plain(req)

    w.b._c = httpx.Client(base_url=w.b.base, transport=httpx.MockTransport(answer), timeout=w.b._c.timeout)
    assert run(r) == jobs.OK and result(r)["code"] == "OK"
    assert len(w.asked) == 7  # each once, the account twice as ever, the cash flows and the option events


def test_eodflat_every_read_that_times_out_twice_is_asked_twice_and_in_time(tmp_path: Path) -> None:
    """The host answers the connection at once and then says nothing: every second try is made, and the run is over
    well within three minutes."""
    r = armed(tmp_path)
    w = Wire(r, {p: [httpx.ReadTimeout("x")] * 99 for p in FOUR})
    limits: list[float] = []

    def hang(_path: str) -> None:
        r.clock.t += dt.timedelta(seconds=limits[0])

    plain = w.answer

    def answer(req: httpx.Request) -> httpx.Response:
        limits[:] = [req.extensions["timeout"]["read"]]
        return plain(req)

    w.on_ask = hang
    w.b._c = httpx.Client(base_url=w.b.base, transport=httpx.MockTransport(answer), timeout=w.b._c.timeout)
    start = r.clock.t.replace(hour=16, minute=45)
    assert run(r) == jobs.FAILED
    assert [len(w.times(p)) for p in FOUR] == [2, 2, 2, 2]
    assert (r.clock.t - start).total_seconds() == 4 * (2 * 10 + 2)


def test_eodflat_what_the_second_try_shows_is_blocked_and_told_before_the_fills_are_asked(tmp_path: Path) -> None:
    r = armed(tmp_path)
    w = Wire(r, {ACCOUNT: [503], POSITIONS: [503], FILLS: [503, 503]}, {POSITIONS: [ROW]})
    seen: list[bool] = []
    w.on_ask = lambda path: seen.append(block(r) is not None and NOT_FLAT in r.pages) if path == FILLS else None
    assert run(r) == jobs.REFUSED
    assert seen == [True, True] and result(r)["code"] == NOT_FLAT
    assert r.pages[-2:] == [NOT_FLAT, BROKER_UNREADABLE]
    assert len(w.times(ACCOUNT)) == 2  # not a third time: the fills were not read


def test_eodflat_open_orders_that_fail_twice_leave_a_refused_entry_open_before_the_fills(tmp_path: Path) -> None:
    r, _ = answered(tmp_path, NO_FUNDS)
    w = Wire(r, {ORDERS: [503, 503]})
    seen: list[bool] = []
    w.on_ask = lambda path: seen.append(block(r) is not None and NOT_FLAT in r.pages) if path == FILLS else None
    assert run(r) == jobs.REFUSED and result(r)["code"] == NOT_FLAT
    assert seen == [True] and len(w.times(ORDERS)) == 2


def test_eodflat_every_read_of_the_run_has_the_usual_time_to_answer(tmp_path: Path) -> None:
    """And a 429 before them does not keep the cash flows and the option events, which have one try, unsent."""
    r = armed(tmp_path)
    w = Wire(r, {POSITIONS: [httpx.Response(429, headers={"retry-after": "60"})]})
    limits: dict[str, set[float]] = {}
    w.b._c.event_hooks = {
        "request": [lambda q: limits.setdefault(q.url.path, set()).add(q.extensions["timeout"]["read"])]
    }
    assert run(r) == jobs.OK
    assert limits == {p: {10.0} for p in [*FOUR, "/v2/account/activities"]}
    assert len(w.times("/v2/account/activities")) == 2 and "EOD_CASH_FLOWS_UNREADABLE" not in r.pages


def test_eodflat_the_serving_gateway_s_reads_keep_their_back_off_and_their_limits(tmp_path: Path) -> None:
    """Only the end-of-day run asks this way, and only while it runs."""
    r = armed(tmp_path)
    w = Wire(r, {POSITIONS: [503]})
    assert run(r) == jobs.OK
    limits: list[Any] = []
    w.faults = {POSITIONS: [503]}
    w.b._c.event_hooks = {"request": [lambda q: limits.append(q.extensions["timeout"])]}
    asked = len(w.asked)
    for _ in range(2):
        with pytest.raises(TransportError):
            w.b.positions()
    assert len(w.asked) == asked + 1  # the second was not sent: it backs off
    assert (limits[0]["connect"], limits[0]["read"]) == (3.05, 10.0)


# ---- the block ---------------------------------------------------------------------------------------------------
def test_eodflat_the_not_flat_block_names_the_date_and_its_own_code_and_no_mismatch(tmp_path: Path) -> None:
    eod.write_not_flat_block(tmp_path, dt.date(2026, 12, 22))
    assert json.loads((tmp_path / "reconcile_block.json").read_text()) == {
        "date": DAY,
        "mismatches": 0,
        "code": "EOD_NOT_FLAT",
    }
    assert eod.blocked(tmp_path) is True


def test_eodflat_a_block_already_there_is_left_as_the_owner_will_find_it(tmp_path: Path) -> None:
    r = armed(tmp_path)
    earlier = eod.EodResult(dt.date(2026, 12, 21), ["o1", "o2"])
    eod.write_block(r.data, earlier)  # the night before's mismatch, not yet looked at
    hold_a_contract(r)
    assert run(r) == jobs.REFUSED
    assert result(r)["code"] == NOT_FLAT and r.pages.count(NOT_FLAT) == 1
    assert block(r) == {"date": "2026-12-21", "mismatches": 2, "code": "RECONCILE_MISMATCH"}


def test_eodflat_a_delivery_is_protected_and_closed_for_the_owner_while_the_block_stands(tmp_path: Path) -> None:
    """The block refuses an arming, never the stop of what is held nor the close the owner asks for."""
    r = armed(tmp_path)
    r.b.nta = [{"type": "OPEXC", "symbol": CONTRACT, "qty": "-1"}, {"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    r.b.pos["ABC"] = [100, D(20), AssetClass.STOCK]
    assert run(r) == jobs.REFUSED and block(r) is not None
    (did,) = deliveries.load(r.data)
    r.build()
    r.clock.t = NEXT_SESSION
    r.arm()
    assert not r.gw.armed() and "RECONCILE_BLOCK" in r.gw.arm_refused
    r.quotes.set("ABC", "19.00", "19.02")
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert not r.gw.armed() and [(s.type, s.qty) for s in r.b.resting_stops("ABC")] == [("stop", 100)]
    r.close_requests = [{"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": did, "qty": 40, "ts": "x"}]
    for _ in range(4):
        r.gw.poll()
        r.clock.sleep(11)
        r.beat()
    assert not r.gw.armed() and r.b.held_qty("ABC") == 60


# ---- everything else the run does --------------------------------------------------------------------------------
def _unreadable(r: Rig) -> None:
    no_positions_read(r, TransportError("down"))


@pytest.mark.parametrize(
    ("case", "code", "exit_code"),
    [(_held, NOT_FLAT, jobs.REFUSED), (_active_only, NOT_FLAT, jobs.REFUSED), (_unreadable, UNREADABLE, jobs.FAILED)],
    ids=["held", "active", "unreadable"],
)
def test_eodflat_the_rest_of_the_run_is_still_done(tmp_path: Path, case: Any, code: str, exit_code: int) -> None:
    r = armed(tmp_path)
    case(r)
    r.b.equity += D(30)
    r.b.flows = D(10)  # a deposit is not the day's result
    r.b.nta = [{"type": "OPEXC", "symbol": CONTRACT, "qty": "-1"}, {"type": "OPTRD", "symbol": "ABC", "qty": "100"}]
    stranger = BrokerOrder("b-x1", "other-1", "XYZ", "buy", 1, 0, "limit", D(1), None, "day", "new")
    ours = r.b.open_orders()
    r.b.open_orders = lambda: [*ours, stranger]  # type: ignore[method-assign]
    assert run(r) == exit_code
    got = result(r)
    assert (got["code"], got["orphans"]) == (code, 1)
    assert r.gw.latches.closed_days() == {DAY: "20"}  # the day's result for the week latch, less the cash flow
    (d,) = deliveries.load(r.data).values()
    assert (d["date"], d["qty"], d["kind"]) == (DAY, 100, "exercise") and "OPTION_DELIVERY" in r.pages
