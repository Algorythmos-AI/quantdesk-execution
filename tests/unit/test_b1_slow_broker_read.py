"""B1: a slow broker read inside a poll must not stand in front of an engine's read, of a stop, or cause a sell.

The poll makes its account, open-orders and positions reads under the gateway lock, and each of them may take the
broker adapter's whole read limit (`CALL_READ_S`). `LOCK_BUDGET_S` does not cut short a read that is already under
way. `engine_state`, which answers `GET /v1/state/{engine}`, takes the same lock, so an engine's read waits for as
long as the broker takes. The engine's client gives up on a read after `ENGINE_READ_TIMEOUT_S` and tries three times.

How the tests keep time. The gateway's own time is the rig clock: the slowed read moves it on by the seconds the
broker took, as a broker that is slow would. Waiting for the lock is real, so the slowed read then stays under way
(on an event, never a sleep) until the test has seen what happens meanwhile. No test waits longer than
`ANSWER_WITHIN_S` of real time for an answer that does not come.

The last section (lock holds are logged) is a NEW observability requirement, not a fault in an existing rule.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from doubles.fake_broker import ACCOUNT, Rec
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import CALL_READ_S
from quantdesk_execution.gateway import LOCK_BUDGET_S, STATE_LOCK_S
from quantdesk_execution.oms.trades import Trade

ENGINE = "options_clone"
# What an engine's client allows one read of the engine API before it gives up (its `timeout_s`): the shortest of
# the engines' (3 s; the options engine allows 5 s). The clients live in the engines' own repositories, which these
# tests cannot import, so the figure is repeated here.
ENGINE_READ_TIMEOUT_S = 3.0
# The bound for an answer while a broker read is under way: the time the read waits for the gateway lock before it
# is answered from the kept state (`STATE_LOCK_S`, the code's own), and half a second to give the answer.
ANSWER_WITHIN_S = STATE_LOCK_S + 0.5
SLOW_READ_S = 6.0  # one slow answer: longer than the lock budget, shorter than the adapter's read limit
LOCK_HOLD_LOG_S = 2.0  # the new requirement: a lock hold longer than this is logged with the read that caused it
VIEW_READS = ("account", "open_orders", "positions")  # the poll's three reads, in the order it makes them
CAP_S = 10.0  # real seconds after which a slowed read lets go by itself: a broken test fails, it never hangs


# ---- the tools ---------------------------------------------------------------------------------------------------
@dataclass
class Stalled:
    """A poll whose broker read is under way: started, and not answered yet."""

    poll: threading.Thread
    release: threading.Event

    def under_way(self) -> bool:
        return self.poll.is_alive() and not self.release.is_set()


@contextlib.contextmanager
def stalled_poll(r: Rig, read: str, took_s: float = SLOW_READ_S) -> Iterator[Stalled]:
    """Run one poll on a thread of its own, with its next `read` slow: by the gateway's clock it takes `took_s`,
    and it stays under way until this block is left. Only that one call is slow."""
    real = getattr(r.b, read)
    entered, release = threading.Event(), threading.Event()

    def slow(*a: Any, **k: Any) -> Any:
        setattr(r.b, read, real)
        r.clock.t += dt.timedelta(seconds=took_s)
        entered.set()
        release.wait(CAP_S)
        return real(*a, **k)

    setattr(r.b, read, slow)
    poll = threading.Thread(target=r.gw.poll, name="poll", daemon=True)
    poll.start()
    try:
        assert entered.wait(CAP_S), f"the poll never made its {read} read"
        yield Stalled(poll, release)
    finally:
        release.set()
        poll.join(CAP_S)
        setattr(r.b, read, real)
    assert not poll.is_alive(), "the poll did not end after its read was answered"


class Asked:
    """A question put to the gateway from a thread of its own, as the HTTP server puts an engine's read."""

    def __init__(self, ask: Callable[[], Any]) -> None:
        self.answers: list[Any] = []
        self.thread = threading.Thread(target=lambda: self.answers.append(ask()), name="engine-read", daemon=True)
        self.thread.start()

    def answered_within(self, seconds: float) -> bool:
        self.thread.join(seconds)
        return not self.thread.is_alive()

    @property
    def answer(self) -> Any:
        assert self.answered_within(CAP_S) and self.answers, "the read was never answered"
        return self.answers[0]


