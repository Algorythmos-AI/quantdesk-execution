"""FW-1: the flat view is written only from a view that was read whole. A row of the positions or of the open orders
that says nothing (no object, no quantity that reads as a number, no client order id) is not "nothing held": the file
is not renewed, grows old, and the host refuses to ask for an arming (infra, `qd-arm-decide`: `stale` or `missing`).

The rows come through the real adapter; everything else is the double's."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC
from quantdesk_execution.auto_arm import flat_view
from quantdesk_execution.broker.base import TransportError
from unit.test_auto_arm_flat_view import FRESH_S, POLL_S, Desk
from unit.test_eod_not_flat import ROW, orders_answer, positions_answer

NO_QTY = {k: v for k, v in ROW.items() if k != "qty"}
SAYS_NOTHING = [
    pytest.param(None, id="null"),
    pytest.param("x", id="text"),
    pytest.param({}, id="empty"),
    pytest.param(NO_QTY, id="no-quantity"),
    pytest.param({**ROW, "qty": None}, id="quantity-null"),
    pytest.param({**ROW, "qty": "abc"}, id="quantity-text"),
    pytest.param({**ROW, "qty": "NaN"}, id="quantity-nan"),
]
ORDER = {"id": "b-1", "client_order_id": "c-1", "symbol": OCC, "side": "buy", "qty": "1", "status": "new"}
BAD_ORDERS = [
    pytest.param(None, id="null"),
    pytest.param("x", id="text"),
    pytest.param({}, id="empty"),
    pytest.param({**ORDER, "client_order_id": None, "status": "filled"}, id="over-without-an-id"),
]


def refused_for_good(d: Desk, before: bytes) -> None:
    """The file stays as it was, to the byte, until the reader finds it too old."""
    d.poll(3)
    assert d.path.read_bytes() == before and d.age() == 3 * POLL_S
    d.poll(FRESH_S // POLL_S - 2)
    assert d.path.read_bytes() == before and not d.green()


# ---- positions ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("row", SAYS_NOTHING)
def test_fw1_a_position_row_that_says_nothing_is_not_a_flat_account(tmp_path: Path, row: Any) -> None:
    d = Desk(tmp_path)
    d.poll()
    before = d.path.read_bytes()
    positions_answer(d, [row])
    refused_for_good(d, before)
    positions_answer(d, [])  # the way back: the next whole view writes again
    d.poll()
    assert d.age() == 0 and d.green()


@pytest.mark.parametrize("bad_first", [True, False])
@pytest.mark.parametrize("qty", ["0", "1"])
def test_fw1_one_good_row_does_not_vouch_for_a_bad_one(tmp_path: Path, qty: str, bad_first: bool) -> None:
    d = Desk(tmp_path)
    d.poll()
    before = d.path.read_bytes()
    good = {**ROW, "qty": qty}
    positions_answer(d, [None, good] if bad_first else [good, None])
    refused_for_good(d, before)


@pytest.mark.parametrize("qty", ["0.5", "-0.5", "0.0001"])
def test_fw1_a_part_of_a_share_is_a_position(tmp_path: Path, qty: str) -> None:
    """It was read, and it is held: `not flat`, under the time of the read, as the end-of-day job judges it."""
    d = Desk(tmp_path)
    positions_answer(d, [{**ROW, "symbol": "ABC", "qty": qty, "asset_class": "us_equity"}])
    d.poll()
    assert d.age() == 0 and d.doc()["positions"] == 1 and not d.green()


@pytest.mark.parametrize("second", ["0", "2"])
def test_fw1_two_rows_of_one_symbol_are_not_a_whole_read(tmp_path: Path, second: str) -> None:
    """The gateway keeps one row a symbol, the last: a held one before it must not be lost for the count."""
    d = Desk(tmp_path)
    d.poll()
    before = d.path.read_bytes()
    positions_answer(d, [ROW, {**ROW, "qty": second}])
    refused_for_good(d, before)


def test_fw1_rows_of_quantity_zero_leave_the_account_flat(tmp_path: Path) -> None:
    """A harmless row stops no night: the broker may list a position just closed with a quantity of zero."""
    d = Desk(tmp_path)
    positions_answer(d, [{**ROW, "qty": "0"}, {**ROW, "symbol": "ABC", "qty": "0.000", "asset_class": "us_equity"}])
    d.poll()
    assert d.age() == 0 and d.green()


# ---- open orders ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("beside", [[], [ORDER]], ids=["alone", "beside-a-good-one"])
@pytest.mark.parametrize("row", BAD_ORDERS)
def test_fw1_an_order_row_that_says_nothing_is_not_no_working_order(
    tmp_path: Path, row: Any, beside: list[Any]
) -> None:
    d = Desk(tmp_path)
    d.poll()
    before = d.path.read_bytes()
    orders_answer(d, [*beside, row])
    refused_for_good(d, before)
    orders_answer(d, [])
    d.poll()
    assert d.age() == 0 and d.green()


# ---- a process that has written nothing -----------------------------------------------------------------------------
def test_fw1_a_first_view_not_read_whole_writes_no_file(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    positions_answer(d, [None])
    d.poll(3)
    assert d.gw.last_view is not None and not d.path.exists()  # the host: `missing`


def test_fw1_the_file_of_an_earlier_process_is_left_to_age(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    d.poll()
    before = d.path.read_bytes()
    d.restart()
    d.serve()
    positions_answer(d, [{}])
    refused_for_good(d, before)


# ---- the reads for the closes ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("which", ["positions", "orders"])
def test_fw1_the_reads_for_the_closes_are_judged_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """With a trade open and the account read failing, `_closing_view` gives the orders and the positions."""
    d = Desk(tmp_path)
    d.arm()
    d.quotes.set("ABC", "19.98", "20.00")
    doc = d.intent()
    assert d.submit(doc).status == "accepted"
    d.poll()
    d.b.fill(d.trade(doc).entry_cid, "20.00")
    d.poll(2)
    whole, held = d.b.closing_reads, d.gw._positions_at
    before = d.path.read_bytes()

    def down() -> Any:
        raise TransportError("read timeout")

    def one_bad() -> Any:
        orders, rows = whole()
        bad = type("Rows", (list,), {"malformed": 1})
        rows = [replace(p, broker_qty=Decimal(p.qty)) for p in rows]  # our own row was read
        return (orders, bad(rows)) if which == "positions" else (bad(orders), rows)

    monkeypatch.setattr(d.b, "account", down)
    monkeypatch.setattr(d.b, "closing_reads", one_bad)
    d.poll(20)
    assert held is not None and d.gw._positions_at is not None and d.gw._positions_at > held  # they were read
    assert d.path.read_bytes() == before
    monkeypatch.setattr(d.b, "closing_reads", whole)
    d.poll(20)
    assert d.path.read_bytes() != before and d.doc()["positions"] == 1


# ---- nothing else looks at it ---------------------------------------------------------------------------------------
def test_fw1_the_mark_is_for_the_flat_view_alone() -> None:
    src = Path(flat_view.__file__).parents[1]
    readers = {
        p.relative_to(src).as_posix(): n
        for p in src.rglob("*.py")
        if (n := p.read_text(encoding="utf-8").count("_view_whole"))
    }
    assert readers == {"gateway.py": 3, "auto_arm/flat_view.py": 1}  # its first value and the two views that set it
