"""Review scenes for the join: kill 3 or the session's end, the lease store lost and back, a stop told as filled without
a price, a restart. Copy to tests/unit/. One contract unless said."""

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from doubles.rig import OCC
from unit.test_database_lost import WINDOW_S, Sim


class Slow(Sim):
    """`Sim` whose cancels land by the clock: its own count starts again at each good renewal."""

    def __init__(self, tmp: Path, **k) -> None:
        self.due: dict[str, float] = {}
        self.low, self.over, self.bare, self._bare_at = 9, False, 0.0, None
        self.price: list = []
        super().__init__(tmp, **k)

    def land(self) -> None:
        now, b = self.r.clock().timestamp(), self.r.b
        for _, oid in self._landing:
            self.due.setdefault(oid, now + self.land_s)
        self._landing = []
        for oid in [i for i, at in self.due.items() if at <= now]:
            del self.due[oid]
            if oid in {x.id for x in b.working(OCC)}:
                b._cancel_now(b.orders[oid])
        for at, rec, px in list(self.price):
            if at <= now:
                rec.avg = px
                self.price.remove((at, rec, px))
        held, out = b.held_qty(OCC), sum(x.qty - x.filled for x in b.working(OCC) if x.side == "sell")
        self.low, self.over = min(self.low, held), self.over or out > max(held, 0)
        if held > out:
            self._bare_at = self._bare_at or now
            self.bare = max(self.bare, now - self._bare_at)
        else:
            self._bare_at = None

    def told(self, n: int, price_s: float) -> None:
        stop = next(iter(self.working("stop")))
        self.r.b.fill(stop.id, "1.40", n)
        self.price.append((self.r.clock().timestamp() + price_s, stop, stop.avg))
        stop.avg = None

    def again(self, why: str) -> None:
        self.r.restart()
        self.r.sender.confirm_polls = 20
        self.t = next(iter(self.r.gw.oms.trades.values()))
        self.close(why)

    def close(self, why: str) -> None:
        if why == "kill":
            self.r.kill(3, "options_clone")
        elif why == "session":
            gw = self.r.gw
            gw._close_at = lambda: self.r.clock() + dt.timedelta(minutes=1)

    def safe(self) -> None:
        print("low", self.low, "over", self.over, "bare", self.bare, "log", self.log)
        assert self.low >= 0 and not self.over
        assert all(a < WINDOW_S for a, _, _ in self.log)


def scene(tmp: Path, *, lots: int = 1, lax: bool = True) -> Slow:
    s = Slow(tmp, lots=lots)
    s.r.b.holds_lots_back = not lax
    return s


@pytest.mark.parametrize("why", ["kill", "session"])
@pytest.mark.parametrize("land", [2.0, 20.0])
def test_j1_a_close_right_after_the_store_is_back_sells_in_one_round(tmp_path: Path, why: str, land: float) -> None:
    """The database rule had begun to close the trade; its follow-up reads the stop's end before the early step."""
    s = scene(tmp_path)
    s.lose()
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.store.down = False
    s.run_for(30)
    assert s.stop_rests()
    s.log.clear()
    s.land_s, s.sells_fill = land, True
    s.close(why)
    s.run_for(60)
    s.safe()
    assert s.r.b.held_qty(OCC) == 0 and len(s.sent("place", "limit")) == 1 and not s.sent("place", "stop")


@pytest.mark.parametrize("why", ["kill", "session"])
@pytest.mark.parametrize("land", [2.0, 20.0])
@pytest.mark.parametrize("restart", [None, 30.0, 70.0])
@pytest.mark.parametrize("lax", [False, True], ids=["strict", "lax"])
def test_j2_a_close_while_the_store_is_lost(
    tmp_path: Path, why: str, land: float, restart: float | None, lax: bool
) -> None:
    s = scene(tmp_path, lax=lax)
    s.lose()
    s.run(10)
    s.land_s, s.sells_fill = land, True
    s.close(why)
    if restart is not None:
        s.run(restart)
        s.again(why)
    s.run(WINDOW_S + 20)
    s.safe()
    if restart is None:  # a process started in the outage has no lease and may send nothing until the store is back
        assert s.r.b.held_qty(OCC) == 0 or s.stop_rests()
    s.store.down = False
    s.run_for(150)
    s.safe()
    assert s.r.b.held_qty(OCC) == 0 and not s.r.b.working(OCC) and s.t.state == "closed"


@pytest.mark.parametrize("who", ["store", "kill", "session"])
@pytest.mark.parametrize("n", [1, 2])
@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("lax", [False, True], ids=["strict", "lax"])
def test_j3_a_stop_told_as_filled_without_a_price_while_its_cancel_is_out(
    tmp_path: Path, who: str, n: int, restart: bool, lax: bool
) -> None:
    """Two contracts, `n` of them sold by the stop: exactly the rest is sold, or rests under a stop."""
    s = scene(tmp_path, lots=2, lax=lax)
    s.land_s, s.sells_fill = 12.0, True
    s.lose()
    if who != "store":
        s.run(10)
        s.close(who)
    s.poll_until(lambda: bool(s.sent("cancel", "stop")))
    s.told(n, 40.0)
    if restart:
        s.again(who)
    s.run(80)
    s.store.down = False
    s.run_for(120)
    s.safe()
    s.t = next(iter(s.r.gw.oms.trades.values()))
    held = s.r.b.held_qty(OCC)
    assert s.t.held == held and not s.t.unpriced
    assert (held == 0 and s.t.state == "closed") or (s.t.state == "open" and s.stop_rests(held))
    assert s.t.sold_qty == 2 - held and s.t.exit_value >= Decimal(0)
