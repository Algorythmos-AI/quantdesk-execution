"""One wrong edit at a time in a copy of this tree: the near tests must fail.

probe_db5_mutants.py <a:b | i,j,... | base | check>. `base`: the near tests with no edit, which must all pass, or a
`caught` says nothing. `check`: does every edit still find its line. One line an edit: caught (by which test) or SURVIVED."""
import ast, os, shutil, subprocess, sys, tempfile, time
HERE=os.getcwd(); PY=sys.executable
A='broker/alpaca.py'; B='lease/bounded.py'; L='lease/lease.py'; D='risk/database_lost.py'; G='gateway.py'; M='oms/manager.py'; O='oms/sender.py'; U='broker/budget.py'; J='jobs.py'
MU=[
# 0.. the store's time limit, the lease, the start of the close
(B,'            if renewal is not None:\n                self.late_s','            if renewal is not None and call.answer is not None:\n                self.late_s'),
(B,'if call is None or call.renewal != renewal:','if call is None:'),
(B,'                if renewal is not None:\n                    call, self._kept','                if True:\n                    call, self._kept'),
(B,'                        and call.renewal is not None\n',''),
(B,'(call.error is None or isinstance(call.error, LeaseLockHeld))','call.error is None'),
(B,'            finally:\n                with self._state:  # the answer and the leaving','            except ZeroDivisionError:\n                pass\n            else:\n                with self._state:  # the answer and the leaving'),
(B,'now - last.started >= self._link_s and not last.given_up','now - last.started >= self._link_s'),
(B,'max(ENDING_S, last.started + self._limit_s - now)','ENDING_S'),
(B,'min(max(ENDING_S, last.started + self._limit_s - now), until - now)','until - now'),
(B,'                    call.done.set()\n                    self._state.notify_all()\n','                    call.done.set()\n'),
(L,"if h is not None and started >= began + self.window_s:","if started >= began + self.window_s:"),
(L,"self._answered_at = began","self._answered_at = started"),
(M,"t.rerests += 0 if self.s.outage.keeps_trying(t.trade_id) else 1","t.rerests += 1"),
(M,"if keep and t.stop_deferred is None:","if keep:"),
(M,"PART_BACK = (16, 18.0, True)","PART_BACK = (15, 18.0, True)"),
(M,"PART_BACK = (16, 18.0, True)","PART_BACK = (16, 16.0, True)"),
(M," or self.s.outage.late(*PART_BACK)",""),
(D,"self._failed < FAILED_RENEWALS and age < START_S","age < START_S"),
(D,"return trade_id in self._given_up","return False"),
(D,"if self._started and gw.lease.token is not None and gw","if self._started and gw"),
(D,"            if intent_id not in t.exit_intents or not self._unsold(t):","            if not self._unsold(t):"),
(D,">= since:",">= since or True:"),
(D,"self.late() and self.gw.oms._working_sell(t) is None","self.gw.oms._working_sell(t) is None"),
(D,"age + self._call_s() >= gw.lease.window_s:","age >= gw.lease.window_s:"),
(D,'("entering", "absent")','("entering",)'),
(D,"t.trade_id in self.refused or self.gw.oms._working","self.gw.oms._working"),
(D,"if self._started or t.exit_reason == DATABASE_LOST:","if self._started:"),
# 27.. way_back, _sells_out, the hand-over
(D,"            self._lost = True\n            return WAY","            return WAY"),
(D,"0 <= self.gw.monotonic() - self._back_at < self.gw.lease.window_s","True"),
(D,"0 <= self.gw.monotonic() - self._back_at < self.gw.lease.window_s","0 <= self.gw.monotonic() - self._back_at < 20"),
(D,"if self._undo & self._sells_out() else 0","if self._sells_out() else 0"),
(D,"if self._undo & self._sells_out() else 0","if self._undo else 0"),
(D," if leg is not None and oms.s.holding(t.trade_id)}"," if leg is not None}"),
(D,"                self._undo.clear()  # and nobody","                pass  # and nobody"),
(D,"elif self._failed or self._lost:","elif self._failed:"),
(D,"elif self._failed or self._lost:","else:"),
(D,"            self._lost = False\n            self._kept","            self._kept"),
(D,"if not self.late() or self.gw.lease.outage_s() is None:","if not self.late():"),
# 38.. held calls
(D,'        self._hold_calls()\n        self._each(self._barest_first(), self._ask_stop)\n        self.put_back()','        self._each(self._barest_first(), self._ask_stop)\n        self.put_back()'),
(D,"(2 if rests else 0) + oms.second_stop_calls(t)","oms.second_stop_calls(t)"),
(D,"(2 if rests else 0) + oms.second_stop_calls(t)","(2 if rests else 0)"),
(D,'n += 1 if oms._cancel_asked(sell.broker_id or "") else 2','n += 1'),
(D,'n += 1 if oms._cancel_asked(sell.broker_id or "") else 2','n += 2'),
(D,"        if sell is None and t.protect_given_up and not self.late():\n            return  # no stop is tried for it yet\n",""),
(D,"                    self._tried.discard(t.trade_id)  # it","                    pass  # it"),
(D,"                    oms.s.release(t.trade_id)\n",""),
(D,"                with oms.s.spending(t.trade_id, 0):\n","                if True:\n"),
(D,"key=lambda t: (t.protect_given_up, bool","key=lambda t: (False, bool"),
(D,"(t.protect_given_up, bool(t.stop_broker_id) and not oms._cancel_asked(t.stop_broker_id))","(t.protect_given_up, False)"),
(M,"reads = 2 if stop_id and self.s.outage.way_back() else 0","reads = 0"),
(M,"reads = 2 if stop_id and self.s.outage.way_back() else 0","reads = 1 if stop_id and self.s.outage.way_back() else 0"),
(M,"elif not self.s.budget_room(EXIT_CALLS + self.s.outage.way_back()):","elif not self.s.budget_room(EXIT_CALLS):"),
(M,"if (partial or self.s.outage.way_back()) and not","if partial and not"),
(M,"self._calls_after(t, partial) - 1","self._calls_after(t) - 1"),
(M,"self._calls_after(t) + 2)","TAIL_CALLS + 2)"),
(M,"keep=self.s.outage.stop_calls() - 1 if self.s.outage.late() else 0","keep=0"),
(M,"keep = RESIZE_CALLS if not self.s.outage.way_back() else self.s.outage.stop_calls()","keep = RESIZE_CALLS"),
(M,"with self.s.spending(t.trade_id, self._calls_after(t)) if lost else contextlib.nullcontext():\n                        self","with contextlib.nullcontext():\n                        self"),
(M,"+ (2 if t.stop_broker_id else 0)  # a part","  # a part"),
(M,'with self.s.spending("", 0) if lost and asked else contextlib.nullcontext():','with contextlib.nullcontext():'),
None,
None,
(O,"(refused == HELD_READ_AFTER or (refused and self.past_deadline()))","refused == HELD_READ_AFTER"),
(O,"if self.past_deadline() and not (lost and refused):","if self.past_deadline():"),
(O,"            if lost and refused > HELD_READ_AFTER:\n                self.no_call = True\n                break\n",""),
(O,"            self.no_call = isinstance(e, RateLimited) and e.ours","            self.no_call = isinstance(e, RateLimited)"),
(O,"return 2 if self.way_back() else 1","return 1"),
(U,"            if held[:keep]:\n                self._holds[key] = held[:keep]\n",""),
(U,"            self._spender.reads_keep = NO_HELD_READS\n\n    def set_floor","            pass\n\n    def set_floor"),
(U,"WAY_BACK_CALLS: Final = 3","WAY_BACK_CALLS: Final = 2"),
# 71.. second_stop_calls
(M,"if x.broker_id and not x.terminal and x.state is not S.ABSENT]","if x.broker_id and not x.terminal]"),
(M,"own = {but} if but else {t.stop_broker_id, t.stop_cid}","own = {t.stop_broker_id, t.stop_cid}"),
(M,"return (SELL_CALLS if t.stop_broker_id else 0) + self.second_stop_calls(t)","return SELL_CALLS if t.stop_broker_id else 0"),
(D," + sum(oms.second_stop_calls(t) for t in held)",""),
(O,"CANCEL_CALLS + self.outage.second_stop_calls(owner, broker_id)","CANCEL_CALLS"),
# 76.. given up, age, delivery, job
(M,"t.given_up_stop == t.stop_cid != \"\" and not self.s.outage.way_back()","t.given_up_stop == t.stop_cid != \"\""),
(M,"if t.protect_given_up and t.given_up_stop == t.stop_cid","if t.given_up_stop == t.stop_cid"),
(M,"if t.protect_given_up and t.given_up_stop == t.stop_cid != \"\" and","if t.protect_given_up and"),
(M,"if keep and not self.s.outage.was_given_up(t.trade_id):","if keep:"),
(D,"if old and not lease.acquire() and lease.unrenewed_s() is None:","if old and not lease.acquire():"),
(D,"(lease.renewal_age_s() or 0.0) >= START_S","False"),
(L,">= LOST_S:  # after","> 2 * LOST_S:  # after"),
(G,"if qty > 0 and (self.lease.token is None or self.oms.sell_waits(t, qty)):","if qty > 0 and self.oms.sell_waits(t, qty):"),
(G,"if qty > 0 and (self.lease.token is None or self.oms.sell_waits(t, qty)):","if qty > 0 and self.lease.token is None:"),
(G," if t.engine in self.engines else None",""),
(D,'        if t.engine == "execution":  # a','        if False:  # a'),
(J,"LEASE_RETRY_S: Final = 7.0","LEASE_RETRY_S: Final = 3.0"),
None,
# 88.. a cancel our own budget refused
(M,"once = self.s.no_call and lost and not asked","once = self.s.no_call and not (lost and asked)"),
(M,"once = self.s.no_call and lost and not asked","once = self.s.no_call and lost"),
(M,"once = self.s.no_call and lost and not asked","once = lost and not asked"),
(M,"once = self.s.no_call and lost and not asked","once = False"),
# 92.. an asked cancel read by its id, the growing waits, the stop put back in the same poll
(M,"if not (self.s.outage.lost() and stop and self._cancel_asked(stop)):","if True:"),
(M,"            with self.s.spending(\"\", 0):\n                self.s.cancel(stop)\n        return True","            pass\n        return True"),
(M,"            with self.s.spending(\"\", 0):\n                self.s.cancel(stop)\n        return True","            self.s.cancel(stop)\n        return True"),
(M," + self.s.outage.more_reads(t.trade_id)",""),
(M,"bare = not t.stop_broker_id and self.s.outage.way_back() > 0","bare = False"),
(M,"bare = not t.stop_broker_id and self.s.outage.way_back() > 0","bare = self.s.outage.way_back() > 0"),
(M,"sell_id, after - asked)","sell_id, after)"),
(D,"(2.0, 4.0, 8.0, 16.0)","(2.0, 2.0, 2.0, 2.0)"),
(D,"(2.0, 4.0, 8.0, 16.0)","(16.0, 16.0, 16.0, 16.0)"),
(D,"keep if now >= after else had","keep"),
(D,"if s.holding(trade_id) < had:","if True:"),
(D,"                self._asks.clear()\n                self._alone.clear()","                self._alone.clear()"),
(D,"            self._late_by.clear()\n",""),
(D,"        self._each(self._barest_first(), self._ask_stop)\n",""),
(D,"and rests and not oms._cancel_asked(t.stop_broker_id):","and rests:"),
(D,"with self.asking(t.trade_id, stop, 1):","with self.asking(t.trade_id, stop, 0):"),
(D,"with self.asking(t.trade_id, stop, 1):","with self.asking(t.trade_id, stop, 3):"),
(D,"        oms._book_sell(t, o)  # it may have filled: before anything is sized\n",""),
(D," or oms._working_sell(t) is not None:\n            return\n        o ="," :\n            return\n        o ="),
(D,"self._rest_all, ",""),
(D,"            t.exit_hold_until = \"\"\n            oms.protect","            oms.protect"),
(D,"if len(t.protect_cids) == self._tries.get(t.trade_id, -1):","if True:"),
(D,"            return  # it rests, or its end is not known\n        if t.protect_given_up and not self.late():\n            return","            return  # it rests, or its end is not known\n        if False:\n            return"),
(D,"if t.stop_broker_id and (cur is None or not statuses.is_terminal(cur.status)):","if t.stop_broker_id and cur is not None and not statuses.is_terminal(cur.status):"),
(D,"if age is not None and age < self.gw.lease.window_s:","if age is not None:"),
# 117.. the wait of the reads by an order's id
(A,"wait = ONE_ORDER if path.startswith(\"/v2/orders/\") else ep","wait = ep"),
(A,"        if ep not in self._backoff:  # an","        if True:  # an"),
(A,"        if wait == LIST and self._mono() >= self._next_try.get(ONE_ORDER, 0.0):\n            self._backoff.pop(ONE_ORDER, None)","        if False:\n            self._backoff.pop(ONE_ORDER, None)"),
(A,"if wait == LIST and self._mono() >= self._next_try.get(ONE_ORDER, 0.0):","if wait == LIST:"),
(A,"self._down_since.setdefault(ep, now)","self._down_since.setdefault(wait, now)"),
(A,"        self._backoff.pop(wait, None)\n        self._next_try.pop(wait, None)","        self._next_try.pop(wait, None)"),
# 123.. the store back: a stop this rule was taking away is followed for one window more
(D,"                self._undo.clear()  # and nobody here may undo a sell\n                self._after.clear()\n","                self._undo.clear()  # and nobody here may undo a sell\n"),
(D,"until = self.gw.monotonic() + self.gw.lease.window_s","until = self.gw.monotonic() + 20"),
(D,"until = self.gw.monotonic() + self.gw.lease.window_s","until = self.gw.monotonic() + 1e9"),
(D,"until for t in self._active(self._closing)})","until for t in self.gw.oms.active()})"),
(D,"            if not followed:\n","            if True:\n"),
(D,"            self._each(followed, self._ask_stop)\n",""),
(D,"if now < until}","}"),
(D,"elif age is None and self.gw.lease.token is not None:","elif age is None:"),
(D,"if not self.gw._snapshot_usable() and self.gw.oms._working_sell(t) is not None:","if self.gw.oms._working_sell(t) is not None:"),
(D,"(self._go_on, self._rest_bare, self._say_alone)","(self._rest_bare, self._say_alone)"),
(D,"            self._alone.pop(t.trade_id, None)","            pass"),
(D,"            self._alone[t.trade_id] = float(\"inf\")\n",""),
(D," or (t.stop_broker_id and not oms._cancel_asked(t.stop_broker_id)):\n            self._alone"," or t.stop_broker_id:\n            self._alone"),
(D,"ALONE_S: Final = 60.0","ALONE_S: Final = 100.0"),
(D,"                self._each(self._active(self._closing), self._no_hold)\n",""),
]
u='tests/unit/test_'
FI={'c':u+'database_lost_calls.py','m':u+'database_lost.py','a':u+'database_lost_age.py','g':u+'database_lost_given_up.py','d':u+'database_lost_delivery.py','l':u+'db_lease_limit.py','j':u+'arm_window_lease.py','p':u+'pre_freeze.py','o':u+'ordinary_nights.py','u':u+'database_lost_unread_stop.py','b':u+'read_backoff.py','r':u+'rereview.py'}
FI={k:v for k,v in FI.items() if os.path.exists(os.path.join(HERE,v))}
def order(f,i):
    if f==J: return 'j'
    if f==B: return 'lm'
    if f==A: return 'bur'
    if f==L: return 'ljmacgd'
    if f==G: return 'dcgam'
    return 'cmgadlpuo' if i<27 else 'cguoadmbp'
