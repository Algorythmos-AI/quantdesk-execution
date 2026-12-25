"""Joined: the broker's open orders cannot be read any more, and the trade's last sell never reached the broker."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from doubles.rig import Rig
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.types import BrokerOrder, OrderRequest
from unit.test_exit_saves_unwritten import SYM, exit_doc, polls

BY_S = 60 + 70  # the window of a sell nobody answered for is over, or the longest a gap may last without its page


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="older than the parts, asked of the author of the fault fixes: once the sell is known not to exist, no stop "
    "rests while the list stays unread, and no page says that it is missing",
)
def test_joined_a_sell_that_never_arrived_and_a_list_unread_from_then_on_leave_a_stop_or_a_page(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    polls(r, 3)
    place, sent = r.b.place, list[dt.datetime]()

    def never_arrives(req: OrderRequest) -> BrokerOrder:
        if req.side == "sell" and req.type != "stop" and not sent:
            sent.append(r.clock())
            raise TransportError("no answer")
        return place(req)

    def unread() -> list[BrokerOrder]:
        raise TransportError("unread")

    r.b.place = never_arrives  # type: ignore[method-assign]
    r.submit(exit_doc(r))
    if not sent or r.b.resting_stops(SYM) or r.b.held_qty(SYM) != 10:
        pytest.fail("the scene is not the one meant", pytrace=False)
    r.b.open_orders = unread  # type: ignore[method-assign]
    r.pages.clear()
    while (r.clock() - sent[0]).total_seconds() < BY_S:
        polls(r, 1)
    assert r.b.resting_stops(SYM) or any(p.startswith("NO_KNOWN_STOP") for p in r.pages)
