"""Question 5: a late order whose cancel never lands, behind the real call budget: can another trade still act?"""
import collections
from probe_sf_lib import *
from quantdesk_execution.broker.budget import protective_floor
from unit.test_budget_floor import _metered


@pytest.mark.parametrize("late", ["none", "one_sell", "one_sell_shown_later"])
@pytest.mark.parametrize("confirm", ["rig", "real"])
def test_other_trade(tmp_path, monkeypatch, late, confirm):
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm(max_positions=4)
    _, a = r.entered(symbol="ABC", qty=10)
    _, b = r.entered(symbol="DEF", qty=10)
    if late != "none":
        h.full = {"journal", "trade"}
        on = {"x": True}

        def die():
            if on["x"] and [o for o in r.b.working("ABC") if o.type == "limit"]:
                on["x"] = False
                raise Died
        r.clock.on_sleep.append(die)
        try:
            h.exit(19.98, 10)
        except Died:
            pass
        assert not on["x"]
        x0 = [o for o in r.b.working("ABC") if o.type == "limit"][0]
        r.b.pos["ABC"][0] += 10
        if late == "one_sell_shown_later":
            x0.hidden, x0.lag = True, 10**6
        h.full = set()
    h.restart(120)
    if confirm == "real":
        s = r.oms.s
        s.confirm_polls, s.poll_s = 20, 0.25
        r.oms.sleep = r.clock.sleep
    h.polls(4)
    bud, log = _metered(r)
    bud.set_floor(protective_floor(4))
    if late != "none":
        x0.hidden, x0.lag = False, 0
        inner = r.b.cancel

        def cancel(i, **kw):   # only the late order's cancel never lands
            r.b.slow_cancel = i == x0.id
            try:
                return inner(i, **kw)
            finally:
                r.b.slow_cancel = False
        r.b.cancel = cancel
    t0 = r.clock()
    marks = []
    done = {}
    for i in range(120):
        n = len(log)
        h.polls(1)
        marks.append((round((r.clock() - t0).total_seconds()), collections.Counter(x for x in log[n:])))
        if i == 45:  # past the first minute: the other trade's engine raises its stop, then exits
            before = {o.id for o in r.b.orders.values()}
            asked = r.clock()
            res = r.submit(r.intent("protect", symbol="DEF", stop=19.5, reason="TRAIL"))
            print("raise answered", res.status, res.codes, res.detail)
            done["asked"] = 0
        if i >= 45 and "raised" not in done and any(o.symbol == "DEF" and o.type == "stop" and o.id not in before for o in r.b.orders.values()):
            done["raised"] = (r.clock() - asked).total_seconds()
    allc = collections.Counter(x[0] + ":" + x[1] for x in log)
    span = (r.clock() - t0).total_seconds()
    print(f"RESULT late={late} confirm={confirm}: over {span:.0f} s; DEF raise {done}; refused {sum(1 for x in log if x[1]=='refused')} ; get/min {60*sum(v for k,v in allc.items() if k.startswith('get'))/span:.0f}; cancels {sum(v for k,v in allc.items() if k.startswith('cancel'))}")
    print("   calls", dict(allc))
    print("   pages", sorted(set(r.pages)))
    print("   tail", [n[1:] for t in r.oms.trades.values() if t.symbol == 'DEF' for n in t.notes[-4:]])
