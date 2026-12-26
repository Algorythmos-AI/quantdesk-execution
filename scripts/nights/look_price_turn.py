"""A look, not a test: does asking for a price that is never told (`OMS.price_fills`) keep a closer from its turn?

One option contract, a made-up market (bid 1.95, ask 2.05), a poll every 2 s after the last one ended. The entry fills
and is told with its price or without it, and from then on the chosen lookups get no answer and take 13 s each. Then
something has to close the trade. Every line is one run; all times are seconds after the entry's fill.

  python tests/look_price_turn.py [--scene S ...] [--broker strict lax] [--price none told] [--dead entry id all]
                                  [--place src moved every off flat] [--shift 0 5 ...] [--brief]

scene   a-refused  every stop is refused by the broker (422)
        a-busy     every stop is turned away for the rate limit (not a refusal of the broker, so no try is used up)
        a-lost     every stop's send gets no answer and never arrives
        b          the stop rests; the database is lost `shift` s after the fill: due 45 s after the last good renewal
        c          the stop rests; the session's end, 15:50, comes 60 + `shift` s after the fill
        d          another trade closes `shift` s after the fill and leaves its stop working: due when it is closed,
                   "sell out" is then the cancel asked, "sold" the cancel done
        In the a scenes the stream tells the fill `shift` s late (due 60 s after the fill whatever is told), so the
        price is asked for at another moment against the closer each time.
dead    entry: the entry by the broker's number; id: every order by that number; all: by number, by our own id, and the
        order list. The account, the positions and the open orders are always read.
place   src: `price_fills` where the source has it; moved: behind `standing.poll` (the control, patched here only);
        every: where the source has it, but asked at every poll (shows that this look sees an effect when there is one);
        off: never asked (what is left then is not the doing of `price_fills`); flat: where the source has it, but only
        while no trade holds a lot (one possible cure, patched here only)

"spent": polls in which `price_fills` used up the poll's one unanswered lookup. "waited": lookups of a stop or a sell
put off (LOOKUP_WAITS) in those polls. "bare": seconds held with fewer lots under a working stop or sell than held.
Ends with 1 when a run at `src` closes more than 15 s later than its pair with the price told, or not at all when the
pair does. No result of one run says why: compare with `moved`."""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from quantdesk_core.clock import ET

from doubles.fake_broker import Rec
from doubles.night import PatientRig
from doubles.real_reads import RealReads
from doubles.rig import OCC, T0, Clock
from quantdesk_execution.broker.base import BrokerRejected, RateLimited, TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.types import OrderRequest
from unit.test_database_lost import Store

SCENES = ("a-refused", "a-busy", "a-lost", "b", "c", "d")
DEAD = {"entry": (), "id": ("id",), "all": ("id", "cid", "list")}
PLACES = ("src", "moved", "every", "off", "flat")
DEAD_S = 13.0  # a call that gets no answer
CALL_S = 0.2  # a call that is answered
POLL_S = 2.0
FILLS_S = 1.0  # a sell that works this long is filled at its limit
AFTER_DUE_S = 600.0
LATER_S = 15.0
ENGINE = "options_clone"
LEFT_OCC = "DEF261204C00021000"


class StepClock(Clock):
    """Every move of the clock is made in steps of a second at most, and the market acts at each."""

    @property
    def t(self) -> dt.datetime:
        return self.__dict__["t"]

    @t.setter
    def t(self, to: dt.datetime) -> None:
        market = self.__dict__.get("market")
        while market is not None and self.__dict__["t"] < to:
            self.__dict__["t"] = min(to, self.__dict__["t"] + dt.timedelta(seconds=1))
            market()
        self.__dict__["t"] = to


class PagedRig(PatientRig):
    def page(self, code: str) -> None:
        super().page(code)
        self.__dict__.setdefault("paged_at", []).append((self.clock(), code))


@dataclass
class Seen:
    key: tuple[str, ...]
    due: float | None = None
    out: float | None = None
    sold: float | None = None
    bare: float = 0.0
    longest: float = 0.0
    polls: int = 0
    spent: int = 0
    waited: int = 0
    asked: int = 0
    end: str = ""
    pages: list[str] = field(default_factory=list)

    @property
    def after(self) -> float | None:
        return None if self.sold is None or self.due is None else self.sold - self.due


