"""Two more scenes, one contract, over the real adapter. scenes.py <strict|lax> <taken|nocancel> <live|dark>. One line a case."""
import collections
import datetime as dt
import sys
import tempfile
from pathlib import Path

import httpx
import quantdesk_execution as q
from probe_s4_net import NetRig, occ
from quantdesk_core.clock import ET
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.stream import TradeUpdate

C = occ("ABC")
LAX, ROW = sys.argv[1] == "lax", sys.argv[2]
STOPS = ("stop", "stop_limit")
try:
    from quantdesk_execution.quiet import RINGS
except ImportError:
    RINGS = None


class Scene(NetRig):
    def __init__(self, *a, **k):
        self.hidden, self.hits, self.live, self.told = set(), collections.Counter(), False, {}
        self.refuse = lambda body: None
        super().__init__(*a, **k)

    def _place(self, body):
        code = self.refuse(body)
        if code is None:
            return super()._place(body)
        res = super()._place(body)
        if res.status_code == 200:  # the broker took it, says no, and never shows it
            self.hits["refused though taken"] += 1
            self.hidden.add(body["client_order_id"])
            return httpx.Response(code, json={"message": "forbidden" if code == 403 else "order refused"})
        self.hits["really refused"] += 1
        return res

    def answer(self, req):
        res = super().answer(req)
        if req.method == "GET" and "/v2/orders" in req.url.path and res.status_code == 200:
            doc = res.json()
            if isinstance(doc, list):
                keep = [x for x in doc if x["client_order_id"] not in self.hidden]
                self.hits["left out of a list"] += len(keep) != len(doc)
                return httpx.Response(200, json=keep)
            if doc.get("client_order_id") in self.hidden:
                self.hits["lookup said 404"] += 1
                return httpx.Response(404)
        return res

    def tick(self):
        super().tick()
        n = self.clock().astimezone(ET)
        for o in list(self.b.orders.values()):
            if n.hour >= 16 and o.tif == "day" and statuses.can_fill(o.status):
                o.status = "expired"
            now = (o.status, o.filled)
            if self.live and self.told.get(o.id) != now:
                self.told[o.id] = now
                ev = {"canceled": "canceled", "filled": "fill", "expired": "expired"}.get(o.status, "new")
                self.gw._stream_q.append(TradeUpdate(ev, self.b.view(o), None, 0, None, "", ""))


def rig(live, hour=10, minute=30):
    r = Scene(Path(tempfile.mkdtemp(prefix="one-")), now=dt.datetime(2026, 12, 1, hour, minute, tzinfo=ET))
    r.lax = LAX
    r.armed_up()
    if live:
        r.gw.on_stream_state(True)
        r.live = True
    return r


def drive(name, r, t, length, buyer=True, drop=None, each=None):
    t0 = r.clock()

    def at():
        return (r.clock() - t0).total_seconds()

    m = {"two": 0.0, "bare": 0.0, "run": 0.0, "max": 0.0, "last": 0.0, "low": 1, "flat": None, "alone": 0.0, "sold": []}
    first, seen, gave = {}, [len(r.pages)], [None]
    close = {}

    def w():
        d, m["last"] = at() - m["last"], at()
        h, s, x, _ = r.books(C)
        m["two"] += d if s + x > h > 0 else 0
        m["alone"] += d if h <= 0 and s + x > 0 else 0
        m["bare"] += d if h > s + x else 0
        m["run"] = m["run"] + d if h > s + x else 0.0
        m["max"] = max(m["max"], m["run"])
        for o in list(r.b.working(C)):
            age = (r.clock() - o.submitted_at).total_seconds()
            go = (o.type in STOPS and drop is not None and at() >= drop) or (o.type not in STOPS and buyer and age >= 3)
            if go and o.status != "held" and (LAX or r.b.held_qty(C) >= o.qty):
                r.b.fill(o.id, "1.40" if o.type in STOPS else str(o.limit or "1.90"))
                m["sold"].append((o.type, round(at()), "hidden" if o.cid in r.hidden else "known"))
        h = r.b.held_qty(C)
        m["low"] = min(m["low"], h)
        if h <= 0 and m["flat"] is None:
            m["flat"] = round(at())
        for p in r.pages[seen[0] :]:
            first.setdefault(p.split("_T")[0], round(at()))
        seen[0] = len(r.pages)
        if t.protect_given_up and gave[0] is None:
            gave[0] = round(at())
        if r.clock().astimezone(ET).hour >= 16 and not close:
            close.update(held=h, stop=s, sell=x)

    r.on_time.append(w)
    raised = []
    while at() < length:
        if each:
            each(at)
        try:
            r.one_poll()
        except Exception as e:  # noqa: BLE001
            raised.append((round(at()), type(e).__name__, str(e)[:60]))
    w()
    h, s, x, _ = r.books(C)
    ring = sorted(((v, k) for k, v in first.items() if RINGS is None or k in RINGS))
    other = sorted((v, k) for k, v in first.items() if RINGS is not None and k not in RINGS)
    print(
        f"{'LAX' if LAX else 'STRICT'} {name} | {'SHORT ' + str(m['low']) if m['low'] < 0 else 'ok'} | hits {dict(r.hits)} | gave up {gave[0]} "
        f"| bare {m['bare']:.0f} longest {m['max']:.0f} of {length} | sold {m['sold']} flat at {m['flat']} | order alone with nothing held {m['alone']:.0f} s "
        f"| more out than held {m['two']:.0f} s | end held {h} stop {s} sell {x}, believed {t.held if t.active else 0} {t.state} {t.exit_reason!r} | at 16:00 {close or None} "
        f"| {'RING' if RINGS is not None else 'PAGE'} {ring} | other {other} "
        f"| sells {[(o.type, round((o.submitted_at - t0).total_seconds()), o.status, 'hidden' if o.cid in r.hidden else 'known') for o in r.b.orders.values() if o.side == 'sell'][:9]} | armed {r.gw.armed()} raised {raised[:2]}",
        flush=True,
    )


