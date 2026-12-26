"""close_lost.py <scenes> <who> [calls] [lands]: a close of the gateway's own (kill 3, the session's end, the expiry rule) while the lease
store is lost, or has just come back. One contract (two in `d-part`), both brokers, the real call budget in front of the double.

Put it beside dbsim.py in a folder of the tree to measure (<tree>/x/close_lost.py: it takes <tree>/src and <tree>/tests).
  scenes  a, b, c, d or names, comma separated; who  kill,end,expiry; calls  seconds a call (0.2,3,7,9,13); lands  seconds until a cancel
  lands (2,12,16,25,40)
One line a cell. Exits 1 when more was ever asked to be sold than was held, when anything was sent after the lease's window, or a sell went
out in the outage without the three calls that take it back (its cancel, the read of it, the stop).

close_lost.py compare <base.txt> <new.txt>: the cells that are worse in <new.txt>. Exits 1 when there is one.

  a-own10, a-own30   the own close is due 10 or 30 s into the outage, its cancel is out when the rule comes; the store lost for good
  a-cancel           the rule's own cancel is out when the own close comes due
  a-sell30, a-never  the rule's own sell is out then; it fills 30 s after it was sent, or never
  a-ownsell          the own close's sell is out and never fills when the rule comes
  b-10-*, b-40-*     the own close due at 10 or 40 s; the store back 1 s before its cancel lands, 1 s after, or 90 s after it was due
  c-never, c-late5, c-late30 (and -back)  the first own sell gets no answer: it never arrived, or arrives later; -back: the store is back
                     60 s after the close came due
  d-before, d-after  a new process 1 s before or after the own cancel lands; the store back 20 s later
  d-part, d-part-back  two lots, the first sell fills one of them and no more"""

from __future__ import annotations

import datetime as dt
import itertools
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

if sys.argv[1:2] != ["compare"]:
    ROOT = Path(__file__).resolve().parent.parent
    sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(Path(__file__).resolve().parent)]
    try:
        from dbsim import CALLS, OCC, Sim
    except ImportError:  # in the tree itself: <tree>/tests/close_lost.py
        from unit.test_database_lost import CALLS, OCC, Sim

    from quantdesk_execution.broker.alpaca import place_pool
    from quantdesk_execution.broker.base import BrokerRejected, RateLimited, TransportError
    from quantdesk_execution.broker.budget import BudgetExhausted, RateBudget

    try:
        from quantdesk_execution.quiet import RINGS
    except ImportError:
        RINGS = None
else:
    Sim = object  # two files are compared: nothing is run

SCENES = [
    *("a-own10", "a-own30", "a-cancel", "a-sell30", "a-never", "a-ownsell"),
    *(f"b-{due}-{back}" for due in (10, 40) for back in ("before", "after", "90")),
    *(f"c-{how}{back}" for how in ("never", "late5", "late30") for back in ("", "-back")),
    *("d-before", "d-after", "d-part", "d-part-back"),
]
SPAN, AFTER, WINDOW = 500.0, 300.0, 110.0


