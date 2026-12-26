"""QP: FLATTEN_NOT_FLAT. A close of the gateway's own (kill 3, the session's end, the expiry flatten) that has gone on
for five minutes with the trade still held gets one page, whatever kept it from filling: once for each such close, and
once for each process that finds it so. It is a page only."""

from __future__ import annotations

import ast
import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET
from quantdesk_core.kill import KillFiles, KillState

from doubles.night import NightRig, option_trade, run_until, sells
from doubles.rig import OCC, Rig
from quantdesk_execution import runtime
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.quiet import QuietHours, QuietPages, listed
from unit.test_quiet_pages_codes import reads_the_source

SRC = Path(__file__).resolve().parents[2] / "src" / "quantdesk_execution"
CODE = "FLATTEN_NOT_FLAT"
STEP = 5


def stock(r: Rig, symbol: str = "ABC") -> Trade:
    return r.entered(symbol=symbol)[1]


def option(r: Rig) -> Trade:
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.beat()
    r.gw.poll()
    return t


def armed(tmp_path: Path, now: dt.datetime | None = None) -> Rig:
    r = Rig(tmp_path, now=now) if now else Rig(tmp_path)
    r.arm()
    return r


def polls(r: Rig, until: dt.datetime, quote: Callable[[], None] = lambda: None) -> None:
    """A poll every five seconds up to and at `until`. Nobody takes a sell unless the test says so."""
    while r.clock() < until:
        r.clock.t = min(r.clock.t + dt.timedelta(seconds=STEP), until)
        r.beat()
        quote()
        r.gw.poll()


def after(r: Rig, s: float) -> dt.datetime:
    return r.clock() + dt.timedelta(seconds=s)


# ---- what starts it, and what keeps the close from filling ----------------------------------------------------------
def _no_quote(r: Rig) -> None:
    r.quotes.q.clear()


def _halted(r: Rig) -> None:
    r.quotes.set("ABC", "19.99", "20.01", halted=True)


def _no_bid(r: Rig) -> None:
    r.quotes.set("ABC", "0", "20.01")


def _no_lease(r: Rig) -> None:
    class Lost(Exception):
        code = "LEASE_NOT_HELD"

    def lost(*_a: object, **_k: object) -> bool:
        raise Lost

    r.oms._flatten = lost  # type: ignore[method-assign]


@pytest.mark.parametrize(
    ("cause", "told"),
    [
        (_no_quote, "FLATTEN_DEFERRED"),
        (_halted, "FLATTEN_DEFERRED"),
        (_no_bid, "FLATTEN_NO_BID"),
        (_no_lease, "LEASE_NOT_HELD"),
    ],
    ids=["no quote", "halt", "no bid", "an error"],
)
def test_qp_a_kill_3_that_cannot_close_a_trade_is_paged_once_after_five_minutes(
    tmp_path: Path, cause: Callable[[Rig], None], told: str
) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.kill(3)
    cause(r)
    start = r.clock()
    r.beat()
    r.gw.poll()
    polls(r, start + dt.timedelta(seconds=299), lambda: cause(r))
    assert told in r.pages and CODE not in r.pages and t.held == 10
    polls(r, start + dt.timedelta(seconds=900), lambda: cause(r))
    assert t.held == 10 and r.pages.count(f"{CODE}_T{t.page_no}") == 1
    assert [n[1] for n in t.notes].count(CODE) == 1


