"""The gateway's own disarm, told to the api until the api answers (`disarm_report`). Told once and the answer lost, the
api shows the desk armed until the close and refuses the owner's own arming. A second identical report counts once there."""

from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from quantdesk_core.ids import canonical_json
from quantdesk_core.safety import DisarmReason

from quantdesk_execution import disarm_report
from quantdesk_execution.auto_arm import night
from quantdesk_execution.outbox.journal import Journal, JournalError
from quantdesk_execution.risk.latches import durable_write
from unit import auto_arm_rig as proto
from unit.auto_arm_rig import T
from unit.test_auto_arm_api import client
from unit.test_auto_arm_holes import enter, take, taken_and_confirmed
from unit.test_auto_arm_order import _noted

LOST: Any = (None, ())


class Api:
    """The api's end of the disarm report: what came, when, and what it answers (then 200)."""

    def __init__(self, r: Any, *answers: Any) -> None:
        self.r, self.answers, self.got, self.at = r, list(answers), [], []
        r.gw.report_disarm = self

    got: list[dict[str, Any]]
    at: list[dt.datetime]

    def __call__(self, rec: Any) -> Any:
        self.got.append(json.loads(json.dumps(rec)))
        self.at.append(self.r.clock())
        a = self.answers.pop(0) if self.answers else (200, ())
        if isinstance(a, Exception):
            raise a
        return a


def _armed(tmp_path: Path) -> Any:
    r: Any = proto.rig(tmp_path)
    r.arm(env="paper", issued_at=r.clock().isoformat())
    assert r.gw.armed()
    proto.later(r, 60)
    r.beat()
    r.gw.poll()
    r.pages.clear()
    return r


def _polls(r: Any, n: int, every: float = 1.0) -> None:
    for _ in range(n):
        proto.later(r, every)
        r.beat()
        r.gw.poll()


@pytest.mark.parametrize("lost", [LOST, (503, ()), (429, ()), (408, ()), False, None, ConnectionError("down")])
def test_disarm_report_is_sent_again_until_the_api_answers_and_never_changes(tmp_path: Path, lost: Any) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[lost] * 5)
    start = r.clock()
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 400)
    assert [(t - start).total_seconds() for t in api.at] == [1, 6, 16, 46, 106, 166]  # from the next poll on
    assert all(x == api.got[0] for x in api.got) and api.got[0]["ts"].startswith("2026-12-01T14:49:00")
    assert r.pages.count("DISARM_REPORT_FAILED") == 1 and "DISARM_REPORT_REFUSED" not in r.pages


def test_disarm_report_that_is_answered_is_sent_once(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 200)
    assert len(api.got) == 1 and "DISARM_REPORT_FAILED" not in r.pages


@pytest.mark.parametrize("status", [400, 402, 404, 409, 422])
def test_disarm_report_the_api_refuses_is_paged_once_and_not_sent_again(tmp_path: Path, status: int) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[(status, ("INVALID",))] * 9)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 200)
    assert len(api.got) == 1 and r.pages.count("DISARM_REPORT_REFUSED") == 1


@pytest.mark.parametrize("sender", [(401, ("UNAUTHORIZED",)), (403, ("KEY_SCOPE",)), (401, ()), (403, ())])
def test_disarm_report_whose_sender_is_refused_is_kept_paged_once_and_sent_every_60_s(
    tmp_path: Path, sender: Any
) -> None:
    """The signature, the clock, the key or its scope: that says nothing of the report, and it can be put right."""
    r = _armed(tmp_path)
    api = Api(r, *[sender] * 4)
    start = r.clock()
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 400)
    assert [(t - start).total_seconds() for t in api.at] == [1, 61, 121, 181, 241]  # the fifth is the 200
    assert all(x == api.got[0] for x in api.got)
    assert r.pages.count("DISARM_REPORT_REFUSED") == 1 and "DISARM_REPORT_FAILED" not in r.pages


def test_disarm_report_whose_sender_is_refused_goes_on_after_a_restart(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[(401, ())] * 99)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 3)
    assert len(api.got) == 1
    r.restart()
    again = Api(r)
    _polls(r, 100)
    assert again.got == api.got


