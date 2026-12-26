"""An entry whose first answer was `unknown` (the broker's answer was lost) and whose outcome the service has learned since.
The engine's own read of it kept the first answer until the next restart, beside the trade's true state, and an engine
takes `unknown` first: it never took the lot over and made no exit of its own. Once the outcome is known, the read says
what it says after a restart. It is a read: the kept answers, the re-post and the guard are as they were."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.machine import S
from unit.test_t1_t2_exit_and_restart import ENGINE, polls

LOST = {"status": "unknown", "codes": ["OUTCOME_UNKNOWN"]}
KNOWN = {"status": "received", "codes": []}


def _lost(tmp: Path, *, qty: int = 1) -> tuple[Rig, dict[str, Any], Trade]:
    """An option's entry the broker has, whose answer was lost and which no lookup or list shows yet."""
    r = Rig(tmp)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
    r.quotes.set(OCC, "1.98", "2.00")
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 10_000, True
    doc = r.intent(engine=ENGINE, option=True, occ=OCC, qty=qty, limit=2.0, stop=1.5, max_loss=600, ttl=600)
    res = r.submit(doc)
    assert {"status": res.status, "codes": res.codes} == LOST
    return r, doc, r.trade(doc)


def _show(r: Rig, t: Trade) -> None:
    rec = r.b.rec(t.entry_cid)
    rec.lag, rec.hidden = 0, False


def _view(r: Rig, doc: dict[str, Any]) -> dict[str, Any]:
    v = r.gw.intent_view(doc["intent_id"], ENGINE)
    assert v is not None
    return v


def _said(v: dict[str, Any]) -> dict[str, Any]:
    return {k: v[k] for k in ("status", "codes")}


def _held(r: Rig, t: Trade) -> None:
    _show(r, t)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 20)
    assert t.state == "open" and t.held == 1


def _held_no_price(r: Rig, t: Trade) -> None:
    rows = r.b.positions
    r.b.positions = lambda *a, **k: []  # type: ignore[method-assign]
    _show(r, t)
    r.b.fill(t.entry_cid, "2.00")
    r.b.rec(t.entry_cid).avg = None
    polls(r, 4)
    r.b.positions = rows  # type: ignore[method-assign]
    assert t.filled_qty == 1 and t.avg_entry is None


def _sold(r: Rig, t: Trade) -> None:
    _held(r, t)
    r.b.fill(t.stop_broker_id, "1.50")
    polls(r, 10)
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


def _part_held(r: Rig, t: Trade) -> None:
    """Three asked, one bought, the rest withdrawn by the broker."""
    _show(r, t)
    r.b.fill(t.entry_cid, "2.00", 1)
    r.b.rec(t.entry_cid).status = "canceled"
    polls(r, 20)
    assert t.state == "open" and (t.qty, t.held) == (3, 1)


@pytest.mark.parametrize("end", [_held, _held_no_price, _sold, _part_held])
def test_ko1_a_known_outcome_is_told_as_after_a_restart(tmp_path: Path, end: Callable[[Rig, Trade], None]) -> None:
    r, doc, t = _lost(tmp_path, qty=3 if end is _part_held else 1)
    end(r, t)
    before = _view(r, doc)
    assert _said(before) == KNOWN
    r.restart()
    assert before == _view(r, doc)  # the whole record, not only the two words


def test_ko1_not_known_stays_unknown(tmp_path: Path) -> None:
    r, doc, t = _lost(tmp_path)
    leg = r.outbox.legs[t.entry_cid]
    seen = set[str]()
    for _ in range(8):
        assert _said(_view(r, doc)) == LOST
        seen.add(leg.state.value)
        polls(r, 30)
    assert seen >= {"pending_unresolved", "absent"} and t.state == "absent"  # both were really met


def test_ko1_one_that_works_stays_unknown_until_it_ends(tmp_path: Path) -> None:
    """After a restart an engine withdraws an entry that works past its time. This service does that itself, so the engine
    is not told of it: it would post a cancel it does not post today."""
    r, doc, t = _lost(tmp_path)
    _show(r, t)
    polls(r, 4)
    assert r.outbox.legs[t.entry_cid].state is S.WORKING and t.state == "entering"
    assert _said(_view(r, doc)) == LOST


