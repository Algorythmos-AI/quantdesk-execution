"""B1: the off-host ping `qd-execution` says whether the gateway is fit to manage positions (`jobs.fit_ping`).

Watching (armed, or holding) and unfit for 2 of the last 3 ticks sends `/fail` with one fixed word; fit sends success;
not watching (disarmed and flat) keeps the old rule (success while the journal is healthy). The ping only reports."""

from __future__ import annotations

import datetime as dt
import json
import threading
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.hc import HealthChecks
from quantdesk_core.safety import DisarmReason

from doubles.rig import Rig
from quantdesk_execution import jobs, runtime
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.types import AssetClass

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


def _no_page_lost() -> None:
    """A pager whose check finds nothing lost (the rig wires none: that is PAGER_UNAVAILABLE, as in runtime.build)."""


def _armed(tmp: Path, **kw: Any) -> Rig:
    r = Rig(tmp, **kw)
    r.gw.pager_check = _no_page_lost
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
    r.gw.disarm(DisarmReason.LATCH)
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
        _tick(r, hc, 2)  # fit for two ticks before the next bad one: never 2 of the last 3
    assert hc.fails == [] and hc.oks == 6


def _words(monkeypatch: pytest.MonkeyPatch, r: Rig, seq: list[str | None]) -> None:
    """The fit, tick by tick: each tick reads the next word of `seq` (None is fit), watching throughout."""
    it = iter(seq)
    monkeypatch.setattr(r.gw, "fitness", lambda: (True, next(it), False))


def test_a_flapping_gateway_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, hc = _armed(tmp_path), _Ping()
    _words(monkeypatch, r, ["BROKER_VIEW_STALE", None] * 4)
    _tick(r, hc, 8)
    # unfit, fit, unfit (2 of the last 3: failing), then /fail on every tick, the last word on the fit ones
    assert hc.calls[0] == (jobs.HC_SLUG, "", "") and hc.oks == 1
    assert hc.fails == ["BROKER_VIEW_STALE"] * 6


def test_failing_clears_only_after_two_fit_ticks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, hc = _armed(tmp_path), _Ping()
    _words(monkeypatch, r, ["TRADE_STREAM_DOWN", "BROKER_VIEW_STALE", None, "BROKER_VIEW_STALE", None, None, None])
    _tick(r, hc, 7)
    assert [sig + ":" + b for _, sig, b in hc.calls] == [
        "fail:BROKER_VIEW_STALE",  # tick 2: failing, with the word of this tick
        "fail:BROKER_VIEW_STALE",  # tick 3: one fit tick is not enough
        "fail:BROKER_VIEW_STALE",
        "fail:BROKER_VIEW_STALE",  # tick 5: one fit tick again
        ":",  # tick 6: the second fit tick in a row resolves
        ":",
    ]


def test_not_watching_starts_the_count_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, hc = _armed(tmp_path), _Ping()
    seq = iter([(True, "BROKER_VIEW_STALE", False), (False, None, False), (True, "BROKER_VIEW_STALE", False)])
    monkeypatch.setattr(r.gw, "fitness", lambda: next(seq))
    _tick(r, hc, 3)
    assert hc.fails == [] and hc.oks == 1  # the disarmed, flat tick in between forgot the first bad one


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
    _tick(r, hc, 2)
    assert hc.calls[-1] == (jobs.HC_SLUG, "", "")  # the second fit tick's success resolves the check
    r.b.fail_reads = 10_000
    _polls(r, 40)
    _tick(r, hc)
    assert hc.fails == ["BROKER_VIEW_STALE"] * 3  # the count started again at the success: one bad tick is quiet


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
    r.gw.disarm(DisarmReason.LATCH)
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


