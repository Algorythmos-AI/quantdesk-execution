"""FX-4 release beside other lots; two late partial sells; a late full sell while a second full sell works, slow cancel."""
from probe_sf_lib import *
from probe_sf_fx_sum import on_sale, lost_partial
from probe_sf_lost import crash_with_sell_out


@pytest.mark.parametrize("others", [0, 10])
def test_release_after_the_lost_sell_filled(tmp_path, monkeypatch, others):
    h = H(tmp_path, monkeypatch)
    r = h.r
    crash_with_sell_out(h)
    x0 = [o for o in r.b.working(SYM)][0]
    r.b.pos[SYM][0] += others
    r.b.fill(x0.id, "19.98")
    h.full = set()

    def down(*a, **k):
        raise TransportError("HTTP 500")
    r.b.orders_since = down
    n0 = len(r.pages)
    h.restart(120)
    t0, first, stop_at = r.clock(), {}, None
    for i in range(150):
        h.polls(1)
        for p in r.pages[n0:]:
            first.setdefault(p, (r.clock() - t0).total_seconds())
        if stop_at is None and r.b.resting_stops(SYM):
            stop_at = (r.clock() - t0).total_seconds()
    for o in r.b.resting_stops(SYM):
        r.b.fill(o.id, "19.0")
    h.polls(3)
    d = list(h.ledger_of().values())[0]
    print(f"RESULT FX-4 release, x0 filled while down, others={others}: a stop sent after {stop_at} s; bought {d['bought']} sold {d['sold']}; state {h.T().state}; viol {h.viol[:1]}")
    print("   pages", first)


@pytest.mark.parametrize("lax,others", [(True, 0), (False, 10)])
def test_two_full_sells_slow_cancel(tmp_path, monkeypatch, lax, others):
    """x0 for all ten is shown while the next process's own x1 for all ten works; x0's cancel takes 20 s."""
    h = H(tmp_path, monkeypatch, lax=lax)
    x0 = lost_partial(h, 10, others)
    r = h.r
    r.oms.cfg = type(r.oms.cfg)()
    h.exit(19.99, 10)
    h.polls(1)
    h.exit(19.99, 10)
    print("both out", [o for o in h.orders() if o[4] == "new"])
    x0.hidden, x0.lag = False, 0
    r.b.slow_cancel = True
    over, longest_bare = 0, 0
    for i in range(60):
        h.polls(1)
        s, held = on_sale(h)
        over += 2 if s > held else 0
        if i == 10:
            r.b.slow_cancel = False
            r.b.settle()
    print(f"RESULT two full sells lax={lax} others={others}: over held {over} s with cancels stuck 20 s; end {on_sale(h)} {[o for o in h.orders() if o[4]=='new']} bare {h.worst} {h.T().state}")
