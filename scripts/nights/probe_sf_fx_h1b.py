"""Question 4: as probe_sf_fx_h1, at a broker that takes a sell while the rest of the buy waits for its cancel."""
from probe_sf_lib import *


@pytest.mark.parametrize("then", ["nothing", "exit", "kill3"])
@pytest.mark.parametrize("restart", [False, True])
def test_h1(tmp_path, monkeypatch, restart, then):
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    r.b.slow_cancel = True
    r.b.fill(r.trade(doc).entry_cid, "20.00", qty=4)
    real, live = r.b.place, {"on": False}
    r.b.refuse_all_sells = True
    h.polls(12)              # the timer runs out; the first process sells nothing (it dies about now)
    print("before", h.T().state, h.T().protect_given_up, "pages", sorted(set(r.pages)))
    r.b.refuse_all_sells, r.b.wash_trade = False, False
    if restart:
        h.restart(120)
    r.fill_sells_when_sleeping(SYM); r.fill_sells_when_sleeping(SYM, "market", "19.9")
    n0, t0, first, closed = len(r.pages), r.clock(), {}, None
    for i in range(300):
        h.polls(1)
        if i == 30 and then == "kill3":
            r.kill(3)
        if i == 30 and then == "exit":
            print("   exit answered", h.exit(19.98, 4).detail)
        for p in r.pages[n0:]:
            first.setdefault(p, (r.clock() - t0).total_seconds())
        if h.T().held == 0 and closed is None:
            closed = (r.clock() - t0).total_seconds()
    t = h.T()
    print(f"RESULT restart={restart} then={then}: 600 s: sold out after {closed} s; state {t.state} held {t.held} at broker {r.b.held_qty(SYM)}; sells sent {len(t.exit_cids)}; stop {t.stop_broker_id!r}")
    print("   pages", first)
    print("   orders", h.orders(), h.viol[:2])


def test_h1_restart_before_the_timer(tmp_path, monkeypatch):
    """The process stops right after the partial fill (trade at `entering`); the next one runs the H1 timer out."""
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    r.b.slow_cancel, r.b.wash_trade = True, False
    r.b.fill(r.trade(doc).entry_cid, "20.00", qty=4)
    h.restart(120)
    r.fill_sells_when_sleeping(SYM); r.fill_sells_when_sleeping(SYM, "market", "19.9")
    n0, t0, first, closed = len(r.pages), r.clock(), {}, None
    for i in range(300):
        h.polls(1)
        if i == 60:
            r.kill(3)
        for p in r.pages[n0:]:
            first.setdefault(p, (r.clock() - t0).total_seconds())
        if h.T().filled_qty and h.T().held == 0 and closed is None:
            closed = (r.clock() - t0).total_seconds()
    t = h.T()
    print(f"RESULT early restart, kill 3 at 120 s: 600 s: sold out after {closed} s; state {t.state} held {t.held} at broker {r.b.held_qty(SYM)}; sells sent {len(t.exit_cids)}; stop {t.stop_broker_id!r}")
    print("   pages", first)
    print("   orders", h.orders(), h.viol[:2], h.notes(6))
