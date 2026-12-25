"""B1, the kept state: what an engine's read is told when it cannot have the gateway lock in time.

`test_b1_slow_broker_read.py` pins that the read is answered in time and shows the age of its view. These tests pin
what that answer is, and the cases in which there is none to give:

- it is the last answer built under the lock, whole, with only `as_of` new;
- with nothing kept none is made up: the read waits for the lock, as it always did;
- a kept answer is given only while it is at most KEPT_MAX_AGE_S old (on the monotonic clock): past that the read
  waits for the lock, so a gateway that is stuck holding its lock does not look alive to the engine for ever;
- G-2, the kept answers are dropped whenever the arming ends or changes, at the moment the gateway knows: a disarm
  (a latch disarms the same way), the owner's withdrawal read by a poll, an arming taken or restored, a kill read
  by a poll; and an answer kept under an arming is not given once that arming's time is over. No answer says
  `armed: true` after any of these: the read waits for the lock;
- G-2, a poll that raised drops them all: what the earlier whole poll kept may no longer be so (a stop that filled
  and was booked half-way), so no earlier answer is given after it. And the publish beat keeps nothing;
- G-2, a read that has taken the kept answer and is overtaken by a disarm does not give it;
- the lock-hold line names a slow read that failed, too (the slowest read is most often one that timed out), is
  written by a poll that raised, starts over at every poll, and is for a hold LONGER than LOCK_HOLD_LOG_S.

The lock is held here by a thread of the test or by a poll stopped in one of its steps: whoever holds it, the read
is answered the same way.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import to_utc_iso
from quantdesk_core.safety import DisarmReason

from doubles.rig import OCC, T0, Rig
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


class Mono:
    """A monotonic clock of the gateway's own, which moves only when a test moves it: the rig's follows its wall
    clock, so a test that must tell the two apart gives the gateway this one."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@contextlib.contextmanager
def poll_stopped_in(r: Rig, owner: Any, name: str) -> Iterator[None]:
    """A poll on a thread of its own, stopped at the start of this step of it (the gateway lock held, everything
    before the step done) until the block is left. Then the step and the rest of the poll run."""
    inside, release = threading.Event(), threading.Event()
    real = getattr(owner, name)

    def slow(*a: Any, **k: Any) -> Any:
        setattr(owner, name, real)
        inside.set()
        release.wait(CAP_S)
        return real(*a, **k)

    setattr(owner, name, slow)
    poll = threading.Thread(target=r.gw.poll, name="poll", daemon=True)
    poll.start()
    assert inside.wait(CAP_S), f"the poll never came to {name}"
    try:
        yield
    finally:
        release.set()
        poll.join(CAP_S)
        assert not poll.is_alive()


def _waits(r: Rig) -> Read:
    """A read put now is NOT answered from a kept state: it goes to wait for the lock. The read is returned, for its
    answer once the lock is free."""
    read = Read(r)
    said = [(a["armed"], a["kill_state"], a["positions"]) for a in read.answers]
    assert read.lock.waiting.is_set() and read.answers == [], f"a kept answer was given: {said}"
    return read


def _kept_answer(r: Rig) -> dict[str, Any]:
    """A read put now IS answered from the kept state, without the lock."""
    read = Read(r)
    assert read.answers and not read.lock.waiting.is_set(), "the read went to wait for the lock"
    return read.answers[0]


def _protected(tmp_path: Path, mono: Mono | None = None, **arming: str) -> Rig:
    """Armed, with an option position of the engine whose stop has been seen resting."""
    r = Rig(tmp_path)
    if mono is not None:
        r.gw.monotonic = mono
    r.arm(**arming)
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


# ---- G-2: a poll that raised drops the kept answers; the publish beat keeps none ------------------------------------
def _broken() -> bool:
    raise RuntimeError("the contracts check broke")


