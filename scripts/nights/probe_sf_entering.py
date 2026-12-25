"""A trade file still at `entering` (every save since the entry was sent failed), then a restart."""
import pytest
from probe_sf_lib import *

@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("journal_too", [False, True])
@pytest.mark.parametrize("option", [False, True])
def test_stale_entering_raised_stop(tmp_path, monkeypatch, lax, journal_too, option):
    """entry sent, disk full, filled, the engine raises the stop (OTO cancelled, p0 rests), crash, room again."""
    h = H(tmp_path, monkeypatch, lax=lax)
    r = h.r
    r.arm()
    if option:
        r.quotes.set(OCC, "1.99", "2.01")
        doc = r.intent(engine="options_clone", option=True, qty=2, limit=2.0, stop=1.5)
    else:
        r.quotes.set(SYM, "19.99", "20.01")
        doc = r.intent(qty=10)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    h.full = {"trade"} | ({"journal"} if journal_too else set())
    r.b.fill(t.entry_cid, "2.00" if option else "20.00")
    h.polls(2)
    kw = dict(engine="options_clone", option=True, qty=2) if option else {}
    res = r.submit(r.intent("protect", stop=1.8 if option else 19.5, reason="TRAIL", **kw))
    h.polls(3)
    if res.status != "accepted":  # the base refuses it while the trade is not open in its books: ask again
        res = r.submit(r.intent("protect", stop=1.85 if option else 19.6, reason="TRAIL", **kw))
        h.polls(3)
    h.show(f"before {res}")
    h.full = set()
    h.restart(120)
    assert h.T().state == "entering"
    h.polls(5)
    h.show("after restart")
    sym = OCC if option else SYM
    r.fill_sells_when_sleeping(sym); r.fill_sells_when_sleeping(sym, "market", "19.9")
    r.kill(3)
    h.polls(60)
    h.show(f"after kill 3 lax={lax} journal_too={journal_too} option={option}")
    print("  pages", sorted(set(r.pages)))
    print("  second restart")
    h.restart(120); h.polls(30)
    h.show("after second restart, kill 3 still set")
    d = list(h.ledger_of().values())[0]
    assert not h.viol and h.T().state == "closed" and d["sold"] == d["bought"], (h.viol, d)


@pytest.mark.parametrize("option", [False])
def test_orphan_stop_with_other_lots(tmp_path, monkeypatch, option):
    """As above with ten other lots free: the raised stop p0 is orphaned, a second stop rests, the price falls."""
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    h.full = {"trade"}
    r.b.fill(r.trade(doc).entry_cid, "20.00")
    h.polls(2)
    if r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status != "accepted":
        h.polls(3)
        r.submit(r.intent("protect", stop=19.6, reason="TRAIL"))
    h.polls(3)
    r.b.pos[SYM][0] += 10
    h.full = set()
    h.restart(120)
    h.polls(5)
    h.show("after restart")
    for o in r.b.resting_stops(SYM):
        r.b.fill(o.id, "19.4")
    h.polls(5)
    h.show("the price fell through both stops")
    print("  pages", sorted(set(r.pages)))
    d = list(h.ledger_of().values())[0]
    assert d["sold"] == d["bought"], d
