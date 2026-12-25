"""QP: the watch over what a held trade has at the broker (`risk/trade_watch.py`). NO_KNOWN_STOP: for a minute no stop
and no sell of it was known to be there. CLOSE_NOT_KNOWN: for five minutes nobody could say when the session ends. And
a latch of the ringing list that stood when this process started, paged again by it. Pages only."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.rig import OCC, Rig, calendar
from quantdesk_execution import runtime
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.oms.manager import OmsConfig
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.outbox.journal import JournalError
from quantdesk_execution.quiet import SILENT, QuietHours, QuietPages, listed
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
    before = r.oms.cfg.sell_timeout_s if bare is _exit_in_doubt else 0  # it waited for the sell, the stop gone
    at = [x + before for x in serve(r, HALF_AN_HOUR)]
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


# ---- lots, not trades ------------------------------------------------------------------------------------------------
def _split(r: Rig, stops: tuple[int, ...], sell: int = 0) -> Trade:
    """Ten held. The last read of the broker shows stops for these lots, and a sell of this many that never fills.
    From then on the broker answers nothing and the gateway sends nothing."""
    t = stock(r)
    r.beat()
    r.gw.poll()
    (o,) = r.b.resting_stops("ABC")
    o.qty = stops[0]
    base = OrderRequest("", "ABC", "sell", 1, "stop", "day", t.asset_class, stop_price=o.stop)
    todo = [("protect", replace(base, qty=n)) for n in stops[1:]]
    if sell:
        todo.append(("exit", replace(base, qty=sell, type="limit", stop_price=None, limit_price=Decimal(30))))
    for kind, req in todo:
        cid = r.oms._cid(t, kind)
        r.oms.s.send(kind, t.trade_id, t.engine, replace(req, client_order_id=cid), entry=False)
        (t.exit_cids if kind == "exit" else t.protect_cids).append(cid)
    _last_read(r)
    return t


def _last_read(r: Rig) -> None:
    r.oms.s.snapshot(r.b.open_orders())
    away(r)
    vars(r.gw).update(_snapshot_usable=lambda: False)


def test_qp_lots_with_neither_a_stop_nor_a_sell_ring_though_the_others_have_one(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = _split(r, (5,))
    at = serve(r, HALF_AN_HOUR)
    assert len(at) == 1 and 60 <= at[0] < 70 and t.held == 10  # and a stop for some of them is not "known again"


def test_qp_two_stops_that_hold_every_lot_between_them_are_silent(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = _split(r, (6, 4))
    assert serve(r, HALF_AN_HOUR) == [] and t.held == 10


def test_qp_a_sell_covers_its_lots_until_a_minute_after_its_time_limit(tmp_path: Path) -> None:
    for stops, sell in (((6,), 4), ((6,), 3)):
        (tmp_path / str(sell)).mkdir()
        r = armed(tmp_path / str(sell))
        _split(r, stops, sell)
        at = serve(r, HALF_AN_HOUR, step=1)
        # a minute from the last look (one a second) that counted the sell; a lot in neither counts at once
        first = 119 + r.oms.cfg.sell_timeout_s if sell == 4 else 60
        assert len(at) == 1 and first <= at[0] < first + 5, (sell, at)


def test_qp_a_sell_from_before_a_restart_has_the_age_it_has(tmp_path: Path) -> None:
    """One lot in an old sell and the others under their stop: the new process does not begin the sell's time again."""
    r = armed(tmp_path)
    t = _split(r, (6,), 4)
    r.clock.sleep(300)
    r.restart()
    for name in READS:
        vars(r.b).pop(name, None)
    _last_read(r)
    at = serve(r, 600)
    assert len(at) == 1 and 60 <= at[0] < 70 and r.oms.trades[t.trade_id].held == 10


