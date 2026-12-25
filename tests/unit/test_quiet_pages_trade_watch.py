"""QP: the watch over what a held trade has at the broker (`risk/trade_watch.py`). NO_KNOWN_STOP: for a minute no stop
and no sell of it was known to be there. CLOSE_NOT_KNOWN: for five minutes nobody could say when the session ends. And
a latch of the ringing list that stood when this process started, paged again by it. Pages only."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution import runtime
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.manager import OmsConfig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.journal import JournalError
from quantdesk_execution.quiet import QuietHours, QuietPages, listed
from quantdesk_execution.risk import latches as latch_files
from quantdesk_execution.risk.trade_watch import TradeWatch
from quantdesk_execution.types import OrderRequest
from unit.test_quiet_pages_core import Desk, _until
from unit.test_quiet_pages_flatten import after, armed, option, stock

CODE = "NO_KNOWN_STOP"
CLOSE = "CLOSE_NOT_KNOWN"
READS = ("account", "positions", "open_orders", "get", "get_by_client_id", "orders_since", "clock", "cancel")
HALF_AN_HOUR = 1800.0


def no_route(*_a: object, **_k: object) -> Any:
    raise TransportError("no route")


def away(r: Rig) -> None:
    """The broker answers nothing from now on."""
    vars(r.b).update(dict.fromkeys(READS, no_route), fail_next_place="never_arrived")


def full_disk(r: Rig, mp: pytest.MonkeyPatch) -> None:
    def full(*_a: object, **_k: object) -> Any:
        raise OSError(28, "No space left on device")

    def no_journal(*_a: object, **_k: object) -> Any:
        r.journal.healthy = False
        raise JournalError("no space")

    vars(r.oms.store).update(save=full)
    vars(r.journal).update(append=no_journal)
    mp.setattr(latch_files, "durable_write", full)
    mp.setattr("quantdesk_execution.gateway.durable_write", full)


def serve(r: Rig, s: float, each: Callable[[], None] = lambda: None, step: float = 2) -> list[float]:
    """Polls every `step` seconds for `s` seconds, as the service's loop runs them (a poll that raises is logged, and
    the loop goes on). When NO_KNOWN_STOP was paged, in seconds from the start."""
    start, end, at = r.clock(), after(r, s), []
    while r.clock() < end:
        r.clock.t = min(r.clock.t + dt.timedelta(seconds=step), end)
        r.beat()
        each()
        n = r.pages.count(CODE)
        try:
            r.gw.poll()
        except Exception as e:
            r.logs.append(("poll_failed", {"error": e.__class__.__name__}))
        at += [(r.clock() - start).total_seconds()] * (r.pages.count(CODE) - n)
    return at


def entry(r: Rig, stop: str = "1.5") -> Trade:
    """An option bought and filled, its stop not sent yet: an option has no stop order beside its entry."""
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=float(stop), max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    return t


def when_a_sell_is_sent(r: Rig, do: Callable[[], None]) -> None:
    def hook(req: Any) -> None:
        if req.side == "sell":
            do()

    r.b.on_place.append(hook)


# ---- bare, and nothing else that rings -------------------------------------------------------------------------------
def _their_rate_limit(r: Rig, _mp: pytest.MonkeyPatch) -> Trade:
    t = entry(r)
    r.b.rate_limit_places = 10**9
    return t


def _our_rate_limit(r: Rig, _mp: pytest.MonkeyPatch) -> Trade:
    t = entry(r)
    r.b.local_budget_refusals = 10**9
    return t


def _stop_send_lost(r: Rig, _mp: pytest.MonkeyPatch) -> Trade:
    t = entry(r)
    when_a_sell_is_sent(r, lambda: away(r))
    return t


def _stop_send_not_answered(r: Rig, _mp: pytest.MonkeyPatch) -> Trade:
    t = entry(r)

    def lost() -> None:
        away(r)
        r.b.fail_next_place = "lost_response"

    when_a_sell_is_sent(r, lost)
    return t


def _exit_in_doubt(r: Rig, _mp: pytest.MonkeyPatch) -> Trade:
    t = option(r)
    r.beat()
    r.gw.poll()
    assert r.b.resting_stops(OCC)
    when_a_sell_is_sent(r, lambda: away(r))
    ask = r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="STOP")
    assert r.submit(ask).status == "accepted"
    return t


def _stop_cancel_in_doubt(r: Rig, _mp: pytest.MonkeyPatch) -> Trade:
    """The cancel was asked and not answered: the order still read as resting before it."""
    t = option(r)
    r.beat()
    r.gw.poll()
    away(r)
    assert not r.oms.s.cancel(t.stop_broker_id)
    return t


def _disk_full(r: Rig, mp: pytest.MonkeyPatch) -> Trade:
    t = stock(r)
    r.beat()
    r.gw.poll()
    full_disk(r, mp)
    for o in r.b.resting_stops("ABC"):
        o.status = "canceled"
    return t


def _restart_no_read(r: Rig, _mp: pytest.MonkeyPatch) -> Trade:
    t = stock(r)
    r.beat()
    r.gw.poll()
    away(r)
    r.restart()
    return r.oms.trades[t.trade_id]


BARE = [
    _their_rate_limit,
    _our_rate_limit,
    _stop_send_lost,
    _stop_send_not_answered,
    _exit_in_doubt,
    _stop_cancel_in_doubt,
    _disk_full,
    _restart_no_read,
]


@pytest.mark.parametrize("bare", BARE, ids=[f.__name__[1:] for f in BARE])
def test_qp_a_trade_with_no_known_stop_rings_after_a_minute_and_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bare: Callable[[Rig, pytest.MonkeyPatch], Trade]
) -> None:
    r = armed(tmp_path)
    t = bare(r, monkeypatch)
    at = serve(r, HALF_AN_HOUR)
    assert len(at) == 1 and 60 <= at[0] < 80, at  # a poll of a broker in trouble takes seconds itself
    assert t.held > 0 and r.pages.count(f"{CODE}_T{t.page_no}") == 1


def test_qp_it_rings_in_the_quiet_hours(tmp_path: Path) -> None:
    q = QuietPages(QuietHours.parse("22:00-07:00 Europe/Berlin"), lambda: dt.datetime(2026, 12, 1, 23, tzinfo=dt.UTC))
    q.on = True
    r = armed(tmp_path)
    q.may_hold = r.gw.may_hold
    entry(r)
    r.b.local_budget_refusals = 10**9
    serve(r, 90)
    code = next(c for c in r.pages if c.startswith(CODE))
    assert listed(code) and q.danger(code) and q.suffix(code) == "" and runtime.page_priority(code) == 5


# ---- how it counts ---------------------------------------------------------------------------------------------------
def _seen_bare(r: Rig) -> Trade:
    """One poll that finds the trade bare."""
    t = entry(r)
    r.b.local_budget_refusals = 10**9
    r.beat()
    r.gw.poll()
    assert CODE not in r.pages
    return t


def test_qp_sixty_seconds_on_the_monotonic_clock_and_not_before(tmp_path: Path) -> None:
    r = armed(tmp_path)
    mono = [1000.0]
    r.gw.monotonic = lambda: mono[0]
    _seen_bare(r)
    r.clock.t += dt.timedelta(hours=1)  # the wall clock is set forward: nothing has passed
    r.gw.trade_watch.check()
    mono[0] = 1059.999
    r.gw.trade_watch.check()
    assert CODE not in r.pages
    r.clock.t -= dt.timedelta(hours=3)  # and back
    mono[0] = 1060.0
    r.gw.trade_watch.check()
    assert r.pages.count(CODE) == 1


def test_qp_a_clock_that_cannot_be_is_not_too_soon(tmp_path: Path) -> None:
    r = armed(tmp_path)
    mono = [1000.0]
    r.gw.monotonic = lambda: mono[0]
    _seen_bare(r)
    mono[0] = 10.0
    r.gw.trade_watch.check()
    assert r.pages.count(CODE) == 1


def test_qp_it_must_be_a_minute_in_a_row(tmp_path: Path) -> None:
    """A sell seen working in between starts the minute again, though it is over within its poll."""
    r = armed(tmp_path)
    t = _seen_bare(r)
    assert serve(r, 50) == []
    r.b.local_budget_refusals = 0
    ask = r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="STOP")
    r.oms.cfg = OmsConfig(sell_timeout_s=10.0, poll_s=0.5)
    r.submit(ask)
    r.beat()
    r.gw.poll()
    assert t.held == 1
    r.b.local_budget_refusals = 10**9
    for o in r.b.working(OCC):
        o.status = "canceled"
    assert serve(r, 55) == []
    assert len(serve(r, 20)) == 1


def test_qp_once_until_a_stop_was_known_again(tmp_path: Path) -> None:
    r = armed(tmp_path)
    ended: list[str] = []
    r.gw.resolve = ended.append
    t = _seen_bare(r)
    assert len(serve(r, 600)) == 1
    name = f"{CODE}_T{t.page_no}"
    assert name not in ended
    r.b.local_budget_refusals = 0
    serve(r, 20)
    assert r.b.resting_stops(OCC) and ended.count(name) == 1  # told: core takes the next one at once
    r.b.local_budget_refusals = 10**9
    for o in r.b.resting_stops(OCC):
        o.status = "canceled"
    at = serve(r, 600)
    assert len(at) == 1 and 60 <= at[0] < 80 and ended.count(name) == 1


def test_qp_a_sell_alone_does_not_make_it_ring_again(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = _seen_bare(r)
    assert len(serve(r, 120)) == 1
    cid = r.oms._cid(t, "exit")
    req = OrderRequest(cid, OCC, "sell", 1, "limit", "day", t.asset_class, limit_price=Decimal(3))
    r.b.local_budget_refusals = 0
    r.oms.s.send("exit", t.trade_id, t.engine, req, entry=False)
    r.b.local_budget_refusals = 10**9
    t.exit_cids.append(cid)
    t.exit_sent_at = r.clock().isoformat()
    before = r.gw.trade_watch._bare[t.trade_id]
    r.beat()
    r.gw.poll()
    assert r.gw.trade_watch._bare[t.trade_id] > before  # seen working, so the minute began again
    assert serve(r, 600) == [] and t.held == 1 and not r.b.working(OCC)


def test_qp_a_trade_that_is_flat_ends_the_page(tmp_path: Path) -> None:
    r = armed(tmp_path)
    ended: list[str] = []
    r.gw.resolve = ended.append
    t = _seen_bare(r)
    assert len(serve(r, 120)) == 1
    t.sells["by hand"] = ["1", "2.00"]
    serve(r, 10)
    assert t.held == 0 and ended.count(f"{CODE}_T{t.page_no}") == 1 and serve(r, 300) == []


def test_qp_a_poll_that_raises_every_time_does_not_hide_it(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = option(r)
    r.beat()
    r.gw.poll()

    def broken() -> None:
        raise RuntimeError("no")

    vars(r.gw).update(_view=broken)
    r.oms.s.stream(_ended(r, t))
    at = serve(r, 300)
    assert [e for e, _ in r.logs].count("poll_failed") > 100
    assert len(at) == 1 and 60 <= at[0] < 80


def _ended(r: Rig, t: Trade) -> Any:
    """The broker's word that the trade's stop is over."""
    rec = r.b.orders[t.stop_broker_id]
    rec.status = "canceled"
    return r.b.view(rec)


def test_qp_neither_a_latch_nor_a_note_nor_a_file_keeps_it_silent(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = _seen_bare(r)
    r.oms.note(t, "PROTECTED", t.held)
    r.oms.note(t, CODE)
    r.gw.latches.trip("unprotected", r.gw.ny_date().isoformat(), "UNPROTECTED", r.clock())
    r.gw._paged.add("LATCH_UNPROTECTED")
    assert len(serve(r, 120)) == 1


def test_qp_a_trade_number_that_cannot_be_saved_does_not_hold_it_back(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = _seen_bare(r)

    def odd(_t: Trade) -> None:
        raise ValueError("odd")

    t.page_no = 0
    vars(r.oms.store).update(save=odd)
    r.clock.sleep(61)
    r.gw.trade_watch.check()
    assert t.page_no and r.pages.count(f"{CODE}_T{t.page_no}") == 1


def test_qp_each_bare_trade_has_its_own_page_and_a_fault_in_one_does_not_stop_the_other(tmp_path: Path) -> None:
    r = armed(tmp_path)
    a, b = stock(r), stock(r, "XYZ")
    r.beat()
    r.gw.poll()
    r.b.local_budget_refusals = 10**9
    for o in [*r.b.resting_stops("ABC"), *r.b.resting_stops("XYZ")]:
        o.status = "canceled"
    serve(r, 10)
    a.sells = None  # type: ignore[assignment]  # nothing about it can be worked out: that is not known, and counts
    r.clock.sleep(61)
    r.gw.trade_watch.check()
    assert [r.pages.count(f"{CODE}_T{t.page_no}") for t in (a, b)] == [1, 1]


# ---- what must not ring ----------------------------------------------------------------------------------------------
def test_qp_the_broker_lost_while_the_stop_rests_is_silent(tmp_path: Path) -> None:
    for make in (stock, option):
        (tmp_path / make.__name__).mkdir()
        r = armed(tmp_path / make.__name__)
        t = make(r)
        r.beat()
        r.gw.poll()
        away(r)
        assert serve(r, HALF_AN_HOUR) == [] and t.held > 0
        assert "BROKER_VIEW_STALE" in r.pages


def test_qp_a_restart_that_reads_the_stop_is_silent(tmp_path: Path) -> None:
    for make in (stock, option):
        (tmp_path / make.__name__).mkdir()
        r = armed(tmp_path / make.__name__)
        t = make(r)
        r.restart()
        assert serve(r, 600) == [] and r.oms.trades[t.trade_id].held > 0


def test_qp_a_stop_that_filled_as_the_stream_told_is_silent_though_no_read_comes_back(tmp_path: Path) -> None:
    for make in (stock, option):
        (tmp_path / make.__name__).mkdir()
        r = armed(tmp_path / make.__name__)
        t = make(r)
        r.beat()
        r.gw.poll()
        r.b.fill(t.stop_broker_id, "1.50")
        r.gw.on_trade_update(TradeUpdate("fill", r.b.view(r.b.rec(t.stop_broker_id)), None, t.held, 0, "x1", ""))
        away(r)
        r.clock.sleep(40)  # no view that can be used: the trade's own book does not have the sale
        assert serve(r, 600) == []


def test_qp_a_fill_that_only_the_stream_told_counts_as_held(tmp_path: Path) -> None:
    r = armed(tmp_path)
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    away(r)
    serve(r, 40)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.on_trade_update(TradeUpdate("fill", r.b.view(r.b.rec(t.entry_cid)), None, 1, 1, "x1", ""))
    at = serve(r, 300)
    assert t.held == 0 and len(at) == 1 and 60 <= at[0] < 80  # not booked, and bought all the same


def test_qp_a_normal_exit_is_silent(tmp_path: Path) -> None:
    """The service's own times. The sell waits its 10 s, is taken back, the stop goes back, and it is asked again."""
    r = Rig(tmp_path, cfg=OmsConfig())
    r.arm()
    t = option(r)

    def ask() -> None:
        r.quotes.set(OCC, "1.95", "2.05")
        doc = r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="STOP")
        r.submit(doc)

    assert serve(r, 600, ask) == [] and t.held == 1 and len(t.exit_cids) > 20
    r.fill_sells_when_sleeping(OCC)
    assert serve(r, 60, ask) == [] and t.state == "closed"


