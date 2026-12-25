"""S4g: one random night with its trace. tests/probe_s4g.py <seed> <strict|lax> <from s> <to s>. PYTHONHASHSEED=0."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]

from probe_s4_fuzz import night  # noqa: E402
from quantdesk_execution.gateway import Gateway  # noqa: E402

plain, seen = Gateway._closing_view, [None]


def closing(self: Any) -> None:
    before, tried = self._closing_at, getattr(self, "_closing_asked", None)
    seen[0] = seen[0] or self.monotonic()
    plain(self)
    if self._closing_at != before:
        print(f"CLOSING at clock {self.now().isoformat()} answered")
    elif not self._may_close() and self.oms.active():
        asked = getattr(self, "_closing_asked", None)
        print(f"CLOSING at clock {self.now().isoformat()} {'failed' if asked != tried or asked is None else 'NOT ASKED'}")


Gateway._closing_view = closing  # type: ignore[method-assign]
assert os.environ.get("PYTHONHASHSEED") == "0"
seed, broker, lo, hi = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
os.environ["S4_TRACE"] = f"{lo},{hi}"
d = Path(tempfile.mkdtemp(prefix="night-"))
try:
    o = night(seed, d, broker == "lax")
finally:
    shutil.rmtree(d, ignore_errors=True)
print("NIGHT", seed, broker, "over", o["over"], "tries", o["tries"], "bare", o["eps"], "pages", o["pages"])
