"""One contract. Stop rests; its cancel is asked and never arrives; lookups dead; open orders come without it; positions 20 s old."""
import tempfile,datetime as dt,sys; from pathlib import Path
from probe_s4_net import NetRig,occ; import quantdesk_execution as q; from quantdesk_core.clock import ET
C=occ("ABC")
for lax in (True,False):
  for posmode in ("stale","fresh"):
    for how in ("exit","move","kill3"):
      r=NetRig(Path(tempfile.mkdtemp(prefix="one-")),now=dt.datetime(2026,12,1,10,30,tzinfo=ET)); r.lax=lax; r.armed_up()
      t=r.enter("ABC",1); t0=r.clock(); at=lambda:(r.clock()-t0).total_seconds()
      free=r._pos(); [x.update(qty_available="1") for x in free]; real=r._pos
      r._pos=lambda: free if posmode=="stale" and at()<40 else real()
      def fault(k,key):
        if at()>=40: return None
        if k=="cancel": return "before"
        if k in("id","cid"): return 504
        if k in("open","list"): return "short"
      r.fault=fault; two=[0.0]; low=[0]; last=[r.clock()]
      def w():
        h,s,x,_=r.books(C); d=(r.clock()-last[0]).total_seconds(); last[0]=r.clock(); two[0]+=d if s+x>h else 0; low[0]=min(low[0],h)
      r.on_time.append(w); n=0
      doc=r.ex("ABC",1,"exit")
      if how=="kill3": r.kill(3)
      while at()<120:
        if how=="exit" and n%2==0 and n<4: r.submit(dict(doc))
        if how=="move" and n==0: r.submit(r.intent("protect",engine="options_clone",symbol="ABC",option=True,occ=C,qty=1,limit=None,stop=1.7,reason="TRAIL"))
        n+=1; r.one_poll()
      print(q.__file__.split("/v/")[-1][:7],"LAX" if lax else "STRICT","positions",posmode,how,f"| two sells out {two[0]:.0f} s",[(x.type,round((x.submitted_at-t0).total_seconds()),x.status) for x in r.b.orders.values() if x.side=="sell"],"refused",len(r.oversell_tries))
