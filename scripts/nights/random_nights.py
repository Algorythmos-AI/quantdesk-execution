"""Random nights over the real adapter, one process: tests/random_nights.py <first seed> <how many> <strict|lax> <file>.
One json line a night, written as it ends. The same seed gives the same night only with PYTHONHASHSEED=0: the order of
a set can change which order goes first."""

from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]
os.environ.pop("S4_TRACE", None)

from probe_s4_fuzz import night  # noqa: E402


def _blocked(*_a: object, **_k: object) -> None:
    raise RuntimeError("network access is blocked in tests")


def main(first: int, many: int, broker: str, out: str) -> int:
    assert broker in ("strict", "lax"), broker
    assert os.environ.get("PYTHONHASHSEED") == "0", "set PYTHONHASHSEED=0"
    socket.socket.connect = socket.create_connection = socket.getaddrinfo = _blocked  # type: ignore[assignment]
    began, over, raised, longest, stops, one, short = time.time(), [], [], (0.0, -1), 0, (0.0, -1), []
    with open(out, "w") as fh:
        for seed in range(first, first + many):
            d = Path(tempfile.mkdtemp(prefix="night-"))
            try:
                o = night(seed, d, broker == "lax")
            finally:
                shutil.rmtree(d, ignore_errors=True)
            fh.write(json.dumps({**o, "broker": broker}) + "\n")
            fh.flush()
            if o["over"] or o["short"]:
                over.append(seed)
            if o["raise"]:
                raised.append(seed)
            stops += o["stop_fills"]
            if o["short"]:
                short.append(seed)
            if o["n"] == 1 and list(o["qty"].values()) == [1]:
                one = max([one, *((e[2], seed) for e in o["eps"])])
            longest = max([longest, *((e[2], seed) for e in o["eps"])])
    print(
        f"NIGHTS {many} from {first} {broker} in {time.time() - began:.0f} s; oversold {over}; raised {raised}; longest {longest}; "
        f"stops filled {stops}; ended short {short}; longest with one trade of one contract {one}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]))