def test_after_the_close_armed_or_holding_needs_only_the_journal_lease_and_view(tmp_path: Path) -> None:
    r, hc = _holding(tmp_path), _Ping()
    _after_close_unprotected(r)
    assert not r.gw.armed() and "held_past_close" in r.gw.latches.active(r.gw.ny_date())  # held past the close
    r.gw.stream_healthy = False
    r.gw._stream_down_since = r.clock().timestamp() - 3600  # down an hour
    r.gw._clock_good_at = r.clock().timestamp() - 3600  # and the broker clock not read for an hour
    r.gw.entries_off.add("ENTITLEMENT_LOST")
    _tick(r, hc, 3)
    assert hc.fails == [] and hc.oks == 3  # a weekend arming would not page either
    r.b.fail_reads = 10_000
    _polls(r, 40)
    _tick(r, hc, 2)
    assert hc.fails == ["BROKER_VIEW_STALE"]


def test_after_the_close_an_armed_gateway_needs_only_the_journal_lease_and_view(tmp_path: Path) -> None:
    """The armed half of the test above. Armed and holding lasts after a close only until a poll reads the account
    (`held_past_close` then disarms), so this one holds nothing."""
    r, hc = _armed(tmp_path), _Ping()
    r.clock.t = dt.datetime(2026, 12, 1, 16, 5, tzinfo=ET)
    r.gw.poll()
    assert r.gw.armed() and not r.gw._holding() and r.gw._off_hours()
    r.gw.stream_healthy = False
    r.gw._stream_down_since = r.clock().timestamp() - 3600  # down an hour
    r.gw._clock_good_at = r.clock().timestamp() - 3600  # and the broker clock not read for an hour
    r.gw.entries_off.add("ENTITLEMENT_LOST")
    _tick(r, hc, 3)
    assert r.gw.armed() and hc.fails == [] and hc.oks == 3  # a weekend arming would not page either
    r.b.fail_reads = 10_000
    _polls(r, 40)
    _tick(r, hc, 2)
    assert r.gw.armed() and hc.fails == ["BROKER_VIEW_STALE"]


def test_a_disarmed_holder_whose_calendar_is_lost_in_session_gets_the_full_rule(tmp_path: Path) -> None:
    """Off hours must be proven: with no calendar the session cannot be told, so the full rule applies."""
    r, hc = _holding(tmp_path), _Ping()
    r.gw.disarm(DisarmReason.LATCH)
    r.market.cal = None
    r.gw.calendar = None
    r.gw.poll()
    _tick(r, hc, 2)
    assert hc.fails == ["CALENDAR_NOT_COVERED"]


def test_a_disarmed_holder_before_the_open_needs_the_journal_lease_and_view_only(tmp_path: Path) -> None:
    r, hc = _holding(tmp_path), _Ping()
    r.gw.disarm(DisarmReason.LATCH)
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
    """The stop rests for one lot fewer than held, and its resize is refused at every poll (the cancel is not taken):
    working, so not the latch's, but not protected_at_broker, poll after poll."""
    t = next(iter(r.oms.active()))
    r.oms.s.cancel = lambda *_a, **_k: False  # type: ignore[method-assign]
    r.b.rec(t.stop_broker_id).qty = t.held - 1
    _polls(r, 30)
    assert r.b.rec(t.stop_broker_id).status == "new" and r.b.rec(t.stop_broker_id).qty == t.held - 1


def _entitlement(r: Rig) -> None:
    r.market.entitled = False
    _polls(r, 120)


def _page_lost(r: Rig) -> None:
    """Injects: the pager check raising, as core's PageLostError does, seen by the entry gate. On integration that is
    the only place PAGE_LOST is set; with fix/page-lost-latch (#39) it is held and set at every poll."""

    def lost() -> None:
        raise RuntimeError("PageLostError")

    r.gw.pager_check = lost
    r.submit(r.intent(qty=1))  # the entry gate asks the pager (and, after W2, every poll does)
    assert "PAGE_LOST" in r.gw.entries_off


