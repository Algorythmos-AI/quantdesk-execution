"""The real bot 28cddd1 and the real order service over the real adapter (its call budget), with the faults of night 90325.
realbot.py <kill at s|none> <strict|lax> [fall]"""
import collections, datetime as dt, sys, tempfile
from pathlib import Path
from probe_s4_net import NetRig, h
import quantdesk_execution, quantdesk_options_clone
from tests.night import joined
SEED, BUCKET, P = 90325, 90, 0.6
LOST = ["before", "after", "late_arrival"]; CODES = [403, 404, 422, 429, 500, 503]
KINDS = ("id", "cid", "open", "list", "positions", "position", "place", "cancel", "account")
KILL = None; LAX = False; MODE = sys.argv[1]; RESTART = sys.argv[2] == "restart"
FALL = None
from doubles import rig as rigmod
class R(NetRig):
    def build(self, job=False):
        super().build(job)
rigmod.Rig = R
n = joined.Night(Path(tempfile.mkdtemp(prefix="bot-")))
r = n.rig; r.lax = LAX
T = [None]; bought = {}
now = lambda: r.clock()
def at(): return -1e9 if T[0] is None else (now() - T[0]).total_seconds()
def fault(kind, key):
    if MODE == "clean": return None
    if T[0] is None:
        if kind != "place": return None
        T[0] = now() - dt.timedelta(seconds=8); r.slow = 5.0; r.place_delay = 200; r.cancel_latency = 8.0
        occ = next(iter([o for o in [key]]), None)
    if at() > 330 or kind not in KINDS: return None
    x = h("f", SEED, kind, int(at() // BUCKET))
    if x.random() >= P: return None
    return x.choice([*LOST, *CODES, "wrong", "twice", "stale", "short", "no_newest"])
r.fault = fault
place0 = r._place; sym = [None]; px = [None]
def place(body):
    return place0(body)
r._place = place
ans0 = r.answer
import json
def answer(q):
    if q.method == "POST" and sym[0] is None:
        b = json.loads(q.content)
        if b["side"] == "buy":
            sym[0] = b["symbol"]; px[0] = float(b["limit_price"])
            print("BUY ASKED", now().time(), {k: b.get(k) for k in ("symbol", "qty", "type", "limit_price", "position_intent")})
            p0 = px[0] - 0.04
            n.script.bid_paths[sym[0]] = lambda t: p0 if FALL is None or at() < FALL else p0 * 0.4
    return ans0(q)
r.answer = answer
r.build()
n.handler = n.x.http_api.handler(r.gw, n.x.keys, joined.VERSION, clock=n._epoch); n.wire.handler_cls = n.handler
bare = {"on": None, "eps": []}; pages = {}; seen = [0]; killed = [False]; found = [None]; held0 = [None]; low = [0]; sold = [None]
def look():
    if T[0] is None: seen[0] = len(r.pages); return
    if KILL is not None and not killed[0] and at() >= KILL: killed[0] = True; r.kill(3)
    held = int(r.b.pos.get(sym[0], [0])[0]) if sym[0] else 0
    out = sum(o.qty - o.filled for o in r.b.working(sym[0]) if o.status != "held") if sym[0] else 0
    low[0] = min(low[0], held)
    if held > 0 and held0[0] is None: held0[0] = round(at())
    if held0[0] is not None and held <= 0 and sold[0] is None: sold[0] = round(at())
    if held > out and bare["on"] is None: bare["on"] = at()
    if held <= out and bare["on"] is not None: bare["eps"].append((round(bare["on"]), round(at() - bare["on"]))); bare["on"] = None
    for p in r.pages[seen[0]:]: pages.setdefault(p.split("_T")[0], round(at()))
    seen[0] = len(r.pages)
    if found[0] is None and any(t.state not in ("entering", "absent", "aborted") and t.held for t in r.oms.trades.values()): found[0] = round(at())
r.on_time.append(look)

SIM_END = sys.argv[3] if len(sys.argv) > 3 else "16:06"
def bot_pages(a=0): return n.pages.texts[a:]
def plans(): return [dict(id=p.trade_id,state=p.state,active=p.active,fill=p.fill,reason=p.exit_reason,recorded=p.recorded,notes=p.notes[-3:]) for p in n.r.plans]
def service():
    p=n.r.plans[0]; v=n.rig.gw.intent_view(p.entry_id,"options_clone")
    return None if v is None else ({k:v.get(k) for k in("state","status","codes","filled_qty","held")},[{k:x.get(k) for k in("kind","state","broker_status","filled_qty","avg_price")} for x in v.get("legs",[])])
def rows(since): return [{k:x[k] for k in x if k not in("prev_sha256","hash","idem","level_diffs","expiries","policy")} for x in n.bot_rows() if str(x.get("ts",""))>=since and x.get("event") in("verify_flat","session_end","armed","trade_closed","entry_unfilled","skip","decision","signal","entry_sent","entry_refused","off","not_booked","manage_fault","loop_error")]
def short(x): return str(x)[:420]
out0=sys.stdout; import io
sys.stdout=io.StringIO(); n.run(until=SIM_END); sys.stdout=out0; look()
print("CODE",Path(quantdesk_execution.__file__).parents[2].name,Path(quantdesk_options_clone.__file__).parents[2].name,"MODE",MODE,"RESTART",RESTART)
print("== DAY 1",n.clock(),"broker holds",{k:v[0] for k,v in n.b.pos.items()},"sold at",sold[0]); print("plans",plans()); print("service answers for the entry",service()); print("off",n.r.off)
for x in bot_pages(): print("BOT PAGE",x)
for x in rows("2026-12-02T10:20"): print("ROW",short(x))
print("service pages",sorted(set(n.rig.pages))); print("armed",n.rig.gw.arming is not None,"latches",[str(x)[:120] for x in n.rig.gw.standing.latches.active()] if hasattr(n.rig.gw.standing,"latches") else "")
print("sells asked",[(str(o.submitted_at)[11:19],o.type,o.status) for o in n.b.orders.values() if o.side=="sell"])
d1,s1,o1,l1=len(bot_pages()),len(n.rig.pages),len(n.b.orders),len(n.api_log)
day=n.day+dt.timedelta(days=1); n.day=day; n.script.day=day
try: n.script.m.exp=day.strftime("%y%m%d")
except Exception as e: print("exp",e)
n.clock.t=n.at("09:00"); n.b.pos={k:v for k,v in n.b.pos.items() if int(v[0])}
if RESTART: n.rig.holder="execution.serve.2"; n.rig.restart()
n.handler=n.x.http_api.handler(n.rig.gw,n.x.keys,joined.VERSION,clock=n._epoch); n.wire.handler_cls=n.handler
n.r=None; n.bot_done=False; n.next_step=n.next_beat=None; n.errors=0
sys.stdout=io.StringIO()
try: n.run(until="10:40"); err=None
except Exception as e: err=repr(e)[:300]
sys.stdout=out0
print("== DAY 2",n.clock(),"error",err); print("plans",plans()); print("service answers for day 1 entry",service()); print("off",n.r.off,"all_off",dict(n.r.all_off()))
print("open-position block now:","open" if any(p.active for p in n.r.plans) else None,"| context unknown_outstanding",n.r.context().unknown_outstanding,"open_positions",n.r.context().open_positions,"max",n.r.lim.max_open_positions)
for x in bot_pages(d1): print("BOT PAGE",x)
for x in rows(day.isoformat()): print("ROW",short(x))
import collections as C
print("events day 2",dict(C.Counter(x.get("event") for x in n.bot_rows() if str(x.get("ts",""))>=day.isoformat())))
print("service pages day 2",sorted(set(n.rig.pages[s1:])),"armed",n.rig.gw.arming is not None,"refused",n.rig.gw.arm_refused)
print("orders day 2",[(o.side,o.type,o.symbol,o.status) for o in list(n.b.orders.values())[o1:]]); print("intents posted day 2",[(str(t)[11:19],p,c) for t,m,p,c in n.api_log[l1:] if m=="POST" and p=="/v1/intents"][:10]); print("polls",n.seen.poll_failures[:2],n.seen.loop_errors[:2])
