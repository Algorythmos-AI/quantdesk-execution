"""The take holds the served arming against the owner's standing yes itself: `granted` is exactly true, and no figure of
the arming is larger than the figure the yes was given for. All figures here are invented."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.auto_arm import night
from unit import auto_arm_rig as proto
from unit.auto_arm_world import World
from unit.test_auto_arm_holes import take

AMOUNTS = ("per_trade_max_loss_usd", "per_day_max_loss_usd", "per_week_max_loss_usd", "max_positions", "max_gross_usd")
DIFFER = ["AUTO_FIGURES_DIFFER"]


@pytest.mark.parametrize("granted", [False, None, "true", 1, "yes"])
def test_figures_no_take_unless_granted_is_exactly_true(tmp_path: Path, granted: Any) -> None:
    w = World(tmp_path)
    w.auto = {**w.auto, "granted": granted}
    raw, rec = w.record()
    assert w.judge(raw, rec) == ["AUTO_NOT_GRANTED"]


def test_figures_no_take_when_the_state_does_not_say_granted(tmp_path: Path) -> None:
    w = World(tmp_path)
    del w.auto["granted"]
    raw, rec = w.record()
    assert w.judge(raw, rec) == ["AUTO_NOT_GRANTED"]


@pytest.mark.parametrize("field", AMOUNTS)
@pytest.mark.parametrize("how", ["larger", "missing", "null", "text", "true", "nan", "list"])
def test_figures_an_amount_larger_than_the_yes_or_not_readable_is_refused(tmp_path: Path, field: str, how: str) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    g = w.auto["grant_figures"]
    if how == "missing":
        del g[field]
    else:
        g[field] = {
            "larger": g[field] - 1,
            "null": None,
            "text": "many",
            "true": True,
            "nan": float("nan"),
            "list": [],
        }[how]
    assert w.judge(raw, rec) == DIFFER
    w.settle(DIFFER)
    assert w.night().status == night.REFUSED and w.reports[-1]["codes"] == DIFFER


@pytest.mark.parametrize("how", ["larger", "engine_missing", "missing", "empty", "not_a_list", "twice", "not_a_row"])
def test_figures_a_budget_larger_than_the_yes_or_not_in_it_is_refused(tmp_path: Path, how: str) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    g = w.auto["grant_figures"]
    b = g["budgets"]
    if how == "larger":
        b[1]["usd"] -= 1
    elif how == "engine_missing":
        del b[0]
    elif how == "missing":
        del g["budgets"]
    elif how == "twice":
        b.append({**b[0], "usd": b[0]["usd"] * 2})
    else:
        g["budgets"] = {"empty": [], "not_a_list": "all", "not_a_row": ["gap_hunter"]}[how]
    assert w.judge(raw, rec) == DIFFER


@pytest.mark.parametrize("figures", [None, "x", [], {}])
def test_figures_a_yes_with_no_figures_is_refused(tmp_path: Path, figures: Any) -> None:
    w = World(tmp_path)
    w.auto = {**w.auto, "grant_figures": figures}
    raw, rec = w.record()
    assert w.judge(raw, rec) == DIFFER


def test_figures_an_arming_smaller_than_the_yes_is_taken(tmp_path: Path) -> None:
    w = World(tmp_path)
    raw, rec = w.record(max_positions=1, budgets=[{"engine": "gap_hunter", "usd": 1}])
    assert w.judge(raw, rec) == []


@pytest.mark.parametrize("what", ["granted", "figures"])
def test_figures_that_would_refuse_end_a_wait_at_once(tmp_path: Path, what: str) -> None:
    w = World(tmp_path)
    raw, rec = w.record()
    if what == "granted":
        w.auto = {**w.auto, "granted": False}
    else:
        w.auto["grant_figures"]["max_positions"] = 0
    w.pre_arm = ["RECONCILE_UNCLEAN"]
    codes = w.judge(raw, rec, reconciled=False)
    assert codes is not None and "RECONCILE_UNCLEAN" in codes and len(codes) == 2


def test_figures_hook_an_arming_many_times_the_yes_is_not_taken(tmp_path: Path) -> None:
    r: Any = proto.rig(tmp_path)
    was = copy.deepcopy(r.auto["grant_figures"])
    proto.issue(r, max_gross_usd=was["max_gross_usd"] * 50)
    r.gw.poll()
    assert not r.gw.armed() and r.gw.arm_refused == DIFFER and proto.arms(r) == 0
    ok: Any = proto.rig(tmp_path / "ok")
    take(ok)
    assert ok.gw.armed()
