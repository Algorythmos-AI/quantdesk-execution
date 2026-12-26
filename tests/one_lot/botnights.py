"""Random nights of the REAL bot and the real order service over the real adapter (its call budget), one contract.
botnights.py <first seed> <how many> <strict|lax>. One json line a night. Faults start at or after the purchase and end at the
latest 460 s after it; then about 12 healthy minutes or more. SHOW=1 prints orders and notes."""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import quantdesk_execution
import quantdesk_options_clone
from doubles import rig as rigmod
from probe_s4_net import NetRig, h
from quantdesk_execution.broker.stream import TradeUpdate

LOST = ["before", "after", "late_arrival"]
CODES = [403, 404, 422, 429, 500, 503]
KINDS = ("id", "cid", "open", "list", "positions", "position", "place", "cancel", "account")
PROFILES = ("ids", "lossy", "refused", "wrong", "lists", "mix", "flicker", "quiet")


class R(NetRig):
    first_buy = None  # told of the first purchase asked
    slowed = 0  # answers that came late (SLOWA)
    slow_lost = 0  # and those later than the service waits
    slow_t0 = None

    def build(self, job=False):  # HBC=1: the heartbeats run on the night's clock, not on this computer's
        if os.environ.get("HBC"):
            from quantdesk_execution import gateway as g
            from quantdesk_execution.kill.controller import Heartbeats
            g.Heartbeats = lambda most: Heartbeats(most, monotonic=lambda: self.clock().timestamp())
        super().build(job)

    def handed(self, q):
        """SLOWA=<s>[/<from>/<for>]: every answer of the broker takes so long, from the first purchase on or in that time."""
        got = self.answer_now(q)
        if os.environ.get("SLOWA"):
            z = [float(x) for x in os.environ["SLOWA"].split("/")]
            if self.slow_t0 is None and getattr(self, "buys_sent", []):
                self.slow_t0 = self.clock()
            if self.slow_t0 is not None:
                a, (f, d) = (self.clock() - self.slow_t0).total_seconds(), z[1:] or (0, 1e9)
                if f <= a < f + d:
                    most = (q.extensions.get("timeout") or {}).get("read") or 1e9
                    self.slowed += 1
                    self.takes(min(z[0], most))
                    if z[0] > most:
                        self.slow_lost += 1
                        import httpx
                        raise httpx.ReadTimeout("slow", request=q)
        return got

    def answer(self, q):
        return self.handed(q)

    def answer_now(self, q):
        if q.method == "POST" and q.content:  # do-not-exercise has no body
            b = json.loads(q.content)
            if b.get("side") == "buy":
                self.buys_sent = [*getattr(self, "buys_sent", []), [str(self.clock())[11:19], b["symbol"], b["client_order_id"][-9:]]]
                told, self.first_buy = self.first_buy, None
                if told is not None:
                    told(b)
        return super().answer(q)


rigmod.Rig = R
if os.environ.get("HALF"):  # the night of 2 December is a half day: the market closes at 13:00
    def calendar():
        rows = []
        d = dt.date(2026, 11, 23)
        while d <= dt.date(2026, 12, 31):
            if d.weekday() < 5 and d not in (dt.date(2026, 11, 26), dt.date(2026, 12, 25)):
                close = "13:00" if d in (dt.date(2026, 11, 27), dt.date(2026, 12, 2), dt.date(2026, 12, 24)) else "16:00"
                rows.append({"date": d.isoformat(), "open": "09:30", "close": close})
            d += dt.timedelta(days=1)
        return Calendar(rows, dt.date(2026, 11, 23), dt.date(2026, 12, 31))  # noqa: F821

    __import__("quantdesk_options_clone.levels", fromlist=["x"]).HALF_DAYS.add("2026-12-02")  # the bot's own list, too
    rigmod.calendar.__code__ = calendar.__code__  # everywhere it was handed out already, too
AUTO = os.environ.get("AUTO")  # AUTO=1: the night arms itself (the real chain, the cap on); AUTO=0: the owner arms
if AUTO == "1":
    from quantdesk_core.config import Environment
    from quantdesk_core.safety import AccountPolicy
    from unit import auto_arm_rig as proto
    from unit.test_d032_env import LAB, PAPER_NUMBER

    class A(proto.AutoRig):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)  # `Night` builds it again right after: with this account, as `auto_arm_rig.rig` does
            self.b.account_number = PAPER_NUMBER
            self.policy = AccountPolicy(env=Environment("paper"), account_ref="live-main", account_number=PAPER_NUMBER, deny=frozenset({LAB}))
            proto.touch(self, self.clock() - dt.timedelta(days=1))

    rigmod.Rig = A
from tests.night import faulted  # noqa: E402


