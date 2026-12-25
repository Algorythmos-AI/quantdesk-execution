# one trade of one contract, 30 cases: how each close ends. argv: kind (kill, exit, flatten, database), seconds between asks (0 = once)
import sys; KIND, AGAIN = sys.argv[1], int(sys.argv[2]); sys.argv=["x","full","0","0","1"]
from probe_db3_gen import *
import probe_db3_lib as L
bad=0
for call in (1,2,3,5,9):
    for land in (.3,3,8,12,20,40):
        up=[[900,"freeze"],[901,"up"]]
        k={"kill":dict(acts=[[40,"kill",3]],store=up),"database":dict(acts=[],store=[[5,"freeze"],[500,"up"]])}.get(KIND) or dict(acts=[[40,KIND,0,1,AGAIN]],store=up)
        sc={"trades":[1],"call":[[0,call]],"land":[[0,land]],"sells":[{"at":[[1,None]]}],"end":600,"tmo":10.0,**copy.deepcopy(k)}
        x=L.Night(sc); x.run(); T=list(x.r.oms.trades.values()); c=sum(t.held<=0 for t in T); bad+=c<1
        f=[round(a[0]) for a in x.log if a[1]=="send" and "place_sell" in str(a[2])]
        print(f"{KIND} again {AGAIN} call {call} land {land}: closed {c}/1 sells at {f[:4]} longest bare {x.nmax():.0f} summed {sum(b[1]-b[0] for v in x.neither.values() for b in v):.0f} stop at end {x.stops(0)} hits {sorted({h[0] for h in x.hits})}",flush=True); x.close()
print("TOTAL",KIND,AGAIN,"not closed",bad,"of 30")
