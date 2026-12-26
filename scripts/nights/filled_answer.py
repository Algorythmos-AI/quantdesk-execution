"""filled_answer.py: the broker's ANSWER to our sell already says filled. Does a new stop go out with nothing held? One contract.
Columns: store ok or lost, who closes, how late a stop's cancel lands."""
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
import db_slow  # noqa: E402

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