def test_b1_after_a_poll_that_raised_no_earlier_kept_answer_is_given(tmp_path: Path) -> None:
    """The stop is gone at the broker. The poll that reads this raises before its protective work, which would have
    put the stop back. The answer the earlier whole poll kept says the position is protected by a stop that no
    longer rests: it is not given. The read waits for the lock and is told what the gateway holds."""
    r = _protected(tmp_path)
    (t,) = r.oms.active(ENGINE)
    stop_id = t.stop_broker_id
    (kept,) = r.gw.engine_state(ENGINE)["positions"]
    assert kept["protected_at_broker"] is True and kept["stop_order_ids"] == [stop_id]
    r.b.cancel(stop_id)
    r.gw.contracts_ok = _broken
    with pytest.raises(RuntimeError):
        r.gw.poll()
    assert stop_id not in [o.id for o in r.gw.open_orders] and r.b.resting_stops(OCC) == []  # half-way, and no stop
    real = r.gw.lock
    with lock_held(r):
        read = _waits(r)
    (pos,) = read.answer["positions"]
    assert pos["protected_at_broker"] is False  # built under the lock, from the view the gateway has
    r.gw.lock = real


@pytest.mark.parametrize("raises_in", ["account", "contracts_ok", "kill"])
def test_b1_a_stop_that_filled_in_a_poll_that_raised_is_not_shown_held_and_protected(
    tmp_path: Path, raises_in: str
) -> None:
    """The reviewers' sequence. The stop fills; the poll raises in its first broker read (it has booked nothing), right
    after its view, or in its kill step (the fill is booked: the trade is closed). In each the earlier kept answer
    shows a position held and protected, and the next poll is slow: an engine is not told that."""
    r = _protected(tmp_path)
    (t,) = r.oms.active(ENGINE)
    assert r.gw.engine_state(ENGINE)["positions"][0]["protected_at_broker"] is True
    r.b.fill(t.stop_broker_id, "1.50")
    r.clock.sleep(2)
    r.beat()
    owner, name = {"account": (r.b, "account"), "contracts_ok": (r.gw, "contracts_ok"), "kill": (r.gw.kill, "apply")}[
        raises_in
    ]
    real_step = getattr(owner, name)

    def boom(*_a: Any, **_k: Any) -> Any:
        setattr(owner, name, real_step)
        raise RuntimeError("the poll stops here")

    setattr(owner, name, boom)
    with pytest.raises(RuntimeError):
        r.gw.poll()
    r.clock.sleep(3)
    r.beat()
    real = r.gw.lock
    with poll_stopped_in(r, r.b, "account"):  # the next poll, slow in its first read
        read = _waits(r)
    assert read.answer["positions"] == []  # the whole poll saw the position gone and closed the trade
    r.gw.lock = real


def test_b1_the_publish_beat_keeps_no_answer(tmp_path: Path) -> None:
    """The beat builds every engine's state under the lock, for the console. It kept each as an engine's own read
    does, so after a poll that raised it put the half-way state back in the engines' hands. It keeps nothing."""
    r = _protected(tmp_path)
    r.gw.contracts_ok = _broken
    with pytest.raises(RuntimeError):
        r.gw.poll()
    with r.gw.lock:  # as `jobs.publish` holds it
        snap = r.gw.snapshot_doc()
    assert [e["engine"] for e in snap["engines"]] == list(r.engines)
    real = r.gw.lock
    with lock_held(r):
        read = _waits(r)
    assert read.answer["engine"] == ENGINE
    r.gw.lock = real


def test_b1_the_snapshot_is_built_from_the_gateways_state_never_from_a_kept_answer(tmp_path: Path) -> None:
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["entries_off_codes"] == []  # kept: no code
    r.gw.entries_off.add("AFTER_THE_KEPT_ANSWER")
    with r.gw.lock:
        snap = r.gw.snapshot_doc()
    assert all("AFTER_THE_KEPT_ANSWER" in e["entries_off_codes"] for e in snap["engines"])


# ---- G-2: the arming ends or changes ---------------------------------------------------------------------------------
def test_b1_no_answer_says_armed_after_a_poll_has_read_the_owners_withdrawal(tmp_path: Path) -> None:
    """The owner withdraws the arming at its source. The poll reads that and is then slow in a later step, the lock
    held. The kept answer says `armed: true`; the gateway knows otherwise."""
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["armed"] is True  # kept: armed
    r.arm_record = None
    r.clock.sleep(5)
    real = r.gw.lock
    with poll_stopped_in(r, r.gw, "contracts_ok"):  # the first step after the arming is read
        assert r.gw.arming is None and not r.gw.armed()
        read = _waits(r)
    st = read.answer
    assert st["armed"] is False and st["arm_expires_at"] is None
    r.gw.lock = real


