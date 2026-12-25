"""The suspended marker, told to the api (`auto_arm/suspended.py`): the document, and the sender's rules.

A report only. The marker file is the control, so nothing here can change it, disarm, or page: a send that fails
is one log line when the failing starts and one when it ends. It is sent at the first step, at every change of
what the marker says, and every 60 s; the send itself runs on a thread of its own, one at a time, so the step
that asks for it (the end of a gateway poll) never waits for the api."""

from __future__ import annotations

import datetime as dt
import json
import threading
from typing import Any

import httpx
import pytest
from quantdesk_core.clock import ET
from quantdesk_core.ids import canonical_json
from quantdesk_core.publish import verify

from quantdesk_execution.auto_arm import marker, suspended
from unit.test_auto_arm_api import KEY, NOW, client

T = dt.datetime(2026, 12, 1, 9, 48, 0, tzinfo=ET)
STOP = dt.datetime(2026, 12, 1, 9, 31, 7, tzinfo=ET)
OFF = suspended.View(False)
KILL = suspended.View(True, "KILL", "2026-12-01T14:31:07+00:00")


def inline(send: Any) -> None:
    send()


class Desk:
    """The sender with the clock, the api and the log in the test's hands; the send runs inside the step."""

    def __init__(self, spawn: Any = inline) -> None:
        self.t = T
        self.docs: list[dict[str, Any]] = []
        self.answers: list[Any] = []  # the api's next answers; then 200
        self.down = False  # True: no answer at all
        self.logs: list[tuple[str, dict[str, Any]]] = []
        self.r = suspended.Reporter("live-main", self.send, lambda: self.t, self.log, spawn=spawn)

    def send(self, doc: Any) -> Any:
        self.docs.append(dict(doc))
        if self.down:
            return None, ()
        return self.answers.pop(0) if self.answers else (200, ())

    def log(self, event: str, **fields: Any) -> None:
        self.logs.append((event, fields))

    def later(self, s: float) -> None:
        self.t += dt.timedelta(seconds=s)

    def run(self, view: suspended.View, seconds: int, every: int = 1) -> None:
        """A poll every `every` seconds for `seconds`."""
        for _ in range(seconds // every):
            self.later(every)
            self.r.step(view)

    def events(self) -> list[str]:
        return [e for e, _ in self.logs]


# ---- what the marker says -------------------------------------------------------------------------------------------
def test_view_no_marker_is_not_suspended() -> None:
    assert suspended.view(marker.ABSENT) == suspended.View(False, None, None)


def test_view_a_marker_gives_its_code_and_its_own_time_with_an_offset() -> None:
    v = suspended.view(marker.Marker(True, "RECONCILE_MISMATCH", STOP))
    assert v == suspended.View(True, "RECONCILE_MISMATCH", "2026-12-01T14:31:07+00:00")
    assert dt.datetime.fromisoformat(str(v.since)).utcoffset() is not None


def test_view_a_marker_that_cannot_be_read_is_suspended_and_says_unreadable() -> None:
    assert suspended.view(marker.UNREADABLE) == suspended.View(True, "AUTO_MARK_UNREADABLE", None)
    assert suspended.UNREADABLE == "AUTO_MARK_UNREADABLE"


def test_view_a_stop_still_owed_to_the_disk_is_suspended_with_its_code_and_time() -> None:
    assert suspended.view(marker.ABSENT, ("LATCH_DAY", STOP)) == suspended.View(
        True, "LATCH_DAY", "2026-12-01T14:31:07+00:00"
    )


def test_view_the_file_comes_before_what_is_owed() -> None:
    owed = ("LATCH_DAY", T)
    assert suspended.view(marker.Marker(True, "KILL", STOP), owed) == KILL  # the first stop stands
    assert suspended.view(marker.UNREADABLE, owed).reason_code == "AUTO_MARK_UNREADABLE"


@pytest.mark.parametrize(
    ("code", "want"),
    [
        ("KILL", "KILL"),
        ("LATCH_DAY", "LATCH_DAY"),
        ("kill now!\n<b>", "KILL_NOW_B_"),
        ("X" * 500, "X" * 64),
        ("", "AUTO_MARK_UNREADABLE"),
        ("\u00e9\u00e9 \n", "AUTO_MARK_UNREADABLE"),
    ],
)
def test_view_a_code_from_the_disk_is_sent_as_one_short_upper_case_word(code: str, want: str) -> None:
    """The code is free text in a file: whatever it holds, the api gets capitals, digits and underscores, 64 at
    most, and a code with none of those says unreadable."""
    v = suspended.view(marker.Marker(True, code, STOP))
    assert v.suspended and v.reason_code == want and v.since == "2026-12-01T14:31:07+00:00"


def test_view_a_marker_with_no_time_has_no_since() -> None:
    assert suspended.view(marker.Marker(True, "KILL", None)) == suspended.View(True, "KILL", None)


# ---- the document ---------------------------------------------------------------------------------------------------
def test_doc_is_the_agreed_document_and_nothing_else() -> None:
    doc = suspended.doc("live-main", KILL, T)
    assert doc == {
        "schema": "quantdesk/auto_suspended@1",
        "account_ref": "live-main",
        "suspended": True,
        "reason_code": "KILL",
        "since": "2026-12-01T14:31:07+00:00",
        "ts": "2026-12-01T14:48:00+00:00",
    }
    assert suspended.SCHEMA == "quantdesk/auto_suspended@1"
    canonical_json(doc)


def test_doc_not_suspended_carries_nulls() -> None:
    doc = suspended.doc("live-main", OFF, T)
    assert doc["suspended"] is False and doc["reason_code"] is None and doc["since"] is None
    assert set(doc) == {"schema", "account_ref", "suspended", "reason_code", "since", "ts"}


# ---- what the api answered ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("answer", "want"),
    [
        ((200, ()), True),
        ((200, ("ANY",)), True),
        ((201, ()), False),
        ((204, ()), False),
        ((409, ()), False),
        ((422, ("INVALID",)), False),
        ((403, ("SCOPE",)), False),
        ((500, ()), False),
        ((None, ()), False),
        (None, False),
        (True, False),
        (200, False),
        ((True, ()), False),
        ("ok", False),
    ],
)
def test_delivered_is_a_200_and_nothing_else(answer: Any, want: bool) -> None:
    assert suspended.delivered(answer) is want


