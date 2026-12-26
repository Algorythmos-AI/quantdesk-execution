"""db_facts.py slow <read s,..> <before s,..>: one broker read with no answer that ends so long before the store is lost for good. Does the
database rule still sell? db_facts.py back <lands s,..> <outage s,..>: nobody presses anything, a stop's cancel that lands late, the store away for
so long: is the stop lost, and when does one rest again? One contract."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
import db_slow  # noqa: E402

from quantdesk_execution.broker.base import TransportError  # noqa: E402


def new(lax: bool) -> db_slow.Slow:
    s = db_slow.Slow(Path(tempfile.mkdtemp()))
    s.r.b.holds_lots_back, s.sells_fill = not lax, True
    return s


def now(s: db_slow.Slow) -> float:
    return s.r.clock().timestamp()


def slow(read_s: float, before: float, lax: bool) -> None:
    s, real, hit = new(lax), None, []
    s.lose()
    s.store.down = False
    real = s.r.b.positions

    def dead(*a, **k):
        if hit:
            return real(*a, **k)
        s.r.clock.t += db_slow.dt.timedelta(seconds=read_s)
        hit.append(now(s))
        raise TransportError("no answer")

    s.r.b.positions = dead
    while not hit or now(s) < hit[0] + before:
        s.poll()
    s.store.down, s.sold = True, None
    s.r.pages.clear()
    s.log.clear()
    cut = None
    pages = {}
    while s.sold is None and s.age < 900:
        s.poll()
        if cut is None and s.age >= 45:
            cut = round(s.r.gw.oms.s.outage.cut_off_s(), 1)
        for p in s.r.pages:
            pages.setdefault(p, round(s.age))
    rings = sorted((v, k) for k, v in pages.items() if db_slow.RINGS is None or k in db_slow.RINGS)
    print(f"read {read_s:4.0f} s, {before:4.0f} s before the loss {'lax' if lax else 'strict':6} "
          f"{'SOLD at ' + str(s.sold) if s.sold is not None else 'NOT SOLD, stop rests ' + str(s.stop_rests())} | cut-off at 45 s: {cut} bare {s.bare:.0f} "
          f"over {s.over} | rings {rings[:5]}", flush=True)


def back(land: float, away: float, lax: bool) -> None:
    s = new(lax)
    s.lose()
    s.land_s = land
    while s.age < away:
        s.poll()
    rests, bare = s.stop_rests(), s.bare
    s.store.down = False
    t0, again = now(s), None
    while now(s) < t0 + 300 and again is None and s.sold is None:
        s.poll()
        if s.stop_rests():
            again = round(now(s) - t0, 1)
    print(f"lands {land:3.0f}, store away {away:4.0f} s {'lax' if lax else 'strict':6} stop at the end of the outage {rests}, bare until then {bare:.0f} | "
          f"after its return: a stop rests after {again} s, sold {s.sold}, over {s.over}", flush=True)


for a in sys.argv[2].split(","):
    for b in sys.argv[3].split(","):
        for lax in (False, True):
            try:
                (slow if sys.argv[1] == "slow" else back)(float(a), float(b), lax)
            except Exception as e:  # noqa: BLE001
                print(a, b, lax, "ERROR", type(e).__name__, str(e)[:200], flush=True)
