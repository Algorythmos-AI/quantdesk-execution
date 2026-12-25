"""Nights of the order service against a fake broker and a fake lease store, in simulated time.
  named                    the nights kept by hand, with their orders
  short SECONDS...         one read of the account view fails for so many seconds, at many moments
  hold CALL_SECONDS        the store comes back at every half second from 47 to 76.5 s
  read SEED COUNT          random nights with one failing read of the account view
  full SEED COUNT LOTS     random nights: used-up call windows, restarts, exits, kills; LOTS is a digit a trade (1, 11, 1111)
A line a night goes to out.txt: key, class, orders, times in seconds. The summary goes to the screen.
bare: a held lot with neither a stop nor a sell. sellonly: no stop, a sell works. over: more on sale than held."""
from __future__ import annotations
import collections, hashlib, json, os, random, sys, time
from probe_db3_gen import cats, run
from probe_db3_lib import NEW, OWN_WAIT

LIMIT = float(os.environ.get("LIMIT", 5400))
T0 = time.time()
OVER = ("SHORT", "OVERSELL_WORKING", "DOUBLE_ATTEMPT", "EXIT_TWICE")


def full(s: int, lots: str) -> dict:
    R = random.Random(s); s0 = round(R.uniform(.3, 4), 2)
    L = R.choice([R.uniform(20, 300), R.uniform(44, 75), R.uniform(60, 115)])
    back = round(s0 + L, 2)
    P = lambda: R.choice([{}, {}, {}, {"at": [[round(R.uniform(0, 20), 1), None]]}, {"on_cancel": R.choice([0, 0, 1])}, {"on_land": 0}])
    sc = {"trades": [int(x) for x in lots], "store": [[s0, R.choice(["freeze", "stop", "drop", "lockheld", "readonly"])], [back, "up"]],
          "call": [[0, R.choice([.05, .1, .2, .3, .5, 1, 1.5, 2])]], "frac": R.choice([.05, .5, .95]), "sells": [P() for _ in range(8)], "land": [[0, R.choice([0, 0, 0, .3, 1, 3])]],
          "showpc": R.random() < .5, "acts": [], "end": round(back + R.choice([80, 130]), 1)}
    sc["step"] = [R.randrange(0, 90 * len(lots)) if R.random() < .7 else R.randrange(0, 400), "fill", R.randrange(0, 13), R.choice([0, 30, 60, 200]), R.randrange(0, 9)]
    if R.random() < .35:
        for i in range(len(lots)):
            if R.random() < .7: sc["acts"].append([round(R.uniform(5, back + 20), 1), R.choice(["exit", "flatten"]), i, int(lots[i]), R.choice([0, 3, 30])])
    if R.random() < .2: sc["acts"].append([round(R.uniform(10, back + 20), 1), "kill", R.choice([2, 3, 3])])
    if R.random() < .25: sc["acts"].append([round(R.uniform(44, back + 15), 1), "restart"])
    return sc


def read(s: int) -> dict:
    R = random.Random(s); s0 = round(R.uniform(.3, 4), 2); call = R.choice([.05, .1, .2, .3, .5, 1, 2]); land = R.choice([0, .3, .5, 1, 3, 8])
    sc = {"trades": [1], "store": [[s0, R.choice(["freeze", "stop", "drop", "lockheld"])], [250, "up"]], "call": [[0, call]], "land": [[0, land]], "showpc": R.random() < .5, "end": s0 + 130,
          "sells": [R.choice([{}, {"at": [[round(R.uniform(0, 20), 1), None]]}]) for _ in range(5)]}
    tf = round(R.uniform(30, 75), 1); D = R.choice([20, 40, 60, 90]); R.choice([8, 14, 20])
    sc["faults"] = [[tf, tf + D, R.choice(["positions", "account", "open_orders"]), "lost", 99]]; sc["tmo"] = 1.0
    return sc


def fault(flt: str, t0: float, D: float, land: float, call: float = .2, back: float = 180, end: float = 220) -> dict:
    return {"trades": [1], "store": [[2.0, "freeze"], [back, "up"]], "call": [[0, call]], "land": [[0, land]], "end": end, "sells": [{}], "tmo": 1.0, "acts": [], "faults": [[t0, t0 + D, flt, "lost", 99]]}


