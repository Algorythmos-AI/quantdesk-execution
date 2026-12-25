"""Joined: the lease store is lost while an engine is silent. The database rule leaves a trade to the close the gateway
has begun by itself (`Gateway._own_close_due`), and a silent engine's close is one (`StandingStops.closes`). So the
trade is that close's alone: it ends closed, or under its stop, and is never left to nobody."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC
from quantdesk_execution.kill.controller import Heartbeats
from unit.test_database_lost import WINDOW_S, Sim

SILENT = "options_clone"


def silent_at(tmp_path: Path, age: float, *, lots: int = 1, call_s: float = 0.2) -> Sim:
    """The store is lost, and the trade's engine has been silent for `engine_silent_s` when the outage is `age` old
    (below 0: before it). The other engine beats. The heartbeats and the standing stops are on the rig's clock."""
    s = Sim(tmp_path, lots=lots, call_s=call_s)

    def clock() -> float:
        return s.r.clock().timestamp()

    s.r.gw.hb = s.r.gw.kill.hb = Heartbeats(s.r.gw.lim.heartbeat_max_s, monotonic=clock)
    s.r.gw.standing._started, s.r.gw.standing._session_since = clock() - 10_000, clock() - 10_000
    s.r.beat()
    s.r.gw.poll()
    s.r.clock.t = s.r.clock.t.replace(microsecond=0)
    begins = s.r.clock().timestamp()
    s.r.beat = lambda: s.r.gw.heartbeat("gap_hunter")  # type: ignore[method-assign]
    s.lose()
    # the outage's age is counted from the last good renewal; the engine's last heartbeat is put where it must be
    s.r.gw.hb._last[SILENT] = s.store.good_at + age - s.r.gw.lim.engine_silent_s
    assert begins <= s.store.good_at
    return s


def held_exit(s: Sim) -> Any:
    """The engine's exit, posted past the cut-off: held, to be carried out once the store is back."""
    ask = s.r.intent("exit", engine=SILENT, option=True, qty=1, limit=1.9, stop=None, reason="TIME")
    got = s.r.submit(ask)
    assert got.status == "accepted" and "held" in got.detail, got
    return ask


def test_joined_an_exit_held_over_an_outage_does_not_go_out_in_front_of_a_silent_engine_s_close(tmp_path: Path) -> None:
    s = silent_at(tmp_path, 95)
    s.run(80)
    ask = held_exit(s)
    s.run(96)
    assert s.stop_rests()
    s.store.down = False
    s.log.clear()
    s.run_for(30)
    assert s.sent("place", "limit")
    assert s.r.gw._exit_sells(ask["intent_id"]) == []  # the exit's old limit is not what is sold at
    assert s.t.exit_reason == "ENGINE_SILENT"


@pytest.mark.parametrize("fills", [True, False], ids=["bought", "nobody buys"])
@pytest.mark.parametrize("call_s", [0.2, 1.0, 2.5])
@pytest.mark.parametrize("lots", [1, 2])
@pytest.mark.parametrize("age", [-30, 20, 44, 46, 52, 60, 68, 72, 90])
def test_joined_a_silent_engine_s_trade_in_an_outage_ends_closed_or_under_its_stop(
    tmp_path: Path, age: float, lots: int, call_s: float, fills: bool
) -> None:
    s = silent_at(tmp_path, age, lots=lots, call_s=call_s)
    s.sells_fill = fills
    s.run(WINDOW_S)
    held = s.r.b.held_qty(OCC)
    if fills and call_s < 2 and age <= 60:  # time enough, and a buyer: sold, by whichever close it was
        assert held == 0 and s.t.state == "closed" and s.t.exit_reason in ("ENGINE_SILENT", "DATABASE_LOST")
    assert held == 0 or s.stop_rests(lots), s.log
    assert sum(1 for x in s.r.b.orders.values() if x.side == "sell" and x.filled) <= 1  # never sold twice
    assert not s.sent("cancel", "stop") or max(s.sent("cancel", "stop")) < 70  # nothing begins past the cut-off


def test_joined_a_delivery_is_no_silent_engine_s_trade(tmp_path: Path) -> None:
    """A trade of no engine is closed by no silence: were it said to be, the database rule would leave it to nobody."""
    s = silent_at(tmp_path, -30)
    s.t.engine = "execution"
    assert s.r.gw.standing._silent("execution") and not s.r.gw.standing.closes(s.t)