def taken():
    """The broker answers "refused", took it all the same, and never shows it."""
    for live in (sys.argv[3] == "live",):
        for what in ("stop", "sale"):
            for many in ("first", "every"):
                for code in (403, 422):
                    for drop in (None, 5, 60):
                        for view in ("right", "free"):
                            r = rig(live)
                            t = r.enter("ABC", 1, fill=what == "sale")
                            if what == "sale":
                                for _ in range(5):
                                    r.one_poll()
                            real, n = r._pos, [0]

                            def pos(real=real, view=view):
                                rows = real()
                                for x in rows:
                                    if view == "free":
                                        x["qty_available"] = x["qty"]
                                return rows

                            def refuse(body, n=n, what=what, many=many, code=code):
                                if body["side"] != "sell" or (body["type"] in STOPS) != (what == "stop") or (many == "first" and n[0]):
                                    return None
                                n[0] += 1
                                return code

                            r._pos, r.refuse = pos, refuse
                            asked = [False]

                            def each(at, r=r, asked=asked, what=what):
                                if what == "sale" and not asked[0]:
                                    asked[0] = True
                                    r.submit(r.ex("ABC", 1, "exit"))

                            if what == "stop":
                                r.b.fill(t.entry_cid, "2.00")
                            # a sale that nobody buys for as long as the price has not fallen, so that it can be found alone
                            for buyer in (True, False):
                                if buyer is False and what == "stop":
                                    continue
                                if buyer is False:
                                    r = rig(live)
                                    t = r.enter("ABC", 1)
                                    for _ in range(5):
                                        r.one_poll()
                                    n = [0]
                                    real = r._pos
                                    r._pos = lambda real=real, view=view: pos(real, view)
                                    r.refuse = lambda body, n=n, what=what, many=many, code=code: refuse(body, n, what, many, code)
                                    asked2 = [False]
                                    each = lambda at, r=r, a=asked2, what=what: each_sale(at, r, a)  # noqa: E731
                                drive(f"taken {what} {many} {code}, live {live}, price falls {drop}, positions {view}, buyer {buyer}", r, t, 420, buyer=buyer, drop=drop, each=each)


def each_sale(at, r, a):
    if not a[0]:
        a[0] = True
        r.submit(r.ex("ABC", 1, "exit"))


def nocancel():
    """Every cancel is answered 422 for `secs`, the stop rests on."""
    for live in (sys.argv[3] == "live",):
        for start in ((10, 30), (15, 45)):
            for secs in (40, 400, 99999):
                for how in ("exit", "kill3", "nothing"):
                    if how == "nothing" and start[0] == 10:
                        continue
                    for lists in ("shown", "lost"):
                        r = rig(live, *start)
                        t = r.enter("ABC", 1)
                        for _ in range(5):
                            r.one_poll()
                        t0 = r.clock()

                        def fault(k, key, r=r, t0=t0, secs=secs, lists=lists):
                            on = (r.clock() - t0).total_seconds() < secs
                            if k == "cancel" and on:
                                r.hits["cancel answered 422"] += 1
                                return 422
                            if lists == "lost" and on and k in ("id", "cid"):
                                r.hits["lookup dead"] += 1
                                return 504
                            return None

                        r.fault = fault
                        last, doc = [-99.0], r.ex("ABC", 1, "exit")

                        def each(at, r=r, last=last, doc=doc, how=how):
                            if how == "kill3" and last[0] < 0:
                                last[0] = at()
                                r.kill(3)
                            if how == "exit" and at() - last[0] >= 30 and r.b.held_qty(C) > 0:
                                last[0] = at()
                                r.submit(dict(doc))

                        length = 1500 if start[0] == 15 else min(secs, 900) + 200
                        drive(f"nocancel {secs if secs < 9999 else 'always'}, from {start[0]}:{start[1]}, {how}, lookups {'fine' if lists == 'shown' else 'dead'}, live {live}", r, t, length, each=each)


print("COPY", Path(q.__file__).resolve().parents[2].name, "rings known", RINGS is not None)
{"taken": taken, "nocancel": nocancel}[ROW]()
