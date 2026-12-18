"""B1: the off-host ping `qd-execution` says whether the gateway is fit to manage positions (`jobs.fit_ping`).

Watching (armed, or holding) and unfit for two ticks in a row sends `/fail` with one fixed word; fit sends success;
not watching (disarmed and flat) keeps the old rule (success while the journal is healthy). The ping only reports."""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.hc import HealthChecks

from doubles.rig import Rig
from quantdesk_execution import jobs, runtime
from quantdesk_execution.broker.base import TransportError

SAT = dt.datetime(2026, 12, 5, 11, 0, tzinfo=ET)  # a Saturday


class _Ping:
    """The off-host check: every ping as (slug, signal, body)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def ping_async(self, slug: str, signal: str = "", body: str = "") -> None:
        self.calls.append((slug, signal, body))

    @property
    def slugs(self) -> list[str]:
        return [s for s, _, _ in self.calls]

    @property
    def fails(self) -> list[str]:
        return [b for _, sig, b in self.calls if sig == "fail"]

    @property
    def oks(self) -> int:
        return sum(1 for _, sig, _ in self.calls if sig == "")


def _tick(r: Rig, hc: _Ping, n: int = 1) -> None:
    for _ in range(n):
        jobs.fit_ping(r.gw, hc)


def _polls(r: Rig, seconds: float, step: float = 10.0) -> None:
    """Polls every `step` seconds for `seconds`."""
    t = 0.0
    while t < seconds:
        r.clock.sleep(step)
        r.gw.poll()
        t += step


def _armed(tmp: Path, **kw: Any) -> Rig:
    r = Rig(tmp, **kw)
    r.gw.stream_healthy = True
    r.arm()
    assert r.gw.armed()
    return r


def _holding(tmp: Path) -> Rig:
    r = _armed(tmp)
    r.entered()
    assert r.gw.fitness() == (True, None, False)
    return r


def _state(r: Rig) -> tuple[Any, ...]:
    """Everything trading reads: arming, disarms, latches, entries off, trades, the broker's orders and calls."""
    return (
        r.gw.armed(),
        dict(r.gw.disarmed),
        r.gw.latches.active(r.gw.ny_date()),
        set(r.gw.entries_off),
        {k: (t.state, t.held, t.stop_broker_id) for k, t in r.oms.trades.items()},
        {k: (o.status, o.qty) for k, o in r.b.orders.items()},
        dict(r.b.calls),
        list(r.b.placed),
    )


# ---- the named cases ------------------------------------------------------------------------------------------
def test_armed_gateway_with_a_stale_broker_view_sends_fail_within_two_ticks(tmp_path: Path) -> None:
    r, hc = _armed(tmp_path), _Ping()
    _tick(r, hc)
    assert hc.calls == [(jobs.HC_SLUG, "", "")]
    r.b.fail_reads = 10_000  # every broker read fails from here: the view ages
    _polls(r, 40)
    _tick(r, hc)
    assert hc.fails == []  # one bad tick sends nothing
    _tick(r, hc)
    assert hc.fails == ["BROKER_VIEW_STALE"] and hc.oks == 1
    _tick(r, hc)
    assert hc.fails == ["BROKER_VIEW_STALE"] * 2  # each tick until fit
    assert "OVERNIGHT_HOLD" not in r.pages


def test_disarmed_flat_gateway_on_a_weekend_never_fails(tmp_path: Path) -> None:
    r, hc = Rig(tmp_path, now=SAT), _Ping()
    r.gw.poll()
    r.b.fail_reads = 10_000  # nothing can be read, the stream is down and nothing polls: nobody is watching
    for _ in range(120):  # two hours of ticks
        r.clock.sleep(60)
        _tick(r, hc)
    assert hc.fails == [] and hc.oks == 120 and set(hc.slugs) == {jobs.HC_SLUG}
    assert r.pages == []
    r.journal.healthy = False
    _tick(r, hc, 3)
    assert hc.fails == [] and hc.oks == 120  # the old rule: a dead journal is silence, never /fail


def test_holding_but_disarmed_still_watched(tmp_path: Path) -> None:
    r, hc = _holding(tmp_path), _Ping()
    r.gw.disarm("TEST")
    assert not r.gw.armed() and r.gw.fitness() == (True, None, False)
    r.b.fail_reads = 10_000
    _polls(r, 40)
    _tick(r, hc, 2)
    assert hc.fails == ["BROKER_VIEW_STALE"]


