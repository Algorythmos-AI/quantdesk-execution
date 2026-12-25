"""Question 3: refused stops given back; can a trade try for ever, lose its page, and what after a restart."""
from probe_sf_lib import *
from probe_sf_fx_sum import on_sale


def hidden_full(h, qty=10):
    h.opened()
    h.full = {"journal", "trade"}
    on = {"x": True}

    def die():
        if on["x"] and [o for o in h.r.b.working(SYM) if o.type == "limit"]:
            on["x"] = False
            raise Died
    h.r.clock.on_sleep.append(die)
    try:
        h.exit(19.98, qty)
    except Died:
        pass
    assert not on["x"]
    x0 = [o for o in h.r.b.working(SYM) if o.type == "limit"][0]
    x0.hidden, x0.lag = True, 10**6
    h.full = set()
    h.restart(120)
    h.polls(8)
    print("given up", h.T().protect_given_up, h.T().rerests, h.r.oms._stops_refused, h.orders()[2:], sorted(set(h.r.pages)))
    return x0


def follow(h, n, title):
    t0, n0, first = h.r.clock(), len(h.r.pages), {}
    bare = longest = 0
    for _ in range(n):
        h.polls(1)
        for p in h.r.pages[n0:]:
            first.setdefault(p, (h.r.clock() - t0).total_seconds())
        s, held = on_sale(h)
        bare = bare + 2 if held and s < held else 0
        longest = max(longest, bare)
    t = h.T()
    print(f"RESULT {title}: on sale/held {on_sale(h)} state {t.state} given_up {t.protect_given_up} rerests {t.rerests} longest bare {longest} s; new pages {first}")
    print("   ", h.notes(6))
    print("   tries", len(h.tries), [x[1] for x in h.tries[-6:]])


def test_restart_before_it_is_shown(tmp_path, monkeypatch):
    h = H(tmp_path, monkeypatch)
    x0 = hidden_full(h)
    h.restart(120)            # the count is gone, the file says given up
    h.polls(2)
    print("after the restart", h.T().protect_given_up, h.T().rerests, h.r.oms._stops_refused)
    x0.hidden, x0.lag = False, 0
    follow(h, 90, "count lost by a restart, then shown, no fills")
    h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.9")
    follow(h, 60, "   then sells fill")


@pytest.mark.parametrize("how", ["stops_refused_422", "stops_refused_403", "stop_ends_each_time"])
def test_second_give_up_same_day(tmp_path, monkeypatch, how):
    """x0 is shown, the count is given back, a stop rests. Then stops fail for another reason: is it paged again?"""
    h = H(tmp_path, monkeypatch)
    x0 = hidden_full(h)
    x0.hidden, x0.lag = False, 0
    follow(h, 5, "x0 shown")
    from quantdesk_execution.broker.base import BrokerRejected
    place = h.r.b.place
    if how != "stop_ends_each_time":
        code = int(how[-3:])

        def p(q):
            if q.side == "sell" and q.type == "stop":
                raise BrokerRejected(code, "no")
            return place(q)
        h.r.b.place = p
        for o in h.r.b.resting_stops(SYM):
            h.r.b._cancel_now(h.r.b.orders[o.id])
    else:
        def ends():
            for o in h.r.b.resting_stops(SYM):
                h.r.b._cancel_now(h.r.b.orders[o.id])
        h.r.clock.on_sleep.append(ends)
    h.r.b.refuse_all_sells = False
    follow(h, 150, f"then {how}")
