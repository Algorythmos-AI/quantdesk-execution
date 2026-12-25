"""quantdesk-api, as execution uses it (that repo's control and ingest contracts).

    GET  /control/state   the owner's arming, as the api's audit chain holds it: `arms[]` of
                          `{account_ref, armed, record, seq}`. Execution arms only from a record with `armed: true`.
    POST /ingest/disarm   execution's own disarms (a latch, a journal failure, ...), a control@1 `disarm` record.
    POST /ingest/auto_suspended   what the suspended marker of automatic arming says: a report, never a control.

Machine auth is core's: `x-qd-timestamp`, `x-qd-key-id`, `x-qd-signature` = HMAC-SHA256 over `<ts>.<body>`. A GET
has no body and signs its request line `GET <path>[?<query>]`. The key is the secret file `qd_publish_key`; its id
(`QD_API_KEY_ID`, default `gateway-1`) is scoped by the api to execution's documents and the control read.

THE LIMIT. httpx's timeout is for each read: an answer that comes a byte at a time never meets it. The calls a poll
makes for an arming (the state, the take report, the marker's report) run on a thread and are waited for `TOTAL_S` in
all; one that is not back by then is no answer. It is left behind until its answer ends, `LEFT_MAX` of them at most:
with so many open, a call is no answer at once.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Final, NamedTuple

import httpx
from pydantic import SecretStr
from quantdesk_core.ids import canonical_json
from quantdesk_core.publish import KEY_HEADER, SIG_HEADER, TS_HEADER, sign

TOTAL_S: Final = 3.0
LEFT_MAX: Final = 4
UNREADABLE: Final = "ANSWER_UNREADABLE"


class ApiError(RuntimeError):
    code = "API_UNREACHABLE"


class EventsAnswer(NamedTuple):
    """The api's answer to a batch of order events: the http status (None: no answer) and, on a refusal, its error
    code. Only a 200 is `taken` (stored, or all duplicates)."""

    status: int | None
    code: str = ""

    @property
    def taken(self) -> bool:
        return self.status == 200


class ApiClient:
    def __init__(
        self,
        base: str,
        key_id: str,
        key: SecretStr,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
        total_s: float = TOTAL_S,
    ) -> None:
        self._c = httpx.Client(
            base_url=base, timeout=httpx.Timeout(3.0), follow_redirects=False, transport=transport, trust_env=False
        )
        self.key_id, self._key, self._clock = key_id, key, clock
        self._last_ts = 0
        self.total_s = total_s
        self._open = threading.BoundedSemaphore(LEFT_MAX)  # the calls that have not ended, left behind or not
        self._auto: object = None  # the `auto` object of the last arming read

    def _headers(self, signed: bytes) -> dict[str, str]:
        ts = max(int(self._clock()), self._last_ts + 1)
        self._last_ts = ts
        return {TS_HEADER: str(ts), KEY_HEADER: self.key_id, SIG_HEADER: sign(signed, self._key, ts)}

    def _within_limit(self, call: Callable[[], httpx.Response]) -> httpx.Response:
        """`call`, waited for `total_s` in all. Raises an httpx.HTTPError when no whole answer came by then."""
        if not self._open.acquire(blocking=False):
            raise httpx.PoolTimeout("too many calls have not ended")
        got: queue.SimpleQueue[httpx.Response | Exception] = queue.SimpleQueue()

        def run() -> None:
            try:
                out: httpx.Response | Exception = call()
            except Exception as e:  # noqa: BLE001 — raised again to the caller, when it still waits
                out = e
            self._open.release()
            got.put(out)

        try:
            threading.Thread(target=run, name="api-call", daemon=True).start()
        except RuntimeError as e:  # no thread to be had
            self._open.release()
            raise httpx.ConnectError("no thread") from e
        try:
            answer = got.get(timeout=self.total_s)
        except queue.Empty as e:
            raise httpx.ReadTimeout("no whole answer in time") from e
        if isinstance(answer, Exception):
            raise answer
        return answer

    def control_state(self) -> dict[str, Any]:
        path = "/control/state"
        try:
            headers = self._headers(f"GET {path}".encode())
            r = self._within_limit(lambda: self._c.get(path, headers=headers))
        except httpx.HTTPError as e:
            raise ApiError("API_UNREACHABLE") from e
        if r.status_code != 200:
            raise ApiError(f"API_HTTP_{r.status_code}")
        doc = _object(r)
        if doc is None:
            raise ApiError("API_SHAPE")
        return doc

    def arm_record(self, account_ref: str) -> Mapping[str, Any] | None:
        """The arm record for `account_ref` when the api says it is armed; None when it is not. Raises ApiError."""
        self._auto = None  # a read that fails leaves no older answer standing
        state = self.control_state()
        self._auto = state.get("auto")
        for a in state.get("arms", []):
            if isinstance(a, dict) and a.get("account_ref") == account_ref:
                rec = a.get("record")
                return rec if a.get("armed") is True and isinstance(rec, dict) else None
        return None

    def _post(self, doc: str, body: object) -> httpx.Response | None:
        raw = canonical_json(body).encode()
        try:
            return self._c.post(
                f"/ingest/{doc}", content=raw, headers={**self._headers(raw), "Content-Type": "application/json"}
            )
        except httpx.HTTPError:
            return None

    def ingest(self, doc: str, body: object) -> bool:
        """POST /ingest/{snapshot|health}: signed, one second per send (the api's replay rule). A 409 is the api
        holding a newer document of the same kind: delivered."""
        r = self._post(doc, body)
        return r is not None and r.status_code in (200, 409)

    def ingest_events(self, events: object) -> EventsAnswer:
        """POST /ingest/order_events, and the api's answer as it is: for order events a 409 is a conflict (an
        event stored there under the same key differs) and a 422 a refusal, and in both nothing of the batch was
        stored, so neither is ever counted as delivered."""
        r = self._post("order_events", events)
        if r is None:
            return EventsAnswer(None)
        code = ""
        if r.status_code != 200:
            try:
                doc = r.json()
            except ValueError:
                doc = None
            if isinstance(doc, dict) and isinstance(doc.get("error"), str):
                code = doc["error"]
        return EventsAnswer(r.status_code, code)

    def close_deliveries(self) -> list[dict[str, Any]]:
        """The owner's close_delivery requests of the last 24 h, oldest first (quantdesk-api README)."""
        reqs = self.control_state().get("close_deliveries") or []
        return [r for r in reqs if isinstance(r, dict)]

    def last_auto(self) -> object:
        """The `auto` object that came with the last `arm_record`, with no call of its own: the poll's judgement of an
        automatic arming and the arming itself are of one state. None when that read failed or had none."""
        return self._auto

    def auto_state(self) -> object:
        """The `auto` object of the api's state (the owner's standing yes and tonight's automatic arming), or None
        when the state has none. Raises ApiError when the state cannot be read."""
        return self.control_state().get("auto")

    def request_auto_arm(self, body: Mapping[str, Any]) -> tuple[int | None, tuple[str, ...]]:
        """The requester's one call: ask for tonight's automatic arming. (http status, the api's codes); the status
        is None when no answer came. A 200 that is not a JSON object carries the code `ANSWER_UNREADABLE`. Sent
        once: the caller never sends it again, whatever came back."""
        raw = canonical_json(dict(body)).encode()
        try:
            r = self._c.post(
                "/control/auto_arm",
                content=raw,
                headers={**self._headers(raw), "Content-Type": "application/json"},
            )
        except httpx.HTTPError:
            return None, ()
        if r.status_code == 200 and _object(r) is None:
            return 200, (UNREADABLE,)
        return r.status_code, _codes(r)

    def report_take(self, record: Mapping[str, Any]) -> tuple[int | None, tuple[str, ...]]:
        """Tell the api what became of tonight's automatic arming (`auto_arm.take.report_doc`): taken, or refused
        with its codes. (http status, the api's codes); the status is None when no answer came (unreachable, a
        timeout). What each answer means is `auto_arm.take.answer`: only a 200 is the api taking note."""
        body = canonical_json(dict(record)).encode()
        try:
            headers = {**self._headers(body), "Content-Type": "application/json"}
            r = self._within_limit(lambda: self._c.post("/ingest/arm_taken", content=body, headers=headers))
        except httpx.HTTPError:
            return None, ()
        return r.status_code, _codes(r)

    def report_suspended(self, record: Mapping[str, Any]) -> tuple[int | None, tuple[str, ...]]:
        """Tell the api what the suspended marker says (`auto_arm.suspended.doc`). (http status, the api's codes);
        the status is None when no answer came. A report only: no answer changes anything here."""
        body = canonical_json(dict(record)).encode()
        try:
            headers = {**self._headers(body), "Content-Type": "application/json"}
            r = self._within_limit(lambda: self._c.post("/ingest/auto_suspended", content=body, headers=headers))
        except httpx.HTTPError:
            return None, ()
        return r.status_code, _codes(r)

    def report_disarm(self, record: Mapping[str, Any]) -> tuple[int | None, tuple[str, ...]]:
        """Tell the api that this service disarmed. (http status, the api's codes); the status is None when no answer
        came. What each answer means is `disarm_report.answer`."""
        body = canonical_json(dict(record)).encode()
        try:
            headers = {**self._headers(body), "Content-Type": "application/json"}
            r = self._within_limit(lambda: self._c.post("/ingest/disarm", content=body, headers=headers))
        except httpx.HTTPError:
            return None, ()
        return r.status_code, _codes(r)


def _object(r: httpx.Response) -> dict[str, Any] | None:
    """The answer's JSON object; None when its body is anything else."""
    try:
        doc = r.json()
    except (ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def _codes(r: httpx.Response) -> tuple[str, ...]:
    """The codes of an api answer (`codes`, or `error.codes`); none when the body cannot be read as that."""
    try:
        doc = r.json()
    except ValueError:
        return ()
    found: object = None
    if isinstance(doc, dict):
        err = doc.get("error")
        found = doc.get("codes") or (err.get("codes") if isinstance(err, dict) else None)
    return tuple(c for c in found if isinstance(c, str))[:16] if isinstance(found, list) else ()