def test_b1_no_answer_says_armed_after_a_poll_has_read_a_newer_arming_that_is_refused(tmp_path: Path) -> None:
    """The same when the source serves a newer arming that this service refuses: the older one is over."""
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["armed"] is True  # kept: armed
    r.clock.sleep(5)
    r.arm_record = json.loads(json.dumps(r.arm_doc(env="paper")))
    real = r.gw.lock
    with poll_stopped_in(r, r.gw, "_mirror_marker"):  # the step after the arming is read
        assert r.gw.arming is None and "ENV_MISMATCH" in r.gw.arm_refused
        read = _waits(r)
    assert read.answer["armed"] is False and read.answer["arm_expires_at"] is None
    r.gw.lock = real


def test_b1_no_answer_from_before_an_arming_was_taken_is_given_after_it(tmp_path: Path) -> None:
    """The arming changes the other way: a kept answer says there is none, and a poll has taken a new one."""
    r = Rig(tmp_path)
    r.arm()
    r.arm_record = None
    r.gw.poll()
    assert r.gw.engine_state(ENGINE)["armed"] is False  # kept: not armed
    r.clock.sleep(5)
    r.arm_record = json.loads(json.dumps(r.arm_doc()))  # issued later than the one withdrawn
    real = r.gw.lock
    with poll_stopped_in(r, r.gw, "_mirror_marker"):  # the step after the arming is read
        assert r.gw.armed()
        read = _waits(r)
    st = read.answer
    assert st["armed"] is True and st["budget_usd"] == 5000.0
    r.gw.lock = real


def test_b1_no_answer_from_before_an_arming_was_restored_is_given_after_it(tmp_path: Path) -> None:
    """After a restart the arming is restored by a poll, once a reconcile has run: an answer kept before that poll
    says there is none."""
    r = Rig(tmp_path)
    r.arm()
    r.restart()
    r.beat()
    r.gw.poll()  # reconciles; the arming waits for that
    assert r.gw.arming is None and r.gw.engine_state(ENGINE)["armed"] is False  # kept: not armed
    r.clock.sleep(5)
    real = r.gw.lock
    with poll_stopped_in(r, r.gw, "_mirror_marker"):
        assert r.gw.armed()  # restored by this poll
        read = _waits(r)
    assert read.answer["armed"] is True
    r.gw.lock = real


def test_b1_no_answer_says_armed_after_a_latch_disarmed(tmp_path: Path) -> None:
    """A latch disarms through `disarm`, in the poll's last steps; a step after it is slow."""
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["armed"] is True

    def unreadable(*_a: Any, **_k: Any) -> list[str]:
        raise OSError("the latch files cannot be read")

    r.gw.latches.check = unreadable  # type: ignore[method-assign]
    r.clock.sleep(5)
    real = r.gw.lock
    with poll_stopped_in(r, r.gw, "_resolve_cleared"):  # the step after the latches
        assert not r.gw.armed() and "LATCH" in r.gw.disarmed
        read = _waits(r)
    st = read.answer
    assert st["armed"] is False and st["disarmed_codes"] == ["LATCH"]
    r.gw.lock = real


def test_b1_a_disarm_drops_the_kept_answers_before_it_takes_its_time(tmp_path: Path) -> None:
    """An answer is stamped with the time it is given. Were the disarm to take its time first and drop the kept
    answers after, a read between the two would give `armed: true` under a time later than the disarm's."""
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["armed"] is True
    assert set(r.gw._kept) >= {ENGINE}
    kept_when_timed: list[set[str]] = []
    clock = r.gw.now

    def now() -> dt.datetime:
        kept_when_timed.append(set(r.gw._kept))
        return clock()

    r.gw.now = now
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    r.gw.now = clock
    assert kept_when_timed and kept_when_timed[0] == set()
    assert r.gw.disarmed == {"CLOCK_SKEW": to_utc_iso(r.clock())}


