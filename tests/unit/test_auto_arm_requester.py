"""The requester (`python -m quantdesk_execution.auto_arm request|state`): its own key, one route.

`request` sends ONE request a night and never a second one: its mark is on the disk before the request leaves, and a
lost answer is never sent again. It does not judge whether the night is green: the api does. `state` prints the
state document from the api's `auto` object, and nothing when that cannot be read."""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.publish import verify

from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.auto_arm import lock, requester

KEY = SecretStr("r" * 32)
SHA = "ab" * 32
T = dt.datetime(2026, 12, 1, 9, 48, 30, tzinfo=ET)


class Api:
    """The api's side of the wire: what it was sent, and what it answers."""

    def __init__(self, *answers: Any) -> None:
        self.seen: list[httpx.Request] = []
        self.answers = list(answers)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.seen.append(req)
        a = self.answers.pop(0) if self.answers else httpx.Response(200, json={"status": "armed"})
        if isinstance(a, Exception):
            raise a
        assert isinstance(a, httpx.Response)
        return a

    def client(self, now: dt.datetime = T) -> ApiClient:
        return ApiClient("http://api:8000", "auto-arm", KEY, transport=httpx.MockTransport(self), clock=now.timestamp)


def decision(folder: Path, day: str = "2026-12-01", **over: Any) -> None:
    folder.mkdir(exist_ok=True)
    doc = {"schema": "quantdesk-infra/arm-decision@1", "ny_date": day, "figures_sha256": SHA, "green": True}
    (folder / f"{day}.json").write_text(json.dumps({**doc, **over}))


def ask(tmp: Path, api: Api, now: dt.datetime = T) -> requester.Result:
    return requester.request(api.client(now), "live-main", tmp / "decisions", tmp / "state", now)


@pytest.fixture
def night(tmp_path: Path) -> Path:
    decision(tmp_path / "decisions")
    (tmp_path / "state").mkdir()
    return tmp_path


# ---- request ---------------------------------------------------------------------------------------------------------
def test_requester_sends_one_signed_request_on_the_one_route(night: Path) -> None:
    api = Api()
    got = ask(night, api)
    assert got.result == "requested" and got.status == 200 and got.exit_code == 0
    assert len(api.seen) == 1
    req = api.seen[0]
    assert req.method == "POST" and req.url.path == "/control/auto_arm"
    assert json.loads(req.content) == {"account_ref": "live-main", "ny_date": "2026-12-01", "figures_sha256": SHA}
    assert verify(req.content, req.headers, {"auto-arm": KEY}, T.timestamp()) == "auto-arm"


def test_requester_never_sends_twice_in_a_night(night: Path) -> None:
    api = Api()
    assert ask(night, api).result == "requested"
    for s in (5, 60, 300):
        again = ask(night, api, T + dt.timedelta(seconds=s))
        assert again.result == "already_sent" and again.exit_code != 0
    assert len(api.seen) == 1


def test_requester_mark_is_on_the_disk_before_the_request_leaves(night: Path) -> None:
    marks: list[bool] = []

    def h(_req: httpx.Request) -> httpx.Response:
        marks.append((night / "state" / requester.MARK_FILE).exists())
        return httpx.Response(200)

    c = ApiClient("http://api:8000", "auto-arm", KEY, transport=httpx.MockTransport(h), clock=T.timestamp)
    requester.request(c, "live-main", night / "decisions", night / "state", T)
    assert marks == [True]


@pytest.mark.parametrize(
    ("answer", "result"),
    [
        (httpx.Response(403, json={"status": "refused", "codes": ["DECISION_RED"]}), "refused"),
        (httpx.Response(409, json={"error": {"codes": ["ALREADY_ATTEMPTED"]}}), "refused"),
        (httpx.Response(401), "refused"),
        (httpx.Response(500), "unclear"),
        (httpx.Response(503), "unclear"),
        (httpx.Response(302), "unclear"),
        (httpx.ConnectError("down"), "unclear"),
        (httpx.ReadTimeout("slow"), "unclear"),
    ],
)
def test_requester_a_refusal_or_a_lost_answer_is_never_sent_again(night: Path, answer: Any, result: str) -> None:
    api = Api(answer)
    got = ask(night, api)
    assert got.result == result and got.exit_code != 0
    assert ask(night, api, T + dt.timedelta(seconds=30)).result == "already_sent"
    assert len(api.seen) == 1