def test_one_bad_tick_does_not_fail(tmp_path: Path) -> None:
    r, hc = _armed(tmp_path), _Ping()
    for _ in range(3):
        r.b.fail_reads = 10_000
        _polls(r, 40)
        _tick(r, hc)  # unfit
        r.b.fail_reads = 0
        r.gw.poll()
        _tick(r, hc)  # fit again before a second bad tick
    assert hc.fails == [] and hc.oks == 3


def test_the_ping_never_changes_trading_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, hc = _holding(tmp_path), _Ping()
    r.b.fail_reads = 10_000
    _polls(r, 40)
    r.b.fail_reads = 0
    before, pages = _state(r), list(r.pages)
    for word in ("BROKER_VIEW_STALE", None):
        if word is None:  # a fit that cannot be read, too
            monkeypatch.setattr(r.gw, "fitness", lambda: (_ for _ in ()).throw(RuntimeError("x")))
        _tick(r, hc, 5)
    assert hc.fails == ["BROKER_VIEW_STALE"] * 4 + ["FIT_UNREADABLE"] * 5
    assert _state(r) == before and r.pages == pages  # no broker call, no latch, no disarm, no page


def test_fit_again_sends_success(tmp_path: Path) -> None:
    r, hc = _armed(tmp_path), _Ping()
    r.b.fail_reads = 10_000
    _polls(r, 40)
    _tick(r, hc, 3)
    assert hc.fails == ["BROKER_VIEW_STALE"] * 2
    r.b.fail_reads = 0
    r.gw.poll()
    _tick(r, hc)
    assert hc.calls[-1] == (jobs.HC_SLUG, "", "")  # the success resolves the check
    r.b.fail_reads = 10_000
    _polls(r, 40)
    _tick(r, hc)
    assert hc.fails == ["BROKER_VIEW_STALE"] * 2  # the count started again at the success


def _after_close_unprotected(r: Rig) -> None:
    """Holding at 16:05 with no stop resting at the broker for all of it (the one there is short by one): not
    protected_at_broker, and outside the latch's count, so in session this alone is POSITION_UNPROTECTED."""
    r.clock.t = dt.datetime(2026, 12, 1, 16, 5, tzinfo=ET)
    t = next(iter(r.oms.active()))
    r.b.orders[t.stop_broker_id].qty = t.held - 1
    r.gw.poll()
    r.clock.sleep(20)
    r.gw.poll()
    assert r.gw._off_hours() and r.gw._held_unprotected()
    assert any(t.held > 0 for t in r.oms.active())


def test_overnight_hold_does_not_fail(tmp_path: Path) -> None:
    r, hc = _holding(tmp_path), _Ping()
    r.gw.disarm("TEST")
    _after_close_unprotected(r)
    pages = len(r.pages)
    for _ in range(30):
        r.clock.sleep(20)
        r.gw.poll()
        _tick(r, hc)
    assert r.gw._held_unprotected()
    assert hc.fails == [] and hc.oks == 30
    assert r.pages[pages:].count("OVERNIGHT_HOLD") == 1  # once a day, not every minute
    assert runtime.page_priority("OVERNIGHT_HOLD") == 4  # a notice: a lost one never turns entries off
    r.clock.t = dt.datetime(2026, 12, 2, 9, 0, tzinfo=ET)  # before the next open: not after a close
    r.gw.poll()
    _tick(r, hc, 2)
    assert hc.fails == [] and r.pages[pages:].count("OVERNIGHT_HOLD") == 1


def test_an_armed_holder_after_the_close_needs_no_protection_but_the_rest(tmp_path: Path) -> None:
    r, hc = _holding(tmp_path), _Ping()
    _after_close_unprotected(r)
    assert r.gw.armed()
    _tick(r, hc, 2)
    assert hc.fails == [] and hc.oks == 2
    r.gw.stream_healthy = False
    r.gw._stream_down_since = r.clock().timestamp() - 301
    _tick(r, hc, 2)
    assert hc.fails == ["TRADE_STREAM_DOWN"]


