# kill 3 on an ordinary day, the store up all the time: when does each trade's first sell go out, how long bare
import sys; sys.argv=["x","full","0","0","1"]
from probe_db3_gen import *
import probe_db3_lib as L
for land in (.3,3):
    for call in (.3,.5,1,1.5,2):
        for n in (1,2,3,4):
            sc={"trades":[1]*n,"store":[[900,"freeze"],[901,"up"]],"call":[[0,call]],"land":[[0,land]],"sells":[{"at":[[1,None]]}],"acts":[[40,"kill",3]],"end":400,"tmo":10.0}
            x=L.Night(sc); x.run(); T=list(x.r.oms.trades.values())
            f=[round(a[0]) for a in x.log if a[1]=="send" and "place_sell" in str(a[2])]
            print(f"land {land} call {call} trades {n}: closed {sum(t.held<=0 for t in T)}/{n} sells at {f[:5]} longest bare {x.nmax():.0f} summed {sum(b[1]-b[0] for v in x.neither.values() for b in v):.0f} pages {sorted({p for p in x.r.pages if '_T' in p})[:4]} hits {sorted({h[0] for h in x.hits})}",flush=True); x.close()
