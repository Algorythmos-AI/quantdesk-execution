"""The order list said a sell ended, and nothing else could be read. Its row may be wrong about the fill (LO-8): the sell
is read once more by its own id when lookups answer again, and what it says then is booked."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade
from unit.test_t1_t2_exit_and_restart import exit_intent, is_sell, opened, polls, sells_sent


def _told(tmp_path: Path, really_sold: bool) -> tuple[Rig, Trade, RealReads]:
    """The sell ends; every lookup by id is dead; the list shows it cancelled with nothing filled."""
    r, t = opened(tmp_path)
    net = RealReads(r)

    def dead_from_here(req: Any) -> None:
        if is_sell(req):
            net.dead = lambda kind, key: kind in ("id", "cid")

    r.b.on_place.append(dead_from_here)
    r.submit(exit_intent(r))
    r.b.on_place.clear()
    (sell,) = sells_sent(r)
    if really_sold:
        sell.status = "new"
        r.b.fill(sell.id, "1.90")

        def wrong(kind: str, key: str, body: Any) -> Any:
            if kind != "list":
                return body
            none = {"status": "canceled", "filled_qty": "0", "filled_avg_price": None}
            return [x | none if x["id"] == sell.id else x for x in body]

        net.change = wrong
    polls(r, 60, every=2.0)
    assert t.held == 1
    return r, t, net


def test_lo8_a_fill_the_list_did_not_show_is_booked_when_the_sell_can_be_read_again(tmp_path: Path) -> None:
    r, t, net = _told(tmp_path, True)
    net.dead = lambda kind, key: False
    assert polls(r, 60, until=lambda: t.state == "closed", every=2.0) <= 40
    polls(r, 10, every=2.0)
    assert t.held == 0 and r.b.held_qty(OCC) == 0
    assert [x for x in r.b.working(OCC) if x.side == "sell"] == []


@pytest.mark.parametrize("comes_back", [True, False])
def test_lo8_a_sell_that_ended_as_the_list_said_is_read_once_more_and_no_more(tmp_path: Path, comes_back: bool) -> None:
    r, t, net = _told(tmp_path, False)
    (sell,) = sells_sent(r)
    if comes_back:
        net.dead = lambda kind, key: False
    n = len(net.calls)
    polls(r, 600, every=2.0)
    asked = [c for c in net.calls[n:] if c[1] == "id" and c[2] == sell.id]
    assert len(asked) == 1 if comes_back else 5 <= len(asked) <= 25
    assert t.held == 1 and [x.qty for x in r.b.resting_stops(OCC)] == [1]
