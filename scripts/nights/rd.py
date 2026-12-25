"""grid: the store is back while the cancel of the rule's sell is out. Truth at the broker is read at every opening"""
import sys,tempfile
from pathlib import Path
from doubles.rig import OCC
from unit.test_database_lost import Sim
from quantdesk_execution.risk.database_lost import DatabaseLost as D
import datetime as dt
from quantdesk_execution.broker.base import TransportError
HAS=hasattr(D,"_reopen"); N=dict(n=0,open=0,bad=0)
cur={}
if HAS:
    f=D._reopen
    def g(self,t):
        s=cur["s"]; was=t.state; n=len(s.log); f(self,t)
        if len(s.log)!=n: cur["bad"].append("SENT")
        if was=="exiting" and t.state=="open":
            cur["by"]+=1; b=s.r.b; st={i for _,i in s._landing}
            if s.working("limit"): cur["bad"].append("sell works")
            if any(x.id in st for x in s.working("stop")): cur["bad"].append("stop cancel out")
            if sum(x.qty-x.filled for x in s.working("stop"))<t.held: cur["bad"].append("stop short")
            if t.held!=b.held_qty(OCC): cur["bad"].append(f"book {t.held} account {b.held_qty(OCC)}")
    D._reopen=g
def go(tag,lots=1,back=47.0,fail=.05,part=False,px=0,restart=None,again=None,kill=None,lostans=False,land=.5):
    s=Sim(Path(tempfile.mkdtemp(dir=sys.argv[1])),lots=lots,call_s=.15); cur.clear(); cur.update(s=s,bad=[],by=0); s.land_s=land; s.poll(); s.poll(); s.log.clear(); s.store.fail_s,s.store.down=fail,True; b=s.r.b
    if lostans:
        w=b.place; k=[0]
        def place(*a,**q):
            o=w(*a,**q)
            if a[0].type=="limit" and not k[0]: k[0]=1; raise TransportError("lost")
            return o
        b.place=place
    if part or lostans: s.poll_until(lambda:bool(s.working("limit")))
    if part:
        o=s.working("limit")[0]; b.fill(o.id,"1.9",1)
        if px: a=o.avg; o.avg=None; at=s.r.clock.t+dt.timedelta(seconds=px+max(0,back-s.age))
    s.run(back); s.store.down=False; st=[s.t.state]
    for i in range(34):
        if restart==i: s.r.restart(); s.r.sender.confirm_polls=20; s.t=next(iter(s.r.gw.oms.trades.values()))
        if again==i: s.store.down=True
        if again is not None and i==again+4: s.store.down=False
        if kill==i: s.r.kill(3,"options_clone")
        if part and px and o.avg is None and s.r.clock.t>=at: o.avg=a
        s.poll(); st.append(s.t.state)
    ch=[(i,b) for i,(a,b) in enumerate(zip(st,st[1:])) if a!=b]
    N["n"]+=1; N["open"]+=cur["by"]; N["bad"]+=bool(cur["bad"])
    print(f"{tag:34}",st[0],ch[:8],"by _reopen",cur["by"],"bad",cur["bad"],"| book",s.t.held,"acct",b.held_qty(OCC),s.t.state,repr(s.t.exit_reason),"stops",sum(x.qty-x.filled for x in s.working("stop")),"limit sells",len(s.sent("place","limit")),flush=True)
for bk,fa in ((47.0,.05),(70.0,2.0)):
    x=dict(back=bk,fail=fa)
    go(f"{bk} 1 lot",**x); go(f"{bk} 2 lots",lots=2,**x); go(f"{bk} 2 lots, 1 sold",lots=2,part=True,**x); go(f"{bk} 2 lots, 1 sold, price late",lots=2,part=True,px=20,**x)
    for i in (0,1,3): go(f"{bk} restart after {i} polls",restart=i,**x); go(f"{bk} store down after {i} polls",again=i,**x)
    go(f"{bk} 2 lots 1 sold restart 1",lots=2,part=True,restart=1,**x); go(f"{bk} lost answer",lostans=True,**x); go(f"{bk} lost answer restart 1",lostans=True,restart=1,**x); go(f"{bk} kill 3 after 0",kill=0,**x); go(f"{bk} kill 3 after 3",kill=3,**x); go(f"{bk} cancel lands after 9 s",land=9.0,**x)
print(N)
