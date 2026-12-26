"""Joined: a stop whose cancel the broker answers 422 while it still rests, and the page of a close that waits for it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected
from unit.test_t1_t2_exit_and_restart import exit_intent, option_entry, polls

PAGE = "FLATTEN_NOT_FLAT"


@pytest.mark.parametrize("closes", ["kill 3", "an engine's exit"])
def test_joined_a_close_that_waits_for_a_stop_s_stuck_cancel_sells_nothing_and_rings_only_when_it_is_our_own(
    tmp_path: Path, closes: str
) -> None:
    r = Rig(tmp_path)
    r.arm()
    t = option_entry(r, 1)
    polls(r, 10)
    own, real, before = t.stop_broker_id, r.b.cancel, len(r.b.orders)

    def stuck(*_a: object, **_kw: object) -> Any:
        raise BrokerRejected(422, "not cancelable")

    r.b.cancel = stuck  # type: ignore[method-assign]
    r.fill_sells_when_sleeping(OCC)
    r.pages.clear()
    at, rang = r.clock(), None
    if closes == "kill 3":
        r.kill(3)
    else:
        r.submit(exit_intent(r))
    for _ in range(200):
        polls(r, 2, every=2.0)
        assert [x.id for x in r.b.resting_stops(OCC)] == [own] and len(r.b.orders) == before
        if PAGE in r.pages and rang is None:
            rang = (r.clock() - at).total_seconds()
    assert t.state in ("open", "exiting") and t.held == 1
    if closes == "kill 3":
        assert rang is not None and 298 <= rang <= 310
    else:
        assert rang is None
    r.b.cancel = real  # type: ignore[method-assign]
    if closes == "kill 3":
        polls(r, 30, until=lambda: t.state == "closed", every=2.0)
        assert t.state == "closed" and not r.b.resting_stops(OCC)
