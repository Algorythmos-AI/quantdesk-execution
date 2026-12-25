# kill 3 with ONE trade of one contract, a slow broker up to the time limit of a call, late cancels: flat, or a stop resting at the end?
import sys; sys.argv=["x","full","0","0","1"]
from probe_db3_gen import *
import probe_db3_lib as L
for call in (1,2,3,5,9):
    for land in (.3,3,8,12,20,40):
        sc={"trades":[1],"store":[[900,"freeze"],[901,"up"]],"call":[[0,call]],"land":[[0,land]],"sells":[{"at":[[1,None]]}],"acts":[[40,"kill",3]],"end":600,"tmo":10.0}
        x=L.Night(sc); x.run(); T=list(x.r.oms.trades.values())
        f=[round(a[0]) for a in x.log if a[1]=="send" and "place_sell" in str(a[2])]
        print(f"call {call} land {land}: closed {sum(t.held<=0 for t in T)}/1 sells at {f[:5]} longest bare {x.nmax():.0f} summed {sum(b[1]-b[0] for v in x.neither.values() for b in v):.0f} pages {sorted({p for p in x.r.pages})[:9]} hits {sorted({h[0] for h in x.hits})}",flush=True); x.close()
