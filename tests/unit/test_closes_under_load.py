"""With the routine calls of the minute used up, an exit and a kill still go out, stops still rest, and no stop is
cancelled without the call that reads its cancel back (LO-4). Through the real adapter's reads and call budget."""

from __future__ import annotations

import datetime as dt
import itertools
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment
from quantdesk_core.kill import KillState

from doubles.adapter import verified_adapter
from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import CLOSE_CALLS, CLOSING_CALLS, SEND_RESERVE, RateBudget
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, option_entry, polls
from unit.test_two_stops import Watched, covered


def _full(r: Rig, net: RealReads, level: int = 100) -> None:
    """The routine window is full again whenever the gateway looks."""

    def fill() -> None:
        while net.budget.used() < level and net.budget.room(1, protective=False):
            net.budget.take()

    fill()
    r.clock.on_sleep.append(fill)


def _rig(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    return r


def _close(r: Rig, how: str, seconds: float) -> tuple[float, float]:
    """Seconds until flat, and the longest stretch with a lot under neither a stop nor a sell. Looked at every step."""
    r.fill_sells_when_sleeping(OCC)
    start, worst = r.clock(), 0.0
    seen = start

    def look() -> None:
        nonlocal seen, worst
        if covered(r):
            seen = r.clock()
        worst = max(worst, (r.clock() - seen).total_seconds())

    r.clock.on_sleep.append(look)
    if how == "kill3":
        r.kill(int(KillState.FLATTEN), ENGINE)
    doc = exit_intent(r, qty=2)
    while (r.clock() - start).total_seconds() < seconds and r.b.held_qty(OCC):
        if how != "kill3":
            r.submit(doc)
        polls(r, 2, every=2.0)
    return (r.clock() - start).total_seconds(), worst


@pytest.mark.parametrize("how", ["exit", "kill3"])
@pytest.mark.parametrize("stuck", [False, True])
def test_lo4_an_exit_and_a_kill_go_out_with_every_routine_call_used(tmp_path: Path, how: str, stuck: bool) -> None:
    r = _rig(tmp_path)
    t = option_entry(r, 2)
    net, w = RealReads(r), Watched(r, lax=False)
    if stuck:
        other = r.oms.trades[_another(r)]
        bad = other.stop_broker_id
        net.dead = lambda kind, key: kind == "id" and key == bad
        r.b._cancel_now(r.b.orders[bad])
    _full(r, net)
    polls(r, 70, every=2.0)  # the last whole view is too old to act on
    assert "BROKER_VIEW_STALE" in r.pages  # what is read for the closes is no whole view
    took, bare = _close(r, how, 90)
    assert r.b.held_qty(OCC) == 0 and took <= 40 and bare <= 5 and w.tries == []
    polls(r, 70, every=2.0)
    assert t.held == 0


def _another(r: Rig) -> str:
    """A second trade, of a stock, whose stop will end unread."""
    doc, _ = r.entered(qty=1)
    return str(doc["intent_id"])


def test_lo4_a_purchase_that_fills_with_every_routine_call_used_has_its_stop(tmp_path: Path) -> None:
    r = _rig(tmp_path)
    r.quotes.set(OCC, "1.98", "2.00")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    r.submit(doc)
    net = RealReads(r)
    _full(r, net)
    polls(r, 70, every=2.0)
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    took = polls(r, 90, until=lambda: bool(r.b.resting_stops(OCC)), every=2.0)
    assert took <= 40


def test_lo4_what_is_read_for_the_closes_takes_no_entry_and_leaves_the_calls_of_a_close(tmp_path: Path) -> None:
    r = _rig(tmp_path)
    option_entry(r, 2)
    net = RealReads(r)
    _full(r, net)
    r.clock.sleep(61)
    polls(r, 120, every=2.0)
    assert net.budget.room(16, protective=True)  # four calls a minute, whatever the number of polls
    assert not r.gw.view_fresh() and not r.gw._snapshot_usable()
    assert r.submit(r.intent(qty=1)).status == "refused"


@pytest.mark.parametrize("how", ["exit", "kill3"])
@pytest.mark.parametrize("free", range(14))
def test_lo4_a_stop_is_cancelled_only_with_the_call_that_reads_its_cancel_back(
    tmp_path: Path, how: str, free: int
) -> None:
    """Whatever is left of the protective window: the close goes out at once, or the stop rests until it can."""
    r = _rig(tmp_path)
    option_entry(r, 2)
    net, w = RealReads(r), Watched(r, lax=False)
    r.clock.sleep(61)
    r.gw.poll()
    _full(r, net)
    while net.budget.used("protect") < 20 - free:
        net.budget.take("protect")
    _, bare = _close(r, how, 150)
    assert r.b.held_qty(OCC) == 0 and bare <= 5 and w.tries == []


@pytest.mark.parametrize("how", ["exit", "kill3"])
@pytest.mark.parametrize("lands", [1.0, 3.0, 7.0, 15.0])
def test_lo4_a_cancel_that_lands_late_with_every_call_used_is_followed_with_the_calls_the_trade_holds(
    tmp_path: Path, how: str, lands: float
) -> None:
    """Every window is full again at every step: only the calls the trade holds are left to it."""
    r = _rig(tmp_path)
    option_entry(r, 2)
    net, w = RealReads(r), Watched(r, lax=False)
    r.clock.sleep(61)
    r.gw.poll()
    r.b.slow_cancel, asked = True, list[dt.datetime]()

    def step() -> None:
        if r.b.pending_cancel and not asked:
            asked.append(r.clock())
        if asked and (r.clock() - asked[0]).total_seconds() >= lands:
            r.b.slow_cancel = False
            r.b.settle()
        with net.budget.spending("another trade"):  # never the calls this one holds
            while net.budget.room(1, protective=False):
                net.budget.take()
            while asked and net.budget.room(1):
                net.budget.take("protect")

    r.clock.on_sleep.append(step)
    _, bare = _close(r, how, 150)
    assert bare <= 12 and w.tries == []


@pytest.mark.parametrize("sold", [0, 1])
def test_lo4_a_stop_whose_end_is_known_is_not_read_again_and_the_stop_goes_back_in_the_last_poll_of_a_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sold: int
) -> None:
    """The exit's cancel landed and was read. Without a view the stop is not asked for once more: at 2 s a call the last
    view, 29 s old when the exit's hold ends, would be too old for `sync` afterwards, and the lots bare until the next."""
    r = _rig(tmp_path)
    t = option_entry(r, 2)
    (stop,) = r.b.resting_stops(OCC)
    r.b.slow_cancel = True
    r.submit(exit_intent(r, qty=2))
    hold_from = r.clock()
    if sold:
        r.b.fill(stop.cid, "1.50", qty=sold)  # the stop sold a lot before its cancel landed
    r.b.slow_cancel = False
    r.b.settle()
    r.gw.poll()  # reads the end, and the hold keeps a new stop back
    view_at = r.clock()
    known = r.oms.s.known(stop.id)
    assert known is not None and known.status == "canceled" and not r.b.resting_stops(OCC)
    asked, get = list[str](), r.b.get

    def slow(broker_id: str, *a: Any, **k: Any) -> Any:
        asked.append(broker_id)
        r.clock.t += dt.timedelta(seconds=2)
        return get(broker_id, *a, **k)

    def no_answer() -> Any:
        raise TransportError("BACKING_OFF")

    monkeypatch.setattr(r.b, "get", slow)
    monkeypatch.setattr(r.b, "account", no_answer)
    r.clock.t += dt.timedelta(seconds=1)
    r.gw.poll()  # the first poll without a view
    r.clock.t = max(view_at + dt.timedelta(seconds=29), hold_from + dt.timedelta(seconds=r.oms.cfg.exit_hold_s))
    assert (r.clock() - view_at).total_seconds() < 30
    r.gw.poll()
    assert stop.id not in asked and [x.qty for x in r.b.resting_stops(OCC)] == [2 - sold] and t.held == 2 - sold