def test_requester_reports_the_apis_codes_of_a_refusal(night: Path) -> None:
    got = ask(night, Api(httpx.Response(403, json={"status": "refused", "codes": ["DECISION_STALE", "KILL_IN_FORCE"]})))
    assert got.codes == ("DECISION_STALE", "KILL_IN_FORCE") and got.status == 403


@pytest.mark.parametrize("hms", [(9, 47, 59), (9, 55, 0), (9, 30, 0), (10, 0, 0), (16, 0, 0), (0, 0, 0)])
def test_requester_outside_the_window_sends_nothing_and_does_not_use_the_night(
    night: Path, hms: tuple[int, int, int]
) -> None:
    api = Api()
    got = ask(night, api, T.replace(hour=hms[0], minute=hms[1], second=hms[2]))
    assert got.result == "outside_window" and api.seen == [] and got.exit_code != 0
    assert not (night / "state" / requester.MARK_FILE).exists()
    assert ask(night, api).result == "requested"  # the night's one request is still there


@pytest.mark.parametrize("hms", [(9, 48, 0), (9, 54, 59)])
def test_requester_the_window_is_0948_to_before_0955_new_york(night: Path, hms: tuple[int, int, int]) -> None:
    assert ask(night, Api(), T.replace(hour=hms[0], minute=hms[1], second=hms[2])).result == "requested"


def test_requester_does_not_judge_green(night: Path) -> None:
    """A decision that says red is still sent: refusing it is the api's work, with the api's codes."""
    decision(night / "decisions", green=False, red=["no_kill"], items={"no_kill": "kill"})
    api = Api(httpx.Response(403, json={"codes": ["DECISION_RED"]}))
    got = ask(night, api)
    assert len(api.seen) == 1 and got.result == "refused" and got.codes == ("DECISION_RED",)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda d: (d / "2026-12-01.json").unlink(),
        lambda d: (d / "2026-12-01.json").write_text("{"),
        lambda d: (d / "2026-12-01.json").write_text("[]"),
        lambda d: decision(d, figures_sha256="short"),
        lambda d: decision(d, figures_sha256=None),
        lambda d: decision(d, ny_date="2026-11-30"),
        lambda d: decision(d, schema="quantdesk-infra/arm-confirm@1"),
    ],
)
def test_requester_with_no_readable_decision_for_today_nothing_is_sent(night: Path, spoil: Any) -> None:
    spoil(night / "decisions")
    api = Api()
    got = ask(night, api)
    assert got.result == "no_decision" and api.seen == [] and got.exit_code != 0
    assert not (night / "state" / requester.MARK_FILE).exists()


def test_requester_yesterdays_decision_is_not_todays(tmp_path: Path) -> None:
    decision(tmp_path / "decisions", "2026-11-30")
    (tmp_path / "state").mkdir()
    api = Api()
    assert ask(tmp_path, api).result == "no_decision" and api.seen == []


def test_requester_a_mark_that_cannot_be_written_sends_nothing(night: Path) -> None:
    assert os.geteuid() != 0
    (night / "state").chmod(0o555)
    api = Api()
    try:
        got = ask(night, api)
    finally:
        (night / "state").chmod(0o755)
    assert got.result == "mark_unwritable" and api.seen == []


@pytest.mark.parametrize("content", ["", "{", "[]", '{"day": 5}'])
def test_requester_a_mark_that_cannot_be_read_sends_nothing(night: Path, content: str) -> None:
    (night / "state" / requester.MARK_FILE).write_text(content)
    api = Api()
    assert ask(night, api).result == "mark_unreadable" and api.seen == []


def test_requester_the_next_night_is_a_new_night(night: Path) -> None:
    api = Api()
    assert ask(night, api).result == "requested"
    decision(night / "decisions", "2026-12-02")
    assert ask(night, api, T + dt.timedelta(days=1)).result == "requested"
    assert len(api.seen) == 2


# ---- state -----------------------------------------------------------------------------------------------------------
AUTO = {
    "granted": True,
    "granted_at": "2026-11-30T19:00:00-05:00",
    "grant_figures_sha256": SHA,
    "night": {
        "ny_date": "2026-12-01",
        "attempted": True,
        "refused": False,
        "armed": True,
        "taken": True,
        "judged": True,
    },
    "outcome": "taken",
}


