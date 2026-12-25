"""S4f: what c6ae8a1..f61dea6 may have made longer: one failed closing read; one view with a lot too many."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from unit.test_t1_t2_exit_and_restart import ENGINE, option_entry, polls
from unit.test_two_stops import Watched, resting


def _open(tmp: Path) -> Any:
    r = Rig(tmp)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    return r, option_entry(r, 1)


@pytest.mark.parametrize("why", ["none", "http 503", "RATE_BUDGET"])
def test_f1_one_closing_read_fails(tmp_path: Path, why: str) -> None:
    """No routine call for 90 s. Kill 3 is asked after 20 s with every other answer good. `why`: the first closing read's failure."""
    r, t = _open(tmp_path)
    plain, n = r.b.closing_reads, [0]

    def closing() -> Any:
        n[0] += 1
        if n[0] == 1 and why != "none":
            raise TransportError(why)
        return plain()

    def no_view() -> Any:
        raise TransportError("RATE_BUDGET")

    whole = r.b.account
    r.b.account, r.b.closing_reads = no_view, closing
    start = r.clock()
    polls(r, 31, every=2.0)
    r.kill(int(KillState.FLATTEN), ENGINE)
    r.fill_sells_when_sleeping(OCC)
    polls(r, 60, every=2.0, until=lambda: r.b.held_qty(OCC) == 0)
    took = (r.clock() - start).total_seconds()
    print(f"\nF1 first closing read fails: {why}: kill 3 asked at 32 s, flat {r.b.held_qty(OCC) == 0} at {took} s, closing reads {n[0]}")
    r.b.account = whole


@pytest.mark.parametrize("ids", [504, 404])
@pytest.mark.parametrize("extra", [0, 1])
@pytest.mark.parametrize("lst", [504, "no_newest"])
def test_f2_one_view_showed_a_lot_too_many(tmp_path: Path, lst: Any, extra: int, ids: int) -> None:
    """One view, with the stop still listed, shows `extra` lots too many (a sale or a buy the books and the account do
    not show in the same moment). Then the broker ends the stop unsold and nothing but the views tells, for 180 s."""
    r, t = _open(tmp_path)
    plain, more = r.b.positions, [extra]
    r.b.positions = lambda: [replace(p, qty=p.qty + more[0], qty_available=p.qty_available + more[0]) for p in plain()]
    polls(r, 2, every=2.0)
    more[0] = 0
    polls(r, 4, every=2.0)
    net, w, own = RealReads(r), Watched(r, True), t.stop_broker_id
    net.dead = lambda kind, key: (kind in ("id", "cid") and ids == 504) or (kind == "list" and lst == 504)

    def change(kind: str, key: str, body: Any) -> Any:
        if kind in ("id", "cid") and ids == 404:
            return None
        return [x for x in body if x["id"] != own] if kind == "list" else body

    net.change = change
    r.pages.clear()
    r.b._cancel_now(r.b.orders[own])
    took = polls(r, 180, every=2.0, until=lambda: resting(r) == [1])
    print(f"\nF2 {extra} too many in one view, lookups {ids}, list {lst}: stop again {'after ' + str(took) + ' s' if resting(r) == [1] else 'NOT in ' + str(took) + ' s'} over {w.over} pages {sorted({p for p in r.pages if '_T' not in p})}")
