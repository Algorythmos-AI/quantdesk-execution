"""T3x, where the mark comes from: `broker_mark` is the broker's own price for the position, exactly as its positions
read gave it, and `broker_mark_at` is the time of that read.

It is never the gateway's other mark (`Gateway._mark`, the snapshot's `mark_price`): that one is the middle of a
market-data quote under the quote's time, kept in memory and clamped at zero. So here every case holds both prices
at once, and they differ: the quote's middle is 2.00 throughout.

- a price the broker did not give (absent, not a number, negative) is null with a null time: never a clamp, never a
  zero standing in, never the quote's middle;
- a real price is given as it is with the read's time, and a real zero is passed on as zero;
- the quote's mark never appears in the engine-state answer, with or without a broker price.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import to_utc_iso

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.alpaca import parse_position
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
QUOTE_MID = 2.0  # bid 1.95, ask 2.05


def _held(tmp_path: Path) -> tuple[Rig, Trade]:
    """Armed, with an option position whose stop rests, and a quote for its contract (bid 1.95, ask 2.05)."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    r.gw.poll()
    assert r.pages == [] and r.gw.armed() and r.gw.reconcile_clean
    return r, t


def _read(r: Rig, mark: Decimal | None) -> dt.datetime:
    """One more broker read, five seconds later, in which the broker gives `mark` for the position. Its time."""
    r.b.marks[OCC] = mark  # type: ignore[assignment]  # None: the broker's row has no current price
    r.clock.t += dt.timedelta(seconds=5)
    read_at = r.clock()
    r.gw.poll()
    r.clock.t += dt.timedelta(seconds=3)  # the engine asks three seconds after the read
    return read_at


def _position(r: Rig) -> dict[str, Any]:
    (pos,) = r.gw.engine_state(ENGINE)["positions"]
    return dict(pos)


def _quote_mark(r: Rig, t: Trade) -> dict[str, Any]:
    """The other mark, as the snapshot publishes it, once the gateway has used a quote for the trade: it is there,
    and it is the quote's middle under the quote's time."""
    assert r.oms._quote(t) is not None
    m = r.gw._mark(t.trade_id)
    assert m["mark_price"] == QUOTE_MID and m["mark_at"] is not None
    return m


# ---- a price the broker did not give: null and null ----------------------------------------------------------------
@pytest.mark.parametrize(
    "given",
    [None, Decimal("NaN"), Decimal("Infinity"), Decimal("-0.01")],
    ids=["absent", "not_a_number", "infinite", "negative"],
)
def test_t3x_a_price_the_broker_did_not_give_is_null_with_a_null_time_never_a_stand_in(
    tmp_path: Path, given: Decimal | None
) -> None:
    r, t = _held(tmp_path)
    _read(r, Decimal("2.35"))  # an earlier read did give one: it is not kept under the later read
    _read(r, given)
    _quote_mark(r, t)  # a quote's middle is at hand the whole time, and is not used
    pos = _position(r)
    assert (pos["broker_mark"], pos["broker_mark_at"]) == (None, None)


@pytest.mark.parametrize("given", ["1E+400", "9.9E+308", "1E+309"])
def test_t3x_a_price_too_large_for_a_number_of_the_answer_is_no_mark_never_infinity(tmp_path: Path, given: str) -> None:
    """G-3. A decimal can be finite and still too large for the number the answer carries (a float): 1E+400 left as
    `Infinity`, which is not JSON, so an engine's parser may refuse the whole state. It is no mark: both null."""
    r, t = _held(tmp_path)
    _read(r, Decimal("2.35"))
    _read(r, Decimal(given))
    assert r.gw.positions[OCC].current_price == Decimal(given)  # the broker's row did carry it, and it is finite
    _quote_mark(r, t)
    st = r.gw.engine_state(ENGINE)
    (pos,) = st["positions"]
    assert (pos["broker_mark"], pos["broker_mark_at"]) == (None, None)
    json.dumps(st, allow_nan=False)  # the whole answer is strict JSON


def test_t3x_the_largest_price_a_number_can_carry_is_still_given(tmp_path: Path) -> None:
    r, _ = _held(tmp_path)
    read_at = _read(r, Decimal("1E+308"))
    st = r.gw.engine_state(ENGINE)
    (pos,) = st["positions"]
    assert (pos["broker_mark"], pos["broker_mark_at"]) == (1e308, to_utc_iso(read_at))
    json.dumps(st, allow_nan=False)


