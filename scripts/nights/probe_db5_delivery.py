"""The owner's request to sell a delivery, asked at one moment of an outage of the lease store.

probe_db5_delivery.py [<every nth scene>]: one line a scene. Is the request, when the outage ends and 150 s later, carried out, still waiting, or marked as
acted on with nothing sold; does a stop rest for every share at the end of the outage and at the very end; and what is
the longest time in which some of the shares had neither a stop nor a sell. Lines that matter begin with `!`."""

import collections
import itertools
import sys
import tempfile
from pathlib import Path

import quantdesk_execution
from unit.test_database_lost_delivery import SHARES, Delivered

print(quantdesk_execution.__file__, flush=True)
CALLS = ("account", "open_orders", "positions", "position", "clock", "get", "get_by_client_id", "place", "cancel")


def scene(at, fills, late, free, trades):
    how, late_s = late
    s = Delivered(Path(tempfile.mkdtemp()), trades, 0)
    s.sells_fill = fills
    since, worst, over = [None], [0.0], [0]

    def look():
        now = s.r.clock().timestamp()
        out = sum(x.qty - x.filled for x in s.r.b.working(SHARES) if x.side == "sell")
        held = s.r.b.held_qty(SHARES)
        over[0] += out > held
        if since[0] is not None:
            worst[0] = max(worst[0], now - since[0])
        since[0] = (since[0] if since[0] is not None else now) if held > out else None

    for name in CALLS:
        real = getattr(s.r.b, name, None)
        if real is None:
            continue

        def call(*a, _real=real, **k):
            look()
            try:
                return _real(*a, **k)
            finally:
                look()

        setattr(s.r.b, name, call)
    s.r.clock.on_sleep.append(look)
    s.lose()
    s.run(at)
    if how == "answers":  # the broker's answer to a cancel takes that long
        s.call_s = lambda _age, name: late_s if name == "cancel" else 0.1
    elif how == "lands":  # it answers at once, and the order ends that much later
        s.land_s = late_s
    s.r.close_requests = [
        {"seq": 41, "hash": "h", "engine": "execution", "symbol_ref": "dlv-20261203-0001", "qty": 100, "ts": "x"}
    ]
    if free is not None:
        s.use_up(leave=free)
    s.run(108)
    look()
    acted, held, stop = s.r.gw._close_seq == 41, s.r.b.held_qty(SHARES), s.shares_stop()
    out = sum(x.qty - x.filled for x in s.r.b.working(SHARES) if x.side == "sell")
    in_outage = worst[0]
    s.store.down, s.sells_fill = False, True
    s.run_for(150)
    look()
    end_held, end_stop = s.r.b.held_qty(SHARES), s.shares_stop()
    later = "sold" if not end_held else "acted on, unsold" if s.r.gw._close_seq == 41 else "waits"
    what = "sold" if not held else "acted on, unsold" if acted else "waits"
    bad = (held and stop < held) or (end_held and end_stop < end_held) or over[0]
    pages = sorted({p for p in s.r.pages if "NO_STOP" in p or "FAILED" in p})
    print(
        "!" if bad else " ",
        f"at {at} fills {fills} cancel {how} {late_s} s free {free} trades {trades}: {what}; end of outage held {held} stop"
        f" {stop} out {out}; at the end {later}, held {end_held} stop {end_stop}; bare {in_outage:.1f} s, in all {worst[0]:.1f} s;"
        f" over {over[0]} {pages}",
        flush=True,
    )
    return f"{what} / {later}", bool(bad), worst[0]


step = int(sys.argv[1]) if len(sys.argv) > 1 else 1
LATE = (("answers", 0.1), ("answers", 4.0), ("answers", 8.0), ("lands", 3.0), ("lands", 8.0), ("lands", 30.0))
scenes = list(itertools.product(range(4, 109, 4), (True, False), LATE, (None, 0, 6, 12), (0, 2)))
seen, bares, errors = collections.Counter(), collections.defaultdict(float), 0
for x in scenes[::step]:
    try:
        what, bad, bare = scene(*x)
    except Exception as e:  # noqa: BLE001
        errors += 1
        print("! ERR", x, type(e).__name__, str(e)[:120], flush=True)
        continue
    seen[what, "BAD" if bad else "good"] += 1
    bares[what] = max(bares[what], bare)
print("SUMMARY", dict(seen), "longest bare", {k: round(v, 1) for k, v in bares.items()}, "errors", errors, flush=True)
