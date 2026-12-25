"""Question 4: a partly filled entry whose cancel is slow; the H1 timer ran out; then a restart. Is it still closed?"""
from probe_sf_lib import *


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("market", ["fills", "no_fills"])
def test_h1_timed_out_then_restart(tmp_path, monkeypatch, restart, market):
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    t = r.trade(doc)
    r.b.slow_cancel = True
    r.b.fill(t.entry_cid, "20.00", qty=4)
    h.polls(12)
    print("before", h.T().state, h.T().protect_given_up, h.orders(), h.notes(5))
    if restart:
        h.restart(120)
    if market == "fills":
        r.fill_sells_when_sleeping(SYM); r.fill_sells_when_sleeping(SYM, "market", "19.9")
    n0, t0, first = len(r.pages), r.clock(), {}
    closed = None
    for i in range(150):
        h.polls(1)
        for p in r.pages[n0:]:
            first.setdefault(p, (r.clock() - t0).total_seconds())
        if h.T().state == "closed" and closed is None:
            closed = (r.clock() - t0).total_seconds()
    t = h.T()
    d = list(h.ledger_of().values())[0]
    print(f"RESULT restart={restart} market={market}: cancel pending 300 s: state {t.state} closed after {closed}; held {t.held} stop {t.stop_broker_id} leg {t.stop_is_leg}; book {d}; sells sent {len(t.exit_cids)}; unread {h.r.oms.unread if hasattr(h.r.oms,'unread') else None}")
    print("   pages", first, "\n   notes", h.notes(6))
    r.b.slow_cancel = False
    r.b.settle()
    h.polls(40)
    print("   cancel landed: +80 s", h.T().state, h.T().held, [o for o in h.orders() if o[4] != "canceled"], h.viol[:2])