class Run:
    def __init__(self, tmp: Path, scene: str, broker: str, price: str, dead: str, place: str, shift: float) -> None:
        self.scene, self.shift = scene, shift
        self.seen = Seen((scene, broker, dead, f"{shift:g}", place, price))
        now = T0 if scene != "c" else dt.datetime(2026, 12, 1, 15, 50, tzinfo=ET) - dt.timedelta(seconds=75 + shift)
        self.r = r = PagedRig(tmp, now=now)
        r.clock.__class__ = StepClock
        self.store = r.lease_store = Store(r.clock)
        r.build()
        r.arm(per_trade_max_loss_usd=500)
        r.b.holds_lots_back = broker == "strict"
        self.left: Any = None
        self.lost_sell: OrderRequest | None = None
        self.dead_on = False
        self.net = net = RealReads(r, slow=DEAD_S)
        self._calls_take_time()
        if scene == "d":
            self._other_trade()
        r.quotes.set(OCC, "1.95", "2.05")
        doc = r.intent(engine=ENGINE, option=True, occ=OCC, qty=1, limit=2.0, stop=1.5, max_loss=300)
        res = r.submit(doc)
        assert res.status == "accepted", res.codes
        self.id = doc["intent_id"]
        self.entry = r.b.rec(r.oms.trades[self.id].entry_cid)
        kinds = DEAD[dead]
        net.dead = lambda kind, key: self.dead_on and (kind in kinds or (kind == "id" and key == self.entry.id))
        self._place(place)
        self._meter()
        if scene.startswith("a-"):
            r.b.on_place.append(self._no_stop)
        self.filled = r.clock()
        r.b.fill(self.entry.id, "2.00")
        if price == "none":
            self.entry.avg = None
        self.dead_on = True
        self.last = self.filled
        r.clock.__dict__["market"] = self._market

    # ---- the broker and the market
    def _calls_take_time(self) -> None:
        def answered(kind: str, key: str, body: Any) -> Any:
            self.r.clock.t += dt.timedelta(seconds=CALL_S)
            return body

        self.net.change = answered
        for name in ("account", "positions", "position", "place", "cancel"):
            real = getattr(self.r.b, name)

            def call(*a: Any, _real: Any = real, **kw: Any) -> Any:
                self.r.clock.t += dt.timedelta(seconds=CALL_S)
                return _real(*a, **kw)

            setattr(self.r.b, name, call)

    def _no_stop(self, req: OrderRequest) -> None:
        if req.side != "sell" or not req.type.startswith("stop"):
            return
        if self.scene == "a-refused":
            raise BrokerRejected(422, "refused")
        if self.scene == "a-busy":
            raise RateLimited("rate limit")
        self.r.clock.t += dt.timedelta(seconds=DEAD_S)
        raise TransportError("timeout")

    def _market(self) -> None:
        """Once a step of the clock: sells are filled, and what is held without a stop or a sell is counted."""
        r, now, s = self.r, self.r.clock(), self.seen
        for x in list(r.b.orders.values()):
            sell = x.side == "sell" and x.type in ("limit", "market") and x.status in ("new", "partially_filled")
            if sell and x.symbol == OCC and x.submitted_at is not None:
                if s.out is None and self.left is None:
                    s.out = self._at(x.submitted_at)
                if (now - x.submitted_at).total_seconds() >= FILLS_S and r.b.held_qty(OCC) > 0:
                    r.b.fill(x.id, str(x.limit or "1.95"))
        held = r.b.held_qty(OCC)
        if self.left is None:
            if held <= 0 and s.sold is None:
                s.sold = self._at(now)
        elif self.left.state == "closed":
            s.due = self._at(now) if s.due is None else s.due
            if not r.b.working(LEFT_OCC) and s.sold is None:
                s.sold = self._at(now)
        if held > sum(x.qty - x.filled for x in r.b.working(OCC) if x.status != "held"):
            s.bare += (now - self.last).total_seconds()
        self.last = now

    def _at(self, when: dt.datetime) -> float:
        return round((when - self.filled).total_seconds(), 1)

    # ---- scene d: a trade whose sell was settled as lost, and arrives after all while its stop rests again
    def _other_trade(self) -> None:
        r = self.r
        r.quotes.set(LEFT_OCC, "1.95", "2.05")
        doc = r.intent(engine=ENGINE, symbol="DEF", option=True, occ=LEFT_OCC, qty=1, limit=2.0, stop=1.5, max_loss=300)
        res = r.submit(doc)
        assert res.status == "accepted", res.codes
        t = r.oms.trades[doc["intent_id"]]
        r.b.fill(t.entry_cid, "2.00")
        self._poll()

        def lose(req: OrderRequest) -> None:
            if req.side == "sell" and req.type == "limit" and req.symbol == LEFT_OCC and self.lost_sell is None:
                self.lost_sell = req
                raise TransportError("timeout")

        r.b.on_place.append(lose)
        r.submit(
            r.intent("exit", engine=ENGINE, symbol="DEF", option=True, occ=LEFT_OCC, qty=1, limit=1.9, stop=None)
        )
        for _ in range(150):
            self._poll()
            if self.lost_sell is not None and len(r.b.resting_stops(LEFT_OCC)) == 1 and t.state == "open":
                break
        assert len(r.b.resting_stops(LEFT_OCC)) == 1, (t.state, t.notes[-5:])
        self.left = t

        def cancel_seen(order: str, _real: Any = r.b.cancel, **kw: Any) -> Any:
            if self.seen.out is None and self.left.state == "closed" and r.b.rec(order).symbol == LEFT_OCC:
                self.seen.out = self._at(r.clock())
            return _real(order, **kw)

        r.b.cancel = cancel_seen  # type: ignore[method-assign]

    def _arrives(self) -> None:
        q, b = self.lost_sell, self.r.b
        assert q is not None
        x = Rec(b._id(), q.client_order_id, q.symbol, q.side, q.qty, q.type, q.tif, q.limit_price, q.stop_price,
                q.asset_class, submitted_at=self.r.clock())  # fmt: skip
        b.orders[x.id], b.by_cid[x.cid] = x, x.id
        b.fill(x.id, "1.90")
        self.r.gw.on_trade_update(TradeUpdate("fill", b.view(x), Decimal("1.90"), 1, 0, "y", ""))

    # ---- what is measured, and where `price_fills` stands
    def _place(self, place: str) -> None:
        oms, standing = self.r.oms, self.r.gw.standing
        real = oms.price_fills
        if place == "every":

            def at_every_poll(today: str) -> None:
                oms._price_asked.clear()
                real(today)

            oms.price_fills = at_every_poll  # type: ignore[method-assign]
        if place == "off":
            oms.price_fills = lambda today: None  # type: ignore[method-assign]
        if place == "flat":

            def when_flat(today: str) -> None:
                if not any(t.held > 0 for t in oms.active()):
                    real(today)

            oms.price_fills = when_flat  # type: ignore[method-assign]
        if place != "moved":
            self.price_home, self.price_name = oms, "price_fills"
            return
        waiting: list[str] = []
        oms.price_fills = waiting.append  # type: ignore[method-assign,assignment]
        self.behind = real
        last = standing.unjudged  # the last thing `standing.poll` does, and all there is without a view to act on

        def unjudged() -> None:
            last()
            while waiting:
                self.behind(waiting.pop())

        standing.unjudged = unjudged  # type: ignore[method-assign]
        self.price_home, self.price_name = self, "behind"

    def _meter(self) -> None:
        s, turns = self.r.oms.s, self.r.oms.s.turns
        price, read = getattr(self.price_home, self.price_name), s.read_id
        self.by_price = False  # `price_fills` has used up this poll's unanswered lookup

        def price_fills(today: str) -> None:
            before, sent = turns.spent, len(self.net.calls)
            price(today)
            self.seen.asked += sum(k == "id" for _, k, _ in self.net.calls[sent:])
            if turns.spent and not before:
                self.by_price = True
                self.seen.spent += 1

        def read_id(order: str, *, priority: bool = False) -> Any:
            try:
                return read(order, priority=priority)
            except TransportError as e:
                self.seen.waited += priority and self.by_price and str(e) == "LOOKUP_WAITS"
                raise

        setattr(self.price_home, self.price_name, price_fills)
        s.read_id = read_id  # type: ignore[method-assign]

    def _poll(self) -> None:
        r = self.r
        self.by_price = False
        r.beat()
        start = r.clock()
        r.gw.poll()
        self.seen.polls += 1
        self.seen.longest = max(self.seen.longest, (r.clock() - start).total_seconds())
        r.clock.t += dt.timedelta(seconds=POLL_S)

    def go(self) -> Seen:
        r, s = self.r, self.seen
        s.polls, s.longest = 0, 0.0
        told_at = self.shift if self.scene.startswith("a-") else 0.0
        todo: list[tuple[float, Any]] = [(told_at, self._tell)]
        if self.scene.startswith("a-"):
            s.due = 60.0
        elif self.scene == "b":
            todo.append((self.shift, lambda: setattr(self.store, "down", True)))
        elif self.scene == "c":
            s.due = self._at(dt.datetime(2026, 12, 1, 15, 50, tzinfo=ET))
        else:
            todo.append((self.shift, self._arrives))
        while s.sold is None and self._at(r.clock()) < (s.due if s.due is not None else self.shift + 60) + AFTER_DUE_S:
            while todo and todo[0][0] <= self._at(r.clock()):
                todo.pop(0)[1]()
            if self.scene == "b" and self.store.down and s.due is None:
                s.due = round(self.store.good_at - self.filled.timestamp() + 45.0, 1)
            self._poll()
        t = self.left or r.oms.trades[self.id]
        stops = len(r.b.resting_stops(LEFT_OCC if self.left else OCC))
        s.end = f"{t.state}/{t.exit_reason or '-'}" + ("" if s.sold is not None else f" NOT DONE, stops={stops}")
        s.pages = [f"{self._at(w):g} {c}" for w, c in r.__dict__.get("paged_at", []) if w >= self.filled]
        return s

    def _tell(self) -> None:
        o = self.r.b.view(self.entry)
        self.r.gw.on_trade_update(TradeUpdate("fill", replace(o, legs=()), o.filled_avg_price, 1, 1, "x", ""))


