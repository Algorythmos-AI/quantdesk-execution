"""db_slow.py <who> <lands>: one option contract under its stop, the lease store lost for good, a stop's cancel that lands late. When does
the service sell by itself? who: none (the database rule alone), kill10, kill60, end10, end60 (kill 3 or the session's end at that age)."""
import datetime as dt
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from dbsim import OCC, Sim  # noqa: E402

if os.environ.get("DB_CURE"):
    import db_cure  # noqa: F401

try:
    from quantdesk_execution.quiet import RINGS
except ImportError:
    RINGS = None
SPAN = 900.0


class Slow(Sim):
    def __init__(self, tmp: Path) -> None:
        self.due: dict[str, float] = {}
        self.over, self.bare, self.total, self._at, self._last, self.sold = 0, 0.0, 0.0, None, None, None
        super().__init__(tmp)

    def land(self) -> None:
        now, b = self.r.clock().timestamp(), self.r.b
        for _, oid in self._landing:
            self.due.setdefault(oid, now + self.land_s)
        self._landing = []
        for oid in [i for i, at in self.due.items() if at <= now]:
            del self.due[oid]
            if oid in {x.id for x in b.working(OCC)}:
                b._cancel_now(b.orders[oid])
        held, out = b.held_qty(OCC), sum(x.qty - x.filled for x in b.working(OCC) if x.side == "sell")
        self.over = max(self.over, out - max(held, 0))
        if held > out:
            self._at = self._at or now
            self.bare = max(self.bare, now - self._at)
        else:
            self._at = None
        if held <= 0 and self.sold is None and self.t is not None:
            self.sold = round(self.age, 1)


def go(who: str, land: float, lax: bool) -> None:
    s = Slow(Path(tempfile.mkdtemp()))
    s.r.b.holds_lots_back = not lax
    s.sells_fill = True
    s.lose()
    s.land_s = land
    s.r.pages.clear()
    seen: dict[str, float] = {}

    def on(until: float) -> None:
        while s.age < until and s.sold is None:
            s.poll()
            for p in s.r.pages:
                seen.setdefault(p, round(s.age))

    if who != "none":
        on(float(who.lstrip("kilend")))
        if who.startswith("kill"):
            s.r.kill(3)
        else:
            s.r.gw._close_at = lambda: s.r.clock() + dt.timedelta(minutes=1)
    on(SPAN)
    held, sold, rest = s.r.b.held_qty(OCC), s.sold, s.stop_rests()
    cancels, stops, sells = len(s.sent("cancel", "stop")), s.sent("place", "stop"), s.sent("place", "limit")
    back = None
    if sold is None:
        s.store.down = False
        t0 = s.r.clock().timestamp()
        while s.sold is None and s.r.clock().timestamp() < t0 + 300:
            s.poll()
        back = round(s.r.clock().timestamp() - t0) if s.sold is not None else "not in 300 s"
    rings = sorted((v, k) for k, v in seen.items() if RINGS is None or k in RINGS)
    print(
        f"{who:7} lands {land:4.0f} {'lax' if lax else 'strict':6} "
        + (f"SOLD at {sold}" if sold is not None else f"NOT SOLD in {SPAN:.0f} s, stop rests {rest}, after the store is back: {back} s")
        + f" | bare {s.bare:.0f} over {s.over} held {held} cancels {cancels} new stops {[round(x) for x in stops][:6]} sells {[round(x) for x in sells][:6]}"
        + f" | {'pages' if RINGS is None else 'rings'} {rings[:6]}",
        flush=True,
    )


if __name__ == "__main__":
    for lands in sys.argv[2].split(","):
        for lax in (False, True):
            try:
                go(sys.argv[1], float(lands), lax)
            except Exception as e:  # noqa: BLE001
                print(sys.argv[1], lands, lax, "ERROR", type(e).__name__, str(e)[:200], flush=True)
