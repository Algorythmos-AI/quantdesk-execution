"""Chaos: the failures a live gateway meets, each injected at the worst moment."""

from __future__ import annotations

import datetime as dt
import errno
from pathlib import Path

import pytest
from quantdesk_core import ledger

from doubles.rig import Rig
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.broker.stream import TradeUpdate
from quantdesk_execution.outbox.machine import S
from quantdesk_execution.types import AssetClass, OrderRequest


class Crash(BaseException):
    """The process dies (kill -9): nothing after this point runs."""


def test_chaos_a_crash_between_the_outbox_write_and_the_send_never_doubles_or_guesses(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")

    def die(req: OrderRequest) -> None:
        raise Crash

    r.b.on_place.append(die)
    doc = r.intent(ttl=600)
    with pytest.raises(Crash):
        r.submit(doc)
    r.b.on_place.clear()
    r.restart()
    t = r.trade(doc)
    leg = r.outbox.legs[t.entry_cid]
    assert leg.state is S.SENT  # the journal says "sent" and nothing after it
    for _ in range(6):
        r.clock.sleep(30)
        r.beat()
        r.gw.poll()
    assert leg.state is S.ABSENT and t.state == "absent" and r.b.orders == {}
    again = r.submit(doc)  # the engine re-sending it learns the outcome, and nothing is sent again
    assert again.status == "refused" and again.codes == ["NOT_PLACED"] and r.b.orders == {}
    assert r.pages.count("ORDER_OUTCOME_UNKNOWN") == 1 and r.pages.count("RESTARTED_WITH_OPEN_TRADES") == 1


def test_chaos_timeout_then_404_then_a_late_fill_across_a_restart_is_booked_once(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 10_000, True
    doc = r.intent(ttl=600)
    r.submit(doc)
    cid = r.trade(doc).entry_cid
    r.restart()
    rec = r.b.rec(cid)
    rec.lag, rec.hidden = 0, False
    r.b.fill(cid, "20.00")
    r.beat()
    r.gw.poll()
    r.gw.poll()
    t = r.trade(doc)
    assert t.state == "open" and t.filled_qty == 10 and r.b.placed.count(cid) == 1
    assert sum(1 for x in r.journal.records() if x.get("client_order_id") == cid and x.get("event") == "fill") == 1


def test_chaos_a_partial_fill_meets_the_wash_trade_403_and_the_stop_waits_for_the_cancel(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(fill=False)
    r.b.slow_cancel = True
    r.b.fill(t.entry_cid, "20.00", qty=3)
    with pytest.raises(BrokerRejected) as e:  # what a premature stop would meet
        r.b.place(OrderRequest("probe", "ABC", "sell", 3, "stop", "gtc", AssetClass.STOCK, stop_price=t.stop_price))
    assert e.value.status == 403
    r.gw.poll()
    assert not [c for c in r.b.placed if "-p" in c]
    r.b.settle()
    r.gw.poll()
    assert [s.qty for s in r.b.resting_stops("ABC")] == [3]


def test_chaos_the_stream_drops_mid_fill_and_polling_finishes_the_job(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.on_stream_state(True)
    _, t = r.entered(fill=False)
    r.b.fill(t.entry_cid, "20.00", qty=4)
    r.gw.on_trade_update(TradeUpdate("partial_fill", r.b.view(r.b.rec(t.entry_cid)), None, 4, 4, "e1", ""))
    r.gw.on_stream_state(False)  # the socket dies; the rest fills unseen
    r.b.fill(t.entry_cid, "20.00")
    r.gw.poll()
    assert t.state == "open" and t.filled_qty == 10 and r.b.orders[t.stop_broker_id].status == "new"


def test_chaos_a_clock_jump_disarms_and_exits_still_work(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    r.b.clock_skew = dt.timedelta(seconds=5)
    r.clock.sleep(31)  # the broker clock is read every 30 s (E3)
    r.beat()
    r.gw.poll()
    # disarmed, and still managing the position: the armed marker stays until the trade is closed (E5)
    assert "CLOCK_SKEW" in r.gw.disarmed and (r.data / "armed").exists()
    assert r.pages.count("DISARMED_CLOCK_SKEW") == 1
    r.quotes.set("XYZ", "9.99", "10.01")
    assert r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).status == "refused"
    r.fill_sells_when_sleeping("ABC")
    assert r.submit(r.intent("exit", qty=10, limit=19.98, stop=None)).detail["flat"] is True
    r.gw.poll()
    assert not r.gw.oms.active() and not (r.data / "armed").exists()


def test_chaos_a_full_disk_stops_entries_keeps_exits_and_recovers_the_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    real = ledger.append

    def full(path: Path, rec: object) -> str:
        raise ledger.LedgerWriteError(f"write failed (OSError {errno.ENOSPC})")

    monkeypatch.setattr(ledger, "append", full)
    r.quotes.set("XYZ", "9.99", "10.01")
    assert "JOURNAL_FAILURE" in r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).codes
    r.fill_sells_when_sleeping("ABC")
    assert r.submit(r.intent("exit", qty=10, limit=19.98, stop=None)).detail["flat"] is True
    monkeypatch.setattr(ledger, "append", real)
    assert r.journal.try_recover() and ledger.verify_chain(r.journal.path) == []
    assert "JOURNAL_FAILURE" in r.gw.disarmed  # recovery never re-arms: the owner does


def test_chaos_a_429_storm_refuses_entries_and_never_gives_up_on_protection(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.cancel(t.stop_broker_id)
    r.b.rate_limit_places = 3  # three stop sends answered 429 (not placed, but the gateway cannot know that)
    r.quotes.set("XYZ", "9.99", "10.01")
    r.gw.poll()  # the first stop send meets a 429: its outcome is unknown, so entries wait
    assert "OUTCOME_UNKNOWN" in r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5)).codes
    for _ in range(24):
        r.clock.sleep(30)
        r.beat()
        r.gw.poll()
        if r.b.resting_stops("ABC"):
            break
    assert not t.protect_given_up and [s.qty for s in r.b.resting_stops("ABC")] == [10]
    assert len([c for c in r.outbox.legs if "-p" in c]) == 4  # never two stops at once: each 429 resolved first
    assert r.pages.count("ORDER_OUTCOME_UNKNOWN") == 3  # one page for each send whose outcome was not known


def test_chaos_a_halt_during_a_kill_3_flatten_waits_then_closes_with_collars(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.quotes.set("ABC", "19.50", "19.52", halted=True)
    r.kill(3)
    r.gw.poll()
    assert t.state == "open" and r.b.orders[t.stop_broker_id].status == "new"
    r.quotes.set("ABC", "19.40", "19.42")  # resumed
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    assert t.state == "closed" and not [x for x in r.b.orders.values() if x.type == "market"]