def _pager_unavailable(r: Rig) -> None:
    """Injects: PAGER_UNAVAILABLE in entries_off, what fix/page-lost-latch (#39, W3) sets with no pager at all."""
    r.gw.entries_off.add("PAGER_UNAVAILABLE")


def _no_pager(r: Rig) -> None:
    """Injects: no pager check at all, as runtime.build wires a gateway whose pager could not be built."""
    r.gw.pager_check = None


def _unknown_position(r: Rig) -> None:
    """A broker position no trade of ours accounts for, seen at two polls: UNKNOWN_POSITION, confirmed."""
    r.b.pos["XYZ"] = [5, Decimal(10), AssetClass.STOCK]
    r.gw.poll()
    r.gw.poll()
    assert "UNKNOWN_POSITION" in r.gw.reconcile_codes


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
    ("PAGER_UNAVAILABLE", _no_pager),
    ("RECONCILE_MISMATCH", _unknown_position),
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


def test_fit_tick_still_publishes_and_logs_a_fault_once_per_class(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, hc = _armed(tmp_path), _Ping()
    ticks: list[int] = []
    logs: list[tuple[str, dict[str, Any]]] = []

    class Pub:
        def tick(self, stop: threading.Event) -> None:
            ticks.append(1)

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(jobs, "_send", boom)
    for _ in range(3):
        jobs.minute_tick(r.gw, hc, Pub(), threading.Event(), lambda e, **f: logs.append((e, f)))  # type: ignore[arg-type]
    assert ticks == [1, 1, 1]
    assert logs == [("fit_ping_failed", {"error": "RuntimeError"})]  # the class only, once


def test_fit_lock_wait_is_five_seconds() -> None:
    assert jobs.FIT_LOCK_S == 5.0
    assert (jobs.FIT_FAIL_TICKS, jobs.FIT_WINDOW, jobs.FIT_CLEAR_TICKS) == (2, 3, 2)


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


# ---- review follow-ups ------------------------------------------------------------------------------------------
def test_no_pager_at_all_fails_with_pager_unavailable(tmp_path: Path) -> None:
    """A gateway whose pager check is gone is unfit even before anything has put PAGER_UNAVAILABLE in entries_off."""
    r, hc = _armed(tmp_path), _Ping()
    r.gw.pager_check = None
    assert "PAGER_UNAVAILABLE" not in r.gw.entries_off  # only the fit's own pager_check guard can see it
    _tick(r, hc, 2)
    assert hc.fails == ["PAGER_UNAVAILABLE"]


def test_a_gateway_built_without_a_pager_fails_with_pager_unavailable(tmp_path: Path) -> None:
    """Wired as runtime.build wires a gateway whose pager could not be built (#39 then sets PAGER_UNAVAILABLE)."""
    r, hc = Rig(tmp_path), _Ping()
    r.arm()
    r.no_pager = True
    r.restart()  # the gateway is built with no pager check at all
    r.beat()
    r.gw.poll()
    r.gw.poll()  # the restore waits for the first reconcile since the start
    r.gw.stream_healthy = True
    assert r.gw.pager_check is None and "PAGER_UNAVAILABLE" in r.gw.entries_off
    _tick(r, hc, 2)
    assert hc.fails == ["PAGER_UNAVAILABLE"]


def test_a_broker_position_the_oms_does_not_know_is_watched(tmp_path: Path) -> None:
    r, hc = _armed(tmp_path), _Ping()
    _unknown_position(r)
    assert not r.gw.armed() and not r.oms.active()  # disarmed (UNKNOWN_POSITION) and no trade of ours
    r.b.fail_reads = 10_000  # then the broker view dies
    _polls(r, 40)
    _tick(r, hc, 2)
    assert hc.fails == ["BROKER_VIEW_STALE"] and hc.oks == 0


def test_a_delivered_position_is_watched(tmp_path: Path) -> None:
    """An assignment delivered over a weekend: no trade, no arming, a broker position."""
    r, hc = Rig(tmp_path, now=SAT), _Ping()
    (r.data / "deliveries.json").write_text(
        json.dumps({"dlv-20261204-0001": {"symbol": "ABC", "qty": 100, "date": "2026-12-04", "closed": False}})
    )
    r.b.pos["ABC"] = [100, Decimal(20), AssetClass.STOCK]
    r.gw.poll()
    assert not r.gw.armed() and not r.oms.active() and r.gw.watching()
    _tick(r, hc)
    assert hc.oks == 1
    r.b.fail_reads = 10_000
    _polls(r, 40)
    _tick(r, hc, 2)
    assert hc.fails == ["BROKER_VIEW_STALE"]


def test_a_flat_disarmed_gateway_never_fails_even_if_the_calendar_code_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r, hc = Rig(tmp_path, now=SAT), _Ping()
    r.gw.poll()

    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("calendar")

    for name in ("_close_at", "_off_hours", "_session", "_calendar_ok", "_days_ok"):
        monkeypatch.setattr(r.gw, name, boom)
    assert r.gw.fitness() == (False, None, False)  # decided before any of them is asked
    _tick(r, hc, 3)
    assert hc.fails == [] and hc.oks == 3
    monkeypatch.setattr(r.gw, "fitness", boom)  # even the whole fit raising: not watching, the old rule
    _tick(r, hc, 3)
    assert hc.fails == [] and hc.oks == 6


def test_the_reason_words_come_in_their_fixed_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every condition at once, then taken away one by one from the top: each time the next word is named."""
    r = _holding(tmp_path)
    gw = r.gw
    monkeypatch.setattr(gw, "_off_hours", lambda: False)
    r.journal.healthy = False
    monkeypatch.setattr(gw.lease, "held", lambda: False)
    monkeypatch.setattr(gw, "_snapshot_usable", lambda: False)
    gw.reconcile_codes = ["UNKNOWN_POSITION"]
    monkeypatch.setattr(gw, "_clock_fresh", lambda: False)
    monkeypatch.setattr(gw, "_calendar_ok", lambda: False)
    monkeypatch.setattr(gw, "_stream_fit", lambda: False)
    monkeypatch.setattr(gw.latches, "active", lambda *_a: ["unprotected"])
    monkeypatch.setattr(gw, "_held_unprotected", lambda: True)
    gw.entries_off |= {"ENTITLEMENT_LOST", "PAGE_LOST"}
    gw.pager_check = None
    undo: list[Callable[[], object]] = [
        lambda: setattr(r.journal, "healthy", True),
        lambda: monkeypatch.setattr(gw.lease, "held", lambda: True),
        lambda: monkeypatch.setattr(gw, "_snapshot_usable", lambda: True),
        lambda: setattr(gw, "reconcile_codes", []),
        lambda: monkeypatch.setattr(gw, "_clock_fresh", lambda: True),
        lambda: monkeypatch.setattr(gw, "_calendar_ok", lambda: True),
        lambda: monkeypatch.setattr(gw, "_stream_fit", lambda: True),
        lambda: monkeypatch.setattr(gw.latches, "active", lambda *_a: []),
        lambda: monkeypatch.setattr(gw, "_held_unprotected", lambda: False),
        lambda: gw.entries_off.discard("ENTITLEMENT_LOST"),
        lambda: gw.entries_off.discard("PAGE_LOST"),
        lambda: setattr(gw, "pager_check", _no_page_lost),
    ]
    seen: list[str | None] = []
    for u in undo:
        seen.append(gw.fitness()[1])
        u()
    seen.append(gw.fitness()[1])
    assert seen == [
        "JOURNAL_FAILURE",
        "LEASE_NOT_HELD",
        "BROKER_VIEW_STALE",
        "RECONCILE_MISMATCH",
        "BROKER_CLOCK_STALE",
        "CALENDAR_NOT_COVERED",
        "TRADE_STREAM_DOWN",
        "UNPROTECTED_LATCH",
        "POSITION_UNPROTECTED",
        "ENTITLEMENT_LOST",
        "PAGE_LOST",
        "PAGER_UNAVAILABLE",
        None,
    ]


def test_off_hours_edges(tmp_path: Path) -> None:
    """The close itself is off hours (and a position held then is held after the close); the open itself is not."""
    r = _holding(tmp_path)
    r.gw.disarm(DisarmReason.LATCH)
    at = {
        dt.datetime(2026, 12, 1, 15, 59, 59, tzinfo=ET): (False, False),
        dt.datetime(2026, 12, 1, 16, 0, tzinfo=ET): (True, True),
        dt.datetime(2026, 12, 2, 9, 29, 59, tzinfo=ET): (True, False),
        dt.datetime(2026, 12, 2, 9, 30, tzinfo=ET): (False, False),
    }
    for when, (off, after) in at.items():
        r.clock.t = when
        assert (r.gw._off_hours(), r.gw.fitness()[2]) == (off, after), when


def test_a_stream_down_since_a_time_ahead_of_the_clock_is_not_fit(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    r.gw.stream_healthy = False
    r.gw._stream_down_since = r.clock().timestamp() + 10  # reads as negative: an age that cannot be told
    assert not r.gw._stream_fit()
    r.gw._stream_down_since = r.clock().timestamp()
    assert r.gw._stream_fit()


def _undersized(r: Rig) -> Any:
    """In session, the stop rests one lot short and its resize is refused: POSITION_UNPROTECTED unless exempt."""
    t = next(iter(r.oms.active()))
    r.oms.s.cancel = lambda *_a, **_k: False  # type: ignore[method-assign]
    r.b.rec(t.stop_broker_id).qty = t.held - 1
    _polls(r, 20)
    assert r.gw._held_unprotected()
    return t


def _exempt_state(r: Rig, t: Any, on: bool) -> None:
    t.state = "exiting" if on else "open"  # still active (oms.active), not open


def _exempt_rate(r: Rig, t: Any, on: bool) -> None:
    (r.oms.stop_rate_limited.add if on else r.oms.stop_rate_limited.discard)(t.trade_id)


def _exempt_closing(r: Rig, t: Any, on: bool) -> None:
    (r.oms._closing.add if on else r.oms._closing.discard)(t.trade_id)


def _exempt_sell(r: Rig, t: Any, on: bool) -> None:
    r.oms._working_sell = (lambda _t: object()) if on else (lambda _t: None)  # type: ignore[method-assign,assignment]


def _exempt_hold(r: Rig, t: Any, on: bool) -> None:
    t.exit_hold_until = (r.clock() + dt.timedelta(seconds=30)).isoformat() if on else ""


@pytest.mark.parametrize(
    "exempt",
    [_exempt_state, _exempt_rate, _exempt_closing, _exempt_sell, _exempt_hold],
    ids=["state", "rate_limited", "closing", "working_sell", "hold_active"],
)
def test_a_latch_exemption_holds_only_while_its_condition_does(
    tmp_path: Path, exempt: Callable[[Rig, Any, bool], None]
) -> None:
    r = _holding(tmp_path)
    t = _undersized(r)
    exempt(r, t, True)
    assert not r.gw._held_unprotected() and r.gw.fitness()[1] is None
    exempt(r, t, False)
    assert r.gw._held_unprotected() and r.gw.fitness()[1] == "POSITION_UNPROTECTED"


def test_a_stop_held_back_for_an_exit_is_exempt_only_until_its_time(tmp_path: Path) -> None:
    """The one exemption with a bound of its own: `exit_hold_until`."""
    r = _holding(tmp_path)
    t = _undersized(r)
    _exempt_hold(r, t, True)
    assert r.gw.fitness()[1] is None
    r.clock.sleep(31)
    r.gw.poll()
    assert r.gw.fitness()[1] == "POSITION_UNPROTECTED"
