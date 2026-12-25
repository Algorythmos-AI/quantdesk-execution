"""Scenes of the general review of the lost-orders part. Each prints one LG line; none asserts. `fix`: with the
reviewer's proposed fix patched in."""
from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import replace
from typing import Any

import httpx
import pytest

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.gateway import Gateway
from quantdesk_execution.oms.manager import OMS
from unit.test_closed_trade_leaves_nothing import _arrives_and_fills, _left, _lost
from unit.test_t1_t2_exit_and_restart import exit_intent, next_process, opened, option_entry, polls, sells_sent
from unit.test_told_by_the_list import _told
from unit.test_two_stops import Watched, resting


def _fix(mp: Any) -> None:
    heard, view = OMS._heard, Gateway._closing_view

    def _heard(self: Any, cid: str, there: bool) -> None:
        heard(self, cid, there)
        if there:
            self._gone_views.pop(cid, None)

    def _closing_view(self: Any) -> None:
        if self._may_close() or not self.oms.active() or self._within(getattr(self, "_closing_tried", None), 10.0):
            return
        self._closing_tried = self.monotonic()
        view(self)

    mp.setattr(OMS, "_heard", _heard)
    mp.setattr(Gateway, "_closing_view", _closing_view)


def _rig(tmp: Any, qty: int = 1) -> tuple[Rig, Any]:
    r = Rig(tmp)
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    return r, option_entry(r, qty)


def _wire(net: RealReads, answer: Any) -> None:
    net.real._c = httpx.Client(base_url=net.real.base, transport=httpx.MockTransport(answer))
    net.r.b.closing_reads = net.real.closing_reads  # type: ignore[method-assign]


@pytest.mark.parametrize("fix", [False, True])
def test_gone_views_then_one_dead_lookup(tmp_path: Any, monkeypatch: Any, fix: bool) -> None:
    """One lot. For 40 s the lists leave its stop out and call the lot free, while the stop's own lookup says at every
    poll that it rests. Then its lookups fail for two polls."""
    if fix:
        _fix(monkeypatch)
    r, t = _rig(tmp_path)
    polls(r, 4)
    net, w, own = RealReads(r), Watched(r, True), t.stop_broker_id
    plain = r.b.positions
    r.b.positions = lambda: [replace(p, qty_available=p.qty) for p in plain()]  # type: ignore[method-assign]
    net.change = lambda k, key, body: [x for x in body if x["id"] != own] if k == "open" else body
    polls(r, 40, every=2.0)
    said = len([c for c in net.calls if c[1:] == ("id", own)])
    net.dead = lambda k, key: k in ("id", "cid")
    polls(r, 4, every=2.0)
    print(f"LG gone_views fix={fix}: lookups answered 'rests' {said}; stops sent after the first dead one {w.tries}; resting {resting(r)}; lots held 1")


@pytest.mark.parametrize("fix", [False, True])
@pytest.mark.parametrize("dead", ["positions", "open", "none"])
def test_closing_view_one_read_dead(tmp_path: Any, monkeypatch: Any, dead: str, fix: bool) -> None:
    """Routine calls used up; one of the two reads is dead for 60 s; then it answers and an exit is asked."""
    if fix:
        _fix(monkeypatch)
    r, t = _rig(tmp_path, 2)
    raw, net = r.b.positions, RealReads(r)
    inner, until, asked = net._answer, [r.clock()], Counter[str]()

    def answer(q: httpx.Request) -> httpx.Response:
        kind = "positions" if q.url.path == "/v2/positions" else "open" if q.url.params.get("status") == "open" else "other"
        asked[kind] += 1
        if kind == dead and r.clock() < until[0]:
            return httpx.Response(504)
        if kind == "positions":
            return httpx.Response(200, json=[{"symbol": p.symbol, "qty": str(p.qty), "qty_available": str(p.qty_available), "avg_entry_price": "2", "current_price": "2", "side": "long", "asset_class": "us_option"} for p in raw()])
        return inner(q)

    _wire(net, answer)

    def fill() -> None:
        while net.budget.room(1, protective=False) and net.budget.used() < 100:
            net.budget.take()

    fill()
    r.clock.on_sleep.append(fill)
    r.clock.sleep(61)
    until[0] = r.clock() + dt.timedelta(seconds=60)
    asked.clear()
    polls(r, 60, every=2.0)
    used, seen = net.budget.used("protect"), dict(asked)
    r.fill_sells_when_sleeping(OCC)
    doc, at, first = exit_intent(r, qty=2), r.clock(), None
    while (r.clock() - at).total_seconds() < 150 and r.b.held_qty(OCC):
        res = r.submit(doc)
        first = first or tuple(res.codes)
        polls(r, 2, every=2.0)
    print(f"LG closing_view dead={dead} fix={fix}: asked in 60 s {seen}; protective calls used {used} of 20; the exit first answered {first}, flat after {(r.clock() - at).total_seconds()} s")


