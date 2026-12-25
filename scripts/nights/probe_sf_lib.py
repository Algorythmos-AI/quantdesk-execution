"""Harness of the safety probes: the rig, a strict or lax broker, disk faults by file, crash points, invariants."""
from __future__ import annotations
import datetime as dt, errno, itertools, os
from decimal import Decimal
from pathlib import Path
from typing import Any
import pytest
from quantdesk_core import ledger
from doubles import rig as rigmod
from doubles.fake_broker import FakeBroker
from doubles.rig import OCC, Rig
from quantdesk_execution import gateway as gwmod
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.trades import TradeStore
from quantdesk_execution.risk import latches as latmod
from quantdesk_execution.types import AssetClass

SYM = "ABC"


class Died(BaseException):
    pass


class LaxBroker(FakeBroker):
    """Accepts a sell beyond what is free (and beyond what is held)."""

    def place(self, req):
        if req.side != "sell":
            return super().place(req)
        row = self.pos.setdefault(req.symbol, [0, Decimal(0), req.asset_class])
        q = row[0]
        row[0] = 10**9
        try:
            return super().place(req)
        finally:
            self.pos[req.symbol][0] = q


class H:
    def __init__(self, tmp: Path, mp: pytest.MonkeyPatch, *, lax=False, engines=("gap_hunter", "options_clone"), **kw):
        self.mp, self.full, self.k = mp, set(), None  # full: subset of {"trade","journal","latch","disarm"}
        self.n, self.trace = 0, []
        if lax:
            mp.setattr(rigmod, "FakeBroker", LaxBroker)
        mp.setattr(os, 'fsync', lambda fd: None)  # speed only: a crash here is a raise, not a power cut
        self.r = Rig(tmp, engines=engines, **kw)
        self.gen = itertools.count(2)
        self.viol: list[str] = []
        self.bare: dict[str, float] = {}
        self.worst: dict[str, float] = {}
        self.bare_log = []
        self.tries: list[tuple[str, str, int]] = []
        self.last_t = self.r.clock()
        self.r.clock.on_sleep.append(self.check)
        self.r.b.on_place.append(lambda q: self.tries.append((q.client_order_id[-4:], q.type, q.qty)))
        self._patch()

    # ---- faults
    def _enospc(self):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    def point(self, what):
        self.n += 1
        self.trace.append(what)
        if self.k is not None and self.n == self.k:
            self.k = None
            self.died_at = what
            raise Died

    def _patch(self):
        mp, h = self.mp, self
        save, app = TradeStore.save, ledger.append
        dw_l, dw_g = latmod.durable_write, gwmod.durable_write

        def tsave(st, t):
            h.point("save<")
            if "trade" in h.full:
                h._enospc()
            save(st, t)
            h.point("save>")

        def lapp(path, rec):
            h.point("jrnl<" + str(rec.get("event") or rec.get("type")))
            if "journal" in h.full:
                raise ledger.LedgerWriteError("no space")
            x = app(path, rec)
            h.point("jrnl>" + str(rec.get("event") or rec.get("type")))
            return x

        def lat(path, text):
            if "latch" in h.full:
                h._enospc()
            return dw_l(path, text)

        def dis(path, text):
            if "disarm" in h.full:
                h._enospc()
            return dw_g(path, text)

        mp.setattr(TradeStore, "save", tsave)
        mp.setattr(ledger, "append", lapp)
        mp.setattr(latmod, "durable_write", lat)
        mp.setattr(gwmod, "durable_write", dis)
        b = self.r.b
        place, cancel = b.place, b.cancel

        def p(req):
            h.point("place<" + req.client_order_id[-3:])
            o = place(req)
            h.check()
            h.point("place>" + req.client_order_id[-3:])
            return o

        def c(i, **kw):
            h.point("cancel<")
            x = cancel(i, **kw)
            h.point("cancel>")
            return x

        b.place, b.cancel = p, c

    # ---- what is true at the broker
    def owner(self, rec):
        rec = self.r.b.orders[rec.parent] if rec.parent else rec
        return rec.cid.rsplit("-", 1)[0] if rec.cid.startswith("qd-") else None

    def ledger_of(self):
        out = {}
        for o in self.r.b.orders.values():
            w = self.owner(o)
            if w is None:
                continue
            d = out.setdefault(w, dict(sym=o.symbol, bought=0, sold=0, stop=0, sell=0))
            if o.side == "buy":
                d["bought"] += o.filled
            else:
                d["sold"] += o.filled
                if statuses.can_fill(o.status) and o.status != "held":
                    d["stop" if o.type.startswith("stop") else "sell"] += o.qty - o.filled
        return out

    def check(self):
        now = self.r.clock()
        dt_s = (now - self.last_t).total_seconds()
        self.last_t = now
        L = self.ledger_of()
        for tid, d in L.items():
            held = d["bought"] - d["sold"]
            if held < 0:
                self._v(f"SOLD MORE THAN BOUGHT {d}")
            if d["stop"] + d["sell"] > max(held, 0):
                self._v(f"ORDERS OVER HELD held={held} {d}")
            if held > 0 and d["stop"] + d["sell"] < held:
                self.bare[tid] = self.bare.get(tid, 0) + dt_s
                self.worst[tid] = max(self.worst.get(tid, 0), self.bare[tid])
                if not self.bare_log or self.bare_log[-1][1] is not None:
                    self.bare_log.append([now.strftime("%H:%M:%S"), None])
            else:
                self.bare[tid] = 0
                if self.bare_log and self.bare_log[-1][1] is None:
                    self.bare_log[-1][1] = now.strftime("%H:%M:%S")
        for s in {d["sym"] for d in L.values()}:
            work = sum(o.qty - o.filled for o in self.r.b.working(s) if o.status != "held")
            if work > max(self.r.b.held_qty(s), 0):
                self._v(f"ACCOUNT ORDERS {work} OVER POSITION {self.r.b.held_qty(s)}")

    def _v(self, s):
        if not self.viol or self.viol[-1] != s:
            self.viol.append(s)

    # ---- driving
    def polls(self, n, s=2.0):
        for _ in range(n):
            self.r.clock.sleep(s)
            self.r.beat()
            self.r.gw.poll()
            self.check()

    def restart(self, wait=0.0):
        if wait:
            self.r.clock.sleep(wait)
        self.bare_log.append(["RESTART " + self.r.clock().strftime("%H:%M:%S"), ""])
        self.r.holder = f"execution.serve.{next(self.gen)}"
        self.r.restart()
        self.r.beat()

    def opened(self, qty=10, **kw):
        self.r.arm()
        doc, t = self.r.entered(qty=qty, **kw)
        return t

    def exit(self, limit=19.98, qty=10, **kw):
        return self.r.submit(self.r.intent("exit", qty=qty, limit=limit, stop=None, **kw))

    def T(self):
        return next(iter(self.r.oms.trades.values()))

    def orders(self):
        return [(o.cid[-3:] if o.cid.startswith("qd-") else "oto", o.type, o.qty, o.filled, o.status) for o in self.r.b.orders.values()]

    def notes(self, n=12):
        return [x[1:] for x in self.T().notes[-n:]]

    def show(self, title=""):
        print(f"\n--- {title}")
        for t in self.r.oms.trades.values():
            print("  trade", t.state, "held", t.held, "stop", t.stop_cid[-3:], t.stop_broker_id, "sells", t.sells)
        print("  pos", {k: v[0] for k, v in self.r.b.pos.items()}, "books", list(self.ledger_of().values()))
        print("  orders", self.orders())
        print("  VIOL", self.viol[:4], "worst bare", self.worst)
        print("  notes", self.notes())
