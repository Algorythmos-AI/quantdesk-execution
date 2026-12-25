"""Wrong edits for the general review of the faults part (57d58fb..154a745), one at a time in a copy of the tree.

probe_fg_mutants.py <a:b | i,j,... | base | check>. `base`: the near tests with no edit, which must all pass, or a
`caught` says nothing. `check`: does every edit find its text exactly once and does the file still parse (runs no test).
One line an edit: caught (by which test) or SURVIVED. 0 to 19 are wrong edits, 24 to 29 single edits of red/green entries; 20 to 23 are the reviewer's proposed
fixes: those must SURVIVE the near tests, and the scenes (probe_fg_scenes.py) are run for them first and printed."""
import ast, os, shutil, subprocess, sys, tempfile, time

HERE = os.getcwd(); PY = sys.executable
M = 'oms/manager.py'; G = 'gateway.py'
FIX_READ = (M, '        except TransportError:\n            return\n        if self._book_entry(t):  # FX-10', '        except Exception:\n            return\n        if self._book_entry(t):  # FX-10')
FIX_TRIES = (M, 'if kind in ("exit", "flatten") and (n := self._stops_refused.pop(t.trade_id, 0)):', 'if n := self._stops_refused.pop(t.trade_id, 0):')
FIX_START = (M, '        self._list_due = set(self._no_list)\n        self._relink()\n', '''        self._list_due = set(self._no_list)
        self._relink()
        for t in self.active():
            legs = [self.s.ob.legs.get(c) for c in t.protect_cids if c != t.stop_cid]
            self._shown_late |= {x.cid for x in legs if x is not None and x.live}
''')
MU = [
    # the entry's own stop (FX-1, FX-7, FX-10)
    ([(M, 'elif t.trade_id in self._no_own_stop and t.trade_id not in self._own_asked and self._may_send():', 'elif t.trade_id in self._no_own_stop and self._may_send():')], 'o'),
    ([(M, 'if t.trade_id in self._no_own_stop and t.state in ("open", "exiting")]', 'if t.trade_id in self._no_own_stop and t.state == "open"]')], 'o'),
    ([(M, '        if sl is None or (sl.filled_qty and sl.filled_avg_price is None):\n            return\n', '        if sl is None:\n            self._no_own_stop.discard(t.trade_id)\n            return\n        if sl.filled_qty and sl.filled_avg_price is None:\n            return\n')], 'o'),
    ([(M, '            t.group_id = t.group_id or sl.group_id or ""\n', '            pass\n')], 'o'),
    ([(M, 'if not t.option and t.entry_cid}', 'if not t.option}')], 'ogd'),
    ([(M, '        if not entry_id:  # its answer', '        if False:  # its answer')], 'o'),
    # which stop is the trade's (FX-2)
    ([(M, 'return self._stop_tied(t) and leg_seq(t.stop_cid) > leg_seq(found.cid)', 'return leg_seq(t.stop_cid) > leg_seq(found.cid)')], 's'),
    ([(M, '        return self._rests(t.stop_broker_id)\n\n    def _rests', '        return False\n\n    def _rests')], 'os'),
    # an order shown late (FX-3, FX-8)
    ([(M, 'if x.kind == "entry" or x.state is not S.REFUSED}', 'if x.state is not S.REFUSED}')], 'sg'),
    ([(M, '                if kind != "entry":  # a stop of the trade', '                if True:  # a stop of the trade')], 'sg'),
    ([(M, '        if t.state in ("entering", "absent"):\n            return  # what it bought', '        if t.state == "entering":\n            return  # what it bought')], 'so'),
    ([(M, '                self.s.confirm_terminal(leg.broker_id, priority=True)\n            else:  # FX-8', '                self.s.confirm_terminal(leg.broker_id)\n            else:  # FX-8')], 's'),
    ([(M, 'if self._late_due(beside) and not self.s.cancel(beside):', 'if not self.s.cancel(beside):')], 's'),
    ([(M, 'if both <= t.held + sum(int(t.sells.get(x, ["0"])[0]) for x in (beside, leg.broker_id or "")):', 'if both <= t.held:')], 's'),
    ([(M, 'now - refused[0] < LATE_REFUSED_S or now - refused[1] >= LATE_REFUSED_S', 'now - refused[0] < LATE_REFUSED_S')], 's'),
    ([(M, 'LATE_REFUSED_S = dt.timedelta(seconds=30)', 'LATE_REFUSED_S = dt.timedelta(seconds=300)')], 's'),
    ([(M, '            t.rerests = max(t.rerests - n, 0)\n', '            t.rerests = 0\n')], 's'),
    ([(M, 'if kind in ("exit", "flatten") and (n :=', 'if kind == "exit" and (n :=')], 's'),
    # an unread list (FX-4), and the gateway
    ([(M, 'and (legs or not self._rests(t.stop_broker_id)):', 'and not self._rests(t.stop_broker_id):')], 'sg'),
    ([(G, '            if account is not None:\n                try:\n                    self.oms.adopt_shown(', '            if True:\n                try:\n                    self.oms.adopt_shown(')], 's'),
    # NOT wrong edits: the reviewer's proposed fixes
    ([FIX_READ], 'os'),
    ([FIX_TRIES], 's'),
    ([FIX_START], 'so'),
    ([FIX_READ, FIX_TRIES, FIX_START], 'so'),
    # red/green entries that now need two edits: each edit alone. 24, 25: was red alone on the base
    ([(M, '            day = min(dt.date.fromisoformat(t.date) for t in mine.values())\n', '            day = self.now().astimezone(ET).date()\n')], 'gso'),
    ([(M, '        if not self._list_due and not opened:\n            return True\n', '        return True\n')], 'gso'),
    ([(M, 'if sl is not None and statuses.can_fill(sl.status) and self._own_stop(t, sl):', 'if sl is not None and self._own_stop(t, sl):')], 'rho'),
    ([(M, 'if self._stop_tied(t) or (not statuses.can_fill(sl.status) and (t.protect_cids or t.exit_cids)):', 'if self._stop_tied(t):')], 'rho'),
    # the two red/green entries 154a745 changed or added after the proof on 65b9e0b: both must be caught
    ([(M, '                    self.s.view(leg.broker_id, priority=True)\n                except TransportError:\n', '                    self.s.view(leg.broker_id)\n                except TransportError:\n')], 'b'),
    ([(M, 'TransportError):\n                    self.s.view(leg.broker_id, priority=True)\n', 'TransportError):\n                    self.s.view(leg.broker_id)\n')], 's'),
]
u = 'tests/unit/test_'
FI = {'s': 'orders_shown_late', 'o': 'own_stop_after_restart', 'g': 'orders_given_back', 'f': 'exits_under_faults', 'w': 'exit_saves_unwritten',
      'l': 'stop_level_after_restart', 'h': 'h_items', 't': 't1_t2_exit_and_restart', 'p': 'mutants_oms_protect', 'd': 'review_fixes', 'r': 'rereview', 'b': 'budget_floor'}