def test_qp_an_option_whose_price_steps_ran_out_is_paged_though_it_has_no_page_of_its_own(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = option(r)
    r.kill(3)
    polls(r, after(r, 330), lambda: r.quotes.set(OCC, "1.95", "2.05"))
    assert t.flatten_attempts > len(r.cfg.flatten_collars_pct) and "FLATTEN_LADDER_EXHAUSTED" not in r.pages
    assert t.held == 1 and r.pages.count(CODE) == 1


def test_qp_the_session_end_and_the_expiry_flatten_count_from_when_they_are_due(tmp_path: Path) -> None:
    for name, make, due in (
        ("stock", stock, dt.datetime(2026, 12, 1, 15, 50, tzinfo=ET)),
        ("option", option, dt.datetime(2026, 12, 4, 14, 45, tzinfo=ET)),
    ):
        (tmp_path / name).mkdir()
        r = armed(tmp_path / name, due.replace(hour=14, minute=0))
        t = make(r)
        r.quotes.q.clear()
        polls(r, due - dt.timedelta(seconds=1))
        assert t.own_flatten_at == ""
        polls(r, due + dt.timedelta(seconds=299))
        assert CODE not in r.pages, name
        polls(r, due + dt.timedelta(seconds=310))
        assert t.held > 0 and r.pages.count(CODE) == 1, name


def test_qp_a_poll_that_takes_long_is_judged_by_the_time_its_rules_were_asked(tmp_path: Path) -> None:
    """The page goes out at the end of a poll. One that began 299 s after the start and takes four is not five minutes
    of a close that does not work: the next one pages."""
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    r.beat()
    r.gw.poll()
    since = dt.datetime.fromisoformat(t.own_flatten_at)
    vars(r.oms).update(_flatten=lambda *_a, **_k: r.clock.sleep(4))
    for s, want in ((299, 0), (304, 1)):
        r.clock.t = since + dt.timedelta(seconds=s)
        r.beat()
        r.gw.poll()
        assert r.clock() >= since + dt.timedelta(seconds=s + 4) and r.pages.count(CODE) == want


def test_qp_the_page_goes_out_at_300_seconds_and_not_before(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    r.beat()
    r.gw.poll()
    since = dt.datetime.fromisoformat(t.own_flatten_at)
    for s, want in ((299.999, 0), (300, 1)):  # the check alone: a poll's own calls take time
        r.clock.t = since + dt.timedelta(seconds=s)
        r.gw.own_flatten.check()
        assert r.pages.count(CODE) == want


@pytest.mark.parametrize("make", [stock, option])
def test_qp_a_close_is_due_at_its_very_second(tmp_path: Path, make: Callable[[Rig], Trade]) -> None:
    """QB-7: the count begins at the poll the rule begins at (`<=`), for the session's end and for the expiry."""
    due = dt.datetime(2026, 12, 1, 15, 50, tzinfo=ET) if make is stock else dt.datetime(2026, 12, 4, 14, 45, tzinfo=ET)
    r = armed(tmp_path, due.replace(hour=14, minute=0))
    t = make(r)
    r.quotes.q.clear()
    r.clock.t = due - dt.timedelta(microseconds=1)
    r.gw.own_flatten.begin()
    assert t.own_flatten_at == ""
    r.clock.t = due
    r.gw.own_flatten.begin()
    assert dt.datetime.fromisoformat(t.own_flatten_at) == due


def test_qp_an_option_that_does_not_expire_today_counts_from_the_session_end_only(tmp_path: Path) -> None:
    r = armed(tmp_path, dt.datetime(2026, 12, 1, 14, 0, tzinfo=ET))  # it expires on the 4th
    t = option(r)
    r.quotes.q.clear()
    polls(r, dt.datetime(2026, 12, 1, 15, 49, 55, tzinfo=ET))
    assert t.own_flatten_at == "" and CODE not in r.pages
    polls(r, dt.datetime(2026, 12, 1, 15, 55, 30, tzinfo=ET))
    assert t.held == 1 and r.pages.count(CODE) == 1


@pytest.mark.parametrize("state", [1, 2])
def test_qp_a_kill_below_3_closes_nothing_and_does_not_count(tmp_path: Path, state: int) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.kill(state)
    polls(r, after(r, 400))
    assert t.held == 10 and t.own_flatten_at == "" and CODE not in r.pages


def test_qp_each_engine_s_own_kill_file_counts_for_its_own_trades(tmp_path: Path) -> None:
    r = armed(tmp_path)
    a, b = stock(r), option(r)
    r.quotes.q.clear()
    r.kill(3, engine=b.engine)
    polls(r, after(r, 330))
    assert a.engine == r.engines[0] != b.engine
    assert a.own_flatten_at == "" and b.own_flatten_at != ""
    assert (r.pages.count(f"{CODE}_T{a.page_no}"), r.pages.count(f"{CODE}_T{b.page_no}")) == (0, 1)


def test_qp_a_fault_where_the_count_begins_is_logged(tmp_path: Path) -> None:
    r = armed(tmp_path)
    stock(r)

    def broken(*_a: object) -> Any:
        raise RuntimeError("no")

    vars(r.gw.own_flatten).update(_due=broken)
    r.gw.own_flatten.begin()
    assert [k for e, k in r.logs if e == "own_flatten_failed"] == [{"error": "RuntimeError"}]


# ---- a page a trade, and only while it is held ------------------------------------------------------------------------
def test_qp_each_trade_has_its_own_page(tmp_path: Path) -> None:
    r = armed(tmp_path)
    a, b = stock(r), stock(r, "XYZ")
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 600))
    assert a.page_no != b.page_no
    assert [r.pages.count(f"{CODE}_T{t.page_no}") for t in (a, b)] == [1, 1]