# ---- when it is sent ------------------------------------------------------------------------------------------------
def test_sent_at_the_first_step() -> None:
    d = Desk()
    d.r.step(OFF)
    assert d.docs == [suspended.doc("live-main", OFF, T)]
    assert d.logs == []


def test_sent_every_60_s_and_not_sooner() -> None:
    d = Desk()
    d.r.step(OFF)
    d.run(OFF, 59)
    assert len(d.docs) == 1
    d.later(1)
    d.r.step(OFF)
    assert len(d.docs) == 2 and d.docs[1]["ts"] == "2026-12-01T14:49:00+00:00"
    d.run(OFF, 600)
    assert len(d.docs) == 12 and suspended.EVERY_S == 60


def test_sent_at_once_when_the_marker_is_written_and_when_it_is_cleared() -> None:
    d = Desk()
    d.r.step(OFF)
    d.later(1)
    d.r.step(KILL)
    assert len(d.docs) == 2 and d.docs[1]["suspended"] is True and d.docs[1]["reason_code"] == "KILL"
    d.later(1)
    d.r.step(KILL)
    assert len(d.docs) == 2  # no change: the next one is the 60 s one
    d.later(1)
    d.r.step(OFF)
    assert len(d.docs) == 3 and d.docs[2]["suspended"] is False and d.docs[2]["since"] is None


