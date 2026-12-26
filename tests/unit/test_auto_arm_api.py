"""The api calls of automatic arming (`ApiClient.report_take`, `ApiClient.auto_state`): the take report is one
signed POST of the report document to `/ingest/arm_taken`, answered with the api's status and codes; the `auto` object is read from the
same signed `/control/state` the gateway already reads."""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json
from quantdesk_core.publish import verify

from quantdesk_execution.api_client import LEFT_MAX, TOTAL_S, ApiClient, ApiError
from quantdesk_execution.auto_arm import take

KEY = SecretStr("k" * 32)
NOW = 1764600480
T = dt.datetime(2026, 12, 1, 9, 48, tzinfo=ET)


def client(handler: Any) -> ApiClient:
    return ApiClient("http://api:8000", "gateway-1", KEY, transport=httpx.MockTransport(handler), clock=lambda: NOW)


def test_api_take_report_is_one_signed_post_of_the_document() -> None:
    seen: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"status": "ok"})

    doc = take.report_doc("live-main", "2026-12-01", T.isoformat(), True, [], T)
    assert client(h).report_take(doc) == (200, ())
    assert len(seen) == 1
    req = seen[0]
    assert req.method == "POST" and req.url.path == "/ingest/arm_taken"
    assert req.content == canonical_json(doc).encode()
    assert verify(req.content, req.headers, {"gateway-1": KEY}, NOW) == "gateway-1"
    assert json.loads(req.content) == {
        "schema": "quantdesk/arm_taken@1",
        "account_ref": "live-main",
        "ny_date": "2026-12-01",
        "issued_at": "2026-12-01T09:48:00-05:00",
        "taken": True,
        "codes": [],
        "ts": "2026-12-01T14:48:00+00:00",
    }


def test_api_a_refused_take_carries_its_codes() -> None:
    bodies: list[Any] = []

    def h(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(200)

    doc = take.report_doc("live-main", "2026-12-01", T.isoformat(), False, ("AUTO_SUSPENDED", "LATCHED"), T)
    assert client(h).report_take(doc) == (200, ())
    assert bodies[0]["taken"] is False and bodies[0]["codes"] == ["AUTO_SUSPENDED", "LATCHED"]


@pytest.mark.parametrize("status", [201, 202, 204, 400, 401, 404, 409, 422, 500, 503])
def test_api_take_report_gives_the_status_as_it_came(status: int) -> None:
    assert client(lambda _r: httpx.Response(status)).report_take({"taken": True}) == (status, ())


@pytest.mark.parametrize(
    "body",
    [
        {"error": "NO_SUCH_ARMING", "codes": ["NO_SUCH_ARMING"]},  # the api's own error body
        {"status": "refused", "codes": ["NO_SUCH_ARMING"]},
        {"error": {"codes": ["NO_SUCH_ARMING"]}},
    ],
)
def test_api_take_report_gives_the_apis_codes(body: Any) -> None:
    assert client(lambda _r: httpx.Response(409, json=body)).report_take({"taken": True}) == (409, ("NO_SUCH_ARMING",))


@pytest.mark.parametrize("body", [b"", b"not json", b"[1, 2]", b'{"codes": "TAKE_REFUSED"}', b'{"codes": [5, null]}'])
def test_api_take_report_an_answer_that_cannot_be_read_has_no_codes(body: bytes) -> None:
    assert client(lambda _r: httpx.Response(409, content=body)).report_take({"taken": True}) == (409, ())


@pytest.mark.parametrize("fault", [httpx.ConnectError("down"), httpx.ReadTimeout("slow")])
def test_api_take_report_that_gets_no_answer_has_no_status_and_is_not_an_error(fault: Exception) -> None:
    def h(_req: httpx.Request) -> httpx.Response:
        raise fault

    assert client(h).report_take({"taken": True}) == (None, ())


def test_api_auto_state_is_the_auto_object_of_the_signed_state_read() -> None:
    auto = {"granted": True, "granted_at": "2026-11-30T19:00:00-05:00", "grant_figures_sha256": "ab" * 32}
    seen: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"arms": [], "auto": auto})

    assert client(h).auto_state() == auto
    assert seen[0].method == "GET" and seen[0].url.path == "/control/state"
    assert verify(b"GET /control/state", seen[0].headers, {"gateway-1": KEY}, NOW) == "gateway-1"


