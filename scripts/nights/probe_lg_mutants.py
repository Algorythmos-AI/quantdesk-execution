"""One wrong edit at a time in a copy of this tree: the near tests must fail.

probe_lg_mutants.py <a:b | i,j,... | base | check>. `base`: the near tests with no edit, which must all pass, or a
`caught` says nothing. `check`: does every edit find its line, once. One line an edit: caught (by which test) or SURVIVED."""
import ast, os, shutil, subprocess, sys, tempfile, time
HERE = os.getcwd(); PY = sys.executable
M = 'oms/manager.py'; O = 'oms/sender.py'; G = 'gateway.py'; A = 'broker/alpaca.py'; U = 'broker/budget.py'; V = 'outbox/resolver.py'
MU = [
# 0.. constants
(M, 'READ_AGAIN = dt.timedelta(seconds=30)', 'READ_AGAIN = dt.timedelta(seconds=2)', 'l'),
(M, 'LEFT_S = (4.0, 4.0, 10.0, 15.0)', 'LEFT_S = (4.0, 4.0, 4.0, 4.0)', 'x'),
(M, 'GONE_VIEWS_S = 30.0', 'GONE_VIEWS_S = 10.0', '2'),
(M, 'FOLLOW_AFTER_S = 2.0', 'FOLLOW_AFTER_S = 8.0', 'c'),
(O, 'HELD_READ_AFTER = 2', 'HELD_READ_AFTER = 1', 'cb'),
(A, 'PRESSED_RETRY_S: Final = 8.0', 'PRESSED_RETRY_S: Final = 2.0', 'oc'),
# 6.. watch_gaps
(M, '            if t.held <= 0:\n                continue\n            sell = self._working_sell(t)', '            sell = self._working_sell(t)', 'g'),
(M, 'asleep = sell is not None and sell.status in statuses.DORMANT', 'asleep = False', 'g'),
(M, 'if sell is not None and not asleep and not part:', 'if sell is not None and not asleep:', 'g'),
(M, '((not asleep and not part) or self.stops_resting(t, open_orders))', '(not asleep and not part)', 'g'),
(M, '        for k in set(self._gap_since) - seen:\n            del self._gap_since[k]\n', '', 'g'),
# 11.. the views that show a stop gone
(M, 'free = p is not None and p.qty >= lots and p.qty_available', 'free = p is not None and p.qty_available', '2'),
(M, 'p.qty >= lots and p.qty_available >= p.qty - self._resting_sells(t.symbol, open_orders)\n', 'p.qty >= lots\n', '2'),
(M, '                self._gone_views.pop(x.cid, None)\n', '                pass\n', '2'),
(M, 'self._gone_views[leg.cid][0] < 2:', 'self._gone_views[leg.cid][0] < 1:', '2'),
(M, 'return self._cancel_asked(leg.broker_id) or leg.cid in self._said_gone or agreed >= GONE_VIEWS_S', 'return leg.cid in self._said_gone or agreed >= GONE_VIEWS_S', '2'),
(M, 'or leg.cid in self._said_gone or agreed >= GONE_VIEWS_S', 'or agreed >= GONE_VIEWS_S', '2'),
(M, '            self._said_gone.discard(cid)\n', '            pass\n', '2'),
(M, 'return self.now() - leg.sent_at >= PROTECT_WINDOW\n\n    def _unseen', 'return True\n\n    def _unseen', '2'),
(M, '            self._gone_views.pop(leg.cid, None)  # it says the order works: the views that show it gone count anew\n', '', '2'),
(M, ') + self._unseen(t, open_orders)', ')', '2'),
# 21.. ending the stops
(M, 'if leg is not None and leg.terminal:  # its own answer is on record already', 'if False:  # its own answer is on record already', '2'),
(M, 'asked = self._cancel_asked(going[0]) and self.s.holding(t.trade_id) >= 2  # the read-back', 'asked = False  # the read-back', '2c'),
(M, 'self.s.reserve(t.trade_id, len(going) + RESIZE_CALLS - 1)', 'self.s.reserve(t.trade_id, RESIZE_CALLS)', '2c'),
(M, '                return False  # no cancel of ours is on its way (refused, or not sent): nothing to wait for or to read\n', '                pass\n', '2'),
(M, '                t.stop_is_leg = False\n                self.save(t)\n        return True\n', '                self.save(t)\n        return True\n', '2h'),
(M, 'if leg.unresolved and not leg.broker_id and not self._lots_free(leg):', 'if leg.unresolved and not leg.broker_id:', '2'),
# 27.. a closed trade's orders
(M, '        self._ended -= {o.client_order_id for o in open_orders}  # one that is listed after all has not ended\n', '', 'x'),
(M, 'own = [t.stop_broker_id] if t.stop_is_leg and t.stop_broker_id in listed else []', 'own = []', 'x'),
(M, '                    self.resolve(f"ORDER_LEFT_BY_CLOSED_TRADE_T{t.page_no}")\n', '                    pass\n', 'x'),
(M, 'if left and now - since >= PROTECT_WINDOW and t.trade_id not in self._left_paged:', 'if left and t.trade_id not in self._left_paged:', 'x'),
(M, 'for c in (*t.protect_cids, *t.exit_cids) if c not in self._ended)', 'for c in (*t.protect_cids, *t.exit_cids))', 'x'),
# 32.. LO-2, LO-8, LO-9, LO-3, LO-6
(M, '            if failed is not None:\n                raise failed\n', '', 'we'),
(M, 'known = t.option and leg.terminal and (not leg.filled_qty or leg.avg_price is not None)', 'known = t.option and leg.terminal', 'wen'),
(M, '        legs.append(asked)  # its own end may be known already: then neither line above has it (LO-2)\n', '', 'wel'),
(M, '                del self._read_again[leg.cid]\n', '                pass\n', 'l'),
(M, '        done = leg.state is S.FILLED and not t.option and not t.stop_broker_id\n', '        done = leg.state is S.FILLED and not t.option\n', 'hn'),
(M, 'rest") < 2:', 'rest") < 1:', 'ghn'),
(M, 'if self.s.resolver.overdue(sleg) and self._lots_free(sleg):', 'if self.s.resolver.overdue(sleg):', '2w'),
(M, "                if not answered:\n                    return\n", "                pass\n", '2w'),
# 40.. follow_cancel and the exit
(M, '        if self._working_sell(t) is not None:\n            return\n        at, reads', '        at, reads', 'c'),
(M, '1 if reads < 2 else NO_HELD_READS', '1', 'cb'),
(M, 'landed = own is not None and own.terminal and self.s.holding(t.trade_id) >= TAIL_CALLS', 'landed = False', 'cb'),
(M, 'need = STOP_CALLS * (n + (1 if t.stop_broker_id else 0)) + tail', 'need = STOP_CALLS * (1 if t.stop_broker_id else 0) + tail', 'c2b'),
(M, 'keep=tail if gone else tail + 1)', 'keep=tail)', 'cb'),
(M, '                t.exit_wait_paged = True  # the exit waits, and says so once a trade (LO-1)\n', '', 't2c'),
(M, 'rem = min(t.held, free) - qty', 'rem = t.held - qty', '2'),
(M, 'out = [x for x in self._stop_legs(t) if x.broker_id not in seen and not self._lots_free(x)]', 'out = []', '2'),
# 48.. sender, resolver, gateway, adapter, budget
(O, '            budget = None  # asked again: `OMS.follow_cancel` reads for it, not every post of the exit\n', '            pass\n', 'cb'),
(O, ' or (0 < refused < HELD_READ_AFTER and i == self.confirm_polls - 1)', '', 'cb'),
(V, '                if spent and failed:\n                    continue\n', '', 'oq'),
(G, 'return self._snapshot_usable() or self._within(self._closing_at, SNAPSHOT_MAX_AGE_S)', 'return self._snapshot_usable()', 'c'),
(G, 'if self._may_close() or not self.oms.active():', 'if self._may_close():', 'c'),
(G, 'self._positions_at = self.now()\n        self.oms.s.snapshot(open_orders)\n', 'self._positions_at = self.now()\n', 'c'),
(A, 'if pool == "priority" and ep.startswith((ONE_ORDER, BY_OUR_ID)):', 'if pool == "priority" and ep.startswith(ONE_ORDER):', 'o'),
(A, 'if not isinstance(o, Mapping) or str(o.get(key, "")) != asked:', 'if not isinstance(o, Mapping):', 'w'),
(U, 'return not mine and self._w["routine"]', 'return self._w["routine"]', 'oc'),
# 57.. NOT wrong edits: the reviewer's two proposed fixes. These must SURVIVE every near test
(M, '            self._said_gone.discard(cid)\n', '            self._said_gone.discard(cid)\n            self._gone_views.pop(cid, None)\n', '2'),
(G, 'if self._may_close() or not self.oms.active():\n            return\n', 'if self._may_close() or not self.oms.active() or self._within(getattr(self, "_closing_tried", None), 10.0):\n            return\n        self._closing_tried = self.monotonic()\n', 'c'),
]
u = 'tests/unit/test_'
FI = {'2': 'two_stops', 'x': 'closed_trade_leaves_nothing', 'c': 'closes_under_load', 'o': 'own_id_pauses', 'g': 'silent_gap',
      'l': 'told_by_the_list', 'w': 'wrong_answers', 's': 'sell_unread', 'e': 'entry_from_list', 'q': 'order_lookups', 'z': 'lost_order_edges',
      'h': 'h_items', 'n': 'mutants_oms_entry_flatten', 'y': 'mutants_oms_exit', 'p': 'mutants_oms_protect', 'k': 'mutants_oms_sender',
      'b': 'budget_floor', 't': 't1_t2_exit_and_restart', 'r': 'review_fixes'}
