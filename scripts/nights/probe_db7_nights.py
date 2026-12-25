"""Random ordinary nights (the store always answers) behind the real call budget: prints one hash a seed of every
broker call that writes (place, cancel), with its time, and of every call; run on two commits and compare.
probe_db7_nights.py <from> <to> <mode: calm|tight|slow, or out: with an outage> <out>
ONE=1: one trade of one contract. CLEAN=1: no order refused, no stop ended from outside. RATE: how often an exit is asked.
VIEW=1: one of the three reads of the view fails for a while, from about the store's return on.
The closing reads (open orders and positions, asked when no routine call is left) are priority calls, as in the adapter;
`closing` counts them: asked, and read in full.
`bare` and `maxbare` are taken at the clock's sleeps only and give the whole time since the sleep before to what is seen
then: with slow calls they are far off. `xbare`, `xmax` and `xlong` are exact, taken at every call: all the time in which a
trade had neither a stop nor a sell, its longest stretch, and the time in stretches of 15 s or more."""
import os, sys, tempfile, datetime as dt, random, json, hashlib
from decimal import Decimal
from pathlib import Path
from doubles.rig import Rig
from quantdesk_execution.broker.alpaca import place_pool
from quantdesk_execution.broker.base import RateLimited, TransportError, BrokerRejected
from quantdesk_execution.broker import budget as budget_module
from quantdesk_execution.broker.budget import BudgetExhausted, RateBudget
from quantdesk_execution.types import AssetClass
import quantdesk_execution
print(quantdesk_execution.__file__, file=sys.stderr)
NAMES=("ABC","DEF","GHI","JKL"); OCCS=tuple(f"{n}261204C000{i}000" for i,n in enumerate(NAMES,20)); SH="XYZ"
CALLS=("account","open_orders","positions","position","clock","get","get_by_client_id","orders_since","place","cancel")
def night(seed, mode):
    g=random.Random(f"{seed}{mode}"); r=Rig(Path(tempfile.mkdtemp())); t0=r.clock(); log=[]; ages=[0.0]
    r.arm(per_trade_max_loss_usd=1000,per_day_max_loss_usd=9000,per_week_max_loss_usd=9000)
    age=lambda: round((r.clock()-t0).total_seconds(),3)
    call=[0.0]; bud=RateBudget(monotonic=lambda: r.clock().timestamp()); on=[False]
    last=[r.clock()]; ra=r.lease_store.acquire
    def acq(*a,**k):
        if r.lease_store.down: r.clock.t+=dt.timedelta(seconds=acq.fs)
        else: last[0]=r.clock()
        return ra(*a,**k)
    acq.fs=0
    r.lease_store.acquire=acq; start=night.start=[r.clock()]
    fills=g.choice([0.0,0.3,0.9]); refuse=g.choice([0.0,0.0,0.15]); refuse=0 if os.environ.get('CLEAN') else refuse
    marks=[lambda: None]; view=[None,1e9,0.0]; prio=[False]; night.closing=[0,0]
    def meter(name):
        real=getattr(r.b,name)
        def f(*a,**k):
            what,sym=name,""
            if name=="place": pool,what,sym=place_pool(a[0]),f"place {a[0].type} {a[0].side} {a[0].qty} {a[0].limit_price} {a[0].stop_price}",a[0].symbol
            elif name in("cancel","get"):
                rec=r.b.orders.get(a[0]); sym=rec.symbol if rec is not None else ""; what=f"{name} {rec.type if rec is not None else ''}"
                pool=("priority" if k.get("priority") else "lookup") if name=="get" else ("cancel" if k.get("protective",True) else "entry_cancel")
            elif name=="get_by_client_id": pool="priority" if k.get("priority") else "lookup"
            else: pool="protect" if name=="position" else "priority" if prio[0] or k.get("priority") else "routine"
            if on[0] and view[0]==name and view[1]<=(r.clock()-start[0]).total_seconds()<view[1]+view[2]:
                r.clock.t+=dt.timedelta(seconds=1); marks[0](); log.append((age(),'FAILS '+name,'')); raise TransportError('down')
            if on[0]:
                ages[0]=max(ages[0],(r.clock()-last[0]).total_seconds())
                try: bud.take(pool)
                except BudgetExhausted as e:
                    log.append((age(),"REFUSED "+what,sym))
                    if name in("place","cancel"): raise RateLimited("local budget") from e
                    raise TransportError("RATE_BUDGET") from e
            r.clock.t+=dt.timedelta(seconds=call[0]*(1 if g.random()<.9 else 2) if on[0] else 0); marks[0](); log.append((age(),what,sym))
            if on[0] and name=="place" and refuse and g.random()<refuse: raise BrokerRejected(422,"refused")
            out=real(*a,**k)
            if on[0] and name=="place" and a[0].type=="limit" and a[0].side=="sell" and g.random()<fills:
                try: r.b.fill(a[0].client_order_id,str(a[0].limit_price))
                except Exception as e: log.append((age(),"nofill",type(e).__name__))
            marks[0](); return out
        setattr(r.b,name,f)
    r.b.position=lambda sym: next((p for p in type(r.b).positions(r.b) if p.symbol==sym),None)
    for n in CALLS: meter(n)
    def closing():
        if on[0]:
            night.closing[0]+=1; both=getattr(budget_module,"CLOSING_CALLS",None)
            if both is not None and not bud.room(both+budget_module.SEND_RESERVE):  # both or neither, as the adapter
                night.side.append((age(),"CLOSING READS not sent, no room")); raise TransportError("RATE_BUDGET")
        prio[0]=True
        try: got=r.b.open_orders(),r.b.positions()
        except Exception as e: night.side.append((age(),"CLOSING READS failed",str(e))); raise
        finally: prio[0]=False
        if on[0]: night.closing[1]+=1; night.side.append((age(),"CLOSING READS done"))
        return got
    night.side=[]; r.b.closing_reads=closing
    r.b.budget=bud
    met={"gu":0.0,"bare":0.0,"maxbare":0.0,"sellonly":0.0,"both":0}; prev=[None]; run={}
    def look():
        n=r.clock().timestamp(); d=0 if prev[0] is None else n-prev[0]; prev[0]=n
        if not on[0]: return
        for o in OCCS:
            h=r.b.held_qty(o); w=r.b.working(o); st=sum(x.qty-x.filled for x in w if x.type=="stop"); se=sum(x.qty-x.filled for x in w if x.type!="stop" and getattr(x,"side","sell")=="sell")
            if h>0 and st==0 and se==0:
                if not run.get(o): log.append((age(),'BARE','from here',o))
                if any(t.symbol==o and t.protect_given_up for t in r.gw.oms.active()): met["gu"]+=d
                met["bare"]+=d; run[o]=run.get(o,0)+d; met["maxbare"]=max(met["maxbare"],run[o])
            else:
                if run.get(o): log.append((age(),'COVERED','after',round(run[o],1)))
                run[o]=0
            if h>0 and st==0 and se>0: met["sellonly"]+=d
            if st+se>h: met["both"]+=1
    exact={}; when=[None]; night.exact=[0.0,0.0,0.0]
    def end(o):
        d=exact.pop(o); night.exact[1]=max(night.exact[1],d)
        if d>=15: night.exact[2]+=d
        night.side.append((age(),"COVERED (exact)",f"after {d:.2f}",o))
    def mark():
        n=r.clock().timestamp(); d=0 if when[0] is None else n-when[0]; when[0]=n
        if not on[0]: return
        for o in exact: exact[o]+=d; night.exact[0]+=d
        for o in OCCS:
            bare=r.b.held_qty(o)>0 and not any(x.type=="stop" or getattr(x,"side","sell")=="sell" for x in r.b.working(o))
            if bare and o not in exact: exact[o]=0.0; night.side.append((age(),"BARE (exact)","from here",o))
            elif not bare and o in exact: end(o)
    marks[:]=[mark]
    r.clock.on_sleep.append(look); r.clock.on_sleep.append(mark); night.met=met; night.look=look
    for o in (*OCCS,): r.quotes.set(o,"1.95","2.05")
    r.quotes.set(SH,"19.99","20.01"); trades=[]
    n=g.choice([1,2,3,4]); one=os.environ.get('ONE'); n=1 if one else n
    for i in range(n):
        d=r.intent(engine="options_clone",symbol=NAMES[i],occ=OCCS[i],option=True,qty=1 if one else g.choice([1,2,3]),limit=2.0,stop=1.5,max_loss=1000)
        if r.submit(d).status!="accepted": continue
        t=r.trade(d); r.b.fill(t.entry_cid,"2.00"); r.gw.poll(); trades.append((i,t))
    if g.random()<.4 and not one:
        (r.data/"deliveries.json").write_text(json.dumps({"dlv-20261203-0001":{"symbol":SH,"qty":100,"date":"2026-12-03"}}))
        r.b.pos[SH]=[100,Decimal(20),AssetClass.STOCK]; r.gw.poll(); r.gw.poll()
        if g.random()<.7: r.close_requests=[{"seq":41,"hash":"h","engine":"execution","symbol_ref":"dlv-20261203-0001","qty":g.choice([40,100]),"ts":"x"}]
    on[0]=True; call[0]={"calm":g.choice([.05,.2,.5]),"tight":g.choice([.05,.2]),"slow":g.choice([1.5,3.0,5.0]),"out":g.choice([.05,.2,.2,1.0,2.0])}[mode]
    down=g.uniform(3,40) if mode=="out" else 1e9; back=down+g.choice([g.uniform(5,130),g.uniform(44,75),1e9]); fs=g.choice([0,2.0])
    log.clear(); begin=r.clock(); killed=False; night.side=[]
    start[0]=begin; night.info=dict(began=age(),down=round(down,1),back=round(back,1),fails=fs,call=call[0],fills=fills,refuse=refuse,trades=[(x.symbol,x.held) for _,x in trades]); night.t0=t0
    if os.environ.get('VIEW'):
        v=random.Random(f'view{seed}'); view[:]=[v.choice(['account','open_orders','positions']),(back if back<1e8 else down+60)+v.uniform(-25,25),v.choice([10,30,60,120])]
    while (r.clock()-begin).total_seconds()<g.choice([200]):
        r.beat(); [r.quotes.set(o,"1.95","2.05") for o in OCCS]; r.quotes.set(SH,"19.99","20.01")
        el=(r.clock()-begin).total_seconds(); acq.fs=fs; r.lease_store.down=down<=el<back
        x=g.random()
        if x<float(os.environ.get('RATE','.12')) and trades:
            i,t=g.choice(trades)
            if t.held:
                d=r.intent(g.choice(["exit","flatten","exit"]),engine="options_clone",symbol=NAMES[i],occ=OCCS[i],option=True,qty=g.randint(1,t.held),limit=1.9,stop=None,reason="TARGET")
                a=r.submit(d); log.append((age(),"ans",a.status,tuple(a.codes),json.dumps(a.detail,default=str,sort_keys=True)))
        elif x<.16 and trades:
            i,t=g.choice(trades)
            if t.held:
                d=r.intent("protect",engine="options_clone",symbol=NAMES[i],occ=OCCS[i],option=True,qty=t.held,limit=None,stop=1.6); a=r.submit(d); log.append((age(),"ans",a.status,tuple(a.codes)))
        elif x<.18 and not one: d=r.intent("entry",engine="options_clone",symbol="JKL",occ=OCCS[3],option=True,qty=1,limit=2.0,stop=1.5,max_loss=900); a=r.submit(d); log.append((age(),"ans",a.status,tuple(a.codes)))
        elif x<.19 and not killed: r.kill(3,"options_clone"); killed=True
        elif x<.21 and trades and not os.environ.get('CLEAN'):
            i,t=g.choice(trades); ws=[w for w in r.b.working(OCCS[i]) if w.type=="stop"]; night.side.append((age(),'OUTSIDE ends',len(ws),'stop(s)')) if ws else None; [r.b._cancel_now(w) for w in ws]; mark()
        if mode in("tight","out") and g.random()<.12:
            now=bud._t(); leave=g.randint(0,16); night.side.append((age(),'OUTSIDE uses up the minute, leaves',leave))
            for w in (bud._w["routine"],bud._w["protect"]):
                keep=min(leave,max(w.limit-w.held,0)); w.calls,leave=[now-g.choice([0,30,50])]*max(w.limit-w.held-keep,0),leave-keep
        def state(w):
            n=bud._t(); L=r.gw.lease; a=getattr(L,'unrenewed_s',lambda: None)(); night.side.append((age(),w,'free',{k:bud._w[k].free(n) for k in ('routine','protect')},'held',sum(bud.held(t.trade_id) for _,t in trades),'unrenewed',None if a is None else round(a,1),'token',L.token is not None,*(('may close',r.gw._may_close()) if hasattr(r.gw,'_may_close') else ('view usable',r.gw._snapshot_usable())),'followed',len(getattr(getattr(r.gw,'database_lost',None),'_after',{})),'given up',[t.protect_given_up for _,t in trades]))
        state('poll:'); r.gw.poll(); state('done:'); mark(); r.clock.t+=dt.timedelta(seconds=2); look(); mark()
    for o in list(exact): end(o)
    for _,t in trades: log.append(("notes",t.state,t.held,tuple(tuple(z) for z in t.notes)))
    log.append(("pages",tuple(r.pages)))
    w=[(x[1],x[2]) for x in log if isinstance(x[0],float) and str(x[1]).startswith(("place","cancel"))]
    return w,log,ages[0]
def main():
    a,b,mode,out=int(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4]
    h=lambda x: hashlib.sha1(repr(x).encode()).hexdigest()[:10]
    with open(out,"w") as f:
        for s in range(a,b):
            try: w,log,m=night(s,mode); f.write(f"{s} orders {h(w)} n {len(w)} all {h(log)} n {len(log)} refused {sum(1 for x in log if str(x[1]).startswith('REFUSED'))} maxage {m:.1f} bare {night.met['bare']:.1f} maxbare {night.met['maxbare']:.1f} sellonly {night.met['sellonly']:.1f} over {night.met['both']} givenup {night.met['gu']:.1f} closing {night.closing[0]} {night.closing[1]} xbare {night.exact[0]:.1f} xmax {night.exact[1]:.1f} xlong {night.exact[2]:.1f}\n"); f.flush()
            except Exception as e: f.write(f"{s} ERR {type(e).__name__} {str(e)[:100]}\n"); f.flush(); 
            if len(sys.argv)>5: Path(out+f".{s}").write_text("\n".join(map(repr,log)))
if __name__=='__main__': main()
