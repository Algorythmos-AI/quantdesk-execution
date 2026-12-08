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


def _until(cond: Any, timeout_s: float = 3.0) -> float:
    """Wait for `cond()`; the seconds it took. Fails the test when it never holds."""
    t0 = time.monotonic()
    while not cond():
        assert time.monotonic() - t0 < timeout_s, "the condition never held"
        time.sleep(0.005)
    return time.monotonic() - t0


def _fast(r: Rig, api: Api, stop: threading.Event, **kw: Any) -> tuple[jobs.EventPublisher, threading.Thread]:
    opts = {"min_interval_s": 0.05, "send_spacing_s": 0.0, "check_s": 0.005, **kw}
    pub = jobs.EventPublisher(lambda: jobs.publish(r.gw, api, "t"), lambda: r.gw.j.seq, **opts)
    t = threading.Thread(target=pub.run, args=(stop,), daemon=True)
    t.start()
    return pub, t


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
    pub, t = jobs.start_event_publisher(r.gw, api, "t", stop)  # the serve loop's own wiring and waits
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

    def publish() -> int:
        runs.append((time.monotonic(), seq[0]))
        return 3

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

    def publish() -> int:
        runs.append(time.monotonic())
        return 3  # snapshot, health, order events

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
    assert jobs.publish(r.gw, api, "t") >= 2 and [d for d, _ in api.sent][:2] == ["snapshot", "health"]
    assert jobs.publish(r.gw, api, "t") == 2  # nothing new: the snapshot and the health document only
    r.entered(fill=False)
    api.ok = False
    assert jobs.publish(r.gw, api, "t") == 3 and r.gw.new_order_events()  # refused: the events are still new
    api.ok = True
    assert jobs.publish(r.gw, api, "t") == 3 and r.gw.new_order_events() == []
    assert jobs.publish(r.gw, api, "t") == 2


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
    assert jobs.publish(r.gw, api, "t") == 3
    assert reads == [True] and api.lock_free == [True, True, True]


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
    jobs.start_event_publisher(r.gw, api, "t", stop)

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

    def publish() -> int:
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
    pub, t = jobs.start_event_publisher(r.gw, api, "t", stop)
    r.entered(fill=False)
    _until(api.entered.is_set, 1.0)
    stop.set()
    t.join(0.2)
    assert t.is_alive() and t.daemon  # stuck in the api: the serve loop's bounded join gives up and the process ends
    api.release.set()
    t.join(2.0)
    assert not t.is_alive() and pub.published == 1  # it never starts another publish after the stop


def test_o2_the_serve_loop_starts_the_publisher_and_its_60_s_tick_goes_through_it() -> None:
    src = (Path(__file__).resolve().parents[2] / "src" / "quantdesk_execution" / "__main__.py").read_text("utf-8")
    assert "jobs.start_event_publisher(gw, api, __version__, stop)" in src
    assert "threading.Thread(target=pub.publish_now, daemon=True).start()" in src  # single flight with the events
    assert "target=jobs.publish" not in src and "pub_thread.join(2.0)" in src
