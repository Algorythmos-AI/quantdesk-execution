"""O2: a publish to quantdesk-api soon after an order or fill event, beside the one every 60 s (jobs.EventPublisher).

The publisher watches the journal's length from its own thread; nothing is called from the order path. These tests
run it on real threads with short waits, against an api double that records, refuses or hangs."""

from __future__ import annotations

import itertools
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger

from doubles.rig import Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution import jobs
from quantdesk_execution.broker.stream import TradeUpdate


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

    def ingest(self, doc: str, body: Any) -> bool:
        if self.gw is not None:
            self.lock_free.append(_lock_is_free(self.gw))
        self.entered.set()
        if self.hang.is_set():
            self.release.wait(3)
        self.sent.append((doc, body))
        return self.ok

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


def test_o2_a_hung_api_never_delays_a_submit_or_a_poll_and_holds_one_thread(
    tmp_path: Path, stop: threading.Event
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    api = Api()
    api.hang.set()
    pub, _ = _fast(r, api, stop)
    threads = threading.active_count()
    r.entered(fill=False)  # the event: the publisher picks it up and hangs in its first send
    _until(api.entered.is_set)
    t0 = time.monotonic()
    doc, tr = r.entered(fill=False, symbol="XYZ")  # a second entry is checked, sent and answered meanwhile
    r.b.fill(tr.entry_cid, "20.00")
    for _ in range(20):
        r.clock.sleep(2)
        r.gw.poll()
    assert time.monotonic() - t0 < 1.0  # none of it waited on the api (each of its sends hangs for 3 s)
    assert r.trade(doc).state == "open" and _lock_is_free(r.gw)
    assert pub.publish_now() is False  # the 60 s tick finds one in flight and returns at once
    assert pub.published == 0 and api.sent == [] and threading.active_count() == threads  # nothing piles up
    api.hang.clear()
    api.release.set()
    _until(lambda: r.gw.new_order_events() == [])  # once the api answers, every event goes out
    time.sleep(0.3)
    assert 2 <= pub.published <= 3 and len(set(map(str, api.events()))) >= 4
    seqs = [e["seq"] for d, body in api.sent if d == "order_events" for e in body]
    assert len(seqs) == len(set(seqs))  # and each once


def test_o2_a_failed_publish_is_not_retried_in_a_loop(tmp_path: Path, stop: threading.Event) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.poll()
    api = Api()
    api.ok = False  # the api refuses every send
    pub, _ = _fast(r, api, stop)
    r.entered(fill=False)
    _until(lambda: pub.published >= 1)
    time.sleep(0.2)
    tries = pub.published  # one, or two when the first began while the entry was still writing its records
    time.sleep(0.4)  # eight debounce windows with nothing new
    assert pub.published == tries <= 2 and r.gw.new_order_events()  # the events wait for the next event or tick
    api.ok = True
    assert pub.publish_now() is True and r.gw.new_order_events() == []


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
    _until(lambda: pub.published == 2)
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