def _closing(r: Rig, net: RealReads) -> tuple[list[dt.datetime], list[int]]:
    """When the open orders were asked for, and what the protective window had left after each step."""
    asked, left = list[dt.datetime](), list[int]()
    r.clock.on_sleep.append(lambda: left.append(20 - net.budget.used("protect")))

    def change(kind: str, key: str, body: Any) -> Any:
        if kind == "open":
            asked.append(r.clock())
        return body

    net.change = change
    return asked, left


def test_lo13_a_closing_read_that_failed_is_tried_again_after_5_s_and_a_close_keeps_its_calls(tmp_path: Path) -> None:
    """The positions answer 429, so the open orders before them cost a call each time. The next try comes after 5 s, not
    after 30, while a close and one more try still fit. Once they answer, the reads are 30 s apart again."""
    r = _rig(tmp_path)
    option_entry(r, 1)
    plain, bad = r.b.positions, [False]

    def positions() -> Any:
        if bad[0]:
            raise TransportError("HTTP 429")
        return plain()

    r.b.positions = positions  # type: ignore[method-assign]
    net = RealReads(r)
    _full(r, net)
    bad[0] = True
    asked, left = _closing(r, net)
    polls(r, 150, every=2.0)
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(asked)]
    assert gaps[0] <= 8 and min(gaps) >= 5 and min(left) >= CLOSE_CALLS
    asked.clear()
    bad[0] = False
    polls(r, 100, every=2.0)
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(asked)]
    assert len(asked) >= 3 and min(gaps) >= 30


