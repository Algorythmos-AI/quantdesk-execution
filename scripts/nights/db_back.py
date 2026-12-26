"""db_back.py <kill|end> <lands>: the store is lost until the database rule has begun (or 52 s), comes back, 30 s later kill 3 or the
session's end is due, and a stop's cancel lands late. When is the contract sold? One contract."""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]
import datetime as dt  # noqa: E402

import db_slow  # noqa: E402

lands = sys.argv[2]

for land in map(float, lands.split(",")):
    for lax in (False, True):
        for wait in (0, 30, 100):
            s = db_slow.Slow(Path(tempfile.mkdtemp()))
            s.r.b.holds_lots_back = not lax
            s.lose()
            while s.age < 52 and not s.sent("cancel", "stop"):
                s.poll()
            s.store.down = False
            t0 = s.r.clock().timestamp()
            while s.r.clock().timestamp() < t0 + wait:
                s.poll()
            s.log.clear()
            s.bare, s.over, s._at = 0.0, 0, None
            s.land_s, s.sells_fill = land, True
            t0 = s.r.clock().timestamp()
            if sys.argv[1] == "kill":
                s.r.kill(3)
            else:
                s.r.gw._close_at = lambda s=s: s.r.clock() + dt.timedelta(minutes=1)
            while s.sold is None and s.r.clock().timestamp() < t0 + 600:
                s.poll()
            took = round(s.r.clock().timestamp() - t0)
            print(f"{sys.argv[1]:5} {wait:3} s after the store is back, lands {land:3.0f} {'lax' if lax else 'strict':6} "
                  + (f"SOLD after {took} s" if s.sold is not None else f"NOT SOLD in 600 s, stop rests {s.stop_rests()}")
                  + f" | bare {s.bare:.0f} over {s.over} new stops {len(s.sent('place', 'stop'))} sells {len(s.sent('place', 'limit'))}", flush=True)
