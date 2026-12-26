"""filled_two.py [one|two]: filled_answer.py (one closer), and the cells with TWO closers due in one poll (two). No argument: both.
Needs db_slow.py and dbsim.py beside it. The last line counts the cells with more on sale than held, a false shortfall page or an error.
The broker's ANSWER to our sell already says filled. Does a new stop go out with nothing held? One contract.
Columns: store ok or lost, who closes, how late a stop's cancel lands."""
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
import db_slow  # noqa: E402
import dbsim  # noqa: E402

OCC = db_slow.OCC
if os.environ.get("FA_CURE") == "1":  # measurement only: what the answer said is booked before a stop is thought of
    from quantdesk_execution.risk.database_lost import DatabaseLost

    was_rest = DatabaseLost._rest_bare

    def rest(self, t):
        self.gw.oms._book_known(t)
        if t.held > 0:
            was_rest(self, t)

    DatabaseLost._rest_bare = rest


def go(store: str, who: str, land: float, lax: bool, filled: bool) -> str:
    s = db_slow.Slow(Path(tempfile.mkdtemp()))
    b = s.r.b
    b.holds_lots_back = not lax
    was = b.place

    def place(req):
        out = was(req)
        if req.type in ("limit", "market") and req.side == "sell" and req.symbol == OCC:
            b.fill(req.client_order_id, str(req.limit_price or "1.90"))
            if filled:
                return b.get(out.id)
        return out

    s.lose()
    b.place = place
    s.store.down = store != "ok"
    s.land_s = land
    s.over = 0
    t0 = s.r.clock().timestamp()
    due, done, bad, first = 10.0, False, 0.0, None
    while s.r.clock().timestamp() < t0 + 200:
        at = s.r.clock().timestamp() - t0
        if who != "rule" and not done and at >= due:
            done = True
            if who == "kill":
                s.r.kill(3)
            elif who == "end":
                s.r.gw._close_at = lambda: s.r.clock() + dt.timedelta(minutes=1)
            else:
                s.r.submit(s.r.exit_for(s.doc)) if hasattr(s.r, "exit_for") else s.r.gw.oms.flatten_isolated(
                    s.t, "FLATTEN", s.r.gw.positions, s.r.gw.open_orders)
        s.poll()
        held = b.held_qty(OCC)
        out = sum(x.qty - x.filled for x in b.working(OCC) if x.side == "sell")
        if out > max(held, 0):
            bad += 2
            first = first if first is not None else round(s.r.clock().timestamp() - t0)
    n = len(s.sent("place", "stop"))
    return (f"store {store:4} {who:5} lands {land:4.0f} {'lax' if lax else 'strict':6} answer {'filled' if filled else 'new':6} | sold {s.sold} over {s.over} "
            f"first at {first} for about {bad:.0f} s | stops sent {n} sells {len(s.sent('place', 'limit'))} held at the end {b.held_qty(OCC)}")