@pytest.mark.parametrize("status", [401, 403])
def test_disarm_report_whose_sender_is_refused_ends_with_the_day(tmp_path: Path, status: int) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[(status, ())] * 999)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 1)
    r.clock.t = T.replace(hour=23, minute=59, second=58)
    r.beat()
    r.gw.poll()
    assert len(api.got) == 2
    _polls(r, 200)
    assert len(api.got) == 2


@pytest.mark.parametrize("status", [401, 403])
def test_disarm_report_whose_sender_is_refused_never_ends_a_later_arming(tmp_path: Path, status: int) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[(status, ())] * 99)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 2)
    r.arm_record = r.arm_doc(env="paper", issued_at=r.clock().isoformat())
    _polls(r, 200)
    assert r.gw.armed() and len(api.got) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_disarm_report_rule_for_the_sender_is_not_the_take_reports(tmp_path: Path, status: int) -> None:
    """A refused take still drops the arming, whatever the refusal speaks about."""
    r: Any = proto.rig(tmp_path)
    r.take_answer = (status, ())
    take(r)
    _polls(r, 5)
    assert not r.gw.armed() and night.read(r.data).status == night.DROPPED


def test_disarm_report_from_a_clock_ahead_of_the_apis_is_sent_again(tmp_path: Path) -> None:
    """A disarm for the clock is the one the api finds dated ahead: later it is not any more."""
    r = _armed(tmp_path)
    api = Api(r, *[(422, ("AHEAD_OF_CLOCK",))] * 3)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 100)
    assert len(api.got) == 4 and r.pages.count("DISARM_REPORT_FAILED") == 1


def test_disarm_report_is_kept_over_a_restart(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[LOST] * 99)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 3)
    n = len(api.got)
    r.restart()
    again = Api(r)
    _polls(r, 30)
    assert n >= 1 and again.got == [api.got[0]]
    r.restart()
    third = Api(r)
    _polls(r, 30)
    assert third.got == []  # answered: gone from the disk too


def test_disarm_report_is_on_the_disk_before_it_leaves(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    seen: list[str] = []

    def look(_rec: Any) -> Any:
        seen.append((r.data / disarm_report.FILE).read_text())
        return 200, ()

    r.gw.report_disarm = look
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 1)
    assert "CLOCK_SKEW" in seen[0]


def test_disarm_report_of_a_day_that_is_over_is_not_sent(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[LOST] * 999)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 1)
    r.clock.t = T.replace(hour=23, minute=59, second=58)
    r.beat()
    r.gw.poll()
    n = len(api.got)
    assert n == 2
    _polls(r, 100)
    assert len(api.got) == n
    r.restart()
    assert Api(r).got == []
    _polls(r, 5)
    assert r.gw.report_disarm.got == []


def test_disarm_report_is_dropped_when_the_api_serves_a_later_arming(tmp_path: Path) -> None:
    """The api ends the arming it holds at any disarm it hears, whatever that one's time: the owner disarmed there and
    armed again by hand, and the late report of the old stop must not end that."""
    r = _armed(tmp_path)
    api = Api(r, *[LOST] * 99)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 2)
    n = len(api.got)
    r.arm_record = r.arm_doc(env="paper", issued_at=r.clock().isoformat())
    _polls(r, 100)
    assert r.gw.armed() and len(api.got) == n


def test_disarm_report_goes_on_while_the_api_serves_the_same_arming_or_none(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[LOST] * 3)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 6)
    r.arm_record = None
    _polls(r, 60)
    assert len(api.got) == 4


def test_disarm_report_after_a_start_that_had_not_read_the_arming_yet(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    r.restart()
    api = Api(r, *[LOST] * 2)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)  # before the first poll: which arming the api serves is not known
    _polls(r, 30)
    assert len(api.got) == 3


def test_disarm_report_every_disarm_of_the_night_is_told(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r, *[LOST] * 4)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    r.gw.disarm(DisarmReason.LATCH)
    _polls(r, 200)
    told = [x["reason_code"] for x in api.got[-2:]]
    assert len(api.got) == 6 and set(told) == {"CLOCK_SKEW", "LATCH"}


