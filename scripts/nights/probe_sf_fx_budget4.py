"""Question 5: which path eats the calls. (a) a stop shown late, its cancel stuck for `stuck` s; (b) no restart at all."""
import collections
from probe_sf_lib import *
from quantdesk_execution.broker.budget import protective_floor
from unit.test_budget_floor import _metered


@pytest.mark.parametrize("path", ["late_stop", "no_restart"])
@pytest.mark.parametrize("stuck", [90, 180, 10**6])
def test_bare(tmp_path, monkeypatch, path, stuck):
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm(max_positions=4)
    r.entered(symbol="ABC", qty=10)
    r.entered(symbol="DEF", qty=10)
    r.oms.s.confirm_polls, r.oms.cfg = 20, type(r.oms.cfg)()
    inner, slow = r.b.cancel, {}
    late = {"o": None}
    if path == "late_stop":
        h.full = {"journal", "trade"}
        r.submit(r.intent("protect", symbol="ABC", stop=19.5, reason="TRAIL"))
        late["o"] = [o for o in r.b.resting_stops("ABC")][0]
        assert late["o"].cid.endswith("p0"), h.orders()
        late["o"].hidden, late["o"].lag = True, 10**6
        r.b.pos["ABC"][0] += 10
        h.full = set()
        h.restart(120)
        r.oms.s.confirm_polls, r.oms.cfg = 20, type(r.oms.cfg)()
        h.polls(5)
        late["o"].hidden, late["o"].lag = False, 0

    def cancel(i, **kw):
        o = r.b.orders[i]
        mine = o is late["o"] or (path == "no_restart" and o.symbol == "ABC" and o.type == "limit")
        if mine:
            slow.setdefault(i, r.clock())
        r.b.slow_cancel = mine and (r.clock() - slow[i]).total_seconds() < stuck
        try:
            return inner(i, **kw)
        finally:
            r.b.slow_cancel = False

    def lands():
        for i, at in list(slow.items()):
            if (r.clock() - at).total_seconds() >= stuck and i in r.b.pending_cancel:
                r.b.settle()
    r.clock.on_sleep.append(lands)
    r.b.cancel = cancel
    bud, log = _metered(r)
    bud.set_floor(protective_floor(4))
    t0 = r.clock()
    if path == "no_restart":
        r.submit(r.intent("exit", symbol="ABC", qty=10, limit=19.98, stop=None))
    while (r.clock() - t0).total_seconds() < min(stuck, 90):
        h.polls(1)
    asked = r.clock()
    d = [t for t in r.oms.trades.values() if t.symbol == "DEF"][0]
    r.fill_sells_when_sleeping("DEF"); r.fill_sells_when_sleeping("DEF", "market", "19.9")
    done, n0 = None, len(r.pages)
    for o in r.b.resting_stops("DEF"):      # DEF's stop ends at the broker
        r.b._cancel_now(r.b.orders[o.id])
    while (r.clock() - asked).total_seconds() < 600 and done is None:
        h.polls(1)
        done = (r.clock() - asked).total_seconds() if r.b.resting_stops("DEF") else None
    c = collections.Counter(x[0] + ":" + x[1] for x in log)
    print(f"RESULT path={path} cancel stuck {stuck} s: DEF has a stop again after {done} s; order reads {c['get:priority']} (+{c['get:refused']} refused), view reads refused {c['account:refused']}, cancels {c['cancel:cancel']}")
    print("   DEF", d.state, d.held, [n[1:] for n in d.notes[-2:]], "pages", sorted(set(r.pages[n0:])))