def state_of(auto: Any, now: dt.datetime = T) -> dict[str, Any] | None:
    api = Api(httpx.Response(200, json={"arms": [], **({"auto": auto} if auto is not ... else {})}))
    doc = requester.state(api.client(now), lambda: now)
    assert api.seen[0].method == "GET" and api.seen[0].url.path == "/control/state"
    return doc


def test_requester_state_is_the_document_from_the_apis_auto_object() -> None:
    assert state_of(AUTO) == {
        "schema": "quantdesk/auto-arm-state@1",
        "ny_date": "2026-12-01",
        "ts": "2026-12-01T14:48:30+00:00",
        "granted": True,
        "granted_at": "2026-11-30T19:00:00-05:00",
        "grant_figures_sha256": SHA,
        "night": AUTO["night"],
        "outcome": "taken",
        "switch": None,  # this api gave none
    }


@pytest.mark.parametrize("auto", [{**AUTO, "granted": False, "granted_at": None}, {"granted": False}])
def test_requester_state_has_no_time_of_a_yes_when_the_api_gives_none(auto: Any) -> None:
    doc = state_of(auto)
    assert doc is not None and doc["granted_at"] is None


@pytest.mark.parametrize("granted", [False, None, "true", 1, "yes"])
def test_requester_state_granted_is_true_only_for_exactly_true(granted: Any) -> None:
    doc = state_of({**AUTO, "granted": granted})
    assert doc is not None and doc["granted"] is False


def test_requester_state_passes_on_only_a_well_formed_hash_and_an_object_night() -> None:
    doc = state_of({**AUTO, "grant_figures_sha256": "zz", "night": "tonight"})
    assert doc is not None and doc["grant_figures_sha256"] is None and doc["night"] is None


@pytest.mark.parametrize("word", ["pending", "taken", "did_not_arm"])
def test_requester_state_passes_on_the_apis_own_word_for_the_night(word: str) -> None:
    """With `taken` and an arming not in force any more, the host tells "taken, then let go" from "never taken"."""
    doc = state_of({**AUTO, "outcome": word})
    assert doc is not None and doc["outcome"] == word


NOT_WORDS: list[Any] = [None, "", "armed", "Taken", "taken ", True, 1, ["taken"], {}]


@pytest.mark.parametrize("over", [{}, *({"outcome": x} for x in NOT_WORDS)])
def test_requester_state_leaves_out_a_word_the_api_did_not_give_or_that_is_not_known(over: dict[str, Any]) -> None:
    doc = state_of({**{k: v for k, v in AUTO.items() if k != "outcome"}, **over})
    assert doc is not None and "outcome" not in doc


@pytest.mark.parametrize("auto", [..., None, "x", [], 5])
def test_requester_state_with_no_auto_object_is_no_document(auto: Any) -> None:
    assert state_of(auto) is None


@pytest.mark.parametrize("answer", [httpx.Response(503), httpx.Response(200, json=[]), httpx.ConnectError("down")])
def test_requester_state_that_cannot_be_read_is_no_document(answer: Any) -> None:
    assert requester.state(Api(answer).client(), lambda: T) is None


# ---- the command -----------------------------------------------------------------------------------------------------
def run(tmp: Path, argv: list[str], api: Api, now: dt.datetime = T) -> tuple[int, list[str]]:
    out: list[str] = []
    env = {
        "QD_ACCOUNT_REF": "live-main",
        "QD_AUTO_ARM_DECISIONS": str(tmp / "decisions"),
        "QD_AUTO_ARM_STATE": str(tmp / "state"),
    }
    code = requester.main(argv, env, client=lambda _s: api.client(now), now=lambda: now, out=out.append)
    return code, out


def test_requester_command_request_prints_one_line_and_exits_zero_only_when_requested(night: Path) -> None:
    code, out = run(night, ["request"], Api())
    assert code == 0 and len(out) == 1
    assert json.loads(out[0]) == {"result": "requested", "ny_date": "2026-12-01", "status": 200, "codes": []}
    code, out = run(night, ["request"], Api())
    assert code != 0 and json.loads(out[0])["result"] == "already_sent"


