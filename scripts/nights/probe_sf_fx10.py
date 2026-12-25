"""A buy that ends while the service is down, after its H1 timer: a second crash at every event of the next start, an
exit or raise after the first poll, kill 3 before it, and a stop of ours that rests beside the waiting buy. SF_STEP=n (every n-th)."""
import collections
import os

from probe_sf_lib import *

STEP = int(os.environ.get("SF_STEP", "1"))
ENDS = ["complete", "stop_part", "stop_all", "part_cancelled"]


def before(tmp, mp, lax=False, raised=False):
    """4 of 10 filled, the cancel of the rest hangs, the H1 timer has run out; every sell so far was refused."""
    h = H(tmp, mp, lax=lax)
    r = h.r
    r.arm()
    r.quotes.set(SYM, "19.99", "20.01")
    doc = r.intent(qty=10)
    r.submit(doc)
    r.b.slow_cancel, r.b.refuse_all_sells = True, True
    cid = r.trade(doc).entry_cid
    r.b.fill(cid, "20.00", qty=4)
    h.polls(12)
    r.b.refuse_all_sells = False
    if raised:  # by hand: a trade that gave up its stop rests none; as if a lost sell given back had ended that
        r.b.wash_trade, h.T().protect_given_up, h.T().rerests = False, False, 0
        h.polls(3)
        assert [o.cid[-2:] for o in r.b.resting_stops(SYM)] == ["p0"], h.orders()
    r.b.slow_cancel = False
    return h, cid


def says(a):
    return (a.status, *(str(x) for x in getattr(a, "reasons", None) or getattr(a, "codes", None) or [getattr(a, "reason", "")]))


def end(h, cid, how, lag=False):
    b = h.r.b
    if how == "part_cancelled":
        b.fill(cid, "20.00", qty=3)
        b.settle()
        return None
    b.fill(cid, "20.00", qty=6)
    oto = next(o for o in b.orders.values() if o.parent)
    if how != "complete":
        b.fill(oto.id, "19.0", qty=3 if how == "stop_part" else 10)
    if lag:
        oto.status = "held"
    return oto


def books(h):
    return next(iter(h.ledger_of().values()))


def finish(h):
    h.r.fill_sells_when_sleeping(SYM)
    h.r.fill_sells_when_sleeping(SYM, "market", "19.8")
    if h.r.b.held_qty(SYM) > 0:
        h.r.kill(3)
    h.polls(60)
    t, d = h.T(), books(h)
    sig = []
    if t.filled_qty != d["bought"]:
        sig.append("BOOKED WRONG")
    if d["sold"] > d["bought"]:
        sig.append("OVERSOLD")
    if d["sold"] < d["bought"] or t.state != "closed":
        sig.append("NOT CLOSED")
    if any("OVER HELD" in v for v in h.viol):
        sig.append("ORDERS OVER HELD")
    return sig, (t.state, t.filled_qty, t.held, d["bought"], d["sold"])


@pytest.mark.parametrize("full", ["room", "trade", "trade+journal"])
@pytest.mark.parametrize("others", [0, 20])
@pytest.mark.parametrize("how", ENDS)
def test_second_crash(tmp_path, how, others, full):
    out, k, runs, done = collections.defaultdict(list), 1, 0, False
    while not done and k < 400:
        with pytest.MonkeyPatch.context() as mp:
            p = tmp_path / str(k)
            p.mkdir()
            h, cid = before(p, mp)
            end(h, cid, how)
            h.r.b.pos[SYM][0] += others
            if full != "room":
                h.full = set(full.split("+"))
            h.k, h.died_at = h.n + k, None
            try:
                h.restart(120)
                h.polls(3)
            except Died:
                pass
            done, h.k, h.full = h.died_at is None, None, set()
            h.restart(120)
            h.polls(5)
            sig, d = finish(h)
        runs += 1
        for s in sig:
            out[s].append((k, h.died_at, d))
        k += STEP
    print(f"\nRESULT crash how={how} others={others} full={full} runs={runs}: {({s: (len(v), v[:3]) for s, v in out.items()}) or 'all held'}")


@pytest.mark.parametrize("act", ["exit4", "exit10", "kill3", "raise"])
@pytest.mark.parametrize("how", ENDS)
def test_at_once(tmp_path, monkeypatch, how, act):
    h, cid = before(tmp_path, monkeypatch)
    end(h, cid, how)
    h.restart(120)
    if act != "kill3":
        h.polls(1)
    h.r.fill_sells_when_sleeping(SYM)
    h.r.fill_sells_when_sleeping(SYM, "market", "19.8")
    said = ""
    if act == "kill3":
        h.r.kill(3)
    elif act == "raise":
        said = says(h.r.submit(h.r.intent("protect", stop=19.5, reason="TRAIL")))
    else:
        said = says(h.exit(19.98, int(act[4:])))
    h.polls(10)
    t, d = h.T(), books(h)
    mid = (t.state, t.filled_qty, t.held, d["bought"], d["sold"], d["stop"], d["sell"])
    sig, last = finish(h)
    print(f"\nRESULT once how={how} act={act} said={said!r}: after 20 s {mid}; end {last} {sig or 'held'}")


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("lag", [False, True])
@pytest.mark.parametrize("others", [0, 20])
@pytest.mark.parametrize("restart", [False, True])
def test_raised_beside(tmp_path, monkeypatch, restart, others, lag, lax):
    """A stop of ours rests for the 4 lots beside the waiting buy; the buy completes, so its own stop
    goes live too. The later stop is the trade's: who ends the other one, and can the trade still be closed?"""
    h, cid = before(tmp_path, monkeypatch, lax=lax, raised=True)
    oto = end(h, cid, "complete", lag)
    h.r.b.pos[SYM][0] += others
    if restart:
        h.restart(120)
    n0, t0, first = len(h.r.pages), h.r.clock(), {}
    for i in range(150):
        h.polls(1)
        if oto.status == "held":
            oto.status = "new"
        for x in h.r.pages[n0:]:
            first.setdefault(x, (h.r.clock() - t0).total_seconds())
    t, d = h.T(), books(h)
    mid = (t.state, t.filled_qty, t.held, d["bought"], d["sold"], d["stop"], d["sell"], bool(getattr(h.r.oms, "unread", ())))
    mid_orders = h.orders()
    sig, last = finish(h)
    print(f"\nRESULT raised restart={restart} others={others} lag={lag} lax={lax}: after 300 s {mid} {mid_orders}; kill 3: {last} {sig or 'held'}; pages {first}")
