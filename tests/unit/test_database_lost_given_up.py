"""DB-3 for a trade whose protection was given up before the outage. No sell may go from the cut-off on, so its stop is
all that is left to protect it: it is tried again. Once the store is back the close goes on, one sell a minute."""

from __future__ import annotations

import datetime as dt
import itertools
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.broker.base import BrokerRejected
from unit.test_database_lost import WINDOW_S, Sim
from unit.test_database_lost_calls import OCCS, Many


class GivenUp(Sim):
    """One trade given up while the store was there: the broker ended its stop and refuses every new one until
    `takes_from` (an age of the outage; None: for ever)."""

    def __init__(self, tmp: Path, *, takes_from: float | None = 0.0, call_s: float = 0.2) -> None:
        super().__init__(tmp, call_s=call_s)
        self.takes_from = takes_from
        self.lost = False
        real = self.r.b.place

        def place(req: Any) -> Any:
            if req.type == "stop" and not (self.lost and self.takes_from is not None and self.age >= self.takes_from):
                raise BrokerRejected(422, "refused")
            return real(req)

        self.r.b.place = place  # type: ignore[method-assign]
        self.r.b._cancel_now(self.r.b.orders[self.t.stop_broker_id])
        for _ in range(8):
            self.poll()
        assert self.t.protect_given_up and self.t.active and not self.working("stop")

    def lose(self) -> None:
        super().lose()
        self.lost = True

    def back(self) -> None:
        self.store.down = False
        self.log.clear()


@pytest.mark.parametrize("call_s", [0.2, 2.0])
def test_db3_a_trade_given_up_before_the_outage_gets_a_stop_from_the_cut_off_on(tmp_path: Path, call_s: float) -> None:
    s = GivenUp(tmp_path, call_s=call_s)
    s.lose()
    s.run(WINDOW_S - 5)
    assert s.stop_rests() and s.sent("place", "stop")[-1] <= WINDOW_S - 20
    assert s.paged("DATABASE_LOST_STOP_KEPT_T1") == 1 and s.paged("DATABASE_LOST_NO_STOP_T1") == 0
    s.run(WINDOW_S + 60)
    assert s.stop_rests()


def test_db3_a_trade_given_up_whose_stop_stays_refused_is_paged_without_one(tmp_path: Path) -> None:
    s = GivenUp(tmp_path, takes_from=None)
    s.lose()
    s.run(WINDOW_S + 20)
    assert not s.working("stop") and not s.working("limit")
    assert s.paged("DATABASE_LOST_NO_STOP_T1") == 1 and s.paged("DATABASE_LOST_STOP_KEPT_T1") == 0


def test_db3_a_trade_given_up_gets_no_stop_beside_a_sell_whose_cancel_is_not_confirmed(tmp_path: Path) -> None:
    s = GivenUp(tmp_path)
    s.lose()
    s.land_s = 10_000.0  # the broker takes every cancel, and none lands
    s.t.give_up_at = ""  # its close may try a sell now
    s.poll_until(lambda: bool(s.working("limit")))
    tried: list[int] = []
    s.r.b.on_place.append(lambda q: tried.append(len(s.working("limit"))) if q.type == "stop" else None)
    s.run(WINDOW_S + 20)
    assert s.working("limit") and not s.working("stop") and tried == []
    assert s.paged("DATABASE_LOST_NO_STOP_T1") == 1


@pytest.mark.parametrize("restarts", [False, True])
@pytest.mark.parametrize("sells_fill", [False, True])
def test_db3_once_the_store_is_back_the_close_of_a_trade_given_up_goes_on(
    tmp_path: Path, restarts: bool, sells_fill: bool
) -> None:
    s = GivenUp(tmp_path)
    s.lose()
    s.run(90)
    assert s.stop_rests()
    beside: list[tuple[int, int]] = []
    s.r.b.on_place.append(lambda _q: beside.append((len(s.working("stop")), len(s.working("limit")))))
    sells: list[float] = []  # by the clock: the age starts again with every good renewal
    s.r.b.on_place.append(lambda q: sells.append(s.r.clock().timestamp()) if q.type == "limit" else None)
    stops_there = len(s.sent("cancel", "stop"))
    s.back()
    if restarts:
        s.r.clock.t += dt.timedelta(seconds=130)  # the old process's row has run out
        s.r.restart()
        s.r.sender.confirm_polls = 20
        s.t = s.r.oms.trades[s.t.trade_id]
    s.takes_from = None  # the broker refuses its stops again, as before the outage
    s.sells_fill = sells_fill
    s.run_for(150)
    whats = [(w, h) for _, w, h in s.log]
    assert stops_there == 0 and whats.index(("cancel", "stop")) < whats.index(("place", "limit 1"))
    assert all(x == (0, 0) for x in beside)  # nothing of the trade works when an order goes out
    if sells_fill:
        assert s.t.state == "closed" and len(sells) == 1 and s.working("stop") == []
    else:
        assert s.t.protect_given_up and all(b - a >= 59 for a, b in itertools.pairwise(sells))
        assert len(sells) in (2, 3)


