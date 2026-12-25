"""S4e: the first stop of a buy that filled after the last whole view (LO-11), attacked. One read of the account is dead."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from unit.test_t1_t2_exit_and_restart import ENGINE, ProcessDied, exit_intent, next_process
from unit.test_two_stops import Watched, resting

OCC2 = "ABD261204C00020000"


class S:
    def __init__(self, tmp: Path, *, qty: int = 1, lax: bool = True, read: str = "positions", ttl: int = 600,
                 stock: bool = False) -> None:
        r = self.r = Rig(tmp)
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
        r.quotes.set(OCC, "1.98", "2.00")
        r.quotes.set("ABC", "19.99", "20.01")
        doc = (r.intent(qty=qty, ttl=ttl) if stock else
               r.intent(engine=ENGINE, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=300 * qty, ttl=ttl))
        res = r.submit(doc)
        assert res.status == "accepted", res.codes
        self.sym = "ABC" if stock else OCC
        self.t = r.trade(doc)
        self.net, self.w = RealReads(r), Watched(r, lax)
        self.buy = r.b.rec(self.t.entry_cid)
        self.dead, self.read = False, read
        plain = getattr(r.b, read)

        def one() -> Any:
            if self.dead:
                raise TransportError("http 503")
            return plain()

        setattr(r.b, read, one)
        self.log: list[tuple[float, Any, Any]] = []
        self.t0, self.bare, self.worst = r.clock(), 0.0, 0.0
        self.run(4)

    def at(self) -> float:
        return round((self.r.clock() - self.t0).total_seconds(), 1)

    def state(self) -> tuple[int, int, int]:
        """held at the broker, under a stop, on sale"""
        w = [x for x in self.r.b.working(self.sym) if x.side == "sell" and x.status != "held"]
        stop = sum(x.qty - x.filled for x in w if x.type in ("stop", "stop_limit"))
        return self.r.b.held_qty(self.sym), stop, sum(x.qty - x.filled for x in w)

    def run(self, seconds: float, each: Any = None) -> None:
        end = self.at() + seconds
        while self.at() < end:
            a = self.at()
            self.r.clock.sleep(2.0)
            for q in self.r.quotes.q.values():
                q["ts"] = None
            self.r.beat()
            if each is not None:
                each()
            self.r.gw.poll()
            h, _, on = s = self.state()
            self.bare = self.bare + self.at() - a if on < h else 0.0
            self.worst = max(self.worst, self.bare)
            if not self.log or self.log[-1][1:] != (s, self.t.state):
                self.log.append((self.at(), s, self.t.state))

    def zero(self) -> None:
        self.t0, self.log, self.bare, self.worst = self.r.clock(), [], 0.0, 0.0

    def say(self, what: str) -> None:
        r, over = self.r, self.w.over
        sold = sum(f.qty for f in r.b.fill_log if f.side == "sell")
        buys = sum(f.qty for f in r.b.fill_log if f.side == "buy")
        print(f"\n{what}: {'OVER' if over > 0 or sold > buys else 'ok'} over {over} bought {buys} sold {sold} longest bare {self.worst}"
              f" (at, (held, stopped, on sale), trade) {self.log[:9]} rerests {self.t.rerests} given up {self.t.protect_given_up}"
              f" sells sent {len(self.t.protect_cids)}+{len(self.t.exit_cids)} pages {sorted({p for p in r.pages if '_T' not in p})}")


@pytest.mark.parametrize("read", ["account", "positions"])
@pytest.mark.parametrize("when", [2, 6, 20])
def test_e1_the_engine_moves_the_first_stop(tmp_path: Path, when: int, read: str) -> None:
    s = S(tmp_path, read=read)
    s.dead = True
    s.r.b.fill(s.buy.id, "2.00")
    s.zero()
    s.run(when)
    res = s.r.submit(s.r.intent("protect", engine=ENGINE, option=True, qty=1, stop=1.7, reason="TRAIL"))
    s.run(90 - when)
    s.dead = False
    s.run(30)
    s.say(f"E1 {read} dead 90 s, stop moved {when} s after the fill -> {res.status} {res.codes}")


@pytest.mark.parametrize("read", ["account", "positions"])
@pytest.mark.parametrize("how", ["fills", "never fills", "refused", "position unread", "kill3 never fills"])
def test_e2_an_exit_over_the_first_stop(tmp_path: Path, how: str, read: str) -> None:
    s = S(tmp_path, read=read)
    r = s.r
    s.dead = True
    r.b.fill(s.buy.id, "2.00")
    s.zero()
    s.run(6)
    if how == "fills":
        r.fill_sells_when_sleeping(OCC)
    if how == "refused":
        plain, left = r.b.place, [1]

        def place(req: Any) -> Any:
            if req.side == "sell" and req.type == "limit" and left[0]:
                left[0] -= 1
                raise BrokerRejected(403, "refused")
            return plain(req)

        r.b.place = place
    if how == "position unread":
        pos, n = r.b.position, [0]

        def position(symbol: str) -> Any:
            n[0] += 1
            if n[0] == 2:
                raise TransportError("http 503")
            return pos(symbol)

        r.b.position = position
    codes: Any = ""
    if how.startswith("kill3"):
        r.kill(int(KillState.FLATTEN), ENGINE)
        s.run(2)
    else:
        codes = r.submit(exit_intent(r)).codes
    s.run(82)
    s.dead = False
    s.run(30)
    s.say(f"E2 {read} dead 90 s, one exit at 6 s, {how} {codes}")


@pytest.mark.parametrize("mode", ["lost_response", "never_arrived", "403_placed", "429_placed", "5xx"])
@pytest.mark.parametrize("cid", ["ok", 504, 404])
@pytest.mark.parametrize("lax", [False, True])
def test_e3_the_answer_to_the_first_stop(tmp_path: Path, lax: bool, cid: Any, mode: str) -> None:
    s = S(tmp_path, lax=lax)
    own = s.t.entry_cid
    if cid == 504:
        s.net.dead = lambda kind, key: kind == "cid" and key != own
    elif cid == 404:
        s.net.change = lambda kind, key, body: None if kind == "cid" and key != own else body
    s.dead = True
    s.r.b.fill(s.buy.id, "2.00")
    s.zero()
    s.r.b.fail_next_place = mode
    s.run(60)
    s.dead = False
    s.run(200)
    s.say(f"E3 first stop's send {mode}, asked by our id {cid}, {'lax' if lax else 'strict'}")


@pytest.mark.parametrize("ids", ["ok", "dead"])
def test_e4_a_late_lot_beside_the_first_stop(tmp_path: Path, ids: str) -> None:
    """A buy of 3 filled 1 and was cancelled; the stream then tells it had filled 2."""
    s = S(tmp_path, qty=3)
    s.r.gw.on_stream_state(True)
    s.dead = True
    s.r.b.fill(s.buy.id, "2.00", 1)
    s.zero()
    s.run(8)
    first = (s.buy.status, s.t.state, s.t.held, s.state())
    s.buy.filled += 1
    s.r.b.pos[OCC][0] += 1
    if ids == "dead":
        s.net.dead = lambda kind, key: kind in ("id", "cid")
    s.r.gw.on_trade_update(TradeUpdate("fill", s.r.b.view(s.buy), None, 2, 1, "x", ""))
    s.run(80)
    s.dead = False
    s.net.dead = lambda kind, key: False
    s.run(60)
    s.say(f"E4 late lot, lookups {ids}, first {first}")


@pytest.mark.parametrize("stock", [False, True])
@pytest.mark.parametrize("ids", ["ok", 504])
def test_e5_a_resting_buy_runs_out_of_time(tmp_path: Path, ids: Any, stock: bool) -> None:
    """Nothing fills. The last whole view is 4 s before the buy's time is up; when is its cancel asked?"""
    s = S(tmp_path, ttl=20, stock=stock, read="account")
    asked: list[float] = []
    plain = s.r.b.cancel
    s.r.b.cancel = lambda i, **kw: (asked.append(s.at()), plain(i, **kw))[1]
    s.zero()
    s.run(10)
    s.dead = True
    if ids == 504:
        s.net.dead = lambda kind, key: kind in ("id", "cid", "list")
    s.run(60)
    s.dead = False
    s.net.dead = lambda kind, key: False
    s.run(20)
    s.say(f"E5 {'stock' if stock else 'option'} buy, 20 s to live, view dead 10 to 70 s, lookups {ids}: cancel asked at {asked[:3]}, trade {s.t.state}")