def night(seed, lax, tmp):
    same = int(os.environ.get("SAME", seed))  # SAME=<seed>: that night's own settings, only the faults drawn anew by `seed`
    g = h("bot", same)
    prof, bucket, p = PROFILES[same % len(PROFILES)], g.choice([4, 10, 30, 90]), g.choice([0.15, 0.3, 0.6])
    begin, length = g.choice([0, 0, 3, 20, 60]), g.choice([60, 200, 400])
    slow, delay, latency = g.choice([0.0, 0.0, 0.5, 5.0]), g.choice([6, 30, 60, 100, 200]), g.choice([0.0, 0.0, 1.0, 8.0])
    live, fill_after = g.random() < 0.5, g.choice([0, 0, 2, 10])
    kill = g.uniform(5, 460) if g.random() < 0.35 else None
    dies = (g.uniform(1, 460), g.choice([1, 10, 40])) if g.random() < 0.35 else None
    shape, turn = g.choice(["flat", "fall", "crash", "rise", "saw"]), g.uniform(5, 500)
    length = int(os.environ.get("LEN", length))
    if RESTART:
        dies = (RESTART, 10)
    if CLEAN:
        prof, slow, delay, latency = "quiet", 0.0, 6, 0.0
    if os.environ.get("RULEOFF"):  # the silent-bot rule switched off: the test must then see the trade kept
        from quantdesk_execution.risk.standing import StandingStops
        StandingStops._silent = lambda self, engine: False
    n = faulted.FaultedNight(tmp)
    r = n.rig
    posts, bot_died, signals = [], [], []  # what the bot asked and was told; the buy orders sent towards the broker
    if AUTO == "1":
        def arms_itself():
            r.verify_pager()
            proto.issue(r)
            day = r.gw.ny_date().isoformat()
            doc = {"schema": "quantdesk-infra/arm-confirm@1", "ny_date": day, "ts": r.clock().isoformat(), "figures_sha256": proto.SHA}
            due_confirm[0] = (r.clock() + dt.timedelta(seconds=10), r.decisions / f"{day}.confirm.json", doc)

        due_confirm = [None]

        def confirms():
            if due_confirm[0] and r.clock() >= due_confirm[0][0]:
                _, f, doc = due_confirm[0]
                due_confirm[0] = None
                f.write_text(json.dumps({**doc, "ts": r.clock().isoformat()}), encoding="utf-8")

        n.owner_arms = arms_itself
        r.on_time.append(confirms)
    if os.environ.get("SECOND"):  # a second signal at the same level: SECOND flat bars, a dip under 581, the break, the touch, the close away
        n.script.m.path = [*n.script.m.path, *[581.4] * int(os.environ["SECOND"]), 580.8, 580.8, 581.25, 581.15, 581.4]
        if os.environ.get("BOTDIES"):  # the bot's process ends at this time and starts again 20 s later
            bot_at = n.at(os.environ["BOTDIES"])
            step = n.bot_step

            def bot_step():
                if not bot_died and r.clock() >= bot_at:
                    bot_died.append(str(r.clock())[11:19])
                    n.bot_starts()
                    return
                step()

            n.bot_step = bot_step
        told_through = n._through

        def told(request):
            got = told_through(request)
            if request.method == "POST" and request.url.path == "/v1/intents":
                q, v = json.loads(request.content), json.loads(got.content or b"{}")
                q = q.get("intent", q)
                posts.append([str(r.clock())[11:19], q.get("kind"), str(q.get("intent_id"))[-6:], q.get("symbol") or (q.get("option") or {}).get("occ"), got.status_code, v.get("status"), v.get("codes")])
            return got

        n._through = told
        starts = n.bot_starts

        def bot_starts():
            starts()
            real = n.r.decision

            def decision(rec):
                if rec.get("signals"):
                    signals.append([str(r.clock())[11:19], rec["action"], [[z["setup"], z.get("level"), z.get("reason"), z.get("failed"), z.get("already")] for z in rec["signals"]]])
                return real(rec)

            n.r.decision = decision
            if os.environ.get("BLIND"):  # the bot looks past its own switch, so the order service itself is asked
                off = n.r.all_off
                n.r.all_off = lambda: {} if r.clock() >= n.at("11:00") else off()

        n.bot_starts = bot_starts
    r.lax = lax
    if os.environ.get("EXP"):
        n.contract_expires(dt.date.fromisoformat(os.environ["EXP"]))
    if os.environ.get("KILL"):
        kill = float(os.environ["KILL"])
    t0, sym = [None], [None]

    def at():
        return -1e9 if t0[0] is None else (r.clock() - t0[0]).total_seconds()

    def first(b):
        t0[0], sym[0], lim = r.clock(), b["symbol"], float(b["limit_price"])
        r.slow, r.place_delay, r.cancel_latency = slow, delay, latency
        base = lim - 0.04

        def bid(_t):
            a = at() - turn
            if a <= 0 or shape == "flat" or (os.environ.get("SECOND") and a > 1200):  # by the second signal the price is back
                return base
            if shape == "fall":
                return max(base * (1 - a / 200), 0.05)
            if shape == "crash":
                return base * 0.5
            if shape == "rise":
                return base * (1 + a / 300)
            return base * (1 + 0.45 * (1 if int(a // 40) % 2 else -1) * min(a / 200, 1))

        n.script.bid_paths[sym[0]] = bid

    r.first_buy = first
    arming_actor = [None]

    def actor():
        if r.gw.arming is not None:
            arming_actor[0] = r.gw.arming.actor

    r.on_time.append(actor)

    late_one = [False]
    if os.environ.get("LATE"):  # only the first purchase is late: its answer is lost, it reaches the broker LATE s after it was sent
        prof, slow, latency, kill, dies, shape = "late", 0.0, 0.0, None, None, "flat"
        delay, live, fill_after = float(os.environ["LATE"]), seed % 2 == 0, (0, 10)[seed // 2 % 2]
        shape, turn = os.environ.get("SHAPE", "flat"), float(os.environ.get("TURN", 150))
        if os.environ.get("DIES"):  # DIES=<s after the purchase>:<s down>
            dies = tuple(float(x) for x in os.environ["DIES"].split(":"))

    acc, acc_from, acc_asked = os.environ.get("ACC", "").split(":"), [None], [0, 0]  # ACC=<where>:<seconds>:<503|429|403|none|slow>
    if acc[0]:  # ONLY the account read fails; the orders, the positions and the sends all answer
        k, j = seed // 2 % 4, seed // 8 % 2
        prof, latency, kill, dies, fill_after = "acc-" + acc[0], 8.0 * j, None, None, 10 * j  # j: slow cancels and slow fills
        slow, live = 5.0 if acc[2] == "slow" else 0.0, seed % 2 == 0
        shape = ("flat", "fall", "crash", "flat")[(k + j) % 4] if acc[0] != "close" else "flat"
        off = (-20, -3, 0, 4)[k]
        turn = {"held": 140, "exit": 315, "kill": 205, "restart": 170}.get(acc[0], 30)
        if acc[0] == "arm":
            acc_from[0] = n.at("09:47", 30) + dt.timedelta(seconds=off)
        if acc[0] == "before":  # the purchase of a healthy night is asked at 10:26:00
            acc_from[0] = n.at("10:26") + dt.timedelta(seconds=(-50, -10, -1, 1)[k] if "OFF" not in os.environ else float(os.environ["OFF"]))
        if acc[0] == "expiry":  # the last day of the contract: the service closes at 14:45
            shape, acc_from[0] = "flat", n.at("14:45") + dt.timedelta(seconds=(-600, -45, -3, 1)[k])
        if acc[0] == "close":
            acc_from[0] = n.at("15:50") + dt.timedelta(seconds=(-600, -45, -3, 1)[k])
        if acc[0] == "kill":
            kill = 200.0
        if acc[0] == "restart":  # the next process starts while the account cannot be read
            dies = (150.0, 10)
    if os.environ.get("CL"):  # a healthy broker: no fault, no slowness
        prof, slow, delay, latency, fill_after = "quiet", 0.0, 6, 0.0, 0
        kill, dies, shape = None, None, os.environ.get("SHAPE", "flat")
        turn = float(os.environ.get("TURN", turn))
    if os.environ.get("BOTOFF"):  # BOTOFF=<HH:MM>: from then on the bot asks for nothing more
        off, stepped = n.at(os.environ["BOTOFF"]), n.bot_step
        
        def silent():  # nor does it send a heartbeat
            back = off + dt.timedelta(seconds=float(os.environ.get("BOTBACK", 1e6)))  # BOTBACK=<s>: silent so long, then as before
            if r.clock() >= back and n.next_beat is None:
                n.next_beat = r.clock()
            if r.clock() < off or r.clock() >= back:
                return stepped()
            n.next_beat = None

        n.bot_step = silent
    live = bool(int(os.environ.get("LIVE", live)))  # LIVE=0: the trade stream says nothing of our orders
    if os.environ.get("RS"):  # RS=<s after the purchase|any>:<s down>: the order service restarts then, whatever the night
        z, y = os.environ["RS"].split(":")
        dies = (h("rs", seed).uniform(5, 300) if z == "any" else float(z), float(y))
    fill_after, latency = float(os.environ.get("FILL", fill_after)), float(os.environ.get("CANCEL", latency))  # slow fills, slow cancels
    more = [tuple(float(x) for x in z.split(":")) for z in filter(None, os.environ.get("RS2", "").split(","))]  # RS2=<s after the purchase>:<s down>,...
    if os.environ.get("DIEAT"):  # DIEAT=<HH:MM:SS>:<s down>,...: the service dies at a time of the day, bought or not
        dies = dies if os.environ.get("RS") else (None, 0)
    if os.environ.get("SKEW"):  # SKEW=<HH:MM or s after the purchase>/<s for which>/<s the broker's clock is behind>
        *k0, k1, k2 = os.environ["SKEW"].split("/")
        k_from = [n.at(k0[0]) if ":" in k0[0] else None]

        def skewed():
            if k_from[0] is None and t0[0] is not None:
                k_from[0] = t0[0] + dt.timedelta(seconds=float(k0[0]))
            on_ = k_from[0] is not None and 0 <= (r.clock() - k_from[0]).total_seconds() < float(k1)
            r.b.clock_skew = dt.timedelta(seconds=float(k2) if on_ else 0)

        r.on_time.append(skewed)
    if os.environ.get("BADROW") or os.environ.get("OWNROW"):
        # BADROW=<HH:MM:SS>/<s for which>: a foreign row more, that names no quantity
        # OWNROW=<s after the purchase>/<s for which>/<list|single|both|gone|zero|fail>: our own row names no quantity (gone: in the list it is no
        # object; zero: plainly not held: no row, a 404)
        # Changed ON THE WIRE, in the broker's JSON answer; `got` is what the service's own adapter then made of it.
        from quantdesk_execution.broker.alpaca import AlpacaBroker  # noqa: F811

        n.own_rows, n.bad_rows, n.got = {"list": [], "single": []}, [], {"list": [], "single": []}
        kind = next(c for c in type(r).__mro__ if "_pos" in vars(c))
        wire_rows, plain_list, plain_one = kind._pos, AlpacaBroker.positions, AlpacaBroker.position

        def _pos(self):
            rows, asked, mode = wire_rows(self), sys._getframe(1).f_locals.get("kind"), None
            if asked not in ("positions", "position"):
                return rows
            one = asked == "position"
            if os.environ.get("OWNROW") and t0[0] is not None and any(x["symbol"] == sym[0] for x in rows):
                o0, o1, o2 = os.environ["OWNROW"].split("/")
                if float(o0) <= at() < float(o0) + float(o1) and o2 != "fail" and o2 != ("list" if one else "single"):
                    mode = o2
                    n.own_rows["single" if one else "list"].append(round(at()))
            if mode and mode.rstrip("+") in ("noclass", "qty0", "missing", "nosym"):  # one wrong thing in our row; "+": in the single read too
                if not one or mode.endswith("+"):
                    what = mode.rstrip("+")
                    put = {"qty0": {"qty": "0", "qty_available": "0"}, "nosym": {"symbol": None}}.get(what, {})
                    drop = "asset_class" if what == "noclass" else None
                    if not (what == "missing"):
                        rows = [{**{k: v for k, v in x.items() if k != drop}, **put} if x["symbol"] == sym[0] else x for x in rows]
                    else:
                        rows = [x for x in rows if x["symbol"] != sym[0]]
            elif mode == "zero":
                rows = [x for x in rows if x["symbol"] != sym[0]]
            elif mode == "gone" and not one:
                rows = ["no object" if x["symbol"] == sym[0] else x for x in rows]
            elif mode:
                rows = [{k: v for k, v in x.items() if k != "qty"} if x["symbol"] == sym[0] else x for x in rows]
            if os.environ.get("BADROW") and not one:
                w0, w1 = os.environ["BADROW"].split("/")
                if 0 <= (r.clock() - n.at(w0[:5], int(w0[6:8]))).total_seconds() < float(w1):
                    n.bad_rows.append(str(r.clock())[11:19])
                    rows = [*rows, {"symbol": "SPY261218C00600000", "asset_class": "us_option"}]
            return rows

        n.recv = {"list": {}, "single": {}}  # what the service's own adapter handed over while the fault lasted

        def note(which, what):
            if t0[0] is not None and os.environ.get("OWNROW") and at() >= float(os.environ["OWNROW"].split("/")[0]):
                n.recv[which][what] = n.recv[which].get(what, 0) + 1

        def said(x):
            return "nothing" if x is None else f"{x.symbol or 'EMPTY'}|{x.asset_class.name}|qty {x.qty}|broker_qty {x.broker_qty}"

        def got_list(self, *x, **y):
            rows = plain_list(self, *x, **y)
            note("list", f"malformed {rows.malformed}: " + (" & ".join(said(z) for z in rows) or "no row"))
            if rows.malformed:
                n.got["list"].append(rows.malformed)
            return rows

        def got_one(self, *x, **y):
            try:
                p = plain_one(self, *x, **y)
                note("single", said(p))
            except Exception as e:
                note("single", str(e)[:40])
                if "BAD_POSITION" in str(e):
                    n.got["single"].append(1)
                raise
            if p is not None and p.broker_qty is None:
                n.got["single"].append(1)
            return p

        kind._pos = _pos

        def pre(q):  # OWNROW=<from>/<for>/fail: the list answers 503
            if q.url.path == "/v2/positions" and t0[0] is not None and os.environ.get("OWNROW", "").endswith("/fail"):
                o0, o1, _ = os.environ["OWNROW"].split("/")
                if float(o0) <= at() < float(o0) + float(o1):
                    n.own_rows["list"].append(round(at()))
                    import httpx

                    return httpx.Response(503, json={"message": "no"})
            return None

        r.pre = pre
        AlpacaBroker.positions, AlpacaBroker.position = got_list, got_one
    if os.environ.get("KS"):  # KS=<s>: a full stop so long after the restart's death
        kill = dies[0] + float(os.environ["KS"])
    elif os.environ.get("KILL"):  # a healthy night, too
        kill = float(os.environ["KILL"])
    if os.environ.get("NOEXIT"):  # the bot's requests to sell are lost, so the lot is held until the service closes
        through = n._through

        def no_exit(request):
            if request.method == "POST" and request.url.path == "/v1/intents" and t0[0] is not None and at() > 5:
                raise __import__("httpx").ConnectError("lost", request=request)
            return through(request)

        n._through = no_exit

    db = float(os.environ.get("DBL", 0))  # the database is gone for DBL seconds, from `db_off` after the account went
    db_off = (-90, -20, 20, 60)[seed // 2 % 4]
    if db:
        store = r.lease_store

        def gone():
            return acc_from[0] is not None and db_off <= (r.clock() - acc_from[0]).total_seconds() < db_off + db

        def wrap(real):
            def call(*a):
                if gone():
                    raise ConnectionError("db down")
                return real(*a)
            return call

        store.acquire, store.current = wrap(store.acquire), wrap(store.current)

    def acc_fault(kind):
        if kind == "account":
            acc_asked[1] += 1
        if t0[0] is not None and acc_from[0] is None:
            if acc[0] in ("held", "restart"):
                acc_from[0] = t0[0] + dt.timedelta(seconds=120)
            if acc[0] == "exit" and db:
                acc_from[0] = t0[0] + dt.timedelta(seconds=310 + off)
            if acc[0] == "kill":
                acc_from[0] = t0[0] + dt.timedelta(seconds=200 + off)
            if acc[0] == "exit" and at() >= 310 + off:
                acc_from[0] = r.clock()
        if kind not in os.environ.get("READS", "account").split(",") or acc_from[0] is None:
            return None
        if not 0 <= (r.clock() - acc_from[0]).total_seconds() < float(acc[1]):
            return None
        acc_asked[0] += 1
        return int(acc[2]) if acc[2].isdigit() else "before"

    hits = {}
    flt = [x.split(":") for x in os.environ.get("FLT", "").split("+") if x]  # FLT=<kinds>:<from>:<for>:<mode>+...: these calls fail so, then
    if os.environ.get("RELEASE"):  # RELEASE=<s>: so long after a cancel the broker still refuses a sell of the lots
        cancel_now = r.b._cancel_now

        def cancelled(x):
            cancel_now(x)
            r.freed_at = r.clock() + dt.timedelta(seconds=float(os.environ["RELEASE"]))

        r.b._cancel_now = cancelled
    if os.environ.get("DBW"):  # DBW=<from>/<for>: the database is gone then
        w0, w1 = (float(x) for x in os.environ["DBW"].split("/"))

        def cut(real):
            def call(*a):
                if t0[0] is not None and w0 <= at() < w0 + w1:
                    hits["db"] = hits.get("db", 0) + 1
                    raise ConnectionError("db down")
                return real(*a)
            return call

        r.lease_store.acquire, r.lease_store.current = cut(r.lease_store.acquire), cut(r.lease_store.current)

    def fault(kind, key):
        for kinds, f0, f1, mode in flt:
            if t0[0] is not None and kind in kinds.split(",") and float(f0) <= at() < float(f0) + float(f1):
                hits[kind] = hits.get(kind, 0) + 1
                return int(mode) if mode.isdigit() else mode
        if acc[0]:
            return acc_fault(kind)
        if os.environ.get("LATE"):
            if kind == "place" and not late_one[0]:
                late_one[0] = True
                return "late_arrival"
            return None
        a = at()
        if t0[0] is None or kind not in KINDS or not begin <= a <= begin + length or prof == "quiet":
            return None
        x = h("f", seed, kind, int(a // bucket))
        on = x.random() < p
        if prof in ("ids", "flicker") and kind in ("id", "cid"):
            return x.choice(["before", 504, None])
        if prof == "lists":
            if kind in ("id", "cid"):
                return 504 if h("i", seed, int(a // (bucket * 6))).random() < 0.6 else None
            if kind in ("open", "list"):
                return x.choice(["stale", "short", "reversed", "no_newest", "twice", 504]) if on else None
            if kind == "positions":
                return "stale" if on else None
        if not on:
            return None
        if prof in ("ids", "flicker", "lists"):
            return x.choice(LOST) if kind == "place" else x.choice(LOST[:2]) if kind == "cancel" else None
        if prof == "lossy":
            return x.choice(LOST if kind == "place" else LOST[:2])
        if prof == "refused":
            return x.choice(CODES)
        if prof == "wrong":
            return x.choice(["wrong", "twice", None])
        return x.choice([*LOST, *CODES, "wrong", "twice", "stale", "short", "no_newest"])

    r.fault = fault
    nos, urgent = [], []  # refusals of the budget; priority reads of the order list
    lists = [0, {}, None, None]  # reads of the order list that a poll asked for: answered, and refused by error
    kind_ = type(r.real)
    real_list = getattr(kind_, "_one_lot_list", kind_.orders_since)
    kind_._one_lot_list = real_list

    def orders_since(self, *aa, **kk):
        if kk.get("priority"):
            urgent.append(round(at(), 1))
        try:
            got = real_list(self, *aa, **kk)
        except Exception as e:
            lists[2] = lists[2] or [round(at()), str(e)[:40]]  # the first one refused
            lists[1][str(e)[:40]] = lists[1].get(str(e)[:40], 0) + 1
            raise
        lists[0] += 1
        if n.died_at and lists[3] is None:
            lists[3] = round(at())  # the first one answered after a restart
        return got

    kind_.orders_since = orders_since
    # what the service's own call budget refused, by pool: a send, a cancel, and the calls a sell must hold first
    bud = type(r.budget or __import__("quantdesk_execution.broker.budget", fromlist=["x"]).RateBudget())
    take_, reserve_ = getattr(bud, "_one_lot", (bud.take, bud.reserve))
    bud._one_lot = (take_, reserve_)

    def take(self, pool="routine"):
        try:
            return take_(self, pool)
        except Exception:
            if pool in ("protect", "stop", "sell", "cancel", "priority"):
                nos.append([round(at(), 1), "instruction" if asking[0] else pool])
            raise

    def reserve(self, key, k):
        ok = reserve_(self, key, k)
        if not ok:
            nos.append([round(at(), 1), "reserve"])
        return ok

    left = []  # each instruction asked: when, the calls free then (protective, routine), and how it ended
    asking = [False]
    from quantdesk_execution.broker.alpaca import AlpacaBroker

    real_dne = getattr(AlpacaBroker, "_one_lot_dne", AlpacaBroker.do_not_exercise)
    AlpacaBroker._one_lot_dne = real_dne

    def dne(self, contract):
        w = self.budget._w
        now, asking[0] = self.budget._t(), True
        row = [str(r.clock())[11:21], w["protect"].free(now), w["routine"].free(now), "ok"]
        left.append(row)
        try:
            return real_dne(self, contract)
        except Exception as e:
            row[3] = str(e)[:30] or type(e).__name__
            raise
        finally:
            asking[0] = False

    AlpacaBroker.do_not_exercise = dne
    bud.take, bud.reserve = take, reserve
    real_match = n.match

    def match():  # an order fills at the earliest `fill_after` s after it came in
        young = [o for o in n.b.orders.values() if o.submitted_at and (r.clock() - o.submitted_at).total_seconds() < fill_after]
        # SLOWSELL=<s>: only a sale waits so long. NOBUY=<from>/<for>: no sale fills in that time, seconds after the purchase
        slow_sell, (nb0, nb1) = float(os.environ.get("SLOWSELL", 0)), (float(x) for x in os.environ.get("NOBUY", "0/0").split("/"))
        for o in n.b.orders.values():
            if o.side == "sell" and o not in young and t0[0] is not None:
                none = nb0 <= at() < nb0 + nb1
                if none or (o.submitted_at and (r.clock() - o.submitted_at).total_seconds() < slow_sell):
                    young.append(o)
                    if o.type != "stop" and str(o.status) in ("new", "accepted"):
                        hits["wait"] = hits.get("wait", 0) + 1
        kept = [(o, o.status) for o in young if n.x.statuses.can_fill(o.status)]
        for o, _ in kept:
            o.status = "held"
        real_match()
        for o, s in kept:
            o.status = s

    m = {"low": 0, "bare": 0.0, "longest": 0.0, "over": 0.0, "left": 0.0, "last": None, "bought": 0}
    hold, holds = [None], []  # how long a trade is held because the order list is not read
    first_page, seen, told, killed, eps, on = {}, [0], {}, [False], [], [None]

    def look():
        if t0[0] is None:
            seen[0] = len(r.pages)
            return
        a = at()
        d, m["last"] = (0 if m["last"] is None else a - m["last"]), a
        if kill is not None and not killed[0] and a >= kill:
            killed[0] = True
            r.kill(3)
        wait = [x for x in r.oms.trades.values() if x.active and x.trade_id in r.oms.unread]
        if wait and hold[0] is None:
            hold[0] = a
        if not wait and hold[0] is not None:
            holds.append([round(hold[0]), round(a - hold[0])])
            hold[0] = None
        held = int(n.b.pos.get(sym[0], [0])[0])
        out = sum(o.qty - o.filled for o in n.b.working(sym[0]) if o.status != "held")
        m["low"] = min(m["low"], held)
        bare = held > out
        m["bare"] += d if bare else 0
        m["over"] += d if out > held > 0 else 0
        m["left"] = m["left"] + d if held <= 0 < out else 0.0
        if bare and on[0] is None:
            on[0] = a
        if not bare and on[0] is not None:
            eps.append([round(on[0]), round(a - on[0])])
            on[0] = None
        for x in r.pages[seen[0] :]:
            first_page.setdefault(x.split("_T")[0], round(a))
        seen[0] = len(r.pages)
        if live:
            for o in list(n.b.orders.values()):
                now = (o.status, o.filled)
                if told.get(o.id) != now:
                    told[o.id] = now
                    ev = {"canceled": "canceled", "filled": "fill", "expired": "expired"}.get(o.status, "new")
                    r.gw._stream_q.append(TradeUpdate(ev, n.b.view(o), None, 0, None, "", ""))

    n.match = match
    n.clock.on_sleep[:] = [f for f in n.clock.on_sleep if getattr(f, "__func__", f) is not getattr(real_match, "__func__", real_match)] + [match]
    r.on_time.append(look)
    if dies:
        n.down_s = dies[1]
        next_process = n._next_process

        def unverified():  # the adapter of a new process is unverified until its account answers once
            r.new_process = True
            try:
                next_process()
            finally:
                r.new_process = False
            assert r.real.account_verified is False

        n._next_process = unverified
        due = [(lambda x=x: at() >= x, y) for x, y in [dies, *more]] if dies[0] is not None else []
        due += [(lambda w=n.at(z[:5], int(z[6:8])): r.clock() >= w, float(z[9:])) for z in filter(None, os.environ.get("DIEAT", "").split(","))]
        poll = n.gateway_poll

        def gateway_poll():
            for x in due:
                if not n._down() and x[0]():
                    due.remove(x)
                    n.down_s = x[1]
                    n._died()
                    break
            return poll()

        n.gateway_poll = gateway_poll
    n.run(until=UNTIL, arm_at=faulted.ARMED_AT)
    look()
    eod = None
    if os.environ.get("EOD"):  # the end-of-day job at 16:45, on the same books and the same broker
        from quantdesk_execution import jobs

        before = len(r.pages)
        n.clock.t = n.at("16:45")
        try:
            eod = ["exit", jobs.eod_reconcile(r.gw, r.gw.b, r.data)]
        except Exception as e:
            eod = ["error", type(e).__name__ + " " + str(e)[:120]]
        eod.append(sorted(set(r.pages[before:])))
    if t0[0]:  # and what it put off itself for want of calls: only the trade's notes say so
        nos += [[round((dt.datetime.fromisoformat(x[0]) - t0[0]).total_seconds(), 1), x[1]] for t in r.oms.trades.values() for x in t.notes if str(x[1]).endswith("DEFERRED_BUDGET")]
    held = int(n.b.pos.get(sym[0], [0])[0]) if sym[0] else 0
    buys = sum(o.filled for o in n.b.orders.values() if o.side == "buy")
    sells = sum(o.filled for o in n.b.orders.values() if o.side == "sell")
    out = sum(o.qty - o.filled for o in n.b.working(sym[0]) if o.status != "held") if sym[0] else 0
    if on[0] is not None:
        eps.append([round(on[0]), round(at() - on[0]), "to the end"])
    if os.environ.get("SHOW"):
        ev = [(c[0], "CALL", *c[1:]) for c in r.calls if t0[0] and c[0] >= t0[0] and (os.environ["SHOW"] == "2" or c[1] not in ("account", "clock", "calendar", "positions", "open"))]
        ev += [(dt.datetime.fromisoformat(x[0]), "NOTE", *x[1:]) for t in r.oms.trades.values() for x in t.notes]
        for e in sorted(ev, key=lambda z: z[0]):
            print(round((e[0] - t0[0]).total_seconds(), 1), *e[1:])
        for o in n.b.orders.values():
            print("ORDER", o.id, o.side, o.type, o.qty, o.status, o.filled, round((o.submitted_at - t0[0]).total_seconds(), 1), o.limit, o.stop, o.avg)
    if os.environ.get("ROWS"):
        for x in n.bot_rows():
            if str(x.get("ts"))[11:16] >= os.environ["ROWS"]:
                print("ROW", json.dumps(x, default=str)[:420])
    return {
        "src": os.environ.get("SRC_SEEN"), "slowed": [r.slowed, r.slow_lost], "beats": n.seen.heartbeats, "beat_age": r.gw.hb.age_s("options_clone"), "waits": [len(n.wire.waits), sum(x[3] for x in n.wire.waits), max([x[2] for x in n.wire.waits] or [0])], "code": str(Path(quantdesk_execution.__file__).resolve()),
        "holds": holds + ([[round(hold[0]), round(at() - hold[0]), "to the end"]] if hold[0] is not None else []), "lists": lists, "nos": nos, "urgent": urgent,
        "posts": posts, "buy_posts": getattr(r, "buys_sent", []), "bot_died": bot_died, "auto": AUTO, "died": [str(x)[11:19] for x in n.died_at],
        "buy_orders": [[str(o.submitted_at)[11:19], o.symbol, o.status, o.filled] for o in n.b.orders.values() if o.side == "buy"],
        "actor": arming_actor[0], "signals": signals,
        "seed": seed, "prof": prof, "lax": lax, "bucket": bucket, "p": p, "begin": begin, "len": length, "slow": slow, "delay": delay, "latency": latency,
        "live": live, "fill_after": fill_after, "kill": kill and round(kill), "dies": dies and [round(dies[0] or 0), dies[1]], "skewed": os.environ.get("SKEW"), "hits": hits | {"kept": getattr(r, "kept_refused", 0)}, "left": left, "eod": eod, "recv": getattr(n, "recv", None), "dne": getattr(r, "dne_got", []), "sold_at": [str(o.submitted_at.astimezone(n.day_tz) if hasattr(n, "day_tz") else o.submitted_at)[11:19] for o in n.b.orders.values() if o.side == "sell" and o.filled], "got": getattr(n, "got", None) and {k: [len(v), max(v, default=0)] for k, v in n.got.items()}, "own_rows": {k: v and [len(v), v[0], v[-1]] for k, v in getattr(n, "own_rows", {}).items()}, "bad_rows": (lambda z: z and [len(z), z[0], z[-1]])(getattr(n, "bad_rows", None)), "shape": shape, "turn": round(turn),
        "asked": t0[0] is not None, "buys": buys, "sells": sells, "low": m["low"], "end": [held, out], "bare": round(m["bare"]), "eps": eps, "over": round(m["over"]),
        "left_end": round(m["left"]), "secs": round(at()), "trades": [[t.state, t.held, t.exit_reason] for t in r.oms.trades.values()],
        "bot": [[x.active, x.fill, x.exit_reason] for x in n.r.plans] if n.r else None, "pages": first_page, "bot_pages": len(n.pages.keys()),
        "refused": r.budget.refused, "errors": n.seen.poll_failures[:2] + n.seen.loop_errors[:2], "gw_err": len(n.seen.poll_failures),
        "armed": n.rig.gw.arming is not None,
        "sales": [[o.type, o.status, o.filled, round((o.submitted_at - t0[0]).total_seconds()), str(o.submitted_at)[11:19], o.avg] for o in n.b.orders.values() if o.side == "sell"] if t0[0] else [],
        "plan": [[x.state, x.fill, x.exit_reason, x.notes[-2:]] for x in n.r.plans] if n.r else None,
        "answer": [(lambda v: v and [v.get("state"), v.get("status"), v.get("codes"), v.get("filled_qty"), v.get("held")])(r.gw.intent_view(x.entry_id, "options_clone")) for x in n.r.plans] if n.r else None,
        "texts": [[t[0], t[2][:700], t[3]] for t in getattr(n.pages, "texts", [])],
        "day": [{k: x.get(k) for k in ("event", "ts", "day", "trades", "open", "flat", "flat_at_check", "exit_reason", "pnl")} for x in n.bot_rows() if x.get("event") in ("session_end", "verify_flat", "trade_closed")],
        "acc": acc, "acc_from": acc_from[0] and str(acc_from[0])[11:19], "acc_asked": acc_asked, "db": db and [db_off, db], "bought_at": t0[0] and str(t0[0])[11:19],
        "arming": [[str(x[0])[11:19], x[1], list(x[2])] for x in n.arming],
        "symbol": sym[0], "page_rows": [[str(x.get("ts"))[11:19], x.get("key") or x.get("page") or str(x)[:200]] for x in n.bot_rows() if x.get("event") == "page"],
        "no_stop": [[str(z[0])[11:19], z[1]] for z in n.without_a_stop()], "all_pages": sorted(set(r.pages)),
    }


print("CODE", Path(quantdesk_execution.__file__).resolve().parents[2].name, Path(quantdesk_options_clone.__file__).resolve().parents[2].name, flush=True)
UNTIL = sys.argv[4] if len(sys.argv) > 4 else "10:46"
RESTART = float(sys.argv[5]) if len(sys.argv) > 5 else 0
CLEAN = len(sys.argv) > 6
a, count, lax = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] == "lax"
w = time.time()
sink = sys.stdout
for s in range(a, a + count):
    d = Path(tempfile.mkdtemp(prefix="bn-"))
    try:
        if not os.environ.get("SHOW"):
            sys.stdout = open(os.devnull, "w")  # noqa: SIM115
        try:
            o = night(s, lax, d)
        finally:
            sys.stdout = sink
        print("N " + json.dumps(o, default=str), flush=True)
    except Exception as e:  # noqa: BLE001
        import traceback
        sys.stdout = sink
        print("RIGERROR", s, type(e).__name__, str(e)[:200], traceback.format_exc()[-500:].replace("\n", " / "), flush=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)
print("SECS", round(time.time() - w, 1))