def test_db3_a_trade_given_up_during_the_outage_keeps_the_stop_it_got(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    quote = next(iter(s.r.quotes.q))
    s.r.quotes.q.pop(quote)
    s.lose()
    real, refuse = s.r.b.place, [True]

    def place(req: Any) -> Any:
        if req.type == "stop" and refuse[0]:
            raise BrokerRejected(422, "refused")
        return real(req)

    s.r.b.place = place  # type: ignore[method-assign]
    s.at = [(30.0, lambda: s.r.b._cancel_now(s.r.b.orders[s.t.stop_broker_id]))]
    given_up: list[bool] = []
    s.at.append((66.0, lambda: given_up.append(s.t.protect_given_up)))
    s.at.append((72.0, lambda: refuse.__setitem__(0, False)))
    s.run(90)
    assert s.stop_rests() and given_up == [True]
    s.store.down = False
    s.r.quotes.set(quote, "1.95", "2.05")  # a sell could go now
    s.log.clear()
    s.run_for(90)
    assert s.stop_rests() and s.log == []


# ---- beside other trades -----------------------------------------------------------------------------------------
def _give_up(s: Many, i: int) -> list[bool]:
    """Trade `i` is given up; the broker refuses its stops while the returned flag is set."""
    refuse, real = [True], s.r.b.place

    def place(req: Any) -> Any:
        out = real(req) if not (req.type == "stop" and req.symbol == OCCS[i] and refuse[0]) else None
        if out is None:
            s.bud.take("stop")
            s.calls.append((s.age, "place stop", req.symbol))
            raise BrokerRejected(422, "refused")
        return out

    s.r.b.place = place  # type: ignore[method-assign]
    s.r.b._cancel_now(next(x for x in s.r.b.working(OCCS[i]) if x.type == "stop"))
    for _ in range(8):
        s.poll()
    assert s.trades[i].protect_given_up and not s.stop_of(i)
    return refuse


def test_db3_a_trade_given_up_comes_last_on_the_way_back(tmp_path: Path) -> None:
    s = Many(tmp_path, (1, 1))
    refuse = _give_up(s, 0)
    s.lose()
    refuse[0] = False
    s.trades[0].give_up_at = s.r.clock().isoformat()  # its close waits
    s.run(5)
    s.ask("flatten", 1, 1)
    assert s.sells(1)
    s.r.clock.t += dt.timedelta(seconds=71 - s.age)
    s.calls.clear()
    s.poll()
    assert s.seen("place stop", 1)[0] < s.seen("place stop", 0)[0]
    assert s.under_stops()


def test_db3_a_stop_that_stays_refused_takes_no_call_of_the_other_trades(tmp_path: Path) -> None:
    s = Many(tmp_path, (1, 1, 1, 1))
    _give_up(s, 0)
    s.lose()
    s.run(WINDOW_S - 5)
    assert not s.stop_of(0) and not s.sells(0)
    assert all(s.stop_of(i) == 1 and not s.sells(i) for i in (1, 2, 3))


def test_db3_a_trade_given_up_tries_its_stop_only_with_the_calls_for_it_held(tmp_path: Path) -> None:
    tried = []
    for leave in range(12):  # the calls free as the poll begins; its own reads take some of them
        s = Many(tmp_path / str(leave), (1, 1))
        _give_up(s, 0)
        s.lose()
        s.run(5)
        s.r.clock.t += dt.timedelta(seconds=71 - s.age)
        s.r.sender.release(s.trades[0].trade_id)  # what its last close still held
        s.use_up(leave=leave)
        held: list[int] = []
        real = s.r.b.place

        def place(req: Any, s: Many = s, held: list[int] = held, real: Any = real) -> Any:
            if req.symbol == OCCS[0]:
                held.append(s.bud.held(s.trades[0].trade_id))
            return real(req)

        s.r.b.place = place  # type: ignore[method-assign]
        s.poll()
        assert all(n == 2 for n in held), (leave, held)  # the stop, and its read
        tried.append(bool(held))
    assert tried[0] is False and tried[-1] is True
