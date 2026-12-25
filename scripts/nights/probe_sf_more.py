"""Two trades in one contract; a second fault during recovery; the times without a stop and the first page; the rest of
the arming cases."""
import pytest
from probe_sf_lib import *


@pytest.mark.parametrize("who", ["first", "both"])
def test_two_trades_one_option(tmp_path, monkeypatch, who):
    """Two trades in one contract, disk full, the first one's exit is out when the process dies."""
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(OCC, "1.99", "2.01")
    ids = []
    for lim in (2.0, 2.01):
        doc = r.intent(engine="options_clone", option=True, qty=1, limit=lim, stop=1.5)
        res = r.submit(doc)
        if res.status != "accepted":
            print("SECOND TRADE", res)
            break
        t = r.trade(doc)
        r.b.fill(t.entry_cid, "2.00")
        h.polls(2)
        ids.append(t)
    h.full = {"trade", "journal", "latch", "disarm"}
    def die():
        if [o for o in r.b.working(OCC) if o.type in ("limit", "market")]:
            raise Died
    r.clock.on_sleep.append(die)
    try:
        r.submit(r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.98, stop=None))
        r.kill(3)
        h.polls(3)
    except Died:
        print("DIED", h.orders())
    r.clock.on_sleep.remove(die)
    for o in r.b.working(OCC):
        if o.type in ("limit", "market"):
            r.b.fill(o.id, "1.98")
    h.full = set()
    h.restart(0)
    r.kill(3)
    r.fill_sells_when_sleeping(OCC); r.fill_sells_when_sleeping(OCC, "market", "1.9")
    h.polls(100)
    h.show(f"two trades {len(ids)}")
    for d in h.ledger_of().values():
        assert d["sold"] == d["bought"], d
    assert not h.viol


@pytest.mark.parametrize("sym", ["stock_exit", "option_fill"])
def test_seconds_without_a_stop(tmp_path, monkeypatch, sym):
    """The list answers 503 for 10 minutes after a start that left lots bare: when is each page, does a kill 3 sell?"""
    h = H(tmp_path, monkeypatch)
    r = h.r
    if sym == "stock_exit":
        t = h.opened()
        h.full = {"trade", "journal"}
        h.k = None
        b_cancel = r.b.cancel
        def c(i, **kw):
            b_cancel(i, **kw)
            raise Died
        r.b.cancel = c
        try:
            h.exit(19.98)
        except Died:
            pass
        r.b.cancel = b_cancel
        h.full = set()
    else:
        r.arm()
        r.quotes.set(OCC, "1.99", "2.01")
        doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5)
        r.submit(doc)
        r.b.fill(r.trade(doc).entry_cid, "2.00")
    def down(after):
        raise TransportError("HTTP 503")
    r.b.orders_since = down
    h.restart(0)
    t0, seen = r.clock(), {}
    real = r.page
    n = 0
    for i in range(300):
        h.polls(1)
        for p in r.pages[n:]:
            seen.setdefault(p, (r.clock() - t0).total_seconds())
        n = len(r.pages)
        if i == 150:
            r.kill(3)
    print("FIRST PAGE AT (s after restart)", seen)
    print("worst bare", h.worst, "still held", h.T().held, "sells tried", [x for x in h.tries if x[1] != "stop"])


def test_second_crash_during_recovery(tmp_path):
    """Whole disk full, a sell part filled, crash; then a crash at every event of the recovery; then a clean start."""
    bad, k = [], 1
    while k < 60:
        with pytest.MonkeyPatch.context() as mp:
            p = tmp_path / str(k); p.mkdir()
            h = H(p, mp)
            h.opened()
            h.r.b.pos[SYM][0] += 10
            h.full = {"trade", "journal", "latch", "disarm"}
            st = {"on": True}
            def die():
                xs = [o for o in h.r.b.working(SYM) if o.type in ("limit", "market")]
                if st["on"] and xs:
                    st["on"] = False
                    h.r.b.fill(xs[0].id, "19.98", qty=4)
                    raise Died
            h.r.clock.on_sleep.append(die)
            try:
                h.exit(19.98)
            except Died:
                pass
            if k % 2:
                h.full = set()
            h.r.kill(3)
            h.k = h.n + k
            hit = False
            try:
                h.restart(125)
                h.polls(8, 5.0)
            except Died:
                hit = True
            h.k, h.full = None, set()
            h.restart(125)
            h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.8")
            h.polls(20); h.polls(15, 10.0)
            d = next(iter(h.ledger_of().values()))
            if h.viol or d["sold"] != d["bought"]:
                bad.append((k, hit and h.died_at, d["bought"], d["sold"], h.viol[:1]))
            if not hit:
                break
        k += 1
    print("SECOND CRASH runs", k, "bad", bad[:8])