# ---- a real price: as the broker gave it, with the time of that read -----------------------------------------------
@pytest.mark.parametrize("given", ["2.35", "0.01", "1234.5"])
def test_t3x_a_real_price_is_given_as_the_broker_gave_it_with_the_time_of_that_read(tmp_path: Path, given: str) -> None:
    r, t = _held(tmp_path)
    read_at = _read(r, Decimal(given))
    assert r.gw.positions[OCC].current_price == Decimal(given)
    quote = _quote_mark(r, t)
    pos = _position(r)
    assert isinstance(pos["broker_mark"], float) and pos["broker_mark"] == float(given) != quote["mark_price"]
    assert pos["broker_mark_at"] == to_utc_iso(read_at) != quote["mark_at"]  # the read's time, not the quote's
    assert pos["broker_mark_at"] != r.gw.engine_state(ENGINE)["as_of"]  # and not the answer's


def test_t3x_a_real_zero_from_the_broker_is_passed_on_as_zero(tmp_path: Path) -> None:
    """Zero is a price the broker may give (a contract with no value left). It is not "no price"."""
    r, t = _held(tmp_path)
    read_at = _read(r, Decimal("0"))
    _quote_mark(r, t)
    pos = _position(r)
    assert pos["broker_mark"] == 0.0 and isinstance(pos["broker_mark"], float)
    assert pos["broker_mark_at"] == to_utc_iso(read_at)


def test_t3x_the_time_is_when_the_positions_read_came_back_not_the_end_of_a_view_with_a_slow_clock_read(
    tmp_path: Path,
) -> None:
    """The view reads the broker clock after the positions, every 30 s, and that read may take as long as any. The
    mark's time is taken before it: a slow clock read never makes the price look younger than it is."""
    r, _ = _held(tmp_path)
    real, took = r.b.clock, dt.timedelta(seconds=8)

    def slow_clock() -> Any:
        r.clock.t += took  # the broker takes eight seconds to answer the clock read
        return real()

    r.b.marks[OCC] = Decimal("2.35")
    r.clock.t += dt.timedelta(seconds=31)  # the clock read is due again
    positions_back = r.clock()
    r.b.clock = slow_clock  # type: ignore[method-assign]
    r.gw.poll()
    r.b.clock = real  # type: ignore[method-assign]
    st = r.gw.engine_state(ENGINE)
    (pos,) = st["positions"]
    assert st["reconcile"]["as_of"] == to_utc_iso(positions_back + took)  # the view was whole eight seconds later
    assert (pos["broker_mark"], pos["broker_mark_at"]) == (2.35, to_utc_iso(positions_back))


# ---- the quote's mark never appears in the engine-state answer -----------------------------------------------------
def test_t3x_the_quotes_mark_never_appears_in_the_engine_state_answer(tmp_path: Path) -> None:
    r, t = _held(tmp_path)
    read_at = _read(r, Decimal("2.35"))
    quote = _quote_mark(r, t)
    pos = _position(r)
    assert "mark_price" not in pos and "mark_at" not in pos
    assert (pos["broker_mark"], pos["broker_mark_at"]) == (2.35, to_utc_iso(read_at))  # the broker's, not 2.00
    assert quote["mark_price"] != pos["broker_mark"] and quote["mark_at"] not in pos.values()


def test_t3x_the_brokers_mark_is_given_when_the_gateway_holds_no_quote_mark_at_all(tmp_path: Path) -> None:
    """The case the field is for: quotes are missing, so `_mark` has nothing, and the broker's price is still told."""
    r, t = _held(tmp_path)
    read_at = _read(r, Decimal("2.35"))
    assert r.gw._mark(t.trade_id) == {"mark_price": None, "mark_at": None}  # no quote was used for the trade
    pos = _position(r)
    assert (pos["broker_mark"], pos["broker_mark_at"]) == (2.35, to_utc_iso(read_at))


# ---- the adapter: the broker's row, as it is ------------------------------------------------------------------------
ROW = {"symbol": OCC, "qty": "1", "qty_available": "1", "avg_entry_price": "2.00", "asset_class": "us_option"}


@pytest.mark.parametrize("row", [{}, {"current_price": None}, {"current_price": ""}, {"current_price": "n/a"}])
def test_t3x_a_positions_row_with_no_usable_current_price_is_read_as_no_price(row: dict[str, Any]) -> None:
    assert parse_position({**ROW, **row}).current_price is None  # not zero, and not the average entry price


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity"])
def test_t3x_a_current_price_that_is_not_a_number_is_read_as_no_price(raw: str) -> None:
    assert parse_position({**ROW, "current_price": raw}).current_price is None


@pytest.mark.parametrize("raw", ["2.35", "0", "0.00"])
def test_t3x_a_current_price_the_broker_gave_is_read_exactly(raw: str) -> None:
    got = parse_position({**ROW, "current_price": raw}).current_price
    assert got is not None and got == Decimal(raw) and str(got) == raw