def line(s: Seen, brief: bool) -> str:
    scene, broker, dead, shift, place, price = s.key

    def n(x: float | None) -> str:
        return "never" if x is None else f"{x:.1f}"

    pages = "" if brief else " | pages: " + ("; ".join(s.pages) or "none")
    return (
        f"{scene:9} {broker:6} dead={dead:5} shift={shift:>2} {place:5} price={price:4} | due {n(s.due)} sell out"
        f" {n(s.out)} sold {n(s.sold)} after due {n(s.after)} | bare {s.bare:.1f} longest poll {s.longest:.1f}"
        f" of {s.polls} | price: asked {s.asked} spent {s.spent} waited {s.waited} | {s.end}{pages}"
    )


def main() -> int:
    p = argparse.ArgumentParser(description="see the text at the top of this file")
    p.add_argument("--scene", nargs="+", choices=SCENES, default=list(SCENES))
    p.add_argument("--broker", nargs="+", choices=("strict", "lax"), default=["strict", "lax"])
    p.add_argument("--price", nargs="+", choices=("told", "none"), default=["told", "none"])
    p.add_argument("--dead", nargs="+", choices=tuple(DEAD), default=list(DEAD))
    p.add_argument("--place", nargs="+", choices=PLACES, default=["src", "moved", "off", "flat"])
    p.add_argument("--shift", nargs="+", type=float, default=[0, 4, 8, 12, 16, 20, 24, 28])
    p.add_argument("--brief", action="store_true", help="without the pages")
    a = p.parse_args()
    began, worst = time.monotonic(), dict[tuple[str, ...], list[tuple[float, str]]]()
    for scene in a.scene:
        for broker in a.broker:
            for dead in a.dead:
                for shift in a.shift:
                    told: dict[str, Seen] = {}
                    for price in sorted(a.price, reverse=True):  # told first
                        for place in a.place:
                            with tempfile.TemporaryDirectory() as tmp:
                                s = Run(Path(tmp), scene, broker, price, dead, place, shift).go()
                            print(line(s, a.brief), flush=True)
                            if price == "told":
                                told[place] = s
                            elif place in told:
                                was, is_ = told[place].after, s.after
                                if was is None and is_ is None:
                                    d = float("nan")
                                elif is_ is None:
                                    d = float("inf")
                                else:
                                    d = is_ - was if was is not None else float("-inf")
                                worst.setdefault((scene, broker, dead, place), []).append((d, f"{shift:g}"))
    print("\nHOW MUCH LATER WITHOUT THE PRICE than with it (s), by shift; inf: only the run without it never closed;")
    print("-inf: only the run with it never closed; nan: neither closed")
    late = False
    for k, ds in worst.items():
        bad = any(d > LATER_S for d, _ in ds)
        late |= bad and k[3] == "src"
        print(f"{k[0]:9} {k[1]:6} dead={k[2]:5} {k[3]:5} " + " ".join(f"{h}:{d:+.1f}" for d, h in ds)
              + ("   <== MORE THAN 15 s" if bad else ""))  # fmt: skip
    print(f"\n{'MORE THAN ONE POLL LATER at src: see the lines marked' if late else 'src: never more than 15 s later'}"
          f" ({time.monotonic() - began:.0f} s)")  # fmt: skip
    return int(late)


if __name__ == "__main__":
    sys.exit(main())
