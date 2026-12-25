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
import math
from collections.abc import Iterable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, NamedTuple

from quantdesk_core import contracts
from quantdesk_core.clock import ET, ClockError, parse_ts, to_utc_iso
from quantdesk_core.kill import ROOT_FILE, KillFiles
from quantdesk_core.safety import ArmingRecord

BY_API: Final = "api"  # the actor of the journal's `disarm` row when the api ended a taken automatic arming early
ACTOR: Final = "auto.standing"
ALLOWED_ENV: Final = {"paper": True}  # the one line of shipped source that names it: scripts/check_no_paper_host.py
REPORT_SCHEMA: Final = "quantdesk/arm_taken@1"  # the api's own schema for the take report
MAX_CODES: Final = 16  # the api takes no more in one report; the first ones are the reasons found first
AMOUNTS: Final = ("per_trade_max_loss_usd", "per_day_max_loss_usd", "per_week_max_loss_usd", "max_positions",
                  "max_gross_usd")  # fmt: skip
NOTED: Final = "noted"  # the api's answers to a take report (`answer`)
REFUSED_BY_API: Final = "refused"
NOT_KNOWN: Final = "not_known"
AGAIN: Final = frozenset({408, 425, 429})  # a 4xx that says "later", not "no"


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


class KillView(NamedTuple):
    """The kill folder at one look. Both flags stop; they differ in whose act it was."""

    in_force: bool  # a kill is really set: only the owner does that
    unreadable: bool  # something there could not be read, or does not belong there: a fault
    changed: float | None  # the folder's time of last change; None when even that could not be read


def _kill_set(root: Path, engines: tuple[str, ...]) -> bool:
    """A valid kill record in its own file. Core's reader answers state 1 for a kill of state 1 and for anything it
    cannot read, so beside an unreadable file only the kill's own file tells whether the owner set one."""
    for name in (ROOT_FILE, *engines):
        try:
            doc = json.loads((root / name).read_text(encoding="utf-8"))
            if contracts.errors("control", doc) or doc["type"] != "kill":
                continue
            its_own = doc["scope"] == "root" if name == ROOT_FILE else doc["engine"] == name
            if its_own:
                return True
        except Exception:  # noqa: BLE001, S112 — absent or unreadable: core's reader has said which
            continue
    return False


def kill_view(root: Path, engines: Iterable[str]) -> KillView:
    """The time is read first, so a change during the read is seen at the next one. Never raises."""
    names = tuple(engines)
    try:
        changed = root.stat().st_mtime
    except OSError:
        return KillView(False, True, None)
    try:
        reads = [KillFiles(root, e, engines=names).read() for e in names]
    except Exception:  # noqa: BLE001 — a kill folder that cannot be read stops
        return KillView(_kill_set(root, names), True, changed)
    unreadable = not reads or any(r.unreadable for r in reads)
    in_force = any(r.state is not None and not r.unreadable for r in reads) or (unreadable and _kill_set(root, names))
    return KillView(in_force, unreadable, changed)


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


def _amount(value: object) -> Decimal | None:
    """A figure as the api serves it: a plain finite number. Anything else (a flag, a text) is none."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return Decimal(str(value))


def _within(rec: ArmingRecord, figures: object) -> bool:
    """Every figure of `rec` is in `figures` (the six the standing yes was given for) and is not larger there."""
    if not isinstance(figures, Mapping) or not isinstance(figures.get("budgets"), list):
        return False
    budgets: dict[object, Decimal | None] = {}
    for b in figures["budgets"]:
        if not isinstance(b, Mapping) or not isinstance(b.get("engine"), str) or b["engine"] in budgets:
            return False  # a budget that cannot be read, or an engine named twice
        budgets[b["engine"]] = _amount(b.get("usd"))
    pairs = [(usd, budgets.get(engine)) for engine, usd in rec.budgets_usd.items()]
    pairs += [(Decimal(getattr(rec, name)), _amount(figures.get(name))) for name in AMOUNTS]
    return all(most is not None and asked <= most for asked, most in pairs)


def yes_codes(rec: ArmingRecord, auto: object) -> list[str]:
    """`rec` against the owner's standing yes itself, as the api's `auto` object shows it: it stands (`granted` is
    exactly true) and was given for figures no smaller than the arming's. An `auto` that is no object at all is
    `AUTO_STATE_UNREADABLE`, the caller's."""
    if not isinstance(auto, Mapping):
        return []
    if auto.get("granted") is not True:
        return ["AUTO_NOT_GRANTED"]
    return [] if _within(rec, auto.get("grant_figures")) else ["AUTO_FIGURES_DIFFER"]


def kill_codes(rec: ArmingRecord, view: KillView) -> list[str]:
    if view.in_force or view.unreadable or view.changed is None:
        return ["KILL_IN_FORCE"]
    return ["KILL_SINCE_ISSUE"] if view.changed >= rec.issued_at.timestamp() else []


def close_of(rec: ArmingRecord, now: dt.datetime) -> dt.datetime:
    """The session's close, as far as telling the api goes: the arming's own end (the api issues it to the close, a
    half day's too), never later than 16:00 New York; 16:00 when that end is no use (already past)."""
    last = now.astimezone(ET).replace(hour=16, minute=0, second=0, microsecond=0)
    return min(rec.expires_at, last) if rec.expires_at > now else last


def closed(until: str | None, now: dt.datetime) -> bool:
    """`until` has come. A time that cannot be read has."""
    try:
        return now >= parse_ts(until)  # type: ignore[arg-type]
    except (ClockError, TypeError, ValueError):
        return True


def report_doc(
    account_ref: str, ny_date: str, issued_at: str, taken: bool, codes: Iterable[str], now: dt.datetime
) -> dict[str, Any]:
    """What the api is told about tonight's arming: taken, or refused with the codes. The arming is named by its
    account and its own `issued_at`, exactly as it was served (an arming record carries no other identity)."""
    return {
        "schema": REPORT_SCHEMA,
        "account_ref": account_ref,
        "ny_date": ny_date,
        "issued_at": issued_at,
        "taken": taken,
        "codes": list(codes)[:MAX_CODES],
        "ts": to_utc_iso(now),
    }


def answer(result: object) -> str:
    """How the api answered a take report, from `(http status or None, codes)`.

    NOTED: a 200 that carries no code, and nothing else. REFUSED_BY_API: a 4xx, whatever its codes
    (`NO_SUCH_ARMING`, `ARMING_WITHDRAWN`, `NOT_TAKEN_BY_DEADLINE`, `TAKE_REFUSED`, a document it calls invalid, a
    key it does not accept) and whether or not its body can be read: the api does not hold this
    arming as taken, and sending again cannot change it. NOT_KNOWN: everything else, a 5xx, no answer, a status
    that is not a number, a 408 or a 429 (try again), any other 2xx or 3xx: sent again, and until a 200 comes
    nothing counts as noted."""
    if not isinstance(result, tuple) or len(result) != 2:
        return NOT_KNOWN
    status, codes = result
    if not isinstance(status, int):  # (a bool is 0 or 1: never a 200, never a 4xx)
        return NOT_KNOWN
    if status == 200:
        return NOTED if isinstance(codes, tuple | list) and not codes else NOT_KNOWN
    if 400 <= status < 500 and status not in AGAIN:
        return REFUSED_BY_API
    return NOT_KNOWN