def test_a_disarmed_holder_whose_calendar_is_lost_in_session_gets_the_full_rule(tmp_path: Path) -> None:
    """Off hours must be proven: with no calendar the session cannot be told, so the full rule applies."""
    r, hc = _holding(tmp_path), _Ping()
    r.gw.disarm("TEST")
    r.market.cal = None
    r.gw.calendar = None
    r.gw.poll()
    _tick(r, hc, 2)
    assert hc.fails == ["CALENDAR_NOT_COVERED"]


def test_a_disarmed_holder_before_the_open_needs_the_journal_lease_and_view_only(tmp_path: Path) -> None:
    r, hc = _holding(tmp_path), _Ping()
    r.gw.disarm("TEST")
    r.clock.t = dt.datetime(2026, 12, 2, 8, 0, tzinfo=ET)  # the next morning, before the open
    r.gw.stream_healthy = False
    _polls(r, 400)  # the stream down for longer than it may be in session
    _tick(r, hc, 3)
    assert hc.fails == [] and hc.oks == 3 and r.gw._off_hours()
    r.market.cal = None
    r.gw.calendar = None  # now the session cannot be told: not proven off hours
    r.gw.poll()
    _tick(r, hc, 2)
    assert hc.fails == ["CALENDAR_NOT_COVERED"]


def test_a_position_inside_its_two_poll_latch_is_fit(tmp_path: Path) -> None:
    """A stop gone at one fresh poll is inside the unprotected latch's count: fit. At the second the latch trips."""
    r, hc = _holding(tmp_path), _Ping()
    r.b.refuse_stop_types = {"stop", "stop_limit"}
    for o in r.b.orders.values():
        if o.side == "sell" and o.type in ("stop", "stop_limit"):
            o.status = "expired"
    r.gw.poll()
    assert r.gw._unprotected and max(r.gw._unprotected.values()) == 1
    _tick(r, hc, 2)
    assert hc.fails == [] and hc.oks == 2
    r.clock.sleep(5)
    r.gw.poll()
    _tick(r, hc, 2)
    assert hc.fails == ["UNPROTECTED_LATCH"] and r.pages.count("LATCH_UNPROTECTED") == 1


# ---- one per condition, each with its word --------------------------------------------------------------------
def _journal(r: Rig) -> None:
    r.journal.healthy = False


def _lease(r: Rig) -> None:
    r.lease_store.down = True
    r.gw.poll()


def _view(r: Rig) -> None:
    r.b.fail_reads = 10_000
    _polls(r, 40)


def _clock(r: Rig) -> None:
    def down() -> Any:
        raise TransportError("clock down")

    r.b.clock = down  # type: ignore[method-assign]
    _polls(r, 40)


def _calendar(r: Rig) -> None:
    r.market.cal = None
    r.gw.calendar = None
    r.gw.poll()


def _stream(r: Rig) -> None:
    r.gw.stream_healthy = False
    _polls(r, 310)


def _latch(r: Rig) -> None:
    r.gw.latches.trip("unprotected", r.gw.ny_date().isoformat(), "UNPROTECTED", r.clock())


