"""Random nights: a seed gives a script (a dict), so a hit can be shrunk by deleting items."""
from __future__ import annotations
import collections, copy, json, os, random, sys, time
from probe_db3_lib import Night, show, Crash, NEW

KINDS = ["freeze", "stop", "drop", "slow", "lockheld", "readonly", "refuse", "flap", "two"]

def gen(seed: int, faults: bool = True) -> dict:
    sc = _gen(seed, faults)
    R = random.Random(-seed - 1)
    if R.random() < 0.6:  # the minutes that matter: faults, asks and crashes at 35 to 115 s of a long outage
        s0 = sc["store"][0][0]
        if sc["kind"] not in ("flap", "two"):
            e = round(s0 + R.choice([R.uniform(50, 110), R.uniform(80, 180)]), 2); d = e - sc["store"][-1][0]
            sc["store"][-1][0] = e; sc["end"] = round(sc["end"] + d, 1)
        sc["call"] = [[0, R.choice([0.1, 0.1, 0.2, 0.2, 0.5, 1, 2])]] + sc["call"][1:]
        for a in sc["acts"]:
            if a[1] in ("kill", "exit", "flatten", "protect", "entry"): a[0] = round(R.uniform(30, 115), 1)
        for i, a in enumerate(sc.get("entry_fill", [])):
            at = [x[0] for x in sc["acts"] if x[1] == "entry"][0]; a[0] = round(at + R.choice([R.uniform(0.1, 5), R.uniform(0, 80)]), 1)
        for f in sc["faults"]: w = f[1] - f[0]; f[0] = round(R.uniform(40, 90), 1); f[1] = round(f[0] + w, 1)
        if sc.get("crash"): sc["crash"][0] = round(R.uniform(40, 100), 1)
        for c in sc.get("crash_px", []): c[0] = round(R.uniform(40, 120), 1)
    sc["end"] += 60 if sc.get("crash") else -60
    return sc


def _gen(seed: int, faults: bool = True) -> dict:
    R = random.Random(seed)
    k = R.choice(KINDS)
    n = R.choice([1, 1, 1, 2, 3, 4])
    lots = [R.choice([1, 1, 1, 2, 3]) for _ in range(n)]
    s0 = round(R.uniform(0.05, 6), 2)
    L = R.choice([R.uniform(5, 45), R.uniform(44, 75), R.uniform(70, 125), R.uniform(110, 200)])
    m = "freeze" if k in ("refuse", "flap", "two") else k
    arg = [round(R.uniform(0.5, 11), 1)] if k == "slow" else []
    e = round(s0 + L, 2)
    st = [[s0, m, *arg], [e, "up"]]
    end = e + 170
    if k == "flap":
        st = [[s0, "freeze"]]; x = s0
        for _ in range(R.randint(1, 4)):
            x += R.uniform(8, 90); st.append([round(x, 2), "up"]); x += R.uniform(0.3, 5); st.append([round(x, 2), R.choice(["freeze", "stop", "drop"])])
        x += R.uniform(20, 120); st.append([round(x, 2), "up"]); e = x; end = x + 170
    if k == "two":
        x = e + R.uniform(3, 60); y = x + R.uniform(40, 130)
        st += [[round(x, 2), R.choice(["freeze", "stop", "drop"])], [round(y, 2), "up"]]; e = y; end = y + 170
    base = R.choice([0.1, 0.1, 0.1, 0.2, 0.2, 0.3, 0.5, 0.5, 1, 1, 1.5, 2, 2, 3, 4, 5, 7, 10])
    call = [[0, base]]
    if faults and R.random() < 0.3:
        call.append([round(R.uniform(0, 110), 1), R.choice([0.2, 1, 2, 3, 5, 10])])
    sc: dict = {"kind": k, "trades": lots, "store": st, "call": call, "frac": R.choice([0.05, 0.5, 0.95]), "acts": [], "faults": [], "land": [], "sells": [], "end": round(end, 1),
                "budget": R.random() < 0.8}
    for _ in range(6):
        p: dict = {}
        x = R.random()
        if x < 0.25: p["at"] = [[round(R.uniform(0, 12), 2), None]]
        elif x < 0.45: p["at"] = [[round(R.uniform(0, 12), 2), 1]]
        if R.random() < 0.15: p["on_cancel"] = R.choice([0, 1])
        if R.random() < 0.15: p["on_land"] = R.choice([0, 1])
        sc["sells"].append(p)
    if R.random() < 0.35:
        sc["land"].append([0, R.choice([0.3, 1.0, 3.0, 8.0])])
        sc["showpc"] = R.random() < 0.5
    if R.random() < 0.3: sc["acts"].append([round(R.uniform(0, e + 20), 1), "kill", R.choice([1, 2, 3, 3, 3])])
    for _ in range(R.choice([0, 0, 1, 1, 2, 3])):
        i = R.randrange(n); full = R.random() < 0.6
        sc["acts"].append([round(R.uniform(0, e + 20), 1), R.choice(["exit", "flatten"]), i, lots[i] if full else R.randint(1, lots[i]), R.choice([0, 3, 30])])
    if R.random() < 0.3: sc["acts"].append([round(R.uniform(0, e + 20), 1), "protect", R.randrange(n), R.choice([1.6, 1.7, 1.8])])
    if n < 4 and R.random() < 0.4:
        at = round(R.uniform(0, e + 30), 1); q = R.choice([1, 2, 3])
        sc["acts"].append([at, "entry", n, q, R.choice([60, 120, 300])])
        sc["entry_fill"] = [[round(at + R.uniform(0.2, 120), 1), R.choice([None, None, 1])]]
    if R.random() < 0.15: sc["crash_px"] = [[round(R.uniform(5, e + 30), 1), R.randrange(n)]]
    if R.random() < 0.2:
        i = R.randrange(n); a = R.uniform(0, 90); sc["acts"] += [[round(a, 1), "quote_off", i], [round(a + R.uniform(5, 60), 1), "quote_on", i]]
    if R.random() < 0.15: sc["acts"].append([round(R.uniform(40, e + 5), 1), "clear"])
    if R.random() < 0.15: sc["now"] = [15, 48]
    if R.random() < 0.2:
        sc["crash"] = [round(R.uniform(0, e + 5), 1), R.choice(["place_sell", "place_stop", "cancel_stop", "cancel_limit", "get", "position", "positions"]), R.choice(["before", "after"]), round(R.uniform(1, 40), 1)]
    if k == "refuse": sc["acts"].append([round(R.uniform(s0, e), 1), "rival", *(["force"] if R.random() < 0.3 else [])])
    elif R.random() < 0.3: sc["acts"].append([round(s0 + R.uniform(115, 150), 1), "rival"])
    if faults:
        for _ in range(R.choice([0, 0, 1, 2, 3])):
            a = round(R.uniform(0, e + 10), 1)
            sc["faults"].append([a, round(a + R.uniform(1, 40), 1), R.choice(["place_sell", "place_stop", "cancel_stop", "cancel_limit", "cancel_buy", "place_buy", "get", "position", "positions", "open_orders", "account", "get_by_client_id"]), R.choice(["lost", "never", "429", "refuse"]), R.choice([1, 1, 2, 5])])
        sc["tmo"] = R.choice([1.0, 10.0])
    return sc