@pytest.mark.parametrize("overtaken_at", ["monotonic", "now"])
def test_b1_a_read_overtaken_by_a_disarm_does_not_give_the_kept_answer_it_had_taken(
    tmp_path: Path, overtaken_at: str
) -> None:
    """The read has taken the kept answer (armed) and is looking at a clock, for the answer's age or for its time;
    the lock holder disarms meanwhile. The read must not go on to give what it took: it waits for the lock."""
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["armed"] is True
    disarm_now, disarmed, release, held = (threading.Event() for _ in range(4))

    def holder() -> None:
        with r.gw.lock:
            held.set()
            if disarm_now.wait(CAP_S):
                r.gw.disarm(DisarmReason.CLOCK_SKEW)
            disarmed.set()
            release.wait(CAP_S)

    h = threading.Thread(target=holder, name="lock-holder", daemon=True)
    h.start()
    assert held.wait(CAP_S)
    reader: list[int] = []
    overtaken: list[bool] = []
    real_clock = getattr(r.gw, overtaken_at)

    def clock() -> Any:  # the reader's first look at this clock comes after it has taken the kept answer
        if threading.get_ident() in reader and not overtaken:
            overtaken.append(True)
            disarm_now.set()
            assert disarmed.wait(CAP_S)
        return real_clock()

    setattr(r.gw, overtaken_at, clock)
    answers: list[dict[str, Any]] = []

    def read() -> None:
        reader.append(threading.get_ident())
        answers.append(r.gw.engine_state(ENGINE))

    t = threading.Thread(target=read, name="engine-read", daemon=True)
    t.start()
    assert disarmed.wait(CAP_S) and overtaken, "the read never looked at the clock with a kept answer in hand"
    t.join(ANSWER_WITHIN_S)
    early = [(a["armed"], a["as_of"]) for a in answers]
    release.set()
    h.join(CAP_S)
    t.join(CAP_S)
    setattr(r.gw, overtaken_at, real_clock)
    assert early == [], f"the kept answer was given across the disarm: {early}, disarmed at {r.gw.disarmed}"
    assert [(a["armed"], a["disarmed_codes"]) for a in answers] == [(False, ["CLOCK_SKEW"])]


# ---- G-2: a kill read by a poll ------------------------------------------------------------------------------------
def test_b1_no_answer_from_before_a_kill_is_given_once_a_poll_has_read_it(tmp_path: Path) -> None:
    """A kill does not change `armed` (the answer carries it as `kill_state`), so what must not be given is the kept
    `kill_state: 0`. The poll reads the kill and is then slow applying it (its cancels and sells are broker calls)."""
    r = _protected(tmp_path)
    assert r.gw.engine_state(ENGINE)["kill_state"] == 0  # kept: no kill
    r.kill(1)
    r.clock.sleep(5)
    r.beat()
    real = r.gw.lock
    with poll_stopped_in(r, r.gw.kill, "apply"):
        read = _waits(r)
    assert read.answer["kill_state"] == 1
    r.gw.lock = real


@pytest.mark.parametrize("state", [0, 1])
def test_b1_a_poll_that_reads_the_kill_it_knew_keeps_the_kept_answers(tmp_path: Path, state: int) -> None:
    """Only a CHANGE drops them: every poll reads the kill files, and a poll slow after that step (in its sends)
    still answers from the kept state, with a kill in force or without."""
    r = _protected(tmp_path)
    if state:
        r.kill(state)
        r.beat()
        r.gw.poll()
    assert r.gw.engine_state(ENGINE)["kill_state"] == state  # kept
    r.clock.sleep(5)
    r.beat()
    real = r.gw.lock
    with poll_stopped_in(r, r.gw, "_session_rules"):  # a step after the kill is applied
        st = _kept_answer(r)
    assert st["kill_state"] == state and st["armed"] is True
    r.gw.lock = real


def test_b1_a_kill_file_that_became_unreadable_at_the_same_state_drops_the_kept_answer(tmp_path: Path) -> None:
    """State 1 from the file, then state 1 because the file cannot be read: the state is the same and the reading is
    not. The kept answer says `kill_unreadable: false`."""
    r = _protected(tmp_path)
    r.kill(1)
    r.beat()
    r.gw.poll()
    kept = r.gw.engine_state(ENGINE)
    assert (kept["kill_state"], kept["kill_unreadable"]) == (1, False)
    (r.control / "ROOT").write_text("not json")
    r.clock.sleep(5)
    r.beat()
    real = r.gw.lock
    with poll_stopped_in(r, r.gw.kill, "apply"):
        read = _waits(r)
    assert (read.answer["kill_state"], read.answer["kill_unreadable"]) == (1, True)
    r.gw.lock = real