def _bare_between_two_polls(r: Rig) -> None:
    """A stop seen resting by the poll that has just run; now it is cancelled, and no stop is taken again."""
    t = entry(r)
    r.beat()
    r.gw.poll()
    r.beat()
    r.gw.poll()
    r.b.rate_limit_places = 10**9
    assert t.stop_broker_id and r.oms.s.cancel(t.stop_broker_id) and not r.b.resting_stops(OCC)


def test_qp_the_minute_runs_from_the_last_look_that_knew_every_lot_covered(tmp_path: Path) -> None:
    """Not from the first look after it: an exit posted between two polls would ring a poll and its own wait late."""
    r = armed(tmp_path)
    _bare_between_two_polls(r)
    at = serve(r, 300, step=7)
    assert len(at) == 1 and 60 <= at[0] < 67, at


def test_qp_it_rings_as_soon_as_the_poll_has_read_the_broker(tmp_path: Path) -> None:
    """Not at the end of the poll, which may wait for the broker many times first."""
    r = armed(tmp_path)
    _bare_between_two_polls(r)
    real, there = r.gw._watch_conditions, []

    def later() -> None:
        there.append(CODE in r.pages)
        real()

    vars(r.gw).update(_watch_conditions=later)
    polls_before = [0]

    def each() -> None:
        polls_before[0] = len(there)

    while CODE not in r.pages and len(there) < 100:
        serve(r, 2, each)
    assert there[polls_before[0]] is True


def test_qp_after_a_restart_with_the_order_list_unread_each_lot_is_judged_by_its_own_order(tmp_path: Path) -> None:
    """The list is never read; the lookups by id go through, and show the stop resting and the old sell still there."""
    for sell in (0, 4):
        (tmp_path / str(sell)).mkdir()
        r = armed(tmp_path / str(sell))
        t = _split(r, (6,) if sell else (10,), sell)
        ids = [t.stop_broker_id] + [i for c in t.exit_cids if (i := r.oms.s.ob.legs[c].broker_id)]
        assert len(ids) == (2 if sell else 1)
        r.clock.sleep(300)
        r.restart()
        vars(r.b).pop("get")

        def look_up(r: Rig = r, ids: list[str] = ids) -> None:
            for i in ids:
                r.oms.s.read_id(i)

        vars(r.gw).update(_snapshot_usable=lambda: False)
        at = serve(r, 600, look_up)
        assert (not sell and at == []) or (sell and len(at) == 1 and 60 <= at[0] < 70), (sell, at)


def test_qp_a_lookup_later_than_the_list_of_orders_is_believed(tmp_path: Path) -> None:
    """The list does not have the stop, the positions after it are not read, and a lookup by id shows it resting."""
    r = armed(tmp_path)
    t = stock(r)
    r.beat()
    r.gw.poll()
    vars(r.b).update(positions=no_route, open_orders=list)
    vars(r.gw).update(_snapshot_usable=lambda: False)
    r.gw.trade_watch.orders([])
    at = serve(r, 40)

    real = r.gw._watch_conditions

    def later() -> None:
        r.oms.s.read_id(t.stop_broker_id)
        real()

    vars(r.gw).update(_watch_conditions=later)
    assert at + serve(r, 600) == [] and r.b.resting_stops("ABC")


def test_qp_a_sell_grows_old_though_the_wall_clock_goes_back(tmp_path: Path) -> None:
    r = armed(tmp_path)
    mono = [1000.0]
    r.gw.monotonic = lambda: mono[0]
    _split(r, (6,), 4)
    r.gw.trade_watch.check()
    r.clock.t -= dt.timedelta(hours=1)
    limit = 60 + r.oms.cfg.sell_timeout_s
    for mono[0], want in ((1000 + limit - 0.1, 0), (1000 + limit, 0), (1059.8 + limit, 0), (1059.9 + limit, 1)):
        r.gw.trade_watch.check()
        assert r.pages.count(CODE) == want, mono