IGN = ()
def cats(n: Night) -> set[str]: return {h[0] for h in n.hits}

def run(sc: dict) -> Night:
    n = Night(copy.deepcopy(sc))
    try: return n.run()
    finally: n.close()

def shrink(sc: dict, want: str, tries: int = 150) -> dict:
    def has(x):
        try: return want in cats(run(x))
        except Exception: return False
    changed = True
    while changed and tries > 0:
        changed = False
        for key in ("acts", "faults", "land", "sells", "trades", "entry_fill", "crash_px", "call"):
            for i in reversed(range(len(sc.get(key, [])))):
                if key in ("trades", "call") and len(sc[key]) == 1: continue
                x = copy.deepcopy(sc); x[key].pop(i); tries -= 1
                if has(x): sc = x; changed = True
        for key in ("crash", "now", "showpc", "budget", "tmo"):
            if key in sc:
                x = copy.deepcopy(sc); x.pop(key); tries -= 1
                if has(x): sc = x; changed = True
        if isinstance(sc.get("sells"), list) and sc["sells"]:
            for i, p in enumerate(sc["sells"]):
                for kk in list(p):
                    x = copy.deepcopy(sc); x["sells"][i].pop(kk); tries -= 1
                    if has(x): sc = x; changed = True
        for i, l in enumerate(sc["trades"]):
            if l > 1:
                x = copy.deepcopy(sc); x["trades"][i] = l - 1; tries -= 1
                if has(x): sc = x; changed = True
    return sc

if __name__ == "__main__":
    a, secs, out = int(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
    fl = len(sys.argv) < 5 or sys.argv[4] != "nofault"
    t0 = time.time(); c: collections.Counter = collections.Counter(); ex: dict = {}; g: dict = {}; g2: dict = {}; k = 0
    with open(out, "a") as fh:
        while time.time() - t0 < secs:
            seed = a + k; sc = gen(seed, fl)
            try: n = run(sc)
            except Exception as e:
                fh.write(json.dumps({"seed": seed, "boom": repr(e)[:200]}) + "\n"); c["BOOM"] += 1; ex.setdefault("BOOM", []).append(seed); k += 1; continue
            k += 1
            cs = cats(n)
            for x in cs: c[x] += 1; ex.setdefault(x, []).append(seed)
            gm = n.gapmax()
            if gm > g.get(sc["kind"], (0, 0))[0]: g[sc["kind"]] = (round(gm, 1), seed)
            for x in n.ended: c["end:" + x] += 1
            sp = max(x[1] for x in sc["call"]); cl = "le0.5" if sp <= .5 else "le2" if sp <= 2 else "gt2"
            lg = max([x[1] - x[0] for v in n.gaps.values() for x in v if x[5]], default=0)
            key = (sc["kind"], cl)
            if not sc.get("crash") and not sc["land"] and lg > g2.get(key, (0, 0))[0]: g2[key] = (round(lg, 1), seed)
            fh.write(json.dumps({"seed": seed, "fl": fl, "kind": sc["kind"], "hits": n.hits[:12], "gap": round(gm, 1), "ended": n.ended}) + "\n")
    print("nights", k); 
    for x, v in sorted(c.items()): print(x, v, ex.get(x, [])[:8])
    print("longest gap", g); print("longest gap begun in the outage, no crash, prompt cancels", sorted(g2.items()))
