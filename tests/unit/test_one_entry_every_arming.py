"""One entry a New York day, of one contract, whoever armed: the limit is in the gateway's own entry path, so it needs no
automatic arming and no chain. While it holds, an entry is refused when a trade file of the day exists, when a trade is
open from any day, when the broker shows a position or a working buy, and when any of these cannot be read. The owner's
file, after a clean first night, lifts it for both kinds of arming. It never touches a sale, a stop or a kill.

Every arming here is made with the limit in force (`Rig.arm(lift_one_entry=False)`), unless the test is about lifting it."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.clock import ET

from doubles.rig import Rig
from quantdesk_execution import jobs
from quantdesk_execution.auto_arm import first_night
from quantdesk_execution.broker.base import OrderRows, PositionRows
from quantdesk_execution.oms.trades import ACTIVE, Trade
from quantdesk_execution.types import AssetClass, OrderRequest, Position
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import taken_and_confirmed

ONE_ENTRY = "AUTO_FIRST_NIGHT_ONE_ENTRY"


# ---- helpers ---------------------------------------------------------------------------------------------------------
def by_hand(r: Rig, **over: Any) -> None:
    """The owner's arming, issued now, with the limit in force."""
    env = "paper" if isinstance(r, proto.AutoRig) else "live"
    r.arm(lift_one_entry=False, env=env, issued_at=r.clock().isoformat(), **over)
    assert r.gw.armed() and r.gw.arming is not None and r.gw.arming.actor == "owner", r.gw.arm_refused
    assert first_night.capped(r.data, r.gw.ny_date())


def armed(tmp: Path, **over: Any) -> Rig:
    r = Rig(tmp)
    by_hand(r, **over)
    return r


def ask(r: Rig, symbol: str = "XYZ", **kw: Any) -> Any:
    r.beat()
    r.quotes.set(symbol, "19.99", "20.01")
    return r.submit(r.intent(symbol=symbol, **kw))


def buys(r: Rig) -> list[Any]:
    return [x for x in r.b.orders.values() if x.side == "buy"]


def polls(r: Rig, n: int = 3) -> None:
    for _ in range(n):
        r.clock.sleep(5)
        r.beat()
        r.gw.poll()


def refused_and_nothing_sent(r: Rig, **kw: Any) -> None:
    before = len(buys(r))
    res = ask(r, **kw)
    assert res.status == "refused" and res.codes == [ONE_ENTRY], res
    assert len(buys(r)) == before


def sold(r: Rig, qty: int = 1) -> None:
    """The open trade in ABC is sold by the engine's exit."""
    r.fill_sells_when_sleeping("ABC")
    res = r.submit(r.intent("exit", qty=qty, limit=19.99, stop=None, reason="OUT"))
    assert res.status == "accepted", res.codes
    polls(r)
    assert r.b.held_qty("ABC") == 0 and r.oms.active() == []


# ---- a second entry --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("restart", [False, True])
def test_one_entry_an_entry_under_the_automatic_arming_counts_for_the_owners_arming(
    tmp_path: Path, restart: bool
) -> None:
    r = proto.rig(tmp_path)
    taken_and_confirmed(r)
    _doc, t = r.entered(qty=1)
    r.arm_record = None  # the owner disarms at the console
    r.gw.poll()
    assert not r.gw.armed()
    if restart:
        r.restart()
        r.verify_pager()
        polls(r)
    proto.later(r, 5)
    by_hand(r, max_positions=2)
    assert t.held == 1
    refused_and_nothing_sent(r)


def test_one_entry_the_owners_arming_sends_one_contract(tmp_path: Path) -> None:
    r = armed(tmp_path)
    res = ask(r, "ABC", qty=10)
    assert res.status == "accepted" and res.detail["qty"] == 1, res
    assert [x.qty for x in buys(r)] == [1]


def test_one_entry_the_days_entry_counts_after_it_was_sold(tmp_path: Path) -> None:
    """Not one at a time: nothing is open, nothing is held, nothing works at the broker, and the day is used."""
    r = armed(tmp_path)
    r.entered(qty=1)
    sold(r)
    refused_and_nothing_sent(r)


def test_one_entry_an_entry_that_never_filled_counts(tmp_path: Path) -> None:
    r = armed(tmp_path, max_positions=1)
    doc, _t = r.entered(qty=1, fill=False)
    refused_and_nothing_sent(r)
    assert r.submit(r.intent("cancel", target=doc["intent_id"])).status == "accepted"
    polls(r)
    assert r.oms.active() == [] and r.b.working("ABC") == []  # withdrawn: only its trade file is left
    refused_and_nothing_sent(r)


