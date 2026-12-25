"""ST-1: the standing stops' closers never take a stop away that they cannot follow with a sell.

A closer cancels a trade's stop only when what is left of the poll holds the cancel, its confirmation and the sell, at
the speed the broker has shown; otherwise the stop rests on and that trade is the first at the next poll, which gives
it the time it needs. Once a cancel is out the closer goes on with that trade at every poll. The broker here takes time
over every read and every cancel, and nobody buys: what is watched is how long lots are held with nothing working.
"""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from doubles.night import (
    ENGINES,
    Lots,
    PatientRig,
    latched,
    run,
    sells,
    slow_broker,
)
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
CONTRACTS = ("ABC261204C00020000", "ABC261204C00021000", "ABC261204C00022000", "ABC261204C00023000")
SPEEDS = [(0.1, 0.3), (0.1, 2.5), (1.8, 0.3), (1.8, 2.5)]  # a read, a cancel, in seconds; the first is ordinary


def _bought(r: PatientRig, n: int) -> list[Trade]:
    out = []
    for occ in CONTRACTS[:n]:
        r.clock.sleep(1)
        r.quotes.set(occ, "1.95", "2.05")
        doc = r.intent(engine=ENGINE, option=True, occ=occ, qty=1, limit=2.0, stop=1.5, max_loss=300)
        res = r.submit(doc)
        assert res.status == "accepted", res.codes
        out.append(r.trade(doc))
        r.b.fill(out[-1].entry_cid, "2.00")
    return out


def _late(tmp_path: Path, n: int) -> tuple[PatientRig, list[Trade]]:
    """`n` contracts filled, and no poll for 65 s: every first stop is late."""
    r = PatientRig(tmp_path)
    r.arm()
    trades = _bought(r, n)
    r.clock.sleep(65)
    return r, trades


def _silent(tmp_path: Path, n: int) -> tuple[PatientRig, list[Trade]]:
    """`n` contracts under their stops, and their engine is about to have been silent for ten minutes."""
    r = PatientRig(tmp_path)
    r.arm()
    trades = _bought(r, n)
    run(r, 10)
    run(r, 580, every=20, beat=("gap_hunter",))
    assert not latched(r, "engine_silent") and not any(sells(r, t.symbol) for t in trades)
    return r, trades


@pytest.mark.parametrize("n", [1, 2, 4])
@pytest.mark.parametrize(("read", "cancel"), SPEEDS)
@pytest.mark.parametrize("why", ["late", "silent"])
def test_st1_every_trade_gets_its_sell_and_no_lot_is_left_bare(
    tmp_path: Path, why: str, read: float, cancel: float, n: int
) -> None:
    r, trades = _late(tmp_path, n) if why == "late" else _silent(tmp_path, n)
    slow_broker(r, read=read, cancel=cancel)
    beat = ENGINES if why == "late" else ("gap_hunter",)
    lots = Lots(r)
    run(r, 325, every=2, beat=beat)
    print(f"BARE {why} n={n} read={read} cancel={cancel}: {[round(lots.bare.get(t.symbol, 0.0), 1) for t in trades]}")
    print(f"SELLS {[len(sells(r, t.symbol)) for t in trades]}")
    assert latched(r, "unprotected" if why == "late" else "engine_silent")
    assert all(sells(r, t.symbol) for t in trades)  # nobody starves another
    assert not lots.oversold
    longest = max(lots.bare.values(), default=0.0)
    assert longest <= (10.0 if (read, cancel) == SPEEDS[0] else 12.0)


def test_st1_a_stop_is_not_cancelled_with_too_little_of_the_poll_left_and_goes_first_at_the_next(
    tmp_path: Path,
) -> None:
    r, (first, second) = _late(tmp_path, 2)
    asked = slow_broker(r, read=0.1, cancel=0.3)
    run(r, 2)
    stops = {t.symbol: [x.id for x in r.b.resting_stops(t.symbol)] for t in (first, second)}
    assert len(sells(r, first.symbol)) == 1 and not stops[first.symbol]
    # the first one's sell took the poll's time: the second keeps its stop, and nothing asked for it to go
    assert not sells(r, second.symbol) and len(stops[second.symbol]) == 1
    assert stops[second.symbol][0] not in [oid for _, oid in asked]
    run(r, 2)
    assert len(sells(r, second.symbol)) == 1


def test_st1_once_its_cancel_is_out_a_trade_is_closed_on_at_every_poll(tmp_path: Path) -> None:
    """The first cancel this process ever asks takes far longer than any broker was seen to take."""
    r, (t,) = _late(tmp_path, 1)
    asked = slow_broker(r, read=0.1, cancel=9.0)
    lots = Lots(r)
    run(r, 25, every=2)
    assert len(asked) >= 1 and len(sells(r, t.symbol)) >= 1  # not a minute later
    assert not lots.oversold and lots.bare.get(t.symbol, 0.0) <= 5.0


def test_st1_the_minute_between_two_finished_tries_of_a_late_trade_stands(tmp_path: Path) -> None:
    r, (t,) = _late(tmp_path, 1)
    slow_broker(r, read=0.1, cancel=0.3)
    run(r, 300, every=2)
    at = [x.submitted_at for x in sells(r, t.symbol) if x.submitted_at is not None]
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(at)]
    assert 4 <= len(at) <= 6 and all(60 <= g <= 70 for g in gaps)