def _latch_unreadable(r: Rig) -> None:
    p = r.data / "latches" / "unprotected"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{not json", encoding="utf-8")


def _position(r: Rig) -> None:
    """The stop rests for part of the position only: working, but not protected_at_broker."""
    t = next(iter(r.oms.active()))
    r.b.orders[t.stop_broker_id].qty = t.held - 1
    r.gw.poll()


def _entitlement(r: Rig) -> None:
    r.market.entitled = False
    _polls(r, 120)


def _page_lost(r: Rig) -> None:
    def lost() -> None:
        raise RuntimeError("PageLostError")

    r.gw.pager_check = lost
    r.submit(r.intent(qty=1))  # the entry gate asks the pager (and, after W2, every poll does)
    assert "PAGE_LOST" in r.gw.entries_off


def _pager_unavailable(r: Rig) -> None:
    r.gw.entries_off.add("PAGER_UNAVAILABLE")  # what fix/page-lost-latch (W3) sets with no pager at all


CASES: list[tuple[str, Callable[[Rig], None]]] = [
    ("JOURNAL_FAILURE", _journal),
    ("LEASE_NOT_HELD", _lease),
    ("BROKER_VIEW_STALE", _view),
    ("BROKER_CLOCK_STALE", _clock),
    ("CALENDAR_NOT_COVERED", _calendar),
    ("TRADE_STREAM_DOWN", _stream),
    ("UNPROTECTED_LATCH", _latch),
    ("UNPROTECTED_LATCH", _latch_unreadable),
    ("POSITION_UNPROTECTED", _position),
    ("ENTITLEMENT_LOST", _entitlement),
    ("PAGE_LOST", _page_lost),
    ("PAGER_UNAVAILABLE", _pager_unavailable),
]


@pytest.mark.parametrize(("word", "make"), CASES, ids=[f"{w}-{f.__name__.strip('_')}" for w, f in CASES])
def test_fit_condition_fails_with_its_word(tmp_path: Path, word: str, make: Callable[[Rig], None]) -> None:
    r, hc = _holding(tmp_path), _Ping()
    _tick(r, hc)
    make(r)
    _tick(r, hc)
    assert hc.fails == []
    _tick(r, hc)
    assert hc.fails == [word] and hc.oks == 1


# ---- the edges ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("age", "fit"), [(30, True), (31, False)])
def test_fit_broker_view_age_edge(tmp_path: Path, age: int, fit: bool) -> None:
    r, hc = _armed(tmp_path), _Ping()
    r.b.fail_reads = 10_000
    r.clock.sleep(age)
    r.gw.poll()
    _tick(r, hc, 2)
    assert hc.fails == ([] if fit else ["BROKER_VIEW_STALE"])


@pytest.mark.parametrize(("age", "fit"), [(90, True), (91, False)])
def test_fit_broker_clock_age_edge(tmp_path: Path, age: int, fit: bool) -> None:
    r, hc = _armed(tmp_path), _Ping()
    r.gw.poll()
    good = r.gw._clock_good_at
    assert good is not None
    r.gw._clock_good_at = r.clock().timestamp() - age  # the last good clock read, `age` seconds ago
    _tick(r, hc, 2)
    assert hc.fails == ([] if fit else ["BROKER_CLOCK_STALE"])


@pytest.mark.parametrize(("down", "fit"), [(299, True), (300, False)])
def test_fit_trade_stream_down_edge(tmp_path: Path, down: int, fit: bool) -> None:
    r, hc = _armed(tmp_path), _Ping()
    r.gw.stream_healthy = False
    r.gw.poll()
    since = r.gw._stream_down_since
    assert since is not None
    r.gw._stream_down_since = since - down
    _tick(r, hc, 2)
    assert hc.fails == ([] if fit else ["TRADE_STREAM_DOWN"])


# ---- the wiring -----------------------------------------------------------------------------------------------
def test_fit_fail_goes_out_as_fail_with_the_word_only(tmp_path: Path) -> None:
    """Through core's HealthChecks: POST <slug>/fail, body `host <id> <WORD>` (core adds the host)."""
    seen: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, req.content.decode()))
        return httpx.Response(200)

    hc = HealthChecks(SecretStr("k" * 22), "execution", transport=httpx.MockTransport(handler))
    r = _armed(tmp_path)
    r.b.fail_reads = 10_000
    _polls(r, 40)
    for _ in range(2):
        jobs.fit_ping(r.gw, hc)
    for t in threading.enumerate():
        if t.name == "hc-ping":
            t.join(2.0)
    assert len(seen) == 1
    path, body = seen[0]
    assert path.endswith(f"/{jobs.HC_SLUG}/fail") and body == "host execution BROKER_VIEW_STALE"


def test_fit_tick_still_publishes_when_the_fit_cannot_be_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, hc = _armed(tmp_path), _Ping()
    ticks: list[int] = []

    class Pub:
        def tick(self, stop: threading.Event) -> None:
            ticks.append(1)

    def boom(*_a: Any) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(jobs, "_send", boom)
    jobs.minute_tick(r.gw, hc, Pub(), threading.Event())  # type: ignore[arg-type]
    assert ticks == [1]


def test_fit_with_the_lock_busy_sends_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, hc = _armed(tmp_path), _Ping()
    monkeypatch.setattr(jobs, "FIT_LOCK_S", 0.01)
    held = threading.Event()
    done = threading.Event()

    def hold() -> None:
        with r.gw.lock:
            held.set()
            done.wait(2.0)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(1.0)
    _tick(r, hc, 3)
    done.set()
    t.join()
    assert hc.calls == []  # never a success while the fit is not known
