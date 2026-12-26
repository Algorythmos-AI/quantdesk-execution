"""random_shift.py: nine one-contract nights and two more, the entry moved by 0, 1, 2, 3 and 5 s against the faults: one line each."""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]
import probe_s4_fuzz as f  # noqa: E402

SEEDS = [(s, "strict", 0.006, "") for s in (31088, 31047, 30442, 30404, 30336, 30880)]
SEEDS += [(60594, "strict", 0.05, "late")] + [(s, "lax", 0.05, "late") for s in (50039, 50573, 51306)]
for seed, broker, stops, late in SEEDS:
    for shift in (0, 1, 2, 3, 5, 7, 11):
        f.STOPS = stops
        os.environ.update(S4_SHIFT=str(shift), S4_ARRIVES=late)
        o = f.night(seed, Path(tempfile.mkdtemp()), broker == "lax")
        rang = [p for p in o["pages"] if p in ("NO_KNOWN_STOP", "FLATTEN_NOT_FLAT", "NO_STOP_ORDER_UNKNOWN")]
        print("SHIFT", json.dumps([seed, shift, max([e[2] for e in o["eps"]] or [0]), bool(o["over"]), o["short"], rang]), flush=True)
