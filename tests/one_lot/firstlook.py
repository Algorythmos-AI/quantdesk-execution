"""Exit sell never arrives. Lookups by our id dead for the first D s, then answer "not found". Order history: ok, or dead for the same D s, or dead throughout. One contract, strict."""
import tempfile,datetime as dt,sys; from pathlib import Path
from probe_s4_net import NetRig,occ; import quantdesk_execution as q; from quantdesk_core.clock import ET
C=occ("ABC"); print(q.__file__.split("/src/")[0][-9:])
for what in ("exit","stop"):
 for hist in ("ok","same","always"):
  out=[]
  for D in (0,12,30,60,90,110,118,125,150,200):
    r=NetRig(Path(tempfile.mkdtemp(prefix="one-")),now=dt.datetime(2026,12,1,10,30,tzinfo=ET)); r.lax=False; r.armed_up()
    t=r.enter("ABC",1); st={"t":None}; at=lambda:(r.clock()-st["t"]).total_seconds() if st["t"] else -1
    def fault(k,key,st=st):
        if k=="place" and st["t"] is None and st.get("on"):
            st["t"]=r.clock(); return "before"
        if st["t"] is None: return None
        if k=="cid" and at()<D: return 504
        if k=="list" and (hist=="always" or hist=="same" and at()<D): return 504
    r.fault=fault; bare=[0.0,0.0]; last=[r.clock()]
    def w():
        h,s,x,_=r.books(C); d=(r.clock()-last[0]).total_seconds(); last[0]=r.clock()
        bare[1]=bare[1]+d if h>s+x else 0; bare[0]=max(bare[0],bare[1])
    r.on_time.append(w); st["on"]=True
    if what=="exit": r.submit(r.ex("ABC",1,"exit"))
    else:
        for o in list(r.b.working(C)): o.status="canceled"
    n=0
    while n<220: r.one_poll(); n+=1
    out.append((D,round(bare[0])))
  print(what,"lost, history",hist,"| (lookups dead first D s, longest without stop or sell):",out)