def test_qp_a_close_that_fills_in_time_is_not_paged(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 280))
    r.fill_sells_when_sleeping("ABC")
    polls(r, after(r, 400), lambda: r.quotes.set("ABC", "19.99", "20.01"))
    assert t.state == "closed" and CODE not in r.pages


def test_qp_an_entry_with_nothing_filled_is_not_a_trade_that_cannot_be_closed(tmp_path: Path) -> None:
    r = armed(tmp_path)
    _, t = r.entered(fill=False)
    r.b.slow_cancel = True  # the broker does not end the entry
    r.kill(3)
    polls(r, after(r, 400))
    assert t.held == 0 and CODE not in r.pages


def test_qp_a_close_an_engine_asked_for_is_not_the_gateway_s_own(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = option(r)
    ask = r.intent(
        "flatten", engine="options_clone", option=True, qty=1, limit=None, stop=None, otype="market", reason="FLAT"
    )
    assert r.submit(ask).status == "accepted"
    polls(r, after(r, 400), lambda: r.quotes.set(OCC, "1.95", "2.05"))
    assert t.held == 1 and t.own_flatten_at == "" and CODE not in r.pages


def test_qp_a_kill_3_does_not_count_for_a_trade_it_does_not_close(tmp_path: Path) -> None:
    """A delivery is the gateway's own trade, of no engine: kill 3 closes the engines' trades only. The session's end
    closes it as any other."""
    r = armed(tmp_path, dt.datetime(2026, 12, 1, 15, 30, tzinfo=ET))
    t = stock(r)
    t.engine = "execution"
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 400))
    assert t.held == 10 and t.flatten_deferred_since == "" and t.own_flatten_at == "" and CODE not in r.pages
    assert not [e for e, _ in r.logs if e == "own_flatten_failed"]
    polls(r, dt.datetime(2026, 12, 1, 15, 56, tzinfo=ET))
    assert t.held == 10 and r.pages.count(CODE) == 1


def test_qp_a_kill_that_is_lowered_ends_the_count_and_a_new_one_starts_again(tmp_path: Path) -> None:
    """Below 3 nothing is being closed: the trade goes on under its stop, and that is no danger."""
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 200))
    KillFiles(r.control, r.engines[0], engines=r.engines).lower(KillState(1), "root", "owner", "TEST", r.clock())
    polls(r, after(r, 200))
    assert t.own_flatten_at == "" and CODE not in r.pages
    r.kill(3)
    polls(r, after(r, 290))
    assert CODE not in r.pages
    polls(r, after(r, 30))
    assert r.pages.count(CODE) == 1


def test_qp_a_kill_file_that_cannot_be_read_does_not_end_the_count(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 200))
    since = t.own_flatten_at
    (r.control / "ROOT").write_text("{", encoding="utf-8")
    assert r.gw.kill.reading("gap_hunter").unreadable
    polls(r, after(r, 120))
    assert t.own_flatten_at == since != "" and r.pages.count(CODE) == 1


# ---- a broker that does not answer, a restart, a full disk -----------------------------------------------------------
@pytest.mark.parametrize("down", ["before it is due", "after it began"])
def test_qp_a_broker_that_does_not_answer_does_not_stop_the_count(tmp_path: Path, down: str) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()

    def unreachable() -> Any:
        raise TransportError("HTTP 503")

    def fail() -> None:
        r.b.account = r.b.positions = r.b.open_orders = unreachable  # type: ignore[method-assign]

    if down == "before it is due":
        fail()
        polls(r, after(r, 60))  # the last view is too old for any rule to act on
    r.kill(3)
    polls(r, after(r, 10))
    fail()
    polls(r, after(r, 320))
    assert not r.gw._snapshot_usable() and t.held == 10 and r.pages.count(CODE) == 1


