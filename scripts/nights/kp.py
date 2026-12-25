import sys,tempfile,itertools,datetime as dt,dataclasses,time
from pathlib import Path
from _pytest.monkeypatch import MonkeyPatch
from doubles.night import *
from unit.test_close_before_new_stop import _held,_start,_entry,OCC,OTHER,ENGINE,ENGINES
from quantdesk_execution.broker.base import TransportError
def scene(why="kill",read=1.0,land=12.0,lax=False,qty=1,fill=0,fill_at=6.0,poslag=0,pricelag=0,secs=150,down=None,restart=None,sellfill=True,every=2,lie=None,avail=False):
    mp=MonkeyPatch(); tmp=Path(tempfile.mkdtemp(dir=TMP))
    r,t=_held(tmp,why,lax=lax,qty=qty); beat=_start(r,why,mp)
    real_pos=r.b.positions
    old={"until":None,"snap":None}
    def positions():
        x=real_pos()
        if old["until"] is not None and r.clock()<old["until"]: return old["snap"]
        return x
    r.b.positions=positions
    slow_broker(r,read=read,cancel=land)
    if sellfill: r.fill_sells_when_sleeping(OCC)
    lots,bare=Lots(r),Uncovered(r,OCC); t0=r.clock(); asked=None; sold_at=None; neg=[False]; r.clock.on_sleep.append(lambda: neg.__setitem__(0,neg[0] or sum(x.qty-x.filled for x in r.b.working(OCC))>max(r.b.held_qty(OCC),0) or r.b.held_qty(OCC)<0)); done=False; rs=False
    while (r.clock()-t0).total_seconds()<secs:
        now=(r.clock()-t0).total_seconds()
        if down: r.lease_store.down = down[0]<=now<down[1]
        if restart is not None and not rs and now>=restart: r.restart(); rs=True
        run(r,1,every=every,beat=beat)
        T=next(iter(r.gw.oms.trades.values()))
        if asked is None and T.exit_hold_stop: asked=r.clock(); stop=T.stop_broker_id
        if fill and asked and not done and (r.clock()-asked).total_seconds()>=fill_at:
            done=True; o=r.b.orders[stop]
            if o.status in ("new","accepted","partially_filled"):
                old["snap"]=[dataclasses.replace(x,qty_available=x.qty) if avail else x for x in real_pos()]; old["until"]=r.clock()+dt.timedelta(seconds=poslag)
                r.b.fill(stop,"1.50",fill)
                if pricelag:
                    p=o.avg; o.avg=None; at=r.clock()+dt.timedelta(seconds=pricelag)
                    r.clock.on_sleep.append(lambda o=o,p=p,at=at: setattr(o,"avg",p) if r.clock()>=at and o.avg is None else None)
        if sold_at is None and r.b.held_qty(OCC)<=0: sold_at=(r.clock()-t0).total_seconds()
    mp.undo()
    T=next(iter(r.gw.oms.trades.values()))
    return dict(flat=sold_at,held=r.b.held_qty(OCC),book=T.held,sells=sum(x.qty for x in sells(r,OCC)),stops=sum(x.type=="stop" for x in r.b.orders.values()),over=lots.oversold or neg[0],bare=round(bare.longest,1),tot=round(bare.total,1),pages=sorted({p for p in r.pages if not p.startswith("LATCH") and "_T" not in p}))
TMP=tempfile.mkdtemp(dir=sys.argv[1]); which=sys.argv[2]
def show(name,**k):
    try: o=scene(**k)
    except Exception as e: o=repr(e)[:200]
    print(name,k,o,flush=True)
if which=="a":
    for lax in (True,False):
        for poslag in (0,30):
            for pl in (0,30):
                show("fill",lax=lax,read=1.0,land=12.0,qty=1,fill=1,poslag=poslag,pricelag=pl,secs=80)
        show("part",lax=lax,read=1.0,land=12.0,qty=2,fill=1,poslag=30,pricelag=0,secs=90)
        show("part",lax=lax,read=1.0,land=12.0,qty=2,fill=1,poslag=30,pricelag=30,secs=90)
if which=="b":
    for d in ((10,30),(14,20),(4,60),(4,100),(10,70)):
        for (rd,l) in ((1.0,12.0),(1.0,20.0)): show("store",read=rd,land=l,down=d,secs=280)
if which=="c":
    for x in (4,10,14,18,22,26): show("restart",read=1.0,land=12.0,restart=x,secs=120,lax=True)
    for sf in (False,): show("nofill",read=1.0,land=12.0,sellfill=sf,secs=200,lax=True)

if which=="d":
    for lax in (True,False):
        for pl in (0,30): show("avail",lax=lax,read=1.0,land=12.0,qty=1,fill=1,poslag=20,pricelag=pl,avail=True,secs=80)
        show("avail",lax=lax,read=1.0,land=12.0,qty=1,fill=1,fill_at=9,poslag=20,pricelag=30,avail=True,secs=80)
