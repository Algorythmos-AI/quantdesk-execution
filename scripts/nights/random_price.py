"""The random nights with one fault more: a fill is told without its price for a while, and the positions still show what
was sold. tests/random_price.py <first seed> <how many> <strict|lax> <file>. S4_WHAT: price, positions, or both (default).
A night's line has `unpriced`: [the order's side, its type, seconds without a price or null, seconds of old positions]."""

from __future__ import annotations

import dataclasses
import datetime as dt
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests"), str(ROOT)]

import random_nights  # noqa: E402
from doubles.fake_broker import FakeBroker  # noqa: E402
from probe_s4_net import NetRig, h  # noqa: E402

WHAT = os.environ.get("S4_WHAT", "both")
PRICE = [0, 4, 10, 30, 60, None]
OLD = [0, 4, 10, 30, 60]
seed_now, told = [0], []  # type: ignore[var-annotated]
fill, wire, view, pos = FakeBroker.fill, FakeBroker.wire, FakeBroker.view, NetRig._pos


def new_fill(self: Any, ref: str, price: Any, qty: int | None = None) -> None:
    r = self.rec(ref)
    held = self.held_qty(r.symbol)
    fill(self, ref, price, qty)
    x = h("price", seed_now[0], len(told))
    p = x.choice(PRICE) if WHAT != "positions" else 0
    o = x.choice(OLD) if WHAT != "price" and r.side == "sell" else 0
    told.append([r.side, r.type, p, o])
    now = self.now()
    r.now, r.priced = self.now, now + dt.timedelta(seconds=p if p is not None else 10**7)
    if o:
        until, was = getattr(self, "old", {}).get(r.symbol, (now, 0))
        self.old = {**getattr(self, "old", {}), r.symbol: (max(until, now + dt.timedelta(seconds=o)), max(held, was if until > now else 0))}


def unpriced(r: Any) -> bool:
    return getattr(r, "priced", None) is not None and r.now() < r.priced


def new_wire(r: Any) -> dict[str, Any]:
    d = wire(r)
    return {**d, "filled_avg_price": None} if unpriced(r) else d


def new_view(self: Any, r: Any, nested: bool = False) -> Any:
    v = view(self, r, nested)
    return dataclasses.replace(v, filled_avg_price=None) if unpriced(r) else v


def new_pos(self: Any) -> list[dict[str, Any]]:
    rows = {p["symbol"]: p for p in pos(self)}
    for s, (until, n) in getattr(self.b, "old", {}).items():
        if self.clock() < until and n > int(rows.get(s, {"qty": "0"})["qty"]):
            rows[s] = {"symbol": s, "qty": str(n), "qty_available": str(n), "side": "long", "avg_entry_price": "2.00",
                       "current_price": "1.50", "asset_class": "us_option"}
    return list(rows.values())


FakeBroker.fill, FakeBroker.wire, FakeBroker.view, NetRig._pos = new_fill, staticmethod(new_wire), new_view, new_pos  # type: ignore
night = random_nights.night


def new_night(seed: int, tmp: Path, lax: bool = False) -> dict[str, Any]:
    seed_now[0] = seed
    told.clear()
    return {**night(seed, tmp, lax), "unpriced": list(told)}


random_nights.night = new_night

if __name__ == "__main__":
    raise SystemExit(random_nights.main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]))
