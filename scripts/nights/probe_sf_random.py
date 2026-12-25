"""Seeded random run: opens, raises, exits, kills, part fills, faults on sends, cancels, lookups and lists, disk faults,
crashes at a random event, restarts. SF_SEEDS=a-b, SF_LAX. Each seed ends with room, a clean broker and kill 3."""
import os, random, collections
import pytest
from probe_sf_lib import *
from quantdesk_core.kill import KillError

LAX = os.environ.get("SF_LAX", "0") == "1"
A, B = (int(x) for x in os.environ.get("SF_SEEDS", "0-40").split("-"))
LISTS = os.environ.get("SF_LISTS", "1") == "1"  # 0: order lists are never stale (hidden) nor cut short
ALLDISK = ("trade", "journal", "latch", "disarm")


def one(tmp, mp, seed):
    rnd = random.Random(seed)
    h = H(tmp, mp, lax=LAX)
    r, b = h.r, h.r.b
    flaky = {"p": 0.0, "list": 0.0}
    for name in ("get", "get_by_client_id", "cancel", "open_orders", "orders_since"):
        real = getattr(b, name)

        def w(*a, _r=real, _n=name, **k):
            p = flaky["list"] if _n in ("open_orders", "orders_since") else flaky["p"]
            if rnd.random() < p:
                raise TransportError(rnd.choice(["HTTP 408", "HTTP 429", "HTTP 503", "timeout"]))
            return _r(*a, **k)
        setattr(b, name, w)
    log = []
    try:
        t = h.opened()
        if rnd.random() < 0.4:
            b.pos[SYM][0] += 10
        r.quotes.set(SYM, "19.99", "20.01")
        for _ in range(rnd.randint(5, 14)):
            act = rnd.choice("disk disk room crash raise exit kill2 kill0 fillstop fillsell place flaky calm hide poll poll restart".split())
            log.append(act)
            try:
                if act == "disk":
                    h.full = set(rnd.sample(ALLDISK, rnd.randint(1, 4)))
                elif act == "room":
                    h.full = set()
                elif act == "crash":
                    h.k = h.n + rnd.randint(1, 25)
                elif act == "raise":
                    r.submit(r.intent("protect", stop=rnd.choice([19.3, 19.5, 19.7]), reason="TRAIL"))
                elif act == "exit":
                    held = max(t.held, 1)
                    h.exit(rnd.choice([19.97, 19.98]), rnd.choice([held, 10]))
                elif act in ("kill2", "kill0"):
                    r.kill(2 if act == "kill2" else 1)
                elif act in ("fillstop", "fillsell"):
                    xs = [o for o in b.working(SYM) if o.status != "held" and o.type.startswith("stop") == (act == "fillstop")]
                    if xs:
                        b.fill(xs[0].id, "19.0", qty=rnd.randint(1, 6))
                elif act == "place":
                    b.fail_next_place = rnd.choice(["never_arrived", "lost_response", "5xx", "429_placed", "403_placed"])
                elif act == "flaky":
                    flaky["p"], flaky["list"] = rnd.choice([0.2, 0.6]), (rnd.choice([0, 0.5]) if LISTS else 0)
                elif act == "calm":
                    flaky["p"] = flaky["list"] = 0.0
                elif act == "hide" and LISTS:
                    b.hide_new = True
                elif act == "restart":
                    raise Died
                h.polls(rnd.randint(1, 4), rnd.choice([2.0, 2.0, 5.0]))
            except (AssertionError, KillError):
                pass
            except Died:
                log.append("DIED")
                h.k = None
                if rnd.random() < 0.6:
                    h.full = set()
                h.restart(rnd.choice([0, 0, 30, 125]))
                h.polls(rnd.randint(1, 3), rnd.choice([2.0, 20.0]))
    except AssertionError:
        pass
    h.k, h.full = None, set()
    flaky["p"] = flaky["list"] = 0.0
    b.hide_new, b.fail_next_place = False, None
    for o in b.orders.values():
        o.hidden = False
    h.restart(0)
    h.polls(14, 10.0)
    r.fill_sells_when_sleeping(SYM)
    r.fill_sells_when_sleeping(SYM, "market", "19.8")
    r.kill(3)
    h.polls(8)
    h.polls(16, 10.0)
    d = next(iter(h.ledger_of().values()))
    sig = []
    if d["sold"] > d["bought"]:
        sig.append("OVERSOLD")
    if d["sold"] < d["bought"]:
        sig.append("NOT CLOSED")
    if any("OVER HELD" in v for v in h.viol):
        sig.append("ORDERS OVER HELD")
    if max(h.worst.values(), default=0) > 140:
        sig.append("BARE>140s")
    return sig, d, log, h


def test_random(tmp_path):
    c, ex = collections.Counter(), collections.defaultdict(list)
    for seed in range(A, B):
        with pytest.MonkeyPatch.context() as mp:
            p = tmp_path / str(seed)
            p.mkdir()
            try:
                sig, d, log, h = one(p, mp, seed)
            except Exception as e:  # noqa: BLE001
                sig, d, log = ["RAISED " + repr(e)[:90]], {}, []
        for s in sig:
            c[s] += 1
            ex[s].append(seed)
    print(f"\nRANDOM lax={LAX} lists={LISTS} seeds={A}-{B}", dict(c))
    for s, v in ex.items():
        print("   ", s, v[:30])


@pytest.mark.parametrize("seed", [int(x) for x in os.environ.get("SF_ONE", "113").split(",")])
def test_one(tmp_path, monkeypatch, seed):
    sig, d, log, h = one(tmp_path, monkeypatch, seed)
    print("\nSEED", seed, sig, d, log)
    h.show("end")
    print("  tries", h.tries)
    print("  pages", collections.Counter(h.r.pages))
    print("  bare from/to", h.bare_log)