class Close(Sim):  # type: ignore[misc]
    def __init__(self, lots: int, lax: bool) -> None:
        self.due_at: dict[str, float] = {}
        self.over = self.late = self.short = 0
        self.bare, self._at, self.sold, self.longest = 0.0, None, None, 0.0
        self.fill_after: float | None = 0.0
        self.parts = self.first = ""
        self.arrives: list[tuple[float, Any]] = []
        self.fills: list[tuple[float, str, int | None]] = []
        self.who = ""
        self.bud: Any = None
        super().__init__(Path(tempfile.mkdtemp()), lots=lots)
        self.r.b.holds_lots_back = not lax
        self.r.b.position = self._position
        self.new_budget()
        for name in CALLS:
            self._meter(name)

    @property
    def now(self) -> float:
        return float(self.r.clock().timestamp())

    def new_budget(self) -> None:
        self.bud = self.r.b.budget = RateBudget(monotonic=lambda: self.r.clock().timestamp())

    def _position(self, symbol: str) -> Any:
        self.r.clock.t += dt.timedelta(seconds=self.call_s(self.age, "position"))
        self.land()
        return next((p for p in type(self.r.b).positions(self.r.b) if p.symbol == symbol), None)

    def _meter(self, name: str) -> None:
        real = getattr(self.r.b, name)

        def call(*a: Any, **k: Any) -> Any:
            if name == "place":
                pool = place_pool(a[0])
            elif name == "get" or name == "get_by_client_id":
                pool = "priority" if k.get("priority") else "lookup"
            elif name == "cancel":
                pool = "cancel" if k.get("protective", True) else "entry_cancel"
            else:
                pool = "protect" if name == "position" else "routine"
            try:
                self.bud.take(pool)
            except BudgetExhausted as e:
                if name in ("place", "cancel"):
                    raise RateLimited("local budget") from e
                raise TransportError("RATE_BUDGET") from e
            if name in ("place", "cancel") and self.store.down and self.age > WINDOW:
                self.late += 1
            if name != "place" or a[0].side != "sell" or a[0].type != "limit":
                return real(*a, **k)
            if self.store.down and self.r.gw.lease.outage_s() is not None:
                self.short += self.bud.held(self.t.trade_id) < 3
            how, self.first = self.first, ""
            if how:
                self.r.clock.t += dt.timedelta(seconds=self.call_s(self.age, name))
                self.land()
                self.log.append((self.age, "place", f"limit {a[0].qty} lost"))
                if how != "never":
                    self.arrives.append((self.now + float(how), a[0]))
                raise TransportError("timeout")
            out = real(*a, **k)
            self._sell_out(out.id)
            self.land()
            return self.r.b.view(self.r.b.orders[out.id])

        setattr(self.r.b, name, call)

    def _sell_out(self, oid: str) -> None:
        part, self.parts = self.parts, ""
        if part:
            self.fills.append((self.now, oid, 1))
        elif self.fill_after is not None:
            self.fills.append((self.now + self.fill_after, oid, None))

    def land(self) -> None:
        now, b = self.now, self.r.b
        for _, oid in self._landing:
            self.due_at.setdefault(oid, now + self.land_s)
        self._landing = []
        for x in [x for x in self.arrives if x[0] <= now]:
            self.arrives.remove(x)
            try:
                self._sell_out(type(b).place(b, x[1]).id)
            except BrokerRejected:
                pass  # it finds no free lots
        for f in [f for f in self.fills if f[0] <= now]:
            self.fills.remove(f)
            if f[1] in {x.id for x in b.working(OCC)}:
                b.fill(f[1], str(b.orders[f[1]].limit), f[2])
        for oid in [i for i, at in self.due_at.items() if at <= now]:
            del self.due_at[oid]
            if oid in {x.id for x in b.working(OCC)}:
                b._cancel_now(b.orders[oid])
        held, out = b.held_qty(OCC), sum(x.qty - x.filled for x in b.working(OCC) if x.side == "sell")
        self.over = max(self.over, out - held)
        if held > out:
            self._at = self._at or now
            self.bare = max(self.bare, now - self._at)
        else:
            self._at = None
        if held <= 0 and self.sold is None and self.t is not None:
            self.sold = now

    def poll(self) -> None:
        start = self.now
        super().poll()
        self.longest = max(self.longest, self.now - start)

    def close(self, who: str) -> None:
        self.who, r = who, self.r
        if who == "kill":
            r.kill(3)
            return
        gw = r.gw
        ahead = gw.lim.flat_before_close if who == "end" else gw.lim.option_flat_before_close
        gw._close_at = lambda: r.clock() + ahead - dt.timedelta(seconds=30)
        if who == "expiry":
            gw._is_expiry = lambda contract: True

    def new_process(self) -> None:
        self.r.holder = "execution.serve2"
        self.r.restart()
        self.r.sender.confirm_polls = 20
        self.new_budget()
        self.t = self.r.oms.trades[self.t.trade_id]
        if self.who != "kill":
            self.close(self.who)


