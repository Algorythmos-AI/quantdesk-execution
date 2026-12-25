"""3: a fault or a loss disarms while files cannot be written; the process dies; it starts again with room, and the
arm source still serves the same arming. Is it armed, does an entry go out, is a page left?"""
import datetime as dt
import itertools
import pytest
from probe_sf_lib import *

FAULTS = ["journal", "skew", "day_loss", "mismatch", "unprotected"]
SETS = [(), ("journal",), ("disarm",), ("latch",), ("journal", "disarm"), ("journal", "latch"), ("latch", "disarm"),
        ("trade", "journal", "latch", "disarm")]


def test_grid(tmp_path):
    for i, (fault, full) in enumerate(itertools.product(FAULTS, SETS)):
        with pytest.MonkeyPatch.context() as mp:
            p = tmp_path / str(i)
            p.mkdir()
            h = H(p, mp)
            r = h.r
            h.opened()
            assert r.gw.arming is not None
            h.full = set(full)
            if fault == "journal":
                h.full |= {"journal"}
                try:
                    h.exit(25.0, 10)  # something to journal
                except Exception:
                    pass
            elif fault == "skew":
                r.b.clock_skew = dt.timedelta(seconds=10)
            elif fault == "day_loss":
                r.b.equity -= 900
            elif fault == "mismatch":
                r.b.pos["ZZZ"] = [5, Decimal(3), AssetClass.STOCK]
            elif fault == "unprotected":
                r.b.refuse_all_sells = True
                for o in r.b.resting_stops(SYM):
                    o.status = "canceled"
            h.polls(40)
            before = (r.gw.arming is not None, sorted(r.gw.disarmed))
            r.pages.clear()
            # what caused it is gone, the disk has room, and the process is a new one
            h.full = set()
            r.b.clock_skew = dt.timedelta(0)
            r.b.refuse_all_sells = False
            r.b.pos.pop("ZZZ", None)
            if fault == "day_loss":
                pass
            h.restart(125)
            h.polls(4)
            doc = r.intent(symbol="NEW", limit=20.0, stop=19.0, qty=5)
            r.quotes.set("NEW", "19.99", "20.01")
            res = r.submit(doc)
            st = r.gw.status() if hasattr(r.gw, "status") else {}
            print(f"GRID {fault:12} full={'+'.join(full) or 'room':28} before={before} "
                  f"after armed={r.gw.arming is not None} disarmed={sorted(r.gw.disarmed)} entry={res.status} {res.codes[:4]}")


def test_restart_with_loss_then_flat(tmp_path, monkeypatch):
    """Unarmed after a restart, a trade of ours ends with a loss over the day limit between two polls: is the latch
    ever tripped, and does the next arming go through?"""
    h = H(tmp_path, monkeypatch)
    r = h.r
    h.opened()
    r.arm_record = None
    h.restart(125)
    h.polls(3)
    print("armed", r.gw.arming is not None)
    r.b.equity -= 900
    r.b.fill(r.b.resting_stops(SYM)[0].id, "10.0")
    h.polls(5)
    print("latches", [p.name for p in (r.data / "latches").glob("*")] if (r.data / "latches").exists() else None)
    r.arm_record = r.arm_doc()
    h.polls(3)
    doc = r.intent(symbol="NEW", limit=20.0, stop=19.0, qty=5)
    r.quotes.set("NEW", "19.99", "20.01")
    res = r.submit(doc)
    print("RESULT armed", r.gw.arming is not None, "refused", r.gw.arm_refused, "entry", res.status, res.codes)
    print("latches", [p.name for p in (r.data / "latches").glob("*")] if (r.data / "latches").exists() else None)
