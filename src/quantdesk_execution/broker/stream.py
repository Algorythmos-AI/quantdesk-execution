"""The `trade_updates` stream: order events pushed by the broker (wss host from core config, live only).

Protocol (docs/alpaca-facts.md): connect, send `{"action":"auth","key":..,"secret":..}`, expect the `authorization`
stream with `status: authorized`, send `{"action":"listen","data":{"streams":["trade_updates"]}}`, expect the
`listening` ack naming trade_updates, then read `{"stream":"trade_updates","data":{"event":..,"order":{..},..}}`.
Frames may be text or binary; both are JSON here.

The stream is an accelerator, never the only source of truth. When it is down, `healthy` is False and the gateway
polls every order it is waiting on (the poll fallback); after a reconnect the gateway re-reads every unresolved order
by id, because events sent while disconnected are not replayed. Events are de-duplicated by execution id, and an
event never moves an order backwards (the outbox enforces that). An update whose order does not say its status, its lots
or how many of them filled is dropped as if it never came, and the next poll reads the truth (LO-22).
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final, Protocol

from pydantic import SecretStr
from quantdesk_core.config import Environment, Host, base_url_for

from quantdesk_execution.broker.alpaca import _dec, _int, _ts, parse_order
from quantdesk_execution.types import BrokerOrder

RECV_TIMEOUT_S: Final = 30.0
MAX_BACKOFF_S: Final = 30.0


class StreamError(Exception):
    pass


class Conn(Protocol):
    def send(self, message: str) -> None: ...

    def recv(self, timeout: float | None = None) -> str | bytes: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class TradeUpdate:
    event: str
    order: BrokerOrder
    price: Decimal | None
    qty: int
    position_qty: int | None
    execution_id: str
    at: str


def parse_message(raw: str | bytes) -> list[Mapping[str, Any]]:
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    doc = json.loads(text)
    docs = doc if isinstance(doc, list) else [doc]
    return [d for d in docs if isinstance(d, Mapping)]


def unsaid(order: Mapping[str, Any]) -> list[str]:
    """The names of the fields without which an update is not taken, of those its order does not say. Taken as it is, a
    fill without `filled_qty` ended the entry as filled with nothing, and its lot had no stop."""
    status, qty, filled = order.get("status"), _dec(order.get("qty")), _dec(order.get("filled_qty"))
    said = {
        "status": isinstance(status, str) and status != "",
        "qty": qty is not None and qty > 0,
        "filled_qty": filled is not None and filled >= 0,
    }
    return [name for name, ok in said.items() if not ok]


def parse_update(data: Mapping[str, Any]) -> TradeUpdate | None:
    order = data.get("order")
    if not isinstance(order, Mapping) or not isinstance(data.get("event"), str) or unsaid(order):
        return None
    ts = data.get("timestamp") or data.get("at") or ""
    return TradeUpdate(
        event=str(data["event"]),
        order=parse_order(order),
        price=_dec(data.get("price")),
        qty=_int(data.get("qty")),
        position_qty=_int(data["position_qty"]) if data.get("position_qty") is not None else None,
        execution_id=str(data.get("execution_id") or data.get("event_id") or ""),
        at=str(ts) if _ts(ts) is not None else "",
    )


def ws_connector(proxy: str | None) -> Callable[[str], Conn]:
    """The websocket client through the egress proxy, given explicitly (never taken from the environment)."""

    def connect_(url: str) -> Conn:
        from websockets.sync.client import connect  # imported here: the module stays importable without a socket

        c: Conn = connect(url, open_timeout=10, close_timeout=5, max_size=2**20, proxy=proxy)
        return c

    return connect_


_ws_connect = ws_connector(None)


class TradeUpdatesStream:
    def __init__(
        self,
        key_id: SecretStr,
        secret: SecretStr,
        env: Environment,
        on_update: Callable[[TradeUpdate], None],
        *,
        connect: Callable[[str], Conn] = _ws_connect,
        sleep: Callable[[float], None] = time.sleep,
        on_state: Callable[[bool], None] | None = None,
        log: Callable[..., None] | None = None,
    ) -> None:
        self.url = base_url_for(env, Host.TRADING_STREAM)
        self._key, self._secret = key_id, secret
        self._on_update, self._connect, self._sleep = on_update, connect, sleep
        self._on_state, self._log = on_state, log
        self._seen: dict[str, None] = {}
        self.connected = False
        self.reconnects = self.dropped = 0

    @property
    def healthy(self) -> bool:
        return self.connected

    def _set(self, up: bool) -> None:
        if up != self.connected:
            self.connected = up
            if self._on_state is not None:
                self._on_state(up)

    def _drop(self, order: object) -> None:
        if isinstance(order, Mapping) and (names := unsaid(order)):
            self.dropped += 1
            if self._log is not None:  # the names alone, never what the broker sent
                self._log("stream_update_dropped", unsaid=names)

    def _expect(self, conn: Conn, stream: str) -> Mapping[str, Any]:
        for msg in parse_message(conn.recv(timeout=RECV_TIMEOUT_S)):
            if msg.get("action") == "error":
                raise StreamError("STREAM_ERROR")
            if msg.get("stream") == stream and isinstance(msg.get("data"), Mapping):
                data: Mapping[str, Any] = msg["data"]
                return data
        raise StreamError("STREAM_UNEXPECTED")

    def session(self, stop: threading.Event) -> None:
        """One connection: authenticate, listen, deliver updates until it closes or `stop` is set."""
        conn = self._connect(self.url)
        try:
            conn.send(
                json.dumps(
                    {"action": "auth", "key": self._key.get_secret_value(), "secret": self._secret.get_secret_value()}
                )
            )
            if self._expect(conn, "authorization").get("status") != "authorized":
                raise StreamError("STREAM_UNAUTHORIZED")
            conn.send(json.dumps({"action": "listen", "data": {"streams": ["trade_updates"]}}))
            if "trade_updates" not in (self._expect(conn, "listening").get("streams") or []):
                raise StreamError("STREAM_NOT_LISTENING")
            self._set(True)
            while not stop.is_set():
                try:
                    raw = conn.recv(timeout=RECV_TIMEOUT_S)
                except TimeoutError:
                    continue
                for msg in parse_message(raw):
                    if msg.get("action") == "error":
                        raise StreamError("STREAM_ERROR")
                    if msg.get("stream") != "trade_updates" or not isinstance(msg.get("data"), Mapping):
                        continue
                    u = parse_update(msg["data"])
                    if u is None:  # as if it never came: not even seen, so a whole one with its id is taken
                        self._drop(msg["data"].get("order"))
                        continue
                    key = u.execution_id or f"{u.order.id}:{u.event}:{u.order.filled_qty}:{u.order.status}"
                    if key in self._seen:
                        continue
                    self._seen[key] = None
                    if len(self._seen) > 50_000:
                        self._seen.pop(next(iter(self._seen)))
                    self._on_update(u)
        finally:
            self._set(False)
            try:
                conn.close()
            except Exception:  # noqa: BLE001, S110 — closing a broken socket must not hide why it broke
                pass

    def run(self, stop: threading.Event) -> None:
        """Reconnect for ever with capped exponential backoff, until `stop` is set."""
        backoff = 1.0
        while not stop.is_set():
            try:
                self.session(stop)
                backoff = 1.0
            except Exception:  # noqa: BLE001 — any failure is a reconnect; the poll fallback covers the gap
                self.reconnects += 1
                self._sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_S)
