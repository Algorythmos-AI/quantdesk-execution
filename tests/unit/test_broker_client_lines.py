"""The broker client and its lines through the proxy. The adapter and the library are the real ones; the proxy and the
broker behind it are made up, over a pair of local sockets: no network."""

from __future__ import annotations

import contextlib
import gc
import json
import os
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import certifi
import httpcore
import httpx
import pytest
from httpcore._backends.sync import SyncBackend, SyncStream
from pydantic import SecretStr
from quantdesk_core.config import Environment, Host, base_url_for

from doubles.adapter import verified_adapter
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.types import AssetClass, OrderRequest

HOST = httpx.URL(base_url_for(Environment.PAPER, Host.TRADING)).host
STOP = OrderRequest("qd-s1", "ABC", "sell", 1, "stop", "day", AssetClass.STOCK, stop_price=Decimal("9.50"))
ORDERS = "/v2/orders"
PROXY = ("proxy", 3128)
URL = "http://proxy:3128"
FAILS = {
    "break": "ConnectError",
    "stall": "ConnectTimeout",
    "refuse": "ProxyError",
    "silent": "ReadTimeout",
    "cut": "ReadError",
}


@pytest.fixture(scope="session")
def cert(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    d = tmp_path_factory.mktemp("cert")
    c, k = d / "c.pem", d / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", str(k), "-out", str(c),
         "-subj", f"/CN={HOST}", "-addext", f"subjectAltName=DNS:{HOST}"],
        check=True, capture_output=True,
    )  # fmt: skip
    return c, k


class Way:
    """The proxy and, behind it, the broker. `mode`: what happens once a line is asked for."""

    def __init__(self, cert: tuple[Path, Path]) -> None:
        self.mode, self.lines, self.asked = "well", 0, list[tuple[str, str]]()
        self.go = threading.Event()  # what `held` answers wait for
        self.go.set()
        self.held: tuple[str, ...] = ()
        self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._tls.load_cert_chain(*map(str, cert))
        self.to: set[tuple[str, int]] = set()  # every address the client opened a line to
        self.modes: dict[str, str] = {}  # for one thread's lines, by its name

    def open_line(self, host: str, port: int, **_k: object) -> SyncStream:
        self.to.add((host, port))
        ours, far = socket.socketpair()
        mode = self.modes.get(threading.current_thread().name, self.mode)
        threading.Thread(target=self._one, args=(far, mode), daemon=True).start()
        return SyncStream(ours)

    @staticmethod
    def _head(c: socket.socket, start: bytes = b"") -> bytes:
        got = b""
        while b"\r\n\r\n" not in got:
            more = c.recv(4096)
            if not more:
                raise OSError("closed")
            got += more
            if not got.startswith(start):
                return b""
        return got

    def _one(self, c: socket.socket, mode: str) -> None:
        with c, contextlib.suppress(Exception):  # the client's side is what is tested
            if not self._head(c, b"CONNECT "):
                return
            self.lines += 1
            if mode == "refuse":
                c.sendall(b"HTTP/1.1 503 no\r\nContent-Length: 0\r\n\r\n")
                return
            c.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            if mode in ("break", "stall"):
                c.recv(65536)
                if mode == "stall":
                    c.recv(65536)  # until the client gives up
                return
            with self._tls.wrap_socket(c, server_side=True) as t:
                while True:
                    self._answer(t, self._head(t), mode)

    def _answer(self, t: ssl.SSLSocket, got: bytes, mode: str) -> None:
        head, _, body = got.partition(b"\r\n\r\n")
        method, path, _ = head.split(b"\r\n")[0].decode().split(" ", 2)
        size = next((int(x.split(b":")[1]) for x in head.split(b"\r\n") if x.lower().startswith(b"content-length")), 0)
        while len(body) < size:
            body += t.recv(4096)
        what = (method, path.partition("?")[0])
        self.asked.append(what)
        if mode == "silent":
            self._head(t)  # no answer: until the client gives up
        if mode == "cut":
            t.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n[")
            raise OSError("cut")
        if what[1] in self.held:
            self.go.wait(20)
        out: Any = []
        if method == "POST":
            out = {"id": "b1", "status": "new", "filled_qty": "0", **json.loads(body)}
        elif what[1] == "/v2/clock":
            out = {"timestamp": "2027-01-04T10:00:00-05:00", "is_open": True}
        raw = json.dumps(out).encode()
        t.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(raw) + raw)


