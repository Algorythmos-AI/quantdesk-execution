"""The random nights with a broker whose ANSWER to a sell often says already what it filled: whole, or a part and the rest
ended or working, now and then without a price. tests/random_filled.py <first seed> <how many> <strict|lax> <file>.
A night's line has `told`: how many sells were answered so. S4_FILLED: the chance (0.6)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]

import httpx  # noqa: E402
import random_nights  # noqa: E402
from probe_s4_net import NetRig, h  # noqa: E402

CHANCE = float(os.environ.get("S4_FILLED", "0.6"))
seed_now, told = [0], []  # type: ignore[var-annotated]
place = NetRig._place


def new_place(self: Any, body: dict[str, Any]) -> httpx.Response:
    a = place(self, body)
    if a.status_code != 200 or body["side"] != "sell" or body["type"] not in ("limit", "market"):
        return a
    x = h("answer", seed_now[0], len(told))
    r = self.b.orders[self.b.by_cid[body["client_order_id"]]]
    if x.random() >= CHANCE or r.filled:
        told.append("new")
        return a
    n = x.choice([r.qty, r.qty, max(1, r.qty // 2)])
    self.b.fill(r.id, str(r.limit or "1.50"), n)
    end = n < r.qty and x.random() < 0.5
    if end:
        self.b._cancel_now(r)
    d = self.b.wire(r)
    if x.random() < 0.2:
        d = {**d, "filled_avg_price": None}
    told.append("part ended" if end else "whole" if n == r.qty else "part")
    return httpx.Response(200, json=d)


NetRig._place = new_place  # type: ignore[method-assign]
night = random_nights.night


def new_night(seed: int, tmp: Path, lax: bool = False) -> dict[str, Any]:
    seed_now[0] = seed
    told.clear()
    return {**night(seed, tmp, lax), "told": list(told)}


random_nights.night = new_night

if __name__ == "__main__":
    raise SystemExit(random_nights.main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]))
