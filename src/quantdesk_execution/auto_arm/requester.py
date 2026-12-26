"""The requester: asks the api for tonight's automatic arming, once, and prints the api's view of the night.

    python -m quantdesk_execution.auto_arm request     one signed request; one JSON line; exit 0 only when the api
                                                       answered 200 with its document
    python -m quantdesk_execution.auto_arm state       the state document, or nothing when it cannot be read

It runs in its own container with ONE key of its own (`qd_auto_arm_key`, key id `QD_AUTO_ARM_KEY_ID`), which the api
lets do this and nothing else. It holds no broker key, no gateway key and no database password.

`request` does not judge whether the night is green: the api reads the decision itself and refuses. What `request`
guards is its own promise, ONE request a night:

- outside 09:48 to 09:55 New York nothing is sent and the night is not used (the api would refuse it anyway);
- today's decision file must read and carry today's date and a well-formed figures hash, which the request names:
  without it there is nothing to ask for;
- its mark (`auto-arm-requested`, in its own state folder) is written BEFORE the request leaves, and looked for and
  written under one lock (`lock`), so of two starts at the same moment one sends. A mark of today, or one that cannot
  be read, written or locked, sends nothing;
- an answer that is lost, late, a server fault, or a 200 that is not the api's document is `unclear`, and is never sent
  again. The night's outcome is then read from `state`.

`state` prints `quantdesk/auto-arm-state@1`: {`ny_date`, `ts`, `granted`, `granted_at`, `grant_figures_sha256`,
`night`, `switch`} from the api's `auto` object. `granted` is true only when the api says exactly true; `granted_at` is as the api
gives it, null when it gives none (a suspended marker ends only by a yes later than itself). `outcome`, the api's own
word for the night, is there only when the api gave one of `OUTCOMES`: with it the host tells an arming that was taken
and let go from one that was never taken. `switch` is the api's `auto.switch` cut to {`state`, `ended_by`}: one of
`SWITCH`, and the stop that ended the standing yes ({`action`, `reason`, `ts`}, where the api may know no reason) or null
when none did, which for the host means that the owner withdrew it. So anything missing or misshapen in it makes `switch`
null as a whole, never `ended_by` alone. With no `auto` object, or an api that cannot be read, it prints nothing and
fails: a reader never gets a document that could be mistaken for a yes.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from pydantic import SecretStr
from quantdesk_core.clock import ET, ClockError, parse_ts, to_utc_iso
from quantdesk_core.config import ConfigError, FileSecrets

from quantdesk_execution.api_client import ApiClient, ApiError
from quantdesk_execution.auto_arm import confirm
from quantdesk_execution.auto_arm.lock import locked
from quantdesk_execution.risk.latches import durable_write

STATE_SCHEMA: Final = "quantdesk/auto-arm-state@1"
DECISION_SCHEMA: Final = "quantdesk-infra/arm-decision@1"
OUTCOMES: Final = ("pending", "taken", "did_not_arm")
SWITCH: Final = ("on", "off", "suspended", "not_known")
ENDED_BY: Final = {"action", "reason", "ts"}
MAX_WORD: Final = 64  # the host takes no document of more than 2,000 characters
MARK_FILE: Final = "auto-arm-requested"
FROM_ET: Final = dt.time(9, 48)
UNTIL_ET: Final = dt.time(9, 55)  # not included
MAX_BYTES: Final = 262144
OK, FAILED, REFUSED = 0, 1, 3


class RequesterSecrets(FileSecrets):
    qd_auto_arm_key: SecretStr


@dataclass(frozen=True)
class Result:
    result: str  # requested | refused | unclear | already_sent | outside_window | no_decision | mark_un...
    ny_date: str
    status: int | None = None
    codes: tuple[str, ...] = ()

    @property
    def exit_code(self) -> int:
        if self.result == "requested":
            return OK
        return REFUSED if self.result in ("refused", "already_sent", "outside_window") else FAILED

    def line(self) -> str:
        doc = {"result": self.result, "ny_date": self.ny_date, "status": self.status, "codes": list(self.codes)}
        return json.dumps(doc, sort_keys=False)


def _figures(decisions_dir: Path, day: str) -> str | None:
    """The figures hash of today's decision; None when the file is not there, not today's or not readable. The
    decision's verdict is not read here: that is the api's."""
    try:
        with (decisions_dir / f"{day}.json").open("rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        doc = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_BYTES else None
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != DECISION_SCHEMA or doc.get("ny_date") != day:
        return None
    sha = doc.get("figures_sha256")
    return str(sha) if confirm.is_hash(sha) else None


def _marked(state_dir: Path, day: str) -> bool | None:
    """Today's request was already sent. None: the mark cannot be read."""
    p = state_dir / MARK_FILE
    try:
        if not p.exists():
            return False
        held = json.loads(p.read_text(encoding="utf-8"))["day"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return held == day if isinstance(held, str) else None


def request(api: ApiClient, account_ref: str, decisions_dir: Path, state_dir: Path, now: dt.datetime) -> Result:
    """Send tonight's one request, or say why nothing was sent. Never twice for one New York day while its mark stands."""
    ny = now.astimezone(ET)
    day = ny.date().isoformat()
    if not FROM_ET <= ny.time() < UNTIL_ET:
        return Result("outside_window", day)
    with locked(state_dir) as held:
        marked = _marked(state_dir, day)
        if marked is None:
            return Result("mark_unreadable", day)
        if marked:
            return Result("already_sent", day)
        sha = _figures(decisions_dir, day)
        if sha is None:
            return Result("no_decision", day)
        if not held:
            return Result("mark_unwritable", day)
        try:
            durable_write(state_dir / MARK_FILE, json.dumps({"day": day, "ts": to_utc_iso(now)}))
        except OSError:
            return Result("mark_unwritable", day)
    status, codes = api.request_auto_arm({"account_ref": account_ref, "ny_date": day, "figures_sha256": sha})
    if status == 200 and not codes:
        return Result("requested", day, status, codes)
    if status is not None and 400 <= status < 500:
        return Result("refused", day, status, codes)
    return Result("unclear", day, status, codes)


def _word(x: object) -> bool:
    return isinstance(x, str) and 0 < len(x) <= MAX_WORD


def _switch(given: object) -> dict[str, Any] | None:
    """The api's `auto.switch` for the host, or None when any part of it is not as the api writes it."""
    if not isinstance(given, Mapping) or "ended_by" not in given:
        return None
    word, stop = given.get("state"), given["ended_by"]
    if not isinstance(word, str) or word not in SWITCH:
        return None
    if stop is None:
        return {"state": word, "ended_by": None}
    if not isinstance(stop, Mapping) or set(stop) != ENDED_BY or not _word(stop["action"]) or not _word(stop["ts"]):
        return None
    if stop["reason"] is not None and not _word(stop["reason"]):
        return None
    try:
        parse_ts(stop["ts"])
    except ClockError:
        return None
    return {"state": word, "ended_by": dict(stop)}


def state(api: ApiClient, clock: Callable[[], dt.datetime]) -> dict[str, Any] | None:
    """The state document from the api's `auto` object, as of its answer; None when there is none or the api cannot be
    read."""
    try:
        auto = api.auto_state()
    except ApiError:
        return None
    if not isinstance(auto, Mapping):
        return None
    sha, night, now = auto.get("grant_figures_sha256"), auto.get("night"), clock()
    doc = {
        "schema": STATE_SCHEMA,
        "ny_date": now.astimezone(ET).date().isoformat(),
        "ts": to_utc_iso(now),
        "granted": auto.get("granted") is True,
        "granted_at": auto.get("granted_at"),
        "grant_figures_sha256": sha if confirm.is_hash(sha) else None,
        "night": dict(night) if isinstance(night, Mapping) else None,
        "switch": _switch(auto.get("switch")),
    }
    outcome = auto.get("outcome")
    if isinstance(outcome, str) and outcome in OUTCOMES:
        doc["outcome"] = outcome
    return doc


def _client(environ: Mapping[str, str]) -> ApiClient:
    secrets = RequesterSecrets.load()
    return ApiClient(
        environ.get("QD_API_URL", "http://api:8000"),
        environ.get("QD_AUTO_ARM_KEY_ID", "auto-arm"),
        secrets.qd_auto_arm_key,
    )


def main(
    argv: list[str],
    environ: Mapping[str, str],
    *,
    client: Callable[[Mapping[str, str]], ApiClient] = _client,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    out: Callable[[str], object] = print,
) -> int:
    if argv not in (["request"], ["state"]):
        sys.stderr.write("usage: python -m quantdesk_execution.auto_arm request|state\n")
        return FAILED
    account_ref = environ.get("QD_ACCOUNT_REF", "")
    if not account_ref.strip():
        sys.stderr.write("QD_ACCOUNT_REF is not set\n")
        return FAILED
    try:
        api = client(environ)
    except ConfigError:
        sys.stderr.write("SECRETS_UNREADABLE\n")
        return FAILED
    if argv == ["state"]:
        doc = state(api, now)
        if doc is None:
            sys.stderr.write("STATE_UNREADABLE\n")
            return FAILED
        out(json.dumps(doc, sort_keys=True))
        return OK
    got = request(
        api,
        account_ref,
        Path(environ.get("QD_AUTO_ARM_DECISIONS", "/decisions")),
        Path(environ.get("QD_AUTO_ARM_STATE", "/state")),
        now(),
    )
    out(got.line())
    return got.exit_code
