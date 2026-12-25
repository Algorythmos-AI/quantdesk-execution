"""Question 1: x0 (lost, 4 lots) is shown while x1 (a second partial of 4) works beside the stop of 6."""
from probe_sf_lib import *
from probe_sf_fx_sum import lost_partial, on_sale


def _real(h):
    import dataclasses
    c = h.r.oms.cfg
    print("sell_timeout_s in the rig", c.sell_timeout_s, "real default", type(c)().sell_timeout_s)
    h.r.oms.cfg = dataclasses.replace(c, sell_timeout_s=type(c)().sell_timeout_s)


H.real_timeout = _real


@pytest.mark.parametrize("lax,others", [(True, 0), (False, 10), (True, 10)])
@pytest.mark.parametrize("fill", ["none", "x0_x1", "all"])
def test_third_order(tmp_path, monkeypatch, lax, others, fill):
    h = H(tmp_path, monkeypatch, lax=lax)
    x0 = lost_partial(h, 4, others)
    h.exit(19.99, 4)          # its id is x0's: refused
    h.real_timeout()
    h.polls(1)
    print("NEXT EXIT", h.exit(19.99, 4).detail)
    print("second partial out", h.orders()[2:], h.notes(4))
    x0.hidden, x0.lag = False, 0
    over, first, fills = 0.0, None, False
    for i in range(90):
        h.polls(1)
        s, held = on_sale(h)
        if s > held:
            over += 2
            first = first or h.orders()[2:]
        w = [o for o in h.r.b.working(SYM) if o.status != "held"]
        if fill != "none" and not fills and len(w) == 3:
            fills = True
            for o in w:
                if fill == "all" or o.type == "limit":
                    h.r.b.fill(o.id, "19.98")
    d = list(h.ledger_of().values())[0]
    print(f"RESULT lax={lax} others={others} fill={fill}: over held {over} s after shown; bought {d['bought']} sold {d['sold']}; at first {first}")
    print("   end", h.orders()[2:], h.T().state, h.T().held, h.notes(5))
    print("   pages", sorted(set(h.r.pages)))
    assert d["sold"] <= d["bought"] and over == 0


def test_both_found_at_the_start(tmp_path, monkeypatch):
    """Nothing hidden: x0 for 4 and p0 for 6 are both found by the next start's list. How long do both stay?"""
    from probe_sf_lost import crash_with_sell_out
    h = H(tmp_path, monkeypatch, lax=True)
    t = h.opened()
    h.full = {"journal", "trade"}
    on = {"x": True}

    def die():
        if on["x"] and [o for o in h.r.b.working(SYM) if o.type == "limit"]:
            on["x"] = False
            raise Died
    h.r.clock.on_sleep.append(die)
    try:
        h.exit(19.98, 4)
    except Died:
        pass
    h.full = set()
    h.restart(120)
    h.real_timeout()
    seen = None
    for i in range(100):
        h.polls(1)
        now = [(o[0], o[2], o[4]) for o in h.orders()[2:]]
        if now != seen:
            print("RESULT", i * 2, "s", on_sale(h), now, h.T().sells)
            seen = now
    print("RESULT viol", h.viol[:3], h.worst, h.notes(8))
