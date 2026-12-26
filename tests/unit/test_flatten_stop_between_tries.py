"""F9, pinned: the stop goes back between flatten tries.

A flatten sells once per try (`OMS._flatten`). A sell that has not filled after `sell_timeout_s` (10 s) is
cancelled, the cancel is confirmed, and the trade's stop rests again (`OMS._resume_exit`) before the next try cancels
it for the next sell. Two gaps are left open on purpose, and in both NO stop is sent, because it would be a second
sell for the same lots:

  * the sell's cancel is not confirmed: the sell may still fill;
  * the sell's outcome is unknown (its send got no answer and it is not found): for up to the resolver's 120 s
    window it may be working at the broker.

No build is planned here. Every test is a guard that passes today, run with the production timings: the manager's
own `OmsConfig()` (a 10 s sell timeout) and the serving loop's poll interval.

What they measure, in the normal case: the lots are without a resting stop for the sell's 10 s plus the wait for the
poll that finds it timed out (11 s at most with a poll every 2 s), a working sell covers them all that time, and the
stop that goes back is cancelled again by the next try in the same poll.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution.oms.manager import OmsConfig
from quantdesk_execution.outbox.resolver import WINDOW
from quantdesk_execution.types import OrderRequest

SYM = "ABC"
POLL_S = cli.POLL_STREAM_UP_S
SELL_TIMEOUT_S = OmsConfig().sell_timeout_s
STOPS = ("stop", "stop_limit")


@dataclass
class Tape:
    """What the gateway asked of the broker for the symbol, in order, each with its time since the tape started:
    ("send", type, qty) for every order it tried to place, taken or not, and ("cancel", type) for every cancel."""

    r: Rig
    start: dt.datetime
    events: list[tuple[float, str, str, int]] = field(default_factory=list)
    bare: list[float] = field(default_factory=list)  # the waits at which the lots had neither a stop nor a sell
    working_at_send: list[list[str]] = field(default_factory=list)  # the sells working when each order was sent

    def at(self) -> float:
        return (self.r.clock() - self.start).total_seconds()

    def what(self) -> list[tuple[str, str]]:
        return [(e[1], e[2]) for e in self.events]

    def sends(self, *types: str) -> list[float]:
        return [e[0] for e in self.events if e[1] == "send" and e[2] in types]

    def cancels(self, *types: str) -> list[float]:
        return [e[0] for e in self.events if e[1] == "cancel" and e[2] in types]


def _working(r: Rig) -> list[str]:
    return sorted(x.type for x in r.b.working(SYM) if x.status != "held")


def _covered(r: Rig) -> bool:
    held = r.b.held_qty(SYM)
    return held <= 0 or sum(x.qty - x.filled for x in r.b.working(SYM) if x.status != "held") >= held


def _open_under_kill_3(tmp: Path) -> tuple[Rig, Tape]:
    """Ten shares under their stop, production timings, and kill 3 set: every poll from here flattens."""
    r = Rig(tmp, cfg=OmsConfig())
    r.arm()
    r.entered()
    assert _working(r) == ["stop"] and r.b.held_qty(SYM) == 10
    tape = Tape(r, r.clock())

    def sent(req: OrderRequest) -> None:
        if req.symbol == SYM and req.side == "sell":
            tape.working_at_send.append(_working(r))
            tape.events.append((tape.at(), "send", req.type, req.qty))

    real = r.b.cancel

    def cancel(broker_order_id: str, *, protective: bool = True) -> None:
        o = r.b.orders[broker_order_id]
        if not tape.events or tape.events[-1][1:3] != ("cancel", o.type) or tape.events[-1][0] != tape.at():
            tape.events.append((tape.at(), "cancel", o.type, o.qty))
        real(broker_order_id, protective=protective)

    def waited() -> None:
        if not _covered(r):
            tape.bare.append(tape.at())

    r.b.on_place.append(sent)
    r.b.cancel = cancel  # type: ignore[method-assign]
    r.clock.on_sleep.append(waited)
    r.kill(3)
    return r, tape


def _poll_for(r: Rig, seconds: float) -> None:
    end = r.clock() + dt.timedelta(seconds=seconds)
    while r.clock() < end:
        r.clock.sleep(POLL_S)
        r.beat()
        r.gw.poll()


def test_guard_f9_a_flatten_sell_that_does_not_fill_is_cancelled_and_the_stop_rests_again_before_the_next_try(
    tmp_path: Path,
) -> None:
    r, tape = _open_under_kill_3(tmp_path)
    _poll_for(r, 30)  # three tries: the collars of 0.5, 1 and 2 per cent
    one_try = [("cancel", "stop"), ("send", "limit"), ("cancel", "limit"), ("send", "stop")]
    assert tape.what()[:12] == one_try * 3
    # every order went out with nothing else working for the lots: a sell only once the stop is gone, a stop only
    # once the sell is gone, and so never two sells for the same lots
    assert tape.working_at_send[:6] == [[]] * 6
    limits = [str(x.limit) for x in r.b.orders.values() if x.side == "sell" and x.type == "limit"]
    assert limits[:3] == ["19.89", "19.79", "19.59"]  # each try its own sell, at the next collar
    stops = [x for x in r.b.orders.values() if x.side == "sell" and x.type == "stop" and x.cid.startswith("qd-")]
    assert [(x.qty, str(x.stop)) for x in stops[:2]] == [(10, "19.00")] * 2  # the stop that went back: every lot
    assert r.b.held_qty(SYM) == 10 and tape.bare == []


def test_guard_f9_the_longest_time_without_a_stop_is_the_sell_s_ten_seconds_plus_the_wait_for_a_poll(
    tmp_path: Path,
) -> None:
    r, tape = _open_under_kill_3(tmp_path)
    _poll_for(r, 120)
    gone, back = tape.cancels(*STOPS), tape.sends(*STOPS)
    assert len(back) >= 10 and len(gone) in (len(back), len(back) + 1)
    without = [b - g for g, b in zip(gone, back, strict=False)]  # each stop's cancel to the next stop's send
    assert min(without) == SELL_TIMEOUT_S == 10.0  # the sell always has its time
    assert max(without) == 11.0  # measured: a poll every 2 s finds the timed-out sell up to a second late here
    assert max(without) <= SELL_TIMEOUT_S + POLL_S  # and never later than one poll interval
    assert tape.bare == []  # a working sell covered the lots all that time
    assert r.pages == []  # nothing in the normal case is paged


def test_guard_f9_while_the_sell_s_cancel_is_unconfirmed_no_stop_is_sent(tmp_path: Path) -> None:
    r, tape = _open_under_kill_3(tmp_path)

    def cancels_hang(req: OrderRequest) -> None:
        if req.type == "limit":
            r.b.slow_cancel = True  # from the first sell on, a cancel is taken and does not land

    r.b.on_place.append(cancels_hang)
    _poll_for(r, 100)
    assert tape.what()[:3] == [("cancel", "stop"), ("send", "limit"), ("cancel", "limit")]
    assert tape.sends(*STOPS) == [] and tape.sends("limit", "market") == [2.0]  # no stop, and no second sell
    assert len(tape.cancels("limit")) > 10 and tape.cancels("limit")[0] == 2.0 + SELL_TIMEOUT_S  # asked, and again
    assert _working(r) == ["limit"] and tape.bare == []  # the sell may still fill: it is what covers the lots
    r.b.slow_cancel = False
    r.b.settle()  # the cancel lands
    n = len(tape.events)
    _poll_for(r, POLL_S)
    assert tape.what()[n : n + 1] == [("send", "stop")]  # confirmed: the stop rests again, before anything else
    assert tape.events[n][3] == 10 and tape.working_at_send[1] == []


@pytest.mark.parametrize("sell", ["never_arrived", "placed_and_not_found"])
def test_guard_f9_while_the_sell_s_outcome_is_unknown_no_stop_is_sent(tmp_path: Path, sell: str) -> None:
    r, tape = _open_under_kill_3(tmp_path)
    if sell == "never_arrived":
        r.b.fail_next_place = "never_arrived"  # the send times out and the broker never had it
    else:
        r.b.fail_next_place = "lost_response"  # the broker has it, working, and no lookup or list shows it

        def unseen(req: OrderRequest) -> None:
            r.b.hide_new, r.b.lookup_lag = req.type == "limit", 10**6 if req.type == "limit" else 0

        r.b.on_place.insert(0, unseen)
    _poll_for(r, WINDOW.total_seconds() - POLL_S)
    sent_at = tape.sends("limit")[0]
    assert tape.what() == [("cancel", "stop"), ("send", "limit")]  # for the whole window: no stop, no second sell
    assert "ORDER_OUTCOME_UNKNOWN" in r.pages
    at_broker: list[Any] = [(x.type, x.qty) for x in r.b.working(SYM)]
    if sell == "placed_and_not_found":
        # a stop here would be a second sell for the lots. What follows the window for a sell that still works
        # unseen is not pinned here.
        assert at_broker == [("limit", 10)] and tape.bare == []
        return
    assert at_broker == [] and tape.bare != []  # the gap left open on purpose: neither a stop nor a sell
    _poll_for(r, 2 * POLL_S)
    # the window over and the sell settled as absent: only now is a stop sent, the first thing that is, and it rests
    assert tape.what()[2] == ("send", "stop") and tape.events[2][3] == 10
    assert tape.sends(*STOPS)[0] - sent_at == WINDOW.total_seconds() == 120.0
    assert len([x for x in r.b.orders.values() if x.type == "stop" and x.cid.startswith("qd-")]) >= 1
