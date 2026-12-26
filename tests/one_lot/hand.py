"""The owner sells the one lot by hand at the broker while the order service lives. One json line a case.
hand.py <strict|lax> <where> <live|dark>. where: rest | end-nobuyer | end-refused | end-net | kill-nobuyer | kill-refused | kill-net
steps: a = sell, the stop left alone; b2 / b45 = cancel every order, wait 2 / 45 s, sell; c = cancel, sell at once, again if refused, and
cancel what is left afterwards; d = the order service stopped first, then as c, and started again 400 s later."""
import collections
import datetime as dt
import json
import sys
import tempfile
import time
from pathlib import Path

LAX, WHERE, LIVE = sys.argv[1] == "lax", sys.argv[2], sys.argv[3] == "live"
ONE = sys.argv[4].split(",") if len(sys.argv) > 4 else None
sys.argv = ["scenes.py", sys.argv[1], "none", sys.argv[3]]
import httpx  # noqa: E402
import quantdesk_execution as q  # noqa: E402
from doubles.fake_broker import Rec  # noqa: E402
from probe_s4_net import NetRig, occ  # noqa: E402
from quantdesk_core.clock import ET  # noqa: E402
from quantdesk_execution.broker import statuses  # noqa: E402
from quantdesk_execution.broker.stream import TradeUpdate  # noqa: E402
from quantdesk_execution.types import AssetClass  # noqa: E402

C = occ("ABC")
STOPS = ("stop", "stop_limit")
try:
    from quantdesk_execution.quiet import RINGS
except ImportError:
    RINGS = None


class R(NetRig):
    no_sale, live, down = False, False, False

    def __init__(self, *a, **k):
        self.told, self.refusals = {}, 0
        super().__init__(*a, **k)

    def _place(self, body):
        if self.no_sale and body["side"] == "sell" and body["type"] not in STOPS:
            self.refusals += 1
            return httpx.Response(403, json={"message": "forbidden"})
        return super()._place(body)

    def tick(self):
        super().tick()
        n = self.clock().astimezone(ET)
        for o in list(self.b.orders.values()):
            if n.hour >= 16 and o.tif == "day" and statuses.can_fill(o.status):
                o.status = "expired"
            now = (o.status, o.filled)
            if self.live and not self.down and self.told.get(o.id) != now:
                self.told[o.id] = now
                self.gw._stream_q.append(TradeUpdate({"canceled": "canceled", "filled": "fill", "expired": "expired"}.get(o.status, "new"), self.b.view(o), None, 0, None, "", ""))


