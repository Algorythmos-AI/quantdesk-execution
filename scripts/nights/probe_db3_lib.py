"""Safety probe: one scripted night. Judged at the broker and at the lease table, never from the gateway's state.
Runs unchanged on the base (no import of the new modules)."""
from __future__ import annotations
import contextlib, datetime as dt, itertools, json, os, random, re, shutil, tempfile
from pathlib import Path
from typing import Any
os.fsync = lambda fd: None  # speed only
from doubles.rig import Rig, Clock, ET
from quantdesk_execution.broker import alpaca, statuses
from quantdesk_execution.broker.base import BrokerRejected, TransportError, RateLimited
from quantdesk_execution.broker.budget import RateBudget, BudgetExhausted
from quantdesk_execution.lease import lease as lm
from quantdesk_execution.lease.lease import Held, Lease
from quantdesk_execution.oms.manager import OmsConfig

NEW = hasattr(lm, "LeaseLockHeld")
OCCS = ["ABC261204C00020000", "DEF261204C00030000", "GHI261204C00040000", "JKL261204C00050000", "MNO261204C00060000"]
UND = ["ABC", "DEF", "GHI", "JKL", "MNO"]
WINDOW = 110.0


from quantdesk_execution.gateway import Gateway
Gateway._keep_states = lambda self: None  # a report for the engines' reads: costs time, sends nothing


class Crash(BaseException):
    pass


class Store:
    """The table is the truth (`row`); the way to it has a mode. One failing wait of 2 s a turn, as the bounded store."""
    def __init__(self, n: "Night") -> None:
        self.n, self.clock = n, n.clock
        self.row: list[Any] | None = None
        self.late_s = 0.0
        self.left = 2.0; self.failed = False
        self.pend: Any = None     # (started, done_at, holder, ttl, executed) a call that went on
        self.good_at: float | None = None
        self.last_at: float | None = None
        self.fail_polls = 0
        self.ans_at = 0.0
    def new_turn(self) -> None:
        self.left, self.failed = 2.0, False
    @contextlib.contextmanager
    def turn(self):
        yield
    # server side
    def _upsert(self, holder, ttl):
        now, r = self.clock(), self.row
        if r is None: self.row = [holder, 1, now + ttl]
        elif r[0] == holder and r[2] > now: r[2] = now + ttl
        elif r[0] == holder or r[2] <= now: self.row = [holder, r[1] + 1, now + ttl]
        else: return None
        self.n.mark_owner()
        return Held(self.row[1], self.row[2])
    def _wait(self, s):
        self.n.pass_time(s); self.left -= s
    def _fail(self, wait):
        if self.failed: raise ConnectionError("failed in this turn")
        if wait: self._wait(max(min(wait, self.left), 0))
        self.failed = True
        raise ConnectionError("store")
    def acquire(self, ref, holder, ttl):
        n = self.n
        if self.failed: raise ConnectionError("failed in this turn")
        mode, arg = n.mode()
        at = n.t
        self.late_s = 0.0
        if self.pend is not None and NEW:
            st, done, h, ex = self.pend
            if n.t < done:
                w = min(done - n.t, self.left)
                if n.t - st >= 2.0: w = min(w, 0.05)
                if n.t + w < done:
                    if n.t - st >= 10: self.pend = None
                    self._fail(w)
                self._wait(w)
            self.pend = None
            if h == holder:
                got = ex[0] if ex else self._upsert(holder, ttl); self.ans_at = st
                if got is not None: self.late_s = at - st; self.good_at = st; self.last_at = n.t
                return got
        if mode == "up":
            got = self._upsert(holder, ttl)
        elif mode == "slow":
            d = float(arg)
            if d <= self.left:
                self._wait(d / 2); got = self._upsert(holder, ttl); self._wait(d / 2)
            else:
                # the server carries it out at d/2, the answer comes at d
                ex: list[Any] = []
                n.later(n.t + d / 2, lambda: ex.append(self._upsert(holder, ttl)))
                self.pend = (at, at + d, holder, ex) if NEW and d < 10 else None
                self._fail(2.0)
        elif mode == "freeze": self._fail(2.0)
        elif mode == "stop": self._fail(0.0)
        elif mode == "drop":      # carried out, the answer is lost
            self._upsert(holder, ttl); self._fail(2.0)
        elif mode == "lockheld":  # our own old session holds the lock; the row can be read
            r = self.row
            if r and r[0] == holder and r[2] > self.clock():
                if NEW: raise lm.LeaseLockHeld(r[1])
                raise ConnectionError("lock")
            self.ans_at = at
            return None
        elif mode == "readonly": self._fail(0.0)  # the bounded store then answers nothing more in this turn
        else: raise AssertionError(mode)
        self.ans_at = at
        if got is not None: self.good_at = at; self.last_at = n.t
        return got
    def current(self, ref):
        if self.failed: raise ConnectionError("failed in this turn")
        mode, arg = self.n.mode()
        if mode in ("freeze", "drop"): self._fail(2.0)
        if mode == "stop": self._fail(0.0)
        if mode == "slow":
            if float(arg) > self.left: self._fail(2.0)
            self._wait(float(arg))
        if self.pend is not None and NEW: self._fail(0.05)
        r = self.row
        return None if r is None else (r[0], r[1], r[2] > self.clock())


