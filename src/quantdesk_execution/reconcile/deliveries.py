"""Stock delivered by an option exercise or assignment (E14, re-review B a).

Two reads find deliveries: 07:00 New York (the previous session's non-trade activities, which Alpaca posts the next
day) and 16:45 (the session itself). Each stock leg (OPTRD) is recorded in `/data/deliveries.json` under a delivery
id `dlv-<YYYYMMDD>-<nnnn>` with a page. From then on:

  * reconcile counts a recorded delivery as a known position (never an UNKNOWN_POSITION that disarms);
  * a LONG delivery gets a plain protective stop (at 90 % of its cost) in the session, under the gateway's own
    internal trade (engine `execution`); like every trade it is flattened before the close (`SESSION_END`) and when
    its stop cannot be rested (`PROTECT_FAILED`);
  * no engine and no kill sells it: otherwise it is closed only on the owner's `close_delivery` control (quantdesk-api `GET /control/state`
    `close_deliveries`: `{seq, hash, engine, symbol_ref, qty, ts}`), each request once (highest `seq` acted on is
    journalled), up to its `qty`, with a collared limit, only while the symbol's halt state is `trading`;
  * a SHORT delivery is paged for the owner and not touched.
Once its position is flat a delivery is marked `closed` (kept, so its id is never reused and the console can show it)
and is no longer counted as a known position; closed entries are dropped after `KEEP_CLOSED_DAYS`.

Each record is `{symbol, qty, date, kind, closed}`: `kind` is `exercise` or `assignment` when the day's OPEXC/OPASN
activities name the underlying, else None (never guessed). `public()` is what the snapshot carries: the id, never the
symbol (the symbol stays here and in the journal).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from quantdesk_execution.risk.latches import durable_write

FILE = "deliveries.json"
KEEP_CLOSED_DAYS = 30
_OCC = re.compile(r"([A-Z]{1,6})[0-9]{6}[CP][0-9]{8}", re.ASCII)
_KIND = {"OPEXC": "exercise", "OPASN": "assignment"}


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


def kinds(events: list[dict[str, str]]) -> dict[str, str | None]:
    """{stock symbol: exercise | assignment | None} from the OPEXC/OPASN rows whose contract's root is that stock.
    Both kinds for one stock on one day, or neither, is None: the snapshot says "not said", never a guess."""
    seen: dict[str, set[str]] = {}
    for e in events:
        kind = _KIND.get(e.get("type", ""))
        m = _OCC.fullmatch(e.get("symbol", ""))
        if kind is not None and m is not None:
            seen.setdefault(m.group(1), set()).add(kind)
    return {sym: next(iter(ks)) if len(ks) == 1 else None for sym, ks in seen.items()}


def load(data_dir: Path) -> dict[str, dict[str, Any]]:
    """{delivery id: {symbol, qty, date}}."""
    try:
        d = json.loads((data_dir / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): dict(v) for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}


def by_symbol(known: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Shares per symbol over the deliveries still open (a closed one is no longer a known position)."""
    out: dict[str, int] = {}
    for v in known.values():
        if v.get("closed"):
            continue
        out[str(v["symbol"])] = out.get(str(v["symbol"]), 0) + int(v["qty"])
    return out


def mark_closed(known: dict[str, dict[str, Any]], did: str) -> None:
    known[did] = {**known[did], "closed": True}


def prune(known: dict[str, dict[str, Any]], today: dt.date) -> bool:
    """Drop closed deliveries older than KEEP_CLOSED_DAYS; True when something was dropped."""
    old = [
        k
        for k, v in known.items()
        if v.get("closed") and (today - dt.date.fromisoformat(str(v["date"]))).days > KEEP_CLOSED_DAYS
    ]
    for k in old:
        known.pop(k)
    return bool(old)


def public(known: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The snapshot's `deliveries[]` (core contract): id, qty, kind, date, closed. Never the symbol."""
    out = []
    for did in sorted(known):
        v = known[did]
        kind = v.get("kind")
        out.append(
            {
                "id": did,
                "symbol_ref_only": False,
                "qty": int(v["qty"]),
                "kind": kind if kind in ("exercise", "assignment") else None,
                "date": str(v["date"]),
                "closed": bool(v.get("closed", False)),
            }
        )
    return out[-64:]


def record(
    data_dir: Path, day: dt.date, delivered: dict[str, int], kind_of: dict[str, str | None] | None = None
) -> list[str]:
    """Add the day's deliveries (once: a symbol already recorded for `day` is not added again, closed or not).
    Returns new ids."""
    known = load(data_dir)
    seen = {(v["symbol"], v["date"]) for v in known.values()}
    new = []
    n = sum(1 for v in known.values() if v.get("date") == day.isoformat())
    for sym, q in sorted(delivered.items()):
        if (sym, day.isoformat()) in seen:
            continue
        n += 1
        did = f"dlv-{day:%Y%m%d}-{n:04d}"
        known[did] = {
            "symbol": sym,
            "qty": q,
            "date": day.isoformat(),
            "kind": (kind_of or {}).get(sym),
            "closed": False,
        }
        new.append(did)
    if new:
        save(data_dir, known)
    return new


def save(data_dir: Path, known: dict[str, dict[str, Any]]) -> None:
    durable_write(data_dir / FILE, json.dumps(known, sort_keys=True))