def case(step, phase, hand_fill, drop, view):
    kill = WHERE.startswith("kill")
    h, m, asks, end = (15, 20, 360, 3000) if WHERE == "rest" else (15, 46, 390, 1500) if not kill else (14, 30, 320, 1300)
    asks += phase
    r = R(Path(tempfile.mkdtemp(prefix="hand-")), now=dt.datetime(2026, 12, 1, h, m, tzinfo=ET))
    r.lax = LAX
    r.armed_up()
    if LIVE:
        r.gw.on_stream_state(True)
        r.live = True
    t = r.enter("ABC", 1)
    t0 = r.clock()

    def at():
        return (r.clock() - t0).total_seconds()

    how = WHERE.split("-")[1] if "-" in WHERE else ""
    s = {"low": 1, "alone": 0.0, "two": 0.0, "last": 0.0, "log": [], "sold": [], "asked": None, "hand_sold": None, "cancelled": False, "try": -99.0, "tries": 0, "tidied": False,
         "back": False, "after_stops": 0, "bare": 0.0}
    first, seen, by_hand = {}, [len(r.pages)], set()

    def healthy():
        return s["hand_sold"] is not None and at() > s["hand_sold"] + 120

    def fault(kind, key):
        if r.down:
            return 504
        if how == "net" and at() > (10 if kill else 200) and not healthy():
            return 504
        if view == "late" and kind == "positions" and s["hand_sold"] is not None and at() < s["hand_sold"] + 30:
            return "stale"
        return None

    r.fault = fault

    def sell():
        s["tries"] += 1
        s["try"] = at()
        held = r.b.held_qty(C)
        out = sum(o.qty - o.filled for o in r.b.working(C) if o.status != "held")
        if held < 1 or (not LAX and out >= held):
            s["log"].append([round(at(), 1), "hand sale REFUSED", f"held {held} out {out}"])
            return
        o = Rec(r.b._id(), f"hand-{s['tries']}", C, "sell", 1, "market", "day", None, None, AssetClass.OPTION, submitted_at=r.clock())
        r.b.orders[o.id] = o
        r.b.by_cid[o.cid] = o.id
        by_hand.add(o.id)
        s["asked"] = at()
        s["log"].append([round(at(), 1), "hand sale in", f"held {held} out {out}"])

    def cancel_all(why):
        for o in list(r.b.working(C)):
            if o.id not in by_hand and o.status != "held":
                s["log"].append([round(at(), 1), why, o.type])
                r.b._cancel_now(o)

    def owner():
        a = at() - asks
        if step == "d" and a >= -10 and not r.down and not s["back"]:
            r.down = True
            s["log"].append([round(at(), 1), "service stopped", ""])
        if a < 0:
            return
        gap = {"a": 0, "b2": 2, "b45": 45, "c": 0, "d": 5}[step]
        if step != "a" and not s["cancelled"]:
            s["cancelled"] = True
            cancel_all("hand cancel")
        if s["asked"] is None and a >= gap and r.b.held_qty(C) > 0:
            if s["tries"] == 0:
                sell()
            elif step in ("c", "d") and s["tries"] < 5 and at() - s["try"] >= 5:
                cancel_all("hand cancel again")
                sell()
        if step in ("c", "d") and s["hand_sold"] is not None and not s["tidied"] and at() >= s["hand_sold"] + 5:
            s["tidied"] = True
            cancel_all("hand tidy")

    def w():
        d, s["last"] = at() - s["last"], at()
        owner()
        held = r.b.held_qty(C)
        out = sum(o.qty - o.filled for o in r.b.working(C) if o.status != "held")
        s["alone"] += d if held <= 0 < out else 0
        s["two"] += d if out > held > 0 else 0
        s["bare"] += d if held > out else 0
        for o in list(r.b.working(C)):
            if o.status == "held":
                continue
            age = (r.clock() - o.submitted_at).total_seconds()
            if o.id in by_hand:
                go = age >= hand_fill
            elif o.type in STOPS:
                go = drop is not None and s["asked"] is not None and at() >= s["asked"] + drop
            else:
                go = age >= 3 and (how != "nobuyer" or healthy())
            if go and (LAX or r.b.held_qty(C) >= o.qty):
                r.b.fill(o.id, "1.40" if o.type in STOPS else str(o.limit or "1.90"))
                who = "HAND" if o.id in by_hand else "stop" if o.type in STOPS else "service"
                s["sold"].append([who, round(at(), 1)])
                if who == "HAND":
                    s["hand_sold"] = at()
        s["low"] = min(s["low"], r.b.held_qty(C))
        for p in r.pages[seen[0]:]:
            first.setdefault(p.split("_T")[0], round(at() - asks))
        seen[0] = len(r.pages)

    r.on_time.append(w)
    raised, killed = [], False
    while at() < end:
        if kill and not killed and at() >= 15:
            killed = True
            r.kill(3)
        r.no_sale = how == "refused" and not healthy()
        if r.down:
            r.clock.sleep(1.0)
            if at() > asks + 400:
                r.down, s["back"] = False, True
                try:
                    r.restart()
                except Exception as e:  # noqa: BLE001
                    raised.append([round(at()), "restart", type(e).__name__, str(e)[:80]])
            continue
        try:
            r.one_poll()
        except Exception as e:  # noqa: BLE001
            raised.append([round(at()), type(e).__name__, str(e)[:80]])
    w()
    left = [[o.type, o.tif, o.status] for o in r.b.working(C) if o.status != "held"]
    try:
        trades = [[x.state, x.held if x.active else 0, x.exit_reason] for x in r.oms.trades.values()]
    except Exception as e:  # noqa: BLE001
        trades = [repr(e)[:80]]
    after = [o.type for o in r.b.orders.values() if o.side == "sell" and s["hand_sold"] is not None and o.id not in by_hand and (o.submitted_at - t0).total_seconds() > s["hand_sold"]]
    return {"where": WHERE, "lax": LAX, "live": LIVE, "step": step, "phase": phase, "hand_fill": hand_fill, "drop": drop, "view": view, "low": s["low"], "sold": s["sold"], "held_end": r.b.held_qty(C),
            "left": left, "alone": round(s["alone"]), "two": round(s["two"]), "bare": round(s["bare"]), "hand": s["log"], "asks": round(asks), "service_after": after, "trades": trades,
            "rings": sorted((v, k) for k, v in first.items() if RINGS is None or k in RINGS), "refusals": r.refusals, "armed": bool(r.gw.arming is not None), "raised": raised[:2],
            "orders": [[o.type, round((o.submitted_at - t0).total_seconds()), o.status] for o in r.b.orders.values() if o.side == "sell"][:12]}


print("CODE", Path(q.__file__).resolve().parents[2].name, flush=True)
w0 = time.time()
n = 0
import os  # noqa: E402
for step in os.environ.get("STEP", "a,b2,b45,c,d").split(","):
    for phase in (0, 11):
        for hand_fill in (1, 20):
            for drop in (None, 3, 60):
                for view in ("right", "late"):
                    if ONE and [step, str(phase), str(hand_fill), str(drop), view] != ONE:
                        continue
                    n += 1
                    try:
                        print("H " + json.dumps(case(step, phase, hand_fill, drop, view), default=str), flush=True)
                    except Exception as e:  # noqa: BLE001
                        import traceback
                        print("RIGERROR", step, phase, hand_fill, drop, view, type(e).__name__, str(e)[:200], traceback.format_exc()[-400:].replace("\n", " / "), flush=True)
print("SECS", round(time.time() - w0, 1), "CASES", n, dict(collections.Counter()))
