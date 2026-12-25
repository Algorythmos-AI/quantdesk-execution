import sys
W=sys.argv[2]; sys.argv[2]="none"
exec(open(sys.argv[0].replace("kv.py","kp.py")).read())
from quantdesk_execution.risk.standing import LATE
def setup(lax,whys=("kill",),qty=1,read=1.0,land=20.0,late=False):
    mp=MonkeyPatch(); r,t=_held(Path(tempfile.mkdtemp(dir=TMP)),whys[-1],lax=lax,qty=qty)
    if late: r.gw.oms.note(t,LATE)
    for w in whys: beat=_start(r,w,mp)
    slow_broker(r,read=read,cancel=land); return mp,r,t,beat
def unprice(r,o,secs,poslag,snap,real):
    p=o.avg; o.avg=None; at=r.clock()+dt.timedelta(seconds=secs); g=r.clock()+dt.timedelta(seconds=poslag)
    r.b.positions=lambda: snap if r.clock()<g else real()
    r.clock.on_sleep.append(lambda: setattr(o,"avg",p) if r.clock()>=at and o.avg is None else None)
def snapof(real): return [dataclasses.replace(x,qty_available=x.qty) for x in real()]
if W=="trigger":  # price is under the stop: a second stop fills as soon as it rests
    for lax in (True,False):
        for fa in (6,10,13,15):
            mp,r,t,beat=setup(lax); real=r.b.positions; asked=None; st=None; done=False; t0=r.clock(); rest=[]
            def fire():
                if not done: return
                for x in list(r.b.working(OCC)):
                    if x.type=="stop" and x.id!=st and x.status=="new": rest.append(round((r.clock()-t0).total_seconds(),1)); r.b.fill(x.id,"1.45")
            r.clock.on_sleep.append(fire)
            while (r.clock()-t0).total_seconds()<90:
                run(r,1,every=2,beat=beat)
                if asked is None and t.exit_hold_stop: asked=r.clock(); st=t.stop_broker_id
                if asked and not done and (r.clock()-asked).total_seconds()>=fa and r.b.orders[st].status=="new":
                    sn=snapof(real); r.b.fill(st,"1.50"); done=True; unprice(r,r.b.orders[st],30,20,sn,real)
            print("trigger lax",lax,"fill@",fa,"account",r.b.held_qty(OCC),"limit sells",len(sells(r,OCC)),"second stop filled at",rest,flush=True); mp.undo()
if W=="sell":  # the SELL fills without a price, positions late
    for lax in (True,False):
        for qty in (1,2):
            mp,r,t,beat=setup(lax,qty=qty,land=12.0); real=r.b.positions; hit=[0]; neg=[0]; t0=r.clock()
            def fire():
                neg[0]=min(neg[0],r.b.held_qty(OCC)-sum(x.qty-x.filled for x in r.b.working(OCC)))
                if hit[0]: return
                for x in r.b.working(OCC):
                    if x.type=="limit": hit[0]=1; sn=snapof(real); r.b.fill(x.id,str(x.limit),1); unprice(r,x,40,20,sn,real)
            r.clock.on_sleep.append(fire); run(r,120,every=2,beat=beat)
            print("sell unpriced lax",lax,"qty",qty,"account",r.b.held_qty(OCC),"book",t.held,"sells",[(x.status,x.qty,x.filled) for x in sells(r,OCC)],"stops",sum(x.type=="stop" for x in r.b.orders.values()),"worst uncovered",neg[0],flush=True); mp.undo()
if W=="two":
    for whys,late in ((("silent","kill"),False),(("silent","session"),False),(("kill",),True)):
        for rd,l in ((1.0,12.0),(1.0,20.0),(3.0,8.0),(5.0,12.0)):
            mp,r,t,beat=setup(False,whys,read=rd,land=l,late=late); r.fill_sells_when_sleeping(OCC); b=Uncovered(r,OCC); lots=Lots(r); t0=r.clock(); flat=None
            while (r.clock()-t0).total_seconds()<300 and flat is None:
                run(r,1,every=2,beat=beat)
                if r.b.held_qty(OCC)<=0: flat=round((r.clock()-t0).total_seconds())
            print("+".join(whys),"late" if late else "",rd,l,"flat",flat,"stops",sum(x.type=="stop" for x in r.b.orders.values()),"sells",len(sells(r,OCC)),"over",lots.oversold,"bare",round(b.longest),round(b.total),flush=True); mp.undo()
