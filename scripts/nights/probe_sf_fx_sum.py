"""Question 1: a late partial sell beside a smaller stop, and a third order the sum does not count."""
from probe_sf_lib import *
from probe_sf_lost import crash_with_sell_out


def lost_partial(h, qty, others):
    """x0 for `qty` lots is out, no record has it and no list shows it; the next process has rested a stop."""
    t = h.opened()
    h.full = {"journal", "trade"}
    dead = {"on": True}

    def die():
        if dead["on"] and [o for o in h.r.b.working(SYM) if o.type == "limit"]:
            dead["on"] = False
            raise Died
    h.r.clock.on_sleep.append(die)
    try:
        h.exit(19.98, qty)
    except Died:
        pass
    assert not dead["on"], h.orders()
    x0 = [o for o in h.r.b.working(SYM) if o.type == "limit"][0]
    print("at the crash", h.orders())
    x0.hidden, x0.lag = True, 10**6
    if others:
        h.r.b.pos[SYM][0] += others
    h.full = set()
    h.restart(120)
    h.polls(4)
    print("next process", h.orders(), h.notes(6))
    return x0


def on_sale(h):
    d = list(h.ledger_of().values())[0]
    return d["stop"] + d["sell"], d["bought"] - d["sold"]


@pytest.mark.parametrize("lax,others", [(True, 0), (False, 10), (True, 10)])
@pytest.mark.parametrize("fill", ["none", "both"])
def test_two_partials(tmp_path, monkeypatch, lax, others, fill):
    h = H(tmp_path, monkeypatch, lax=lax)
    x0 = lost_partial(h, 4, others)
    h.r.oms.deadline = None
    print("exit", h.exit(19.99, 4))
    h.polls(1)
    print("second partial out", h.orders())
    x0.hidden, x0.lag = False, 0
    over = 0
    for i in range(60):
        h.polls(1)
        s, held = on_sale(h)
        over += 2 if s > held else 0
        if i in (0, 1, 2, 5, 10, 20, 40, 59):
            print(i, "on sale", s, "held", held, h.orders()[1:])
        if fill == "both" and i == 1:
            for o in h.r.b.working(SYM):
                h.r.b.fill(o.id, "19.98")
    h.show(f"lax={lax} others={others} fill={fill} seconds over held after shown: {over}")
    print("pages", sorted(set(h.r.pages)))
    s, held = on_sale(h)
    d = list(h.ledger_of().values())[0]
    assert d["sold"] <= d["bought"] and over == 0


@pytest.mark.parametrize("lax,others", [(True, 0), (False, 10), (False, 0)])
@pytest.mark.parametrize("shown_by", ["poll", "next_start"])
def test_one_partial_how_long(tmp_path, monkeypatch, lax, others, shown_by):
    """How long does the late partial sell stay on, and does the stop go back to every lot when it ends?"""
    h = H(tmp_path, monkeypatch, lax=lax)
    x0 = lost_partial(h, 4, others)
    p = h.r.b.resting_stops(SYM)
    print("stops", [(o.qty) for o in p])
    x0.hidden, x0.lag = False, 0
    if shown_by == "next_start":
        h.restart(120)
    for i in range(300):
        h.polls(1)
        if i in (0, 1, 2, 5, 15, 30, 60, 90, 150, 299):
            print(i * 2, "s", on_sale(h), h.orders()[1:], h.notes(2))
    h.show()
    assert on_sale(h) == (10, 10)