def two(store: str, pair: str, land: float, lax: bool, answer: str) -> tuple[bool, str]:
    """answer: new, filled, noprice (filled, its price told 20 s later), part (two lots, one filled, the order ended)."""
    other = pair.endswith("*")  # a second engine's trade of one lot of the same contract; the kill is of the first alone
    b_lots = 2 if answer == "part" else 1
    dbsim.Sim.__init__.__kwdefaults__["lots"] = b_lots
    try:
        s = db_slow.Slow(Path(tempfile.mkdtemp()))
    finally:
        dbsim.Sim.__init__.__kwdefaults__["lots"] = 1
    b, gw, clock = s.r.b, s.r.gw, s.r.clock
    b.holds_lots_back = not lax
    t2 = None
    if other:
        doc = s.r.intent(engine="gap_hunter", option=True, qty=1, limit=2.0, stop=1.5, max_loss=500)
        seen = b.pos.pop(OCC)  # both entries were taken before the fill of either was seen
        res = s.r.submit(doc)
        b.pos[OCC] = seen
        if res.status != "accepted":
            return True, f"{pair}: no second trade: {res.codes}"
        t2 = s.r.trade(doc)
        b.fill(t2.entry_cid, "2.00")
        s.poll()
    was, tell = b.place, []

    def place(req):
        out = was(req)
        if req.type not in ("limit", "market") or req.side != "sell" or req.symbol != OCC:
            return out
        rec = b.orders[out.id]
        first = len(s.sent("place", "limit")) == 1
        b.fill(req.client_order_id, str(req.limit_price or "1.90"), 1 if answer == "part" and first else None)
        if answer == "part" and first:
            rec.status = "canceled"
        if answer == "new":
            return out
        price = rec.avg
        if answer == "noprice":
            rec.avg = None
            tell.append((clock().timestamp() + 20, rec, price))
        return b.view(rec)

    s.lose()
    b.place = place
    s.store.down = store != "ok"
    s.land_s = land
    s.over = 0
    t0 = clock().timestamp()
    while clock().timestamp() < t0 + 10:
        s.poll()
    s.r.pages.clear()
    if "end" in pair:
        gw._close_at = lambda: clock() + dt.timedelta(minutes=1)
    if "expiry" in pair:
        gw._is_expiry = lambda _symbol: True
    if "exit" in pair:
        lots = s.t.held
        s.r.submit(s.r.intent("exit", engine="options_clone", option=True, qty=lots, limit=1.9, stop=None, reason="TARGET"))
    if "kill" in pair:
        s.r.kill(3, "options_clone" if other else None)
    end = clock().timestamp() + 100
    while clock().timestamp() < end:
        for x in [x for x in tell if x[0] <= clock().timestamp()]:
            x[1].avg = x[2]
            tell.remove(x)
        s.poll()
    held = b.held_qty(OCC)
    short = sorted({p for p in s.r.pages if "SHORTFALL" in p and "_T" not in p})
    booked = s.t.held + (t2.held if t2 is not None else 0)
    bad = s.over > 0 or bool(short) or held < 0 or booked != held
    return bad, (
        f"store {store:4} {pair:11} lands {land:4.0f} {'lax' if lax else 'strict':6} answer {answer:7} | over {s.over} | "
        f"stops sent {len(s.sent('place', 'stop'))} sells {len(s.sent('place', 'limit'))} | held {held} booked {booked} | "
        f"{s.t.state} {s.t.exit_reason} | {' '.join(short) or 'no shortfall page'}{'  <-- BAD' if bad else ''}"
    )


def one_closer() -> None:
    for store in ("ok", "lost"):
        for who in ("rule", "kill", "end", "exit"):
            if (store, who) == ("ok", "rule"):
                continue
            for land in (0.0, 2.0, 8.0, 16.0):
                for lax in (True, False):
                    for filled in (True, False):
                        try:
                            print(go(store, who, land, lax, filled), flush=True)
                        except Exception as e:  # noqa: BLE001
                            print(store, who, land, lax, filled, "ERROR", type(e).__name__, str(e)[:160], flush=True)


def two_closers() -> None:
    cells = wrong = 0
    for store in ("ok", "lost"):
        for pair in ("kill+end", "end+expiry", "exit+kill", "kill+end*"):
            for land in (0.0, 16.0):
                for lax in (True, False):
                    for answer in ("filled", "noprice", "part", "new"):
                        if answer == "part" and pair.endswith("*"):
                            continue
                        cells += 1
                        try:
                            bad, line = two(store, pair, land, lax, answer)
                        except Exception as e:  # noqa: BLE001
                            bad, line = True, f"{store} {pair} {land} {lax} {answer} ERROR {type(e).__name__} {str(e)[:160]}"
                        wrong += bad
                        print(line, flush=True)
    print(f"two closers: {cells} cells, {wrong} bad", flush=True)


what = sys.argv[1] if len(sys.argv) > 1 else "all"
if what in ("one", "all"):
    one_closer()
if what in ("two", "all"):
    two_closers()