def test_qp_a_stop_raise_is_silent(tmp_path: Path) -> None:
    r = Rig(tmp_path, cfg=OmsConfig())
    r.arm()
    t = stock(r)
    level = [Decimal(19)]

    def ask() -> None:
        r.quotes.set("ABC", "21.99", "22.01")
        level[0] += Decimal("0.01")
        r.oms.move_stop(t, level[0], {p.symbol: p for p in r.b.positions()}, r.b.open_orders())

    assert serve(r, 300, ask) == []
    assert t.held == 10 and len(t.protect_cids) > 20


@pytest.mark.parametrize("make", [stock, option])
@pytest.mark.parametrize("cfg", [OmsConfig(), OmsConfig(sell_timeout_s=2.0, poll_s=0.5, h1_timer_s=10.0)])
def test_qp_a_flatten_between_its_price_steps_is_silent(
    tmp_path: Path, cfg: OmsConfig, make: Callable[[Rig], Trade]
) -> None:
    r = Rig(tmp_path, cfg=cfg)
    r.arm()
    t = make(r)
    r.kill(3)

    def quote() -> None:
        r.quotes.set("ABC", "19.99", "20.01")
        r.quotes.set(OCC, "1.95", "2.05")

    assert serve(r, 600, quote) == []
    assert t.held > 0 and t.flatten_attempts > len(cfg.flatten_collars_pct)


