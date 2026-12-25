import sys
W=sys.argv[2]; sys.argv[2]="none"
exec(open(sys.argv[0].replace("ku.py","kp.py")).read())
K=("flat","held","book","sells","stops","over","bare","tot","pages")
def go(tag,**k):
    try: o=scene(**k); print(tag,{x:o[x] for x in K},flush=True)
    except Exception as e: print(tag,repr(e)[:200],flush=True)
if W=="must":
    for lax in (True,False):
        for fa in (6,10,13,15): go(f"1of1 lax={lax} fill@{fa}",lax=lax,read=1.0,land=20.0,fill=1,fill_at=fa,poslag=20,pricelag=30,avail=True,secs=90)
        for fa in (6,13): go(f"1of2 lax={lax} fill@{fa}",lax=lax,read=1.0,land=20.0,qty=2,fill=1,fill_at=fa,poslag=20,pricelag=30,avail=True,secs=170)
if W=="restart":
    for lax in (True,False):
        for x in (20,24,28,32,40): go(f"restart@{x} lax={lax}",lax=lax,read=1.0,land=20.0,fill=1,fill_at=10,poslag=30,pricelag=45,avail=True,restart=x,secs=110)
    for x in (24,32): go(f"restart@{x} 1of2",lax=True,read=1.0,land=20.0,qty=2,fill=1,fill_at=10,poslag=30,pricelag=45,avail=True,restart=x,secs=170)
if W=="never":
    for lax in (True,False):
        go(f"no price ever 1of1 lax={lax}",lax=lax,read=1.0,land=20.0,fill=1,fill_at=10,poslag=20,pricelag=9999,avail=True,secs=400)
        go(f"no price ever 1of2 lax={lax}",lax=lax,read=1.0,land=20.0,qty=2,fill=1,fill_at=10,poslag=20,pricelag=9999,avail=True,secs=400)
if W=="plain":
    for why in ("kill","session","expiry","silent"):
        for rd,l in ((1.0,12.0),(1.0,20.0),(3.0,8.0),(5.0,12.0)): go(f"plain {why} {rd}/{l}",why=why,read=rd,land=l,secs=260)