def _positions_429(r: Rig) -> None:
    def positions() -> Any:
        raise TransportError("HTTP 429")

    r.b.positions = positions  # type: ignore[method-assign]


def test_lo20_a_quick_try_leaves_the_calls_of_a_close_for_every_open_trade(tmp_path: Path) -> None:
    """Two trades are open. A try 5 s after the last goes out only while two closes fit beside it; the others wait 30 s."""
    r = _rig(tmp_path)
    option_entry(r, 1)
    _another(r)
    _positions_429(r)
    net = RealReads(r)
    _full(r, net)
    asked, _ = _closing(r, net)
    before, reads = list[int](), r.b.closing_reads

    def closing_reads() -> Any:
        before.append(20 - net.budget.used("protect"))
        return reads()

    r.b.closing_reads = closing_reads  # type: ignore[method-assign]
    polls(r, 170, every=2.0)
    gaps = [(b - a).total_seconds() for a, b in itertools.pairwise(asked)]
    quick = [n for n, gap in zip(before[1:], gaps, strict=True) if gap < 30]
    assert quick and min(quick) >= 2 * CLOSE_CALLS + CLOSING_CALLS and max(gaps) <= 32


def test_lo13_a_closing_read_that_was_not_sent_is_no_try(tmp_path: Path) -> None:
    """Only one of the two reads has a call: neither is sent. Both go out at the first poll that finds the calls."""
    r = _rig(tmp_path)
    option_entry(r, 1)
    net = RealReads(r)
    _full(r, net)
    asked, left = _closing(r, net)
    assert net.budget.reserve("another trade", 16)
    refused, reads = list[str](), r.b.closing_reads

    def closing_reads() -> Any:
        try:
            return reads()
        except TransportError as e:
            refused.append(str(e))
            raise

    r.b.closing_reads = closing_reads  # type: ignore[method-assign]
    polls(r, 60, every=2.0, until=lambda: bool(refused))
    assert refused == ["RATE_BUDGET"] and asked == [] and left[-1] == SEND_RESERVE + 1
    net.budget.release("another trade")
    polls(r, 2, every=2.0)
    assert len(asked) == 1


def test_lo13_while_the_positions_pause_the_open_orders_are_not_read_either() -> None:
    """No routine call is left and the positions answer 504. During the pause that follows, neither read goes out; once
    it is over both do."""
    now, dead, sent = [0.0], [True], list[str]()

    def answer(q: httpx.Request) -> httpx.Response:
        sent.append(q.url.path)
        return httpx.Response(504 if dead[0] and q.url.path == "/v2/positions" else 200, json=[])

    budget = RateBudget(monotonic=lambda: now[0])
    b = verified_adapter(
        SecretStr("k"),
        SecretStr("s"),
        Environment.PAPER,
        transport=httpx.MockTransport(answer),
        monotonic=lambda: now[0],
        sleep=lambda _s: None,
        budget=budget,
    )
    while budget.room(1, protective=False):
        budget.take()
    with pytest.raises(TransportError):
        b.closing_reads()
    assert sent == ["/v2/orders", "/v2/positions"]
    now[0] += 1.0
    with pytest.raises(TransportError, match="BACKING_OFF"):
        b.closing_reads()
    assert len(sent) == 2
    now[0], dead[0] = 5.0, False
    assert b.closing_reads() == ([], []) and sent[2:] == ["/v2/orders", "/v2/positions"]
