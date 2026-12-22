"""Release #37's condition: every option order says whether it opens or closes (Alpaca's `position_intent`).

The desk holds long options only. Every option sell (the protective stop, an exit, a flatten, the last-resort market
sell) closes a long and carries `sell_to_close`; every option buy opens one and carries `buy_to_open`. With
`sell_to_close`, a sell beyond what is held cannot be read by the broker as opening a short. Whether Alpaca then
refuses a second sell-stop beyond `qty_available` is the live canary's to show; these tests pin what is sent.
Stock orders carry no intent.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.alpaca import order_body
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.outbox.store import request_from_json, request_json
from quantdesk_execution.protect.orders import sell_request, stop_request
from quantdesk_execution.runtime import page_priority
from quantdesk_execution.types import AssetClass, OrderRequest, StopLoss

KEY = SecretStr("k")  # a test value: the mock transport answers every request


def _wire_body(req: OrderRequest) -> dict[str, Any]:
    """The JSON the live adapter puts on the wire for `req` (a mock transport answers)."""
    bodies: list[dict[str, Any]] = []

    def h(r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content)
        bodies.append(body)
        return httpx.Response(
            200,
            json={
                "id": "o1",
                "client_order_id": body["client_order_id"],
                "symbol": body["symbol"],
                "side": body["side"],
                "qty": body["qty"],
                "filled_qty": "0",
                "type": body["type"],
                "limit_price": body.get("limit_price"),
                "stop_price": body.get("stop_price"),
                "time_in_force": body["time_in_force"],
                "status": "new",
            },
        )

    b = verified_adapter(KEY, KEY, Environment.LIVE, transport=httpx.MockTransport(h), sleep=lambda s: None)
    b.place(req)
    assert len(bodies) == 1
    return bodies[0]


OPTION_SELLS = {
    "stop": stop_request("s1", OCC, 1, AssetClass.OPTION, Decimal("1.50"), None),
    "stop_limit": stop_request("s2", OCC, 1, AssetClass.OPTION, Decimal("1.50"), Decimal("1.40")),
    "collared_limit": sell_request("x1", OCC, 1, AssetClass.OPTION, Decimal("1.90")),
    "market": sell_request("x2", OCC, 1, AssetClass.OPTION, None, "market"),
}


@pytest.mark.parametrize("kind", sorted(OPTION_SELLS))
def test_r37_every_option_sell_goes_out_as_sell_to_close(kind: str) -> None:
    assert _wire_body(OPTION_SELLS[kind])["position_intent"] == "sell_to_close"


def test_r37_an_option_buy_goes_out_as_buy_to_open() -> None:
    req = OrderRequest("e1", OCC, "buy", 1, "limit", "day", AssetClass.OPTION, limit_price=Decimal("2.00"))
    assert _wire_body(req)["position_intent"] == "buy_to_open"


def test_r37_a_stock_order_carries_no_position_intent() -> None:
    buy = OrderRequest(
        "e2",
        "ABC",
        "buy",
        1,
        "limit",
        "day",
        AssetClass.STOCK,
        limit_price=Decimal("20"),
        stop_loss=StopLoss(Decimal("19")),
    )
    assert "position_intent" not in order_body(buy)
    assert "position_intent" not in order_body(stop_request("s3", "ABC", 1, AssetClass.STOCK, Decimal("19"), None))
    assert "position_intent" not in order_body(sell_request("x3", "ABC", 1, AssetClass.STOCK, Decimal("20")))


def test_r37_the_gateway_s_option_entry_stop_and_flatten_all_say_open_or_close(tmp_path: Path) -> None:
    """Through the gateway: the entry, the resting stop after the fill and the kill 3 flatten are each sent with
    their intent (every option request the gateway places, read as the adapter would send it)."""
    r = Rig(tmp_path)
    placed: list[OrderRequest] = []
    r.b.on_place.append(placed.append)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()

    def fill_sells() -> None:
        for x in r.b.working(OCC):
            if x.type == "limit" and x.side == "sell":
                r.b.fill(x.id, str(x.limit))

    r.clock.on_sleep.append(fill_sells)
    r.kill(3)
    r.gw.poll()
    assert t.state == "closed"
    kinds = {(q.side, q.type) for q in placed}
    assert {("buy", "limit"), ("sell", "stop"), ("sell", "limit")} <= kinds
    for q in placed:
        assert q.asset_class is AssetClass.OPTION
        want = "sell_to_close" if q.side == "sell" else "buy_to_open"
        assert order_body(q)["position_intent"] == want, (q.side, q.type)


# ---- a close the broker refuses over its intent is paged, never dropped ----------------------------------------
MISMATCH = "position intent mismatch, inferred: sell_to_open, specified: sell_to_close"  # Alpaca's documented text


def _option_held(tmp_path: Path) -> tuple[Rig, Any]:
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    return r, t


def test_r37_a_protective_stop_refused_over_its_intent_is_paged_urgent_and_the_contract_closed(tmp_path: Path) -> None:
    """A 4xx on the option stop, whatever its text (here Alpaca's intent mismatch): the stop is tried again, then the
    gateway gives up, pages PROTECT_FAILED_CLOSING at priority 5 and closes the contract with a collared sell."""
    r, t = _option_held(tmp_path)
    real = r.b.place

    def refuse_stops(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type in ("stop", "stop_limit"):
            raise BrokerRejected(422, MISMATCH)
        return real(req)

    r.b.place = refuse_stops  # type: ignore[method-assign]

    def fill_sells() -> None:
        for x in r.b.working(OCC):
            if x.type == "limit" and x.side == "sell":
                r.b.fill(x.id, str(x.limit))

    r.clock.on_sleep.append(fill_sells)
    for _ in range(6):
        r.gw.poll()
    assert "PROTECT_FAILED_CLOSING" in r.pages and page_priority("PROTECT_FAILED_CLOSING_T1") == 5
    assert t.state == "closed" and r.b.held_qty(OCC) == 0


def test_r37_exit_sells_refused_over_their_intent_are_journaled_paged_urgent_and_the_stop_kept(tmp_path: Path) -> None:
    """A 4xx on an option exit sell is journaled as EXIT_REFUSED_BY_BROKER with its code (BROKER_REJECTED_422; the
    broker's text is never written), the stop is kept, and the third refusal pages SELL_REFUSED_REPEATEDLY at
    priority 5, once: never a silent drop."""
    r, t = _option_held(tmp_path)
    r.gw.poll()
    assert r.b.resting_stops(OCC)
    real = r.b.place

    def refuse_limit_sells(req: OrderRequest) -> Any:
        if req.side == "sell" and req.type == "limit":
            raise BrokerRejected(422, MISMATCH)
        return real(req)

    r.b.place = refuse_limit_sells  # type: ignore[method-assign]
    for i in range(5):
        doc = r.intent(
            "exit", engine="options_clone", option=True, qty=1, limit=1.9 - i / 100, stop=None, reason=f"X{i}"
        )
        r.submit(doc)
    refused = [n for n in t.notes if n[1:2] == ["EXIT_REFUSED_BY_BROKER"]]
    assert len(refused) == 3 and all(n[2] == "BROKER_REJECTED_422" for n in refused)
    assert t.sell_blocked and r.pages.count("SELL_REFUSED_REPEATEDLY") == 1
    assert page_priority("SELL_REFUSED_REPEATEDLY_T1") == 5
    assert r.b.resting_stops(OCC)  # protected throughout


def test_r37_every_option_sell_refused_leaves_a_bare_position_paged_urgent_twice(tmp_path: Path) -> None:
    """Every option sell refused over its intent (stop, stop-limit, collared sell): protection is given up
    (PROTECT_FAILED_CLOSING, priority 5), the give-up's flatten sells are refused too and count toward
    SELL_REFUSED_REPEATEDLY (priority 5, once), and the contract stays held with no stop: the owner hears of a bare
    position twice, never silently."""
    r, t = _option_held(tmp_path)
    real = r.b.place

    def refuse_sells(req: OrderRequest) -> Any:
        if req.side == "sell":
            raise BrokerRejected(422, MISMATCH)
        return real(req)

    r.b.place = refuse_sells  # type: ignore[method-assign]
    for _ in range(8):
        r.gw.poll()
        r.clock.sleep(61)  # past GIVE_UP_EVERY: one collared close a minute
    assert "PROTECT_FAILED_CLOSING" in r.pages and page_priority("PROTECT_FAILED_CLOSING_T1") == 5
    assert r.pages.count("SELL_REFUSED_REPEATEDLY") == 1 and page_priority("SELL_REFUSED_REPEATEDLY_T1") == 5
    assert t.sell_blocked and t.sell_refusals >= 3
    assert any(n[1] == "EXIT_REFUSED_BY_BROKER" for n in t.notes)
    assert r.b.held_qty(OCC) == 1 and not r.b.resting_stops(OCC)  # bare: held, nothing resting


def test_r37_every_sent_record_journals_the_intent_the_broker_was_sent(tmp_path: Path) -> None:
    """Evidence, not inference: each order's `sent` record carries the `position_intent` its broker body carried
    (the option entry `buy_to_open`, its stop and the flatten's sells `sell_to_close`; a stock order none)."""
    r, _ = _option_held(tmp_path)
    r.gw.poll()

    def fill_sells() -> None:
        for x in r.b.working(OCC):
            if x.type == "limit" and x.side == "sell":
                r.b.fill(x.id, str(x.limit))

    r.clock.on_sleep.append(fill_sells)
    r.kill(3)
    r.gw.poll()
    sent = [json.loads(x["raw"]) for x in r.journal.records() if x.get("event") == "sent"]
    options = [s for s in sent if s["asset_class"] == "option"]
    assert {s["side"] for s in options} == {"buy", "sell"} and len(options) >= 3
    for s in options:
        req = request_from_json(json.dumps(s))[1]
        assert s["position_intent"] == order_body(req)["position_intent"]
        assert s["position_intent"] == ("sell_to_close" if s["side"] == "sell" else "buy_to_open")
    stock = OrderRequest("qd-x", "ABC", "buy", 1, "limit", "day", AssetClass.STOCK, Decimal("20"))
    assert json.loads(request_json("entry", stock))["position_intent"] is None and "position_intent" not in order_body(
        stock
    )