@pytest.mark.parametrize(
    "other",
    [
        suspended.View(True, "LATCH_DAY", KILL.since),
        suspended.View(True, "KILL", "2026-12-01T14:40:00+00:00"),
        suspended.View(True, "AUTO_MARK_UNREADABLE", None),
    ],
)
def test_sent_at_once_when_what_the_marker_says_changes(other: suspended.View) -> None:
    d = Desk()
    d.r.step(KILL)
    d.later(1)
    d.r.step(other)
    assert len(d.docs) == 2 and d.docs[1]["reason_code"] == other.reason_code and d.docs[1]["since"] == other.since


def test_the_60_s_run_from_the_last_send_whatever_caused_it() -> None:
    d = Desk()
    d.r.step(OFF)
    d.later(40)
    d.r.step(KILL)  # a change, sent at 40 s
    d.run(KILL, 59)
    assert len(d.docs) == 2
    d.later(1)
    d.r.step(KILL)
    assert len(d.docs) == 3


def test_a_clock_that_went_back_sends_rather_than_waits() -> None:
    d = Desk()
    d.r.step(OFF)
    d.later(-3600)
    d.r.step(OFF)
    assert len(d.docs) == 2


# ---- a send that fails changes nothing ------------------------------------------------------------------------------
def test_the_api_down_for_ten_minutes_then_back() -> None:
    """One attempt at each 60 s, one log line when the failing starts, one when it ends, and the report after the
    api is back is the next 60 s one: within a minute, well inside the api's own limit for a report's age."""
    d = Desk()
    d.r.step(OFF)
    d.down = True
    d.run(OFF, 600)
    assert len(d.docs) == 11  # the one at the start and one a minute: nothing piles up, nothing is hurried
    assert d.events() == ["auto_suspended_report_failed"]
    assert d.logs[0][1] == {"status": None, "codes": []}
    d.down = False
    d.run(OFF, 59)
    assert len(d.docs) == 11 and d.events() == ["auto_suspended_report_failed"]
    d.run(OFF, 1)
    assert len(d.docs) == 12
    assert d.events() == ["auto_suspended_report_failed", "auto_suspended_report_recovered"]
    assert d.logs[1][1] == {"failed": 10}
    d.run(OFF, 600)
    assert len(d.docs) == 22 and len(d.logs) == 2


def test_a_second_outage_is_logged_again_once() -> None:
    d = Desk()
    d.r.step(OFF)
    for _ in range(2):
        d.down = True
        d.run(OFF, 180)
        d.down = False
        d.run(OFF, 60)
    assert d.events() == ["auto_suspended_report_failed", "auto_suspended_report_recovered"] * 2


@pytest.mark.parametrize(
    ("answer", "logged"),
    [
        ((503, ()), {"status": 503, "codes": []}),
        ((403, ("SCOPE_MISSING",)), {"status": 403, "codes": ["SCOPE_MISSING"]}),
        ((422, ("INVALID_DOCUMENT", 7)), {"status": 422, "codes": ["INVALID_DOCUMENT"]}),
        ((409, ()), {"status": 409, "codes": []}),
        (None, {"status": None, "codes": []}),
        ("ok", {"status": None, "codes": []}),
        (True, {"status": None, "codes": []}),
    ],
)
def test_any_answer_but_a_200_is_a_failed_send_logged_once_with_what_came(answer: Any, logged: Any) -> None:
    d = Desk()
    d.answers = [answer] * 5
    d.r.step(OFF)
    d.run(OFF, 240)
    assert len(d.docs) == 5 and d.logs == [("auto_suspended_report_failed", logged)]


def test_a_send_that_raises_is_a_failed_send() -> None:
    d = Desk()

    def boom(_doc: Any) -> Any:
        raise RuntimeError("no route")

    d.r = suspended.Reporter("live-main", boom, lambda: d.t, d.log, spawn=inline)
    d.r.step(OFF)
    d.run(OFF, 120)
    assert d.events() == ["auto_suspended_report_failed"]