def test_b1_a_kill_for_one_engine_drops_that_engines_kept_answer_only(tmp_path: Path) -> None:
    r = _protected(tmp_path)
    other = next(e for e in r.engines if e != ENGINE)
    assert r.gw.engine_state(ENGINE)["kill_state"] == 0
    r.kill(1, engine=other)
    r.clock.sleep(5)
    r.beat()
    real = r.gw.lock
    with poll_stopped_in(r, r.gw.kill, "apply"):
        assert _kept_answer(r)["kill_state"] == 0  # this engine's reading did not change
        asked = Asked(lambda: r.gw.engine_state(other))
        early = asked.answered_within(ANSWER_WITHIN_S)
        said = [a["kill_state"] for a in asked.answers]
    assert not early, f"the other engine was told kill_state {said} from before its kill"
    assert asked.answer["kill_state"] == 1
    r.gw.lock = real


# ---- G-2: the arming's time is over ----------------------------------------------------------------------------------
def test_b1_no_answer_says_armed_after_the_armings_time_is_over(tmp_path: Path) -> None:
    """The reviewers' sequence. The kept answer is built five seconds before the arming's end. Ten seconds later the
    poll that would end the arming is slow in its first read: the gateway still holds the arming (it is ended at the
    END of a poll), and the kept answer says `armed: true` under a time later than `arm_expires_at`."""
    # the arming ends before the session's close: after it a trade still held disarms (`held_past_close`)
    r = _protected(tmp_path, expires_at=(T0 + dt.timedelta(hours=2)).isoformat())
    assert r.gw.arming is not None
    end = r.gw.arming.expires_at
    r.clock.t = end - dt.timedelta(seconds=5)
    r.beat()
    r.gw.poll()
    built = r.gw.engine_state(ENGINE)
    assert built["armed"] is True and built["arm_expires_at"] == to_utc_iso(end)
    r.clock.t = end + dt.timedelta(seconds=5)  # ten seconds old: well under the limit of age
    r.beat()
    real = r.gw.lock
    with poll_stopped_in(r, r.b, "account"):
        assert r.gw.arming is not None  # this poll has not come to the step that ends it
        read = _waits(r)
    st = read.answer
    assert st["armed"] is False and st["arm_expires_at"] is None
    r.gw.lock = real


def test_b1_a_kept_answer_is_given_up_to_the_armings_end_and_not_at_it(tmp_path: Path) -> None:
    """The gateway ends an arming at `now >= expires_at`: so does the kept answer."""
    r = _protected(tmp_path)
    assert r.gw.arming is not None
    end = r.gw.arming.expires_at
    r.clock.t = end - dt.timedelta(seconds=5)
    assert r.gw.engine_state(ENGINE)["armed"] is True  # kept
    real = r.gw.lock
    with lock_held(r):
        r.clock.t = end - dt.timedelta(milliseconds=1)
        assert _kept_answer(r)["armed"] is True
        r.clock.t = end
        read = _waits(r)
    assert read.answer["arm_expires_at"] == to_utc_iso(end)  # no poll has ended it: the gateway's own state says so
    r.gw.lock = real