# ---- the broker ends a stop, and goes dark ---------------------------------------------------------------------------
def _ends(r: Rig, t: Trade) -> None:
    r.b.rec(t.stop_broker_id).status = "canceled"


@pytest.mark.parametrize("how", ["a whole read", "the list of orders alone", "the stream"])
def test_qp_a_stop_seen_gone_before_the_broker_went_dark_is_not_known(tmp_path: Path, how: str) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.beat()
    r.gw.poll()
    r.b.local_budget_refusals = 10**9  # no stop goes back
    _ends(r, t)
    if how == "a whole read":
        r.oms.s.snapshot(r.b.open_orders())
    elif how == "the stream":
        r.oms.s.stream(r.b.view(r.b.rec(t.stop_broker_id)))
    else:  # and the positions after it are not read, so there is no view of the broker to use
        vars(r.b).update(positions=no_route)
        r.beat()
        r.gw.poll()
        assert t.stop_broker_id in r.oms.s._open
    away(r)
    at = serve(r, HALF_AN_HOUR)
    assert len(at) == 1 and 50 <= at[0] < 80 and t.held == 10


def test_qp_the_list_of_orders_goes_on_showing_what_the_positions_read_hides(tmp_path: Path) -> None:
    """Only the positions cannot be read, for a long time: a stop that is on the list rests, one that is not does not."""
    r = armed(tmp_path)
    t = stock(r)
    r.beat()
    r.gw.poll()
    vars(r.b).update(positions=no_route)
    assert serve(r, 600) == []
    r.b.local_budget_refusals = 10**9
    _ends(r, t)
    at = serve(r, 600)
    assert len(at) == 1 and 60 <= at[0] < 80


def test_qp_a_stop_the_broker_ended_in_the_dark_counts_until_the_first_good_read(tmp_path: Path) -> None:
    """A named limit: nothing can tell while the broker is away. The read that comes back does, within a minute."""
    r = armed(tmp_path)
    t = stock(r)
    r.beat()
    r.gw.poll()
    away(r)
    _ends(r, t)
    assert serve(r, 3600) == [] and not [c for c in r.pages if listed(c)]
    for name in READS:
        vars(r.b).pop(name, None)
    r.b.fail_next_place = None
    r.b.local_budget_refusals = 10**9
    at = serve(r, 300)
    assert len(at) == 1 and 60 <= at[0] < 80


def test_qp_a_dark_broker_rings_at_the_day_s_two_times_that_need_it(tmp_path: Path) -> None:
    """How long a broker that is away from the morning on stays silent with a stop last seen resting: until the
    do-not-exercise sweep has failed for its two minutes, and then again at the close the gateway cannot make."""
    r = armed(tmp_path, dt.datetime(2026, 12, 1, 10, 0, tzinfo=ET))
    stock(r)
    r.beat()
    r.gw.poll()
    away(r)
    rang: dict[str, dt.time] = {}
    while r.clock() < dt.datetime(2026, 12, 1, 16, 30, tzinfo=ET):
        serve(r, 20, step=20)
        for c in r.pages:
            if listed(c) and "_T" not in c:
                rang.setdefault(c, r.clock().astimezone(ET).time())
    assert list(rang) == ["DNE_SWEEP_FAILED", "FLATTEN_NOT_FLAT"]
    assert dt.time(14, 57) <= rang["DNE_SWEEP_FAILED"] < dt.time(14, 59)
    assert dt.time(15, 55) <= rang["FLATTEN_NOT_FLAT"] < dt.time(15, 57)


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
    real = r.gw.trade_watch.lots

    def lots(t: Trade) -> int:
        if t.symbol == "ABC":
            raise ValueError("nothing about it can be worked out")  # that is not known, and counts
        return real(t)

    vars(r.gw.trade_watch).update(lots=lots)  # from before the first look at either
    a, b = stock(r), stock(r, "XYZ")
    r.beat()
    r.gw.poll()
    r.b.local_budget_refusals = 10**9
    for o in [*r.b.resting_stops("ABC"), *r.b.resting_stops("XYZ")]:
        o.status = "canceled"
    serve(r, 80)
    assert next(iter(r.oms.active())) is a  # the fault comes first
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