CALLS = {"account": "routine", "open_orders": "routine", "positions": "routine", "position": "protect", "clock": "routine",
         "get": None, "get_by_client_id": None, "orders_since": "routine", "place": None, "cancel": None}
EP = {"account": "a", "open_orders": "o", "positions": "p", "position": "p", "clock": "c", "get": "o", "get_by_client_id": "oc", "orders_since": "o"}
OWN_WAIT = hasattr(alpaca, "ONE_ORDER")  # this commit's adapter gives the reads of an order by its id a wait of their own
if OWN_WAIT: EP["get"] = "g"


class Night:
    def __init__(self, sc: dict[str, Any], keep: bool = False) -> None:
        self.sc = sc
        self.tmp = Path(tempfile.mkdtemp(prefix="db3-"))
        self.hits: list[tuple[str, float, str]] = []
        self.log: list[tuple[float, str, str]] = []
        self.live = False; self.inside = False
        self.t0 = None
        self._later: list[tuple[float, int, Any]] = []
        self._cnt = itertools.count()
        hh, mm = sc.get("now", [10, 30])
        self.r = r = Rig(self.tmp, cfg=OmsConfig(), now=dt.datetime(2026, 12, 1, hh, mm, tzinfo=ET))
        self.clock: Clock = r.clock
        self.b = r.b
        self.owners: list[Any] = []
        self.store = Store(self)
        r.lease_store = self.store
        self.hn = 0
        r.build(); r.sender.confirm_polls = 20
        self.bud = RateBudget(monotonic=lambda: self.clock().timestamp()) if sc.get("budget", True) else None
        if self.bud is not None: self.b.budget = self.bud  # the sender's reservations, the gateway's floor
        self.next_try: dict[str, float] = {}; self.fails: dict[str, int] = {}
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
        assert r.gw.armed(), (r.gw.arm_refused, r.gw.disarmed)
        self.syms = []
        for i, lots in enumerate(sc["trades"]):
            r.clock.t += dt.timedelta(seconds=1)
            r.quotes.set(OCCS[i], "1.95", "2.05")
            d = r.intent(engine="options_clone", symbol=UND[i], occ=OCCS[i], option=True, qty=lots, limit=2.0, stop=1.5, max_loss=1000)
            res = r.submit(d); assert res.status == "accepted", res.codes
            t = r.trade(d); assert t.qty == lots, t.qty
            r.b.fill(t.entry_cid, "2.00"); r.gw.poll()
        r.gw.poll()
        r.clock.on_sleep.append(self._slept)
        self.sell_n = 0
        self.plan: dict[str, dict[str, Any]] = {}
        self.landing: dict[str, float] = {}
        self.faults = [list(f) for f in sc.get("faults", [])]
        self.gaps: dict[str, list[list[float]]] = {}
        self.pages0 = len(r.pages)
        self.sold_req: dict[str, int] = {}
        self.max_age = 0.0
        for name in CALLS: self._wrap(name)
        self.entries: list[str] = []
        self.engine_exits: dict[str, dict] = {}
        self.latch_due = False; self.cleared = False
        self.crash = list(sc["crash"]) if sc.get("crash") else None
        self.neither: dict[str, list[list[Any]]] = {}
        self.stepn = 0; self.steps: list[tuple[int, float, str]] = []; self.did_step = False
        self.hang = list(sc["hang"]) if sc.get("hang") else None
        self._wrap_local()
        self.checked: set[float] = set(); self.ended: list[str] = []
    # ---- time
    @property
    def t(self) -> float:
        return self.clock().timestamp() - (self.t0 or 0)
    def pass_time(self, s: float) -> None:
        while s > 1e-9:
            d = min(s, 0.25); self.clock.t += dt.timedelta(seconds=d); s -= d; self.tick()
    def _slept(self) -> None:
        self.tick()
    def later(self, at, f): self._later.append((at, next(self._cnt), f))
    def mode(self):
        m = ("up", None)
        if self.live:
            for e in self.sc["store"]:
                if e[0] <= self.t: m = (e[1], e[2] if len(e) > 2 else None)
        return m
    def mark_owner(self): self.owners.append((self.t, self.store.row[0]))
    def callspeed(self) -> float:
        v = 0.1
        if self.live:
            for e in self.sc.get("call", [[0, .2]]):
                if e[0] <= self.t: v = e[1]
        return v
    @property
    def age(self): return self.t - (self.store.good_at if self.store.good_at is not None else -1e9)
    # ---- market
    def tick(self) -> None:
        if not self.live: return
        t = self.t
        for x in sorted([x for x in self._later if x[0] <= t]): self._later.remove(x); x[2]()
        for oid, at in list(self.landing.items()):
            if at <= t:
                del self.landing[oid]
                r = self.b.orders[oid]
                if statuses.can_fill(r.status): self.b._cancel_now(r); self.note("landed", r)
        for oid, p in list(self.plan.items()):
            r = self.b.orders[oid]
            if not statuses.can_fill(r.status): self.plan.pop(oid); continue
            for k in list(p.get("at", [])):
                if t >= k[0]:
                    p["at"].remove(k); self.dofill(r, k[1])
        for c in self.sc.get("crash_px", []):
            if c[0] <= t and not c[2]:
                c[2] = True
                for r in self.b.working(OCCS[c[1]]):
                    if r.type == "stop": self.dofill(r, None, "1.45")
        for f in self.sc.get("entry_fill", []):
            if f[0] <= t and not f[2] and self.entries:
                r = self.b.rec(self.entries[-1])
                if statuses.can_fill(r.status): f[2] = True; self.dofill(r, f[1], "2.00")
        self.judge()
    def dofill(self, r, n=None, px=None):
        if not statuses.can_fill(r.status) or r.status == "held": return
        st = r.status
        n = r.qty - r.filled if n is None else min(n, r.qty - r.filled)
        if n <= 0: return
        self.b.fill(r.id, px or str(r.limit or r.stop), n)
        if st == "pending_cancel" and r.status != "filled": r.status = "pending_cancel"
        self.note("fill", r, n)
    def note(self, what, r=None, extra=""):
        self.log.append((round(self.t, 2), what, "" if r is None else f"{r.side} {r.type} {r.qty} {r.symbol[:3]} {r.id} {extra}"))
    def hit(self, kind, msg=""): self.hits.append((kind, round(self.t, 2), msg))
    def judge(self) -> None:
        t = self.t
        for sym in OCCS:
            q = self.b.held_qty(sym)
            if q < 0: self.hit("SHORT", sym[:3])
            w = [r for r in self.b.working(sym) if r.status != "held"]
            tot = sum(r.qty - r.filled for r in w)
            if tot > max(q, 0): self.hit("OVERSELL_WORKING", f"{sym[:3]} {tot}>{q}")
            stop = sum(r.qty - r.filled for r in w if r.type == "stop")
            sell = sum(r.qty - r.filled for r in w if r.type != "stop")
            nn = self.neither.setdefault(sym, [])
            if q > 0 and stop + sell < q:
                if nn and nn[-1][2]: nn[-1][1] = t
                else: nn.append([t, t, True])
            elif nn and nn[-1][2]: nn[-1][1] = t; nn[-1][2] = False
            g = self.gaps.setdefault(sym, [])
            bare = q > 0 and stop < q
            if bare:
                if g and g[-1][3]: g[-1][1] = t; g[-1][2] = min(g[-1][2], stop); g[-1][4] = sell
                else: g.append([t, t, stop, True, sell, self.lost_store()])
            elif g and g[-1][3]: g[-1][1] = t; g[-1][3] = False
    # ---- one step of the gateway's work: a crash or an error exactly there
    def step(self, name: str) -> None:
        st = self.sc.get("step")
        if not self.live or self.t < self.sc.get("steps_from", 44.0): return
        if not self.r.oms.active(): return
        i = self.stepn; self.stepn += 1; self.steps.append((i, round(self.t, 2), name))
        if st is not None and i == st[0] and not self.did_step:
            self.did_step = True; self.log.append((round(self.t, 2), "STEP", f"{i} {name} {st[1]}"))
            if st[1] == "fill":
                self.fill(st[2]); self.sc["filled"] = [self.t, self.t + st[3], st[4]]; return
            if st[1] == "crash": self.sc["crash"] = [0, "", "", st[2]]; raise Crash
            raise OSError(28, "probe")
    def _wrap_local(self) -> None:
        o, ob, live = self.r.oms, self.r.outbox, self
        for obj, names in ((o, ("save", "note")), (o.s, ("send",)),):
            for nm in names:
                real = getattr(obj, nm)
                def f(*a: Any, _r: Any = real, _n: str = nm, **k: Any) -> Any:
                    live.step(_n + "<"); x = _r(*a, **k); live.step(_n + ">"); return x
                setattr(obj, nm, f)
    # ---- the broker's side of a call
    def fault(self, name, sub):
        for f in self.faults:
            if f[0] <= self.t < f[1] and f[2] in (name, sub) and f[4] > 0:
                f[4] -= 1; return f[3]
        return None
    def _wrap(self, name: str) -> None:
        real = getattr(self.b, name)
        def call(*a: Any, **k: Any) -> Any:
            if not self.live or self.inside: return real(*a, **k)
            sub = ""
            if name == "place": sub = "place_" + ("buy" if a[0].side == "buy" else "stop" if a[0].type == "stop" else "sell")
            if name == "cancel":
                rec = self.b.orders.get(a[0]); sub = "cancel_" + ("buy" if rec.side == "buy" else rec.type)
            pool = CALLS[name]
            if name in ("get", "get_by_client_id"): pool = "priority" if k.get("priority") else "lookup"
            if name == "place": pool = {"place_buy": "routine", "place_stop": "stop", "place_sell": "sell"}[sub]
            if name == "cancel": pool = "cancel" if k.get("protective", True) else "entry_cancel"
            ep = EP.get(name)
            if ep and self.sc.get("backoff", True) and self.t < self.next_try.get(ep, -1e9): raise TransportError("BACKING_OFF")
            if self.bud is not None:
                try: self.bud.take(pool)
                except BudgetExhausted as e:
                    self.log.append((round(self.t, 2), "budget", sub or name))
                    if name in ("place", "cancel"): raise RateLimited("local budget") from e
                    raise TransportError("RATE_BUDGET") from e
            start = self.t
            if sub: self.order_started(name, sub, a[0])
            d = self.callspeed(); fr = self.sc.get("frac", 0.5)
            fl = self.fault(name, sub)
            if fl in ("lost", "never"): d = max(d, self.sc.get("tmo", 10.0))
            h = self.hang
            if h is not None and self.t >= h[0] and h[1] in (name, sub, "*"):
                self.hang = None; self.note(f"HANG {sub or name} {h[2]}")
                if h[3] == "before": self.pass_time(h[2])
                else: d = h[2]; fr = 0.01
            self.step(f"{sub or name}<")
            c = self.crash
            hitc = c is not None and self.t >= c[0] and c[1] in (name, sub)
            if hitc and c[2] == "before": self.crash = None; raise Crash
            self.pass_time(d * fr)
            try:
                if fl == "never": out, err = None, TransportError("timeout")
                elif fl == "429":
                    if self.bud: self.bud.cool_down(5)
                    out, err = None, (RateLimited("cancel") if name == "cancel" else TransportError("HTTP 429"))
                elif fl == "refuse": out, err = None, BrokerRejected(422, "refused")
                elif name == "cancel": out, err = self.cancelled(a[0]), None
                else:
                    self.inside = True  # one request of the account, whatever the fake calls of its own
                    try: out, err = real(*a, **k), None
                    except (BrokerRejected, TransportError) as e: out, err = None, e
                    finally: self.inside = False
                    if name == "place" and out is not None: self.placed(out, a[0], sub)
                if fl == "lost": err = TransportError("ReadTimeout")
            finally:
                self.judge()
            self.pass_time(d * (1 - fr))
            if hitc: self.crash = None; raise Crash
            self.step(f"{sub or name}>")
            if ep:
                if isinstance(err, TransportError) and str(err) != "HTTP 429":
                    n = self.fails.get(ep, 0) + 1; self.fails[ep] = n
                    self.next_try[ep] = self.t + min(2.0 ** n, 60.0)
                else:
                    self.fails.pop(ep, None)
                    if OWN_WAIT and ep == "o" and self.t >= self.next_try.get("g", -1e9): self.fails.pop("g", None)
            if err is not None:
                if sub: self.log.append((round(self.t, 2), "err", f"{sub} {err}"))
                raise err
            return out
        setattr(self.b, name, call)
    def lost_store(self): return self.mode()[0] != "up"
    def order_started(self, name, sub, x) -> None:
        t, st = self.t, self.store
        self.log.append((round(t, 2), "send", f"{sub} {getattr(x, 'qty', x)} age={self.age:.1f}"))
        row = st.row
        mine = self.r.holder
        tag = "" if self.lost_store() else "_STORE_UP"
        if row is None or row[0] != mine: self.hit(("FORCED_" if ["force"] in [a[2:3] for a in self.sc.get("acts", []) if a[1] == "rival"] else "") + "ORDER_NOT_OWNER" + tag, sub)
        elif row[2] <= self.clock(): self.hit("ORDER_ROW_EXPIRED" + tag, sub)
        if self.age >= WINDOW: self.hit("ORDER_AFTER_WINDOW" + tag, f"{sub} age={self.age:.1f}")
        self.max_age = max(self.max_age, self.age)
        if self.lost_store() and self.age >= 70 + 1e-6 and sub in ("place_sell", "cancel_stop"): self.hit("SELL_AFTER_CUTOFF", f"{sub} age={self.age:.1f}")
        if sub == "place_buy":
            if self.latch_due and not self.cleared: self.hit("ENTRY_WHILE_LATCHED", "")
            if self.age > 45 and self.lost_store(): self.hit("ENTRY_LATE", f"age={self.age:.1f}")
        if name == "place" and x.side == "sell":
            q = self.b.held_qty(x.symbol)
            com = sum(r.qty - r.filled for r in self.b.working(x.symbol) if r.status != "held")
            if x.qty > q - com: self.hit("DOUBLE_ATTEMPT", f"{sub} {x.symbol[:3]} asks {x.qty} held {q} working {com}")
    def placed(self, out, req, sub) -> None:
        r = self.b.orders[out.id]; self.note("placed", r)
        if req.side == "sell" and req.type != "stop":
            ps = self.sc.get("sells") or [{}]
            p = ps[min(self.sell_n, len(ps) - 1)]; self.sell_n += 1
            self.plan[r.id] = {"at": [[self.t + s, n] for s, n in p.get("at", [])], "on_cancel": p.get("on_cancel"), "on_land": p.get("on_land")}
        if req.side == "buy": self.entries.append(req.client_order_id)
        for leg in self.r.outbox.legs.values():
            if leg.cid == req.client_order_id and getattr(leg, "requested_by", None) and leg.kind in ("exit", "flatten"):
                self.sold_req[leg.requested_by] = self.sold_req.get(leg.requested_by, 0) + 1
                if self.sold_req[leg.requested_by] > 1: self.hit("EXIT_TWICE", leg.requested_by[-6:])
    def cancelled(self, oid) -> None:
        r = self.b.orders.get(oid)
        if r is None or not statuses.can_fill(r.status): return None
        p = self.plan.get(oid, {})
        if p.get("on_cancel") is not None: self.dofill(r, p.pop("on_cancel") or None)
        if not statuses.can_fill(r.status): return None
        land = 0.0
        for e in self.sc.get("land", []):
            if e[0] <= self.t: land = e[1]
        if land <= 0: self.b._cancel_now(r); self.note("canceled", r)
        else:
            if oid not in self.landing:
                self.landing[oid] = self.t + land; self.note("pending_cancel", r)
                if self.sc.get("showpc", True): r.status = "pending_cancel"
                if p.get("on_land") is not None: p.setdefault("at", []).append([self.t + land * 0.9, p["on_land"] or None]); self.plan[oid] = p
        return None
    # ---- the engine, the restart, the process
    def act(self, a) -> None:
        r, kind = self.r, a[1]
        if kind == "kill": r.kill(a[2], "options_clone")
        elif kind in ("exit", "flatten"):
            i, q = a[2], a[3]
            if self.b.held_qty(OCCS[i]) <= 0: return
            d = r.intent(kind, engine="options_clone", symbol=UND[i], occ=OCCS[i], option=True, qty=q, limit=1.9, stop=None, reason="TARGET")
            self.engine_exits[d["intent_id"]] = {"doc": d, "again": a[4] if len(a) > 4 else 0, "next": self.t}
            self.post(d["intent_id"])
        elif kind == "protect":
            i = a[2]
            d = r.intent("protect", engine="options_clone", symbol=UND[i], occ=OCCS[i], option=True, qty=max(self.b.held_qty(OCCS[i]), 1), limit=2.0, stop=a[3], reason="TRAIL")
            self.submit(d)
        elif kind == "entry":
            i = a[2]; r.quotes.set(OCCS[i], "1.95", "2.05")
            d = r.intent(engine="options_clone", symbol=UND[i], occ=OCCS[i], option=True, qty=a[3], limit=2.0, stop=1.5, max_loss=1000, ttl=a[4] if len(a) > 4 else 120)
            res = self.submit(d); self.log.append((round(self.t, 2), "entry", f"{res.status} {res.codes}"))
        elif kind == "quote_off": r.quotes.q.pop(OCCS[a[2]], None)
        elif kind == "quote_on": r.quotes.set(OCCS[a[2]], "1.95", "2.05")
        elif kind == "clear":
            p = r.data / "latches" / "database_lost"
            if p.exists(): p.unlink(); self.note("latch cleared")
        elif kind == "rearm":
            r.arm_record = json.loads(json.dumps(r.arm_doc(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000, issued_at=r.clock().isoformat())))
        elif kind == "restart": self.restart()
        elif kind == "fill":  # other traffic uses the minute up: k calls left in all
            self.fill(a[2])
        elif kind == "rival":
            row = self.store.row
            if row[2] <= self.clock() or a[2:] == ["force"]: self.store.row = ["execution.rival", row[1] + 1, self.clock() + dt.timedelta(seconds=a[3] if len(a) > 3 else 120)]
        else: raise AssertionError(kind)
    def fill(self, k: int) -> None:
        b, now = self.bud, self.clock().timestamp()
        w1, w2 = b._w["routine"], b._w["protect"]
        while max(w1.free(now), 0) + max(w2.free(now), 0) > k:
            (w1 if w1.free(now) > 0 else w2).calls.append(now)
    def submit(self, d):
        self.store.new_turn()
        return self.r.submit(d)
    def post(self, iid):
        e = self.engine_exits[iid]; e["next"] = self.t + 5.0
        res = self.submit(e["doc"]); e["last"] = res
        self.log.append((round(self.t, 2), "post", f"{iid[-6:]} {e['doc']['kind']} {res.status} {res.codes} {res.detail}"))
        if res.status == "duplicate": e["again"] = 0
    def restart(self, down: float = 0.0) -> None:
        self.pass_time(down)
        self.hn += 1; self.r.holder = f"execution.p{self.hn}"
        self.note(f"restart as {self.r.holder}")
        self.store.good_at = None; self.store.pend = None; self.store.fail_polls = 0; self.started_at = self.t
        if self.bud is not None:
            old = self.bud; self.bud = self.b.budget = RateBudget(monotonic=lambda: self.clock().timestamp())
            if self.sc.get("keep_calls"):  # the account's real use of the minute goes on, the new process does not know it
                pass
        self.next_try.clear(); self.fails.clear()
        if not self.sc.get("fill_after_restart"): self.sc.pop("filled", None)
        self.r.restart(); self.r.sender.confirm_polls = 20
        self.r.clock.on_sleep[:] = [self._slept]
        self._wrap_local()
    def guarded(self, f) -> None:
        try: f()
        except Crash:
            self.note("CRASH"); self.restart(self.sc["crash"][3])
    def poll(self) -> None:
        r = self.r
        for a in [a for a in self.acts if a[0] <= self.t]:
            self.acts.remove(a); self.guarded(lambda a=a: self.act(a))
        fk = self.sc.get("filled")  # [from, to, k]: at each poll's start other traffic has left k calls
        if fk and fk[0] <= self.t < fk[1]: self.fill(fk[2])
        for iid, e in self.engine_exits.items():
            if e["again"] and self.t >= e["next"]: e["again"] -= 1; self.guarded(lambda iid=iid: self.post(iid))
        r.beat(); self.store.new_turn()
        g0 = self.store.last_at
        a0 = self.t
        self.guarded(r.gw.poll)
        ok = self.store.last_at is not None and self.store.last_at >= a0
        self.store.fail_polls = 0 if ok else self.store.fail_polls + 1
        since = self.t - (self.store.good_at if self.store.good_at is not None else getattr(self, "started_at", 0))
        held = any(self.b.held_qty(s) > 0 for s in OCCS)
        if NEW:
            from_ = a0 - max(self.store.good_at or 0, getattr(self, "started_at", 0), self.store.ans_at)
            if self.store.fail_polls >= 3 and from_ >= 45 and self.mode()[0] not in ("up",) and (held or r.gw.armed()):
                if not r.gw.latches.active(r.gw.ny_date()): self.hit("NOT_LATCHED", f"since={from_:.0f}")
                self.latch_due = True
            if self.latch_due and r.gw.armed(): self.hit("ARMED_WHEN_LATCH_DUE", str(r.gw.latches.active(r.gw.ny_date())))
        self.pass_time(self.sc.get("gap", 2.0))
        g = self.store.good_at
        if g is not None and self.age > WINDOW + 14 and g not in self.checked and self.lost_store() and self.sc['store'][0][0] - 15 < self.t:
            self.checked.add(g); self.window_end()
    def window_end(self) -> None:
        """14 s after the window: every held lot is under a stop, or there is a reason and a page."""
        for t in self.r.oms.active():
            q = self.b.held_qty(t.symbol)
            if q <= 0 or q != q: continue
            w = self.b.working(t.symbol)
            cov = sum(x.qty - x.filled for x in w if x.type == "stop")
            if cov >= q: self.ended.append("kept"); continue
            legs = [self.r.outbox.legs[c] for c in (*t.exit_cids, *t.protect_cids) if c in self.r.outbox.legs]
            why = "sell_working" if any(x.type != "stop" for x in w) else "in_doubt" if any(x.unresolved for x in legs) else "entering" if t.state in ("entering", "absent") else "NO_REASON"
            page = bool(t.page_no and [p for p in self.r.pages if "NO_STOP" in p and p.endswith(f"_T{t.page_no}")])
            self.ended.append(why)
            self.hit(f"BARE_AT_END_{why}" + ("" if page else "_UNPAGED"), f"{t.symbol[:3]} {cov}/{q}")
    def final(self) -> None:
        for i, s in enumerate(OCCS):
            q = self.b.held_qty(s)
            if q > 0 and self.stops(i) < q and not [x for x in self.b.working(s) if x.type != "stop"] and self.t - (self.gaps[s][-1][0]) > 20: self.hit("BARE_FINAL", f"{s[:3]} {self.stops(i)}/{q}")
    def run(self) -> "Night":
        r = self.r
        r.beat(); self.store.new_turn()
        self.t0 = self.clock().timestamp(); self.store.good_at = 0.0
        self.live = True
        self.acts = [list(a) for a in self.sc.get("acts", [])]
        for c in self.sc.get("crash_px", []): c[2:] = [False]
        for c in self.sc.get("entry_fill", []): c[2:] = [False]
        with contextlib.suppress(Exception):
            while self.t < self.sc.get("end", 300): self.poll()
            self.done = True
        if not getattr(self, "done", False):
            import sys, traceback
            self.hit("POLL_RAISED")
            while self.t < self.sc.get("end", 300):
                try: self.poll()
                except Exception: self.pass_time(1); self.err = traceback.format_exc()
        self.judge(); self.final()
        return self
    def paged(self, sub: str) -> list[str]: return [p for p in self.r.pages[self.pages0:] if sub in p]
    def stops(self, i=0): return sum(x.qty - x.filled for x in self.b.working(OCCS[i]) if x.type == "stop")
    def gapmax(self) -> float: return max([g[1] - g[0] for v in self.gaps.values() for g in v], default=0.0)
    def nmax(self) -> float: return max([g[1] - g[0] for v in self.neither.values() for g in v], default=0.0)
    def close(self): shutil.rmtree(self.tmp, ignore_errors=True)


def show(n: Night) -> None:
    for x in n.log: print(*x)
    print("hits", n.hits); print("gaps", {k[:3]: [[round(a, 1) for a in g[:2]] + g[2:] for g in v] for k, v in n.gaps.items() if v})
    print("pages", n.r.pages[n.pages0:]); print("trades", [(t.symbol[:3], t.state, t.held, t.exit_reason) for t in n.r.oms.trades.values()])
    if getattr(n, "err", None): print(n.err[-1500:])
