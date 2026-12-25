"""B1, the kept state: what an engine's read is told when it cannot have the gateway lock in time.

`test_b1_slow_broker_read.py` pins that the read is answered in time and shows the age of its view. These tests pin
what that answer is, and the cases in which there is none to give:

- it is the last answer built under the lock, whole, with only `as_of` new;
- no answer kept from before a disarm is given after it, and with nothing kept none is made up: the read waits for
  the lock, as it always did;
- a kept answer is given only while it is at most KEPT_MAX_AGE_S old: past that the read waits for the lock, so a
  gateway that is stuck holding its lock does not look alive to the engine for ever;
- a poll that raised keeps nothing new: the kept answer never shows a poll half-way, so the earlier one stays;
- the lock-hold line names a slow read that failed, too (the slowest read is most often one that timed out).

The lock is held here by a thread of the test, not by a poll: whoever holds it, the read is answered the same way.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import to_utc_iso
from quantdesk_core.safety import DisarmReason

from doubles.rig import OCC, Rig
from quantdesk_execution import gateway
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.gateway import LOCK_HOLD_LOG_S, STATE_LOCK_S  # the shipped values, read before any seam

ENGINE = "options_clone"
# The seam. The shipped wait for the lock is STATE_LOCK_S of real time, and test_b1_slow_broker_read.py waits it for
# real. The tests of this file are about WHAT is answered, so they shorten the wait (in the test process only, by
# setting the module's value; nothing in the shipped code shortens it) and bound an answer by half a second.
WAIT_S = 0.05
ANSWER_WITHIN_S = 0.5
CAP_S = 10.0  # real seconds after which a held lock lets go by itself: a broken test fails, it never hangs


@pytest.fixture(autouse=True)
def _short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway, "STATE_LOCK_S", WAIT_S)


@contextlib.contextmanager
def lock_held(r: Rig) -> Iterator[None]:
    """The gateway lock, held by another thread until this block is left."""
    got, release = threading.Event(), threading.Event()

    def hold() -> None:
        with r.gw.lock:
            got.set()
            release.wait(CAP_S)

    holder = threading.Thread(target=hold, name="lock-holder", daemon=True)
    holder.start()
    assert got.wait(CAP_S)
    try:
        yield
    finally:
        release.set()
        holder.join(CAP_S)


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


class WatchedLock:
    """The gateway lock, with one thing added: it says when a thread goes to wait for it with no limit of time, which
    is what a read does that is not answered from the kept state (`Gateway.engine_state`). A wait with a limit and a
    `with` block are passed on untouched."""

    def __init__(self, real: Any, on_wait: Callable[[], None]) -> None:
        self.real, self.on_wait = real, on_wait
        self.waiting = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if blocking and timeout == -1:
            self.waiting.set()
            self.on_wait()
        return bool(self.real.acquire(blocking, timeout))

    def release(self) -> None:
        self.real.release()

    def __enter__(self) -> bool:
        return bool(self.real.acquire())

    def __exit__(self, *_exc: object) -> None:
        self.real.release()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)


class Read:
    """An engine's read on a thread of its own, and an event that is set as soon as it is known what became of it:
    it was answered, or it went to wait for the lock. No test sleeps to find out which."""

    def __init__(self, r: Rig) -> None:
        self.known = threading.Event()
        self.lock = WatchedLock(r.gw.lock, self.known.set)
        self.answers: list[dict[str, Any]] = []
        r.gw.lock = self.lock  # type: ignore[assignment]

        def ask() -> None:
            self.answers.append(r.gw.engine_state(ENGINE))
            self.known.set()

        self.thread = threading.Thread(target=ask, name="engine-read", daemon=True)
        self.thread.start()
        assert self.known.wait(CAP_S), "the read was neither answered nor waiting for the lock"

    @property
    def answer(self) -> dict[str, Any]:
        self.thread.join(CAP_S)
        assert self.answers, "the read was never answered"
        return self.answers[0]


def _protected(tmp_path: Path) -> Rig:
    """Armed, with an option position of the engine whose stop has been seen resting."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    r.gw.poll()
    r.gw.poll()
    assert r.pages == [] and r.gw.armed()
    return r


def test_b1_the_wait_for_the_lock_is_the_hold_that_is_logged_as_slow() -> None:
    """The read waits one second for the lock: never longer than a hold may last before it is logged
    (`LOCK_HOLD_LOG_S`), and short enough for the shortest read timeout of any engine's client (3 s). And the wait is
    the shipped one: a module that read it at import (as this file did) has the real number, whatever the seam sets."""
    assert STATE_LOCK_S == 1.0 <= LOCK_HOLD_LOG_S == 2.0
    assert gateway.STATE_LOCK_S == WAIT_S < STATE_LOCK_S  # the seam is in force here, and only shortens