def test_a_change_during_an_outage_is_tried_once_at_once_and_then_every_60_s() -> None:
    d = Desk()
    d.r.step(OFF)
    d.down = True
    d.later(5)
    d.r.step(KILL)
    assert len(d.docs) == 2 and d.docs[1]["suspended"] is True
    d.run(KILL, 59)
    assert len(d.docs) == 2  # not at every poll
    d.run(KILL, 1)
    assert len(d.docs) == 3 and d.events() == ["auto_suspended_report_failed"]
    d.down = False
    d.run(KILL, 60)
    assert d.docs[-1]["suspended"] is True and d.events()[-1] == "auto_suspended_report_recovered"


def test_the_step_never_raises_whatever_fails() -> None:
    d = Desk()

    def bad_clock() -> dt.datetime:
        raise RuntimeError("clock")

    def bad_log(_event: str, **_f: Any) -> None:
        raise RuntimeError("log")

    def bad_spawn(_send: Any) -> None:
        raise RuntimeError("can't start new thread")

    suspended.Reporter("live-main", d.send, bad_clock, d.log, spawn=inline).step(OFF)
    r = suspended.Reporter("live-main", d.send, lambda: d.t, bad_log, spawn=inline)
    d.down = True
    r.step(OFF)
    d.down = False
    d.later(60)
    r.step(OFF)
    r = suspended.Reporter("live-main", d.send, lambda: d.t, d.log, spawn=bad_spawn)
    for _ in range(3):
        r.step(OFF)
        d.later(60)
    assert d.events() == ["auto_suspended_report_failed"]  # a thread that cannot be started is a failed send
    r.step(object())  # type: ignore[arg-type]


# ---- the send never holds the step ----------------------------------------------------------------------------------
class Hung:
    """An api that takes the request and does not answer until told."""

    def __init__(self) -> None:
        self.entered, self.release = threading.Event(), threading.Event()
        self.calls: list[dict[str, Any]] = []
        self.threads: list[str] = []
        self.answer: Any = (200, ())

    def send(self, doc: Any) -> Any:
        self.calls.append(dict(doc))
        self.threads.append(threading.current_thread().name)
        self.entered.set()
        self.release.wait(30)
        return self.answer


def test_the_send_is_never_on_the_thread_that_asks_for_it() -> None:
    d, on = Desk(), []

    def send(_doc: Any) -> Any:
        on.append(threading.current_thread())
        return 200, ()

    d.r = suspended.Reporter("live-main", send, lambda: d.t, d.log)
    d.r.step(OFF)
    for t in threading.enumerate():
        if t.name == suspended.THREAD:
            t.join(5)
    assert len(on) == 1 and on[0] is not threading.current_thread() and on[0].daemon


def test_the_step_returns_while_the_api_hangs_and_one_send_at_most_is_in_flight() -> None:
    api = Hung()
    d = Desk()
    d.r = suspended.Reporter("live-main", api.send, lambda: d.t, d.log)  # the real thread
    d.r.step(OFF)
    assert api.entered.wait(5)
    for _ in range(50):  # fifty polls while the api holds the first send: each returns, none sends
        d.later(1)
        d.r.step(KILL if _ % 2 else OFF)
    assert len(api.calls) == 1 and not api.release.is_set()
    assert api.threads[0] != threading.current_thread().name
    api.release.set()
    for t in threading.enumerate():
        if t.name == suspended.THREAD:
            t.join(5)
    d.later(1)
    d.r.step(KILL)  # the answer is read at a step, and what changed meanwhile is sent now
    for t in threading.enumerate():
        if t.name == suspended.THREAD:
            t.join(5)
    assert len(api.calls) == 2 and api.calls[1]["suspended"] is True
    assert d.logs == []


