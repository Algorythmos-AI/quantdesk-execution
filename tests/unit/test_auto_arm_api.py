"""The api calls of automatic arming (`ApiClient.report_take`, `ApiClient.auto_state`): the take report is one
signed POST of the report document to `/ingest/arm_taken`, answered with the api's status and codes; the `auto` object is read from the
same signed `/control/state` the gateway already reads."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json
from quantdesk_core.publish import verify

from quantdesk_execution.api_client import ApiClient, ApiError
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