def test_b1_a_kept_answer_with_no_arming_has_no_end_and_is_given(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.beat()
    r.gw.poll()
    built = r.gw.engine_state(ENGINE)
    assert built["armed"] is False and built["arm_expires_at"] is None
    r.clock.sleep(10)
    real = r.gw.lock
    with lock_held(r):
        st = _kept_answer(r)
    assert st["armed"] is False and st["as_of"] == to_utc_iso(r.clock())
    r.gw.lock = real


# ---- G-4: wrong changes the general review found alive ---------------------------------------------------------------
def test_b1_the_age_of_a_kept_answer_is_counted_on_the_monotonic_clock_not_the_wall_clock(tmp_path: Path) -> None:
    """The wall clock can be stepped (an NTP correction); an age must not follow it. Twenty seconds forward or thirty
    back on the wall clock alone age nothing; sixteen seconds on the monotonic clock alone do."""
    mono = Mono()
    r = _protected(tmp_path, mono)
    assert r.gw.engine_state(ENGINE)["armed"] is True  # kept, at mono.t
    real = r.gw.lock
    with lock_held(r):
        r.clock.t += dt.timedelta(seconds=20)
        assert _kept_answer(r)["as_of"] == to_utc_iso(r.clock())
        r.clock.t -= dt.timedelta(seconds=50)
        assert _kept_answer(r)["as_of"] == to_utc_iso(r.clock())
        r.clock.t += dt.timedelta(seconds=30)  # the wall clock is where it was
        mono.t += 16
        read = _waits(r)
    assert read.answer["armed"] is True
    r.gw.lock = real


def _slow(r: Rig, mono: Mono, owner: Any, name: str, seconds: float) -> None:
    """The next call of this step takes this long on the gateway's monotonic clock."""
    real = getattr(owner, name)

    def slow(*a: Any, **k: Any) -> Any:
        setattr(owner, name, real)
        mono.t += seconds
        return real(*a, **k)

    setattr(owner, name, slow)


def _hold_lines(r: Rig) -> list[dict[str, Any]]:
    return [fields for event, fields in r.logs if event == "gateway_lock_held"]


@pytest.mark.parametrize(("took", "logged"), [(1.5, False), (2.0, False), (2.0009765625, True)])
def test_b1_a_hold_of_exactly_two_seconds_is_not_logged_and_a_longer_one_is(
    tmp_path: Path, took: float, logged: bool
) -> None:
    """The line is for a hold LONGER than LOCK_HOLD_LOG_S. (2.0009765625 is 2 + 2**-10: exact on the clock.)"""
    mono = Mono()
    r = _protected(tmp_path, mono)
    r.logs.clear()
    _slow(r, mono, r.b, "positions", took)
    r.gw.poll()
    want = [{"held_s": 2.001, "read": "positions", "read_s": 2.001}] if logged else []
    assert _hold_lines(r) == want and LOCK_HOLD_LOG_S == 2.0


def test_b1_an_answer_that_cannot_be_built_at_the_end_of_a_poll_does_not_leave_the_older_one(tmp_path: Path) -> None:
    """A poll ends and one engine's answer cannot be built. The answer the poll before kept for that engine is from
    before this poll's work: it is dropped, and that engine's read waits. The other engine's answer is kept."""
    r = _protected(tmp_path)
    other = next(e for e in r.engines if e != ENGINE)
    assert r.gw.engine_state(ENGINE)["armed"] is True  # kept
    build = r.gw._engine_state

    def cannot(engine: str) -> dict[str, Any]:
        if engine == ENGINE:
            raise ValueError("this engine's answer cannot be built")
        return build(engine)

    r.gw._engine_state = cannot  # type: ignore[method-assign]
    r.clock.sleep(2)
    r.gw.poll()  # it does not raise: an answer that cannot be kept is never a reason for a poll to fail
    r.gw._engine_state = build  # type: ignore[method-assign]
    real = r.gw.lock
    with lock_held(r):
        asked = Asked(lambda: r.gw.engine_state(other))
        assert asked.answered_within(ANSWER_WITHIN_S) and asked.answer["engine"] == other
        read = _waits(r)
    assert read.answer["engine"] == ENGINE
    r.gw.lock = real


def test_b1_the_reads_named_in_a_hold_line_are_those_of_its_own_poll(tmp_path: Path) -> None:
    """A poll with a slow account read, then a poll that is slow in a step that is no broker read: the second line
    does not name the first poll's read. The reads are counted anew at every poll."""
    mono = Mono()
    r = _protected(tmp_path, mono)
    r.logs.clear()
    _slow(r, mono, r.b, "account", 6.0)
    r.gw.poll()
    _slow(r, mono, r.gw, "contracts_ok", 4.0)
    r.gw.poll()
    first, second = _hold_lines(r)
    assert first == {"held_s": 6.0, "read": "account", "read_s": 6.0}
    assert (second["held_s"], second["read_s"]) == (4.0, 0.0)  # its own three reads took no time: none is the cause


def test_b1_a_poll_that_raised_still_logs_how_long_it_held_the_lock(tmp_path: Path) -> None:
    """A poll that raises after a slow read held the lock as long as any other: the line is written."""
    mono = Mono()
    r = _protected(tmp_path, mono)
    r.logs.clear()
    _slow(r, mono, r.b, "positions", 3.0)
    r.gw.contracts_ok = _broken
    with pytest.raises(RuntimeError):
        r.gw.poll()
    assert _hold_lines(r) == [{"held_s": 3.0, "read": "positions", "read_s": 3.0}]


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
