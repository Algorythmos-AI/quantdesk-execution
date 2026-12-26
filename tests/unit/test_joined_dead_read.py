"""Joined: one of the three reads of a poll is dead alone, so there is no view to act on, and a purchase fills meanwhile."""

from __future__ import annotations

from pathlib import Path

import pytest

from doubles.rig import OCC
from unit.test_quiet_pages_flatten import armed
from unit.test_quiet_pages_trade_watch import no_route, posted, serve

DEAD_S = 300


@pytest.mark.parametrize("filled_after", [0, 5, 40])
@pytest.mark.parametrize("stream", [True, False], ids=["stream_up", "stream_down"])
@pytest.mark.parametrize("read", ["positions", "open_orders"])
def test_joined_a_purchase_filled_while_one_read_of_the_poll_is_dead_rings_as_bare(
    tmp_path: Path, read: str, stream: bool, filled_after: int
) -> None:
    """No stop is sent without a view, however long that lasts, and BROKER_VIEW_STALE does not say that lots are bare.
    NO_KNOWN_STOP does: a minute after the fill, or after the last word of the purchase when nothing told the fill."""
    r = armed(tmp_path)
    t = posted(r)
    last_word, alive = r.clock(), getattr(r.b, read)
    setattr(r.b, read, no_route)
    assert serve(r, filled_after) == []
    filled = r.clock()
    r.b.fill(t.entry_cid, "2.00")
    if stream:
        r.oms.s.stream(r.b.view(r.b.rec(t.entry_cid)))
    (rang,) = serve(r, DEAD_S - filled_after)
    since = 0 if stream else (filled - last_word).total_seconds()  # with nothing told, from the last word of it
    assert 60 - since <= rang <= 80
    assert r.b.resting_stops(OCC) == [] and r.b.held_qty(OCC) == 1  # as it was: a named limit
    setattr(r.b, read, alive)
    serve(r, 6)
    assert [x.qty for x in r.b.resting_stops(OCC)] == [1]


@pytest.mark.parametrize("filled_after", [0, 5, 40])
@pytest.mark.parametrize("stream", [True, False], ids=["stream_up", "stream_down"])
def test_joined_a_purchase_filled_while_the_account_alone_is_dead_has_its_stop_and_rings_nothing(
    tmp_path: Path, stream: bool, filled_after: int
) -> None:
    """FV-1: its stop rests at the next closing read, within about half a minute and before the ring, not after the fault."""
    r = armed(tmp_path)
    t = posted(r)
    r.b.account = no_route  # type: ignore[method-assign]
    assert serve(r, filled_after) == []
    r.b.fill(t.entry_cid, "2.00")
    if stream:
        r.oms.s.stream(r.b.view(r.b.rec(t.entry_cid)))
    assert serve(r, 36) == []
    assert [x.qty for x in r.b.resting_stops(OCC)] == [1]
    assert serve(r, DEAD_S) == []
    assert [x.qty for x in r.b.resting_stops(OCC)] == [1] and r.b.held_qty(OCC) == 1
