"""Question 2: the trade is at `entering`, its entry cannot be read, and a lost sell and a stop for the same lots rest."""
from probe_sf_lib import *
from probe_sf_fx_sum import on_sale


@pytest.mark.parametrize("lax,others", [(True, 0), (False, 10)])
@pytest.mark.parametrize("journal_has_fill", [False, True])
def test_both_rest(tmp_path, monkeypatch, lax, others, journal_has_fill):
    h = H(tmp_path, monkeypatch, lax=lax)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    t = r.trade(doc)
    h.full = {"trade"} if journal_has_fill else {"trade", "journal"}
    r.b.fill(t.entry_cid, "20.00")
    h.polls(2)
    h.full = {"trade", "journal"}
    on = {"x": True}

    def die():
        if on["x"] and [o for o in r.b.working(SYM) if o.type == "limit" and o.side == "sell"]:
            on["x"] = False
            raise Died
    r.clock.on_sleep.append(die)
    try:
        h.exit(19.98, 10)
    except Died:
        pass
    assert not on["x"]
    x0 = [o for o in r.b.working(SYM) if o.type == "limit"][0]
    x0.hidden, x0.lag = True, 10**6
    if others:
        r.b.pos[SYM][0] += others
    h.restart(120)          # the second process: the disk is still full
    h.polls(4)
    print("second process", h.orders(), h.T().state)
    h.full = set()
    x0.hidden, x0.lag = False, 0
    entry = [o for o in r.b.orders.values() if o.side == "buy"][0]
    real_g, real_c = r.b.get, r.b.get_by_client_id
    down = {"on": True}

    def g(i, **kw):
        if down["on"] and i == entry.id:
            raise TransportError("HTTP 500")
        return real_g(i, **kw)

    def c(i, **kw):
        if down["on"] and i == entry.cid:
            raise TransportError("HTTP 500")
        return real_c(i, **kw)
    r.b.get, r.b.get_by_client_id = g, c
    h.restart(120)
    n0 = len(r.pages)
    t0 = r.clock()
    first = {}
    over = 0
    for i in range(300):
        h.polls(1)
        for p in r.pages[n0:]:
            first.setdefault(p, (r.clock() - t0).total_seconds())
        s, held = on_sale(h)
        over += 2 if s > held else 0
    print(f"RESULT lax={lax} others={others} jfill={journal_has_fill}: entry unreadable 600 s; over held {over} s; now {on_sale(h)} state {h.T().state}")
    print("   orders", [o for o in h.orders() if o[4] != "canceled"], "notes", h.notes(6))
    print("   pages", first)
    down["on"] = False
    h.polls(5)
    print("   entry readable again:", on_sale(h), h.T().state, h.T().held, [o for o in h.orders() if o[4] != "canceled"])
