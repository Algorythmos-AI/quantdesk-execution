"""Crash at every k-th event (each file write, journal row, send, cancel: before it and after it), per scenario, per
set of files the disk refuses, strict and lax broker. SF_LAX=0|1, SF_OTHERS=0|10, SF_STEP=n (every n-th k)."""
import collections, json, os
import pytest
from probe_sf_lib import *

LAX = os.environ.get("SF_LAX", "0") == "1"
OTHERS = int(os.environ.get("SF_OTHERS", "0"))
STEP = int(os.environ.get("SF_STEP", "12"))


def quiet(h, what):
    try:
        what()
    except Died:
        raise
    

def s_raise_exit(h, full):
    t = h.opened()
    h.full = set(full)
    h.r.quotes.set(SYM, "19.99", "20.01")
    h.n = 0
    yield lambda: h.r.submit(h.r.intent("protect", stop=19.5, reason="TRAIL"))
    yield lambda: h.polls(2)
    yield lambda: h.exit(19.98)
    yield lambda: h.polls(2)


def s_entry(h, full):
    h.r.arm()
    h.r.quotes.set(SYM, "19.99", "20.01")
    doc = h.r.intent(qty=10)
    h.n = 0
    yield lambda: h.r.submit(doc)
    h.full = set(full)
    yield lambda: h.r.b.fill(h.T().entry_cid, "20.00")
    yield lambda: h.polls(2)
    h.r.quotes.set(SYM, "19.99", "20.01")
    yield lambda: h.r.submit(h.r.intent("protect", stop=19.5, reason="TRAIL"))
    yield lambda: h.polls(1)


def s_stop_part(h, full):
    h.opened()
    h.full = set(full)
    h.n = 0
    yield lambda: h.r.b.fill(h.r.b.resting_stops(SYM)[0].id, "18.99", qty=3)
    yield lambda: h.polls(2)
    h.r.quotes.set(SYM, "19.99", "20.01")
    yield lambda: h.r.submit(h.r.intent("protect", stop=19.5, reason="TRAIL"))
    yield lambda: h.r.b.fill(h.r.b.resting_stops(SYM)[0].id, "19.5", qty=2)
    yield lambda: h.exit(19.98, 5)
    yield lambda: h.polls(1)


def s_kill3(h, full):
    h.opened()
    h.full = set(full)
    h.n = 0
    first = {"on": True}

    def part():
        if first["on"]:
            for x in h.r.b.working(SYM):
                if x.type in ("limit", "market"):
                    first["on"] = False
                    h.r.b.fill(x.id, "19.9", qty=4)
                    return
    h.r.clock.on_sleep.append(part)
    yield lambda: h.r.kill(3)
    yield lambda: h.polls(4)


SCN = {f.__name__: f for f in (s_raise_exit, s_entry, s_stop_part, s_kill3)}
FULL = [(), ("trade",), ("journal",), ("trade", "journal", "latch", "disarm")]


def run(tmp, mp, scn, full, k):
    h = H(tmp, mp, lax=LAX)
    h.died_at = None
    g = SCN[scn](h, full)
    armed = False
    err = ""
    try:
        for i, step in enumerate(g):
            if not armed:
                h.k, armed = (h.n + k), True
            try:
                step()
            except Died:
                break
            except (AssertionError, IndexError, StopIteration):
                pass  # the double refuses a fill that cannot be
    except Died:
        pass
    n = h.n
    h.k = None
    if h.died_at is None and k is not None:
        done = True
    else:
        done = False
    h.full = set()
    if OTHERS:
        h.r.b.pos.setdefault(SYM, [0, Decimal(20), AssetClass.STOCK])[0] += OTHERS
    try:
        h.restart(0)
        h.polls(14, 10.0)
        h.r.fill_sells_when_sleeping(SYM)
        h.r.fill_sells_when_sleeping(SYM, "market", "19.8")
        if h.r.b.pos.get(SYM):
            h.r.kill(3)
        h.polls(10)
        h.polls(16, 10.0)
    except Exception as e:  # noqa: BLE001
        err = repr(e)[:80]
    d = list(h.ledger_of().values())
    d = d[0] if d else dict(bought=0, sold=0)
    sig = []
    if err:
        sig.append("RAISED " + err)
    if d["sold"] > d["bought"]:
        sig.append("OVERSOLD")
    if d["sold"] < d["bought"]:
        sig.append("NOT CLOSED")
    if any("OVER HELD" in v for v in h.viol):
        sig.append("ORDERS OVER HELD")
    w = max(h.worst.values(), default=0)
    if w > 140:
        sig.append("BARE>140s")
    return done, h.died_at, sig, w, d


@pytest.mark.parametrize("full", FULL, ids=lambda f: "+".join(f) or "room")
@pytest.mark.parametrize("scn", list(SCN))
def test_sweep(tmp_path, scn, full):
    out, k, runs = collections.defaultdict(list), 1, 0
    top = 0.0
    while k < 400:
        with pytest.MonkeyPatch.context() as mp:
            p = tmp_path / str(k)
            p.mkdir()
            done, at, sig, w, d = run(p, mp, scn, full, k)
        runs += 1
        top = max(top, w)
        for s in sig:
            out[s].append((k, at, d["bought"], d["sold"], round(w)))
        if done:
            break
        k += STEP
    print(f"\nSWEEP {scn} full={full} lax={LAX} others={OTHERS} runs={runs} longest_bare={top:.0f}")
    for s, v in out.items():
        print(f"   {s}: {len(v)} of {runs}: {v[:6]}")
