"""oracle: the same scene with the price told at once, 30 s late and never. The orders that go out must be the same."""
import sys,tempfile,dataclasses,datetime as dt,logging
from pathlib import Path
from _pytest.monkeypatch import MonkeyPatch
from doubles.night import *
from unit.test_close_before_new_stop import _held,_start,_entry,OCC,OTHER,ENGINE
from quantdesk_execution.broker.stream import TradeUpdate
base=tempfile.mkdtemp(dir=sys.argv[1]); W=sys.argv[2].split(",")
def scene(how,qty,fillq,which,price,pos,lax=True,read=.5,land=2.0,restart=None,stream="",secs=100,after=0.6,below=False):
    mp=MonkeyPatch(); r,t=_held(Path(tempfile.mkdtemp(dir=base)),how if how in("session","expiry","silent") else "kill",lax=lax,qty=qty); tid=t.trade_id
    real=r.b.positions; st={"o":None,"until":None,"snap":None,"px":None,"at":None}; low=[qty]; first=r.b.orders[t.stop_broker_id]
    r.b.positions=lambda: list(st["snap"]) if st["until"] and r.clock()<st["until"] else real()
    asked=slow_broker(r,read=read,cancel=land); t0=r.clock(); el=lambda:(r.clock()-t0).total_seconds()
    bare=[0.0,None]
    def tick():
        if st["o"] is None:
            tgt=None
            if which=="stop" and ((how=="none") or (asked and (r.clock()-asked[0][0]).total_seconds()>=after)) and first.status=="new": tgt=first
            if which=="sell": tgt=next((x for x in r.b.working(OCC) if x.type=="limit"),None)
            if tgt is not None:
                st["snap"]=[dataclasses.replace(x,qty_available=x.qty) for x in real()]; st["until"]=r.clock()+dt.timedelta(seconds=pos)
                if stream: v0=r.b.view(tgt)
                r.b.fill(tgt.id,"1.45",fillq); st["o"]=tgt
                if price!=0: st["px"]=tgt.avg; st["at"]=r.clock()+dt.timedelta(seconds=price if price else 1e6); tgt.avg=None
                if stream:
                    r.gw.on_stream_state(True); r.gw.on_trade_update(TradeUpdate("fill" if tgt.filled==tgt.qty else "partial_fill",r.b.view(tgt),None,tgt.filled,0,"x",""))
        else:
            if st["px"] is not None and r.clock()>=st["at"]: st["o"].avg=st["px"]; st["px"]=None
            for x in r.b.working(OCC):
                if x is not st["o"] and x is not first and (x.type=="limit" or below): r.b.fill(x.id,"1.4")
        h=r.b.held_qty(OCC); low[0]=min(low[0],h)
        cov=sum(x.qty-x.filled for x in r.b.working(OCC))
        if cov<h: bare[1]=bare[1] or r.clock(); bare[0]=max(bare[0],(r.clock()-bare[1]).total_seconds())
        else: bare[1]=None
        if cov>max(h,0): low.append(-9)
    r.clock.on_sleep.append(tick); beat=ENGINES
    if how not in("none","exit","raise"): beat=_start(r,how,mp); t0=r.clock()
    done=None; rs=False
    if how=="raise": r.submit(r.intent("protect",engine=ENGINE,option=True,occ=OCC,qty=qty,limit=2.0,stop=1.7,reason="TRAIL"))
    if how=="exit": doc=r.intent("exit",engine=ENGINE,option=True,occ=OCC,qty=qty,limit=1.9,stop=None,reason="TARGET")
    codes=set()
    while el()<secs:
        if how=="exit": x=r.submit(doc); codes|={x.status,*x.codes}
        if restart and not rs and el()>=restart: r.restart(); rs=True
        run(r,1,every=2,beat=beat); t=r.gw.oms.trades[tid]
        if done is None and t.state=="closed": done=round(el())
    mp.undo()
    return dict(orders=[(x.type,x.qty,x.filled,x.status) for x in r.b.orders.values() if x.side=="sell"],acct=r.b.held_qty(OCC),book=t.held,state=t.state,closed=done,over=min(low)<0,bare=round(bare[0],1),unk=t.result_unknown if hasattr(t,"result_unknown") else None,codes=sorted(codes),pages=sorted({p for p in r.pages if "_T" not in p}))
def cmp(tag,**k):
    o=[scene(price=p,**k) for p in (0,30,None)]
    same=[x["orders"]==o[0]["orders"] and x["closed"]==o[0]["closed"] for x in o[1:]]
    print(tag,"same as priced",same,"over",[x["over"] for x in o],"acct",[x["acct"] for x in o],"book",[x["book"] for x in o],"closed",[x["closed"] for x in o],"bare",[x["bare"] for x in o],"unk",[x["unk"] for x in o],o[0]["orders"][1:],o[1]["codes"],flush=True)
    if not all(same) or o[0]["pages"]!=o[1]["pages"]: print("    DIFF",[x["orders"][1:] for x in o[1:]],[x["pages"] for x in o],flush=True)
for w in W:
    if w=="stop2":
        for how in ("kill","session","expiry","silent","exit"): cmp(f"STRICT 1 of 2 by the stop, {how}",lax=False,how=how,qty=2,fillq=1,which="stop",pos=20)
    if w=="sell":
        for q,f in ((1,1),(2,1),(2,2)):
            for lax in (True,False): cmp(f"sell {f} of {q} kill lax={lax}",how="kill",qty=q,fillq=f,which="sell",pos=20,lax=lax,below=True)
        cmp("sell 1 of 2 restart",how="kill",qty=2,fillq=1,which="sell",pos=30,restart=14)
        cmp("sell 1 of 1 restart",how="kill",qty=1,fillq=1,which="sell",pos=30,restart=8,below=True)
    if w=="other":
        cmp("stop 1 of 2, nobody closes",how="none",qty=2,fillq=1,which="stop",pos=20)
        cmp("stop 1 of 2, stream and list",how="none",qty=2,fillq=1,which="stop",pos=20,stream="y")
        cmp("stop 1 of 2, raise under way",how="raise",qty=2,fillq=1,which="stop",pos=20)
        cmp("stop 1 of 2, restart",how="none",qty=2,fillq=1,which="stop",pos=30,restart=6)
        cmp("stop 1 of 2, stream, kill, restart",how="kill",qty=2,fillq=1,which="stop",pos=30,stream="y",restart=6)

    if w=="ends":
        for how in ("session","expiry"): cmp(f"STRICT 1 of 2 by the stop, {how}",lax=False,how=how,qty=2,fillq=1,which="stop",pos=20)
    if w=="sell2":
        cmp("sell 2 of 2 kill",how="kill",qty=2,fillq=2,which="sell",pos=20,below=True)
        cmp("sell 1 of 2 restart",how="kill",qty=2,fillq=1,which="sell",pos=30,restart=14)
        cmp("sell 1 of 1 restart",how="kill",qty=1,fillq=1,which="sell",pos=30,restart=8,below=True)