def test_b1_a_lock_let_go_within_the_wait_is_answered_fresh_not_from_the_kept_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A healthy poll holds the lock for less than the wait: the read then has the lock and is built from the
    gateway's state as it is, not from what was kept."""
    monkeypatch.setattr(gateway, "STATE_LOCK_S", CAP_S)  # a wait this test cannot outlast: no timing in the proof
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["entries_off_codes"] == []  # kept: no code
    real = r.gw.lock
    with lock_held(r):
        r.gw.entries_off.add("AFTER_THE_KEPT_ANSWER")
        answers: list[dict[str, Any]] = []
        lock = WatchedLock(real, lambda: None)
        r.gw.lock = lock  # type: ignore[assignment]
        reader = threading.Thread(target=lambda: answers.append(r.gw.engine_state(ENGINE)), daemon=True)
        reader.start()
    reader.join(CAP_S)
    r.gw.lock = real
    assert [a["entries_off_codes"] for a in answers] == [["AFTER_THE_KEPT_ANSWER"]]
    assert not lock.waiting.is_set()  # it had the lock inside its wait: it never went on to the wait without limit


def test_b1_the_kept_answer_is_the_last_one_built_under_the_lock_with_only_as_of_new(tmp_path: Path) -> None:
    r = _protected(tmp_path)
    last = r.gw.engine_state(ENGINE)  # built under the lock
    (pos,) = last["positions"]
    assert pos["protected_at_broker"] is True and last["armed"] is True
    r.clock.t += dt.timedelta(seconds=7)
    with lock_held(r):
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        assert asked.answered_within(ANSWER_WITHIN_S)
    kept = asked.answer
    assert kept["as_of"] == to_utc_iso(r.clock()) != last["as_of"]  # the time of this answer
    assert {k: v for k, v in kept.items() if k != "as_of"} == {k: v for k, v in last.items() if k != "as_of"}
    assert list(kept) == list(last)
    # the view behind it is dated as it was: the answer shows it is at least seven seconds old
    age = dt.datetime.fromisoformat(kept["as_of"]) - dt.datetime.fromisoformat(kept["reconcile"]["as_of"])
    assert age >= dt.timedelta(seconds=7)


