"""QP: the pages under faults. A disk that hangs, a log that breaks, a restart, a gateway that starts again and again,
and delivered stock that nobody protects. Pages only."""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment
from quantdesk_core.kill import KillFiles, KillState

from doubles.rig import OCC, Rig
from quantdesk_execution import runtime
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.quiet import listed
from quantdesk_execution.reconcile import deliveries
from quantdesk_execution.risk import latches as latch_files
from quantdesk_execution.types import AssetClass
from unit.test_quiet_pages_core import Desk, _until
from unit.test_quiet_pages_flatten import after, armed, option, polls, stock
from unit.test_quiet_pages_trade_watch import (
    CODE,
    _bare_between_two_polls,
    _trip,
    _wired,
    away,
    entry,
    no_route,
    posted,
    serve,
)

FLAT = "FLATTEN_NOT_FLAT"
FILE = "bare_since.json"


def loud(d: Desk, code: str = CODE) -> int:
    """How often it rang on the phone."""
    return sum(
        s.ch == "pushover" and code.lower() in s.text and "cleared" not in s.text and s.sound > 0 for s in d.sent
    )


def told_over(d: Desk, code: str = CODE) -> int:
    return sum(code.lower() in s.text and "cleared" in s.text for s in d.sent)


@contextmanager
def no_reader(pages: runtime.Pages) -> Iterator[None]:
    """The ledger of the pages is a pipe nobody reads: opening it blocks, as a file on a volume that hangs does."""
    ledger = pages.ledger
    assert ledger is not None
    ledger.unlink(missing_ok=True)
    os.mkfifo(ledger)
    try:
        yield
    finally:
        os.close(os.open(ledger, os.O_RDONLY | os.O_NONBLOCK))
        ledger.unlink()


@contextmanager
def aside(do: Callable[[], None]) -> Iterator[threading.Thread]:
    t = threading.Thread(target=do, daemon=True)
    t.start()
    yield t


# ---- a page before the disk and before the log -----------------------------------------------------------------------
@pytest.mark.parametrize("what", ["page", "resolve", "lapsed"])
def test_qp_core_a_page_and_its_end_leave_before_the_ledger_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    d = Desk(tmp_path, monkeypatch)
    try:
        d.holds = True
        if what != "page":
            d.pages.page(f"{CODE}_T1")
            assert _until(lambda: loud(d) == 1)
        words = {"page": f"{CODE.lower()}_t1", "resolve": "cleared", "lapsed": "no longer applies"}[what]
        with no_reader(d.pages):
            with aside(lambda: getattr(d.pages, what)(f"{CODE}_T1")) as t:
                assert _until(lambda: any(words in s.text for s in d.sent)) and t.is_alive()
                os.close(os.open(d.root / runtime.PAGE_LEDGER, os.O_RDONLY | os.O_NONBLOCK))  # the volume is back
                t.join(5)
            assert not t.is_alive()
    finally:
        d.close()


@pytest.mark.parametrize("due", ["a stop", "a sell"])
def test_qp_core_a_disk_that_hangs_holds_back_neither_the_order_nor_the_page_of_its_poll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, due: str
) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        _bare_between_two_polls(r)  # its stop rested once, so no other page of this poll comes before what it sends
        r.b.rate_limit_places, r.b.local_budget_refusals = 0, 10**9
        serve(r, 56)
        _wired(r, d)
        r.b.local_budget_refusals = 0
        if due == "a sell":
            r.kill(3)
            r.quotes.set(OCC, "1.95", "2.05")
        r.clock.t = after(r, 8)
        r.beat()
        was = len(r.b.orders)
        with no_reader(d.pages), aside(r.gw.poll) as poll:
            assert _until(lambda: loud(d) == 1) and poll.is_alive()
            assert {o.type for o in list(r.b.orders.values())[was:]} >= ({"limit"} if due == "a sell" else {"stop"})
            os.close(os.open(d.root / runtime.PAGE_LEDGER, os.O_RDONLY | os.O_NONBLOCK))
            poll.join(5)
    finally:
        d.close()


