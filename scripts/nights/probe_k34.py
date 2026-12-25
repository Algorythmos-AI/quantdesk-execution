"""probe_k34.py table <kind> <strict|lax> <n> [entry] [call,call..]   kind: kill session expiry silent loss losskill
   probe_k34.py late [call,call..]        a first stop asked for late
   probe_k34.py ninety <exit|flatten|database>      the same lines as logs/k32-8ca87fb.log
Every case prints one line; the last line is the sum."""
import sys
A = sys.argv[1:]; sys.argv = ["x", "full", "0", "0", "1"]
from probe_db3_gen import *
import copy, datetime as dt, tempfile
from decimal import Decimal
from pathlib import Path
import probe_db3_lib as L
LANDS = (.3, 3, 8, 12, 20, 40)

def nums(a, default): return tuple(float(c) for c in a.split(",")) if a else default
def sends(x): return [round(a[0]) for a in x.log if a[1] == "send" and "place_sell" in str(a[2])]
def summed(x): return round(sum(b[1] - b[0] for v in x.neither.values() for b in v))

def table(kind, book, n, entry, calls):
    flat = total = worst = 0; most = 0; hits = set()
    for call in calls:
        for land in LANDS:
            sc = {"trades": [1] * n, "store": [[900, "freeze"], [901, "up"]], "call": [[0, call]], "land": [[0, land]],
                  "sells": [{"at": [[1, None]]}], "acts": [], "end": 600, "tmo": 10.0}
            if kind == "kill": sc["acts"] = [[40, "kill", 3]]
            if kind == "losskill": sc["acts"] = [[100, "kill", 3]]
            if kind == "session": sc["now"] = [15, 49]
            if kind == "expiry": sc["now"] = [14, 44]
            if entry: sc["acts"] = [[30, "entry", n, 1, 600]] + sc["acts"]
            x = L.Night(sc); assert x.b.holds_lots_back is True
            if book == "lax": x.b.holds_lots_back = False
            if kind == "expiry": x.r.gw._is_expiry = lambda c: True
            if kind == "silent": x.r.gw.standing._silent = lambda e: x.t >= 40
            if kind.startswith("loss"):
                real = x.b.account
                def account(*a, _x=x, _real=real, **k):
                    if _x.t >= 40: _x.b.equity = _x.b.last_equity - Decimal(6000)
                    return _real(*a, **k)
                x.b.account = account
            x.run(); T = list(x.r.oms.trades.values()); f = sends(x); shut = all(t.held <= 0 for t in T)
            h = {q[0] for q in x.hits}; total += 1; flat += shut; worst = max(worst, x.nmax()); most = max(most, len(f)); hits |= h
            extra = f" latches {sorted(x.r.gw.latches.active(x.r.gw.ny_date()))} stops at end {[x.stops(i) for i in range(n)]}" if kind.startswith("loss") else ""
            print(f"{kind} {book} n={n}{' +entry' if entry else ''} call {call:g} land {land}: {'flat' if shut else 'OPEN'} sells at {f[:4]} longest bare {x.nmax():.0f} summed {summed(x)} hits {sorted(h)}{extra}", flush=True)
            x.close()
    print(f"SUM {kind} {book} n={n}{' +entry' if entry else ''}: flat {flat}/{total}, longest bare {worst:.0f}, most sells in a case {most}, hits {sorted(hits)}", flush=True)

def late(calls):
    from doubles.night import Lots, PatientRig, run, sells, slow_broker
    from doubles.rig import ET
    occ = "ABC261231C00020000"; sold = total = over = 0
    for call in calls:
        for land in (3.0, 8.0, 12.0, 16.0, 20.0, 40.0):
            r = PatientRig(Path(tempfile.mkdtemp()), now=dt.datetime(2026, 12, 22, 10, 30, tzinfo=ET)); r.arm(); r.quotes.set(occ, "1.95", "2.05")
            d = r.intent(engine="options_clone", option=True, occ=occ, qty=1, limit=2.0, stop=1.5, max_loss=300, ttl=120)
            r.submit(d); t = r.trade(d); r.b.fill(t.entry_cid, "2.00"); r.clock.sleep(65)
            slow_broker(r, read=call, cancel=land); r.fill_sells_when_sleeping(occ); lots = Lots(r); t0 = r.clock(); run(r, 400, every=2)
            s = [round((q.submitted_at - t0).total_seconds()) for q in sells(r, occ)]; total += 1; sold += t.held == 0; over += bool(lots.oversold)
            print(f"late call {call:g} land {land}: held {t.held} sells at {s} bare in all {lots.bare.get(occ, 0):.0f}", flush=True)
    print(f"SUM late: sold {sold}/{total}, oversold {over}", flush=True)

def ninety(name):
    k = {"exit": dict(acts=[[40, "exit", 0, 1, 30]], store=[[900, "freeze"], [901, "up"]]),
         "flatten": dict(acts=[[40, "flatten", 0, 1, 30]], store=[[900, "freeze"], [901, "up"]]),
         "database": dict(acts=[], store=[[5, "freeze"], [500, "up"]])}[name]
    for call in (1, 2, 3, 5, 9):
        for land in LANDS:
            sc = {"trades": [1], "call": [[0, call]], "land": [[0, land]], "sells": [{"at": [[1, None]]}], "end": 600, "tmo": 10.0, **copy.deepcopy(k)}
            x = L.Night(sc); x.run(); T = list(x.r.oms.trades.values()); f = sends(x)
            print(f"{name} call {call} land {land}: closed {sum(t.held <= 0 for t in T)}/1 sells at {f[:4]} longest bare {x.nmax():.0f} summed {sum(b[1] - b[0] for v in x.neither.values() for b in v):.0f} stop at end {x.stops(0)} hits {sorted({h[0] for h in x.hits})} rings {sorted({p for p in x.r.pages if not p.endswith('_T1')})[:7]}", flush=True); x.close()

if A[0] == "table": table(A[1], A[2], int(A[3]), "entry" in A[4:], nums(next((a for a in A[4:] if a != "entry"), ""), (1, 2, 3, 5, 9)))
elif A[0] == "late": late(nums(A[1] if len(A) > 1 else "", (.5, 1.0, 2.0, 3.0, 5.0)))
else: ninety(A[1])
