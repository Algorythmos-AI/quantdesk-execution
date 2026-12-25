"""Question 4: the entry's own stop sold 4, a raised stop took its place, a restart; the entry's answer never says it."""
import dataclasses
from probe_sf_lib import *


@pytest.mark.parametrize("answer", ["no_legs", "fails", "no_price"])
def test_never_said(tmp_path, monkeypatch, answer):
    h = H(tmp_path, monkeypatch)
    r = h.r
    h.opened()
    oto = [o for o in r.b.orders.values() if o.type == "stop"][0]
    h.full = {"trade", "journal"}
    r.b.fill(oto.id, "19.0", qty=4)
    h.polls(2)
    r.submit(r.intent("protect", stop=19.5, reason="TRAIL"))
    h.polls(2)
    h.full = set()
    entry = [o for o in r.b.orders.values() if o.side == "buy"][0]
    real, on = r.b.get, {"x": True}

    def g(i, **kw):
        if on["x"] and i == entry.id:
            if answer == "fails":
                raise TransportError("HTTP 500")
            o = real(i, **kw)
            legs = () if answer == "no_legs" else tuple(dataclasses.replace(x, filled_avg_price=None) for x in o.legs)
            return dataclasses.replace(o, legs=legs)
        return real(i, **kw)
    r.b.get = g
    print("before", h.orders(), h.T().held)
    h.restart(120)
    n0, t0, first = len(r.pages), r.clock(), {}
    for i in range(300):
        h.polls(1)
        if i == 60:
            r.kill(3)
        for p in r.pages[n0:]:
            first.setdefault(p, (r.clock() - t0).total_seconds())
    print(f"RESULT answer={answer}: kill 3 at 120 s; after 600 s {h.T().state} held {h.T().held} unread {bool(r.oms.unread)}; working {[o for o in h.orders() if o[4] in ('new','held')]}; viol {h.viol[:1]}")
    print("   pages", first)
    on["x"] = False
    r.fill_sells_when_sleeping(SYM); r.fill_sells_when_sleeping(SYM, "market", "19.9")
    h.polls(20)
    print("   answered at last:", h.T().state, h.T().held, h.T().sells, list(h.ledger_of().values()), h.viol[:1])


@pytest.mark.parametrize("trial", [False, True])
def test_parent_completes_later(tmp_path, monkeypatch, trial):
    """H1 timed out, restart, then the rest of the buy fills after all: the OTO stop goes live. Is it the trade's?"""
    h = H(tmp_path, monkeypatch)
    r = h.r
    if trial:
        real_own = type(r.oms)._own_stop
        monkeypatch.setattr(type(r.oms), "_own_stop", lambda self, t, sl: True if sl.status == "held" else real_own(self, t, sl))
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    r.b.slow_cancel = True
    r.b.fill(r.trade(doc).entry_cid, "20.00", qty=4)
    h.polls(12)
    h.restart(120)
    h.polls(5)
    r.b.fill(r.trade(doc).entry_cid if False else h.T().entry_cid, "20.00", qty=6)
    h.polls(5)
    t = h.T()
    print(f"RESULT trial={trial}: parent completed: state {t.state} held {t.held} stop {t.stop_broker_id!r} leg {t.stop_is_leg}; {[o for o in h.orders() if o[4]!='canceled']}; viol {h.viol[:1]} bare {h.worst}")
    r.b.slow_cancel = False
    for o in r.b.resting_stops(SYM):
        r.b.fill(o.id, "19.0")
    h.polls(5)
    print("   stop filled:", h.T().state, h.T().held, h.T().sells, r.b.held_qty(SYM), h.notes(4))