def test_qp_the_start_is_kept_over_a_restart_and_each_process_pages_it(tmp_path: Path) -> None:
    """QB-2: a page can die in the memory of the process that raised it, so what the trade's file says of it proves
    nothing. A restart with the trade still held and the start five minutes old pages it again, once."""
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 200))
    since = t.own_flatten_at
    r.restart()
    polls(r, after(r, 110))
    t = r.oms.trades[t.trade_id]
    assert t.own_flatten_at == since and r.pages.count(CODE) == 1
    for n in (2, 3):
        r.restart()
        r.beat()
        r.gw.poll()  # its first poll: the start is old enough
        assert r.pages.count(CODE) == n
        polls(r, after(r, 400))
        assert r.pages.count(CODE) == n and r.oms.trades[t.trade_id].own_flatten_at == since


def test_qp_a_restart_after_the_close_worked_pages_nothing(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 320))
    r.fill_sells_when_sleeping("ABC")
    polls(r, after(r, 60), lambda: r.quotes.set("ABC", "19.99", "20.01"))
    assert t.state == "closed" and r.pages.count(CODE) == 1
    r.restart()
    polls(r, after(r, 400))
    assert r.pages.count(CODE) == 1


def test_qp_a_second_close_of_the_same_trade_that_does_not_work_is_paged_too(tmp_path: Path) -> None:
    """QB-4: once for each start of a close, not once a trade. The end of the first is told, so that core takes the
    second page at once and not only half an hour after the first."""
    r = armed(tmp_path, dt.datetime(2026, 12, 1, 11, 0, tzinfo=ET))
    t = stock(r)
    ended: list[str] = []
    r.gw.resolve = ended.append
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 330))
    assert r.pages.count(CODE) == 1 and f"{CODE}_T{t.page_no}" not in ended
    KillFiles(r.control, r.engines[0], engines=r.engines).lower(KillState(1), "root", "owner", "TEST", r.clock())
    polls(r, after(r, 60))
    assert ended.count(f"{CODE}_T{t.page_no}") == 1
    r.clock.t = dt.datetime(2026, 12, 1, 15, 48, tzinfo=ET)
    polls(r, dt.datetime(2026, 12, 1, 15, 54, 50, tzinfo=ET))
    assert r.pages.count(CODE) == 1
    polls(r, dt.datetime(2026, 12, 1, 15, 59, tzinfo=ET))
    assert t.held == 10 and r.pages.count(CODE) == 2


@pytest.mark.parametrize("engine", ["gap_hunter", "execution"])
def test_qp_a_close_that_is_not_known_does_not_end_the_count(tmp_path: Path, engine: str) -> None:
    """QB-4: with neither a calendar nor the broker's clock nobody knows that the session's end is over."""
    r = armed(tmp_path, dt.datetime(2026, 12, 1, 15, 45, tzinfo=ET))
    t = stock(r)
    t.engine = engine
    r.quotes.q.clear()
    polls(r, dt.datetime(2026, 12, 1, 15, 53, tzinfo=ET))
    since = t.own_flatten_at
    assert since and CODE not in r.pages

    def down(*_a: object, **_k: object) -> Any:
        raise TransportError("no route")

    r.market.cal, r.b.clock = None, down  # type: ignore[method-assign]
    r.restart()
    polls(r, dt.datetime(2026, 12, 1, 15, 56, tzinfo=ET))
    t = r.oms.trades[t.trade_id]
    assert r.gw._close_at() is None and t.own_flatten_at == since and r.pages.count(CODE) == 1


