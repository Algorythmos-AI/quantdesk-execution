"""S4b: random answers around a sell: late, missing, doubled, contradicting; options and stocks with the entry's own stop;
a second trade in the same name after the first. Env: S4_FROM, S4_N, S4_SECS, S4_OUT, S4_LAX, S4_ONLY (send outcomes)."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from probe_s4_net import NetRig, h, occ, where
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.broker.stream import TradeUpdate

A = occ("ABC")


class Net2(NetRig):
    sends: Any = None  # called for each sell's body -> None or a mode

    def _raw(self, body: dict[str, Any]) -> httpx.Response:
        if len(body["symbol"]) > 6 or (self.lax and body["side"] == "sell"):
            res = super()._place(body)
            if len(body["symbol"]) <= 6 and res.status_code == 200:
                from quantdesk_execution.types import AssetClass
                self.b.orders[self.b.by_cid[body["client_order_id"]]].asset = AssetClass.STOCK
            return res
        from quantdesk_execution.types import AssetClass, OrderRequest, StopLoss
        d = lambda k: None if body.get(k) is None else Decimal(body[k])  # noqa: E731
        sl = body.get("stop_loss")
        req = OrderRequest(client_order_id=body["client_order_id"], symbol=body["symbol"], side=body["side"],
                           qty=int(body["qty"]), type=body["type"], tif=body["time_in_force"], asset_class=AssetClass.STOCK,
                           limit_price=d("limit_price"), stop_price=d("stop_price"),
                           stop_loss=None if sl is None else StopLoss(Decimal(sl["stop_price"]),
                                                                     Decimal(sl["limit_price"]) if sl.get("limit_price") else None))
        if req.side == "sell":
            q = self.b.held_qty(req.symbol)
            on = sum(x.qty - x.filled for x in self.b.working(req.symbol) if x.status != "held")
            if req.qty > q - on:
                self.oversell_tries.append((self.clock(), req.symbol, req.type, req.qty, q, on))
        try:
            o = self.b.place(req)
        except BrokerRejected as e:
            return httpx.Response(e.status or 403, json={"message": str(e.args[-1])})
        return httpx.Response(200, json=self.b.wire(self.b.orders[o.id]))

    def _place(self, body: dict[str, Any]) -> httpx.Response:
        mode = self.sends(body) if self.sends and body["side"] == "sell" and body["type"] in ("limit", "market") else None
        if mode is None:
            return self._raw(body)
        code, taken, after = mode
        if taken:
            if after:
                self.late.append((self.clock() + dt.timedelta(seconds=after), lambda: self._raw(body)))
            else:
                self._raw(body)
        if code == "timeout":
            raise httpx.ReadTimeout("lost")
        return httpx.Response(code, json={"message": "no"}, headers={"retry-after": "5"} if code == 429 else {})

    def answer(self, q: httpx.Request) -> httpx.Response:
        res = super().answer(q)
        if res.status_code == 200 and q.method == "GET" and "/v2/orders" in str(q.url.path):  # nested legs
            js = res.json()
            for o in [js] if isinstance(js, dict) else js:
                rec = self.b.orders.get(o.get("id", ""))
                if rec is not None and rec.legs and q.url.path != "/v2/orders":
                    o["legs"] = [self.b.wire(self.b.orders[x]) for x in rec.legs]
            return httpx.Response(200, json=js)
        return res


def leftover(r: Any) -> bool:
    """A closed trade has a sell or a stop that can still fill at the broker."""
    for t in r.oms.trades.values():
        if t.state == "closed":
            for c in (*t.protect_cids, *t.exit_cids):
                o = r.b.orders.get(r.b.by_cid.get(c, ""))
                if o is not None and statuses.can_fill(o.status) and o.status != "held":
                    return True
    return False


def night(seed: int, tmp: Path, lax: bool) -> dict[str, Any]:
    g = h("sells", seed)
    stock = g.random() < 0.35
    s = "ABC" if stock else A
    r = Net2(tmp)
    r.lax = lax
    r.armed_up()
    qty, extra = g.choice([1, 2, 3]), g.choice([0, 0, 1])
    how = g.choice(["exit", "exit", "flatten", "part", "kill"])
    only = os.environ.get("S4_ONLY")
    outcomes = [None, (429, False, 0), (429, True, 0), (429, True, g.choice([5, 15, 40, 90])), ("timeout", True, 0),
                ("timeout", False, 0), ("timeout", True, g.choice([5, 15, 40, 90])), (504, True, 0), (504, False, 0)]
    if only == "no429":
        outcomes = [x for x in outcomes if x is None or x[0] != 429]
    if only == "nolate":
        outcomes = [x for x in outcomes if x is None or not (x[2] and x[0] == 429)]
    plan = [g.choice(outcomes) for _ in range(g.choice([1, 1, 2]))]
    sent: list[Any] = []

    def sends(body: Any) -> Any:
        sent.append(plan[len(sent)] if len(sent) < len(plan) else None)
        return sent[-1]

    r.sends = sends
    start = [r.clock()]
    at = lambda: (r.clock() - start[0]).total_seconds()  # noqa: E731
    bucket, lasts = g.choice([2, 5, 10, 30, 90]), g.choice([20, 60, 150, 250])
    p = {k: g.choice([0, 0.3, 0.7, 1.0]) for k in ("id", "cid", "open", "list", "positions", "position")}
    on = [False]

    def fault(kind: str, key: str) -> Any:
        if not on[0] or not 0 <= at() < lasts or kind not in p:
            return None
        x = h("f", seed, kind, int(at() // bucket))
        if x.random() >= p[kind]:
            return None
        if kind in ("id", "cid"):
            return x.choice([504, 504, "before", 404])
        if kind in ("open", "list"):
            return x.choice(["stale", "short", "no_newest", "no_newest", "twice", "reversed", 504])
        return x.choice(["stale", "stale", 504]) if kind == "positions" else 504

    r.fault = fault
    out: dict[str, Any] = {"seed": seed, "stock": stock, "qty": qty, "extra": extra, "how": how, "over": [], "bare": 0.0, "eps": [],
                           "raise": [], "p": p, "bucket": bucket, "lasts": lasts}
    up = g.random() < 0.5
    queue: list[tuple[dt.datetime, Any]] = []

    def stream(o: Any) -> None:
        if not up:
            return
        for _ in range(g.choice([0, 1, 1, 2])):
            v = r.b.view(o)
            queue.append((r.clock() + dt.timedelta(seconds=g.choice([0, 0, 3, 20])), v))

    live, k0, last, ep = g.choice([0.0, 0.1, 0.5]), [0], [r.clock()], [0.0]
    stop_p, lep = float(os.environ.get("S4_STOP", 0.004)), [0.0]
    out["left"] = 0.0

    def watch() -> None:
        os_ = [o for o in r.b.orders.values() if o.symbol == s]
        bought = sum(o.filled for o in os_ if o.side == "buy")
        can = sum(o.qty if statuses.can_fill(o.status) else o.filled for o in os_ if o.side == "sell" and o.status != "held")
        now = r.clock()
        if can > bought and on[0]:
            z = [bought, can, sum(o.filled for o in os_ if o.side == "sell")]
            if not out["over"] or out["over"][-1][1:] != z:
                out["over"].append([round(at(), 1), *z])
        if on[0]:
            ep[0] = ep[0] + (now - last[0]).total_seconds() if can < bought else 0.0
            out["bare"] = max(out["bare"], round(ep[0], 1))
            lep[0] = lep[0] + (now - last[0]).total_seconds() if leftover(r) else 0.0
            out["left"] = max(out["left"], round(lep[0], 1))
        last[0] = now

    def market() -> None:
        while on[0] and k0[0] < int(at() // 3):
            k0[0] += 1
            x = h("m", seed, k0[0])
            for o in list(r.b.working(s)):
                if o.status == "held":
                    continue
                c = live if o.type != "stop" else stop_p
                q = x.choice([None, 1])
                if x.random() < c and r.b.held_qty(s) >= (q or o.qty - o.filled):
                    r.b.fill(o.id, str(o.limit or o.stop or 1), q)
                    stream(o)
        watch()

    r.on_time.append(market)
    r.gw.on_stream_state(up)

    def enter(n: int) -> Any:
        r.quotes.set(s, "19.98" if stock else "1.98", "20.00" if stock else "2.00")
        kw = dict(symbol="ABC", qty=qty, max_loss=100 + 200 * qty, ttl=60, decision_ts=r.clock().isoformat(), reason=f"SETUP{n}" if n else "SETUP")
        doc = (r.intent(engine="gap_hunter", limit=20.0, stop=19.0, **kw) if stock
               else r.intent(engine="options_clone", option=True, occ=s, limit=2.0, stop=1.5, **kw))
        r.gw._view()
        r.gw.reconcile_clean = True
        res = r.submit(doc)
        t = r.oms.trades.get(doc["intent_id"])
        if t is None:
            return res.codes
        b = [o for o in r.b.orders.values() if o.side == "buy" and o.symbol == s][-1]
        r.b.fill(b.id, str(b.limit))
        r.one_poll()
        return t

    t = enter(0)
    if isinstance(t, list):
        out["entry"] = t
        return out
    out["entry"] = "ok"
    for _ in range(10):
        r.one_poll()
    if extra:
        r.b.pos[s][0] += extra
    start[0] = r.clock()
    on[0], last[0] = True, r.clock()
    if how == "kill":
        r.kill(3)
    n = 1 if how == "part" else qty
    kw2 = dict(engine="gap_hunter", limit=19.9) if stock else dict(engine="options_clone", option=True, occ=s, limit=1.9)
    doc = r.intent("flatten" if how == "flatten" else "exit", symbol="ABC", qty=n, stop=None, reason="TIME", **kw2)
    post, second, asked2 = -9.0, g.random() < 0.4, None
    while at() < 420:
        try:
            if how != "kill" and post + 4 <= at() < 200:
                post = at()
                r.submit(dict(doc))
            r.clock.sleep(2.0)
            for x in r.quotes.q.values():
                x["ts"] = None
            r.beat()
            r.remember()
            for z in [z for z in queue if z[0] <= r.clock()]:
                queue.remove(z)
                r.gw._stream_q.append(TradeUpdate("fill", z[1], None, 0, None, "", ""))
            r.gw.poll()
            if second and how != "kill" and at() < 200 and r.oms.trades[t.trade_id].state == "closed":
                second = False
                old = on[0]
                f, r.fault = r.fault, lambda k, key: None
                t2 = enter(1)
                r.fault = f
                out["second"] = t2 if isinstance(t2, list) else "ok"
                on[0] = old
                last[0], ep[0] = r.clock(), 0.0
        except Exception as e:  # noqa: BLE001
            out["raise"].append([round(at(), 1), type(e).__name__, str(e)[:80]])
        watch()
    out["sent"] = [str(x) for x in sent]
    out["tries"] = [[round((x[0] - start[0]).total_seconds(), 1), *x[2:]] for x in r.oversell_tries]
    out["end_left"] = leftover(r)
    out["end"] = [*r.books(s), [(x.state, x.held) for x in r.oms.trades.values()]]
    out["pages"] = sorted({x for x in r.pages if "_T" not in x})
    if os.environ.get("S4_TRACE"):
        ev = [(c[0], "CALL", *c[1:]) for c in r.calls if c[1] not in ("account", "clock", "calendar")]
        ev += [(dt.datetime.fromisoformat(x[0]), "NOTE", *x[1:]) for y in r.oms.trades.values() for x in y.notes]
        for e in sorted(ev, key=lambda z: z[0]):
            print(round((e[0] - start[0]).total_seconds(), 1), *e[1:])
        for o in r.b.orders.values():
            print("ORDER", o.id, o.cid[-12:], o.side, o.type, o.qty, o.status, o.filled, round((o.submitted_at - start[0]).total_seconds(), 1))
    return out


def test_sells() -> None:
    a, n = int(os.environ.get("S4_FROM", 0)), int(os.environ.get("S4_N", 6))
    secs, f = float(os.environ.get("S4_SECS", 60)), os.environ.get("S4_OUT")
    t0, done = time.time(), 0
    print("\nCOPY", where())
    for seed in range(a, a + n):
        if time.time() - t0 > secs:
            break
        d = Path(tempfile.mkdtemp(prefix="s4b-"))
        try:
            o = night(seed, d, os.environ.get("S4_LAX") == "1")
        finally:
            shutil.rmtree(d, ignore_errors=True)
        if f:
            with open(f, "a") as fh:
                fh.write(json.dumps(o) + "\n")
        else:
            print("R1", json.dumps(o))
        done += 1
    print("SEEDS", done, "in", round(time.time() - t0, 1), "s")