def test_b1_the_kept_answer_after_a_poll_is_the_state_that_poll_ended_with(tmp_path: Path) -> None:
    """The engine has not read since the poll that saw its stop rest: the kept answer is that poll's, not an older
    one of the engine's own reads."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    assert r.gw.engine_state(ENGINE)["positions"] == []  # the engine's own last read: nothing held yet
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()  # the fill is seen and the stop is sent
    r.gw.poll()  # the stop is seen resting
    with lock_held(r):
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        assert asked.answered_within(ANSWER_WITHIN_S)
    (pos,) = asked.answer["positions"]
    assert (pos["occ"], pos["qty"], pos["protected_at_broker"]) == (OCC, 1, True)
    assert pos["stop_order_ids"] == [t.stop_broker_id]


def test_b1_the_engines_own_read_under_the_lock_is_kept_too(tmp_path: Path) -> None:
    """An intent taken after the last poll is in the engine's next read, and that read is the kept answer from then
    on: the engine is not told less than it was last told."""
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.engine_state(ENGINE)["used_usd"] == 0.0
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"  # no poll since
    told = r.gw.engine_state(ENGINE)
    assert told["used_usd"] == 200.0 and [w["kind"] for w in told["working_orders"]] == []  # not in a view yet
    with lock_held(r):
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        assert asked.answered_within(ANSWER_WITHIN_S)
    assert asked.answer["used_usd"] == 200.0 and asked.answer["left_usd"] == told["left_usd"]


def test_b1_a_kept_answer_is_given_while_it_is_at_most_fifteen_seconds_old_and_then_the_read_waits(
    tmp_path: Path,
) -> None:
    """A lock held for 14 s is answered from the kept state. Held past 15 s (`KEPT_MAX_AGE_S`: the patience of the
    engine's client, three tries of 5 s) the read waits for the lock, exactly as it did before there was a kept
    state: the engine's reads then time out and its own alarm for a gateway it cannot reach fires. A gateway stuck
    holding its lock must not look alive for ever."""
    r = _protected(tmp_path)
    built = r.gw.engine_state(ENGINE)  # built under the lock: the kept answer, and its age counts from here
    assert built["entries_off_codes"] == []
    real = r.gw.lock
    with lock_held(r):
        r.gw.entries_off.add("AFTER_THE_KEPT_ANSWER")  # what the gateway's state says now; no kept answer has it
        r.clock.t += dt.timedelta(seconds=14)
        early = Read(r)
        assert early.answers and not early.lock.waiting.is_set()  # answered, and never went to wait
        (kept,) = early.answers
        assert kept["entries_off_codes"] == [] and kept["positions"] == built["positions"]
        r.clock.t += dt.timedelta(seconds=1)  # 15 s old: the last moment it is given
        assert Read(r).answers
        r.clock.t += dt.timedelta(seconds=0.001)
        late = Read(r)
        assert late.lock.waiting.is_set(), "a kept answer more than 15 s old was given"
        assert late.answers == []  # the lock is held: there is nothing to answer with
    st = late.answer  # the lock is free: the answer is built now, from the gateway's state
    assert st["entries_off_codes"] == ["AFTER_THE_KEPT_ANSWER"] and st["as_of"] == to_utc_iso(r.clock())
    r.gw.lock = real
    assert getattr(gateway, "KEPT_MAX_AGE_S", None) == 15.0  # the limit is the code's own, by this name


def test_b1_an_answer_kept_from_before_a_disarm_is_never_given_after_it(tmp_path: Path) -> None:
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["armed"] is True  # kept: armed
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    with lock_held(r):
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        early = asked.answered_within(ANSWER_WITHIN_S)
        said = [a["armed"] for a in asked.answers]
    assert not early, f"an answer kept from before the disarm was given after it (armed: {said})"
    st = asked.answer  # the lock is free again: the answer is built now
    assert st["armed"] is False and st["disarmed_codes"] == ["CLOCK_SKEW"]


def test_b1_with_nothing_kept_the_read_waits_for_the_lock_and_no_answer_is_made_up(tmp_path: Path) -> None:
    r = Rig(tmp_path)  # no poll yet, and no read
    with lock_held(r):
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        early = asked.answered_within(ANSWER_WITHIN_S)
    assert not early, f"a read with no kept answer was answered without the lock: {asked.answers}"
    st = asked.answer
    assert st["engine"] == ENGINE and st["armed"] is False and st["positions"] == []


def test_b1_a_caller_that_changes_its_answer_changes_no_later_one(tmp_path: Path) -> None:
    r = _protected(tmp_path)
    want = r.gw.engine_state(ENGINE)["positions"]
    mine = r.gw.engine_state(ENGINE)  # built under the lock, and kept
    mine["positions"].clear()
    mine["reconcile"]["clean"] = False
    with lock_held(r):
        first = Asked(lambda: r.gw.engine_state(ENGINE))
        assert first.answered_within(ANSWER_WITHIN_S)
        got = first.answer
        assert got["positions"] == want and got["reconcile"]["clean"] is True
        got["positions"].clear()  # nor does changing a kept answer change the next one
        second = Asked(lambda: r.gw.engine_state(ENGINE))
        assert second.answered_within(ANSWER_WITHIN_S)
        assert second.answer["positions"] == want


def test_b1_a_poll_that_raised_keeps_nothing_new_and_the_earlier_answer_stays(tmp_path: Path) -> None:
    """The stop is gone at the broker. The poll that reads this raises before its protective work, which would have
    put the stop back: the gateway's state is a poll half-way (a position, and no stop in the view). An engine told
    that might sell, and the next poll puts the stop back as well. The kept answer is still the earlier one, built
    when the last whole poll ended."""
    r = _protected(tmp_path)
    (t,) = r.oms.active(ENGINE)
    stop_id = t.stop_broker_id
    r.b.cancel(stop_id)

    def broken() -> bool:
        raise RuntimeError("the contracts check broke")

    r.gw.contracts_ok = broken
    with pytest.raises(RuntimeError):
        r.gw.poll()
    assert stop_id not in [o.id for o in r.gw.open_orders] and r.b.resting_stops(OCC) == []  # half-way, and no stop
    with lock_held(r):
        asked = Asked(lambda: r.gw.engine_state(ENGINE))
        assert asked.answered_within(ANSWER_WITHIN_S)
    (pos,) = asked.answer["positions"]
    assert pos["protected_at_broker"] is True and pos["stop_order_ids"] == [stop_id]
    assert [w["broker_order_id"] for w in asked.answer["working_orders"]] == [stop_id]


def test_b1_a_poll_that_raised_does_not_make_the_earlier_answer_younger(tmp_path: Path) -> None:
    """The earlier answer stays under the limit of age counted from when IT was built: a poll that raises every time
    does not keep one answer alive."""
    r = _protected(tmp_path)

    def broken() -> bool:
        raise RuntimeError("the contracts check broke")

    r.gw.contracts_ok = broken
    r.clock.t += dt.timedelta(seconds=10)
    with pytest.raises(RuntimeError):
        r.gw.poll()
    r.clock.t += dt.timedelta(seconds=6)  # 16 s since the last whole poll, 6 s since the one that raised
    real = r.gw.lock
    with lock_held(r):
        late = Read(r)
        assert late.lock.waiting.is_set() and late.answers == []
    assert late.answer["engine"] == ENGINE
    r.gw.lock = real


@pytest.mark.parametrize("read", ["account", "open_orders", "positions"])
def test_b1_a_slow_read_that_fails_is_named_in_the_lock_hold_line(tmp_path: Path, read: str) -> None:
    """A read that times out is the usual slow read. The poll goes on without a view (as before), and the line
    still names the read and how long it took before it failed."""
    r = _protected(tmp_path)
    r.logs.clear()
    took = LOCK_HOLD_LOG_S + 0.5

    def timed_out(*_a: Any, **_k: Any) -> Any:
        r.clock.t += dt.timedelta(seconds=took)
        raise TransportError("read timeout")

    real = getattr(r.b, read)
    setattr(r.b, read, timed_out)
    r.gw.poll()
    setattr(r.b, read, real)
    lines = [(event, fields) for event, fields in r.logs if fields.get("read") is not None]
    assert lines == [("gateway_lock_held", {"held_s": took, "read": read, "read_s": took})]
    assert r.gw.armed() and r.pages == []  # one failed read: the stop rests, nothing is paged
