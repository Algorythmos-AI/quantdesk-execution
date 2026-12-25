"""Question 5: ABC's lost sell x0 is found, its cancel never lands. Can trade DEF still raise its stop, exit, be killed?"""
import collections
from probe_sf_lib import *
from quantdesk_execution.broker.budget import protective_floor
from unit.test_budget_floor import _metered


@pytest.mark.parametrize("found", ["no_late_order", "by_the_list", "by_a_later_poll"])
@pytest.mark.parametrize("ask", ["raise", "exit", "kill3"])
def test_other(tmp_path, monkeypatch, found, ask):
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm(max_positions=4)
    r.entered(symbol="ABC", qty=10)
    r.entered(symbol="DEF", qty=10)
    x0 = None
    if found != "no_late_order":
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
        h.full = set()
        inner = r.b.cancel

        def cancel(i, **kw):   # only the late order's cancel never lands
            r.b.slow_cancel = i == x0.id
            try:
                return inner(i, **kw)
            finally:
                r.b.slow_cancel = False
        r.b.cancel = cancel
        if found == "by_a_later_poll":
            x0.hidden, x0.lag = True, 10**6
    h.restart(120)
    s = r.oms.s
    s.confirm_polls, s.poll_s = 20, 0.25     # the real defaults (sender.py:65)
    r.oms.cfg = type(r.oms.cfg)()            # the real defaults
    if x0 is not None and found == "by_a_later_poll":
        h.polls(4)
        x0.hidden, x0.lag = False, 0
    bud, log = _metered(r)
    bud.set_floor(protective_floor(4))
    t0 = r.clock()
    while (r.clock() - t0).total_seconds() < 90:
        h.polls(1)
    mark, asked, before = len(log), r.clock(), {o.id for o in r.b.orders.values()}
    deftrade = [t for t in r.oms.trades.values() if t.symbol == "DEF"][0]
    r.fill_sells_when_sleeping("DEF"); r.fill_sells_when_sleeping("DEF", "market", "19.9")
    if ask == "raise":
        res = r.submit(r.intent("protect", symbol="DEF", stop=19.5, reason="TRAIL"))
    elif ask == "exit":
        res = r.submit(r.intent("exit", symbol="DEF", qty=10, limit=19.98, stop=None))
    else:
        res = r.kill(3)
    done = None
    while (r.clock() - asked).total_seconds() < 600 and done is None:
        ok = any(o.symbol == "DEF" and o.type == "stop" and o.id not in before for o in r.b.orders.values()) if ask == "raise" else deftrade.held == 0
        if ok:
            done = (r.clock() - asked).total_seconds()
            break
        h.polls(1)
    span = (r.clock() - t0).total_seconds()
    c = collections.Counter(x[0] + ":" + x[1] for x in log)
    print(f"RESULT found={found} ask={ask}: answer {getattr(res,'status',None)} {getattr(res,'codes',None)}; DONE after {done} s; over {span:.0f} s: order reads {c['get:priority']} (+{c['get:refused']} refused), view reads refused {c['account:refused']}, cancels {c['cancel:cancel']}")
    print("   DEF", deftrade.state, deftrade.held, [n[1:] for n in deftrade.notes[-3:]])
    print("   pages", sorted(set(r.pages)))
