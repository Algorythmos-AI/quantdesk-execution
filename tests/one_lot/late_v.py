"""Late first order, replacement already out. One lot, nothing foreign. Everything over the real adapter."""
import sys,tempfile,datetime as dt; from pathlib import Path
from probe_s4_net import NetRig,occ; import quantdesk_execution as q
from quantdesk_core.clock import ET

C=occ("ABC"); lax=sys.argv[1]=="lax"; what=sys.argv[2]
def run(D,fill,cancel_lost,ids):
    r=NetRig(Path(tempfile.mkdtemp(prefix="one-")),now=dt.datetime(2026,12,1,10,30,tzinfo=ET)); r.lax=lax; r.place_delay=D; r.armed_up()
    used=[0]; late=[None]; low=[0]; two=[0.0]; bare=[0.0]; last=[None]; arrived=[None]; filled=[]
    t=r.enter("ABC",1,fill=False,ttl=60)
    if what!="stop":
        r.b.fill(t.entry_cid,"2.00"); r.gw.poll()
        for _ in range(3): r.remember(); r.one_poll()
    def fault(k,key):
        if k=="place" and not used[0]: used[0]=1; late[0]=key; return "late_arrival"
        if k in("id","cid") and ids and used[0]: return 504
        if k=="cancel" and cancel_lost and r.b.orders.get(key) is not None and r.b.orders[key].cid==late[0]: return "before"
    r.fault=fault
    t0=r.clock(); last[0]=t0; at=lambda:(r.clock()-t0).total_seconds()
    def mk():
        # fill: "repl" the replacement fills at once, before the late one; "both" everything fills once both are out; "late" the late one first; "hold" nothing until 20 s after both
        w=[o for o in r.b.working(C) if o.status!="held"]
        h=r.b.held_qty(C); d=(r.clock()-last[0]).total_seconds(); last[0]=r.clock()
        L=[o for o in w if o.cid==late[0]]; R=[o for o in w if o.cid!=late[0]]
        if L and arrived[0] is None: arrived[0]=round(at(),1)
        if len(w)>1: two[0]+=d
        if h>0 and not w: bare[0]+=d
        go=[]
        if fill=="repl": go=[o for o in R if at()>=(D-3 if what=="stop" else 0) or o.type=="limit"]+L if (R or L) else []
        elif fill=="both" and L and R: go=R+L
        elif fill=="late" and L: go=L+R
        elif fill=="both" and filled: go=w
        if what!="stop" and fill=="repl": go=[o for o in R if o.type=="limit"]+L
        for o in go:
            if lax or r.b.held_qty(C)>0:
                r.b.fill(o.id,str(o.limit or "1.50")); filled.append((round(at(),1),"late" if o.cid==late[0] else "repl",o.type))
        low[0]=min(low[0],r.b.held_qty(C))
    r.on_time.append(mk)
    if what=="stop": r.b.fill(t.entry_cid,"2.00"); r.gw.poll()
    if what=="kill3": r.kill(3)
    n=0
    while at()<D+60:
        if what=="exit" and n%5==0 and r.b.held_qty(C)>0: r.submit(r.ex("ABC",1,"exit",n))
        n+=1; r.remember(); r.one_poll()
    return low[0],round(two[0],1),arrived[0],filled,len(r.oversell_tries),r.b.held_qty(C),len(r.b.working(C)),round(bare[0],1),round(at())
Ds=(22,30,45,90,200) if what=="stop" else (121,125,140,200,400)
if len(sys.argv)>3: Ds=tuple(int(x) for x in sys.argv[3].split(","))
for D in Ds:
    for fill in("hold","repl","both","late"):
        for cl in((False,True) if lax else (False,)):
            for ids in(False,True):
                a=run(D,fill,cl,ids); print("LAX" if lax else "STRICT",what,f"late +{D}",f"fill={fill}","cancel-lost" if cl else "cancel-ok","ids-dead" if ids else "ids-ok","| SHORT" if a[0]<0 else "| ok",f"two sells out {a[1]} s, late one accepted at {a[2]}, fills {a[3]}, refused {a[4]}, end held {a[5]} working {a[6]}, bare {a[7]} of {a[8]}",flush=True)
