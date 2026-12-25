"""The flat view (`auto_arm/flat_view.py`): how many positions and working orders the broker showed, and WHEN it was
read. The host's nightly decision believes it only while that read is at most 60 s old, so the one thing it must
never do is look fresher than the broker read behind it.

Through the real gateway on the doubles: a poll, then the writer, as the serving process runs them (every 2 s)."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import Rig
from quantdesk_execution.auto_arm import flat_view
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.types import BrokerOrder

FRESH_S = 60  # the reader's limit for the age of the broker read
POLL_S = 2


class Desk(Rig):
    """The rig and the serving process's writer."""

    def __init__(self, tmp: Path) -> None:
        super().__init__(tmp)
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.serve()

    def serve(self) -> None:
        self.w = flat_view.Writer(self.gw, self.data, lambda e, **f: self.events.append((e, f)))

    def poll(self, n: int = 1) -> None:
        for _ in range(n):
            self.clock.t += dt.timedelta(seconds=POLL_S)
            self.gw.poll()
            self.w.write()

    @property
    def path(self) -> Path:
        return self.data / flat_view.FILE

    def doc(self) -> dict[str, Any]:
        got: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        return got

    def age(self) -> float:
        """The age of the broker read, as a reader of the file takes it."""
        return (self.clock() - dt.datetime.fromisoformat(self.doc()["as_of"])).total_seconds()

    def green(self) -> bool:
        d = self.doc()
        return -5 <= self.age() <= FRESH_S and d["positions"] == 0 and d["working_orders"] == 0