def test_qp_a_trade_s_number_is_saved_after_its_page_and_a_save_that_fails_stops_nothing(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    seen: list[str] = []

    def save(_t: Trade) -> None:
        seen.append("save")
        raise OSError(28, "No space left on device")

    vars(r.oms).update(page=seen.append, save=save)
    t.page_no = 0
    r.oms._tpage(t, "CODE")
    assert seen == ["CODE_T1", "save"] and t.page_no == 1


def test_qp_no_page_of_a_close_stands_behind_the_record_of_the_deliveries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The watch reads that file at the end of the poll. What needs no file is paged before it does."""
    r = armed(tmp_path)
    stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 290))
    seen, load, page = [], deliveries.load, r.oms.page

    def read(at: Path) -> Any:
        seen.append("file")
        return load(at)

    def told(code: str) -> None:
        seen.append(code)
        page(code)

    monkeypatch.setattr(deliveries, "load", read)
    vars(r.oms).update(page=told)
    r.clock.sleep(20)
    r.beat()
    r.gw.poll()
    assert "FLATTEN_NOT_FLAT_T1" in seen and seen[-1] == "file"


def test_qp_the_pages_of_every_trade_go_out_before_the_watch_writes_anything(tmp_path: Path) -> None:
    """Two trades bare for a minute, neither with a number yet, and a save takes six seconds."""
    r = armed(tmp_path)
    ts = [stock(r), stock(r, "XYZ")]
    r.b.rate_limit_places = 10**9
    for o in r.b.orders.values():
        if o.side == "sell":
            o.status = "canceled"
    assert serve(r, 58) == []
    r.b.rate_limit_places, r.b.local_budget_refusals = 0, 10**9
    seen: list[str] = []
    page, save = r.oms.page, r.oms.store.save

    def slow(t: Trade) -> None:
        seen.append("save")
        r.clock.sleep(6)
        save(t)

    def told(code: str) -> None:
        seen.append(code)
        page(code)

    vars(r.oms).update(page=told)
    vars(r.oms.store).update(save=slow)
    for t in ts:
        t.page_no = 0
    r.clock.t = after(r, 4)
    r.beat()
    r.gw.poll()
    ours = seen[seen.index(f"{CODE}_T1") :]
    assert ours[:2] == [f"{CODE}_T1", f"{CODE}_T2"] and ours[2:] == ["save", "save"]
    assert sorted(t.page_no for t in r.oms.store.load_all()) == [1, 2]


@pytest.mark.parametrize("what", ["page", "resolve", "lapsed"])
def test_qp_a_log_line_that_fails_keeps_neither_a_page_nor_its_ledger_line_nor_a_loss(
    tmp_path: Path, what: str
) -> None:
    calls: list[str] = []

    class P:
        def fire(self, key: str, *_a: Any) -> None:
            calls.append(key)
            raise ValueError("an earlier page was lost")

        def resolve(self, key: str, *_a: Any) -> None:
            self.fire(key)

    def broken(*_a: object, **_k: object) -> None:
        raise OSError(32, "Broken pipe")

    ledger = tmp_path / "pages.jsonl"
    pages = runtime.Pages(P(), str.lower, lambda *_a, **_k: None, Environment.LIVE, ledger=ledger)  # type: ignore[arg-type]
    pages.log = broken
    getattr(pages, what)(CODE)
    assert calls == [CODE.lower()]
    assert [json.loads(x)["event"] for x in ledger.read_text().splitlines()] == [what, "lost"]
    with pytest.raises(ValueError, match="earlier"):
        pages.check()


@pytest.mark.parametrize("what", ["page", "resolve", "lapsed"])
def test_qp_an_earlier_loss_is_told_while_the_ledger_hangs_and_only_once(tmp_path: Path, what: str) -> None:
    """The entry gate asks on a thread of its own, and must not wait for the lines of the page that heard of it."""

    class P:
        def fire(self, *_a: Any) -> None:
            raise ValueError("an earlier page was lost")

        def resolve(self, *_a: Any) -> None:
            self.fire()

        def check(self) -> None:
            pass

    ledger = tmp_path / "pages.jsonl"
    pages = runtime.Pages(P(), str.lower, lambda *_a, **_k: None, Environment.LIVE, ledger=ledger)  # type: ignore[arg-type]
    told: list[str] = []

    def heard() -> bool:
        try:
            pages.check()
        except ValueError as e:
            told.append(str(e))
        return bool(told)

    with no_reader(pages), aside(lambda: getattr(pages, what)(CODE)) as t:
        assert _until(heard) and t.is_alive()
        fd = os.open(ledger, os.O_RDONLY | os.O_NONBLOCK)  # the volume is back
        try:
            t.join(5)
        finally:
            os.close(fd)
        assert not t.is_alive()
    heard()
    assert len(told) == 1


def test_qp_a_page_that_did_not_go_out_is_tried_again_at_the_next_poll(tmp_path: Path) -> None:
    r = armed(tmp_path)
    entry(r)
    r.b.local_budget_refusals = 10**9
    fails, real = [2], r.oms.page

    def page(code: str) -> None:
        if code.startswith(CODE) and fails[0]:
            fails[0] -= 1
            raise OSError(32, "Broken pipe")
        real(code)

    vars(r.oms).update(page=page)
    at = serve(r, 600)
    assert not fails[0] and len(at) == 1 and 64 <= at[0] < 70


def test_qp_a_page_that_never_goes_out_does_not_keep_the_other_trades_from_theirs(tmp_path: Path) -> None:
    r = armed(tmp_path)
    first, second = stock(r), stock(r, "XYZ")
    away(r)
    r.restart()
    first, second = r.oms.trades[first.trade_id], r.oms.trades[second.trade_id]
    first.page_no, second.page_no = 1, 2
    real = r.oms.page

    def page(code: str) -> None:
        if code == f"{CODE}_T1":
            raise OSError(32, "Broken pipe")
        real(code)

    vars(r.oms).update(page=page)
    serve(r, 90)
    assert r.pages.count(f"{CODE}_T2") == 1


# ---- a log that breaks ends no poll ----------------------------------------------------------------------------------
class NoPipe:
    def write(self, _x: str) -> int:
        raise BrokenPipeError(32, "Broken pipe")

    def flush(self) -> None:
        raise BrokenPipeError(32, "Broken pipe")


def test_qp_a_broken_stdout_ends_no_poll_and_kill_3_sells(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.gw.log = runtime.log
    monkeypatch.setattr(sys, "stdout", NoPipe())
    runtime.log("page", code="X")
    r.kill(3)
    r.fill_sells_when_sleeping("ABC")
    serve(r, 6)
    monkeypatch.undo()
    assert t.state == "closed" and not [x for x in r.logs if x[0] == "poll_failed"]


@pytest.mark.parametrize("where", ["_stops", "_unsaid", "begin", "check"])
def test_qp_a_fault_and_a_log_that_breaks_as_it_is_told_end_no_poll(tmp_path: Path, where: str) -> None:
    r = armed(tmp_path)
    t = stock(r)
    tried: list[str] = []

    def log(event: str, **_: Any) -> None:
        if event in ("trade_watch_failed", "own_flatten_failed"):
            tried.append(event)
            raise OSError(32, "Broken pipe")

    def broken(*_a: object, **_k: object) -> Any:
        raise RuntimeError("no")

    r.gw.log = log
    if where in ("_stops", "_unsaid"):
        vars(r.gw.trade_watch).update({where: broken})
    else:
        vars(r.gw.own_flatten).update({"_due" if where == "begin" else "_since": broken})
    r.kill(3)
    r.fill_sells_when_sleeping("ABC")
    r.beat()
    r.gw.poll()
    assert t.state == "closed" and tried


# ---- a second time, in the process after -----------------------------------------------------------------------------
def _bare_again(r: Rig) -> None:
    for rec in r.b.resting_stops(OCC):
        rec.status = "canceled"
    r.b.local_budget_refusals = 10**9


@pytest.mark.parametrize("gap", [60, 1000])
@pytest.mark.parametrize("back", ["put back by the new process", "seen again before it looks"])
def test_qp_core_bare_again_after_a_restart_in_the_same_half_hour_rings_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, back: str, gap: int
) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        _wired(r, d)
        option(r)
        stops = r.b.resting_stops(OCC)
        _bare_again(r)
        serve(r, 90)
        assert _until(lambda: loud(d) == 1)
        if back == "seen again before it looks":
            for rec in stops:
                rec.status = "new"
        r.restart()  # the process that told of it is gone, and with it what it had told
        _wired(r, d)
        r.b.local_budget_refusals = 0
        serve(r, gap)
        assert r.b.resting_stops(OCC) and _until(lambda: told_over(d) == 1)
        _bare_again(r)
        serve(r, 90)
        assert _until(lambda: loud(d) == 2)
        assert told_over(d) == 1
    finally:
        d.close()


def test_qp_a_process_ends_the_page_of_one_before_it_once(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r, "XYZ")  # never had a page of its own, so it has no number
    t = option(r)
    t.page_no = 1
    r.oms.save(t)
    r.restart()
    ended: list[str] = []
    r.gw.resolve = ended.append
    serve(r, 600)
    assert sorted(ended) == ["CANNOT_CLOSE", f"{FLAT}_T1", f"{CODE}_T1"]  # the first has no number to go by


def test_qp_core_a_healthy_restart_puts_nothing_on_the_wire(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        t = option(r)
        t.page_no = 1
        r.oms.save(t)
        r.restart()
        _wired(r, d)
        serve(r, 40)
        assert _until(lambda: not any(q.unfinished_tasks for q in d.pager._queues.values()))
        assert not [s.text for s in d.sent if CODE.lower() in s.text or FLAT.lower() in s.text]
    finally:
        d.close()


def test_qp_core_a_close_that_does_not_work_after_a_restart_rings_in_the_same_half_hour_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        _wired(r, d)
        stock(r)
        r.quotes.q.clear()
        r.kill(3)
        polls(r, after(r, 310))
        assert _until(lambda: loud(d, FLAT) == 1)
        KillFiles(r.control, r.engines[0], engines=r.engines).lower(KillState(1), "root", "owner", "TEST", r.clock())
        r.restart()
        _wired(r, d)
        polls(r, after(r, 60))
        assert _until(lambda: told_over(d, FLAT) == 1)
        r.kill(3)
        polls(r, after(r, 310))
        assert _until(lambda: loud(d, FLAT) == 2)
    finally:
        d.close()


def test_qp_the_clock_of_a_close_writes_nothing_before_the_close(tmp_path: Path) -> None:
    """Its start is on the disk, and an end is told, when the poll has sent what it owes."""
    r = armed(tmp_path)
    t = stock(r)
    seen: list[str] = []
    save = r.oms.store.save

    def saved(x: Trade) -> None:
        seen.append("save")
        save(x)

    def close(*_a: object, **_k: object) -> bool:
        seen.append("close")
        return False

    vars(r.oms.store).update(save=saved)
    vars(r.oms).update(_flatten=close)
    r.kill(3)
    r.beat()
    r.gw.poll()
    assert t.own_flatten_at and seen.index("close") < seen.index("save")


# ---- delivered stock -------------------------------------------------------------------------------------------------
OPEN = dt.datetime(2026, 12, 7, 9, 30, tzinfo=ET)


def deliver(r: Rig, *rows: tuple[str, int], symbol: str = "ABC", pos: int | None = None) -> None:
    path = r.data / "deliveries.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    for did, qty in rows:
        known[did] = {"symbol": symbol, "qty": qty, "date": "2026-12-04", "closed": False}
    path.write_text(json.dumps(known))
    held = sum(v["qty"] for v in known.values() if v["symbol"] == symbol) if pos is None else pos
    r.b.pos[symbol] = [held, Decimal(20), AssetClass.STOCK]


def rang(r: Rig, code: str = CODE) -> int:
    """The page of exactly this code: the rig lists a trade's page under the bare code too."""
    return r.pages.count(code) - sum(p.startswith(f"{code}_T") for p in r.pages)


def test_qp_delivered_stock_without_a_calendar_rings_after_a_minute_and_once(tmp_path: Path) -> None:
    """Nobody can say whether a session is on, so no stop is sent for it."""
    r = Rig(tmp_path, now=OPEN)
    r.market.cal = None
    deliver(r, ("dlv-20261204-0001", 100))
    at = serve(r, 3600)
    assert not r.b.resting_stops("ABC") and len(at) == 1 and 60 <= at[0] < 66 and rang(r) == 1
    assert r.gw.may_hold() is True and listed(CODE)


def test_qp_a_second_delivery_of_the_same_stock_rings_for_the_lots_without_a_stop(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=OPEN)
    ended: list[str] = []
    r.gw.resolve = ended.append
    deliver(r, ("dlv-20261204-0001", 100))
    assert serve(r, 300) == [] and [o.qty for o in r.b.resting_stops("ABC")] == [100]
    ended.clear()
    deliver(r, ("dlv-20261207-0001", 200))
    at = serve(r, 600)
    assert len(at) == 1 and 60 <= at[0] < 66 and rang(r) == 1 and r.gw.may_hold() is True
    deliver(r, pos=100)  # the owner sold them
    assert serve(r, 60) == [] and ended == [CODE]
    deliver(r, pos=300)
    assert len(serve(r, 90)) == 1


def test_qp_two_stocks_delivered_each_have_their_page(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=OPEN)
    r.market.cal = None
    deliver(r, ("dlv-20261204-0001", 100))
    serve(r, 100)
    deliver(r, ("dlv-20261204-0002", 50), symbol="XYZ")
    serve(r, 100)
    assert rang(r) == 1 and rang(r, f"{CODE}_2") == 1 and listed(f"{CODE}_2")


def test_qp_delivered_stock_is_silent_while_no_session_is_on_and_when_its_stop_rests(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=dt.datetime(2026, 12, 5, 12, 0, tzinfo=ET))  # a Saturday
    deliver(r, ("dlv-20261204-0001", 100))
    assert serve(r, 1800, step=20) == []
    r.clock.t = OPEN - dt.timedelta(minutes=30)
    assert serve(r, 1800 + 1200, step=5) == [] and r.b.resting_stops("ABC")
    r.clock.t = OPEN.replace(hour=17)
    deliver(r, ("dlv-20261207-0001", 200))
    assert serve(r, 1200, step=20) == []


def test_qp_delivered_stock_at_the_open_with_the_broker_dark_rings(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=OPEN - dt.timedelta(minutes=2))
    deliver(r, ("dlv-20261204-0001", 100))
    away(r)  # this process never read a position
    at = serve(r, 600)
    assert len(at) == 1 and 180 <= at[0] < 186


def test_qp_delivered_lots_that_were_sold_and_lots_of_an_engine_do_not_count(tmp_path: Path) -> None:
    r = armed(tmp_path)
    _, t = r.entered()
    assert t.held == 10
    r.market.cal = None
    r.gw.calendar = None
    deliver(r, ("dlv-20261204-0001", 100), pos=10)
    assert serve(r, 300) == []
    deliver(r, pos=110)
    assert len(serve(r, 90)) == 1


def test_qp_delivered_stock_rings_again_in_the_next_session_and_is_not_said_to_be_over(tmp_path: Path) -> None:
    r = Rig(tmp_path, now=OPEN.replace(hour=15, minute=50))
    ended: list[str] = []
    deliver(r, ("dlv-20261204-0001", 100))
    serve(r, 20)
    deliver(r, ("dlv-20261207-0001", 200))
    r.gw.resolve = ended.append
    serve(r, 1200, step=5)
    r.clock.t = OPEN + dt.timedelta(days=1)
    n = rang(r)
    serve(r, 90)
    assert (n, rang(r)) == (1, 2) and CODE not in ended


# ---- a gateway that starts again and again ---------------------------------------------------------------------------
@pytest.mark.parametrize("what", ["a stop", "an entry", "a delivery"])
@pytest.mark.parametrize("every", [20, 40, 58])
def test_qp_core_a_gateway_that_starts_again_faster_than_a_minute_rings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, every: int, what: str
) -> None:
    r = armed(tmp_path / "rig")
    d = Desk(tmp_path, monkeypatch)
    try:
        if what == "a stop":
            option(r)
        elif what == "an entry":
            posted(r)
        else:
            r.market.cal = None
            deliver(r, ("dlv-20261204-0001", 100))
        away(r)
        for n in range(1, 1200 // every):
            r.restart()
            _wired(r, d)
            serve(r, every)
            if n * every < 58:
                assert _until(lambda: not d.pager._queues["pushover"].unfinished_tasks) and loud(d) == 0
            if n * every >= 60 + every:
                assert _until(lambda: loud(d) == 1)
        assert loud(d) == 1
    finally:
        d.close()


def test_qp_the_time_is_written_when_it_turns_bare_or_covered_and_after_the_page(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = option(r)
    serve(r, 10)
    path, times = r.data / FILE, r.gw.trade_watch.times
    writes: list[int] = []
    real = times._put

    def put(text: str) -> None:
        writes.append(r.pages.count(CODE))
        real(text)

    vars(times).update(_put=put)
    serve(r, 60)
    assert writes == []
    start = r.clock()
    _bare_again(r)
    serve(r, 120)
    assert len(writes) == 1
    since = dt.datetime.fromisoformat(json.loads(path.read_text())["since"][t.trade_id])
    assert abs((since - start).total_seconds()) <= 2
    r.b.local_budget_refusals = 0
    serve(r, 60)
    assert len(writes) == 2 and json.loads(path.read_text())["since"] == {}


def test_qp_an_entry_that_works_writes_nothing_and_one_nothing_speaks_of_is_written_once(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r, "XYZ")
    t = posted(r)
    writes: list[str] = []
    vars(r.gw.trade_watch.times).update(_put=writes.append)
    serve(r, 200)
    assert t.state == "entering" and writes == []
    away(r)
    serve(r, 25)
    assert len(writes) == 1 and set(json.loads(writes[0])["since"]) == {t.trade_id}


def test_qp_a_page_goes_out_before_the_file_is_written(tmp_path: Path) -> None:
    """The first look of a process that starts with the time a minute old: page first, though the disk hangs."""
    r = armed(tmp_path)
    option(r)
    away(r)
    r.restart()
    serve(r, 50)
    r.restart()
    seen: list[str] = []
    vars(r.oms).update(page=seen.append)
    vars(r.gw.trade_watch.times).update(_put=lambda _t: seen.append("write"))
    r.clock.t = after(r, 20)
    r.beat()
    r.gw.poll()
    assert [x for x in seen if x == "write" or x.startswith(CODE)] == [f"{CODE}_T1", "write"]


@pytest.mark.parametrize(
    "bad", ["torn", "no object", "another day", "to come", "no zone", "no time", "another trade", "not a list of times"]
)
def test_qp_a_kept_time_that_cannot_be_used_counts_as_none(tmp_path: Path, bad: str) -> None:
    r = armed(tmp_path)
    t = option(r)
    away(r)
    old = (r.clock() - dt.timedelta(minutes=5)).astimezone(dt.UTC).isoformat()
    day, since = r.gw.ny_date().isoformat(), {t.trade_id: old}
    doc: Any = {"day": day, "since": since}
    if bad == "another day":
        doc["day"] = "2026-11-30"
    elif bad == "to come":
        since[t.trade_id] = after(r, 3600).astimezone(dt.UTC).isoformat()
    elif bad == "no zone":
        since[t.trade_id] = old[:19]
    elif bad == "no time":
        since[t.trade_id] = "nonsense"
    elif bad == "another trade":
        doc["since"] = {"gone": old}
    elif bad == "not a list of times":
        doc["since"] = [old]
    elif bad == "no object":
        doc = [old]
    (r.data / FILE).write_text("{" if bad == "torn" else json.dumps(doc))
    r.restart()
    at = serve(r, 120)
    assert len(at) == 1 and 60 <= at[0] < 66
    assert not [x for x in r.logs if x[0] == "trade_watch_failed"]  # the look at the other trades goes on


def test_qp_a_kept_time_a_minute_old_rings_at_the_end_of_the_first_poll(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = option(r)
    old = (r.clock() - dt.timedelta(minutes=5)).astimezone(dt.UTC).isoformat()
    kept = json.dumps({"day": r.gw.ny_date().isoformat(), "since": {t.trade_id: old}})
    (r.data / FILE).write_text(kept)
    r.restart()
    assert serve(r, 120) == []  # its stop is read at the first poll: covered, whatever was kept
    (r.data / FILE).write_text(kept)
    away(r)
    r.restart()
    assert serve(r, 120) == [2.0]


def test_qp_a_kept_time_is_for_what_the_first_poll_finds_and_for_nothing_later(tmp_path: Path) -> None:
    """Delivered stock before the open: nothing is bare yet. Its minute begins at the open."""
    r = Rig(tmp_path, now=OPEN - dt.timedelta(minutes=2))
    deliver(r, ("dlv-20261204-0001", 100))
    old = (r.clock() - dt.timedelta(minutes=5)).astimezone(dt.UTC).isoformat()
    doc = {"day": r.gw.ny_date().isoformat(), "since": {"dlv-20261204-0001": old}}
    (r.data / FILE).write_text(json.dumps(doc))
    away(r)
    r.restart()
    at = serve(r, 600)
    assert len(at) == 1 and 180 <= at[0] < 186


def test_qp_a_file_that_cannot_be_written_or_read_stops_nothing(tmp_path: Path) -> None:
    r = armed(tmp_path)
    option(r)
    away(r)
    (r.data / FILE).unlink(missing_ok=True)
    (r.data / FILE).mkdir()
    r.restart()
    at = serve(r, 120)
    assert len(at) == 1 and not [x for x in r.logs if x[0] == "poll_failed"]


# ---- the latch of a trade that is protected again --------------------------------------------------------------------
def test_qp_a_standing_unprotected_latch_is_silent_while_every_lot_has_its_stop(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)
    serve(r, 20)
    _trip(r, "unprotected")
    for _ in range(3):
        r.restart()
        serve(r, 600)
    assert "LATCH_UNPROTECTED" not in r.pages


@pytest.mark.parametrize("bare", ["dark", "a lot without a stop", "a position of nobody's", "an entry on its way"])
def test_qp_a_standing_unprotected_latch_rings_when_one_lot_has_no_known_stop(tmp_path: Path, bare: str) -> None:
    r = armed(tmp_path)
    t = stock(r)
    serve(r, 20)
    if bare == "an entry on its way":
        posted(r)
    _trip(r, "unprotected")
    if bare == "dark":
        away(r)
    elif bare == "a lot without a stop":
        for o in r.b.resting_stops("ABC"):
            o.status = "canceled"
        r.b.rate_limit_places = 10**9
    elif bare == "a position of nobody's":
        r.b.pos["XYZ"] = [5, Decimal(20), AssetClass.STOCK]
    else:
        r.b.open_orders = no_route  # type: ignore[method-assign]
        r.b.get_by_client_id = no_route  # type: ignore[method-assign]
    r.restart()
    r.beat()
    r.gw.poll()
    assert r.pages.count("LATCH_UNPROTECTED") == 1 and r.oms.trades[t.trade_id].held == 10


def test_qp_the_latches_that_say_it_cannot_be_closed_ring_though_every_lot_has_its_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(latch_files, "STANDING", ("unprotected", "exit_not_flat"))  # the second is another branch's
    r = armed(tmp_path)
    stock(r)
    _trip(r, "unprotected", "exit_not_flat")
    r.restart()
    serve(r, 60)
    assert r.pages.count("LATCH_EXIT_NOT_FLAT") == 1 and "LATCH_UNPROTECTED" not in r.pages


# ---- the lists -------------------------------------------------------------------------------------------------------
def test_qp_an_option_delivery_rings(tmp_path: Path) -> None:
    """The stock is held, and nothing can protect it before the open."""
    assert listed("OPTION_DELIVERY")