def test_qp_a_stop_that_is_too_small_is_left_to_its_own_page(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.b.slow_cancel = True
    for o in r.b.resting_stops("ABC"):
        o.qty = 5
    vars(r.oms.s).update(cancel=lambda *_a, **_k: False)  # the resize is not taken
    assert serve(r, 600) == []
    assert t.held == 10 and "STOP_UNDERSIZED" in r.pages


def test_qp_nothing_held_is_silent(tmp_path: Path) -> None:
    r = armed(tmp_path)
    _, t = r.entered(fill=False)
    assert serve(r, 600) == [] and t.held == 0


# ---- a page only -----------------------------------------------------------------------------------------------------
def _same_with_and_without(tmp_path: Path, mp: pytest.MonkeyPatch, code: str, play: Callable[[Rig], Trade]) -> None:
    got = []
    for name in ("with", "without"):
        (tmp_path / name).mkdir()
        r = armed(tmp_path / name)
        if name == "without":  # for the process after a restart too
            mp.setattr(TradeWatch, "look", lambda _self: None)
            mp.setattr(TradeWatch, "check", lambda _self: None)
        t = play(r)
        assert (code in r.pages) is (name == "with"), name
        orders = [(o.side, o.type, o.qty, o.limit, o.stop, o.status) for o in r.b.orders.values()]
        got.append(
            (orders, dict(r.b.calls), t.flatten_attempts, t.rerests, t.state, r.clock(), sorted(r.gw.entries_off))
        )
    assert got[0] == got[1]


@pytest.mark.parametrize("bare", [_their_rate_limit, _our_rate_limit, _exit_in_doubt, _restart_no_read])
def test_qp_the_orders_are_the_same_with_the_watch_and_without_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bare: Callable[[Rig, pytest.MonkeyPatch], Trade]
) -> None:
    def play(r: Rig) -> Trade:
        t = bare(r, monkeypatch)
        serve(r, 400)
        r.kill(3)
        serve(r, 200, lambda: r.quotes.set(OCC, "1.95", "2.05"))
        return t

    _same_with_and_without(tmp_path, monkeypatch, CODE, play)


