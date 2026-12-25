"""Question 1, the early return itself: x0 (4) beside a stop of 6, with a third sell x1 (4) that is this process's own or
found late too, and fills of any of them in any order, booked or not. Counts the early returns and the seconds over held."""
import collections, os, random
from probe_sf_lib import *
from probe_sf_fx_sum import lost_partial


def watch(h):
    st = {"early": 0, "over": 0.0, "last": h.r.clock(), "on": False}
    cls = type(h.r.oms)
    if hasattr(cls, "_settle_shown"):
        real = cls._settle_shown

        def settle(self, leg):
            asked = leg.broker_id in self.s.cancel_asked
            real(self, leg)
            t = self.trades[leg.intent_id]
            if (t.active and leg.kind != "protect" and leg.cid in self._shown_late and not leg.terminal
                    and not asked and leg.broker_id not in self.s.cancel_asked and t.state not in ("entering", "absent")):
                st["early"] += 1
        h.mp.setattr(cls, "_settle_shown", settle)

    def tick():
        now = h.r.clock()
        d = list(h.ledger_of().values())[0]
        if st["on"] and d["stop"] + d["sell"] > max(d["bought"] - d["sold"], 0):
            st["over"] += (now - st["last"]).total_seconds()
        st["last"] = now
    h.r.clock.on_sleep.append(tick)
    return st


def one(tmp, mp, seed):
    g = random.Random(seed)
    lax, others = g.choice([(True, 0), (False, 10), (True, 10)])
    third = g.choice(["none", "own", "late"])
    h = H(tmp, mp, lax=lax)
    r = h.r
    if third == "none":                       # x0 and p0 are both found by the next start
        h.opened()
        h.full = {"journal", "trade"}
        on = {"x": True}

        def die():
            if on["x"] and [o for o in r.b.working(SYM) if o.type == "limit"]:
                on["x"] = False
                raise Died
        r.clock.on_sleep.append(die)
        try:
            h.exit(19.98, 4)
        except Died:
            pass
        r.b.pos[SYM][0] += others
        x0 = [o for o in r.b.working(SYM) if o.type == "limit"][0]
        h.full = set()
        h.restart(120)
        r.oms.cfg = type(r.oms.cfg)()
        st = watch(h)
    else:
        x0 = lost_partial(h, 4, others)
        r.oms.cfg = type(r.oms.cfg)()
        h.exit(19.99, 4)                      # refused: x0 has the id
        h.polls(1)
        if third == "late":
            h.full = {"journal", "trade"}
            on2 = {"x": True}

            def die2():
                if on2["x"] and any(o.cid.endswith("x1") for o in r.b.working(SYM)):
                    on2["x"] = False
                    raise Died
            r.clock.on_sleep.append(die2)
            try:
                h.exit(19.99, 4)
            except Died:
                pass
            h.full = set()
            h.restart(120)
            r.oms.cfg = type(r.oms.cfg)()
        else:
            h.exit(19.99, 4)
        st = watch(h)
    x0.hidden, x0.lag = False, 0
    d0 = dict(list(h.ledger_of().values())[0])
    out = [(o.cid[-2:], o.type, o.qty) for o in r.b.working(SYM) if o.status != "held"]
    budget = [10 - d0["sold"]]                # the broker fills at most what the trade still has, before the poll
    log = []

    def fill_some(p):
        for o in r.b.working(SYM):
            if o.status == "held" or g.random() > p:
                continue
            top = o.qty - o.filled - (1 if o is x0 and not st['on'] else 0)  # x0 filled whole before it is seen: the named limit
            n = min(g.randint(1, top), budget[0]) if top > 0 else 0
            if n > 0:
                r.b.fill(o.id, "19.98", qty=n)
                budget[0] -= n
                log.append((o.cid[-2:], n))
    fill_some(0.5)                            # not booked when x0 is first seen
    st["on"], st["last"] = True, r.clock()
    if g.random() < 0.5:
        st["mid"] = g.randint(1, 12)

        def mid():
            st["mid"] -= 1
            if st["mid"] == 0:
                fill_some(0.5)
        r.clock.on_sleep.append(mid)
    h.polls(3)
    fill_some(0.4)
    h.polls(6)
    over = st["over"]
    d = list(h.ledger_of().values())[0]
    held = d["bought"] - d["sold"]
    sig = []
    if d["stop"] + d["sell"] != held or h.T().held != held:
        sig.append(f"END on sale {d['stop'] + d['sell']} trade {h.T().held} held {held} {h.T().state}")
    return dict(lax=lax, others=others, third=third, out=out, fills=log, early=st["early"], over=over, sig=sig, h=h)


def test_branch(tmp_path):
    A, B = (int(x) for x in os.environ.get("SF_SEEDS", "0-120").split("-"))
    c, worst, bad = collections.Counter(), collections.defaultdict(float), []
    for seed in range(A, B):
        with pytest.MonkeyPatch.context() as mp:
            (tmp_path / str(seed)).mkdir()
            x = one(tmp_path / str(seed), mp, seed)
        k = x["third"]
        c[k + " runs"] += 1
        c[k + " runs with the early return"] += bool(x["early"])
        worst[k] = max(worst[k], x["over"])
        if x["sig"] or x["over"] > 6:
            bad.append((seed, k, x["lax"], x["others"], x["out"], x["fills"], x["early"], round(x["over"], 1), x["sig"]))
    print("\nBRANCH", dict(c), "longest seconds over held after x0 is shown", dict(worst))
    for b in bad[:14]:
        print("  BAD", b)


def test_show(tmp_path):
    for seed in [int(x) for x in os.environ.get("SF_ONE", "65").split(",")]:
        with pytest.MonkeyPatch.context() as mp:
            (tmp_path / str(seed)).mkdir()
            x = one(tmp_path / str(seed), mp, seed)
            h = x["h"]
            print("\nSHOW", seed, {k: v for k, v in x.items() if k != "h"})
            print("  orders", h.orders(), "shown_late", [c[-3:] for c in getattr(h.r.oms, "_shown_late", [])])
            print("  outbox", {c[-3:]: (str(v.state), v.filled_qty) for c, v in h.r.outbox.legs.items()})
            print("  sells", h.T().sells, h.notes(8))
            h.polls(60)
            print("  +120 s", h.orders()[-5:], h.T().state, sorted(set(h.r.pages))[-9:])
            for o in h.r.b.working(SYM):       # what is left on sale fills
                h.r.b.fill(o.id, "19.98")
            h.polls(3)
            d = list(h.ledger_of().values())[0]
            print("  LEFT OVER FILLS: bought", d["bought"], "sold", d["sold"], h.T().state)
