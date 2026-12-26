"""random_lost.py <broker> <seed>...: nights with one contract; for every sell the service itself sends: when, how the call ended, and
how long the trade then had no stop at the broker. One line a night. The same question on two versions, so the calls need not match."""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]
import random_nights  # noqa: E402

os.environ["S4_TRACE"] = "0,520"
ONLY = os.environ.get("S4_ONLY")  # one fault a night and no other: the service's first own sell is lost this way
gone: list[str] = []
if ONLY:
    import probe_s4_net

    def only(kind: str, key: str) -> str | None:
        if kind == "place" and re.search(r"-[xf]\d+$", key) and (not gone or key in gone):
            gone.append(key)
            return ONLY
        return None

    probe_s4_net.NetRig.fault = property(lambda self: only, lambda self, v: None)  # type: ignore[assignment,method-assign]
SELL = re.compile(r"^([\d.]+) CALL place (?:\S+-)?([xf]\d+) (\S+)")
for seed in sys.argv[2:]:
    said = io.StringIO()
    gone.clear()
    with contextlib.redirect_stdout(said):
        o = random_nights.night(int(seed), Path(tempfile.mkdtemp()), sys.argv[1] == "lax")
    if ONLY and (o["n"] != 1 or list(o["qty"].values()) != [1] or o["crashes"]):
        continue
    sells = []
    for line in said.getvalue().splitlines():
        if m := SELL.match(line):
            t = float(m[1])
            gap = max([e[1] + e[2] - t for e in o["eps"] if e[1] - 6 <= t <= e[1] + e[2]] or [0])
            sells.append([t, m[2], m[3], round(gap, 1)])
    wanted = sum(" NOTE " in x and "EXIT" in x for x in said.getvalue().splitlines())
    print("LOST", json.dumps([int(seed), sells, max([e[2] for e in o["eps"]] or [0]), wanted, bool(o["over"])]), flush=True)