def test_requester_command_state_prints_the_document(night: Path) -> None:
    code, out = run(night, ["state"], Api(httpx.Response(200, json={"auto": AUTO})))
    assert code == 0 and json.loads(out[0])["schema"] == "quantdesk/auto-arm-state@1"


def test_requester_command_state_prints_nothing_when_it_cannot_be_read(night: Path) -> None:
    code, out = run(night, ["state"], Api(httpx.Response(503)))
    assert code != 0 and out == []


@pytest.mark.parametrize("argv", [[], ["arm"], ["request", "now"], ["state", "--force"]])
def test_requester_command_knows_two_words_only(night: Path, argv: list[str]) -> None:
    api = Api()
    code, out = run(night, argv, api)
    assert code != 0 and out == [] and api.seen == []


def test_requester_command_needs_an_account(night: Path) -> None:
    api = Api()
    code = requester.main(["request"], {}, client=lambda _s: api.client(), now=lambda: T, out=lambda _s: None)
    assert code != 0 and api.seen == []


def test_requester_has_one_key_of_its_own_and_reads_no_other_secret(tmp_path: Path) -> None:
    assert set(requester.RequesterSecrets.model_fields) == {"qd_auto_arm_key"}
    (tmp_path / "qd_auto_arm_key").write_text("k" * 32)
    (tmp_path / "qd_publish_key").write_text("the gateway's own")
    s = requester.RequesterSecrets.load(secrets_dir=tmp_path)
    assert s.qd_auto_arm_key.get_secret_value() == "k" * 32 and not hasattr(s, "qd_publish_key")