def one(tree,tmp,t):
    env=dict(os.environ,PYTHONPATH='src',PYTHONDONTWRITEBYTECODE='1',PYTEST_DEBUG_TEMPROOT=tmp)
    try: p=subprocess.run([PY,'-B','-m','pytest','-q','-x','-p','no:cacheprovider',t],cwd=tree,env=env,capture_output=True,text=True,timeout=900)
    except subprocess.TimeoutExpired: return 'TIMEOUT','more than 900 s in '+t
    f=[l for l in p.stdout.splitlines() if l.startswith(('FAILED','ERROR'))]
    return p.returncode,(f or [(p.stdout+p.stderr)[-200:]])[0][:190].replace('\n',' ')
src=lambda tree,f: os.path.join(tree,'src/quantdesk_execution',f)
a=sys.argv[1] if __name__=='__main__' else 'none'
if a=='check':
    bad=0
    for i,e in enumerate(MU):
        if e is None: continue
        f,x,y=e; s=open(src(HERE,f)).read(); why=''
        if x not in s: why='NOT FOUND'
        else:
            try: ast.parse(s.replace(x,y,1))
            except SyntaxError as err: why=f'syntax {err}'
        if why: bad+=1; print(i,f,why,repr(x[:80]))
    print('checked',sum(e is not None for e in MU),'edits, 0 to',len(MU)-1,'; not usable:',bad); sys.exit(bool(bad))
