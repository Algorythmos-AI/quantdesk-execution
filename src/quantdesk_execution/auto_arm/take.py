"""The rules of the take that need nothing but the record, the kill folder and the clock.

An automatic arming is one whose actor starts `auto.`; the only one known is `auto.standing`, the api's name for an
arming it issued under the owner's standing yes. It exists for one environment only (ALLOWED_ENV: the one line of
shipped source that names an environment by its word, allowed by the word check as that exact line of this file and
nothing else), and both the gateway's own environment and the record's must be that one. It is today's or it is nothing. The kill folder is read directly, never through the
controller (which also floors on a lost heartbeat): any kill file in force, anything unreadable or stray there, or a
folder changed since the arming was issued (a kill set and cleared leaves no file, only the folder's time) refuses.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Final

from quantdesk_core.clock import ET, to_utc_iso
from quantdesk_core.kill import KillFiles
from quantdesk_core.safety import ArmingRecord

ACTOR: Final = "auto.standing"
ALLOWED_ENV: Final = {"paper": True}  # the one line of shipped source that names it: scripts/check_no_paper_host.py


def is_auto(rec: ArmingRecord | None) -> bool:
    return rec is not None and rec.actor.startswith("auto.")


def raw_is_auto(raw: str | None) -> bool:
    """The same question of a record as it was journalled (canonical JSON). Unreadable: not one."""
    try:
        doc = json.loads(raw) if raw is not None else None
    except ValueError:
        return False
    return isinstance(doc, dict) and isinstance(doc.get("actor"), str) and doc["actor"].startswith("auto.")


def env_allowed(*envs: object) -> bool:
    """Every one of `envs` (an enum member or its value) is the one environment automatic arming exists in."""
    return all(ALLOWED_ENV.get(str(getattr(e, "value", e)), False) for e in envs)


def kill_view(root: Path, engines: Iterable[str]) -> tuple[bool, float]:
    """(a kill in force or the folder unreadable, the folder's time of last change). The time is read first, so a
    change during the read is seen at the next one."""
    names = tuple(engines)
    try:
        changed = root.stat().st_mtime
    except OSError:
        return True, 0.0
    try:
        reads = [KillFiles(root, e, engines=names).read() for e in names]
    except Exception:  # noqa: BLE001 — a kill folder that cannot be read is a kill
        return True, changed
    return (not reads) or any(r.state is not None or r.unreadable for r in reads), changed


def record_codes(rec: ArmingRecord, env: object, now: dt.datetime) -> list[str]:
    out = []
    if rec.actor != ACTOR:
        out.append("AUTO_ACTOR_UNKNOWN")
    if not env_allowed(env, rec.env):
        out.append("AUTO_ENV_NOT_ALLOWED")
    today = now.astimezone(ET).date()
    if rec.issued_at.astimezone(ET).date() != today or rec.issued_at > now + dt.timedelta(seconds=60):
        out.append("AUTO_NOT_TODAY")
    return out


def kill_codes(rec: ArmingRecord, view: tuple[bool, float]) -> list[str]:
    if view[0]:
        return ["KILL_IN_FORCE"]
    return ["KILL_SINCE_ISSUE"] if view[1] >= rec.issued_at.timestamp() else []


def report_doc(
    account_ref: str, ny_date: str, issued_at: str, taken: bool, codes: Iterable[str], now: dt.datetime
) -> dict[str, Any]:
    """What the api is told about tonight's arming: taken, or refused with the codes. The arming is named by its
    account and its own `issued_at`, exactly as it was served (an arming record carries no other identity)."""
    return {
        "account_ref": account_ref,
        "ny_date": ny_date,
        "issued_at": issued_at,
        "taken": taken,
        "codes": list(codes),
        "ts": to_utc_iso(now),
    }
