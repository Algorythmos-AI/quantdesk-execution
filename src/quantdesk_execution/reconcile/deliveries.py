"""Stock delivered by an option exercise or assignment (E14).

The evening job reads the day's OPTRD activities (the stock leg of an exercise or assignment) and records each
delivery in `/data/deliveries.json` with a high-priority page. From then on:

  * reconcile counts a recorded delivery as known (it is no longer an UNKNOWN_POSITION that disarms);
  * in the next session, after the opening minute, the gateway closes a LONG delivery with collared marketable
    limits (it is never left to the weekend gap again, and never sold at market); a SHORT delivery (a put exercise
    with no shares) is paged for the owner and not touched: buying it back is the owner's call.

A delivery is cleared from the file once the position is flat.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from quantdesk_execution.risk.latches import durable_write

FILE = "deliveries.json"


def from_events(events: list[dict[str, str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in events:
        if e.get("type") != "OPTRD":
            continue
        try:
            q = int(Decimal(e.get("qty", "0")))
        except InvalidOperation:
            continue
        sym = e.get("symbol", "")
        if sym and q:
            out[sym] = out.get(sym, 0) + q
    return out


def load(data_dir: Path) -> dict[str, int]:
    try:
        d = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): int(v) for k, v in d.items()} if isinstance(d, dict) else {}


def save(data_dir: Path, deliveries: dict[str, int]) -> None:
    durable_write(data_dir / FILE, json.dumps(deliveries, sort_keys=True))