def main():
    work=tempfile.mkdtemp(); T=os.path.join(work,'tree'); tmp=os.path.join(work,'tmp'); os.makedirs(tmp)
    shutil.copytree(HERE,T,ignore=shutil.ignore_patterns('.git','.venv','probe_*','__pycache__'))
    where=subprocess.run([PY,'-c','import quantdesk_execution as q;print(q.__file__)'],cwd=T,env=dict(os.environ,PYTHONPATH='src'),capture_output=True,text=True).stdout.strip()
    assert os.path.realpath(where).startswith(os.path.realpath(T)), where  # the edited copy is what the tests import
    if a=='base':
        bad=0
        for k,t in FI.items():
            b=time.time(); rc,why=one(T,tmp,t); bad+=rc!=0; print('base',t,'passes' if rc==0 else 'FAILS '+str(rc)+' '+why,round(time.time()-b),'s',flush=True)
        sys.exit(bool(bad))
    ix=range(*map(int,a.split(':'))) if ':' in a else map(int,a.split(','))
    for i in ix:
        if i>=len(MU) or MU[i] is None: continue
        f,x,y=MU[i]; p=src(T,f); s=open(p).read(); b=time.time(); rc,why=0,''
        if x not in s: print(i,f,'NOT FOUND',repr(x[:70]),flush=True); continue
        try:
            open(p,'w').write(s.replace(x,y,1))
            for k in order(f,i):
                if k in FI: rc,why=one(T,tmp,FI[k])
                if rc: break
        finally: open(p,'w').write(s)
        print(i,f'{f}:{s[:s.index(x)].count(chr(10))+1}','SURVIVED' if rc==0 else 'TIMEOUT' if rc=='TIMEOUT' else 'caught',repr(x[:60]),'->',repr(y[:50]),why,round(time.time()-b),'s',flush=True)
if __name__=='__main__': main()
