import sys,tempfile,datetime as dt
from decimal import Decimal as X
from pathlib import Path
from doubles.night import *
from unit.test_close_before_new_stop import _held,OCC,ENGINE
from quantdesk_execution.broker.stream import TradeUpdate
base=tempfile.mkdtemp(dir=sys.argv[1])
def go(tag,via,restart=None,die=False,lax=True):
    r,t=_held(Path(tempfile.mkdtemp(dir=base)),"kill",lax=lax); tid=t.trade_id; s=r.b.orders[t.stop_broker_id]
    calls=[]
    def spy():
        L=r.gw.latches; real=L.record_slip; L.record_slip=lambda i,*a,**k:(calls.append(i),real(i,*a,**k))[1]
    spy(); r.b.fill(s.id,"0.80"); px=s.avg; s.avg=None; run(r,4,every=2); t=r.gw.oms.trades[tid]; first=(t.state,t.slip_checked,dict(t.unpriced))
    if restart=="before": r.restart(); spy()
    s.avg=px
    if via=="stream": r.gw.on_stream_state(True); r.gw.on_trade_update(TradeUpdate("fill",r.b.view(s),px,1,0,"x",""))
    if die: r.restart(); spy()
    run(r,90,every=2); t=r.gw.oms.trades[tid]; leg=r.gw.oms.s.ob.legs[t.protect_cids[0]]
    if restart=="after": r.restart(); spy(); run(r,20,every=2); t=r.gw.oms.trades[tid]
    print(tag,"| closed at once",first,"| end: judged",t.slip_checked,"unpriced",t.unpriced,"leg price",leg.avg_price,"realised",t.realised(),"calls",len(calls),"on file",len(r.gw.latches.stop_slips()),"unknown",t.result_unknown,flush=True)
go("price by poll","poll"); go("price by poll, restart before it","poll","before"); go("price by poll, restart after it","poll","after")
go("price by stream","stream"); go("price by stream, restart before it","stream","before"); go("price by stream, process dies at once","stream",die=True); go("price by stream, restart later","stream","after")