def test_qp_a_fault_in_the_watch_never_stops_a_poll(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)

    def broken(*_a: object, **_k: object) -> Any:
        raise RuntimeError("no")

    vars(r.gw.trade_watch).update(_stops=broken, _close=broken, _latches=broken)
    r.kill(3)
    r.fill_sells_when_sleeping("ABC")
    r.beat()
    r.gw.poll()
    assert t.state == "closed" and [k for e, k in r.logs if e == "trade_watch_failed"]


# ---- on core's own pager ---------------------------------------------------------------------------------------------
def _reaches(count: Callable[[], int], n: int) -> bool:
    return _until(lambda: count() >= n)


def test_qp_core_two_bare_periods_in_the_same_half_hour_both_ring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        d.quiet.may_hold = r.gw.may_hold
        for o in (r.gw, r.oms, r.oms.s, r.gw.kill):
            vars(o).update(page=d.pages.page)
        r.gw.resolve, r.gw.rings_now = d.pages.resolve, d.pages.rings_now
        t = entry(r)

        def loud() -> int:
            return sum(CODE.lower() in s.text and "cleared" not in s.text and s.sound in (1, 2) for s in d.sent)

        def cleared() -> int:
            return sum("cleared" in s.text and CODE.lower() in s.text for s in d.sent)

        for n in (1, 2):
            for rec in r.b.resting_stops(OCC):
                rec.status = "canceled"
            r.b.local_budget_refusals = 10**9
            serve(r, 90)
            assert _reaches(loud, n) and loud() == n
            r.b.local_budget_refusals = 0
            serve(r, 20)
            assert r.b.resting_stops(OCC) and t.held == 1
            assert _reaches(cleared, n)
    finally:
        d.close()