def test_qp_a_stop_whose_cancel_does_not_land_is_known_by_each_read_that_shows_it_and_by_nothing_else(
    tmp_path: Path,
) -> None:
    """A read later than the ask that shows it resting: it rests. No read since the ask: the cancel may have landed."""
    r = armed(tmp_path)
    t = stock(r)
    r.b.slow_cancel = True

    def ask() -> None:
        r.oms.s.cancel(t.stop_broker_id)

    ask()
    assert serve(r, 600, ask) == [] and r.b.resting_stops("ABC")
    away(r)
    at = serve(r, 300)
    assert len(at) == 1 and 60 <= at[0] < 80


def test_qp_a_stop_that_the_broker_is_taking_off_is_no_stop(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.b.rec(t.stop_broker_id).status = "pending_cancel"
    at = serve(r, 300)
    assert len(at) == 1 and 60 <= at[0] < 80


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


def test_qp_an_entry_that_fills_in_parts_is_silent(tmp_path: Path) -> None:
    """Four of ten, and the rest while it is being taken back; and four of ten, the rest taken back."""
    for more in (True, False):
        (tmp_path / str(more)).mkdir()
        r = Rig(tmp_path / str(more), cfg=OmsConfig())
        r.arm()
        _, t = r.entered(fill=False)
        r.b.fill(t.entry_cid, "20.00", 4)
        r.b.slow_cancel = more
        at = serve(r, 6)
        r.b.slow_cancel = False
        if more:
            r.b.fill(t.entry_cid, "20.00")
        assert at + serve(r, 600) == [] and t.held == (10 if more else 4)
        assert sum(o.qty for o in r.b.resting_stops("ABC")) == t.held


def test_qp_a_part_exit_is_silent(tmp_path: Path) -> None:
    """Four of ten asked again and again: each sell works to its time limit and is taken back; then one fills."""
    r = Rig(tmp_path, cfg=OmsConfig())
    r.arm()
    t = stock(r)

    def ask() -> None:
        r.quotes.set("ABC", "19.99", "20.01")
        r.submit(r.intent("exit", engine=t.engine, qty=4, limit=21, stop=None, reason="STOP"))

    assert serve(r, 600, ask) == [] and t.held == 10 and len(t.exit_cids) > 20
    sell = next((o.id for o in r.b.working("ABC") if o.type == "limit"), None) or _part(r, t)
    r.b.fill(sell, "21.00")
    assert serve(r, 300) == [] and t.held == 6
    assert sum(o.qty for o in r.b.resting_stops("ABC")) == 6


def _part(r: Rig, t: Trade) -> str:
    """A sell of four that works."""
    r.submit(r.intent("exit", engine=t.engine, qty=4, limit=21, stop=None, reason="STOP"))
    return next(o.id for o in r.b.working("ABC") if o.type == "limit")


def test_qp_a_stop_that_stays_too_small_for_a_minute_rings(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.b.slow_cancel = True
    for o in r.b.resting_stops("ABC"):
        o.qty = 5
    vars(r.oms.s).update(cancel=lambda *_a, **_k: False)  # the resize is not taken
    at = serve(r, 600)
    assert len(at) == 1 and 60 <= at[0] < 80
    assert t.held == 10 and "STOP_UNDERSIZED" in r.pages


def test_qp_nothing_held_is_silent(tmp_path: Path) -> None:
    r = armed(tmp_path)
    _, t = r.entered(fill=False)
    r.b.slow_cancel = True  # so the entry stays on its way for longer than a minute
    assert serve(r, 100) == [] and t.held == 0 and t in r.oms.active()
    r.b.slow_cancel = False
    assert serve(r, 600) == [] and t.held == 0


# ---- CLOSE_NOT_KNOWN -------------------------------------------------------------------------------------------------
def _no_close(r: Rig) -> None:
    r.market.cal = None
    vars(r.b).update(clock=no_route)


def _held_with_no_close(tmp_path: Path, at: dt.datetime = dt.datetime(2026, 12, 1, 15, 40, tzinfo=ET)) -> Rig:
    r = armed(tmp_path, dt.datetime(2026, 12, 1, 15, 40, tzinfo=ET))
    stock(r)
    _no_close(r)
    r.clock.t = at
    r.restart()
    return r


def test_qp_a_close_nobody_knows_rings_after_five_minutes_and_once(tmp_path: Path) -> None:
    r = _held_with_no_close(tmp_path)
    serve(r, 290)
    assert r.gw._close_at() is None and CLOSE not in r.pages and "CALENDAR_MISSING_TRADE_OPEN" in r.pages
    serve(r, 20)
    assert r.pages.count(CLOSE) == 1
    serve(r, 3600)
    assert r.pages.count(CLOSE) == 1 and any(t.held for t in r.oms.active())
    assert listed(CLOSE) and runtime.page_priority(CLOSE) == 5


def test_qp_the_five_minutes_are_this_process_s_own_on_the_monotonic_clock(tmp_path: Path) -> None:
    r = _held_with_no_close(tmp_path)
    mono = [1000.0]
    r.gw.monotonic = lambda: mono[0]
    r.beat()
    r.gw.poll()
    r.clock.t += dt.timedelta(minutes=10)
    for at, want in ((1299.999, 0), (1300.0, 1)):
        mono[0] = at
        r.gw.trade_watch.check()
        assert r.pages.count(CLOSE) == want


@pytest.mark.parametrize("told", ["the calendar", "the broker's clock"])
def test_qp_a_close_that_becomes_known_ends_the_page_and_the_count(tmp_path: Path, told: str) -> None:
    for wait, paged in ((200, 0), (400, 1)):
        (tmp_path / str(wait)).mkdir()
        r = _held_with_no_close(tmp_path / str(wait), dt.datetime(2026, 12, 1, 12, 0, tzinfo=ET))
        ended: list[str] = []
        r.gw.resolve = ended.append
        serve(r, wait)
        assert r.pages.count(CLOSE) == paged
        if told == "the calendar":
            r.market.cal = calendar()
        else:
            del vars(r.b)["clock"]
        serve(r, 200)
        assert r.gw._close_at() is not None and r.pages.count(CLOSE) == paged == ended.count(CLOSE)
        serve(r, 400)
        assert r.pages.count(CLOSE) == paged


def test_qp_the_five_minutes_without_a_close_are_in_a_row(tmp_path: Path) -> None:
    r = _held_with_no_close(tmp_path, dt.datetime(2026, 12, 1, 12, 0, tzinfo=ET))
    for _ in range(3):
        serve(r, 200)
        assert r.gw._close_at() is None
        vars(r.gw).update(_close_at=lambda: dt.datetime(2026, 12, 1, 16, 0, tzinfo=ET))
        serve(r, 20)
        del vars(r.gw)["_close_at"]
    assert CLOSE not in r.pages


def test_qp_a_day_without_a_session_is_known(tmp_path: Path) -> None:
    """A stock held over the weekend, under its stop: the calendar says that there is no close today."""
    r = armed(tmp_path)
    t = stock(r)
    r.clock.t = dt.datetime(2026, 12, 5, 12, 0, tzinfo=ET)
    serve(r, 900)
    assert t.held == 10 and r.gw._close_at() is None and CLOSE not in r.pages and CODE not in r.pages
    _no_close(r)
    r.restart()
    serve(r, 400)
    assert r.pages.count(CLOSE) == 1  # with neither, nobody knows even that


def test_qp_a_close_nobody_knows_is_silent_with_nothing_held(tmp_path: Path) -> None:
    r = armed(tmp_path, dt.datetime(2026, 12, 1, 15, 40, tzinfo=ET))
    _no_close(r)
    r.restart()
    serve(r, 900)
    assert r.gw._close_at() is None and CLOSE not in r.pages


# ---- a latch that stood at the start ---------------------------------------------------------------------------------
def _trip(r: Rig, *kinds: str) -> None:
    for k in kinds:
        r.gw.latches.trip(k, r.gw.ny_date().isoformat(), k.upper(), r.clock())


def test_qp_a_ringing_latch_that_stands_at_a_start_is_paged_once_by_each_process(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    _trip(r, "unprotected", "stop_slippage", "day")
    for n in (1, 2):
        r.restart()
        r.beat()
        r.gw.poll()
        assert r.pages.count("LATCH_UNPROTECTED") == n
        serve(r, 300)
        r.gw._paged.clear()  # as a new New York day does
        serve(r, 300)
        assert r.pages.count("LATCH_UNPROTECTED") == n
    assert not {"LATCH_STOP_SLIPPAGE", "LATCH_DAY"} & set(r.pages)  # not on the ringing list


def test_qp_a_latch_of_another_branch_is_covered_by_the_lists_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kinds = ("unprotected", "exit_not_flat", "held_past_close", "engine_silent", "blind_exits")
    monkeypatch.setattr(latch_files, "STANDING", kinds)
    monkeypatch.setitem(SILENT, "LATCH_ENGINE_SILENT", "latch")  # and LATCH_BLIND_EXITS is on neither
    r = armed(tmp_path)
    stock(r)
    _trip(r, *kinds)
    r.restart()
    r.beat()
    r.gw.poll()
    told = {p for p in r.pages if p.startswith("LATCH_")}
    assert told == {"LATCH_UNPROTECTED", "LATCH_EXIT_NOT_FLAT", "LATCH_HELD_PAST_CLOSE", "LATCH_BLIND_EXITS"}
    assert all(listed(c) for c in told)


def test_qp_a_ringing_latch_that_cannot_be_read_stands(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    _trip(r, "unprotected")
    (r.data / "latches" / "unprotected").write_text("{", encoding="utf-8")
    r.restart()
    r.beat()
    r.gw.poll()
    assert r.pages.count("LATCH_UNPROTECTED") == 1


def test_qp_a_latch_at_a_start_waits_for_a_trade_that_is_held_and_ends_with_the_file(tmp_path: Path) -> None:
    for name, gone in (("stands", False), ("removed", True)):
        (tmp_path / name).mkdir()
        r = armed(tmp_path / name)
        _, t = r.entered(fill=False)
        _trip(r, "unprotected")
        r.restart()
        serve(r, 20)
        assert "LATCH_UNPROTECTED" not in r.pages, name
        if gone:
            (r.data / "latches" / "unprotected").unlink()
        r.b.fill(t.entry_cid, "20.00")  # the entry was on its way when the last process ended
        serve(r, 20)
        assert r.oms.trades[t.trade_id].held == 10 and r.pages.count("LATCH_UNPROTECTED") == (0 if gone else 1), name


def test_qp_a_latch_this_process_tripped_itself_is_paged_once(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    for o in r.b.resting_stops("ABC"):
        o.status = "canceled"
    r.b.positions = lambda: []  # type: ignore[method-assign]  # the read lags the fill: no stop goes back
    serve(r, 120)
    assert "unprotected" in r.gw.latches.active(r.gw.ny_date()) and r.pages.count("LATCH_UNPROTECTED") == 1


def test_qp_a_latch_tripped_and_paged_in_the_first_poll_is_not_paged_again(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    r.restart()
    real = r.gw._poll

    def first() -> None:
        real()
        _trip(r, "unprotected")
        r.gw._page_once("LATCH_UNPROTECTED")
        vars(r.gw).update(_poll=real)

    vars(r.gw).update(_poll=first)
    serve(r, 100)
    assert r.pages.count("LATCH_UNPROTECTED") == 1


# ---- a page only -----------------------------------------------------------------------------------------------------
def _same_with_and_without(tmp_path: Path, mp: pytest.MonkeyPatch, code: str, play: Callable[[Rig], Trade]) -> None:
    got = []
    for name in ("with", "without"):
        (tmp_path / name).mkdir()
        r = armed(tmp_path / name)
        if name == "without":  # for the process after a restart too
            mp.setattr(TradeWatch, "look", lambda _self, *, read: None)
            mp.setattr(TradeWatch, "check", lambda _self: None)
            mp.setattr(TradeWatch, "orders", lambda _self, _open_orders: None)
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


def test_qp_the_orders_are_the_same_with_the_other_two_pages_and_without_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def play(r: Rig) -> Trade:
        t = stock(r)
        _trip(r, "unprotected")
        _no_close(r)
        r.restart()
        serve(r, 400)
        assert ("LATCH_UNPROTECTED" in r.pages) is (CLOSE in r.pages)
        r.kill(3)
        serve(r, 200, lambda: r.quotes.set("ABC", "19.99", "20.01"))
        return r.oms.trades[t.trade_id]

    _same_with_and_without(tmp_path, monkeypatch, CLOSE, play)


# ---- on core's own pager ---------------------------------------------------------------------------------------------
def _reaches(count: Callable[[], int], n: int) -> bool:
    return _until(lambda: count() >= n)


def test_qp_core_two_bare_periods_in_the_same_half_hour_both_ring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        _wired(r, d)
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


def _wired(r: Rig, d: Desk) -> None:
    d.quiet.may_hold = r.gw.may_hold
    for o in (r.gw, r.oms, r.oms.s, r.gw.kill):
        vars(o).update(page=d.pages.page)
    r.gw.resolve, r.gw.rings_now = d.pages.resolve, d.pages.rings_now
    d.t = r.clock().timestamp()


@pytest.mark.parametrize("code", ["LATCH_UNPROTECTED", "FLATTEN_NOT_FLAT", CODE])
@pytest.mark.parametrize("delivered", [False, True])
def test_qp_core_a_page_that_died_with_its_process_rings_from_the_next_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, delivered: bool
) -> None:
    """Nothing of it is on the disk but the latch, the note or the start. A page that did get out is not sent twice."""
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    if code == "FLATTEN_NOT_FLAT":
        stock(r)
        r.quotes.q.clear()
        r.kill(3)
        wait = 310.0
    else:
        entry(r)
        wait = 90.0
        if code == CODE:
            r.b.local_budget_refusals = 10**9
        else:
            r.b.positions = lambda: []  # type: ignore[method-assign]
    _wired(r, d)

    def loud(x: Desk) -> int:
        return sum(code.lower() in s.text and s.sound in (1, 2) for s in x.sent)

    if not delivered:
        d.gate.clear()  # the network hangs
    serve(r, wait)
    if delivered:
        assert _reaches(lambda: loud(d), 1)
    else:
        assert _until(lambda: d.pager._queues["pushover"].unfinished_tasks > 0)
    (tmp_path / "junk").mkdir()
    d.alerts.root, d.fault = tmp_path / "junk", RuntimeError  # the process ends: its threads reach nothing any more
    n = loud(d)

    e = Desk(tmp_path, monkeypatch)
    try:
        r.restart()
        _wired(r, e)
        serve(r, 90)
        if delivered:
            assert _until(lambda: e.pager._queues["pushover"].unfinished_tasks == 0) and loud(e) == 0 and n == 1
        else:
            assert _reaches(lambda: loud(e), 1)
        assert any(t.held for t in r.oms.active())
    finally:
        d.close()
        e.close()