def cell(scene: str, who: str, call_s: float, land: float, lax: bool) -> tuple[str, bool]:
    s = Close(2 if "part" in scene else 1, lax)
    s.lose()
    s.call_s = lambda _age, _name: call_s
    s.land_s = land
    s.r.pages.clear()
    rings: dict[str, float] = {}

    def on(until: Any, limit: float) -> None:
        end = s.now + limit
        while s.sold is None and s.now < end and not until():
            s.poll()
            for p in s.r.pages:
                if RINGS is None or p in RINGS:
                    rings.setdefault(p, s.now)

    back: float | None = None
    if scene in ("a-sell30", "a-never"):
        s.fill_after = 30.0 if scene == "a-sell30" else None
        on(lambda: bool(s.working("limit")), 60 - s.age)
    elif scene == "a-cancel":
        on(lambda: bool(s.sent("cancel", "stop")), 52 - s.age)
    else:
        due = {"a-own10": 10, "a-own30": 30, "a-ownsell": 30}.get(scene, 40 if scene.startswith("b-40") else 10)
        on(lambda: s.age >= due, 1000)
    if scene == "a-ownsell":
        s.fill_after = None
    if scene.startswith("c-"):
        s.first = scene.split("-")[1].removeprefix("late")
        if s.first != "never":
            s.first = str(float(s.first))
    s.parts = "one" if "part" in scene else ""
    if s.sold is not None:
        return (
            f"{scene} {who} call {call_s} lands {land:.0f} {'lax' if lax else 'strict'} | sold before it was due",
            False,
        )
    t0, n = s.now, len(s.sent("cancel", "stop"))
    s.close(who)
    if scene.endswith("back"):
        back = t0 + 60
    elif scene.endswith("-90"):
        back = t0 + 90
    if (scene.startswith("b-") and back is None) or scene in ("d-before", "d-after"):
        on(lambda: len(s.sent("cancel", "stop")) > n, 60)
        at = max(s.due_at.values(), default=s.now + land)  # when it lands
        at += -1 if scene.endswith("before") else 1
        if scene.startswith("d-"):
            on(lambda: s.now >= at, 1000)
            if s.sold is None:
                s.new_process()
            back = s.now + 20
        else:
            back = at
    if back is not None:
        s.at = [(back - s.store.good_at, lambda: setattr(s.store, "down", False))]
        on(lambda: not s.store.down, 1000)
    on(lambda: False, SPAN)
    stop = "sold" if s.sold is not None else "stop" if s.stop_rests(s.r.b.held_qty(OCC)) else "BARE"
    took, bare, poll = None if s.sold is None else s.sold - t0, s.bare, s.longest
    then = ""
    if s.sold is None and s.store.down:
        s.store.down, t1 = False, s.now
        on(lambda: False, AFTER)
        then = f", the store back: {'not sold' if s.sold is None else f'sold after {s.sold - t1:.0f}'}"
    codes = [f"{k}@{v - t0:.0f}" for k, v in rings.items()]
    bad = s.over > 0 or s.late > 0 or s.short > 0
    return (
        f"{scene} {who} call {call_s} lands {land:.0f} {'lax' if lax else 'strict'} | "
        f"{'NOT SOLD' if took is None else f'sold {took:.0f}'} | over {s.over} | bare {bare:.0f} | end {stop}{then} | poll {poll:.0f}"
        f" | cancels {len(s.sent('cancel', 'stop'))} stops {len(s.sent('place', 'stop'))} sells {len(s.sent('place', 'limit'))}"
        f" | after the window {s.late} | without its way back {s.short} | rings {' '.join(codes) or '-'}",
        bad,
    )


def rows(path: str) -> dict[str, dict[str, Any]]:
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        m = re.search(
            r"((?:[abcd]-\S+) \w+ call \S+ lands \d+ \w+) \| (NOT SOLD|sold \d+) \| over (\d+) \| bare (\d+) \| end (\w+).* \| poll (\d+)",
            line,
        )
        if m:
            key, sold, over, bare, end, poll = m.groups()
            out[key] = {
                "sold": None if sold == "NOT SOLD" else int(sold.split()[1]),
                **{"over": int(over), "bare": int(bare), "end": end, "poll": int(poll)},
            }
    return out


def compare(base: dict[str, Any], new: dict[str, Any]) -> int:
    worse, better = [], 0
    for key in sorted(base.keys() | new.keys()):
        a, b = base.get(key), new.get(key)
        if a is None or b is None:
            worse.append(f"{key}: only in one file")
            continue
        poll, why = max(a["poll"], b["poll"]), []
        if b["over"]:
            why.append(f"asked {b['over']} beyond what is held (base {a['over']})")
        if a["sold"] is not None and (b["sold"] is None or b["sold"] > a["sold"] + poll):
            why.append(f"sold {a['sold']} -> {b['sold']}")
        if b["end"] == "BARE" and a["end"] != "BARE":
            why.append(f"no stop at the end (base {a['end']})")
        if b["bare"] > a["bare"] + poll:
            why.append(f"bare {a['bare']} -> {b['bare']}")
        better += b["sold"] is not None and (a["sold"] is None or a["sold"] > b["sold"] + poll)
        if why:
            worse.append(f"{key} (a poll {poll}): " + "; ".join(why))
    print(*worse, sep="\n")
    print(
        f"{len(new)} cells, {len(worse)} worse by more than one poll, {better} sold sooner by more than one poll, not sold: "
        f"{sum(x['sold'] is None for x in base.values())} before, {sum(x['sold'] is None for x in new.values())} now"
    )
    return int(bool(worse))


def main(a: list[str]) -> int:
    if a[0] == "compare":
        return compare(rows(a[1]), rows(a[2]))
    asked = a[0].split(",")
    scenes = [x for x in SCENES if x in asked or x[0] in asked]
    calls = [float(x) for x in (a[2] if len(a) > 2 else "0.2,3,7,9,13").split(",")]
    lands = [float(x) for x in (a[3] if len(a) > 3 else "2,12,16,25,40").split(",")]
    n = bad = 0
    for scene, who, call_s, land, lax in itertools.product(scenes, a[1].split(","), calls, lands, (False, True)):
        try:
            line, wrong = cell(scene, who, call_s, land, lax)
        except Exception as e:
            line, wrong = (
                f"{scene} {who} call {call_s} lands {land:.0f} {'lax' if lax else 'strict'} | ERROR {type(e).__name__} {str(e)[:200]}",
                True,
            )
        n, bad = n + 1, bad + wrong
        print(("BAD " if wrong else "") + line, flush=True)
    print(f"{n} cells, {bad} bad", flush=True)
    return int(bad > 0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