def test_disarm_report_one_call_a_poll_after_the_protective_work_never_with_a_take_report(tmp_path: Path) -> None:
    """The api answers nothing. The take is never noted, a fault disarms; then every poll makes one call at most."""
    r: Any = proto.rig(tmp_path)
    r.take_answer = LOST
    calls: list[str] = []
    api = Api(r, *[LOST] * 999)
    r.gw.report_disarm = _noted(calls, "disarm", api)
    r.take_sink = _noted(calls, "take", lambda _d: LOST)
    r.gw.kill.apply = _noted(calls, "protect", r.gw.kill.apply)
    take(r)
    r.contracts_ok = False  # a stop that the poll itself finds, before its protective work
    each = []
    for _ in range(200):
        calls.clear()
        _polls(r, 1)
        each.append(list(calls))
    assert each[0] == ["protect", "disarm"]
    assert all(len(c) <= 2 and c[0] == "protect" for c in each)
    assert sum("take" in c for c in each) >= 1 and sum("disarm" in c for c in each) >= 4
    r.clock.t += dt.timedelta(seconds=120)  # both are due again in the same poll: the disarm first, alone
    both = []
    for _ in range(2):
        calls.clear()
        _polls(r, 1)
        both.append(list(calls))
    assert both == [["protect", "disarm"], ["protect", "take"]]


def test_disarm_report_of_a_kill_under_the_automatic_arming_leaves_in_that_poll(tmp_path: Path) -> None:
    r: Any = proto.rig(tmp_path)
    taken_and_confirmed(r)
    api = Api(r, LOST)
    r.kill(1)
    proto.touch(r)
    _polls(r, 1)
    assert [x["reason_code"] for x in api.got] == ["OWNER"]
    _polls(r, 10)
    assert len(api.got) == 2


def test_disarm_report_leaves_also_when_the_poll_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _armed(tmp_path)
    api = Api(r)
    r.contracts_ok = False

    def boom() -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(r.gw, "_watch_conditions", boom)
    with pytest.raises(RuntimeError):
        _polls(r, 1)
    assert len(api.got) == 1


def test_disarm_report_a_poll_never_waits_for_the_api(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    held: list[Any] = []
    api = Api(r)
    r.gw.disarm_told.spawn = held.append
    r.contracts_ok = False
    _polls(r, 9)
    assert len(held) == 1 and api.got == []  # one at a time
    _polls(r, 2)
    assert len(held) == 2 and "DISARM_REPORT_FAILED" in r.pages  # after 10 s it is left behind
    held[1]()
    _polls(r, 200)
    assert len(held) == 2


def test_disarm_report_by_default_leaves_on_a_thread_of_its_own() -> None:
    names: list[str] = []
    done = threading.Event()

    def run() -> None:
        names.append(threading.current_thread().name)
        done.set()

    disarm_report.send_thread(run)
    assert done.wait(5) and names == [disarm_report.THREAD]


@pytest.mark.parametrize("text", ["{", "[]", '{"reports": 5}', '{"reports": [5]}', '{"reports": [{"doc": {}}]}'])
def test_disarm_report_file_that_cannot_be_read_is_paged(tmp_path: Path, text: str) -> None:
    r = _armed(tmp_path)
    (r.data / disarm_report.FILE).write_text(text)
    r.restart()
    api = Api(r)
    _polls(r, 3)
    assert api.got == [] and r.pages.count("DISARM_REPORT_FAILED") == 1  # the api may show an arming nobody holds


def test_disarm_report_that_cannot_be_kept_is_still_sent_and_is_paged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = _armed(tmp_path)
    api = Api(r, LOST)

    def full(*_a: Any) -> None:
        raise OSError(28, "full")

    monkeypatch.setattr(disarm_report, "durable_write", full)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 10)
    assert len(api.got) == 2 and "DISARM_FILE_UNWRITABLE" in r.pages


