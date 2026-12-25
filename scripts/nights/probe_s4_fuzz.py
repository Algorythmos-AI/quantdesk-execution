"""S4 random nights over the real adapter. Same seed = same trades, faults by the clock, market by the clock, on tip and base.
S4_FROM / S4_N / S4_OUT (json lines) / S4_SECS (stop after)."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from quantdesk_core.clock import ET

from probe_s4_net import SYMS, Died, NetRig, h, occ, where
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.stream import TradeUpdate

LOST = ["before", "after", "late_arrival"]
CODES = [403, 404, 422, 429, 500, 503]
PROFILES = ("ids", "lossy", "refused", "wrong", "lists", "mix", "one_trade", "flicker")
KINDS = ("id", "cid", "open", "list", "positions", "position", "place", "cancel", "account")


def leftover(r: Any) -> bool:
    """A closed trade has a sell or a stop that can still fill at the broker."""
    for t in r.oms.trades.values():
        if t.state == "closed":
            for c in (*t.protect_cids, *t.exit_cids):
                o = r.b.orders.get(r.b.by_cid.get(c, ""))
                if o is not None and statuses.can_fill(o.status) and o.status != "held":
                    return True
    return False


def night(seed: int, tmp: Path, lax: bool = False) -> dict[str, Any]:
    g = h("night", seed)
    prof = PROFILES[seed % len(PROFILES)]
    n = g.choice([1, 1, 2, 2, 3])
    late = g.random() < 0.35  # the session's end falls inside the run
    t0 = dt.datetime(2026, 12, 1, 15, 38, tzinfo=ET) if late else dt.datetime(2026, 12, 1, 10, 30, tzinfo=ET)
    r = NetRig(tmp, now=t0)
    r.lax = lax
    r.armed_up()
    start = r.clock()
    LEN, CALM = 330.0, 170.0
    bucket = g.choice([4, 10, 30, 90])
    p = g.choice([0.15, 0.3, 0.6])
    slow = g.choice([0.0, 0.0, 0.5, 5.0])
    victim = occ(g.choice(SYMS[:n]))
    r.slow = slow

    entering = [False]

    def at() -> float:
        return (r.clock() - start).total_seconds()

    def fault(kind: str, key: str) -> Any:
        if at() > LEN or kind not in KINDS:
            return None
        if entering[0] and kind in ("account", "open", "positions", "position"):
            return None  # the entry itself gets a view: what is attacked is what comes after
        x = h("f", seed, kind, int(at() // bucket))
        on = x.random() < p
        if prof == "ids":
            y = h("i", seed, int(at() // (bucket * 6)))
            if kind in ("id", "cid"):
                return y.choice(["before", 504]) if y.random() < 0.7 and (kind == "id" or y.random() < 0.6) else None
            return x.choice(LOST) if on and kind in ("place", "cancel") else None
        if prof == "one_trade":
            if kind == "id":
                o = r.b.orders.get(key)
                return 504 if o is not None and o.symbol == victim else None
            return x.choice(LOST) if on and kind in ("place", "cancel") else None
        if prof == "flicker":
            if kind in ("id", "cid"):
                return x.choice(["before", 504, None])
            return x.choice(LOST) if on and kind in ("place", "cancel") else None
        if prof == "lists":
            if kind in ("id", "cid"):
                return 504 if h("i", seed, int(at() // (bucket * 6))).random() < 0.6 else None
            if kind in ("open", "list"):
                return x.choice(["stale", "short", "reversed", "no_newest", "twice", 504]) if on else None
            if kind == "positions":
                return "stale" if on else None
            return x.choice(LOST) if on and kind in ("place", "cancel") else None
        if not on:
            return None
        if prof == "lossy":
            return None if kind == "account" and x.random() < 0.7 else x.choice(LOST if kind == "place" else LOST[:2])
        if prof == "refused":
            return None if kind == "account" else x.choice(CODES)
        if prof == "wrong":
            return x.choice(["wrong", "twice", None]) if kind in ("id", "cid", "place", "cancel", "list", "open") else None
        return x.choice([*LOST, *CODES, "wrong", "twice", "stale", "short", "no_newest"])

    out: dict[str, Any] = {"seed": seed, "prof": prof, "n": n, "p": p, "bucket": bucket, "slow": slow, "late": late,
                           "eps": [], "over": [], "raise": [], "short": 0}
    open_ep: dict[str, float] = {}
    ep_buy: dict[str, bool] = {}
    was, lep = [r.clock()], [0.0]
    out["left"] = 0.0

    def watch() -> None:
        for s in SYMS[:n]:
            c = occ(s)
            held, stop, sell, buys = r.books(c)
            if held < 0:
                out["short"] = min(out["short"], held)
            if stop + sell > max(held, 0) and held >= 0:
                if not out["over"] or out["over"][-1][1:] != [s, held, stop, sell]:
                    out["over"].append([round(at(), 1), s, held, stop, sell])
            bare = held - stop - sell > 0
            if bare and s not in open_ep:
                open_ep[s], ep_buy[s] = at(), False
            if bare and buys:
                ep_buy[s] = True
            if not bare and s in open_ep:
                a = open_ep.pop(s)
                out["eps"].append([s, round(a, 1), round(at() - a, 1), ep_buy[s]])
        lep[0] = lep[0] + (r.clock() - was[0]).total_seconds() if leftover(r) else 0.0
        out["left"] = max(out["left"], round(lep[0], 1))
        was[0] = r.clock()

    # the market, by the clock: every 3 s, one draw a contract
    done_mkt = [0]
    sell_live = g.choice([0.15, 0.5, 0.9])

    def market() -> None:
        k = int(at() // 3)
        while done_mkt[0] < k:
            done_mkt[0] += 1
            for s in SYMS[:n]:
                x = h("m", seed, s, done_mkt[0])
                for o in list(r.b.working(occ(s), "buy")):
                    if x.random() < 0.25:
                        r.b.fill(o.id, "2.00", x.choice([1, None]))
                        stream(o)
                for o in list(r.b.working(occ(s))):
                    if o.status == "held":
                        continue
                    if o.type == "limit" and x.random() < sell_live:
                        q = x.choice([None, None, 1])
                        if r.b.held_qty(o.symbol) >= (q or o.qty - o.filled):
                            r.b.fill(o.id, str(o.limit), q)
                            stream(o)
                        elif lax:
                            r.b.fill(o.id, str(o.limit), q)
                    elif o.type == "stop" and x.random() < float(os.environ.get('S4_STOP', 0.006)):
                        q = x.choice([None, 1])
                        if r.b.held_qty(o.symbol) >= (q or o.qty - o.filled) or lax:
                            r.b.fill(o.id, "1.50", q)
                            stream(o)
        watch()

    up = g.random() < float(os.environ.get("S4_UP", 0.3))

    def stream(o: Any) -> None:
        if up:
            r.gw._stream_q.append(TradeUpdate("fill", r.b.view(o), None, 0, None, "", ""))

    r.on_time.append(market)
    if up:
        r.gw.on_stream_state(True)
    r.cancel_latency = g.choice([0.0, 0.0, 1.0, 8.0])

    # crashes at any write
    real_fsync = os.fsync
    crash_at = sorted(g.uniform(5, LEN) for _ in range(g.choice([0, 0, 1, 2])))
    arm_crash = [0]

    def fsync(fd: int) -> None:
        if arm_crash[0]:
            arm_crash[0] -= 1
            if arm_crash[0] == 0:
                raise Died

    os.fsync = fsync  # type: ignore[assignment]
    r.fault = fault
    entries = {s: g.uniform(0, 12) for s in SYMS[:n]}
    qty = {s: g.choice([1, 2, 2, 3]) for s in SYMS[:n]}
    ttl = {s: g.choice([20, 60]) for s in SYMS[:n]}
    docs: dict[str, Any] = {}
    exits = {s: (g.uniform(60, LEN), g.choice(["exit", "exit", "flatten", "part", "none"])) for s in SYMS[:n]}
    moves = {s: g.uniform(40, LEN) for s in SYMS[:n] if g.random() < 0.5}
    kill = (g.uniform(100, LEN), g.choice([2, 3])) if g.random() < 0.3 else None
    ex_docs: dict[str, Any] = {}
    mv_docs: dict[str, Any] = {}
    crashes = 0
    asked: dict[str, float] = {}
    flat: dict[str, float] = {}
    last_post = {}

    def step() -> None:
        nonlocal kill
        r.clock.sleep(2.0)
        for x in r.quotes.q.values():
            x["ts"] = None
        r.beat()
        r.remember()
        r.gw.poll()
        for s in SYMS[:n]:
            if s not in docs and at() >= entries[s]:
                c = occ(s)
                r.quotes.set(c, "1.98", "2.00")
                docs[s] = r.intent(engine="options_clone", symbol=s, option=True, occ=c, qty=qty[s], limit=2.0,
                                   stop=1.5, max_loss=100 + 200 * qty[s], ttl=ttl[s])
                entering[0] = True
                try:
                    r.gw._view()
                    r.gw.reconcile_clean = True  # the gate of entries is not what is attacked
                    out.setdefault("entry", []).append(r.submit(docs[s]).codes)
                finally:
                    entering[0] = False
            if s in moves and at() >= moves[s] and s in docs:
                mv_docs.setdefault(s, dict(r.intent("protect", engine="options_clone", symbol=s, option=True,
                                                    occ=occ(s), qty=qty[s], limit=None, stop=1.7, reason="TRAIL")))
                if last_post.get("m" + s, -9) + 5 <= at() < moves[s] + 60:
                    last_post["m" + s] = at()
                    r.submit(dict(mv_docs[s]))
            when, how = exits[s]
            if how != "none" and at() >= when and s in docs and r.b.held_qty(occ(s)) > 0:
                if s not in ex_docs:
                    ex_docs[s] = r.ex(s, max(1, qty[s] - 1) if how == "part" else qty[s], "flatten" if how == "flatten" else "exit")
                    asked[s] = at()
                if last_post.get(s, -9) + 4 <= at():
                    last_post[s] = at()
                    r.submit(dict(ex_docs[s]))
        if kill and at() >= kill[0]:
            r.kill(kill[1])
            kill = None

    try:
        while at() < LEN + CALM:
            if crash_at and at() >= crash_at[0]:
                crash_at.pop(0)
                arm_crash[0] = g.randint(1, 12)
            try:
                step()
            except Died:
                arm_crash[0] = 0
                crashes += 1
                r.late = [x for x in r.late]
                if g.random() < 0.5:
                    r.takes(g.choice([1, 10, 40]))
                while True:
                    try:
                        r.restart()
                        break
                    except Died:  # pragma: no cover
                        continue
                if up:
                    r.gw.on_stream_state(True)
            except Exception as e:  # noqa: BLE001
                out["raise"].append([round(at(), 1), type(e).__name__, str(e)[:80]])
                arm_crash[0] = 0
            watch()
    finally:
        os.fsync = real_fsync
    for s, a in list(open_ep.items()):
        out["eps"].append([s, round(a, 1), round(at() - a, 1), ep_buy[s], "to the end"])
    end = {}
    for s in SYMS[:n]:
        c = occ(s)
        mine = sum(t.held for t in r.oms.trades.values() if t.symbol == c and t.active)
        end[s] = [*r.books(c), mine, [t.state for t in r.oms.trades.values() if t.symbol == c]]
    out["end"] = end
    out["tries"] = [[round((x[0] - start).total_seconds(), 1), *x[1:]] for x in r.oversell_tries]
    out["crashes"], out["kill_at"], out["exits"] = crashes, kill, exits
    pg = sorted({x for x in r.pages if not x[-1].isdigit() or "_T" not in x})
    out["pages"] = pg
    if os.environ.get("S4_TRACE"):
        ev = [(c[0], "CALL", *c[1:]) for c in r.calls if c[1] not in ("account", "clock", "calendar", "positions")]
        ev += [(dt.datetime.fromisoformat(x[0]), "NOTE", t.symbol[:3], *x[1:]) for t in r.oms.trades.values() for x in t.notes]
        lo, hi = (float(v) for v in os.environ["S4_TRACE"].split(","))
        for e in sorted(ev, key=lambda z: z[0]):
            v = (e[0] - start).total_seconds()
            if lo <= v <= hi:
                print(round(v, 1), *e[1:])
        for o in r.b.orders.values():
            print("ORDER", o.id, o.cid[-12:], o.symbol[:3], o.side, o.type, o.qty, o.status, o.filled, round((o.submitted_at - start).total_seconds(), 1))
        print("LEGS", [(x.cid[-6:], str(x.state), x.broker_id, x.filled_qty) for x in r.outbox.legs.values()])
    return out


def test_nights() -> None:
    a, n = int(os.environ.get("S4_FROM", 0)), int(os.environ.get("S4_N", 8))
    secs, lax = float(os.environ.get("S4_SECS", 50)), os.environ.get("S4_LAX") == "1"
    f = os.environ.get("S4_OUT")
    t0, done = time.time(), 0
    print("\nCOPY", where())
    with open(f, "a") if f else open(os.devnull, "w") as fh:  # noqa: SIM115
        for seed in range(a, a + n):
            if time.time() - t0 > secs:
                break
            d = Path(tempfile.mkdtemp(prefix="s4-"))
            try:
                o = night(seed, d, lax)
            finally:
                shutil.rmtree(d, ignore_errors=True)
            fh.write(json.dumps(o) + "\n")
            if not f:
                print(json.dumps(o))
            done += 1
    print("SEEDS", done, "in", round(time.time() - t0, 1), "s")