def unreadable(d: Desk, how: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def down() -> Any:
        raise TransportError("read timeout")

    monkeypatch.setattr(d.b, how, down)


# ---- a good read ----------------------------------------------------------------------------------------------------
def test_flat_view_a_good_read_of_a_flat_account(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    d.poll()
    t = d.clock().astimezone(dt.UTC).isoformat()
    assert d.path.name == "flat-view.json" and d.path.parent == d.data
    assert d.doc() == {
        "schema": "quantdesk-execution/flat-view@1",
        "ts": t,
        "as_of": t,
        "positions": 0,
        "working_orders": 0,
    }
    assert d.green() and d.events == []
    assert dt.datetime.fromisoformat(d.doc()["as_of"]).utcoffset() is not None


def test_flat_view_every_good_poll_moves_the_time_of_the_read(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    for _ in range(40):
        d.poll()
        assert d.age() == 0


def test_flat_view_nothing_is_there_before_the_first_good_read(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    d.w.write()  # no poll yet
    assert not d.path.exists()
    d.b.fail_reads = 10**6
    d.poll(3)
    assert d.gw.positions == {} and not d.path.exists()  # an empty memory is not a flat account
    d.b.fail_reads = 0
    d.poll()
    assert d.green()


# ---- the broker cannot be read --------------------------------------------------------------------------------------
@pytest.mark.parametrize("polls", [1, 3, 30])
@pytest.mark.parametrize("how", ["account", "open_orders", "positions"])
def test_flat_view_a_broker_that_cannot_be_read_leaves_the_time_of_the_last_good_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, polls: int, how: str
) -> None:
    """One of the view's three reads failing is no view at all. The file is as it was, to the byte; its read is as
    old as it is, and after 30 polls (60 s) and one more the reader finds it stale."""
    d = Desk(tmp_path)
    d.poll()
    before, read_at = d.path.read_bytes(), d.clock()
    with monkeypatch.context() as m:
        unreadable(d, how, m)
        d.poll(polls)
        assert d.path.read_bytes() == before
        assert dt.datetime.fromisoformat(d.doc()["as_of"]) == read_at and d.age() == polls * POLL_S
        if polls == 30:
            d.poll()
            assert not d.green()
    d.poll()
    assert d.age() == 0 and d.green()


def test_flat_view_kept_positions_are_never_given_the_time_of_now(tmp_path: Path) -> None:
    """The gateway goes on working from the last view (its protective paths need it); the file does not."""
    d = Desk(tmp_path)
    d.b.pos["ABC"] = [10, 20, "us_equity"]
    d.poll()
    read_at = d.doc()["as_of"]
    d.b.fail_reads = 10**6
    del d.b.pos["ABC"]  # sold at the broker meanwhile: the gateway cannot know
    d.poll(5)
    assert d.gw.positions  # still held in memory
    assert d.doc()["as_of"] == read_at and d.doc()["positions"] == 1


def test_flat_view_the_time_is_the_positions_reads_not_the_end_of_a_slow_view(tmp_path: Path) -> None:
    """The broker's clock is read last and may take long: the positions are no younger for it."""
    d = Desk(tmp_path)
    inner = d.b.clock

    def slow() -> Any:
        d.clock.t += dt.timedelta(seconds=9)
        return inner()

    d.b.clock = slow  # type: ignore[method-assign]
    d.poll()
    assert d.gw.last_view == d.clock()
    assert d.age() == 9
    assert dt.datetime.fromisoformat(d.doc()["ts"]) == d.clock()


def test_flat_view_nothing_is_written_until_the_account_is_verified(tmp_path: Path) -> None:
    """A view read under a key whose account the owner's policy has not passed is not a view of his account."""
    d = Desk(tmp_path)
    d.b.account_verified = False
    d.poll(3)
    assert d.gw.last_view is not None and not d.path.exists()
    d.b.account_verified = True
    d.poll()
    assert d.green()


# ---- what is counted ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("qty", [10, 1, -5])
def test_flat_view_a_position_held_is_counted_whoever_opened_it(tmp_path: Path, qty: int) -> None:
    d = Desk(tmp_path)
    d.b.pos["ABC"] = [qty, 20, "us_equity"]
    d.b.pos["XYZ"] = [3, 20, "us_equity"]
    d.poll()
    assert d.doc()["positions"] == 2 and not d.green()
    d.b.pos.clear()
    d.poll()
    assert d.doc()["positions"] == 0 and d.green()


def test_flat_view_a_trade_of_an_engine_from_its_working_entry_to_its_resting_stop(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    d.arm()
    d.quotes.set("ABC", "19.98", "20.00")
    doc = d.intent()
    assert d.submit(doc).status == "accepted"
    d.poll()
    assert (d.doc()["positions"], d.doc()["working_orders"]) == (0, len(d.gw.open_orders))
    assert d.doc()["working_orders"] >= 1 and not d.green()
    d.b.fill(d.trade(doc).entry_cid, "20.00")
    d.poll(2)
    assert d.doc()["positions"] == 1 and d.doc()["working_orders"] >= 1  # held, and its stop rests


def order(status: str, cid: str = "someone-elses") -> BrokerOrder:
    return BrokerOrder(
        id=f"b-{status}", client_order_id=cid, symbol="ABC", side="buy", qty=1, filled_qty=0, type="limit",
        limit_price=None, stop_price=None, tif="gtc", status=status,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("status", "n"),
    [
        ("new", 1),
        ("held", 1),
        ("pending_cancel", 1),
        ("done_for_day", 1),  # a GTC order that wakes on the next session
        ("calculated", 1),
        ("a_word_nobody_knows", 1),
        ("filled", 0),
        ("canceled", 0),
        ("expired", 0),
    ],
)
def test_flat_view_an_order_is_working_unless_the_broker_says_it_is_over(tmp_path: Path, status: str, n: int) -> None:
    d = Desk(tmp_path)
    d.poll()
    d.b.open_orders = lambda: [order(status)]  # type: ignore[method-assign]
    d.poll()
    assert d.doc()["working_orders"] == n


def test_flat_view_a_sent_order_nobody_has_seen_is_counted_until_it_is_settled(tmp_path: Path) -> None:
    """The send's answer was lost and the broker does not list the order: it may be there. Listed, it is one order,
    not two."""
    d = Desk(tmp_path)
    d.arm()
    d.quotes.set("ABC", "19.98", "20.00")
    d.b.fail_gets = 10**6
    d.b.fail_next_place = "lost_response"
    d.submit(d.intent())
    (leg,) = d.outbox.unresolved()
    d.b.open_orders = lambda: []  # type: ignore[method-assign]
    d.clock.t += dt.timedelta(seconds=POLL_S)
    d.gw._view()
    d.w.write()
    assert d.outbox.unresolved() == [leg] and d.doc()["working_orders"] == 1
    d.b.open_orders = lambda: [order("new", leg.cid)]  # type: ignore[method-assign]
    d.clock.t += dt.timedelta(seconds=POLL_S)
    d.gw._view()
    d.w.write()
    assert d.outbox.unresolved() == [leg] and d.doc()["working_orders"] == 1


# ---- a restart ------------------------------------------------------------------------------------------------------
def test_flat_view_a_restart_with_the_broker_down_leaves_the_old_file_to_age(tmp_path: Path) -> None:
    d = Desk(tmp_path)
    d.b.pos["ABC"] = [10, 20, "us_equity"]
    d.poll()
    before = d.path.read_bytes()
    d.b.fail_reads = 10**6
    d.restart()
    d.serve()
    d.w.write()
    d.poll(31)
    assert d.path.read_bytes() == before and d.age() == 62  # never "flat" from a process that has read nothing
    d.b.fail_reads = 0
    d.poll()
    assert d.age() == 0 and d.doc()["positions"] == 1


# ---- the file -------------------------------------------------------------------------------------------------------
def test_flat_view_is_replaced_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A write that dies before the rename leaves the last whole file; it is logged once, and tried at each poll."""
    d = Desk(tmp_path)
    d.poll()
    before = d.path.read_bytes()
    with monkeypatch.context() as m:

        def full(*_a: object, **_k: object) -> None:
            raise OSError(28, "No space left on device")

        m.setattr(os, "fsync", full)
        for _ in range(3):  # the writer alone: the gateway's own files are not this test's
            d.clock.t += dt.timedelta(seconds=POLL_S)
            assert d.gw._view() is not None
            d.w.write()
        assert d.path.read_bytes() == before and d.events == [("flat_view_unwritten", {})]
    d.w.write()  # the disk is back: the view that could not be written is
    assert d.age() == 0
    d.poll()
    assert d.green() and len(d.events) == 1


@pytest.mark.parametrize("what", ["positions", "orders", "log"])
def test_flat_view_the_writer_never_raises_into_the_serving_loop(tmp_path: Path, what: str) -> None:
    d = Desk(tmp_path)
    d.poll()
    before = d.path.read_bytes()
    d.clock.t += dt.timedelta(seconds=POLL_S)
    d.gw.poll()

    def bad(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("anything")

    if what == "positions":
        d.gw.positions = {"ABC": object()}  # type: ignore[dict-item]
    elif what == "orders":
        d.gw.open_orders = [object()]  # type: ignore[list-item]
    else:
        d.w = flat_view.Writer(d.gw, d.data / "gone" / "\0", bad)
    d.w.write()
    assert d.path.read_bytes() == before