@pytest.mark.parametrize("answers", [(), (LOST,)])
def test_disarm_report_a_job_beside_the_gateway_leaves_the_file_alone(tmp_path: Path, answers: tuple[Any, ...]) -> None:
    r = _armed(tmp_path)
    Api(r, *[LOST] * 9)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    before = (r.data / disarm_report.FILE).read_bytes()
    r.build(job=True)
    api = Api(r, *answers)
    r.gw.disarm(DisarmReason.JOURNAL_FAILURE)
    assert [x["reason_code"] for x in api.got] == ["JOURNAL_FAILURE"]
    assert (r.data / disarm_report.FILE).read_bytes() == before


def _down(r: Any, down: bool = True) -> None:
    r.arm_down = down


def _again(r: Any) -> None:
    """The owner disarmed at the console and armed again by hand: the api serves the new arming."""
    r.arm_record = r.arm_doc(env="paper", issued_at=r.clock().isoformat())


@pytest.mark.parametrize("raises", [False, True])
def test_disarm_report_leaves_only_in_a_poll_that_read_the_arming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raises: bool
) -> None:
    """The read fails and a report would get through: it may end an arming that this service has not seen."""
    r = _armed(tmp_path)
    api = Api(r, *[LOST] * 2)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 1)
    assert len(api.got) == 1
    _down(r)
    _again(r)
    if raises:
        monkeypatch.setattr(r.gw, "_watch_conditions", lambda: 1 / 0)
        for _ in range(100):
            with pytest.raises(ZeroDivisionError):
                _polls(r, 1)
        monkeypatch.undo()
    else:
        _polls(r, 100)
    assert len(api.got) == 1
    _down(r, False)
    _polls(r, 100)
    assert r.gw.armed() and len(api.got) == 1


def test_disarm_report_of_a_poll_whose_read_failed_is_not_let_out_by_an_earlier_good_read(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r)
    _down(r)
    r.contracts_ok = False  # the poll finds the fault itself
    _polls(r, 5)
    assert not r.gw.armed() and api.got == []
    _down(r, False)
    _polls(r, 1)
    assert [x["reason_code"] for x in api.got] == ["CONTRACT_MISMATCH"]


def test_disarm_report_of_a_kill_leaves_only_after_a_good_read(tmp_path: Path) -> None:
    r: Any = proto.rig(tmp_path)
    taken_and_confirmed(r)
    api = Api(r)
    _down(r)
    r.kill(1)
    proto.touch(r)
    _polls(r, 5)
    assert "OWNER" in r.gw.disarmed and api.got == []
    _down(r, False)
    _polls(r, 1)
    assert [x["reason_code"] for x in api.got] == ["OWNER"]


def test_disarm_report_that_waits_for_a_good_read_is_paged_once(tmp_path: Path) -> None:
    """The api shows armed until it hears, whichever of the two calls does not get through."""
    r = _armed(tmp_path)
    api = Api(r)
    _down(r)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 100)
    assert api.got == [] and r.pages.count("DISARM_REPORT_FAILED") == 1
    _down(r, False)
    _polls(r, 100)
    assert len(api.got) == 1 and r.pages.count("DISARM_REPORT_FAILED") == 1


def test_disarm_report_answer_is_heard_in_a_poll_whose_read_failed(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    api = Api(r)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 1)
    _down(r)
    _polls(r, 1)
    assert len(api.got) == 1 and json.loads((r.data / disarm_report.FILE).read_text()) == {"reports": []}


@pytest.mark.parametrize("ahead_min", [-20, 0, 20])
@pytest.mark.parametrize("restart", [False, True])
def test_disarm_report_from_before_the_first_read_never_ends_an_arming_this_service_did_not_take(
    tmp_path: Path, ahead_min: int, restart: bool
) -> None:
    """No clock is asked: the disarm's time is this host's and the arming's the api's."""
    r = _armed(tmp_path)
    _down(r)
    r.restart()
    api = Api(r)
    proto.later(r, 60 * ahead_min)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 3)
    proto.later(r, -60 * ahead_min)
    if restart:
        r.restart()
        api = Api(r)
    _again(r)
    _down(r, False)
    _polls(r, 100)
    assert r.gw.armed() and api.got == []


