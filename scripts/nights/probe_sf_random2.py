"""As probe_sf_random, but the buy itself is part filled at the start, its cancel is slow or not, and it goes on filling
or ends at any time, also while the service is down. SF_SEEDS=a-b, SF_LAX, SF_LISTS. One line a seed that is not clean."""
import os, random, collections
import pytest
from probe_sf_lib import *
from quantdesk_core.kill import KillError

LAX = os.environ.get("SF_LAX", "0") == "1"
A, B = (int(x) for x in os.environ.get("SF_SEEDS", "0-40").split("-"))
LISTS = os.environ.get("SF_LISTS", "1") == "1"  # 0: order lists are never stale (hidden) nor cut short
ALLDISK = ("trade", "journal", "latch", "disarm")


def more(rnd, b, cid, act):
    """The buy fills some more, or completely, or ends as it is. Nothing when it has ended."""
    o = next(x for x in b.orders.values() if x.cid == cid)
    if not statuses.can_fill(o.status):
        return
    if act == "buyends":
        type(b).cancel(b, o.id)  # the broker itself: not through the faults
        b.settle()
    else:
        left = o.qty - o.filled
        b.fill(cid, "20.00", qty=left if act == "buyall" else rnd.randint(1, left))


def one(tmp, mp, seed):
    rnd = random.Random(seed)
    h = H(tmp, mp, lax=LAX)
    r, b = h.r, h.r.b
    over = {"now": 0.0, "top": 0.0, "at": r.clock()}

    def beside():  # the longest seconds with more on sale than the trade's lots, in one piece
        x, now = next(iter(h.ledger_of().values()), None), r.clock()
        more_out = x is not None and x["stop"] + x["sell"] > max(x["bought"] - x["sold"], 0)
        over["now"] = over["now"] + (now - over["at"]).total_seconds() if more_out else 0.0
        over["top"], over["at"] = max(over["top"], over["now"]), now
    r.clock.on_sleep.append(beside)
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
        r.arm()
        r.quotes.set(SYM, "19.99", "20.01")
        doc = r.intent(qty=10)
        r.submit(doc)
        t = r.trade(doc)
        cid = t.entry_cid
        b.slow_cancel = rnd.random() < 0.7
        b.wash_trade = rnd.random() < 0.7
        b.fill(cid, "20.00", qty=rnd.randint(1, 9))
        h.polls(rnd.choice([0, 1, 3, 8, 12]))
        if rnd.random() < 0.4:
            b.pos[SYM][0] += 10
        r.quotes.set(SYM, "19.99", "20.01")
        for _ in range(rnd.randint(5, 14)):
            act = rnd.choice("disk disk room crash raise exit kill2 kill0 buy buy buyall buyends slow fast fillstop fillsell place flaky calm hide poll poll restart".split())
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
                elif act in ("buy", "buyall", "buyends"):
                    more(rnd, b, cid, act)
                elif act in ("slow", "fast"):
                    b.slow_cancel = act == "slow"
                    if act == "fast":
                        b.settle()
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
                if rnd.random() < 0.5:  # while it is down
                    log.append(down := rnd.choice(["buy", "buyall", "buyends"]))
                    more(rnd, b, cid, down)
                h.restart(rnd.choice([0, 0, 30, 125]))
                h.polls(rnd.randint(1, 3), rnd.choice([2.0, 20.0]))
    except AssertionError:
        pass
    h.k, h.full = None, set()
    flaky["p"] = flaky["list"] = 0.0
    b.hide_new, b.fail_next_place = False, None
    b.slow_cancel = False
    b.settle()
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
    sig = [] if h.T().filled_qty == d["bought"] else [f"BOOKED {h.T().filled_qty}"]
    if d["sold"] > d["bought"]:
        sig.append("OVERSOLD")
    if d["sold"] < d["bought"]:
        sig.append("NOT CLOSED")
    if any("OVER HELD" in v for v in h.viol):
        sig.append("ORDERS OVER HELD")
    if max(h.worst.values(), default=0) > 140:
        sig.append("BARE>140s")
    h.over = over
    return sig, d, log, h


def over_s(h):
    return round(h.over["top"], 1) if h is not None else "-"


def test_random(tmp_path):
    c, ex = collections.Counter(), collections.defaultdict(list)
    for seed in range(A, B):
        with pytest.MonkeyPatch.context() as mp:
            p = tmp_path / str(seed)
            p.mkdir()
            try:
                sig, d, log, h = one(p, mp, seed)
            except Exception as e:  # noqa: BLE001
                sig, d, log, h = ["RAISED " + repr(e)[:90]], {}, [], None
        if sig:
            print("SEED", seed, sig, "over", over_s(h), d, " ".join(log), flush=True)
        for s in sig:
            c[s] += 1
            ex[s].append(seed)
    print(f"\nRANDOM2 lax={LAX} lists={LISTS} seeds={A}-{B}", dict(c))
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