def test_api_auto_state_with_no_auto_object_is_none() -> None:
    assert client(lambda _r: httpx.Response(200, json={"arms": []})).auto_state() is None


@pytest.mark.parametrize("answer", [httpx.Response(503), httpx.Response(200, json=[1])])
def test_api_auto_state_that_cannot_be_read_raises(answer: httpx.Response) -> None:
    with pytest.raises(ApiError):
        client(lambda _r: answer).auto_state()


# ---- a call has one limit, whatever the answer does ------------------------------------------------------------------
class _Drip(httpx.SyncByteStream):
    """An answer that sends a byte at a time: each read is quick, the whole never ends in time."""

    def __iter__(self) -> Any:
        for _ in range(40):
            time.sleep(0.05)
            yield b" "


CALLS: list[tuple[str, Any]] = [
    ("report_take", (None, ())),
    ("report_suspended", (None, ())),
    ("auto_state", ApiError),
    ("arm_record", ApiError),
]


@pytest.mark.parametrize("how", ["drips", "hangs"])
@pytest.mark.parametrize(("call", "answer"), CALLS, ids=[c for c, _ in CALLS])
def test_api_a_call_ends_at_its_total_limit_and_counts_as_no_answer(call: str, answer: Any, how: str) -> None:
    def h(_r: httpx.Request) -> httpx.Response:
        if how == "hangs":
            time.sleep(2)
            return httpx.Response(200, json={})
        return httpx.Response(200, stream=_Drip())

    c = ApiClient("http://api:8000", "gateway-1", KEY, transport=httpx.MockTransport(h), total_s=0.2)
    args: tuple[Any, ...] = {"auto_state": (), "arm_record": ("live-main",)}.get(call, ({"x": 1},))
    began = time.monotonic()
    if answer is ApiError:
        with pytest.raises(ApiError, match="API_UNREACHABLE"):
            getattr(c, call)(*args)
    else:
        assert getattr(c, call)(*args) == answer
    assert time.monotonic() - began < 1.0
    assert c.last_auto() is None


def test_api_the_limit_is_3_s_in_all() -> None:
    assert client(lambda _r: httpx.Response(200)).total_s == TOTAL_S == 3.0


def test_api_calls_that_never_end_do_not_pile_up() -> None:
    """Each one left behind keeps its thread until its answer ends: with so many still open, no new one is started."""
    free = threading.Event()
    seen: list[int] = []

    def h(_r: httpx.Request) -> httpx.Response:
        seen.append(1)
        free.wait(10)
        return httpx.Response(200)

    c = ApiClient("http://api:8000", "gateway-1", KEY, transport=httpx.MockTransport(h), total_s=0.02)
    try:
        for _ in range(12):
            assert c.report_take({"x": 1}) == (None, ())
        end = time.monotonic() + 5
        while len(seen) < LEFT_MAX and time.monotonic() < end:  # the last thread may still be on its way
            time.sleep(0.01)
        assert len(seen) == LEFT_MAX
    finally:
        free.set()
    deadline = time.monotonic() + 5
    while c.report_take({"x": 1})[0] != 200 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(seen) > LEFT_MAX  # they ended: calls go out again


def test_api_a_call_that_gets_no_thread_leaves_its_place_free(monkeypatch: pytest.MonkeyPatch) -> None:
    c = ApiClient(
        "http://api:8000", "k", SecretStr("r" * 32),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"auto": {"granted": True}})),
    )  # fmt: skip

    def none(_self: Any) -> None:
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as m:
        m.setattr(threading.Thread, "start", none)
        for _ in range(20):
            with pytest.raises(ApiError):
                c.auto_state()
    assert c.auto_state() == {"granted": True}