@pytest.mark.parametrize("rest", [2, 6, None])
def test_e6_a_stock_buy_filled_in_part_while_the_view_is_dead(tmp_path: Path, rest: int | None) -> None:
    """4 of 10 fill; the rest fills `rest` seconds later unless it was cancelled. Its broker-made stop then rests."""
    s = S(tmp_path, qty=10, stock=True)
    s.dead = True
    s.r.b.fill(s.buy.id, "20.00", 4)
    s.zero()
    if rest is not None:
        s.run(rest)
        if s.buy.status == "partially_filled":
            s.r.b.fill(s.buy.id, "20.00")
    s.run(80)
    s.dead = False
    s.run(30)
    s.say(f"E6 stock 4 of 10, the rest after {rest} s: buy {s.buy.status} {s.buy.filled}")


@pytest.mark.parametrize("slow", [0.0, 5.0])
def test_e7_another_trades_exit_beside_an_unread_buy(tmp_path: Path, slow: float) -> None:
    """An older buy rests and no lookup of it is answered; the exit of the trade under test is asked at each poll."""
    s = S(tmp_path, read="account")
    r = s.r
    r.quotes.set(OCC2, "1.98", "2.00")
    r.b.fill(s.buy.id, "2.00")
    s.run(6)
    doc = r.intent(engine="gap_hunter", symbol="ABD", option=True, occ=OCC2, qty=1, limit=2.0, stop=1.5, max_loss=300, ttl=600)
    res = r.submit(doc)
    t2 = r.oms.trades.get(doc["intent_id"])
    if t2 is None:
        print(f"\nE7 slow {slow}: second buy refused {res.codes}")
        return
    r.oms.trades = {t2.trade_id: t2, s.t.trade_id: s.t}  # the resting buy is worked first
    s.run(4)
    own = r.b.rec(t2.entry_cid).id
    s.net.dead, s.net.slow = (lambda kind, key: key in (own, t2.entry_cid) or kind == "list"), slow
    s.dead = True
    s.zero()
    n = len(s.net.calls)
    r.kill(int(KillState.FLATTEN), ENGINE)
    r.fill_sells_when_sleeping(OCC)
    s.run(28)
    s.dead = False
    s.run(30)
    done = next((a for a, st, _ in s.log if st[0] == 0), None)
    s.say(f"E7 slow {slow}: kill 3 of the other trade done at {done}, reads of orders {len(s.net.calls) - n}")


