"""Stock delivered by an option exercise or assignment (E14, re-review B a).

Two reads find deliveries: 07:00 New York (the previous session's non-trade activities, which Alpaca posts the next
day) and 16:45 (the session itself). Each stock leg (OPTRD) is recorded in `/data/deliveries.json` under a delivery
id `dlv-<YYYYMMDD>-<nnnn>` with a page. From then on:

  * reconcile counts a recorded delivery as a known position (never an UNKNOWN_POSITION that disarms);
  * a LONG delivery gets a plain protective stop (at 90 % of its cost) in the session, under the gateway's own
    internal trade (engine `execution`), and is NEVER sold by the gateway on its own;
  * it is closed only on the owner's `close_delivery` control (quantdesk-api `GET /control/state`
    `close_deliveries`: `{seq, hash, engine, symbol_ref, qty, ts}`), each request once (highest `seq` acted on is
    journalled), up to its `qty`, with a collared limit, only while the symbol's halt state is `trading`;
  * a SHORT delivery is paged for the owner and not touched.
A delivery is removed once its position is flat.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from quantdesk_execution.risk.latches import durable_write

FILE = "deliveries.json"


def from_events(events: list[dict[str, str]]) -> dict[str, int]:
    """{stock symbol: shares} from OPTRD rows (negative for a short delivery)."""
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


def load(data_dir: Path) -> dict[str, dict[str, Any]]:
    """{delivery id: {symbol, qty, date}}."""
    try:
        d = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): dict(v) for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def by_symbol(known: dict[str, dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in known.values():
        out[str(v["symbol"])] = out.get(str(v["symbol"]), 0) + int(v["qty"])
    return out


def record(data_dir: Path, day: dt.date, delivered: dict[str, int]) -> list[str]:
    """Add the day's deliveries (once: a symbol already recorded for `day` is not added again). Returns new ids."""
    known = load(data_dir)
    seen = {(v["symbol"], v["date"]) for v in known.values()}
    new = []
    n = sum(1 for v in known.values() if v.get("date") == day.isoformat())
    for sym, q in sorted(delivered.items()):
        if (sym, day.isoformat()) in seen:
            continue
        n += 1
        did = f"dlv-{day:%Y%m%d}-{n:04d}"
        known[did] = {"symbol": sym, "qty": q, "date": day.isoformat()}
        new.append(did)
    if new:
        save(data_dir, known)
    return new


def save(data_dir: Path, known: dict[str, dict[str, Any]]) -> None:
    durable_write(data_dir / FILE, json.dumps(known, sort_keys=True))