FI = {k: u + v + '.py' for k, v in FI.items()}
src = lambda tree, f: os.path.join(tree, 'src/quantdesk_execution', f)
def one(tree, tmp, t, *more):
    env = dict(os.environ, PYTHONPATH='src:tests', PYTHONDONTWRITEBYTECODE='1', PYTEST_DEBUG_TEMPROOT=tmp)
    try: p = subprocess.run([PY, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider', *more, t], cwd=tree, env=env, capture_output=True, text=True, timeout=1500)
    except subprocess.TimeoutExpired: return 'TIMEOUT', 'more than 1500 s in ' + t
    f = [l for l in p.stdout.splitlines() if l.startswith(('FAILED', 'ERROR'))]
    return p.returncode, (f or [(p.stdout + p.stderr)[-200:]]) if not more else (f or [(p.stdout + p.stderr)[-200:]])[:1]
a = sys.argv[1]
if a == 'check':
    bad = 0
    for t in FI.values():
        if not os.path.exists(os.path.join(HERE, t)): bad += 1; print('no file', t)
    for i, (edits, _) in enumerate(MU):
        done = {}
        for f, x, y in edits:
            s = done.get(f) or open(src(HERE, f)).read(); n = s.count(x); why = '' if n == 1 else f'found {n} times'
            done[f] = s.replace(x, y, 1)
            try: ast.parse(done[f])
            except SyntaxError as err: why = f'syntax {err}'
            if why: bad += 1; print(i, f, why, repr(x[:80]))
    print('checked', len(MU), 'edits; not usable:', bad); sys.exit(bool(bad))
work = tempfile.mkdtemp(); T = os.path.join(work, 'tree'); tmp = os.path.join(work, 'tmp'); os.makedirs(tmp)
shutil.copytree(HERE, T, ignore=shutil.ignore_patterns('.git', '.venv', 'probe_*', '__pycache__'))
shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'probe_fg_scenes.py'), os.path.join(T, 'tests/probe_fg_scenes.py'))
where = subprocess.run([PY, '-c', 'import quantdesk_execution as q;print(q.__file__)'], cwd=T, env=dict(os.environ, PYTHONPATH='src'), capture_output=True, text=True).stdout.strip()
assert os.path.realpath(where).startswith(os.path.realpath(T)), where  # the edited copy is what the tests import
if a == 'base':
    bad = 0
    for t in FI.values():
        b = time.time(); rc, why = one(T, tmp, t, '-x'); bad += rc != 0
        print('base', t, 'passes' if rc == 0 else f'FAILS {rc} {why}', round(time.time() - b), 's', flush=True)
    sys.exit(bool(bad))
for i in (range(*map(int, a.split(':'))) if ':' in a else map(int, a.split(','))):
    if i >= len(MU): continue
    edits, first = MU[i]; b = time.time(); rc, why = 0, ''; kept = {f: open(src(T, f)).read() for f, _, _ in edits}
    try:
        for f, x, y in edits:
            s = open(src(T, f)).read(); assert s.count(x) == 1, (i, f, x[:60]); open(src(T, f), 'w').write(s.replace(x, y, 1))
        if 20 <= i < 24:
            r, lines = one(T, tmp, 'tests/probe_fg_scenes.py'); print(i, 'with the proposed fix, the scenes:', 'all pass' if r == 0 else lines, flush=True)
        for k in [*first, *(k for k in FI if k not in first)]:
            rc, why = one(T, tmp, FI[k], '-x')
            if rc: break
    finally:
        for f, s in kept.items(): open(src(T, f), 'w').write(s)
    print(i, edits[0][0], 'SURVIVED' if rc == 0 else 'TIMEOUT' if rc == 'TIMEOUT' else 'caught', repr(edits[0][1][:70]), '->', repr(edits[0][2][:60]), why, round(time.time() - b), 's', flush=True)
