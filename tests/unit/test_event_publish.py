"""O2: a publish to quantdesk-api soon after an order or fill event, beside the one every 60 s (jobs.EventPublisher).

The publisher watches the journal's length from its own thread; nothing is called from the order path. These tests
run it on real threads with short waits, against an api double that records, refuses or hangs."""

from __future__ import annotations

import datetime as dt
import itertools
import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core import ledger
from quantdesk_core.alerts import Alerts, Pager
from quantdesk_core.config import Environment
from quantdesk_core.ids import canonical_json
from quantdesk_core.publish import KEY_HEADER, SIG_HEADER, TS_HEADER, sign
from quantdesk_core.telegram import TelegramTarget

from doubles.rig import Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution import jobs, runtime
from quantdesk_execution.api_client import ApiClient, EventsAnswer
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.gateway import FEED_PAGES, PagerUnavailable, page_priority
from quantdesk_execution.outbox import journal as journal_mod


class Api:
    """What `jobs.publish` needs of the api client: `ingest(doc, body) -> bool`. It can refuse, or hang until told."""

    def __init__(self, gw: Any = None) -> None:
        self.gw = gw
        self.sent: list[tuple[str, Any]] = []
        self.ok = True
        self.hang = threading.Event()  # set: every ingest blocks until `release`
        self.entered = threading.Event()
        self.release = threading.Event()
        self.lock_free: list[bool] = []
        self.refuse: Any = None
        self.refused: list[list[int]] = []

    def ingest(self, doc: str, body: Any) -> bool:
        if self.gw is not None:
            self.lock_free.append(_lock_is_free(self.gw))
        self.entered.set()
        if self.hang.is_set():
            self.release.wait(3)
        self.sent.append((doc, body))
        return self.ok

    def ingest_events(self, events: Any) -> EventsAnswer:
        """The api's rule for order events: `refuse(events)` names its answer to a batch it does not take."""
        ans: EventsAnswer | None = self.refuse(events) if self.refuse is not None else None
        if ans is not None:
            self.refused.append([e["seq"] for e in events])
            return ans
        return EventsAnswer(200 if self.ingest("order_events", events) else None)

    def events(self) -> list[str]:
        return [e["event"] for doc, body in self.sent if doc == "order_events" for e in body]


def _lock_is_free(gw: Any) -> bool:
    """Asked from a fresh thread: the gateway lock is re-entrant, so its holder could always take it again."""
    got: list[bool] = []

    def ask() -> None:
        ok = gw.lock.acquire(blocking=False)
        got.append(ok)
        if ok:
            gw.lock.release()

    t = threading.Thread(target=ask)
    t.start()
    t.join(5)
    return got == [True]


def _noting_the_lock(gw: Any, name: str, real: Any, out: list[tuple[str, bool]]) -> Any:
    def call(*a: Any) -> Any:
        out.append((name, _lock_is_free(gw)))
        return real(*a)

    return call


def _until(cond: Any, timeout_s: float = 3.0) -> float:
    """Wait for `cond()`; the seconds it took. Fails the test when it never holds."""
    t0 = time.monotonic()
    while not cond():
        assert time.monotonic() - t0 < timeout_s, "the condition never held"
        time.sleep(0.005)
    return time.monotonic() - t0


def _fast(r: Rig, api: Api, stop: threading.Event, **kw: Any) -> tuple[jobs.EventPublisher, threading.Thread]:
    opts = {"min_interval_s": 0.05, "send_spacing_s": 0.0, "check_s": 0.005, **kw}
    pub = jobs.EventPublisher(
        lambda: jobs.publish(r.gw, api, "t"),
        lambda: r.gw.j.seq,
        drain=lambda: jobs.publish_events(r.gw, api),
        **opts,
    )
    return pub, _start(pub, stop)


def _start(pub: jobs.EventPublisher, stop: threading.Event) -> threading.Thread:
    pub.start(stop)
    assert pub.thread is not None
    return pub.thread


def _started(r: Rig, api: Api, stop: threading.Event, log: Any = None) -> tuple[jobs.EventPublisher, threading.Thread]:
    """The serve loop's own publisher (`jobs.event_publisher`, its real waits), its watching thread started."""
    pub = jobs.event_publisher(r.gw, api, "t", *(() if log is None else (log,)))
    return pub, _start(pub, stop)


class Steps(threading.Event):
    """A stop the test drives: every wait of the watching thread with a time in it parks there until `advance` lets
    it go, so the publisher's looks, debounces and publishes happen in the order the test sets, not the clock's.
    A wait of no time (a drain's spacing here) returns at once. `set` ends the thread as a stop would."""

    def __init__(self) -> None:
        super().__init__()
        self._cv = threading.Condition()
        self.parked = 0  # waits the thread has entered
        self.let_go = 0  # waits the test has released

    def wait(self, timeout: float | None = None) -> bool:
        if timeout is not None and timeout <= 0:
            return self.is_set()
        with self._cv:
            self.parked += 1
            mine = self.parked
            self._cv.notify_all()
            if not self._cv.wait_for(lambda: self.let_go >= mine or self.is_set(), 10):
                super().set()  # a test that stopped driving: the thread ends rather than run on its own
            return self.is_set()

    def set(self) -> None:
        with self._cv:
            super().set()
            self._cv.notify_all()

    def parked_now(self) -> bool:
        with self._cv:
            return self.parked > self.let_go

    def advance(self, n: int = 1) -> None:
        """Let the parked wait go, and return once the thread is parked at its next one; `n` times."""
        for _ in range(n):
            with self._cv:
                assert self._cv.wait_for(lambda: self.parked > self.let_go, 10), "the thread never parked"
                self.let_go += 1
                self._cv.notify_all()
                assert self._cv.wait_for(lambda: self.parked > self.let_go, 10), "the thread never parked again"

    def release(self) -> None:
        """Let the parked wait go without waiting for the next (the thread is about to block elsewhere)."""
        with self._cv:
            assert self._cv.wait_for(lambda: self.parked > self.let_go, 10), "the thread never parked"
            self.let_go += 1
            self._cv.notify_all()


@pytest.fixture
def steps() -> Any:
    s = Steps()
    yield s
    s.set()


@pytest.fixture
def stop() -> Any:
    ev = threading.Event()
    yield ev
    ev.set()


def test_o2_an_order_event_triggers_a_publish_within_a_second(tmp_path: Path, stop: threading.Event) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    api = Api()
    pub, t = _started(r, api, stop)  # the serve loop's own wiring and waits
    assert (pub.min_interval_s, pub.send_spacing_s, pub.check_s) == (1.0, 1.0, 0.25) and t.daemon
    time.sleep(0.3)
    assert api.sent == []  # nothing happened: nothing is published by the event path
    r.entered(fill=False)  # an entry is sent and acknowledged
    took = _until(lambda: "order_events" in [d for d, _ in api.sent], 1.0)
    assert took < 1.0
    assert [d for d, _ in api.sent] == ["snapshot", "health", "order_events"]  # the 60 s publish's documents
    assert {"intent_received", "sent", "broker_response"} <= set(api.events())
    stop.set()
    t.join(1.0)
    assert not t.is_alive()  # shutdown is clean: the thread ends within one check