def test_qp_the_start_is_on_disk_at_the_poll_that_began_it_whatever_the_close_writes(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    vars(r.oms).update(_flatten=lambda *_a, **_k: False)  # it notes nothing on the trade
    r.kill(3)
    r.beat()
    r.gw.poll()
    since = t.own_flatten_at
    r.restart()
    assert r.oms.trades[t.trade_id].own_flatten_at == since != ""


def test_qp_a_start_that_cannot_be_saved_counts_from_the_restart_and_the_page_still_goes_out(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()

    def full(_t: Trade) -> None:
        raise OSError("no space left on device")

    r.kill(3)
    vars(r.oms.store).update(save=full)
    polls(r, after(r, 200))
    r.restart()
    t = r.oms.trades[t.trade_id]
    assert t.own_flatten_at == ""  # nothing of it reached the disk
    vars(r.oms.store).update(save=full)
    polls(r, after(r, 290))
    assert CODE not in r.pages
    polls(r, after(r, 600))
    assert r.pages.count(CODE) == 1


def test_qp_a_trade_number_that_cannot_be_saved_does_not_hold_the_page_back(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 290))
    t.page_no = 0

    def full(_t: Trade) -> None:
        raise OSError("no space left on device")

    vars(r.oms.store).update(save=full)
    vars(r.oms).update(_flatten=lambda *_a, **_k: False)  # nothing else numbers the trade first
    r.clock.sleep(20)
    r.beat()
    r.gw.poll()  # at the one poll that finds it, not at the next
    assert t.page_no and r.pages.count(f"{CODE}_T{t.page_no}") == 1


def test_qp_a_page_that_did_not_go_out_is_tried_again_at_the_next_poll_and_a_note_that_fails_is_not(
    tmp_path: Path,
) -> None:
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 290))
    real, broken = r.oms.page, [True]

    def page(code: str) -> None:
        if code.startswith(CODE) and broken[0]:
            raise OSError(32, "Broken pipe")
        real(code)

    def note(*_a: object, **_k: object) -> None:
        raise OSError("no space left on device")

    vars(r.oms).update(page=page, note=note)
    polls(r, after(r, 30))
    assert CODE not in r.pages and any(e == "own_flatten_failed" for e, _ in r.logs)
    broken[0], n = False, len(r.logs)
    polls(r, after(r, 60))
    assert t.held == 10 and r.pages.count(CODE) == 1
    assert not [e for e, _ in r.logs[n:] if e == "own_flatten_failed"]


@pytest.mark.parametrize("bad", ["nonsense", "2026-12-01T10:00:00", "2026-12-02T10:00:00+00:00"])
def test_qp_a_kept_start_that_cannot_be_used_counts_from_now(tmp_path: Path, bad: str) -> None:
    """Not a time, a time without a zone, a time to come."""
    r = armed(tmp_path)
    t = stock(r)
    r.quotes.q.clear()
    r.kill(3)
    t.own_flatten_at = bad
    polls(r, after(r, 290))
    assert CODE not in r.pages and t.own_flatten_at != bad
    polls(r, after(r, 30))
    assert r.pages.count(CODE) == 1


def test_qp_a_fault_in_the_count_never_stops_the_close(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)

    def broken(*_a: object) -> Any:
        raise RuntimeError("no")

    vars(r.gw.own_flatten).update(_due=broken, _page=broken)
    t.own_flatten_at = "2026-12-01T10:00:00+00:00"
    r.kill(3)
    r.fill_sells_when_sleeping("ABC")
    r.beat()
    r.gw.poll()
    assert t.state == "closed"


# ---- a page only -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("make", [stock, option])
def test_qp_the_orders_are_the_same_with_the_page_and_without_it(tmp_path: Path, make: Callable[[Rig], Trade]) -> None:
    sent = []
    for name in ("with", "without"):
        (tmp_path / name).mkdir()
        r = armed(tmp_path / name)
        if name == "without":
            r.gw.own_flatten.begin = r.gw.own_flatten.check = lambda: None  # type: ignore[method-assign]
        t = make(r)
        r.kill(3)

        def quote(r: Rig = r, resumes: dt.datetime = after(r, 320)) -> None:  # noqa: B008
            # halted at first, so that the stock's price steps are still to come at five minutes
            for s, bid, ask in (("ABC", "19.99", "20.01"), (OCC, "1.95", "2.05")):
                r.quotes.set(s, bid, ask, halted=r.clock() < resumes)

        polls(r, after(r, 420), quote)
        assert (CODE in r.pages) is (name == "with")
        orders = [(o.side, o.type, o.qty, o.limit, o.stop, o.status) for o in r.b.orders.values()]
        assert len(orders) > 3
        sent.append((orders, dict(r.b.calls), t.flatten_attempts, t.state, r.clock()))
    assert sent[0] == sent[1]


# ---- in the quiet hours ----------------------------------------------------------------------------------------------
def test_qp_it_rings_in_the_quiet_hours(tmp_path: Path) -> None:
    night = dt.datetime(2026, 12, 1, 23, 0, tzinfo=dt.UTC)
    q = QuietPages(QuietHours.parse("22:00-07:00 Europe/Berlin"), lambda: night)
    q.on = True
    r = armed(tmp_path)
    q.may_hold = r.gw.may_hold
    stock(r)
    r.quotes.q.clear()
    r.kill(3)
    polls(r, after(r, 310))
    code = next(c for c in r.pages if c.startswith(CODE))
    assert listed(code) and q.danger(code) and q.suffix(code) == ""
    assert runtime.page_priority(code) == 5


