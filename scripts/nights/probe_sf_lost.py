"""A, D, F: a sell or a stop the disk took nowhere, and an order list that shows it late, never, or part filled."""
import pytest
from probe_sf_lib import *


def crash_with_sell_out(h, *, kind="exit", journal=True, trade=True):
    """Disk full; the stop is cancelled and x0 rests; the process dies while it waits for the fill."""
    t = h.opened()
    h.full = ({"journal"} if journal else set()) | ({"trade"} if trade else set())
    dead = {"on": True}

    def die():
        if dead["on"] and [o for o in h.r.b.working(SYM) if o.type in ("limit", "market")]:
            dead["on"] = False
            raise Died
    h.r.clock.on_sleep.append(die)
    try:
        if kind == "exit":
            h.exit(19.98)
        else:
            h.r.kill(3)
            h.polls(5)
    except Died:
        print("DIED WITH A SELL OUT")
    if dead["on"]:
        print("NO SELL WENT OUT WHILE THE DISK WAS FULL", h.orders())
    dead["on"] = False
    return t


def sold(h):
    return list(h.ledger_of().values())[0]


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("others", [0, 10])
@pytest.mark.parametrize("seen", ["always", "never", "later"])
@pytest.mark.parametrize("after", ["kill3", "exit", "nothing"])
def test_lost_sell(tmp_path, monkeypatch, lax, others, seen, after):
    h = H(tmp_path, monkeypatch, lax=lax)
    crash_with_sell_out(h)
    x0 = [o for o in h.r.b.working(SYM)][0]
    print("  out at the crash:", x0.cid[-3:], x0.type, "journal has", [c[-3:] for c in h.r.outbox.legs])
    if others:
        h.r.b.pos[SYM][0] += others
    if seen != "always":
        x0.hidden = True
        x0.lag = 10**6 if seen == "never" else 40
    h.full = set()
    h.restart(120)
    h.polls(3)
    if after == "exit":
        print("exit", h.exit(19.97))
    if after == "kill3":
        h.r.kill(3)
    h.polls(20)
    if seen == "later":
        x0.hidden, x0.lag = False, 0
    h.polls(5)
    if statuses.can_fill(x0.status):
        h.r.b.fill(x0.id, "19.98")
    h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.9")
    h.polls(60)
    h.show(f"lax={lax} others={others} seen={seen} after={after}")
    print("  tries", h.tries, "\n  pages", sorted(set(h.r.pages)))
    d = sold(h)
    assert not h.viol and d["sold"] <= d["bought"], h.viol[:3]


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("view_fails", [False, True])
@pytest.mark.parametrize("others", [0, 10])
def test_known_stop_part_filled_while_down(tmp_path, monkeypatch, lax, others, view_fails):
    """D: p0 rests and is known; it part-fills while the process is down; the first view fails; an exit comes."""
    h = H(tmp_path, monkeypatch, lax=lax)
    t = h.opened()
    h.r.quotes.set(SYM, "19.99", "20.01")
    print(h.r.submit(h.r.intent("protect", stop=19.5, reason="TRAIL")))
    p0 = h.r.b.resting_stops(SYM)[0]
    h.r.b.fill(p0.id, "19.5", qty=4)
    if others:
        h.r.b.pos[SYM][0] += others
    h.restart(120)
    if view_fails:
        h.r.b.fail_reads = 2
    else:
        h.polls(1)
    print("exit", h.exit(19.98, 10))
    h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.9")
    h.r.kill(3)
    h.polls(40)
    h.show(f"lax={lax} others={others} view_fails={view_fails}")
    d = sold(h)
    assert not h.viol and d["sold"] == d["bought"], h.viol[:3]


@pytest.mark.parametrize("lax", [False, True])
def test_excess_cancel_while_list_unread(tmp_path, monkeypatch, lax):
    """F: the list cannot be read for a minute; a known or lost exit sell works."""
    h = H(tmp_path, monkeypatch, lax=lax)
    crash_with_sell_out(h, journal=False)
    x0 = h.r.b.working(SYM)[0]
    h.r.b.pos[SYM][0] -= 0
    h.full = set()
    h.restart(120)
    b = h.r.b
    if hasattr(b, "orders_since"):
        real = b.orders_since
        flag = {"down": True}
        def os_(after):
            if flag["down"]:
                raise TransportError("HTTP 503")
            return real(after)
        b.orders_since = os_
    h.polls(30)
    h.show("60 s with the list unread")
    print("  pages", sorted(set(h.r.pages)))
    flag["down"] = False
    h.polls(60)
    h.show("list back")
    assert not h.viol


@pytest.mark.parametrize("what", ["list_down", "none"])
def test_option_entry_fills_while_list_is_down(tmp_path, monkeypatch, what):
    """E: an option entry (no OTO stop) fills around a restart."""
    h = H(tmp_path, monkeypatch)
    r = h.r
    r.arm()
    r.quotes.set(OCC, "1.99", "2.01")
    doc = r.intent(engine="options_clone", option=True, qty=2, limit=2.0, stop=1.5)
    r.submit(doc)
    t = r.trade(doc)
    h.restart(0)
    r.b.fill(t.entry_cid, "2.00")
    if what == "list_down":
        real = r.b.orders_since
        def os_(after):
            raise TransportError("HTTP 503")
        r.b.orders_since = os_
    h.polls(200)
    h.show(what)
    print("  pages", sorted(set(r.pages)), "worst", h.worst)


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("seen", ["always", "never"])
@pytest.mark.parametrize("others", [0, 10])
def test_journal_alone_full(tmp_path, monkeypatch, lax, seen, others):
    """The one state in which the base sends too: the journal alone is full, the trade file is written."""
    h = H(tmp_path, monkeypatch, lax=lax)
    crash_with_sell_out(h, trade=False)
    out = [o for o in h.r.b.working(SYM) if o.type in ("limit", "market")]
    print("sell out at the crash:", bool(out))
    if out and seen == "never":
        out[0].hidden, out[0].lag = True, 10**6
    h.r.b.pos[SYM][0] += others
    h.full = set()
    h.restart(120)
    h.r.kill(3)
    h.polls(20)
    if out and statuses.can_fill(out[0].status):
        h.r.b.fill(out[0].id, "19.98")
    h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.9")
    h.polls(50)
    d = sold(h)
    print("JOURNAL-ONLY", dict(lax=lax, seen=seen, others=others), d, h.T().state, h.viol[:1])
    assert not h.viol and d["sold"] <= d["bought"]