def test_o2_each_order_step_grows_the_journal_the_publisher_watches(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    steps: list[tuple[str, int]] = [("start", r.gw.j.seq)]

    def step(name: str) -> None:
        assert r.gw.j.seq > steps[-1][1], f"{name} wrote no journal record"
        steps.append((name, r.gw.j.seq))

    assert r.submit(r.intent(qty=10, symbol="NOQ")).codes == ["QUOTE_MISSING"]
    step("a refused entry")
    _, t = r.entered(fill=False, symbol="XYZ", qty=10)
    step("an entry sent and acknowledged")
    view = r.b.view(r.b.rec(t.entry_cid))
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.gw.on_trade_update(TradeUpdate("partial_fill", r.b.view(r.b.rec(t.entry_cid)), None, 4, 4, "x1", ""))
    step("a partial fill from the stream")
    assert view.filled_qty == 0
    r.b.fill(t.entry_cid, "20.00")
    r.gw.poll()
    step("a fill found by the poll, and its stop resting")
    assert r.submit(r.intent("exit", symbol="XYZ", qty=10, limit=19.98, stop=None)).status == "accepted"
    step("an exit (the stop cancelled, the sell sent)")
    seq = r.gw.j.seq
    for _ in range(5):
        r.clock.sleep(2)
        r.gw.poll()
    quiet = r.gw.j.seq
    for _ in range(5):
        r.clock.sleep(2)
        r.gw.poll()
    assert r.gw.j.seq == quiet >= seq  # polls with nothing new write nothing: no publish storm from an idle desk


def test_o2_a_burst_of_events_is_a_bounded_number_of_publishes_and_the_last_event_is_covered(
    stop: threading.Event,
) -> None:
    seq, runs = [0], []

    def publish() -> jobs.Published:
        runs.append((time.monotonic(), seq[0]))
        return jobs.Published(3)

    pub = jobs.EventPublisher(publish, lambda: seq[0], min_interval_s=0.2, send_spacing_s=0.0, check_s=0.005)
    threading.Thread(target=pub.run, args=(stop,), daemon=True).start()
    t0 = time.monotonic()
    for _ in range(200):  # 200 events in about half a second
        seq[0] += 1
        time.sleep(0.0025)
    burst = time.monotonic() - t0
    _until(lambda: bool(runs) and runs[-1][1] == 200)  # the publish after the burst saw its last event
    time.sleep(0.5)
    assert runs[-1][1] == 200 and len(runs) == pub.published
    assert 1 <= len(runs) <= burst / 0.2 + 2  # one per debounce window, never one per event
    gaps = [b[0] - a[0] for a, b in itertools.pairwise(runs)]
    assert all(g >= 0.2 for g in gaps)


def test_o2_the_wait_after_a_publish_is_a_second_per_signed_send(stop: threading.Event) -> None:
    assert (jobs.EVENT_PUBLISH_MIN_S, jobs.EVENT_SEND_SPACING_S) == (1.0, 1.0)
    seq, runs = [0], []

    def publish() -> jobs.Published:
        runs.append(time.monotonic())
        return jobs.Published(3)  # snapshot, health, order events

    pub = jobs.EventPublisher(publish, lambda: seq[0], min_interval_s=0.01, send_spacing_s=0.1, check_s=0.005)
    threading.Thread(target=pub.run, args=(stop,), daemon=True).start()
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.75:
        seq[0] += 1
        time.sleep(0.005)
    assert len(runs) >= 2 and all(b - a >= 0.3 for a, b in itertools.pairwise(runs))
    assert pub.published == len(runs) <= 4


def test_o2_publish_counts_its_sends_and_marks_events_only_when_the_api_took_them(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    api = Api()
    assert jobs.publish(r.gw, api, "t").sends >= 2 and [d for d, _ in api.sent][:2] == ["snapshot", "health"]
    # nothing new: the snapshot and the health document only
    assert jobs.publish(r.gw, api, "t") == jobs.Published(2, more=False, ok=True)
    r.entered(fill=False)
    api.ok = False
    # refused: the events are still new, and the publish is not ok
    assert jobs.publish(r.gw, api, "t") == jobs.Published(3, more=False, ok=False) and r.gw.new_order_events()
    api.ok = True
    assert jobs.publish(r.gw, api, "t") == jobs.Published(3, more=False, ok=True) and r.gw.new_order_events() == []
    assert jobs.publish(r.gw, api, "t").sends == 2


def test_o2_no_send_and_no_journal_read_happens_under_the_gateway_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered(fill=False)
    api = Api(r.gw)
    read = r.gw.new_order_events
    reads: list[bool] = []

    def checked(limit: int = 500) -> list[dict[str, Any]]:
        reads.append(_lock_is_free(r.gw))
        return read(limit)

    monkeypatch.setattr(r.gw, "new_order_events", checked)
    built: list[tuple[str, bool]] = []
    for name in ("snapshot_doc", "health_doc"):
        monkeypatch.setattr(r.gw, name, _noting_the_lock(r.gw, name, getattr(r.gw, name), built))
    assert jobs.publish(r.gw, api, "t").sends == 3
    assert reads == [True] and api.lock_free == [True, True, True]
    assert built == [("snapshot_doc", False), ("health_doc", False)]  # those two are built with the lock held


def test_o2_a_hung_api_never_delays_a_submit_or_a_poll_and_holds_one_thread(tmp_path: Path, steps: Steps) -> None:
    """The watching thread is stepped (`Steps`) and the api hangs until the test lets it answer: an entry, a fill and
    twenty polls all finish while its first send is still hung, which they could not if any of them waited on it."""
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    api = Api()
    api.hang.set()
    pub, thread = _fast(r, api, steps)
    threads = threading.active_count()
    r.entered(fill=False)  # the event
    steps.release()  # the thread's first look finds it, publishes and hangs in its first send
    _until(api.entered.is_set)
    doc, tr = r.entered(fill=False, symbol="XYZ")  # a second entry is checked, sent and answered meanwhile
    r.b.fill(tr.entry_cid, "20.00")
    for _ in range(20):
        r.clock.sleep(2)
        r.gw.poll()
    assert api.sent == [] and not api.release.is_set()  # all of the above ran with that send still hung
    assert r.trade(doc).state == "open" and _lock_is_free(r.gw)
    tick: list[bool] = []
    ticker = threading.Thread(target=lambda: tick.append(pub.publish_now()))
    ticker.start()
    ticker.join(5)  # it never waits: 5 s only bounds a broken publisher, whose tick would sit behind the hung send
    assert not ticker.is_alive() and tick == [False]  # the 60 s tick finds one in flight and returns at once
    assert api.sent == [] and pub.published == 0  # still hung throughout
    assert threading.active_count() == threads  # nothing piles up
    api.hang.clear()
    api.release.set()
    _until(steps.parked_now)  # the hung publish ends; the thread waits out its debounce
    assert pub.published == 1
    steps.advance(2)  # the debounce, then a look: the journal grew during that publish, so one more publish
    assert pub.published == 2 and r.gw.new_order_events() == []  # every event has gone out
    steps.advance(16)  # eight more looks with nothing new: no further publish
    assert pub.published == 2 and len(set(map(str, api.events()))) >= 4
    seqs = [e["seq"] for d, body in api.sent if d == "order_events" for e in body]
    assert len(seqs) == len(set(seqs))  # and each once
    steps.set()
    thread.join(5)
    assert not thread.is_alive()


def test_o2_a_failed_publish_is_not_retried_in_a_loop(tmp_path: Path, steps: Steps) -> None:
    """Stepped (`Steps`): one look finds the entry and publishes, the api refuses, and eight more looks with nothing
    new publish nothing; the events wait for the next event or tick."""
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    api = Api()
    api.ok = False  # the api refuses every send
    pub, thread = _fast(r, api, steps)
    r.entered(fill=False)  # written whole before the thread's first look
    steps.advance()  # that look: one publish, refused; the thread is now in its debounce
    assert pub.published == 1 and pub.failed == 1
    steps.advance(16)  # the debounce, then eight looks and their waits with nothing new
    assert pub.published == 1 and r.gw.new_order_events()
    api.ok = True
    assert pub.publish_now() is True and r.gw.new_order_events() == []
    steps.set()
    thread.join(5)
    assert not thread.is_alive()


def test_o2_an_order_step_while_the_journal_is_down_still_triggers_a_publish(
    tmp_path: Path, stop: threading.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    api = Api()
    _started(r, api, stop)

    def boom(path: Path, rec: object) -> str:
        raise ledger.LedgerWriteError("write failed (OSError)")

    monkeypatch.setattr(ledger, "append", boom)
    seq = r.gw.j.seq
    r.fill_sells_when_sleeping("ABC")
    assert r.submit(r.intent("exit", qty=10, limit=19.95, stop=None)).status == "accepted"
    assert r.gw.j.seq == seq and r.journal.backlog  # the exit went out; its records wait in the backlog
    _until(lambda: [b["status"] for d, b in api.sent if d == "health"] == ["down"], 1.0)
    assert [d for d, _ in api.sent][:2] == ["snapshot", "health"]  # the console sees the journal down at once


def test_o2_a_publish_that_raises_never_ends_the_publisher(stop: threading.Event) -> None:
    seq, calls = [0], []

    def publish() -> jobs.Published:
        calls.append(seq[0])
        raise RuntimeError("boom")

    pub = jobs.EventPublisher(publish, lambda: seq[0], min_interval_s=0.01, send_spacing_s=0.0, check_s=0.005)
    t = threading.Thread(target=pub.run, args=(stop,), daemon=True)
    t.start()
    seq[0] = 1
    _until(lambda: calls == [1])
    seq[0] = 2
    _until(lambda: calls == [1, 2])
    assert t.is_alive() and pub.publish_now() is True


def test_o2_shutdown_ends_the_thread_and_a_publish_stuck_in_the_api_is_only_a_daemon_thread(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    api, stop = Api(), threading.Event()
    api.hang.set()
    pub, t = _started(r, api, stop)
    r.entered(fill=False)
    _until(api.entered.is_set, 1.0)
    stop.set()
    t.join(0.2)
    assert t.is_alive() and t.daemon  # stuck in the api: the serve loop's bounded join gives up and the process ends
    api.release.set()
    t.join(2.0)
    assert not t.is_alive() and pub.published == 1  # it never starts another publish after the stop


class _Ping:
    def __init__(self) -> None:
        self.slugs: list[str] = []

    def ping_async(self, slug: str) -> None:
        self.slugs.append(slug)


def test_o2_the_serve_loop_s_first_tick_starts_the_watcher_and_an_event_is_published_with_no_further_tick(
    tmp_path: Path, stop: threading.Event
) -> None:
    """Through `serve_loop` and `minute_tick`, as `main` wires them: the loop's clock never reaches a second tick."""
    r = Rig(tmp_path)
    r.gw.pager_check = lambda: None  # a pager, as runtime.build wires one (none at all fails the ping, B1)
    r.arm()
    api, hc = Api(), _Ping()
    pub = jobs.event_publisher(r.gw, api, "t")
    ticks: list[int] = []

    def tick() -> None:
        ticks.append(1)
        jobs.minute_tick(r.gw, hc, pub, stop)

    loop = threading.Thread(
        target=cli.serve_loop,
        args=(stop, lambda _s: time.sleep(0.01)),
        kwargs={"poll": r.gw.poll, "tick": tick, "stream_healthy": lambda: True, "log": lambda *_a, **_k: None},
        daemon=True,
    )
    assert pub.thread is None
    loop.start()
    _until(lambda: [d for d, _ in api.sent] == ["snapshot", "health"])  # the tick's publish
    assert pub.thread is not None and pub.thread.is_alive() and pub.thread.name == "event-publish"
    assert hc.slugs == [jobs.HC_SLUG]
    r.entered(fill=False)
    took = _until(lambda: "order_events" in [d for d, _ in api.sent], 1.5)
    assert took < 1.5 and ticks == [1] and {"sent", "broker_response"} <= set(api.events())
    stop.set()
    loop.join(2.0)
    pub.join(2.0)
    assert not loop.is_alive() and not pub.thread.is_alive()


def test_o2_the_tick_pings_only_while_the_journal_is_healthy_and_does_nothing_after_the_stop(
    tmp_path: Path, stop: threading.Event
) -> None:
    r = Rig(tmp_path)
    api, hc = Api(), _Ping()
    pub = jobs.event_publisher(r.gw, api, "t")
    r.journal.healthy = False
    jobs.minute_tick(r.gw, hc, pub, stop)
    assert hc.slugs == []
    _until(lambda: len(api.sent) == 2)  # the publish still goes out: the api sees the journal down
    jobs.minute_tick(r.gw, None, pub, stop)  # no off-host check configured
    # a second tick that falls in the first one's flight is run by that flight (`caught_up`), not as a flight of
    # its own (`published`): either way two whole publishes are run for the two ticks
    _until(lambda: pub.published + pub.caught_up == 2 and not pub._busy.locked())
    stop.set()
    pub.join(2.0)
    n = pub.published
    jobs.minute_tick(r.gw, hc, pub, stop)
    time.sleep(0.05)
    assert pub.published == n and pub.thread is not None and not pub.thread.is_alive()  # nothing starts after it


# ---- the drain of a full batch --------------------------------------------------------------------------------
def test_o2_1200_pending_order_events_all_reach_the_api_in_one_publish_and_a_fresh_one_right_after(
    tmp_path: Path, stop: threading.Event
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    n = 0
    while len(r.gw.new_order_events(5000)) < 1200:  # refused entries: each leaves its order events in the journal
        n += 1
        r.beat()  # the loop is long on a busy machine: the engines keep beating, as live ones do
        assert r.submit(r.intent(qty=n, symbol="NOQ")).codes == ["QUOTE_MISSING"]
    pending = len(r.gw.new_order_events(5000))
    r.restart()  # a new process: its publish mark starts over, so every event of the journal is pending again
    assert len(r.gw.new_order_events(5000)) >= pending >= 1200
    api = Api()
    pub, _ = _fast(r, api, stop, send_spacing_s=0.01, min_interval_s=0.05)
    assert pub.publish_now("tick") is True
    sizes = [len(b) for d, b in api.sent if d == "order_events"]
    assert sizes[:-1] == [jobs.EVENT_BATCH] * (len(sizes) - 1) and 0 < sizes[-1] < jobs.EVENT_BATCH
    assert sum(sizes) >= 1200 and r.gw.new_order_events() == []  # nothing is left for a later publish
    assert pub.drained == len(sizes) - 1 >= 2 and pub.published == 1
    assert [d for d, _ in api.sent][:2] == ["snapshot", "health"] and len(api.sent) == 2 + len(sizes)
    seqs = [e["seq"] for d, b in api.sent if d == "order_events" for e in b]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)  # oldest first, each once
    r.arm()
    r.entered(fill=False)  # a fresh order after the restart
    _until(lambda: "broker_response" in api.events(), 1.0)  # reaches the api at once: nothing queues ahead of it


def test_o2_a_drain_stops_at_a_failed_send_at_the_stop_and_waits_a_send_s_spacing_between_batches() -> None:
    calls: list[float] = []
    answers = [jobs.Published(3, more=True), jobs.Published(1, more=True), jobs.Published(1, False, False)]

    def send() -> jobs.Published:
        calls.append(time.monotonic())
        return answers[len(calls) - 1]

    pub = jobs.EventPublisher(send, lambda: 0, drain=send, send_spacing_s=0.05)
    assert pub.publish_now() is True
    assert len(calls) == 3 and (pub.drained, pub.failed, pub.published) == (2, 1, 1)  # the failed batch ends it
    assert calls[1] - calls[0] >= 0.15 and calls[2] - calls[1] >= 0.05  # a spacing for each send just made
    stopped = threading.Event()
    stopped.set()
    calls.clear()
    pub2 = jobs.EventPublisher(send, lambda: 0, drain=send, send_spacing_s=0.05)
    pub2.start(stopped)  # the stop is known from the start, before the watching thread has run
    assert pub2.publish_now() is True and len(calls) == 1 and pub2.drained == 0  # no batch after the stop
    calls.clear()
    assert jobs.EventPublisher(send, lambda: 0).publish_now() is True and len(calls) == 1  # no drain given: none run


def test_o2_a_tick_that_falls_in_a_drain_makes_the_drain_s_next_step_a_whole_publish(stop: threading.Event) -> None:
    calls: list[str] = []
    gate = threading.Event()

    def whole() -> jobs.Published:
        calls.append("publish")
        return jobs.Published(3, more=len(calls) < 6)

    def batch() -> jobs.Published:
        calls.append("events")
        if len(calls) == 2:
            gate.wait(3)  # the first batch of the drain is in the api when the tick comes
        return jobs.Published(1, more=len(calls) < 6)

    pub = jobs.EventPublisher(whole, lambda: 0, drain=batch, send_spacing_s=0.01)
    t = threading.Thread(target=pub.publish_now, args=("tick",), daemon=True)
    t.start()
    _until(lambda: calls == ["publish", "events"])
    assert pub.publish_now("tick") is False and pub.skipped == 1  # the 60 s tick finds the drain in flight
    gate.set()
    t.join(3)
    # the step after the tick carries the snapshot and the health document; the drain then goes on in batches
    assert calls == ["publish", "events", "publish", "events", "events", "events"] and pub.drained == 5
    calls.clear()
    assert pub.publish_now("tick") is True and calls[:2] == ["publish", "events"]  # a new publish starts clean


def test_o2_publish_events_says_more_only_for_a_full_batch_the_api_took(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered(fill=False)
    api = Api()
    n = len(r.gw.new_order_events())
    assert n >= 3 and jobs.EVENT_BATCH == 500
    api.ok = False
    assert jobs.publish_events(r.gw, api, limit=2) == jobs.Published(1, more=False, ok=False)  # full, not taken
    api.ok = True
    assert jobs.publish_events(r.gw, api, limit=2) == jobs.Published(1, more=True, ok=True)
    assert len(r.gw.new_order_events()) == n - 2
    assert jobs.publish_events(r.gw, api, limit=n) == jobs.Published(1, more=False, ok=True)  # the rest: a short batch
    assert jobs.publish_events(r.gw, api) == jobs.Published(0, more=False, ok=True)  # nothing new: no send


# ---- the heartbeat first, the traces, the watcher --------------------------------------------------------------
def test_o2_a_journal_that_cannot_be_read_still_lets_the_snapshot_and_the_health_document_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered(fill=False)
    api = Api()

    def torn(limit: int = 500) -> list[dict[str, Any]]:
        raise OSError("the journal file could not be read")

    monkeypatch.setattr(r.gw, "new_order_events", torn)
    assert jobs.publish(r.gw, api, "t") == jobs.Published(2, more=False, ok=False)
    assert [d for d, _ in api.sent] == ["snapshot", "health"]


def test_o2_an_event_seen_while_a_publish_is_in_flight_is_published_when_that_one_ends(stop: threading.Event) -> None:
    seq, calls, release = [0], [], threading.Event()

    def publish() -> jobs.Published:
        calls.append(seq[0])
        if len(calls) == 1:
            release.wait(3)  # the tick's publish, still in the api
        return jobs.Published(2)

    pub = jobs.EventPublisher(publish, lambda: seq[0], min_interval_s=0.01, send_spacing_s=0.0, check_s=0.005)
    _start(pub, stop)
    threading.Thread(target=pub.publish_now, args=("tick",), daemon=True).start()
    _until(lambda: calls == [0])
    seq[0] = 1  # an order event lands while that publish is in flight
    time.sleep(0.1)  # many checks: each finds the publish busy
    assert calls == [0] and pub.skipped == 0  # the watcher's own waiting is not a skipped tick
    release.set()
    _until(lambda: calls == [0, 1], 1.0)  # the event was not marked seen: it gets its publish


def test_o2_failed_and_skipped_publishes_and_a_dead_watcher_leave_a_log_line_and_a_count(
    tmp_path: Path, stop: threading.Event
) -> None:
    r = Rig(tmp_path)
    r.arm()
    api, lines = Api(), []
    pub = jobs.event_publisher(r.gw, api, "t", lambda event, **kw: lines.append((event, kw)))
    api.ok = False
    for _ in range(3):
        assert pub.publish_now("tick") is True
    assert lines == [("publish_failed", {})] and (pub.failed, pub.published) == (3, 3)  # one line, not one a try
    api.ok = True
    assert pub.publish_now("tick") is True and pub.publish_now("tick") is True
    assert lines[1:] == [("publish_recovered", {"failed": 3})] and pub.failed == 3
    api.hang.set()
    threading.Thread(target=pub.publish_now, args=("tick",), daemon=True).start()
    _until(api.entered.is_set)
    assert pub.publish_now("tick") is False and pub.publish_now() is False  # a tick, and the watcher's own try
    assert lines[2:] == [("publish_skipped", {"source": "tick"})] and pub.skipped == 1
    api.hang.clear()
    api.release.set()
    # the watcher: started by the first tick, started again by a tick that finds it ended
    done = threading.Event()
    pub.tick(done)
    first = pub.thread
    assert first is not None and first.is_alive() and pub.restarts == 0
    pub.tick(done)
    assert pub.thread is first  # alive: left alone
    done.set()
    first.join(2.0)
    assert not first.is_alive()
    pub.tick(stop)
    assert pub.thread is not first and pub.thread is not None and pub.thread.is_alive() and pub.restarts == 1
    assert ("publish_watcher_restarted", {"restarts": 1}) in lines


def test_o2_an_error_in_the_watcher_s_own_loop_is_logged_and_the_watcher_goes_on(stop: threading.Event) -> None:
    seq, lines, calls = [0], [], []

    def read() -> int:
        if seq[0] == 1:
            seq[0] = 2
            raise OSError("the journal's length could not be read")
        return seq[0]

    def publish() -> jobs.Published:
        calls.append(seq[0])
        return jobs.Published(0)

    pub = jobs.EventPublisher(
        publish, read, log=lambda e, **kw: lines.append((e, kw)), min_interval_s=0.01, check_s=0.005
    )
    t = _start(pub, stop)
    seq[0] = 1
    _until(lambda: calls == [2])
    assert t.is_alive() and pub.errors == 1 and lines == [("publish_watcher_error", {"error": "OSError"})]


def test_o2_a_first_read_of_the_journal_s_length_that_fails_does_not_end_the_watcher(stop: threading.Event) -> None:
    seq, lines, calls, reads = [0], [], [], [0]

    def read() -> int:
        reads[0] += 1
        if reads[0] == 1:
            raise OSError("the journal's length could not be read")  # the watcher's very first read
        return seq[0]

    def publish() -> jobs.Published:
        calls.append(seq[0])
        return jobs.Published(0)

    pub = jobs.EventPublisher(
        publish, read, log=lambda e, **kw: lines.append((e, kw)), min_interval_s=0.01, check_s=0.005
    )
    seq[0] = 1  # an event is appended while the length cannot be read; nothing is appended after it
    t = _start(pub, stop)
    _until(lambda: calls == [1])  # the first good read counts as a change: one publish, with no later event or tick
    n = reads[0]
    _until(lambda: reads[0] >= n + 3)
    assert calls == [1] and t.is_alive()  # one, not one at every look
    assert pub.errors == 1 and lines == [("publish_watcher_error", {"error": "OSError"})]


# ---- a tick in the last step of a drain; a batch of order events the api refuses ----------------------------------


class _Stop:
    """A stop that is never set and notes each wait."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    def wait(self, t: float) -> bool:
        self.waits.append(t)
        return False

    def is_set(self) -> bool:
        return False


def test_o2_a_tick_that_falls_in_the_last_step_of_a_drain_gets_one_whole_publish_after_it() -> None:
    calls: list[str] = []
    pub: jobs.EventPublisher

    def whole() -> jobs.Published:
        calls.append("whole")
        return jobs.Published(3, more=calls.count("whole") == 1)

    def batch() -> jobs.Published:
        calls.append("batch")
        assert pub.publish_now("tick") is False  # the 60 s tick, while the last batch is on its way
        return jobs.Published(1, more=False)

    pub = jobs.EventPublisher(whole, lambda: 0, drain=batch, send_spacing_s=2.0)
    waits = _Stop()
    pub._stop = waits  # type: ignore[assignment]
    assert pub.publish_now("tick") is True
    assert calls == ["whole", "batch", "whole"]  # the snapshot and the health document go again: the tick is kept
    assert waits.waits == [6.0, 2.0]  # a second per send just made, before the batch and before the catch-up
    assert (pub.caught_up, pub.drained, pub.published, pub.skipped) == (1, 1, 1, 1)
    assert pub._tick_missed is False and pub.publish_now("tick") is True  # and the flight is free again
    assert calls[3:] == ["whole"]


def test_o2_a_tick_at_the_very_end_of_a_flight_is_noted_before_the_release_or_runs_itself() -> None:
    calls: list[str] = []
    late: list[threading.Thread] = []

    def whole() -> jobs.Published:
        calls.append("whole")
        return jobs.Published(2)

    pub = jobs.EventPublisher(whole, lambda: 0, send_spacing_s=0.0)
    real = pub._busy

    class Busy:
        """The flight's lock, with a tick arriving in the instant before it is released."""

        def acquire(self, blocking: bool = True) -> bool:
            return real.acquire(blocking=blocking)

        def release(self) -> None:
            if not late:
                late.append(threading.Thread(target=pub.publish_now, args=("tick",), daemon=True))
                late[0].start()
                late[0].join(0.2)  # it can neither be told "busy" nor be forgotten: it waits for this release
            real.release()

    pub._busy = Busy()  # type: ignore[assignment]
    assert pub.publish_now("event") is True
    late[0].join(3)
    assert not late[0].is_alive() and calls == ["whole", "whole"] and pub._tick_missed is False


def _pending(r: Rig, n: int) -> list[int]:
    """At least `n` order events in the journal, none published; their seqs."""
    r.arm()
    r.gw.poll()
    q = 0
    while len(r.gw.new_order_events(5000)) < n:
        q += 1
        assert r.submit(r.intent(qty=q, symbol="NOQ")).codes == ["QUOTE_MISSING"]
    return [int(e["seq"]) for e in r.gw.new_order_events(5000)]


def _drain(r: Rig, api: Api, log: Any, steps: int = 40) -> list[jobs.Published]:
    out = [jobs.publish_events(r.gw, api, log=log)]
    while out[-1].more and len(out) < steps:
        out.append(jobs.publish_events(r.gw, api, log=log))
    return out


def test_o2_a_conflict_on_order_events_is_never_counted_as_delivered_and_is_paged_and_held(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 8)
    bad = seqs[5]
    api, lines = Api(), []
    api.refuse = lambda ev: EventsAnswer(409, "") if bad in [e["seq"] for e in ev] else None

    def log(event: str, **f: Any) -> None:
        lines.append((event, f))

    res = _drain(r, api, log)
    left = [int(e["seq"]) for e in r.gw.new_order_events(5000)]
    assert left == seqs[5:]  # the events before it are delivered; it, and those after it, are not passed over
    assert api.refused[0] == seqs and api.refused[-1] == [bad] and res[-1] == jobs.Published(1, False, False)
    assert r.pages.count("ORDER_EVENTS_CONFLICT") == 1 and "ORDER_EVENT_SKIPPED" not in r.pages
    assert ("order_events_refused", {"status": 409, "code": "", "first_seq": seqs[0], "events": len(seqs)}) in lines
    assert ("order_event_refused", {"status": 409, "code": "", "seq": bad}) in lines
    for _ in range(jobs.EVENT_SKIP_AFTER + 2):  # however often it is sent again
        assert jobs.publish_events(r.gw, api, log=log) == jobs.Published(1, False, False)
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == seqs[5:] and api.refused[-1] == [bad]
    assert r.pages.count("ORDER_EVENTS_CONFLICT") == 1 and len([x for x in lines if x[0] == "order_event_refused"]) == 1
    whole = jobs.publish(r.gw, api, "t", log)  # the snapshot and the health document do not wait for it
    assert whole == jobs.Published(3, False, False) and [d for d, _ in api.sent][-2:] == ["snapshot", "health"]
    api.refuse = None  # the api's copy is put right
    assert all(x.ok for x in _drain(r, api, log)) and r.gw.new_order_events() == []
    assert jobs.publish_events(r.gw, api) == jobs.Published(0) and r.gw.feed.limit is None  # whole batches again


def test_o2_an_order_event_the_api_calls_invalid_is_passed_over_alone_after_three_refusals_and_paged(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 8)
    bad = seqs[5]
    api, lines = Api(), []
    api.refuse = lambda ev: EventsAnswer(422, "INVALID") if bad in [e["seq"] for e in ev] else None

    def log(event: str, **f: Any) -> None:
        lines.append((event, f))

    first = _drain(r, api, log)
    assert first[-1] == jobs.Published(1, False, False) and api.refused[-1] == [bad]  # found, alone: one refusal
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == seqs[5:] and r.gw.feed.tries == 1
    assert jobs.publish_events(r.gw, api, log=log) == jobs.Published(1, False, False)  # the second: still held
    assert "ORDER_EVENT_SKIPPED" not in r.pages and r.gw.feed.tries == 2
    last = _drain(r, api, log)  # the third: the event after it is sent alone and taken, so it is passed over
    assert last[0] == jobs.Published(2, True, False) and all(x.ok for x in last[1:]) and len(last) > 1
    assert api.refused[-1] == [bad] and api.sent[-len(last)][1] == [_journalled(r)[seqs.index(bad) + 1 - len(seqs)]]
    assert r.gw.new_order_events() == [] and r.gw.feed == type(r.gw.feed)()
    stored = [e["seq"] for d, b in api.sent if d == "order_events" for e in b]
    assert stored == [s for s in seqs if s != bad]  # only that one event is missing, and the order is kept
    assert r.pages.count("ORDER_EVENTS_REFUSED") == 1 and r.pages.count("ORDER_EVENT_SKIPPED") == 1
    assert ("order_event_skipped", {"seq": bad, "tries": 3}) in lines
    assert all(set(f) <= {"status", "code", "first_seq", "events", "seq", "tries"} for _, f in lines)


@pytest.mark.parametrize("code", ["UNKNOWN_ENGINE", "UNKNOWN_ACCOUNT_REF", "BAD_JSON", ""])
def test_o2_a_refusal_that_is_not_about_the_event_itself_is_never_passed_over(tmp_path: Path, code: str) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 3)
    api = Api()
    api.refuse = lambda ev: EventsAnswer(422, code) if seqs[0] in [e["seq"] for e in ev] else None  # the others: fine
    for _ in range(jobs.EVENT_SKIP_AFTER * 3):
        _drain(r, api, jobs._no_log)
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == seqs and api.sent == []
    assert r.pages.count("ORDER_EVENTS_REFUSED") == 1 and "ORDER_EVENT_SKIPPED" not in r.pages
    assert r.gw.feed.limit == 1 and r.gw.feed.tries >= jobs.EVENT_SKIP_AFTER


def test_o2_an_event_ahead_of_the_api_s_clock_is_set_aside_paged_and_sent_again_until_taken(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 8)
    bad = seqs[2]
    api, lines, ahead = Api(), [], [True]
    api.refuse = lambda ev: EventsAnswer(422, "AHEAD_OF_CLOCK") if ahead[0] and bad in [e["seq"] for e in ev] else None

    def log(event: str, **f: Any) -> None:
        lines.append((event, f))

    res = _drain(r, api, log)
    assert r.gw.new_order_events() == [] and res[-1].ok  # the events after it are not kept waiting
    assert [e["seq"] for d, b in api.sent for e in b] == [s for s in seqs if s != bad]
    assert [int(e["seq"]) for e in r.gw.feed.aside] == [bad] and (
        "order_event_set_aside",
        {"seq": bad, "aside": 1},
    ) in lines
    assert r.pages.count("ORDER_EVENT_AHEAD_OF_CLOCK") == 1 and "ORDER_EVENTS_REFUSED" not in r.pages
    assert "ORDER_EVENT_SKIPPED" not in r.pages
    assert jobs.publish(r.gw, api, "t", log) == jobs.Published(3, False, True)  # sent again, alone: still ahead
    assert api.refused[-1] == [bad] and len(r.gw.feed.aside) == 1
    ahead[0] = False  # the api's clock has caught up with it
    assert jobs.publish(r.gw, api, "t", log) == jobs.Published(3, False, True)
    assert r.gw.feed.aside == [] and api.sent[-1][1][0]["seq"] == bad  # it is not lost
    assert ("order_event_delivered_late", {"seq": bad, "aside": 0}) in lines
    assert jobs.publish(r.gw, api, "t", log).sends == 2


def test_o2_an_event_set_aside_that_is_then_refused_for_another_reason_is_held_and_paged_never_dropped(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 2)
    api, lines, code = Api(), [], ["AHEAD_OF_CLOCK"]
    api.refuse = lambda ev: EventsAnswer(422, code[0]) if seqs[0] in [e["seq"] for e in ev] else None

    def log(event: str, **f: Any) -> None:
        lines.append((event, f))

    _drain(r, api, log)
    assert len(r.gw.feed.aside) == 1
    kept = r.gw.feed.aside[0]
    api.ok = False
    api.refuse = lambda ev: EventsAnswer(None)
    assert jobs.publish(r.gw, api, "t").sends == 3 and r.gw.feed.aside == [kept]  # no answer: kept
    api.ok = True
    for answer in (EventsAnswer(422, "INVALID"), EventsAnswer(422, "UNKNOWN_ENGINE"), EventsAnswer(409, "")):
        api.refuse = lambda ev, answer=answer: answer
        for _ in range(jobs.EVENT_SKIP_AFTER + 2):  # however often: an event set aside is never dropped
            assert jobs.publish(r.gw, api, "t", log).sends == 3 and r.gw.feed.aside == [kept]
    assert "ORDER_EVENT_SKIPPED" not in r.pages and not [x for x in lines if x[0] == "order_event_skipped"]
    assert r.pages.count("ORDER_EVENTS_REFUSED") == 1 and r.pages.count("ORDER_EVENTS_CONFLICT") == 1
    held = [x for x in lines if x[0] == "order_event_set_aside_refused"]
    assert held == [("order_event_set_aside_refused", {"seq": seqs[0], "status": 422, "code": "INVALID"})]  # once
    api.refuse = None  # the api's side is put right: it is delivered, late
    assert jobs.publish(r.gw, api, "t", log).sends == 3 and r.gw.feed.aside == [] and api.sent[-1][1] == [kept]
    assert ("order_event_delivered_late", {"seq": seqs[0], "aside": 0}) in lines
    assert r.gw.feed == type(r.gw.feed)()


def test_o2_an_event_set_aside_and_refused_goes_behind_the_others_set_aside(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    api = Api()
    a, b, c = {"seq": 1}, {"seq": 2}, {"seq": 3}
    r.gw.feed.aside = [a, b, c]
    api.refuse = lambda ev: EventsAnswer(422, "INVALID") if ev == [a] else None
    assert jobs._send_aside(r.gw, api, jobs._no_log) == 1 and r.gw.feed.aside == [b, c, a]  # the others get their turn
    assert jobs._send_aside(r.gw, api, jobs._no_log) == 1 and r.gw.feed.aside == [c, a]
    api.refuse = lambda ev: EventsAnswer(422, "AHEAD_OF_CLOCK")
    assert jobs._send_aside(r.gw, api, jobs._no_log) == 1 and r.gw.feed.aside == [c, a]  # still ahead: its place kept
    api.refuse = lambda ev: EventsAnswer(500, "")
    assert jobs._send_aside(r.gw, api, jobs._no_log) == 1 and r.gw.feed.aside == [c, a]
    assert r.pages == ["ORDER_EVENTS_REFUSED"]
    r.gw.feed.aside = []
    assert jobs._send_aside(r.gw, api, jobs._no_log) == 0


def test_o2_with_the_set_aside_full_an_event_ahead_of_the_clock_is_held_and_paged(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 3)
    api = Api()
    api.refuse = lambda ev: EventsAnswer(422, "AHEAD_OF_CLOCK")
    r.gw.feed.aside = [{"seq": -5}] * jobs.EVENT_ASIDE_MAX
    for _ in range(3):
        _drain(r, api, jobs._no_log)
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == seqs and len(r.gw.feed.aside) == jobs.EVENT_ASIDE_MAX
    assert r.pages.count("ORDER_EVENTS_REFUSED") == 1 and "ORDER_EVENT_AHEAD_OF_CLOCK" not in r.pages
    r.gw.feed.aside = r.gw.feed.aside[1:]  # room for one
    _drain(r, api, jobs._no_log)
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == seqs[1:]


def test_o2_a_publish_that_cannot_have_the_gateway_lock_in_half_a_second_skips_the_beat(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered(fill=False)
    api, lines, held, go = Api(), [], threading.Event(), threading.Event()

    def poll() -> None:  # a poll whose broker reads are slow holds the lock
        with r.gw.lock:
            held.set()
            go.wait(5)

    t = threading.Thread(target=poll, daemon=True)
    t.start()
    assert held.wait(2)
    t0 = time.monotonic()
    res = jobs.publish(r.gw, api, "t", lambda e, **f: lines.append((e, f)))
    took = time.monotonic() - t0
    go.set()
    t.join(2)
    assert res == jobs.Published(0, False, False, again=True) and api.sent == []
    assert lines == [("publish_lock_busy", {})]
    assert jobs.PUBLISH_LOCK_S == 0.5 and 0.4 < took < 2.0
    assert jobs.publish(r.gw, api, "t").ok and r.gw.new_order_events() == []  # the next one sends it all


def test_o2_after_a_refusal_the_batch_grows_back_as_batches_are_taken(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    n = len(_pending(r, 12))
    api = Api()
    api.refuse = lambda ev: EventsAnswer(409) if len(api.refused) < 2 else None  # the first two sends
    res = _drain(r, api, jobs._no_log)
    assert [len(x) for x in api.refused] == [n, n // 2] and r.gw.new_order_events() == [] and res[-1].ok
    sizes = [len(b) for d, b in api.sent if d == "order_events"]
    assert sizes[:2] == [n // 4, 2 * (n // 4)] and sum(sizes) == n  # halved at a refusal, doubled at a batch taken
    assert jobs.publish_events(r.gw, api, limit=4).sends == 0 and r.gw.feed.limit is None


def test_o2_the_api_client_reports_a_409_and_a_422_on_order_events_and_still_counts_a_409_on_a_snapshot() -> None:
    reply: list[httpx.Response | None] = []

    def h(req: httpx.Request) -> httpx.Response:
        if reply[0] is None:
            raise httpx.ConnectError("down")
        return reply[0]

    c = ApiClient(
        "http://api:8000", "gateway-1", SecretStr("k" * 32), transport=httpx.MockTransport(h), clock=lambda: 1
    )
    for resp, want in [
        (httpx.Response(200, json={"status": "stored"}), EventsAnswer(200)),
        (httpx.Response(409, json={"status": "conflict", "stored": 0}), EventsAnswer(409)),
        (
            httpx.Response(422, json={"error": "INVALID", "codes": [], "errors": ["/0/ts: pattern"]}),
            EventsAnswer(422, "INVALID"),
        ),
        (httpx.Response(422, json={"error": "AHEAD_OF_CLOCK", "codes": []}), EventsAnswer(422, "AHEAD_OF_CLOCK")),
        (httpx.Response(422, text="not json"), EventsAnswer(422)),
        (httpx.Response(503, json=["x"]), EventsAnswer(503)),
        (None, EventsAnswer(None)),
    ]:
        reply[:] = [resp]
        got = c.ingest_events([{"seq": 1}])
        assert got == want and got.taken is (resp is not None and resp.status_code == 200)
    reply[:] = [httpx.Response(409, json={"status": "older"})]
    assert c.ingest("snapshot", {"a": 1}) is True  # the api holds a newer one: delivered
    reply[:] = [httpx.Response(422, json={"error": "INVALID"})]
    assert c.ingest("health", {"a": 1}) is False


def test_o2_the_feed_pages_go_out_at_four_between_the_warnings_and_every_other_page() -> None:
    fired: list[tuple[str, int]] = []

    class P:
        def fire(self, key: str, title: str, message: str, priority: int) -> None:
            fired.append((message, priority))

    for code in [*sorted(FEED_PAGES), "STOP_MISSING", "DNE_SWEEP_FAILED", "STOP_UNDERSIZED_T2"]:
        runtime.fire(P(), "k", code, Environment.LIVE)  # type: ignore[arg-type]
    assert [p for _, p in fired] == [4, 4, 4, 4, 4, 4, 5, 5, 3] and page_priority("ORDER_EVENTS_CONFLICT") == 4
    assert (
        len(FEED_PAGES) == 6
        and {
            "ORDER_EVENT_AHEAD_OF_CLOCK",
            "ORDER_EVENTS_UNDELIVERED",
            "ORDER_EVENTS_JOURNAL_UNREADABLE",
        }
        <= FEED_PAGES
    )
    assert all("order_event" in m for m, p in fired if p == 4)


def test_o2_a_beat_skipped_for_a_busy_lock_is_run_again_within_a_second_for_an_event_and_for_a_tick(
    tmp_path: Path, stop: threading.Event
) -> None:
    r = Rig(tmp_path)
    r.arm()
    api = Api()
    pub, _ = _fast(r, api, stop, min_interval_s=1.5)  # a long debounce: the owed beat must not wait it out
    _until(lambda: pub.thread is not None and pub.thread.is_alive())
    held, go = threading.Event(), threading.Event()

    def poll() -> None:  # one order step, then the lock stays held past the publish's half second
        with r.gw.lock:
            r.entered(fill=False)
            held.set()
            go.wait(5)

    t = threading.Thread(target=poll, daemon=True)
    t.start()
    assert held.wait(3)
    _until(lambda: pub._owed, 3.0)  # the event's publish found the lock busy
    assert api.sent == []
    go.set()
    t.join(3)
    took = _until(lambda: "broker_response" in api.events(), 3.0)  # no further event, and no tick
    assert took < 1.0 and [d for d, _ in api.sent][:2] == ["snapshot", "health"] and not pub._owed
    n = len(api.sent)
    held.clear()
    go.clear()

    def hold() -> None:
        with r.gw.lock:
            held.set()
            go.wait(5)

    t = threading.Thread(target=hold, daemon=True)
    t.start()
    assert held.wait(3)
    assert pub.publish_now("tick") is True and pub._owed and len(api.sent) == n  # the tick's beat, skipped
    go.set()
    t.join(3)
    _until(lambda: len(api.sent) >= n + 2, 4.0)  # once the debounce of the publish just made is over
    assert [d for d, _ in api.sent][n : n + 2] == ["snapshot", "health"]


# ---- the journal is read a part at a time, and an event is marked by its journal line -----------------------------
def _file_reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The bytes each read of the journal file takes from now on (every read goes through `journal.chained`)."""
    seen: list[int] = []
    real = journal_mod.chained

    def spy(data: bytes, prev: str) -> Any:
        seen.append(len(data))
        return real(data, prev)

    monkeypatch.setattr(journal_mod, "chained", spy)
    return seen


def _journalled(r: Rig) -> list[dict[str, Any]]:
    return [
        {k: v for k, v in x.items() if k != ledger.CHAIN_KEY}
        for x in r.journal.records()
        if x.get("schema") == "quantdesk/order_event@1"
    ]


def _stored(api: Api) -> list[dict[str, Any]]:
    return [e for d, b in api.sent if d == "order_events" for e in b]


def test_o2_the_publish_reads_only_the_journal_s_new_lines_and_does_not_open_it_when_it_has_not_grown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    _pending(r, 5)
    r.restart()
    seen, api = _file_reads(monkeypatch), Api()
    size = r.journal.path.stat().st_size
    assert jobs.publish_events(r.gw, api) == jobs.Published(1, False, True)
    assert seen == [size]  # the first read after a start is of the whole file, once
    for _ in range(3):
        assert jobs.publish_events(r.gw, api) == jobs.Published(0)
    assert seen == [size]  # nothing was journalled since: the file is not opened at all
    assert r.submit(r.intent(qty=77, symbol="NOQ")).status == "refused"  # a refusal leaves its order events
    grown = r.journal.path.stat().st_size
    assert grown > size and jobs.publish_events(r.gw, api) == jobs.Published(1, False, True)
    assert seen == [size, grown - size]  # the new lines only, however long the journal is
    assert _stored(api) == _journalled(r)


def test_o2_a_drain_in_many_batches_reads_the_journal_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = Rig(tmp_path)
    _pending(r, 30)
    r.restart()
    seen, api = _file_reads(monkeypatch), Api()
    steps = 0
    while jobs.publish_events(r.gw, api, limit=4).more:
        steps += 1
    assert steps >= 7 and len(seen) == 1 and _stored(api) == _journalled(r)


def test_o2_after_a_restart_the_journal_is_read_in_parts_no_longer_than_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    _pending(r, 12)
    r.restart()
    data = r.journal.path.read_bytes()
    cap = max(len(x) for x in data.split(b"\n")) + 1
    r.gw._tail.cap = cap
    seen, api = _file_reads(monkeypatch), Api()
    first = r.gw.new_order_events(2)
    assert first == _journalled(r)[:2] and seen and max(seen) <= cap and sum(seen) < len(data)  # not the whole file
    while jobs.publish_events(r.gw, api, limit=3).more:
        pass
    assert _stored(api) == _journalled(r) and max(seen) <= cap and len(seen) > 12


def test_o2_order_events_that_share_one_seq_in_the_journal_are_each_sent_and_none_is_passed_by_the_mark(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    _pending(r, 3)
    base = r.gw.new_order_events(5000)[0]
    for i in range(3):  # as a journal outage left them: three order events written with one seq
        r.journal.append({**base, "seq": 4242, "raw": f"n{i}"})
    assert r.submit(r.intent(qty=78, symbol="NOQ")).codes == ["QUOTE_MISSING"]
    r.restart()
    api = Api()
    assert len(_journalled(r)) > 6
    while jobs.publish_events(r.gw, api, limit=1).more:
        pass
    assert [e["raw"] for e in _stored(api) if e["seq"] == 4242] == ["n0", "n1", "n2"]
    assert _stored(api) == _journalled(r) and r.gw.new_order_events() == []


class _Keyed(Api):
    """The api's rule for one order event: its key is (engine, intent_id, seq); the same key with another body is a
    conflict and nothing of the batch is stored."""

    def __init__(self) -> None:
        super().__init__()
        self.held: dict[tuple[str, str, int], dict[str, Any]] = {}

    def ingest_events(self, events: Any) -> EventsAnswer:
        keys = [(e["engine"], e["intent_id"], e["seq"]) for e in events]
        if len(set(keys)) != len(keys) or any(self.held.get(k, e) != e for k, e in zip(keys, events, strict=True)):
            self.refused.append([e["seq"] for e in events])
            return EventsAnswer(409, "")
        self.held.update(zip(keys, events, strict=True))
        return super().ingest_events(events)


def test_o2_the_order_events_of_a_journal_outage_reach_the_api_each_under_its_own_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    real = ledger.append

    def boom(path: Path, rec: object) -> str:
        raise ledger.LedgerWriteError("write failed (OSError)")

    monkeypatch.setattr(ledger, "append", boom)
    r.fill_sells_when_sleeping("ABC")
    assert r.submit(r.intent("exit", qty=10, limit=19.95, stop=None)).status == "accepted"
    waiting = [d for d in r.journal.backlog if d["schema"] == "quantdesk/order_event@1"]
    keys = [(d["engine"], d["intent_id"], d["seq"]) for d in waiting]
    assert len(waiting) >= 2 and len(set(keys)) < len(keys)  # the outage's records were built with one seq
    monkeypatch.setattr(ledger, "append", real)
    assert r.journal.try_recover() is True
    api = _Keyed()
    for limit in (1, 500):
        while jobs.publish_events(r.gw, api, limit=limit).more:
            pass
    assert api.refused == [] and "ORDER_EVENTS_CONFLICT" not in r.pages
    assert _stored(api) == _journalled(r) and len(api.held) == len(_journalled(r)) and r.gw.new_order_events() == []


def test_o2_a_journal_whose_new_part_breaks_the_chain_stops_the_feed_and_not_the_heartbeat(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    _pending(r, 3)
    api = Api()
    assert jobs.publish_events(r.gw, api).ok
    with r.journal.path.open("ab") as fh:
        fh.write(b'{"schema":"quantdesk/order_event@1","seq":1}\n')  # not written by the ledger: no chain
    assert r.submit(r.intent(qty=79, symbol="NOQ")).codes  # the journal's seq moves, or the write fails closed
    r.gw.j.seq += 1
    n = len(_stored(api))
    for _ in range(3):
        assert jobs.publish_events(r.gw, api) == jobs.Published(0, False, False)  # refused each time, nothing sent
    assert len(_stored(api)) == n
    assert jobs.publish(r.gw, api, "t") == jobs.Published(2, False, False)  # the snapshot and the health go out


# ---- a refusal of every event is never read as one bad event; a batch too large; a feed that stays held ----------
def test_o2_when_the_api_calls_every_order_event_invalid_none_is_passed_over(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 4)
    api, lines = Api(), []
    api.refuse = lambda ev: EventsAnswer(422, "INVALID")  # the api's contract and the gateway's differ: every event
    for _ in range(jobs.EVENT_SKIP_AFTER * 4):
        res = _drain(r, api, lambda e, **f: lines.append((e, f)))
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == seqs and api.sent == []  # all still waiting
    assert "ORDER_EVENT_SKIPPED" not in r.pages and not [x for x in lines if x[0] == "order_event_skipped"]
    assert r.pages.count("ORDER_EVENTS_REFUSED") == 1 and r.gw.feed.tries >= jobs.EVENT_SKIP_AFTER
    assert res[-1] == jobs.Published(2, False, False)  # the first alone, then the one after it alone: both refused
    assert api.refused[-2:] == [[seqs[0]], [seqs[1]]]
    api.refuse = None
    assert all(x.ok for x in _drain(r, api, jobs._no_log)) and _stored(api) == _journalled(r)


def test_o2_an_invalid_order_event_with_none_after_it_is_held_until_a_later_one_is_taken(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 4)
    bad = seqs[-1]
    api = Api()
    api.refuse = lambda ev: EventsAnswer(422, "INVALID") if bad in [e["seq"] for e in ev] else None
    for _ in range(jobs.EVENT_SKIP_AFTER + 3):
        res = _drain(r, api, jobs._no_log)
    assert res[-1] == jobs.Published(1, False, False)  # nothing after it to ask the api about: one send, held
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == [bad] and "ORDER_EVENT_SKIPPED" not in r.pages
    assert r.submit(r.intent(qty=80, symbol="NOQ")).codes == ["QUOTE_MISSING"]  # a later event is journalled
    api.ok = False  # and gets no answer: still held
    assert jobs.publish_events(r.gw, api) == jobs.Published(2, False, False) and "ORDER_EVENT_SKIPPED" not in r.pages
    assert int(r.gw.new_order_events(1)[0]["seq"]) == bad

    def boom(ev: Any) -> EventsAnswer:
        if bad in [e["seq"] for e in ev]:
            return EventsAnswer(422, "INVALID")
        raise OSError("no route")

    api.ok, api.refuse = True, boom  # the send of the one after it fails: still held, and nothing is raised
    assert jobs.publish_events(r.gw, api) == jobs.Published(2, False, False) and "ORDER_EVENT_SKIPPED" not in r.pages
    api.refuse = lambda ev: EventsAnswer(422, "INVALID") if bad in [e["seq"] for e in ev] else None
    res = _drain(r, api, jobs._no_log)
    assert res[0] == jobs.Published(2, True, False) and r.pages.count("ORDER_EVENT_SKIPPED") == 1
    once = [e for i, e in enumerate(_stored(api)) if e not in _stored(api)[:i]]  # one was sent before, unanswered
    assert r.gw.new_order_events() == [] and once == [e for e in _journalled(r) if e["seq"] != bad]


def test_o2_a_batch_the_api_calls_too_large_is_halved_without_a_page(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    n = len(_pending(r, 12))
    api, lines = Api(), []
    api.refuse = lambda ev: EventsAnswer(413, "TOO_LARGE") if len(ev) > 3 else None
    res = _drain(r, api, lambda e, **f: lines.append((e, f)))
    assert [len(x) for x in api.refused][:2] == [n, n // 2] and res[-1].ok and r.gw.new_order_events() == []
    assert r.pages == [] and _stored(api) == _journalled(r)
    assert ("order_events_refused", {"status": 413, "code": "TOO_LARGE", "first_seq": 1, "events": n}) in [
        (e, {**f, "first_seq": 1}) for e, f in lines
    ]
    _pending(r, 1)
    api.refuse = lambda ev: EventsAnswer(413, "TOO_LARGE")  # one event alone is too large: held, and paged
    for _ in range(4):
        _drain(r, api, jobs._no_log)
    assert r.pages == ["ORDER_EVENTS_REFUSED"] and r.gw.new_order_events() != [] and r.gw.feed.limit == 1


@pytest.mark.parametrize("status", [401, 403])
def test_o2_an_api_that_refuses_the_key_is_paged_at_once(tmp_path: Path, status: int) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 3)
    api, lines = Api(), []
    api.refuse = lambda ev: EventsAnswer(status, "")
    for _ in range(3):
        assert jobs.publish_events(r.gw, api, log=lambda e, **f: lines.append((e, f))) == jobs.Published(
            1, False, False
        )
    assert r.pages == ["ORDER_EVENTS_UNDELIVERED"]
    assert lines == [("order_events_undelivered", {"status": status, "waited_s": 0})]  # one line, not one a try
    assert [int(e["seq"]) for e in r.gw.new_order_events(5000)] == seqs and r.gw.feed.limit is None  # not halved


@pytest.mark.parametrize(
    "answer", [EventsAnswer(None), EventsAnswer(500, ""), EventsAnswer(503, ""), EventsAnswer(409, ""), None]
)
def test_o2_order_events_held_for_ten_minutes_are_paged(tmp_path: Path, answer: EventsAnswer | None) -> None:
    r = Rig(tmp_path)
    _pending(r, 1)
    api, lines = Api(), []

    def refuse(ev: Any) -> EventsAnswer:
        if answer is None:
            raise OSError("no route")
        return answer

    api.refuse = refuse
    assert jobs.EVENT_HOLD_PAGE_S == 600.0

    def log(e: str, **f: Any) -> None:
        lines.append((e, f))

    jobs.publish_events(r.gw, api, log=log)
    r.clock.t += dt.timedelta(seconds=599)
    jobs.publish_events(r.gw, api, log=log)
    assert "ORDER_EVENTS_UNDELIVERED" not in r.pages
    r.clock.t += dt.timedelta(seconds=1)
    jobs.publish_events(r.gw, api, log=log)
    jobs.publish_events(r.gw, api, log=log)
    assert r.pages.count("ORDER_EVENTS_UNDELIVERED") == 1
    told = [x for x in lines if x[0] == "order_events_undelivered"]
    assert told == [("order_events_undelivered", {"status": answer.status if answer else None, "waited_s": 600})]
    api.refuse = None  # taken: the wait starts over
    assert all(x.ok for x in _drain(r, api, jobs._no_log))
    assert r.gw.feed.since is None and r.gw.feed.told is False and r.gw.feed.held is None  # at the batch taken
    assert jobs.publish_events(r.gw, api) == jobs.Published(0) and r.gw.feed == type(r.gw.feed)()
    _pending(r, 1)
    api.refuse = refuse
    r.clock.t += dt.timedelta(seconds=3600)
    jobs.publish_events(r.gw, api, log=log)
    r.clock.t += dt.timedelta(seconds=599)
    jobs.publish_events(r.gw, api, log=log)
    assert len([x for x in lines if x[0] == "order_events_undelivered"]) == 1  # counted from the new hold's start


def test_o2_a_busy_gateway_lock_is_logged_when_it_becomes_busy_and_when_it_clears(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    api, lines = Api(), []

    def log(e: str, **f: Any) -> None:
        lines.append((e, f))

    assert jobs.publish(r.gw, api, "t", log).ok and lines == []  # free from the start: no line
    held, go = threading.Event(), threading.Event()

    def poll() -> None:
        with r.gw.lock:
            held.set()
            go.wait(10)

    t = threading.Thread(target=poll, daemon=True)
    t.start()
    assert held.wait(2)
    for _ in range(3):
        assert jobs.publish(r.gw, api, "t", log).again
    assert lines == [("publish_lock_busy", {})]  # one line for the three beats skipped
    go.set()
    t.join(2)
    assert jobs.publish(r.gw, api, "t", log).ok and jobs.publish(r.gw, api, "t", log).ok
    assert lines == [("publish_lock_busy", {}), ("publish_lock_free", {})]


# ---- a lost page is never swallowed by the page fired after it ---------------------------------------------------
TG_TOKEN = "4242:test-token-for-tests-only_x"  # a test value with the shape of a Bot API token


def _losing_alerts(root: Path) -> Alerts:
    """core's real Alerts on Telegram alone, over a mock wire that refuses (401, never spooled) the priority-5 page
    `execution: stop_missing` and takes every other page: that page is lost, the others go through."""

    def wire(req: httpx.Request) -> httpx.Response:
        text = str(json.loads(req.content).get("text", ""))
        if text.rstrip().endswith("execution: stop_missing"):
            return httpx.Response(401, json={"ok": False})
        return httpx.Response(200, json={"ok": True})

    return Alerts(root, TelegramTarget.of(SecretStr(TG_TOKEN), "-1007"), transport=httpx.MockTransport(wire))


@pytest.mark.parametrize("after", ["feed_page", "resolve", "lapsed"])
def test_o2_a_lost_page_still_turns_entries_off_when_another_page_was_fired_after_it(
    tmp_path: Path, after: str
) -> None:
    pager = Pager(_losing_alerts(tmp_path / "alerts"))
    lines: list[tuple[str, dict[str, Any]]] = []
    pages = runtime.Pages(pager, lambda code: code, lambda e, **f: lines.append((e, f)), Environment.LIVE)
    r = Rig(tmp_path)
    r.arm()
    r.gw.pager_check = pages.check
    pages.page("STOP_MISSING")  # priority 5: lost in the pager's thread
    _until(lambda: pager.lost == 1)
    if after == "feed_page":
        pages.page("ORDER_EVENTS_REFUSED")  # the next call into the pager is handed the loss, once
    elif after == "resolve":
        pages.resolve("STOP_MISSING")  # never raises into the gateway
    else:
        pages.lapsed("STOP_MISSING")  # nor does the end of a condition that no longer applies
    assert lines[-1] == ("page_lost", {"code": "ORDER_EVENTS_REFUSED" if after == "feed_page" else "STOP_MISSING"})
    pager.check()  # the pager itself no longer holds it: only `pages` can still tell the gateway
    res = r.submit(r.intent())
    assert res.status == "refused" and res.codes[0] == "PAGE_LOST"  # the entry gate hears of it
    pager.check()  # told once, as the pager's own check is: the gateway holds it from here (W2)
    assert "PAGE_LOST" in r.submit(r.intent(qty=2)).codes
    pager.close(2.0)


def test_o2_pages_without_a_pager_only_log_and_with_one_fire_and_resolve_under_the_page_s_key() -> None:
    lines: list[tuple[str, dict[str, Any]]] = []
    none = runtime.Pages(None, lambda code: "k-" + code, lambda e, **f: lines.append((e, f)), Environment.LIVE)
    none.page("STOP_MISSING")
    none.resolve("STOP_MISSING")
    with pytest.raises(PagerUnavailable):  # W3: no pager is no entries, never "nothing lost"
        none.check()
    assert lines == [("page", {"code": "STOP_MISSING"}), ("resolved", {"code": "STOP_MISSING"})]
    calls: list[tuple[Any, ...]] = []

    class P:
        def fire(self, *a: Any) -> None:
            calls.append(("fire", *a))

        def resolve(self, *a: Any) -> None:
            calls.append(("resolve", *a))

        def check(self) -> None:
            calls.append(("check",))

    pages = runtime.Pages(P(), lambda code: "k-" + code, lambda e, **f: None, Environment.LIVE)  # type: ignore[arg-type]
    pages.page("ORDER_EVENT_SKIPPED")
    pages.page("STOP_MISSING")
    pages.resolve("STOP_MISSING")
    pages.check()
    assert calls == [
        ("fire", "k-ORDER_EVENT_SKIPPED", "QD execution", "execution: order_event_skipped", 4),
        ("fire", "k-STOP_MISSING", "QD execution", "execution: stop_missing", 5),
        ("resolve", "k-STOP_MISSING", "QD execution", "execution: stop_missing cleared"),
        ("check",),
    ]


def test_o2_pages_say_a_lapsed_end_and_a_held_page_and_send_warnings_at_three_feed_pages_at_four() -> None:
    lines: list[tuple[str, dict[str, Any]]] = []
    none = runtime.Pages(None, lambda code: "k-" + code, lambda e, **f: lines.append((e, f)), Environment.LIVE)
    none.lapsed("LEASE_LOST")
    none.held("LEASE_LOST")
    assert lines == [("lapsed", {"code": "LEASE_LOST"}), ("page_held", {"code": "LEASE_LOST"})]
    calls: list[tuple[Any, ...]] = []

    class P:
        def fire(self, *a: Any) -> None:
            calls.append(("fire", *a))

        def resolve(self, *a: Any) -> None:
            calls.append(("resolve", *a))

    lines.clear()
    pages = runtime.Pages(P(), lambda code: "k-" + code, lambda e, **f: lines.append((e, f)), Environment.LIVE)  # type: ignore[arg-type]
    pages.page("STOP_UNDERSIZED_T1")
    pages.page("ORDER_EVENTS_UNDELIVERED")
    pages.page("LEASE_LOST")
    pages.held("LEASE_LOST")
    pages.lapsed("LEASE_LOST")
    assert calls == [
        ("fire", "k-STOP_UNDERSIZED_T1", "QD execution", "execution: stop_undersized_t1", 3),
        ("fire", "k-ORDER_EVENTS_UNDELIVERED", "QD execution", "execution: order_events_undelivered", 4),
        ("fire", "k-LEASE_LOST", "QD execution", "execution: lease_lost", 5),
        ("resolve", "k-LEASE_LOST", "QD execution", "execution: lease_lost no longer applies"),
    ]
    assert ("page_held", {"code": "LEASE_LOST"}) in lines and ("lapsed", {"code": "LEASE_LOST"}) in lines
    assert all(runtime.page_priority(c) == 4 for c in FEED_PAGES)


def test_o2_a_post_to_the_api_is_the_canonical_body_signed_as_sent_at_the_document_s_path() -> None:
    seen: list[httpx.Request] = []
    down = [False]

    def h(req: httpx.Request) -> httpx.Response:
        if down[0]:
            raise httpx.ReadTimeout("slow")
        seen.append(req)
        return httpx.Response(200, json={"status": "stored"})

    key = SecretStr("k" * 32)
    c = ApiClient("http://api:8000", "gateway-1", key, transport=httpx.MockTransport(h), clock=lambda: 1765000000)
    body = [{"seq": 2, "event": "sent", "b": None}, {"a": 1}]
    assert c.ingest_events(body) == EventsAnswer(200) and c.ingest("snapshot", {"z": 1, "a": [2]}) is True
    first, second = seen
    assert (first.method, first.url.path, second.url.path) == ("POST", "/ingest/order_events", "/ingest/snapshot")
    assert first.content == canonical_json(body).encode() and second.content == b'{"a":[2],"z":1}'
    assert first.headers["content-type"] == "application/json" and first.headers[KEY_HEADER] == "gateway-1"
    assert first.headers[TS_HEADER] == "1765000000" and second.headers[TS_HEADER] == "1765000001"  # a second each
    assert first.headers[SIG_HEADER] == sign(first.content, key, 1765000000)  # over the bytes sent, at that second
    assert second.headers[SIG_HEADER] == sign(second.content, key, 1765000001)
    down[0] = True
    assert c._post("health", {"a": 1}) is None and c.ingest("health", {"a": 1}) is False  # no answer: never raised
    assert c.ingest_events(body) == EventsAnswer(None)


def test_o2_the_serve_loop_s_publisher_is_wired_to_this_gateway_api_version_and_log_with_the_live_waits(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 3)
    api, lines = Api(), []
    pub = jobs.event_publisher(r.gw, api, "9.9.9", lambda e, **f: lines.append((e, f)))
    assert (pub.min_interval_s, pub.send_spacing_s, pub.check_s) == (1.0, 1.0, jobs.EVENT_CHECK_S)
    assert jobs.EVENT_PUBLISH_MIN_S == 1.0 and jobs.EVENT_SEND_SPACING_S == 1.0
    assert pub._seq() == (r.gw.j.seq, 0)
    r.journal.backlog.append({"schema": "x"})
    assert pub._seq() == (r.gw.j.seq, 1)  # a record waiting for a journal that is down is an event too
    r.journal.backlog.clear()
    api.refuse = lambda ev: EventsAnswer(409, "")  # the publish's log and the drain's log are the one given
    assert pub._publish() == jobs.Published(3, True, False)
    assert [d for d, _ in api.sent] == ["snapshot", "health"] and api.sent[1][1]["version"] == "9.9.9"
    assert lines == [("order_events_refused", {"status": 409, "code": "", "first_seq": seqs[0], "events": len(seqs)})]
    r.gw.feed.limit = 1  # the next send is the first event alone
    assert pub._drain is not None and pub._drain() == jobs.Published(1, False, False)
    assert lines[-1] == ("order_event_refused", {"status": 409, "code": "", "seq": seqs[0]}) and len(lines) == 2
    assert len(api.sent) == 2  # the drain sends order events only


def test_o2_a_tick_starts_the_watcher_once_counts_a_restart_only_for_an_ended_one_and_publishes_as_the_tick(
    stop: threading.Event,
) -> None:
    lines: list[tuple[str, dict[str, Any]]] = []
    ran = threading.Event()

    def publish() -> jobs.Published:
        ran.set()
        return jobs.Published(2)

    pub = jobs.EventPublisher(publish, lambda: 0, log=lambda e, **f: lines.append((e, f)), check_s=0.005)
    done = threading.Event()
    done.set()
    pub.tick(done)  # after the stop: no thread of either kind
    assert pub.thread is None and not ran.wait(0.05) and pub.published == 0
    first_stop = threading.Event()
    pub.tick(first_stop)
    first = pub.thread
    assert first is not None and first.is_alive() and first.daemon and pub.restarts == 0 and lines == []
    assert ran.wait(2) and _until(lambda: pub.published == 1) >= 0  # the tick's own publish, with nothing journalled
    names = {t.name for t in threading.enumerate()}
    assert first.name in names
    first_stop.set()
    first.join(2)
    pub.tick(stop)
    assert pub.thread is not first and pub.restarts == 1 and lines == [("publish_watcher_restarted", {"restarts": 1})]
    _until(lambda: pub.published == 2)
    pub.join(0.01)  # returns: the watcher is alive and only waited for
    assert pub.thread is not None and pub.thread.is_alive()


# ---- a journal the feed cannot read is paged at once -----------------------------------------------------------------
def _unreadable(r: Rig) -> None:
    """A line the ledger did not write, in the part of the journal the feed has not read: the chain breaks there."""
    with r.journal.path.open("ab") as fh:
        fh.write(b'{"schema":"quantdesk/order_event@1","seq":1}\n')
    assert r.submit(r.intent(qty=79, symbol="NOQ")).codes
    r.gw.j.seq += 1


def test_o2_a_journal_the_feed_cannot_read_is_paged_at_once_and_again_as_undelivered_after_ten_minutes(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    _pending(r, 3)
    api, lines = Api(), []
    assert jobs.publish_events(r.gw, api).ok
    _unreadable(r)

    def log(e: str, **f: Any) -> None:
        lines.append((e, f))

    assert page_priority("ORDER_EVENTS_JOURNAL_UNREADABLE") == 4  # a feed page: it never turns entries off
    for minute in (0, 15, 30, 45):  # the snapshot and the health keep going out all the while
        r.clock.t += dt.timedelta(minutes=15 if minute else 0)
        assert jobs.publish_events(r.gw, api, log=log) == jobs.Published(0, False, False)
        assert jobs.publish(r.gw, api, "t", log=log).sends >= 2
        if minute == 0:
            assert r.pages == ["ORDER_EVENTS_JOURNAL_UNREADABLE"] and r.gw.feed.since is not None
        else:
            assert r.pages == ["ORDER_EVENTS_JOURNAL_UNREADABLE", "ORDER_EVENTS_UNDELIVERED"]
    assert [x for x in lines if x[0].startswith("order_events_")] == [
        ("order_events_journal_unreadable", {}),
        ("order_events_undelivered", {"status": None, "waited_s": 900}),
    ]  # one line each, not one a publish


def test_o2_marking_events_published_does_not_take_the_gateway_lock(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    seqs = _pending(r, 6)
    owned = r.gw.lock._is_owned  # type: ignore[attr-defined]  # the re-entrant lock's own answer for this thread
    with r.gw.lock:
        assert owned()
    held: list[tuple[int, bool]] = []
    real = r.gw.mark_published

    def spy(events: list[dict[str, Any]]) -> None:
        held.append((len(events), owned()))
        real(events)

    r.gw.mark_published = spy  # type: ignore[method-assign]

    def refuse(ev: Any) -> EventsAnswer | None:
        got = [int(e["seq"]) for e in ev]
        if seqs[0] in got:
            return EventsAnswer(422, "AHEAD_OF_CLOCK")  # alone: set aside
        return EventsAnswer(422, "INVALID") if seqs[1] in got else None  # alone, three times: passed over

    api = Api()
    api.refuse = refuse
    for _ in range(jobs.EVENT_SKIP_AFTER + 2):
        _drain(r, api, jobs._no_log)
    assert r.gw.new_order_events() == [] and {"ORDER_EVENT_AHEAD_OF_CLOCK", "ORDER_EVENT_SKIPPED"} <= set(r.pages)
    # the event set aside (1), the one passed over with the one after it (2), and a batch taken: never under it
    assert [n for n, _ in held][:2] == [1, 2] and len(held) >= 3 and not any(under for _, under in held)


def test_o2_a_journal_that_turns_unreadable_is_logged_each_time_and_its_wait_starts_even_when_the_page_fails(
    tmp_path: Path,
) -> None:
    r = Rig(tmp_path)
    _pending(r, 2)
    api, lines = Api(), []
    api.refuse = lambda ev: EventsAnswer(500, "")
    read = r.gw.new_order_events

    def log(e: str, **f: Any) -> None:
        lines.append(e)

    def broken(limit: int = 0) -> Any:
        raise OSError("the chain breaks")

    jobs.publish_events(r.gw, api, log=log)  # events already wait when the journal breaks
    since = r.gw.feed.since
    assert since is not None and lines == []
    r.gw.new_order_events = broken  # type: ignore[method-assign]
    for _ in range(3):
        jobs.publish_events(r.gw, api, log=log)
    assert lines == ["order_events_journal_unreadable"] and r.gw.feed.since == since  # once, and the wait goes on
    r.gw.new_order_events = read  # type: ignore[method-assign]
    jobs.publish_events(r.gw, api, log=log)  # readable again
    r.gw.new_order_events = broken  # type: ignore[method-assign]
    jobs.publish_events(r.gw, api, log=log)
    assert lines == ["order_events_journal_unreadable"] * 2  # a second break is a second line

    r2 = Rig(tmp_path / "two")
    r2.gw.new_order_events = broken  # type: ignore[method-assign]

    def no_page(code: str) -> None:
        raise OSError("the pager is down")

    r2.gw.feed_page = no_page  # type: ignore[method-assign]
    assert jobs.publish_events(r2.gw, api) == jobs.Published(0, False, False)  # never raises
    assert r2.gw.feed.since == r2.gw.now()  # the ten minutes are counted from here all the same
