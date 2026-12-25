"""FX-7: H1's timer ran out; the rest of the buy completes while the service is DOWN, or between two polls after."""
from probe_sf_lib import *


@pytest.mark.parametrize("other", [0, 20])
@pytest.mark.parametrize("leg", ["live", "lag", "stop_filled", "stop_part"])
@pytest.mark.parametrize("when", ["no_restart", "down", "after"])
def test_down(tmp_path, monkeypatch, when, leg, other):
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    r.b.slow_cancel = True
    cid = r.trade(doc).entry_cid
    r.b.fill(cid, "20.00", qty=4)
    h.polls(12)
    if other:
        r.b.pos[SYM][0] += other
    if when != "no_restart":
        h.restart(120) if when == "after" else None
        if when == "after":
            h.polls(3)
    print("\nbefore", h.T().state, h.T().held, h.T().stop_broker_id, h.orders())
    r.b.fill(cid, "20.00", qty=6)
    r.b.slow_cancel = False  # only the buy's cancel was stuck
    oto = [o for o in r.b.orders.values() if o.type.startswith("stop") and o.parent][0]
    if leg == "lag":
        oto.status = "held"
    elif leg == "stop_filled":
        r.b.fill(oto.id, "19.0")
    elif leg == "stop_part":
        r.b.fill(oto.id, "19.0", qty=3)
    if when == "down":
        h.restart(120)
    n0 = len(r.pages)
    h.polls(1)
    if leg == "lag" and oto.status == "held":
        oto.status = "new"
    h.polls(1)
    print(" soon", h.T().state, "filled", h.T().filled_qty, "held", h.T().held, "stop", h.T().stop_broker_id)
    h.polls(60)
    t = h.T()
    d = list(h.ledger_of().values())[0]
    print(f"RESULT when={when} leg={leg} other={other}: {t.state} filled {t.filled_qty} held {t.held} stop {t.stop_broker_id!r}; truth bought {d['bought']} sold {d['sold']} stop {d['stop']} sell {d['sell']}; viol {h.viol[:2]}; bare {h.worst}; pages {sorted(set(r.pages[n0:]))}")
    print("  ", h.orders(), h.notes(6))


@pytest.mark.parametrize("fills", [["6"], ["3", "end"], ["end"]])
@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("timer", ["before", "after"])
def test_end(tmp_path, monkeypatch, timer, restart, fills):
    """The same, at a restart before or after the timer; the buy ends complete, with 3 lots more, or with none more."""
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    r.b.slow_cancel = True
    cid = r.trade(doc).entry_cid
    r.b.fill(cid, "20.00", qty=4)
    h.polls(12 if timer == "after" else 1)
    for f in fills:
        if f == "end":
            for o in r.b.orders.values():
                o.status = "canceled"
        else:
            r.b.fill(cid, "20.00", qty=int(f))
    r.b.slow_cancel = False
    if restart:
        h.restart(120)
    n0 = len(r.pages)
    h.polls(300)
    t, d = h.T(), list(h.ledger_of().values())[0]
    print(f"\nRESULT timer={timer} restart={restart} fills={fills}: {t.state} filled {t.filled_qty} held {t.held}; truth bought {d['bought']} sold {d['sold']} stop {d['stop']} sell {d['sell']}; viol {h.viol[:2]}; bare now {h.bare}; pages {sorted(set(r.pages[n0:]))}")