def test_disarm_report_from_before_the_first_read_is_of_the_arming_in_the_journal(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    _down(r)
    r.restart()
    api = Api(r)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 3)
    _down(r, False)
    _polls(r, 1)
    assert [x["reason_code"] for x in api.got] == ["CLOCK_SKEW"]


def test_disarm_report_from_before_the_first_read_is_kept_while_the_api_serves_none(tmp_path: Path) -> None:
    """None served now, then his new arming: still the journal's arming that it is about."""
    r = _armed(tmp_path)
    _down(r)
    r.restart()
    api = Api(r, *[LOST] * 99)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    r.arm_record = None
    _down(r, False)
    _polls(r, 30)
    n = len(api.got)
    _again(r)
    _polls(r, 100)
    assert n >= 2 and r.gw.armed() and len(api.got) == n


@pytest.mark.parametrize("serves", [False, True])
def test_disarm_report_from_before_the_first_read_with_nothing_journalled_is_dropped(
    tmp_path: Path, serves: bool
) -> None:
    r: Any = proto.rig(tmp_path)
    r.restart()
    api = Api(r)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    if serves:
        _again(r)
    _polls(r, 100)
    assert api.got == [] and json.loads((r.data / disarm_report.FILE).read_text()) == {"reports": []}


@pytest.mark.parametrize("started", [False, True])
def test_disarm_report_outside_a_poll_waits_for_the_next_one_on_the_disk(tmp_path: Path, started: bool) -> None:
    """A journal that fails at the exit itself: the sell does not wait for the api."""
    r = _armed(tmp_path)
    if started:
        r.restart()
    api = Api(r)
    r.gw.disarm(DisarmReason.JOURNAL_FAILURE)
    assert api.got == [] and "JOURNAL_FAILURE" in (r.data / disarm_report.FILE).read_text()
    _polls(r, 1)
    assert [x["reason_code"] for x in api.got] == ["JOURNAL_FAILURE"]


def test_disarm_report_before_the_first_poll_is_added_to_what_the_last_process_owed(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    Api(r, *[LOST] * 99)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 1)
    r.restart()
    r.gw.disarm(DisarmReason.JOURNAL_FAILURE)
    r.restart()  # before any poll
    api = Api(r)
    _polls(r, 5)
    assert {x["reason_code"] for x in api.got} == {"CLOCK_SKEW", "JOURNAL_FAILURE"}


def test_disarm_report_stands_in_front_of_no_sell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The journal fails when the exit is written: the sell leaves first, then the poll's report."""
    r = _armed(tmp_path)
    r.entered(qty=1)
    _polls(r, 2)
    seen: list[str] = []
    r.gw.report_disarm = _noted(seen, "report", lambda _rec: (200, ()))
    r.b.on_place.append(lambda q: seen.append(q.side))

    def full(self: Journal, _doc: Any) -> int:
        self._fail("full")
        raise JournalError("full")

    monkeypatch.setattr(Journal, "append", full)
    r.quotes.set("ABC", "20.40", "20.42")
    r.beat()
    r.submit(r.intent("exit", qty=1, limit=20.30, stop=None, ttl=None))
    _polls(r, 1)
    assert "sell" in seen and "report" in seen and seen.index("sell") < seen.index("report")


def test_disarm_report_the_owner_can_arm_again_once_the_api_has_heard(tmp_path: Path) -> None:
    """The joined run's case: one lost answer under the automatic arming."""
    r: Any = proto.rig(tmp_path)
    taken_and_confirmed(r)
    api = Api(r, LOST)
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    _polls(r, 6)
    assert len(api.got) == 2
    r.arm_record = r.arm_doc(env="paper", issued_at=r.clock().isoformat())
    _polls(r, 3)
    assert r.gw.armed() and night.read(r.data).status == night.ENDED