def slow_reads(r: Rig, took_s: float, *reads: str) -> None:
    """The next call of each of `reads` takes `took_s` by the gateway's clock. Nothing waits: for the tests that need
    no second thread."""
    for read in reads:
        real = getattr(r.b, read)

        def slow(*a: Any, _read: str = read, _real: Any = real, **k: Any) -> Any:
            setattr(r.b, _read, _real)
            r.clock.t += dt.timedelta(seconds=took_s)
            return _real(*a, **k)

        setattr(r.b, read, slow)


def _armed(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed()
    return r


def _option_entry_filled(r: Rig) -> Trade:
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    return t


def _option_protected(tmp_path: Path) -> tuple[Rig, Trade]:
    """An option position of the engine with its stop resting, and a view that has seen the stop rest."""
    r = _armed(tmp_path)
    t = _option_entry_filled(r)
    r.gw.poll()  # the fill is seen and the stop is sent
    r.gw.poll()  # the stop is seen resting
    (pos,) = r.gw.engine_state(ENGINE)["positions"]
    assert pos["protected_at_broker"] and pos["stop_order_ids"] == [t.stop_broker_id] and r.pages == []
    return r, t


def _sells(r: Rig) -> list[Rec]:
    return [x for x in list(r.b.orders.values()) if x.side == "sell"]


def _parse(ts: Any) -> dt.datetime:
    t = dt.datetime.fromisoformat(str(ts))
    assert t.tzinfo is not None
    return t


# ---- the bounds --------------------------------------------------------------------------------------------------
def test_b1_the_bounds_of_these_tests_are_the_codes_own() -> None:
    assert ANSWER_WITHIN_S * 2 <= ENGINE_READ_TIMEOUT_S  # at most half the engine's timeout: never a retry
    assert LOCK_BUDGET_S < SLOW_READ_S < CALL_READ_S  # a read the adapter allows, and the lock budget does not cut
    assert LOCK_HOLD_LOG_S < ANSWER_WITHIN_S * 10 and LOCK_HOLD_LOG_S < SLOW_READ_S


# ---- (a) an engine's read is answered while a broker read is under way --------------------------------------------
@pytest.mark.parametrize("read", VIEW_READS)
def test_b1_an_engine_state_read_is_answered_while_a_poll_waits_on_a_slow_broker_read(
    tmp_path: Path, read: str
) -> None:
    """Whichever of the poll's reads is the slow one, the engine's read does not wait for the broker. The answer may
    be the view saved by the last finished poll, but then it says how old that view is: its own time (`as_of`) less
    the time of the broker view behind it (`reconcile.as_of`, the last view, as docs/engine-api.md has it) is at
    least the time the broker has taken so far."""
    r = _armed(tmp_path)
    with stalled_poll(r, read) as poll:
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        in_time = asked.answered_within(ANSWER_WITHIN_S)
        still_reading = poll.under_way()
    assert still_reading  # the broker read was under way for the whole of the wait
    assert in_time, (
        f"engine_state was not answered within {ANSWER_WITHIN_S} s while the poll's {read} read was under way: "
        f"it waited for the broker ({SLOW_READ_S} s here, up to {CALL_READ_S} s a read)"
    )
    st = asked.answer
    assert st["armed"] is True and st["disarmed_codes"] == []  # a slow read is no reason to look disarmed
    age = _parse(st["as_of"]) - _parse(st["reconcile"]["as_of"])
    assert age >= dt.timedelta(seconds=SLOW_READ_S), f"the answer does not show the age of its view ({age})"


# ---- (b) with a position open ---------------------------------------------------------------------------------------
def test_b1_with_a_position_open_the_answer_comes_in_time_and_shows_the_stop_kept(tmp_path: Path) -> None:
    """The engine holds a position and its stop rests. While a poll waits on a slow positions read the engine still
    gets its answer in time, and the answer still shows the position protected by that stop: nothing in it gives the
    engine a reason to sell."""
    r, t = _option_protected(tmp_path)
    stop_id, sells = t.stop_broker_id, [x.id for x in _sells(r)]
    with stalled_poll(r, "positions") as poll:
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        in_time = asked.answered_within(ANSWER_WITHIN_S)
        still_reading = poll.under_way()
        sells_meanwhile = [(x.id, x.type, x.status) for x in _sells(r)]
    assert still_reading
    assert in_time, (
        f"with a position open, engine_state was not answered within {ANSWER_WITHIN_S} s while the poll's "
        "positions read was under way"
    )
    (pos,) = asked.answer["positions"]
    assert (pos["occ"], pos["qty"]) == (OCC, 1)
    assert pos["protected_at_broker"] is True and pos["stop_order_ids"] == [stop_id]
    assert [w["broker_order_id"] for w in asked.answer["working_orders"]] == [stop_id]
    assert sells_meanwhile == [(stop_id, "stop", "new")] and [x.id for x in _sells(r)] == sells


@pytest.mark.xfail(
    strict=True,
    reason="B1b: not built; a stop sized from an earlier view could be a sell for a position that is gone",
)
def test_b1_a_stop_the_gateway_owes_is_sent_while_a_broker_read_is_slow(tmp_path: Path) -> None:
    """The engine's position has no stop: the last poll's send of it was refused for the rate limit, so the gateway
    owes the stop at its next poll and already holds a view that shows the position. That poll's first read is slow.
    The stop does not wait for it: it rests at the broker inside the same bound, while the read is still under way
    (the code's own rule for a read that fails: "a 429 or a timeout never skips a stop")."""
    r = _armed(tmp_path)
    t = _option_entry_filled(r)
    r.b.local_budget_refusals = 1  # the stop's first send is refused before it leaves
    r.gw.poll()
    assert t.state == "open" and t.held == 1 and r.oms.stop_rate_limited == {t.trade_id}
    assert r.b.resting_stops(OCC) == [] and OCC in r.gw.positions  # no stop, and a view that shows the position
    with stalled_poll(r, "account") as poll:
        end = time.monotonic() + ANSWER_WITHIN_S
        while not _resting_stops(r) and time.monotonic() < end:
            time.sleep(0.005)
        stops_meanwhile = [(x.qty, str(x.stop), x.status) for x in _resting_stops(r)]
        still_reading = poll.under_way()
    assert still_reading
    assert stops_meanwhile == [(1, "1.50", "new")], (
        f"the stop the gateway owed was not at the broker {ANSWER_WITHIN_S} s into a slow account read: "
        f"it waited for the read ({stops_meanwhile})"
    )
    assert len(r.b.resting_stops(OCC)) == 1 and t.state == "open"  # one stop, not a second one after the read


def _resting_stops(r: Rig) -> list[Rec]:
    return [x for x in _sells(r) if x.symbol == OCC and x.type == "stop" and x.status == "new"]


@pytest.mark.parametrize("took_s", [SLOW_READ_S, CALL_READ_S])
def test_b1_slow_reads_with_a_position_open_sell_nothing_and_keep_the_stop(tmp_path: Path, took_s: float) -> None:
    """Guard (true today, to be kept): a poll whose three reads are all slow, each up to the adapter's read limit,
    sells nothing, cancels nothing, pages nothing and does not disarm. The stop that rested still rests, and the
    next poll finds everything as it was."""
    r, t = _option_protected(tmp_path)
    stop_id, orders = t.stop_broker_id, {x.id: (x.status, x.filled) for x in r.b.orders.values()}
    r.beat()
    slow_reads(r, took_s, *VIEW_READS)
    r.gw.poll()
    r.beat()
    r.gw.poll()
    assert {x.id: (x.status, x.filled) for x in r.b.orders.values()} == orders  # nothing new, nothing ended
    assert [(x.id, x.type, x.status, x.qty) for x in _sells(r)] == [(stop_id, "stop", "new", 1)]
    assert (t.state, t.held, t.stop_broker_id) == ("open", 1, stop_id)
    assert [n[1] for n in t.notes] == ["ENTRY_FILLED", "PROTECTED"]
    assert r.pages == [] and r.gw.armed() and r.gw.reconcile_clean
    (pos,) = r.gw.engine_state(ENGINE)["positions"]
    assert pos["protected_at_broker"] is True and pos["stop_order_ids"] == [stop_id]


def test_b1_a_missing_stop_goes_back_in_the_poll_whose_reads_used_up_the_lock_budget(tmp_path: Path) -> None:
    """Guard (true today, to be kept): the stop is gone at the broker, and the poll that finds it gone has spent more
    than `LOCK_BUDGET_S` in its reads. The stop is sent in that same poll, not left for the next one."""
    r, t = _option_protected(tmp_path)
    r.b.cancel(t.stop_broker_id)
    assert r.b.resting_stops(OCC) == []
    slow_reads(r, SLOW_READ_S, "account")
    r.gw.poll()
    (stop,) = r.b.resting_stops(OCC)
    assert (stop.qty, str(stop.stop), stop.id) == (1, "1.50", t.stop_broker_id)
    assert [x.type for x in _sells(r) if x.status == "new"] == ["stop"] and t.state == "open"


# ---- (c) NEW observability requirement: a long lock hold is logged with the read that caused it -------------------
def _hold_lines(r: Rig, read: str) -> list[tuple[str, dict[str, Any]]]:
    """The log lines that name `read` (the broker read, as the broker protocol names it) as one of their fields."""
    return [(event, fields) for event, fields in r.logs if read in fields.values()]


def _seconds(fields: dict[str, Any]) -> list[float]:
    return [float(v) for v in fields.values() if isinstance(v, int | float) and not isinstance(v, bool)]


@pytest.mark.parametrize("read", VIEW_READS)
def test_b1_new_requirement_a_lock_hold_over_two_seconds_is_logged_with_the_read_that_caused_it(
    tmp_path: Path, read: str
) -> None:
    """NEW REQUIREMENT (observability; nothing logs this today). When a broker read keeps the gateway lock held for
    longer than `LOCK_HOLD_LOG_S`, one log line says so: it names the read (`account`, `open_orders` or `positions`)
    and carries how long it took, in seconds, measured on the gateway's own clocks (the rig clock here). With it
    the log shows each time an engine's read may have been held up. The line carries no symbol and no account
    number. The event's name and its field names are left to the change that adds it."""
    r, _ = _option_protected(tmp_path)
    r.logs.clear()
    slow_reads(r, LOCK_HOLD_LOG_S + 0.5, read)
    r.gw.poll()
    lines = _hold_lines(r, read)
    assert len(lines) == 1, f"no log line names the {read} read that held the lock for {LOCK_HOLD_LOG_S + 0.5} s"
    event, fields = lines[0]
    assert any(LOCK_HOLD_LOG_S < s <= LOCK_HOLD_LOG_S + 1 for s in _seconds(fields)), (event, fields)
    text = json.dumps([event, fields], default=str)
    assert OCC not in text and ACCOUNT not in text
    others = [x for x in VIEW_READS if x != read]
    assert not any(_hold_lines(r, x) for x in others)  # only the read that was slow is named


def test_b1_new_requirement_a_poll_whose_reads_are_quick_logs_no_lock_hold(tmp_path: Path) -> None:
    """The other side of the new requirement (true today, when nothing is logged at all): reads that together stay
    under the threshold are not logged, so the line stays rare enough to be read."""
    r, _ = _option_protected(tmp_path)
    r.logs.clear()
    slow_reads(r, 0.5, *VIEW_READS)
    r.gw.poll()
    assert not any(_hold_lines(r, read) for read in VIEW_READS)
