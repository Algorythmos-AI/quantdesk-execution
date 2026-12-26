"""One contract, service polls every 2 s, every lookup by id and the order history dead. The open-orders list and the positions answer.
scene A `hidden`: an exit at 0 s cancels the first stop; the cancel does not land, the open list leaves that stop out and the positions call its lot free; it ends unseen at `ends`; exits every 10 s (new id).
scene B `shown` (`idonly`: only the read by the broker id is dead, `idsonly`: both reads by id, `listonly`: only the history): no exit, no cancel lost; the first stop rests, the open list shows it. Then kill 3 or 15:50 at `when`. Lookups answer again `back` s after that (0: never)."""
import sys,re,pathlib,tempfile,collections,datetime as dt
sys.path[:0]=['src','tests','.']
from quantdesk_core.clock import ET
from unit.test_refused_second_stop import *
from unit.test_refused_second_stop import _refuses,_hidden
from unit.test_two_stops import Watched
KINDS={"shown":("id","cid","list"),"idsonly":("id","cid"),"idonly":("id",),"listonly":("list",)}
try: from quantdesk_execution.quiet import RINGS
except ImportError: RINGS=None  # a head without the quiet hours
def go(scene,lax,what,when,ends,back,span):
    r,t=opened(pathlib.Path(tempfile.mkdtemp())); polls(r,4,every=2.0)
    if what=="end": r.clock.t=dt.datetime(2026,12,1,15,50,tzinfo=ET)-dt.timedelta(seconds=when); r.quotes.q[OCC]["ts"]=None; polls(r,2,every=2.0); r.clock.t-=dt.timedelta(seconds=2)
    if lax: Watched(r,True); refused=[]
    else: refused=_refuses(r,UNCOVERED)
    own=t.stop_broker_id; start=r.clock(); at=lambda:round((r.clock()-start).total_seconds(),1)
    on=[]; net=None; plain=r.b.cancel; cancels=[]
    if scene=="hidden":
        def cancel(oid,**kw):
            cancels.append((at(),oid))
            if oid==own and not on: on.append(_hidden(r,own))
            elif oid!=own: plain(oid,**kw)
    else:
        net=RealReads(r); live=[True]; net.dead=lambda kind,key: live[0] and kind in KINDS[scene]; on.append(lambda: live.__setitem__(0,False)); plain=r.b.cancel
        def cancel(oid,**kw): cancels.append((at(),oid)); plain(oid,**kw)
    r.b.cancel=cancel; r.pages.clear(); r.fill_sells_when_sleeping(OCC)
    seen={}; nxt=0; done=fired=answered=False; sold=None; left=None; err=""; bare=0.0
    while at()<span:
        a=at()
        if scene=="hidden" and not done and a>=ends: done=True; r.b._cancel_now(r.b.orders[own])
        if what=="kill3" and not fired and a>=when: fired=True; r.kill(3)
        if back and not answered and a>=when+back and on: answered=True; on[0]()
        if scene=="hidden" and t.active and a>=nxt: r.submit(exit_intent(r)); nxt=a+10
        try: polls(r,2,every=2.0)
        except AssertionError: err="MORE SOLD THAN BOUGHT"; break
        for p in r.pages: seen.setdefault(p,at())
        w=r.b.working(OCC)
        if r.b.held_qty(OCC)>0 and not w: bare+=2
        if r.b.held_qty(OCC)<=0 and sold is None: sold=at(); left=[(x.id,x.type) for x in w if x.side=="sell"]
        if sold is not None and at()>=sold+40: break
    sells=[(x.id,x.type,x.status,x.filled,round((x.submitted_at-start).total_seconds())) for x in r.b.orders.values() if x.side=="sell"]
    phone="no ringing list in this head" if RINGS is None else sorted((round(v-when),k) for k,v in seen.items() if k in RINGS) or "NOTHING"
    print(f"{scene} {'lax' if lax else 'strict'} {what} at {when}"+(f", first stop ends {ends}" if scene=="hidden" else "")+f", lookups back {'never' if not back else f'{back} s after'}: "+(f"SOLD {sold-when:.0f} s after {what}"+(f" = {sold-when-back:.0f} s after the lookups" if back else "") if sold else f"NOT SOLD in {span-when} s")+f" | held {r.b.held_qty(OCC)} bare {bare:.0f} {err} left working at the sale {left} still {[(x.id,x.type) for x in r.b.working(OCC)]}\n   sells {sells[:9]} refused {[x.type for x in refused][:9]} cancels {cancels[:6]}\n   pages {[(k,round(v-when)) for k,v in seen.items() if '_T' not in k]}\n   rings at night {phone}\n   notes {collections.Counter(n[1] for n in t.notes).most_common(6)}",flush=True)
for a in sys.argv[1:]:
    s,b,w,x,e,k,n=a.split(","); go(s,b=="lax",w,int(x),int(e),int(k),int(n))
