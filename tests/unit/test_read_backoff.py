"""D5, DB-3: how long the adapter keeps from asking again after a read that failed.

The list of open orders and the read of one order by its id are two questions. In an outage the second is how the
gateway sees that a stop's cancel has landed (risk/database_lost.py): a list that fails must not hold it up."""

from __future__ import annotations

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core.config import Environment

from doubles.adapter import verified_adapter
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.broker.base import TransportError

LIST, POSITIONS = "/v2/orders", "/v2/positions"
ORDER = {
    "id": "b-1", "client_order_id": "c-1", "symbol": "ABC", "side": "sell", "type": "stop", "status": "new",
    "qty": "1", "filled_qty": "0", "stop_price": "1.5", "time_in_force": "day",
}  # fmt: skip


class Wire:
    """`down`: the paths that do not answer. `asked`: every request that went out."""

    def __init__(self) -> None:
        self.now, self.down, self.asked = 0.0, set[str](), list[str]()
        key = SecretStr("k")
        self.b: AlpacaBroker = verified_adapter(
            key, key, Environment.LIVE, transport=httpx.MockTransport(self._answer), monotonic=lambda: self.now
        )

    def _answer(self, req: httpx.Request) -> httpx.Response:
        self.asked.append(req.url.path)
        if req.url.path in self.down:
            raise httpx.ConnectError("down")
        one = req.url.path.startswith(LIST + "/")
        return httpx.Response(200, json=ORDER if one else [])

    def went_out(self, call: object, *args: object) -> bool:
        """Make the read; whether a request was made for it."""
        n = len(self.asked)
        try:
            call(*args)  # type: ignore[operator]
        except TransportError:
            pass
        return len(self.asked) > n


def test_db3_an_order_is_read_by_its_id_while_the_order_list_fails() -> None:
    w = Wire()
    w.down = {LIST}
    for _ in range(30):
        w.went_out(w.b.open_orders)
        assert w.went_out(w.b.get, "b-1")
        w.now += 2.0
    assert w.asked.count(LIST) == 5  # after 2, 6, 14 and 30 s, as before


def test_db3_the_order_list_is_read_while_a_read_by_id_waits() -> None:
    w = Wire()
    w.down = {LIST + "/b-1"}
    assert w.went_out(w.b.get, "b-1") and not w.went_out(w.b.get, "b-1")
    assert w.went_out(w.b.open_orders)


def test_db3_every_order_read_by_id_waits_together() -> None:
    """With the broker dark each trade would else open a time-out of its own within one poll."""
    w = Wire()
    w.down = {f"{LIST}/b-{i}" for i in range(4)}
    assert [w.went_out(w.b.get, f"b-{i}") for i in range(4)] == [True, False, False, False]


def test_d5_a_read_by_id_that_failed_once_is_no_outage_of_a_broker_that_answers() -> None:
    w = Wire()
    w.down = {LIST + "/b-1"}
    w.went_out(w.b.get, "b-1")
    w.now += 30.0
    assert w.b.outage_s() == 30.0
    w.went_out(w.b.open_orders)
    assert w.b.outage_s() == 0.0


def test_d5_an_order_list_that_fails_is_an_outage_although_orders_are_read_by_id() -> None:
    w = Wire()
    w.down = {LIST}
    for _ in range(40):
        w.went_out(w.b.open_orders)
        w.went_out(w.b.get, "b-1")
        w.now += 2.0
    assert w.b.outage_s() >= 60.0


def test_d5_a_read_by_id_that_failed_long_ago_waits_2_s_again_and_not_the_doubled_time() -> None:
    w = Wire()
    w.down = {LIST + "/b-1"}
    for _ in range(4):  # it waits 2, 4, 8, then 16 s
        assert w.went_out(w.b.get, "b-1")
        w.now += 16.0
    w.went_out(w.b.open_orders)
    assert w.went_out(w.b.get, "b-1")
    w.now += 2.0
    assert w.went_out(w.b.get, "b-1")


def test_d5_one_position_waits_with_the_list_of_positions() -> None:
    w = Wire()
    w.down = {POSITIONS}
    w.went_out(w.b.positions)
    assert not w.went_out(w.b.position, "ABC")  # no fresh position, no sell


@pytest.mark.parametrize("answers", [True, False])
def test_d5_a_list_that_answers_does_not_shorten_a_wait_that_runs(answers: bool) -> None:
    w = Wire()
    w.down = {LIST + "/b-1"} | (set() if answers else {LIST})
    w.went_out(w.b.get, "b-1")
    w.now += 1.0
    w.went_out(w.b.open_orders)
    assert not w.went_out(w.b.get, "b-1")
