import json,sys,tempfile
from pathlib import Path
import random_filled as f, random_nights as n
from probe_s4_net import NetRig
posts,placed,at_send={},[],{}
ans,pl=NetRig.answer,NetRig._place
def answer(self,q):
    if q.method=='POST':
        b=json.loads(q.content); posts.setdefault(b['client_order_id'],[]).append(self.clock().timestamp()); at_send.setdefault(b['client_order_id'],(self.b.held_qty(b['symbol']),sum(x.qty-x.filled for x in self.b.working(b['symbol']) if x.side=='sell')))
    return ans(self,q)
def place(self,b):
    try: h=self.b.held_qty(b['symbol'])
    except Exception: h=None
    r=pl(self,b); placed.append((b['client_order_id'],self.clock().timestamp(),b['side'],b['type'],b['qty'],h,r.status_code)); return r
NetRig.answer,NetRig._place=answer,place
for s in map(int,sys.argv[1:]):
    posts.clear();at_send.clear();placed.clear(); r=n.night(s,Path(tempfile.mkdtemp()),True)
    print('SEED',s,'short',r['short'],'over',r['over'])
    t0=min(v[0] for v in posts.values())
    for c,t,side,ty,q,h,st in placed:
        if side=='sell' and int(q)>max(h,0): print('   ',ty,q,'held',h,'first sent',round(posts[c][0]-t0,1),'last sent',round(posts[c][-1]-t0,1),'posts',len(posts[c]),'arrived',round(t-t0,1),'at the send: held, sells working',at_send[c],'=> late by',round(t-posts[c][0],1),st)