def test_disarm_report_answers_come_with_status_and_codes() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/ingest/disarm"
        return httpx.Response(422, json={"error": "AHEAD_OF_CLOCK", "codes": ["AHEAD_OF_CLOCK"]})

    assert client(h).report_disarm({"type": "disarm"}) == (422, ("AHEAD_OF_CLOCK",))

    def down(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    assert client(down).report_disarm({"type": "disarm"}) == LOST


# ---- a disarm made in the very poll that first reads the arming -------------------------------------------------


def _his(r: Any, *, older: bool) -> None:
    """He armed while this service had not read it yet; `older`: its journal holds an earlier arming of his."""
    if older:
        r.arm(env="paper", issued_at=r.clock().isoformat())
        assert r.gw.armed()
    else:
        r.verify_pager()
    proto.later(r, 60)
    r.beat()
    _again(r)


def _clock_off(r: Any, off: bool = True) -> None:
    """This host's clock is two minutes away from the broker's, and the next poll is one that reads it."""
    r.b.clock_skew = dt.timedelta(minutes=2) if off else dt.timedelta(0)
    r.gw._clock_at = None


def _never_armed(r: Any, n: int) -> None:
    for _ in range(n):
        _polls(r, 1)
        assert not r.gw.armed()


@pytest.mark.parametrize("older", [False, True])
@pytest.mark.parametrize("start", [True, False])
@pytest.mark.parametrize("answers", [(), (LOST, LOST), ((400, ("INVALID",)),)])
def test_disarm_report_of_the_poll_that_first_reads_his_arming_is_told_and_holds_it(
    tmp_path: Path, older: bool, start: bool, answers: tuple[Any, ...]
) -> None:
    """The clock is read before the arming: the fault it finds is over the arming that this poll then reads, at a start
    and in a running service. Whatever the api answers and goes on serving, that arming never trades."""
    r: Any = proto.rig(tmp_path)
    _his(r, older=older)
    if start:
        r.restart()
    r.pages.clear()
    api = Api(r, *answers)
    _clock_off(r)
    _polls(r, 1)
    assert [x["reason_code"] for x in api.got] == ["CLOCK_SKEW"] and r.pages.count("DISARMED_CLOCK_SKEW") == 1
    _clock_off(r, False)
    _never_armed(r, 100)
    assert list(r.gw.disarmed) == ["CLOCK_SKEW"] and len(api.got) == max(1, answers.count(LOST) + 1)
    r.beat()
    got = r.submit(r.intent(qty=1))
    assert got.status == "refused" and "DISARMED_CLOCK_SKEW" in got.codes
    n = len(api.got)
    _again(r)
    _polls(r, 100)
    assert r.gw.armed() and len(api.got) == n


@pytest.mark.parametrize("older", [False, True])
@pytest.mark.parametrize("polls", [1, 5])
def test_disarm_report_of_the_poll_that_first_reads_his_arming_holds_it_over_a_restart(
    tmp_path: Path, older: bool, polls: int
) -> None:
    """Also when the restart comes before the arming was taken (the first poll refuses every one)."""
    r: Any = proto.rig(tmp_path)
    _his(r, older=older)
    r.restart()
    Api(r)
    _clock_off(r)
    _polls(r, 1)
    _clock_off(r, False)
    _polls(r, polls - 1)
    r.restart()
    api = Api(r)
    r.gw.disarm(DisarmReason.JOURNAL_FAILURE)  # another one writes the file again
    r.restart()
    api = Api(r)
    _never_armed(r, 30)
    assert "CLOCK_SKEW" in r.gw.disarmed and not (r.data / "armed").exists()
    told = [x["reason_code"] for x in api.got]
    # not taken yet: the first poll had not heard the answer, and a disarm outside a poll is of no arming known here
    assert told == (["CLOCK_SKEW"] if polls == 1 else ["JOURNAL_FAILURE"])
    _again(r)
    _polls(r, 5)
    assert r.gw.armed()


@pytest.mark.parametrize("start", [True, False])
def test_disarm_report_of_the_poll_that_first_reads_his_arming_holds_it_with_no_file(
    tmp_path: Path, start: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`disarms.json` cannot be written: this process remembers it, and once the arming is taken the journal does."""
    r: Any = proto.rig(tmp_path)
    _his(r, older=False)
    if start:
        r.restart()
    Api(r)

    def full(path: Path, text: str) -> None:
        if path.name == "disarms.json":
            raise OSError("full")
        durable_write(path, text)

    monkeypatch.setattr("quantdesk_execution.gateway.durable_write", full)
    _clock_off(r)
    _polls(r, 1)
    _clock_off(r, False)
    _never_armed(r, 5)
    assert not (r.data / "disarms.json").exists()
    r.restart()
    Api(r)
    _never_armed(r, 5)


def test_disarm_report_of_the_poll_that_first_reads_his_arming_never_shows_the_armed_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not even until the look at the marker that follows in the same poll."""
    r: Any = proto.rig(tmp_path)
    _his(r, older=False)
    Api(r)
    shown: list[bool] = []
    real = r.gw._mirror_marker

    def look() -> None:
        shown.append((r.data / "armed").exists())
        real()

    monkeypatch.setattr(r.gw, "_mirror_marker", look)
    _clock_off(r)
    _polls(r, 1)
    assert r.gw.arming is not None and list(r.gw.disarmed) == ["CLOCK_SKEW"] and shown == [False]


def test_disarm_report_of_the_poll_that_first_reads_his_arming_is_on_the_disk_as_that_ones(tmp_path: Path) -> None:
    r: Any = proto.rig(tmp_path)
    _his(r, older=True)
    r.restart()
    Api(r, *[LOST] * 9)
    _clock_off(r)
    _polls(r, 1)
    _clock_off(r, False)
    r.restart()
    api = Api(r)
    _polls(r, 5)
    assert [x["reason_code"] for x in api.got] == ["CLOCK_SKEW"] and not r.gw.armed()


def test_disarm_report_a_fault_found_again_in_the_poll_that_reads_his_new_arming_is_told_again(tmp_path: Path) -> None:
    """The clock was off, he armed again, and it is still off: nothing new for the old arming, a disarm of the new."""
    r = _armed(tmp_path)
    api = Api(r)
    _clock_off(r)
    _polls(r, 5)
    assert not r.gw.armed() and len(api.got) == 1
    r.pages.clear()
    _again(r)
    _clock_off(r)
    _never_armed(r, 1)
    assert [x["reason_code"] for x in api.got] == ["CLOCK_SKEW"] * 2 and r.pages.count("DISARMED_CLOCK_SKEW") == 1
    _clock_off(r, False)
    _never_armed(r, 20)
    assert len(api.got) == 2
    _again(r)
    _polls(r, 5)
    assert r.gw.armed() and len(api.got) == 2


def test_disarm_report_a_fault_found_at_every_clock_read_is_told_once_for_a_refused_arming(tmp_path: Path) -> None:
    r: Any = proto.rig(tmp_path)
    _his(r, older=False)
    r.arm_record = {**r.arm_record, "env": "live"}
    api = Api(r)
    for _ in range(10):
        _clock_off(r)
        _polls(r, 1)
    assert "ENV_MISMATCH" in r.gw.arm_refused and len(api.got) == 1 and r.pages.count("DISARMED_CLOCK_SKEW") == 1


def test_disarm_report_with_a_torn_journal_is_told_for_the_arming_the_api_serves(tmp_path: Path) -> None:
    """This service knows no arming as its own, and the api shows one that this poll read."""
    r = _armed(tmp_path)
    j = r.data / "journal" / "execution.jsonl"
    j.write_bytes(j.read_bytes()[:-20])
    r.restart()
    assert r.gw._journal_arm is None or not r.gw.j.healthy
    api = Api(r)
    _clock_off(r)
    _polls(r, 1)
    _clock_off(r, False)
    assert "CLOCK_SKEW" in [x["reason_code"] for x in api.got]
    _never_armed(r, 30)


@pytest.mark.parametrize("journalled", [False, True])
def test_disarm_report_of_a_poll_whose_own_read_failed_keeps_the_rule_of_one_outside_a_poll(
    tmp_path: Path, journalled: bool
) -> None:
    """What the api served then is not known: an arming read by a later poll may be a newer one of his."""
    r: Any = proto.rig(tmp_path)
    _his(r, older=journalled)
    r.restart()
    api = Api(r)
    _down(r)
    _clock_off(r)
    _polls(r, 1)
    _clock_off(r, False)
    _again(r)
    _down(r, False)
    _polls(r, 100)
    assert r.gw.armed() and api.got == []


def test_disarm_report_a_clock_still_off_at_the_first_good_read_is_of_the_arming_it_shows(tmp_path: Path) -> None:
    """The first poll's read failed; the next clock read, 30 s later, finds the same fault and that poll reads one."""
    r: Any = proto.rig(tmp_path)
    _his(r, older=False)
    r.restart()
    api = Api(r)
    _down(r)
    _clock_off(r)
    _polls(r, 1)
    _down(r, False)
    _clock_off(r)
    _polls(r, 1)
    _clock_off(r, False)
    _never_armed(r, 30)
    assert [x["reason_code"] for x in api.got] == ["CLOCK_SKEW"]


def test_disarm_report_after_a_poll_that_raised_is_one_outside_a_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The poll never came to its read, and is over: neither its own disarm nor the next one is of a later read."""
    r: Any = proto.rig(tmp_path)
    r.verify_pager()
    r.restart()
    api = Api(r)
    monkeypatch.setattr(r.gw, "_account_gate", lambda: 1 / 0)
    _clock_off(r)
    with pytest.raises(ZeroDivisionError):
        _polls(r, 1)
    monkeypatch.undo()
    _clock_off(r, False)
    r.gw.disarm(DisarmReason.JOURNAL_FAILURE)
    _again(r)
    _polls(r, 100)
    assert r.gw.armed() and api.got == []


def test_disarm_report_of_a_poll_that_reads_no_arming_is_of_none_that_comes_later(tmp_path: Path) -> None:
    r: Any = proto.rig(tmp_path)
    r.verify_pager()
    r.restart()
    api = Api(r)
    _clock_off(r)
    _polls(r, 1)
    _clock_off(r, False)
    _again(r)
    _polls(r, 100)
    assert r.gw.armed() and api.got == []


NO_SHAPE = [
    "null", "[]", '"x"', "7", "{", '{"arm": RAW, "codes": [1]}', '{"arm": RAW, "codes": "x"}', '{"arm": RAW, "codes": 7}',
    '{"over": null}', '{"over": {"arm": RAW, "codes": [1]}}', '{"over": {"arm": 5, "codes": {}}}', "[" * 200_000,
]  # fmt: skip
UNKNOWN_CODE = ['{"arm": RAW, "codes": {"no such": 1}}', '{"over": {"arm": RAW, "codes": {"no such": null}}}']


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("text", [*NO_SHAPE, *UNKNOWN_CODE], ids=lambda t: t[:44])
def test_disarm_file_of_another_shape_stands_in_front_of_no_stop(tmp_path: Path, text: str, restart: bool) -> None:
    """He arms while a trade is open and its stop is gone. `disarms.json` is read when his arming is taken, in front of
    the protective work: one of another shape is one that cannot be read, and a code nobody knows is still a disarm."""
    r = _armed(tmp_path)
    doc, got = enter(r, "ABC", qty=1)
    assert got.status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "20.00")
    _polls(r, 3)
    for o in r.b.resting_stops("ABC"):
        o.status = "canceled"
    _again(r)
    (r.data / "disarms.json").write_text(text.replace("RAW", json.dumps(canonical_json(r.arm_record))))
    if restart:
        r.restart()
    _polls(r, 10)
    assert len(r.b.resting_stops("ABC")) == 1
    held = text in UNKNOWN_CODE and (restart or "over" not in text)  # `over` is read at a start
    assert r.gw.arming is not None and r.gw.armed() is not held and list(r.gw.disarmed) == ["CONTRACT_MISMATCH"] * held
    if held:
        rows = [x["reason_code"] for x in r.journal.records() if x.get("type") == "disarm"]
        assert rows[-1] == "CONTRACT_MISMATCH"  # the journal's contract has no such code: a fault, as at a replay
        assert "DISARMED_CONTRACT_MISMATCH" in enter(r, "XYZ", qty=1)[1].codes  # refused, and nothing raises
        r.restart()
        _polls(r, 5)
        assert not r.gw.armed()