@pytest.mark.parametrize("moment", ["sent", "taken"])
def test_e8_the_process_dies_at_the_first_stop(tmp_path: Path, moment: str) -> None:
    s = S(tmp_path)
    r = s.r
    s.dead = True
    r.b.fill(s.buy.id, "2.00")
    s.zero()
    plain, once = r.b.place, [True]

    def place(req: Any) -> Any:
        if req.side == "sell" and once[0]:
            once[0] = False
            if moment == "taken":
                plain(req)
            raise ProcessDied
        return plain(req)

    r.b.place = place
    died = ""
    for dead, seconds in ((True, 6), (False, 30)):  # the first stop goes out with the view dead, or once it is back
        s.dead = dead
        try:
            s.run(seconds)
        except ProcessDied:
            died = f"view {'dead' if dead else 'back'}"
            break
    assert died, "the first stop was never sent"
    s.dead = True
    r.clock.sleep(121)
    next_process(r)
    s.t = r.oms.trades[s.t.trade_id]
    s.run(40)
    s.dead = False
    s.run(200)
    s.t = r.oms.trades[s.t.trade_id]
    s.say(f"E8 process died ({died}), first stop {moment}, view dead 40 s more")


@pytest.mark.parametrize("gone", [False, True])
def test_e9_the_intents_own_view_is_whole_and_shows_no_lot(tmp_path: Path, gone: bool) -> None:
    """The last poll had no view, the intent's own has. `gone`: somebody else sold the lot. Else the positions lag."""
    s = S(tmp_path)
    r = s.r
    s.dead = True
    s.run(4)
    s.net.dead = lambda kind, key: kind in ("id", "cid", "list")
    r.b.fill(s.buy.id, "2.00")
    s.run(2)
    s.zero()
    s.net.dead = lambda kind, key: False
    r.oms._sync_entry(s.t)
    if gone:
        r.b.pos.pop(OCC)
    s.dead = False
    keep = r.b.positions
    if not gone:
        r.b.positions = lambda: []
    res = r.submit(r.intent("protect", engine=ENGINE, option=True, qty=1, stop=1.7, reason="TRAIL"))
    r.b.positions = keep
    print(f"\nE9 lot {'sold by another hand' if gone else 'held, positions lag'}: held {s.t.held} intent {res.status} {res.codes}; stops resting right after {resting(r)}")
    s.run(30)
    s.say("E9 after")


def test_e10_refused_by_the_broker_for_the_whole_time(tmp_path: Path) -> None:
    s = S(tmp_path)
    s.r.b.refuse_all_sells = True
    s.dead = True
    s.r.b.fill(s.buy.id, "2.00")
    s.zero()
    s.run(60)
    n = len(s.t.protect_cids)
    s.dead = False
    s.run(4)
    s.r.b.refuse_all_sells = False
    s.run(60)
    s.say(f"E10 every sell refused for 64 s: {n} stops tried while the view was dead")