@pytest.mark.parametrize("fix", [False, True])
def test_429(tmp_path: Any, monkeypatch: Any, fix: bool) -> None:
    if fix:
        _fix(monkeypatch)
    r, t = _rig(tmp_path, 2)
    net, hits = RealReads(r), Counter[str]()

    def answer(q: httpx.Request) -> httpx.Response:
        hits[q.url.path if not q.url.path.startswith("/v2/orders/") else "one order"] += 1
        return httpx.Response(429, headers={"Retry-After": "60"})

    _wire(net, answer)
    polls(r, 120, every=2.0)
    print(f"LG 429 fix={fix}: requests in 120 s while every answer is 429, Retry-After 60: {sum(hits.values())} {dict(hits)}")


@pytest.mark.parametrize("restart", [False, True])
def test_told_end_restart(tmp_path: Any, restart: bool) -> None:
    r, t, net = _told(tmp_path, True)
    if restart:
        r.clock.sleep(121)
        next_process(r)
        t = r.oms.trades[t.trade_id]
    net.dead = lambda k, key: False
    n, sell = len(net.calls), sells_sent(r)[0]
    took = polls(r, 300, every=2.0, until=lambda: t.state == "closed")
    asked = len([c for c in net.calls[n:] if c[2] == sell.id])
    print(f"LG told_end restart={restart}: after {took} s {t.state}, trade holds {t.held}, account {r.b.held_qty(OCC)}, sell read {asked} times, pages {sorted(set(r.pages))}")


@pytest.mark.parametrize("restart", [False, True])
def test_cancel_out(tmp_path: Any, restart: bool) -> None:
    """The cancel of the stop is pending at the broker and stays so; nobody asks the exit again."""
    r, t = opened(tmp_path)
    RealReads(r)
    r.b.slow_cancel = True
    r.submit(exit_intent(r))
    r.b.orders[t.stop_broker_id].status = "pending_cancel"
    r.pages.clear()
    if restart:
        r.clock.sleep(121)
        next_process(r)
    polls(r, 170, every=2.0)
    print(f"LG cancel_out restart={restart}: NO_STOP paged {'NO_STOP_ORDER_UNKNOWN_T1' in r.pages}; pages {sorted(set(r.pages))}")


def test_follow_cancel_raises(tmp_path: Any) -> None:
    """No view; following a cancel meets an answer the adapter cannot parse."""
    r, t = opened(tmp_path)
    net = RealReads(r)
    r.b.slow_cancel = True
    r.submit(exit_intent(r))
    own = t.stop_broker_id

    def dead(*a: Any, **k: Any) -> Any:
        raise TransportError("timeout")

    r.b.account = dead  # type: ignore[method-assign]
    net.change = lambda k, key, body: body | {"qty": "not a number"} if k == "id" and key == own else body
    out = "every poll ended as it should"
    try:
        polls(r, 40, every=2.0)
    except Exception as e:  # noqa: BLE001
        out = f"the poll ended with {type(e).__name__}: {e}"
    print("LG follow_cancel:", out)


def test_order_left_page_time(tmp_path: Any) -> None:
    r, t, _, req = _lost(tmp_path)

    def cancel(oid: str, **kw: Any) -> None:
        raise TransportError("timeout")

    r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    _arrives_and_fills(r, req)
    polls(r, 100, every=2.0, until=lambda: t.state == "closed")
    took = polls(r, 120, every=1.0, until=lambda: any(p.startswith("ORDER_LEFT") for p in r.pages))
    print(f"LG order_left: closed with {[x.type for x in _left(r)]} left; paged after {took} s; pages {sorted(set(r.pages))}")


def test_stock_leg_404(tmp_path: Any) -> None:
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered(qty=10)
    own, oo, get = t.stop_broker_id, r.b.open_orders, r.b.get
    r.b.open_orders = lambda: [x for x in oo() if x.id != own]  # type: ignore[method-assign]
    r.b.get = lambda i, **k: None if i == own else get(i, **k)  # type: ignore[method-assign]
    polls(r, 20, every=2.0)
    print(f"LG stock_404: {[(x.type, x.status, x.qty) for x in r.b.orders.values() if x.side == 'sell']} pages {sorted(set(r.pages))}")