class Out:
    def __init__(self) -> None:
        self.f = open("out.txt", "w"); self.n = 0; self.c: collections.Counter = collections.Counter(); self.h: dict = collections.defaultdict(list); self.top: dict = collections.defaultdict(list); self.early = False
    def time_left(self) -> bool:
        if time.time() - T0 > LIMIT: self.early = True
        return not self.early
    def night(self, key: str, sc: dict, more: str = "", steps: bool = False):
        self.n += 1; back = sc["store"][1][0]
        try: n = run(sc)
        except Exception as e:
            self.c["ERR"] += 1; self.h["ERR"].append(key); self.f.write(f"{key} ERR {type(e).__name__} {str(e)[:120]}\n"); self.f.flush(); return None
        rs = [x[0] for x in n.log if "restart as" in str(x[1])]
        cl = "at_return" if rs and abs(rs[0] - back) < 12 else "restart" if rs else "acts" if sc.get("acts") else "plain"
        sends = [(x[0], x[2].split(" age=")[0]) for x in n.log if x[1] == "send"]
        sig = hashlib.sha256(json.dumps(sends).encode()).hexdigest()[:10]
        ne = [(round(g[0], 1), round(g[1] - g[0], 1)) for v in n.neither.values() for g in v if g[1] > g[0]]
        gap = sum(g[1] - g[0] for v in n.gaps.values() for g in v); bare = sum(x[1] for x in ne); worst = max(ne, key=lambda x: x[1], default=(0, 0))
        hits = collections.Counter(h[0] for h in n.hits); over = sum(hits[x] for x in OVER)
        self.c[cl] += 1
        for h in hits: self.h[f"{cl} {h}"].append(key)
        self.top[cl].append((worst[1], key, worst[0]))
        self.f.write(f"{key} {cl} {sig} maxbare {worst[1]} from {worst[0]} bare {bare:.1f} sellonly {max(gap - bare, 0):.1f} over {over} givenup {sum(x != 'kept' for x in n.ended)} maxage {n.max_age:.1f} nostop_pages {len(n.paged('NO_STOP'))} hits {','.join(sorted(hits)) or '-'}{more}\n"); self.f.flush()
        if steps:
            print("==", key, json.dumps(sc))
            for x in n.log:
                if x[1] in ("send", "landed", "placed", "canceled", "fill", "err", "CRASH", "STEP") or "restart as" in x[1]: print("  ", *x)
            print("   bare (from, for):", [x for x in ne if x[1] > 1], "| at the window's end:", n.ended, "| hits:", n.hits[:6], "| pages:", sorted(set(n.r.pages[n.pages0:])), flush=True)
        return n
    def close(self) -> None:
        self.f.close()
        print(f"nights {self.n} {dict(self.c)} rule {'yes' if NEW else 'no'} own wait for reads by id {'yes' if OWN_WAIT else 'no'} minutes {(time.time() - T0) / 60:.1f}" + (" STOPPED EARLY: the time was up" if self.early else ""))
        for k, v in sorted(self.h.items()): print("  hit", k, len(v), v[:10])
        for k, v in sorted(self.top.items()):
            v.sort(reverse=True); print(f"  {k}: bare over 20 s in {sum(x[0] > 20 for x in v)} of {len(v)}; longest (seconds, night, from)", v[:5])


def main(a: list[str]) -> None:
    o = Out(); kind = a[0]
    if kind == "named":
        o.night("5000126", full(5000126, "1"), steps=True)
        o.night("5000540", full(5000540, "1"), steps=True)
        o.night("easier", fault("account", 54, 60, 1, .3, 250, 330), steps=True)
        for f in ("positions", "open_orders"): o.night("easier_" + f, fault(f, 48, 60, 3, .3, 250, 330), steps=True)
        S = full(5000126, "1"); S["step"] = [22, "fill", 20, 60, 20]; S["acts"] = [[50, "kill", 3]]; o.night("5000126_kill", S, steps=True)
        o.night("hold_1", {"trades": [1], "store": [[2.3, "freeze"], [62.3, "up"]], "call": [[0, .4]], "land": [[0, .5]], "end": 190, "sells": [{}]}, steps=True)
        o.night("hold_2", {"trades": [1], "store": [[3.1, "freeze"], [69.0, "up"]], "call": [[0, .3]], "land": [[0, .3]], "end": 120, "sells": [{}]}, steps=True)
    elif kind == "short":
        for D in [float(x) for x in a[1:]]:
            m = []
            for flt in ("account", "positions", "open_orders"):
                for t0 in range(40, 72, 2):
                    for land in (.3, 1, 3):
                        if not o.time_left(): break
                        n = o.night(f"{flt}-{D:g}-{t0}-{land:g}", fault(flt, t0, D, land))
                        if n: m.append((round(n.nmax(), 1), flt, t0, land))
            print(f"fault of {D:g} s: bare over 20 s in {sum(x[0] > 20 for x in m)} of {len(m)}; longest (seconds, read, from, cancel lands after)", max(m, default=None), flush=True)
    elif kind == "hold":
        c0 = float(a[1])
        for land in (0, .3, 1, 3):
            m = []; k = 0
            for s0 in (1.0, 2.3, 3.1):
                for b in range(60):
                    if not o.time_left(): break
                    back = 47 + b * .5; k += 1
                    n = o.night(f"{land:g}-{s0:g}-{back:g}", {"trades": [1], "store": [[s0, "freeze"], [back, "up"]], "call": [[0, c0]], "land": [[0, land]], "end": back + 45, "sells": [{}]})
                    if n and n.nmax() > 8 + land + 3 * c0: m.append((round(n.nmax(), 1), s0, back))
            print(f"call {c0:g} s, cancel lands after {land:g} s: long bare in {len(m)} of {k}; longest (seconds, lost at, back at)", max(m, default=None), flush=True)
    else:
        for s in range(int(a[1]), int(a[1]) + int(a[2])):
            if not o.time_left(): break
            if kind == "full":
                sc = full(s, a[3]); x = f" store {sc['store'][0][1]}-{sc['store'][1][0]:g} call {sc['call'][0][1]:g} land {sc['land'][0][1]:g} step {'/'.join(map(str, sc['step']))}"
            else:
                sc = read(s); x = f" fault {sc['faults'][0][2]} {sc['faults'][0][0]:g}-{sc['faults'][0][1]:g} call {sc['call'][0][1]:g} land {sc['land'][0][1]:g}"
            o.night(str(s), sc, x)
    o.close()


main(sys.argv[1:])
