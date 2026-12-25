"""Joined: the broker's open orders cannot be read any more, and the trade's last sell never reached the broker."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from doubles.rig import Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.types import BrokerOrder, OrderRequest
from unit.test_exit_saves_unwritten import SYM, exit_doc, polls

RINGS_BY_S = 65  # a minute with no known stop, and the poll that sees it
BACK_IN_POLLS = 2


@pytest.mark.parametrize("disk", ["writes", "full"])
def test_joined_a_sell_that_never_arrived_and_a_list_unread_from_then_on_ring_and_the_stop_goes_back_with_the_list(
    tmp_path: Path, disk: str
) -> None:
    """A named limit (FX-9): while the list stays unread no stop rests, though the sell is known not to exist after two
    minutes. It rings a minute after the last look that knew the stop, with nothing else to page about; and the stop is
    back within two polls of the first list that can be read."""
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    polls(r, 3)
    place, lists, sent = r.b.place, r.b.open_orders, list[dt.datetime]()

    def never_arrives(req: OrderRequest) -> BrokerOrder:
        if req.side == "sell" and req.type != "stop" and not sent:
            sent.append(r.clock())
            raise TransportError("no answer")
        return place(req)

    def unread() -> list[BrokerOrder]:
        raise TransportError("unread")

    def no_room(*_: object, **__: object) -> None:
        raise OSError(28, "No space left on device")

    r.b.place = never_arrives  # type: ignore[method-assign]
    known = r.clock()  # the last poll saw it rest
    r.submit(exit_doc(r))
    assert sent and not r.b.resting_stops(SYM) and r.b.held_qty(SYM) == 10
    r.b.open_orders = unread  # type: ignore[method-assign]
    if disk == "full":
        r.oms.store.save = no_room  # type: ignore[method-assign]
    r.pages.clear()
    told: float | None = None
    while (r.clock() - sent[0]).total_seconds() < 300:
        polls(r, 1)
        if told is None and any(p.startswith("NO_KNOWN_STOP") for p in r.pages):
            told = (r.clock() - known).total_seconds()
        assert not r.b.resting_stops(SYM)
    assert told is not None and 60 <= told <= RINGS_BY_S
    r.b.open_orders = lists  # type: ignore[method-assign]
    polls(r, BACK_IN_POLLS)
    (stop,) = r.b.resting_stops(SYM)
    assert stop.qty == 10
