"""One contract, over the real adapter. rows.py <strict|lax> <held|plain|notfound>. One line a case."""
import datetime as dt
import sys
import tempfile
from pathlib import Path

import httpx
import quantdesk_execution as q
from probe_s4_net import NetRig, occ
from quantdesk_core.clock import ET

C = occ("ABC")
LAX, ROW = sys.argv[1] == "lax", sys.argv[2]
try:
    from quantdesk_execution.quiet import RINGS
except ImportError:
    RINGS = None
STOPS = ("stop", "stop_limit")


class Lot(NetRig):
    hide = staticmethod(lambda: False)

    def answer(self, req):
        res = super().answer(req)
        if req.method == "GET" and req.url.path == "/v2/orders" and res.status_code == 200 and self.hide():
            return httpx.Response(200, json=[x for x in res.json() if x["side"] != "sell"])
        return res


def rig():
    r = Lot(Path(tempfile.mkdtemp(prefix="one-")), now=dt.datetime(2026, 12, 1, 10, 30, tzinfo=ET))
    r.lax = LAX
    r.armed_up()
    return r


def drive(name, r, t, length, buyer=True, drop=None, each=None):
    """drop: from this second on the market is under every stop, so each stop that works fills."""
    t0 = r.clock()
    at = lambda: (r.clock() - t0).total_seconds()  # noqa: E731
    m = {"two": 0.0, "two_from": None, "bare": 0.0, "run": 0.0, "max": 0.0, "low": 1, "gone": None, "last": 0.0, "sold": []}
    first, seen, gave = {}, len(r.pages), [None]

    def w():
        nonlocal seen
        d, m["last"] = at() - m["last"], at()
        h, s, x, _ = r.books(C)
        if s + x > max(h, 0):
            m["two"] += d
            m["two_from"] = m["two_from"] if m["two_from"] is not None else round(at())
        if h > s + x:
            m["bare"] += d
            m["run"] += d
            m["max"] = max(m["max"], m["run"])
        else:
            m["run"] = 0.0
        for o in list(r.b.working(C)):
            if o.status == "held":
                continue
            age = (r.clock() - o.submitted_at).total_seconds()
            go = (o.type in STOPS and drop is not None and at() >= drop) or (o.type not in STOPS and buyer and age >= 3)
            if go and (LAX or r.b.held_qty(C) >= o.qty):
                r.b.fill(o.id, "1.40" if o.type in STOPS else str(o.limit or "1.90"))
                m["sold"].append((o.type, round(at())))
        m["low"] = min(m["low"], r.b.held_qty(C))
        if r.b.held_qty(C) <= 0 and m["gone"] is None:
            m["gone"] = round(at())
        for p in r.pages[seen:]:
            first.setdefault(p.split("_T")[0], round(at()))
        seen = len(r.pages)
        if t.protect_given_up and gave[0] is None:
            gave[0] = round(at())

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
    ring = {k: v for k, v in first.items() if RINGS is None or k in RINGS}
    print(
        f"{'LAX   ' if LAX else 'STRICT'} {name} | {'SHORT' if m['low'] < 0 else 'ok'} | gave up {gave[0]} | no stop/sell {m['bare']:.0f} s, longest {m['max']:.0f} "
        f"of {length} | sold {m['sold']} flat at {m['gone']} | end held {r.b.held_qty(C)} believed {t.held if t.active else 0} {t.state} {t.exit_reason!r} "
        f"| two out {m['two']:.0f} s from {m['two_from']} | over-asks refused/taken {len(r.oversell_tries)} "
        f"| {'RING' if RINGS is not None else 'PAGE'} {sorted(ring.items(), key=lambda z: z[1])} | other {sorted((v, k) for k, v in first.items() if k not in ring)} "
        f"| sells {[(x.type, round((x.submitted_at - t0).total_seconds()), x.status) for x in r.b.orders.values() if x.side == 'sell']} | armed {r.gw.armed()} raised {raised[:2]}",
        flush=True,
    )