@pytest.fixture
def way(cert: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> Iterator[Way]:
    w = Way(cert)
    monkeypatch.setattr(SyncBackend, "connect_tcp", w.open_line)
    monkeypatch.setattr(certifi, "where", lambda: str(cert[0]))
    yield w
    w.go.set()
    assert w.to <= {PROXY}, "a line went past the proxy"


class Desk:
    """The real adapter with a clock of its own: a minute passes between two questions, so neither a pause nor the count
    of calls holds one back."""

    def __init__(self, way: Way) -> None:
        self.way, self.now = way, 1000.0
        k = SecretStr("k")
        self.b = verified_adapter(k, k, Environment.PAPER, proxy=URL, monotonic=lambda: self.now)

    @property
    def pool(self) -> Any:
        return next(iter(self.b._c._mounts.values()))._pool  # type: ignore[union-attr]

    def order(self) -> str:
        return self.b.place(STOP).id

    def fail(self, mode: str, n: int, ask: Callable[[], object] | None = None) -> set[str]:
        self.way.mode, said = mode, set()
        for _ in range(n):
            self.now += 61
            with pytest.raises(TransportError) as e:
                (ask or self.b.open_orders)()
            said.add(str(e.value))
            assert "PoolTimeout" not in said, "none of the client's lines is free"
        self.way.mode = "well"
        self.now += 61
        return said


@pytest.fixture
def desk(way: Way) -> Iterator[Desk]:
    d = Desk(way)
    yield d
    way.go.set()
    d.b.close()


def _found(kind: type) -> int:
    gc.collect()
    return sum(isinstance(x, kind) for x in gc.get_objects())


def _until(seen: Callable[[], bool]) -> None:
    end = time.monotonic() + 5
    while not seen() and time.monotonic() < end:
        time.sleep(0.01)
    assert seen()


def test_client_lines_after_a_bad_time_the_next_read_and_the_next_order_go_out_once(desk: Desk, way: Way) -> None:
    desk.fail("break", 100)
    assert way.asked == []
    assert desk.b.open_orders() == []
    assert desk.order() == "b1"
    assert way.asked == [("GET", ORDERS), ("POST", ORDERS)]


def test_client_lines_the_same_when_each_was_given_up_after_its_time(desk: Desk, way: Way) -> None:
    short = httpx.Timeout(2.0, connect=0.05)  # the adapter's own limit would take five minutes
    way.mode = "stall"
    for _ in range(100):
        with pytest.raises(httpx.ConnectTimeout):
            desk.b._c.get(ORDERS, timeout=short)
    way.mode = "well"
    assert desk.b.open_orders() == []
    assert desk.order() == "b1"
    assert way.asked == [("GET", ORDERS), ("POST", ORDERS)]


def test_client_lines_an_order_that_failed_is_not_sent_again_and_the_next_goes_out_once(desk: Desk, way: Way) -> None:
    assert desk.fail("break", 120, desk.order) == {"ConnectError"}
    assert way.asked == []
    assert desk.order() == "b1"
    assert way.asked == [("POST", ORDERS)]


def test_client_lines_after_a_bad_time_five_questions_share_one_line(desk: Desk, way: Way) -> None:
    desk.fail("break", 25)
    before = way.lines
    for _ in range(5):
        assert desk.b.open_orders() == []
    assert way.lines == before + 1


@pytest.mark.parametrize("mode", FAILS)
@pytest.mark.parametrize("what", ["a read", "an order"])
def test_client_lines_none_is_left_behind_and_the_error_is_the_requests_own(
    desk: Desk, way: Way, monkeypatch: pytest.MonkeyPatch, mode: str, what: str
) -> None:
    """What the gateway believes of an order hangs on this error: never sent again, and not known until it is read."""
    real, short = (
        httpx.Client.request,
        httpx.Timeout(0.3 if mode == "silent" else 5.0, connect=0.1 if mode == "stall" else 5.0),
    )
    monkeypatch.setattr(httpx.Client, "request", lambda c, *a, **k: real(c, *a, **{**k, "timeout": short}))
    ask = desk.order if what == "an order" else desk.b.open_orders
    said = desk.fail(mode, 1, ask)
    files = len(os.listdir("/dev/fd"))
    said |= desk.fail(mode, 12, ask)
    assert said == {FAILS[mode]}
    assert len(way.asked) == (13 if mode in ("silent", "cut") else 0)  # each reached the broker once, or never
    assert desk.pool.connections == [] and desk.pool._requests == []
    _until(lambda: len(os.listdir("/dev/fd")) <= files + 1)  # the far end closes its own a moment later


def test_client_lines_their_number_does_not_grow_with_the_failures(desk: Desk) -> None:
    desk.fail("break", 5)
    lines, h11 = _found(httpcore.ConnectionInterface), _found(httpcore.HTTP11Connection)
    desk.fail("break", 300)
    assert _found(httpcore.ConnectionInterface) <= lines and _found(httpcore.HTTP11Connection) <= h11


@pytest.mark.parametrize("held", ["an order", "a question"])
def test_client_lines_a_slow_answer_is_not_cut_by_failures_beside_it(desk: Desk, way: Way, held: str) -> None:
    order = held == "an order"
    what = ("POST", ORDERS) if order else ("GET", "/v2/clock")
    way.held = (what[1],)
    way.go.clear()
    got: list[object] = []
    t = threading.Thread(target=lambda: got.append(desk.order() if order else desk.b.relay("/v2/clock", {})))
    t.start()
    _until(lambda: what in way.asked)
    desk.fail("break", 30, lambda: desk.b.position("ABC"))
    assert got == []
    way.go.set()
    t.join(5)
    assert len(got) == 1 and way.asked.count(what) == 1


def test_client_lines_one_that_opens_is_not_touched_by_a_failure_beside_it(
    desk: Desk, way: Way, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The order's line is between the proxy's answer and its encryption while others fail."""
    real, at, go = ssl.SSLContext.wrap_socket, threading.Event(), threading.Event()

    def wrap(self: ssl.SSLContext, *a: Any, **k: Any) -> ssl.SSLSocket:
        if threading.current_thread().name == "the order":
            at.set()
            go.wait(10)
        return real(self, *a, **k)

    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap)
    got: list[str] = []
    t = threading.Thread(target=lambda: got.append(desk.order()), name="the order")
    t.start()
    assert at.wait(5)
    desk.fail("break", 30, lambda: desk.b.position("ABC"))
    go.set()
    t.join(5)
    assert got == ["b1"] and way.asked == [("POST", ORDERS)]
    assert desk.b.open_orders() == [] and way.lines == 31  # and its line is used again


@pytest.mark.parametrize("first", ["the order", "the question"])
def test_client_lines_two_at_once_one_fails_and_the_order_goes_out_once(desk: Desk, way: Way, first: str) -> None:
    way.modes["the question"] = "break"
    for n in range(1, 101):
        desk.now += 61
        got: list[object] = []

        def order(got: list[object] = got) -> None:
            got.append(desk.order())

        def question(got: list[object] = got) -> None:
            with pytest.raises(TransportError):
                desk.b.position("ABC")
            got.append("failed")

        two = [threading.Thread(target=order, name="the order"), threading.Thread(target=question, name="the question")]
        for t in two if first == "the order" else two[::-1]:
            t.start()
        for t in two:
            t.join(10)
        assert sorted(map(str, got)) == ["b1", "failed"]
        assert way.asked == [("POST", ORDERS)] * n
        for line in desk.pool.connections:
            line.close()  # the next order opens its own line again
        desk.pool._connections.clear()


def test_client_lines_an_error_of_another_kind_leaves_none_behind(
    desk: Desk, way: Way, monkeypatch: pytest.MonkeyPatch
) -> None:
    def wrap(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("not the library's")

    with monkeypatch.context() as m:
        m.setattr(ssl.SSLContext, "wrap_socket", wrap)
        for _ in range(3):
            with pytest.raises(RuntimeError, match="not the library's"):
                desk.b.open_orders()
    assert desk.pool.connections == []
    assert desk.b.open_orders() == []


class Taken(httpcore.ConnectionInterface):
    def __init__(self, error: BaseException, at_close: Exception | None = None) -> None:
        self.error, self.at_close, self.closed = error, at_close, 0

    def handle_request(self, request: httpcore.Request) -> httpcore.Response:
        raise self.error

    def close(self) -> None:
        self.closed += 1
        if self.at_close is not None:
            raise self.at_close


@pytest.mark.parametrize(
    ("error", "at_close", "closed"),
    [
        (httpcore.ConnectionNotAvailable(), None, 0),  # another request has it, and would lose its answer
        (httpcore.ConnectError(), None, 1),
        (KeyboardInterrupt(), None, 1),
        (httpcore.ReadTimeout(), OSError("at the close"), 1),  # the request's own error is told, not this one
    ],
    ids=["taken by another", "failed", "stopped", "its close fails too"],
)
def test_client_lines_only_the_line_of_a_failed_request_is_closed_and_its_error_told(
    error: BaseException, at_close: Exception | None, closed: int
) -> None:
    from quantdesk_execution.broker.lines import Line

    line = Taken(error, at_close)
    with pytest.raises(type(error)) as e:
        Line(line).handle_request(httpcore.Request("GET", "https://broker.test/"))
    assert e.value is error and line.closed == closed


def test_client_lines_the_pinned_library_has_the_place_this_needs(desk: Desk) -> None:
    from quantdesk_execution.broker.lines import Line

    assert (httpx.__version__, httpcore.__version__) == ("0.29.0", "1.0.9"), "read broker/lines.py before a new version"
    assert desk.b.open_orders() == []
    (line,) = desk.pool.connections
    assert isinstance(line, Line)


@pytest.mark.parametrize("name", ["_pool", "create_connection"])
def test_client_lines_without_that_place_the_transport_is_the_librarys_own(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A client that starts and fails as before, never one that cannot start."""
    from quantdesk_execution.broker.lines import ProxyTransport

    real = getattr
    monkeypatch.setattr(
        "quantdesk_execution.broker.lines.getattr",
        lambda o, n, *d: d[0] if n == name else real(o, n, *d),
        raising=False,
    )
    with ProxyTransport(URL) as t:
        assert "create_connection" not in vars(t._pool)


def test_client_lines_the_way_out_and_its_limits_are_the_librarys_own(
    desk: Desk, way: Way, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = httpx.Client(proxy=URL, trust_env=False)
    own: Any = next(iter(client._mounts.values()))
    same = ("_max_connections", "_max_keepalive_connections", "_keepalive_expiry", "_http1", "_http2", "_retries")
    assert [getattr(desk.pool, n) for n in same] == [getattr(own._pool, n) for n in same]
    assert desk.pool._max_connections == 100 and desk.pool._max_keepalive_connections == 20
    assert [p.pattern for p in desk.b._c._mounts] == ["all://"]
    assert desk.pool._ssl_context.verify_mode is ssl.CERT_REQUIRED and desk.pool._ssl_context.check_hostname
    monkeypatch.setenv("SSL_CERT_FILE", "/nowhere")
    other = Desk(way)  # the environment names no other authority (E25)
    assert other.b.open_orders() == [] and way.to == {PROXY}
    other.b.close()
