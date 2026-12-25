"""The automatic arming never stands in front of a poll's protective work: its api calls are the last thing in a poll,
one a poll, and what the judgement needs of the api came with the poll's own read of the arming."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from quantdesk_execution.auto_arm import night
from unit import auto_arm_rig as proto
from unit.auto_arm_world import World
from unit.test_auto_arm_api import client
from unit.test_auto_arm_holes import take, taken_and_confirmed

SLOW_S = 2.6


def _noted(into: list[str], name: str, then: Callable[..., Any]) -> Callable[..., Any]:
    def call(*a: Any) -> Any:
        into.append(name)
        return then(*a)

    return call


def _slow(r: Any, calls: list[str]) -> None:
    """Every api call takes 2.6 s and, but for the arming's read, brings nothing."""

    def f(name: str, then: Callable[[], Any]) -> Callable[..., Any]:
        def g(*_a: Any) -> Any:
            calls.append(name)
            proto.later(r, SLOW_S)
            return then()

        return g

    def down() -> Any:
        raise ConnectionError

    r.gw.arm_source = f("arm_source", lambda: r.arm_record)
    r.gw.report_disarm = f("report_disarm", lambda: False)
    if r.gw.auto.wired:
        r.chain._auto_state = f("auto_state", down)
        r.chain._report_take = f("report_take", lambda: (None, ()))


def _first_sells(tmp: Path, who: str, why: str) -> tuple[dict[str, float], list[list[str]]]:
    """A restart with a trade open: when, from the first poll's start, each kind of sell leaves; the calls a poll."""
    r: Any = proto.rig(tmp)
    if who == "auto":
        taken_and_confirmed(r)
    else:
        r.arm(env="paper", issued_at=r.clock().isoformat())
    r.entered(qty=1)
    proto.later(r, 5)
    r.beat()
    r.gw.poll()
    r.restart()
    calls: list[str] = []
    _slow(r, calls)
    r.quotes.set("ABC", "19.99", "20.01")
    if why == "flatten":
        r.kill(3)
        proto.touch(r)
    else:
        for o in r.b.resting_stops("ABC"):
            o.status = "canceled"
    start = r.clock()
    at: dict[str, float] = {}
    each: list[list[str]] = []
    r.b.on_place.append(lambda q: at.setdefault(q.type, (r.clock() - start).total_seconds()))
    for _ in range(4):
        calls.clear()
        r.beat()
        r.gw.poll()
        each.append(list(calls))
        proto.later(r, 2)
    return at, each


@pytest.mark.parametrize("why", ["flatten", "stop_missing"])
def test_order_after_a_restart_a_sell_leaves_as_early_as_under_the_owners_arming(tmp_path: Path, why: str) -> None:
    owner, _ = _first_sells(tmp_path / "o", "owner", why)
    auto, each = _first_sells(tmp_path / "a", "auto", why)
    assert min(auto.values()) == min(owner.values()) == SLOW_S  # after the arming's own read, as under the owner's
    for calls in each:
        assert sum(c in ("auto_state", "report_take") for c in calls) <= 1


def test_order_a_refusal_and_a_take_are_told_after_the_protective_work(tmp_path: Path) -> None:
    for name, kill in (("taken", False), ("refused", True)):
        r: Any = proto.rig(tmp_path / name)
        if kill:
            r.kill(1)
        order: list[str] = []
        apply, send = r.gw.kill.apply, r.chain._report_take
        r.gw.kill.apply = _noted(order, "protect", apply)
        r.chain._report_take = _noted(order, "report", send)
        take(r)
        assert order == ["protect", "report"] and r.take_reports[0]["taken"] is not kill


def test_order_settling_a_judgement_asks_nothing_of_the_api(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle([])
    assert w.reports == [] and w.night().status == night.TAKEN
    w.chain.step(rec)
    assert [d["taken"] for d in w.reports] == [True]


def test_order_one_report_a_poll_and_the_state_is_not_asked_in_the_same_poll(tmp_path: Path) -> None:
    w = World(tmp_path)
    calls: list[str] = []
    w.chain._auto_state = _noted(calls, "state", w.chain._auto_state)
    w.chain._report_take = _noted(calls, "report", lambda _d: (None, ()))
    w.chain.suspend("CLOCK_SKEW")
    now, until = w.t, w.t.replace(hour=16).isoformat()
    for i in range(3):
        w.chain._owe(w.t.date().isoformat(), f"issued-{i}", ("X",), until, now)
    each = []
    for _ in range(40):
        calls.clear()
        w.chain.step(None)
        each.append(list(calls))
        w.later(1)
    assert all(len(c) <= 1 for c in each)
    assert each[:3] == [["report"]] * 3 and ["state"] in each  # each told at once in its turn; the state in between


def test_order_a_report_the_api_refuses_lets_the_arming_go_in_the_poll_that_picks_it_up(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.report_answers = [(409, ("NO_SUCH_ARMING",))]
    raw, rec = w.record()
    assert w.judge(raw, rec) == []
    w.chain.settle([])
    assert w.chain.step(rec) is None and w.chain.entry_codes(rec) != []
    assert w.chain.step(rec) == "drop"


# ---- the state comes with the arming's own read ----------------------------------------------------------------------
def test_order_the_state_of_the_judgement_is_the_one_the_arming_was_read_with() -> None:
    asked: list[str] = []
    auto = {"granted": True, "granted_at": "2026-11-30T19:48:00+00:00"}
    answers = [httpx.Response(200, json={"arms": [], "auto": auto}), httpx.Response(500), httpx.Response(200, json={})]

    def h(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path)
        return answers[len(asked) - 1]

    c = client(h)
    assert c.last_auto() is None  # nothing was read yet: nothing is granted
    c.arm_record("live-main")
    assert json.dumps(c.last_auto()) == json.dumps(auto) and len(asked) == 1
    with pytest.raises(Exception, match="API_HTTP_500"):
        c.arm_record("live-main")
    assert c.last_auto() is None  # an older read says nothing about now
    c.arm_record("live-main")
    assert c.last_auto() is None and len(asked) == 3