def test_ko1_one_that_ended_with_nothing_bought_stays_unknown(tmp_path: Path) -> None:
    """No lot is held, and an engine told of it could buy again: something it does not do today."""
    r, doc, t = _lost(tmp_path)
    _show(r, t)
    r.b.rec(t.entry_cid).status = "canceled"
    polls(r, 20)
    assert t.state == "aborted" and t.filled_qty == 0 and r.outbox.legs[t.entry_cid].terminal
    assert _said(_view(r, doc)) == LOST


@pytest.mark.parametrize("state", ["open", "exiting", "closed"])
def test_ko1_the_trades_state_alone_does_not_make_it_known(tmp_path: Path, state: str) -> None:
    """The order itself must have an outcome."""
    r, doc, t = _lost(tmp_path)
    assert r.outbox.legs[t.entry_cid].unresolved
    t.state, t.filled_qty = state, 1
    assert _said(_view(r, doc)) == LOST


@pytest.mark.parametrize("state", ["open", "exiting", "closed"])
def test_ko1_with_nothing_bought_it_is_not_known(tmp_path: Path, state: str) -> None:
    r, doc, t = _lost(tmp_path)
    _show(r, t)
    polls(r, 4)
    assert not r.outbox.legs[t.entry_cid].unresolved and t.filled_qty == 0
    t.state = state
    assert _said(_view(r, doc)) == LOST


def test_ko1_it_stays_told_while_its_sell_is_out(tmp_path: Path) -> None:
    r, doc, t = _lost(tmp_path)
    _held(r, t)
    t.state = "exiting"
    assert _said(_view(r, doc)) == KNOWN


def test_ko1_a_late_fill_after_absent_is_told(tmp_path: Path) -> None:
    r, doc, t = _lost(tmp_path)
    polls(r, 200)
    assert t.state == "absent" and _said(_view(r, doc)) == LOST
    _show(r, t)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 130)
    assert t.state == "open" and _said(_view(r, doc)) == KNOWN


def test_ko1_it_is_a_read_and_nothing_else(tmp_path: Path) -> None:
    """The kept answer, the journal, the broker's orders and what a re-post is answered stay as they are."""
    r, doc, t = _lost(tmp_path)
    _held(r, t)
    kept, rows, placed = dict(r.gw.results), len(r.journal.records()), list(r.b.placed)
    assert _said(_view(r, doc)) == KNOWN
    assert r.gw.results == kept and r.gw.results[doc["intent_id"]].status == "unknown"
    assert len(r.journal.records()) == rows and r.b.placed == placed
    assert r.submit(doc).status == "duplicate"
    assert r.b.placed == placed and r.b.held_qty(OCC) == 1


@pytest.mark.parametrize("answer", ["accepted", "refused"])
def test_ko1_an_answer_that_was_given_is_told_as_it_was(tmp_path: Path, answer: str) -> None:
    r = Rig(tmp_path)
    if answer == "accepted":  # not armed: refused
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, occ=OCC, qty=1, limit=2.0, stop=1.5, max_loss=600, ttl=600)
    res = r.submit(doc)
    assert res.status == answer
    if answer == "accepted":
        r.b.fill(r.trade(doc).entry_cid, "2.00")
        polls(r, 10)
        assert r.trade(doc).state == "open"
    assert _said(_view(r, doc)) == {"status": answer, "codes": res.codes}


def test_ko1_with_a_part_bought_and_the_rest_still_working_it_stays_unknown(tmp_path: Path) -> None:
    r, doc, t = _lost(tmp_path, qty=3)
    _show(r, t)
    r.b.slow_cancel = True  # the rest's cancel has not landed
    r.b.fill(t.entry_cid, "2.00", 1)
    seen = 0
    for _ in range(4):
        r.gw.poll()
        if t.filled_qty == 1 and t.state == "entering":
            seen += 1
            assert _said(_view(r, doc)) == LOST
        r.clock.sleep(1)
    assert seen  # it was really met


def test_ko1_a_refusal_kept_from_a_re_post_is_told_as_it_was(tmp_path: Path) -> None:
    """The limit named in docs/engine-api.md: `state` says that the lot is held."""
    r, doc, t = _lost(tmp_path)
    polls(r, 200)
    assert t.state == "absent"
    again = r.submit(doc)
    assert again.status == "refused" and again.codes == ["NOT_PLACED"]
    _show(r, t)
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 130)
    v = _view(r, doc)
    assert _said(v) == {"status": "refused", "codes": ["NOT_PLACED"]} and v["state"] == "open"