def held():
    """The old stop rests, the service loses sight of it and sends another, which is refused for its lots."""
    for secs in (40, 400):
        for ends in (None, 20, secs + 30):
            for view in ("free", "right"):
                for ask in ("move", "exit"):
                    r = rig()
                    t = r.enter("ABC", 1)
                    t0 = r.clock()
                    at = lambda: (r.clock() - t0).total_seconds()  # noqa: B023, E731
                    free, real = r._pos(), r._pos
                    for x in free:
                        x["qty_available"] = "1"
                    if view == "free":
                        r._pos = lambda: free if at() < secs and r.b.held_qty(C) > 0 else real()  # noqa: B023
                    r.fault = lambda k, key: (  # noqa: B023
                        None if at() >= secs else "before" if k == "cancel" else 504 if k in ("id", "cid") else "short" if k in ("open", "list") else None
                    )
                    st = {"asked": False, "ended": False}

                    def each(now, r=r, st=st, ask=ask, ends=ends):
                        if not st["asked"]:
                            st["asked"] = True
                            r.submit(
                                r.ex("ABC", 1, "exit") if ask == "exit" else
                                r.intent("protect", engine="options_clone", symbol="ABC", option=True, occ=C, qty=1, limit=None, stop=1.7, reason="TRAIL")
                            )
                        if ends is not None and now() >= ends and not st["ended"]:
                            st["ended"] = True
                            old = min((o for o in r.b.orders.values() if o.side == "sell"), key=lambda o: o.submitted_at)
                            if old.status == "new":
                                old.status = "canceled"

                    drive(f"held blind {secs} s, {ask}, positions {view}, old stop ends {ends}", r, t, secs + 300, each=each)


def plain():
    """Every stop is refused for a reason of the broker's own; with `all`, every sell is."""
    for code, text in ((403, "forbidden"), (422, "order type refused")):
        for secs in (40, 400):
            for when in ("first", "later"):
                for what in ("stops", "all"):
                    for buyer in (True, False):
                        r = rig()
                        t = r.enter("ABC", 1, fill=when == "later")
                        if when == "later":
                            for _ in range(5):
                                r.one_poll()
                        t0, op = r.clock(), r._place

                        def pl(body, op=op, r=r, t0=t0, secs=secs, what=what, code=code, text=text):
                            if body["side"] == "sell" and (what == "all" or body["type"] in STOPS) and (r.clock() - t0).total_seconds() < secs:
                                return httpx.Response(code, json={"message": text})
                            return op(body)

                        r._place = pl
                        if when == "first":
                            r.b.fill(t.entry_cid, "2.00")
                        else:
                            for o in list(r.b.working(C)):
                                o.status = "canceled"
                        drive(f"plain {code} {secs} s, {when} stop, refuses {what}, buyer {buyer}", r, t, secs + 300, buyer=buyer)


def notfound():
    """The stop rests, but every lookup of a sell answers 404. `hidden`: the order lists come without it too."""
    for secs in (40, 400):
        for lists in ("shown", "hidden", "dead"):
            for view in ("right", "free"):
                for ack in ("told", "lost"):
                    for drop in (None, 28, 45, 100):
                        if drop is not None and drop > secs + 60:
                            continue
                        r = rig()
                        t = r.enter("ABC", 1, fill=False)
                        t0 = r.clock()
                        at = lambda: (r.clock() - t0).total_seconds()  # noqa: B023, E731
                        real = r._pos
                        used = [0]

                        def pos(at=at, real=real, secs=secs, view=view):
                            rows = real()
                            if view == "free" and at() < secs:
                                for x in rows:
                                    x["qty_available"] = x["qty"]
                            return rows

                        r._pos = pos

                        def fault(k, key, at=at, r=r, secs=secs, ack=ack, lists=lists, used=used):
                            if at() >= secs:
                                return None
                            if k in ("id", "cid"):
                                o = r.b.orders.get(r.b.by_cid.get(key, key))
                                return 404 if o is None or o.side == "sell" else None
                            if k == "place" and ack == "lost" and not used[0]:
                                used[0] = 1
                                return "after"
                            if lists == "dead" and k in ("open", "list") and any(o.side == "sell" for o in r.b.orders.values()):
                                return 504
                            return None

                        r.fault = fault
                        r.hide = lambda at=at, secs=secs, lists=lists: lists == "hidden" and at() < secs
                        r.b.fill(t.entry_cid, "2.00")
                        drive(f"notfound {secs} s, lists {lists}, positions {view}, answer {ack}, price falls {drop}", r, t, secs + 200, drop=drop)


print("COPY", Path(q.__file__).resolve().parents[2].name, "rings known", RINGS is not None)
{"held": held, "plain": plain, "notfound": notfound}[ROW]()
