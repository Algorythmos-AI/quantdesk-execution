"""random_trace.py <broker> <seed> [<seed> ...]: each night with every call and note, for reading."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]
if os.environ.get("S4_PRICE"):
    import random_price  # noqa: F401
import random_nights  # noqa: E402

os.environ["S4_TRACE"] = "0,520"
for seed in sys.argv[2:]:
    print("SEED", seed, flush=True)
    o = random_nights.night(int(seed), Path(tempfile.mkdtemp()), sys.argv[1] == "lax")
    print("END", seed, o["eps"], o["over"], o["pages"], o.get("unpriced"), flush=True)