def test_a_send_that_never_comes_back_is_left_behind_after_60_s_and_logged_as_failed() -> None:
    api = Hung()
    d = Desk()
    d.r = suspended.Reporter("live-main", api.send, lambda: d.t, d.log)
    try:
        d.r.step(OFF)
        assert api.entered.wait(5)
        d.run(OFF, 59)
        assert len(api.calls) == 1 and d.logs == []
        api.entered.clear()
        d.run(OFF, 1)  # the next 60 s one is due and the first never answered: it is left, and a new one goes
        assert api.entered.wait(5)
        assert len(api.calls) == 2
        assert d.logs == [("auto_suspended_report_failed", {"status": None, "codes": []})]
    finally:
        api.release.set()
    for t in threading.enumerate():
        if t.name == suspended.THREAD:
            t.join(5)
    d.later(1)
    d.r.step(OFF)
    assert d.events() == ["auto_suspended_report_failed", "auto_suspended_report_recovered"]  # the second's answer
    assert len(api.calls) == 2


def test_the_late_answer_of_a_send_left_behind_is_not_read_as_the_new_ones() -> None:
    """The first send hangs and is left; the second fails. The first then answers 200: nothing recovered."""
    first, gate = threading.Event(), threading.Event()
    calls: list[int] = []
    d = Desk()

    def send(_doc: Any) -> Any:
        calls.append(len(calls))
        if len(calls) == 1:
            first.set()
            gate.wait(30)
            return 200, ()
        return 503, ()

    d.r = suspended.Reporter("live-main", send, lambda: d.t, d.log)
    try:
        d.r.step(OFF)
        assert first.wait(5)
        d.run(OFF, 60)
    finally:
        gate.set()
    for t in threading.enumerate():
        if t.name == suspended.THREAD:
            t.join(5)
    d.later(1)
    d.r.step(OFF)
    assert calls == [0, 1] and d.events() == ["auto_suspended_report_failed"]


# ---- the call to the api (`ApiClient.report_suspended`) ------------------------------------------------------------
def test_api_suspended_report_is_one_signed_post_of_the_document_with_the_gateways_key() -> None:
    seen: list[httpx.Request] = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"status": "stored"})

    doc = suspended.doc("live-main", suspended.View(True, "KILL", "2026-12-01T14:31:07+00:00"), T)
    assert client(h).report_suspended(doc) == (200, ())
    assert len(seen) == 1
    req = seen[0]
    assert req.method == "POST" and req.url.path == "/ingest/auto_suspended"
    assert req.content == canonical_json(doc).encode()
    assert req.headers["Content-Type"] == "application/json"
    assert verify(req.content, req.headers, {"gateway-1": KEY}, NOW) == "gateway-1"
    assert json.loads(req.content) == {
        "schema": "quantdesk/auto_suspended@1",
        "account_ref": "live-main",
        "suspended": True,
        "reason_code": "KILL",
        "since": "2026-12-01T14:31:07+00:00",
        "ts": "2026-12-01T14:48:00+00:00",
    }


@pytest.mark.parametrize("status", [200, 201, 400, 401, 403, 409, 422, 500, 503])
def test_api_suspended_report_gives_the_status_as_it_came(status: int) -> None:
    got = client(lambda _r: httpx.Response(status)).report_suspended({"suspended": False})
    assert got == (status, ()) and suspended.delivered(got) is (status == 200)


def test_api_suspended_report_gives_the_apis_codes() -> None:
    body = {"error": "SCOPE_MISSING", "codes": ["SCOPE_MISSING"]}
    assert client(lambda _r: httpx.Response(403, json=body)).report_suspended({}) == (403, ("SCOPE_MISSING",))


@pytest.mark.parametrize("fault", [httpx.ConnectError("down"), httpx.ReadTimeout("slow"), httpx.PoolTimeout("full")])
def test_api_suspended_report_that_gets_no_answer_has_no_status_and_is_not_an_error(fault: Exception) -> None:
    def h(_req: httpx.Request) -> httpx.Response:
        raise fault

    assert client(h).report_suspended({"suspended": False}) == (None, ())