@pytest.mark.parametrize("state", ACTIVE)
def test_one_entry_a_trade_still_open_from_an_earlier_day_counts(tmp_path: Path, state: str) -> None:
    """Four positions are allowed, today has no trade file and the broker shows nothing: only the trade says it is open.
    (One that holds lots after its day's close also trips a standing latch, which refuses the arming itself.)"""
    r = armed(tmp_path)
    day = r.gw.ny_date() - dt.timedelta(days=1)
    t = Trade(
        trade_id=r.intent(day=day)["intent_id"],
        engine="gap_hunter",
        asset_class=AssetClass.STOCK,
        symbol="ABC",
        underlying="ABC",
        date=day.isoformat(),
        qty=1,
        entry_cid="an-earlier-day",
        entry_limit=Decimal("20"),
        stop_price=Decimal("19"),
        stop_limit=None,
        ttl_s=60,
        entry_sent_at=(r.clock() - dt.timedelta(days=1)).isoformat(),
        state=state,
    )
    r.oms.trades[t.trade_id] = t
    r.oms.save(t)
    assert first_night.entries_today(r.data / "trades", r.gw.ny_date(), r.engines) == 0
    refused_and_nothing_sent(r)


# ---- what the broker shows -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("quantity", ["1", "0.4"])
def test_one_entry_any_position_at_the_broker_counts(
    tmp_path: Path, quantity: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path)
    q = Decimal(quantity)
    row = Position("QQQ", int(q), int(q), Decimal("20"), AssetClass.STOCK, Decimal("20"), broker_qty=q)
    monkeypatch.setattr(r.b, "positions", lambda: [row])
    refused_and_nothing_sent(r)


def test_one_entry_any_working_buy_at_the_broker_counts(tmp_path: Path) -> None:
    r = armed(tmp_path)
    r.b.place(OrderRequest("not-ours", "QQQ", "buy", 1, "limit", "day", AssetClass.STOCK, limit_price=Decimal("5")))
    refused_and_nothing_sent(r)


# ---- what cannot be read ---------------------------------------------------------------------------------------------
def test_one_entry_a_trades_folder_that_cannot_be_listed_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path)
    trades = r.data / "trades"
    trades.mkdir(exist_ok=True)
    real = Path.iterdir

    def iterdir(p: Path) -> Any:
        if p == trades:
            raise PermissionError(13, "Permission denied")
        return real(p)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    refused_and_nothing_sent(r)


@pytest.mark.parametrize("answer", ["orders", "positions"])
def test_one_entry_a_broker_row_that_says_nothing_refuses(
    tmp_path: Path, answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = armed(tmp_path)
    orders, positions = OrderRows(), PositionRows()
    (orders if answer == "orders" else positions).malformed = 1
    monkeypatch.setattr(r.b, "open_orders", lambda: orders)
    monkeypatch.setattr(r.b, "positions", lambda: positions)
    refused_and_nothing_sent(r)


# ---- what is never held by it ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("what", ["exit", "flatten", "raised_stop", "kill"])
def test_one_entry_never_holds_a_sale_a_stop_or_a_kill(tmp_path: Path, what: str) -> None:
    """The limit is used up and the trade is open: each of them goes through as ever."""
    r = armed(tmp_path)
    _doc, t = r.entered(qty=1)
    refused_and_nothing_sent(r)
    if what == "raised_stop":
        res = r.submit(r.intent("protect", qty=1, stop=19.5, reason="TRAIL"))
        assert res.status == "accepted", res.codes
        polls(r)
        assert [(x.qty, x.stop) for x in r.b.resting_stops("ABC")] == [(1, Decimal("19.5"))]
        assert t.held == 1
        refused_and_nothing_sent(r)
        return
    r.fill_sells_when_sleeping("ABC")
    if what == "kill":
        r.kill(3)
        polls(r)
    else:
        terms: dict[str, Any] = {"limit": 19.99} if what == "exit" else {"limit": None, "otype": "market"}
        res = r.submit(r.intent(what, qty=1, stop=None, reason="OUT", **terms))
        assert res.status == "accepted", res.codes
        polls(r)
    assert r.b.held_qty("ABC") == 0 and r.oms.active() == [] and r.b.working("ABC") == []


def test_one_entry_an_ordinary_day_armed_by_hand_ends_flat_and_reconciled(tmp_path: Path) -> None:
    """The whole day with the limit in force: armed, one contract bought, its stop resting, sold, the end of the day."""
    r = armed(tmp_path)
    _doc, t = r.entered()
    assert t.held == t.qty == 1 and sum(x.qty for x in r.b.resting_stops("ABC")) == 1
    sold(r)
    r.clock.t = r.clock().astimezone(ET).replace(hour=16, minute=45, second=0)
    assert jobs.eod_reconcile(r.gw, r.b, r.data) == jobs.OK, r.pages


# ---- lifting it ------------------------------------------------------------------------------------------------------
def test_one_entry_the_owners_file_after_a_clean_night_lifts_it_for_the_owners_arming_too(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(lift_one_entry=True)
    _doc, t = r.entered(qty=10)
    assert t.held == 10
    sold(r, qty=10)
    res = ask(r, qty=10)
    assert res.status == "accepted" and res.detail["qty"] == 10, res


@pytest.mark.parametrize("missing", ["the_file", "the_clean_night"])
def test_one_entry_half_of_what_lifts_it_lifts_nothing(tmp_path: Path, missing: str) -> None:
    r = Rig(tmp_path)
    r.arm(lift_one_entry=True)
    (r.data / "policy" / first_night.CAP_FILE if missing == "the_file" else r.data / first_night.FILE).unlink()
    _doc, t = r.entered(qty=10)
    assert t.held == 1
    refused_and_nothing_sent(r)