# ---- two starts, an answer that is no answer, the time of the state --------------------------------------------------------
def test_requester_two_starts_at_the_same_moment_send_once(night: Path) -> None:
    api, gate, got = Api(), threading.Barrier(8), []

    def one() -> None:
        gate.wait()
        got.append(ask(night, api).result)

    for _ in range(10):
        (night / "state" / requester.MARK_FILE).unlink(missing_ok=True)
        api.seen.clear()
        got.clear()
        ts = [threading.Thread(target=one) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert len(api.seen) == 1 and sorted(got) == ["already_sent"] * 7 + ["requested"]


def test_requester_a_mark_another_start_holds_sends_nothing(night: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("quantdesk_execution.auto_arm.lock.WAIT_S", 0.02)
    api = Api()
    with lock.locked(night / "state") as held:
        assert held and ask(night, api).result == "mark_unwritable"
    assert api.seen == [] and ask(night, api).result == "requested"


@pytest.mark.parametrize("body", [b"", b"<html>", b"[]", b"null", b"[" * 100_000, b"\xff\xfe"])
def test_requester_a_200_that_is_not_the_apis_document_is_unclear(night: Path, body: bytes) -> None:
    api = Api(httpx.Response(200, content=body))
    got = ask(night, api)
    assert got.result == "unclear" and got.status == 200 and got.exit_code == 1
    assert ask(night, api).result == "already_sent" and len(api.seen) == 1


@pytest.mark.parametrize("body", [b"", b"<html>", b"[" * 100_000, b"\xff\xfe"])
def test_requester_command_state_with_an_answer_that_is_not_json_prints_nothing(night: Path, body: bytes) -> None:
    code, out = run(night, ["state"], Api(httpx.Response(200, content=body)))
    assert code == 1 and out == []


def test_requester_state_carries_the_time_of_the_answer(night: Path) -> None:
    at = [T]

    def slow(_req: httpx.Request) -> httpx.Response:
        at[0] = T + dt.timedelta(seconds=3)
        return httpx.Response(200, json={"auto": {"granted": True}})

    api = ApiClient("http://api:8000", "auto-arm", KEY, transport=httpx.MockTransport(slow), clock=T.timestamp)
    out: list[str] = []
    env = {"QD_ACCOUNT_REF": "live-main"}
    assert requester.main(["state"], env, client=lambda _e: api, now=lambda: at[0], out=out.append) == 0
    assert dt.datetime.fromisoformat(json.loads(out[0])["ts"]) == T + dt.timedelta(seconds=3)


# ---- `switch`: the api's `auto.switch`, for the host ---------------------------------------------------------------
STOP: dict[str, Any] = {"action": "disarm", "reason": "CLOCK_SKEW", "ts": "2026-12-01T15:10:00.004512+00:00"}
SEEN = "2026-12-01T14:48:00+00:00"


def shown(state: Any, **over: Any) -> dict[str, Any]:
    """`auto.switch` as the api writes it (`suspended.switch` and `standing.ended_by`)."""
    return {"state": state, "reason_code": None, "since": None, "reported_at": SEEN, "ended_by": None, **over}


def switch_of(given: Any) -> Any:
    doc = state_of({**AUTO, "switch": given})
    assert doc is not None and set(doc) >= {"granted", "night", "switch"}
    assert {k: v for k, v in doc.items() if k != "switch"} == {k: v for k, v in PLAIN.items() if k != "switch"}
    return doc["switch"]


PLAIN = state_of(AUTO) or {}


@pytest.mark.parametrize(
    ("given", "want"),
    [
        (shown("on"), {"state": "on", "ended_by": None}),
        (shown("not_known"), {"state": "not_known", "ended_by": None}),
        (shown("suspended", reason_code="KILL", since=SEEN), {"state": "suspended", "ended_by": None}),
        (shown("off"), {"state": "off", "ended_by": None}),  # the owner withdrew it, or never gave one
        (shown("off", reported_at=None, ended_by=STOP), {"state": "off", "ended_by": STOP}),
        (shown("off", ended_by={**STOP, "action": "kill"}), {"state": "off", "ended_by": {**STOP, "action": "kill"}}),
        (shown("off", ended_by={**STOP, "reason": None}), {"state": "off", "ended_by": {**STOP, "reason": None}}),
    ],
    ids=["on", "not_known", "suspended", "withdrawn", "disarm", "kill", "a_row_with_no_reason"],
)
def test_requester_state_carries_the_switch_and_what_ended_it(given: Any, want: Any) -> None:
    assert switch_of(given) == want


def test_requester_state_a_missing_ended_by_is_not_read_as_withdrawn_by_the_owner() -> None:
    """For the host a null there means that the owner switched it off by hand."""
    given = shown("off")
    del given["ended_by"]
    assert switch_of(given) is None


@pytest.mark.parametrize("state", [None, "", "On", "on ", "paused", True, 1, ["on"], {"state": "on"}, ...])
def test_requester_state_a_switch_with_no_known_word_is_null_as_a_whole(state: Any) -> None:
    given = shown(state)
    if state is ...:
        del given["state"]
    assert switch_of(given) is None


@pytest.mark.parametrize("given", [None, "on", True, 1, [], ["on"], {}])
def test_requester_state_a_switch_that_is_no_such_object_is_null(given: Any) -> None:
    assert switch_of(given) is None


BAD: dict[str, list[Any]] = {
    "action": [None, "", 5, ["disarm"], "x" * 65],
    "reason": ["", 5, False, ["KILL"], {}, "x" * 65],
    "ts": [None, "", 5, "yesterday", "2026-12-01", "2026-12-01T15:10:00", "x" * 65],
}
DAMAGED: list[Any] = [
    *("", "kill", False, 0, 1, [], [STOP], {}),
    *({k: v for k, v in STOP.items() if k != gone} for gone in STOP),
    {**STOP, "more": 1},
    *({**STOP, k: v} for k, values in BAD.items() for v in values),
]


@pytest.mark.parametrize("ended_by", DAMAGED, ids=range(len(DAMAGED)))
def test_requester_state_a_damaged_ended_by_makes_the_whole_switch_null(ended_by: Any) -> None:
    assert switch_of(shown("off", ended_by=ended_by)) is None


def test_requester_state_the_longest_switch_leaves_the_line_under_the_hosts_limit(night: Path) -> None:
    """The host takes no line of more than 2,000 characters: a long word there must not cost it the whole document."""
    stop = {"action": "a" * 64, "reason": "\u20ac" * 64, "ts": "2026-12-01T15:10:00.123456+00:00"}
    api = Api(httpx.Response(200, json={"arms": [], "auto": {**AUTO, "switch": shown("off", ended_by=stop)}}))
    code, out = run(night, ["state"], api)
    assert code == 0 and json.loads(out[0])["switch"]["ended_by"] == stop and len(out[0]) <= 2000