FI = {k: u + v + '.py' for k, v in FI.items()}
src = lambda tree, f: os.path.join(tree, 'src/quantdesk_execution', f)
def one(tree, tmp, t):
    env = dict(os.environ, PYTHONPATH='src', PYTHONDONTWRITEBYTECODE='1', PYTEST_DEBUG_TEMPROOT=tmp)
    try: p = subprocess.run([PY, '-B', '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider', t], cwd=tree, env=env, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired: return 'TIMEOUT', 'more than 900 s in ' + t
    f = [l for l in p.stdout.splitlines() if l.startswith(('FAILED', 'ERROR'))]
    return p.returncode, (f or [(p.stdout + p.stderr)[-200:]])[0][:190].replace('\n', ' ')
a = sys.argv[1]
if a == 'check':
    bad = 0
    for k, t in FI.items():
        if not os.path.exists(os.path.join(HERE, t)): bad += 1; print('no file', t)
    for i, (f, x, y, _) in enumerate(MU):
        s = open(src(HERE, f)).read(); n = s.count(x); why = '' if n == 1 else f'found {n} times'
        if n:
            try: ast.parse(s.replace(x, y, 1))
            except SyntaxError as err: why = f'syntax {err}'
        if why: bad += 1; print(i, f, why, repr(x[:80]))
    print('checked', len(MU), 'edits; not usable:', bad); sys.exit(bool(bad))
work = tempfile.mkdtemp(); T = os.path.join(work, 'tree'); tmp = os.path.join(work, 'tmp'); os.makedirs(tmp)
shutil.copytree(HERE, T, ignore=shutil.ignore_patterns('.git', '.venv', 'probe_*', '__pycache__'))
where = subprocess.run([PY, '-c', 'import quantdesk_execution as q;print(q.__file__)'], cwd=T, env=dict(os.environ, PYTHONPATH='src'), capture_output=True, text=True).stdout.strip()
assert os.path.realpath(where).startswith(os.path.realpath(T)), where  # the edited copy is what the tests import
if a == 'base':
    bad = 0
    for t in FI.values():
        b = time.time(); rc, why = one(T, tmp, t); bad += rc != 0
        print('base', t, 'passes' if rc == 0 else f'FAILS {rc} {why}', round(time.time() - b), 's', flush=True)
    sys.exit(bool(bad))
for i in (range(*map(int, a.split(':'))) if ':' in a else map(int, a.split(','))):
    if i >= len(MU): continue
    f, x, y, first = MU[i]; p = src(T, f); s = open(p).read(); b = time.time(); rc, why = 0, ''
    if x not in s: print(i, f, 'NOT FOUND', repr(x[:70]), flush=True); continue
    try:
        open(p, 'w').write(s.replace(x, y, 1))
        for k in [*first, *(k for k in FI if k not in first)]:
            rc, why = one(T, tmp, FI[k])
            if rc: break
    finally: open(p, 'w').write(s)
    print(i, f'{f}:{s[:s.index(x)].count(chr(10)) + 1}', 'SURVIVED' if rc == 0 else 'TIMEOUT' if rc == 'TIMEOUT' else 'caught', repr(x[:60]), '->', repr(y[:50]), why, round(time.time() - b), 's', flush=True)