# ---- who begins such a close -----------------------------------------------------------------------------------------
COUNTED = {"KILL_3", "SESSION_END", "EXPIRY_FLAT", "ENGINE_SILENT"}
# decided, not forgotten: the database rule's closes stop at 110 s, and DATABASE_LOST_NO_STOP rings for a bare trade
NOT_COUNTED = {"DATABASE_LOST"}  # the constant of `oms/manager.py`


@reads_the_source
def test_qp_every_close_the_gateway_begins_itself_is_one_that_is_counted() -> None:
    """`flatten_isolated` is how the gateway closes a trade by itself. A new reason is one `OwnFlatten` does not count:
    decide there, or write here what rings instead. The closer of a trade that could not be protected
    (`OMS._give_up`) is not one of them, and is not counted: PROTECT_FAILED_CLOSING and LATCH_UNPROTECTED ring at its
    start."""
    found = {
        ast.unparse(c.args[1])
        for p in SRC.rglob("*.py")
        for c in ast.walk(ast.parse(p.read_text("utf-8")))
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "flatten_isolated"
    }
    assert found == {repr(x) for x in COUNTED} | NOT_COUNTED


# ---- an engine that went silent ---------------------------------------------------------------------------------------
def _silent(r: Rig, until: dt.datetime) -> None:
    """A poll every five seconds; no engine beats, and nobody takes a sell."""
    run_until(r, until, beat=())


def _silent_with_a_trade(tmp_path: Path) -> tuple[NightRig, Trade, dt.datetime]:
    r = NightRig(tmp_path)
    r.arm()
    t = option_trade(r)
    r.beat()
    return r, t, r.clock() + dt.timedelta(seconds=r.gw.lim.engine_silent_s)


def test_qp_joined_the_close_for_a_silent_engine_is_paged_once_after_five_minutes(tmp_path: Path) -> None:
    """The gateway begins it by itself (`StandingStops`), so it counts as kill 3 does."""
    r, t, begins = _silent_with_a_trade(tmp_path)
    _silent(r, begins)
    assert t.own_flatten_at and sells(r, OCC) and t.held == 1
    _silent(r, dt.datetime.fromisoformat(t.own_flatten_at) + dt.timedelta(seconds=299))
    assert not any(p.startswith(CODE) for p in r.pages)
    _silent(r, dt.datetime.fromisoformat(t.own_flatten_at) + dt.timedelta(seconds=900))
    assert t.held == 1 and r.pages.count(CODE) == r.pages.count(f"{CODE}_T{t.page_no}") == 1
    assert [n[1] for n in t.notes].count(CODE) == 1


def test_qp_joined_an_engine_that_comes_back_ends_the_count(tmp_path: Path) -> None:
    r, t, begins = _silent_with_a_trade(tmp_path)
    _silent(r, begins + dt.timedelta(seconds=200))
    assert t.own_flatten_at and t.held == 1
    run_until(r, r.clock() + dt.timedelta(seconds=400))  # it beats again: the gateway closes nothing now
    assert t.own_flatten_at == "" and not any(p.startswith(CODE) for p in r.pages)


def test_qp_joined_the_orders_for_a_silent_engine_are_the_same_with_the_page_and_without_it(
    tmp_path: Path,
) -> None:
    def orders(folder: Path, count: bool) -> list[Any]:
        r, _, begins = _silent_with_a_trade(folder)
        if not count:
            r.gw.own_flatten._due = lambda t: False  # type: ignore[method-assign]
        start = r.clock()
        _silent(r, begins + dt.timedelta(seconds=400))
        assert any(p.startswith(CODE) for p in r.pages) is count
        return [(x.type, x.qty, x.limit, x.status, (r.clock() - start).total_seconds()) for x in r.b.orders.values()]

    assert orders(tmp_path / "a", True) == orders(tmp_path / "b", False)


def test_qp_a_trade_file_from_before_has_no_start(tmp_path: Path) -> None:
    r = armed(tmp_path)
    t = stock(r)
    f = r.oms.store.path(t.trade_id)
    d = json.loads(f.read_text())
    d.pop("own_flatten_at", None)
    f.write_text(json.dumps(d))
    r.restart()
    assert r.oms.trades[t.trade_id].own_flatten_at == ""
