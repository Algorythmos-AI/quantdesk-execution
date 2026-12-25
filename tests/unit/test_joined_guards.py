"""Joined: guards of one part that another part's rule now stands beside, each in the scene where it still decides."""

from __future__ import annotations

import contextlib
import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from doubles.night import PatientRig, run
from doubles.rig import OCC
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.oms.manager import MAX_SELL_REFUSALS, OMS
from quantdesk_execution.oms.trades import Trade
from quantdesk_execution.types import OrderRequest
from unit import test_quiet_pages_flatten as flat
from unit import test_standing_stops_restart as marks
from unit.test_database_lost import Sim
from unit.test_t1_t2_exit_and_restart import _lost_sell, polls


def test_joined_one_failed_look_in_the_history_is_not_paged_when_the_order_list_was_read(tmp_path: Path) -> None:
    """A start reads the order list from midnight first (`OMS.find_lost`): that is not the look for one order."""
    r, t = _lost_sell(tmp_path)
    real, failed = r.b.orders_since, list[dt.datetime]()

    def once(since: dt.datetime, **kw: Any) -> Any:
        if since.time() != dt.time() and not failed:
            failed.append(since)
            raise TransportError("history")
        return real(since, **kw)

    r.b.orders_since = once  # type: ignore[method-assign,assignment]
    polls(r, 60, until=lambda: bool(failed))
    assert failed and r.outbox.legs[t.exit_cids[-1]].unresolved
    assert polls(r, 60, until=lambda: len(r.b.resting_stops(OCC)) == 1) <= 20
    assert not [x for x in r.pages if x.startswith("NO_STOP")]


def _no_number(mp: pytest.MonkeyPatch, times: int) -> None:
    """The page about one trade fails before it goes out, `times` times: with a full disk alone it no longer does."""
    real, left = OMS._tpage, [times]

    def fails(self: OMS, t: Trade, code: str) -> None:
        if left[0] > 0:
            left[0] -= 1
            raise OSError(28, "No space left on device")
        real(self, t, code)

    mp.setattr(OMS, "_tpage", fails)


def test_joined_a_page_of_the_lost_store_goes_out_bare_when_the_trades_own_page_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = Sim(tmp_path)
    _no_number(monkeypatch, 1)
    s.r.gw.database_lost._say(s.t, "DATABASE_LOST_NO_STOP")
    assert s.r.pages.count("DATABASE_LOST_NO_STOP") == 1


@pytest.mark.parametrize(
    "scene",
    [
        marks.test_sz1_a_mark_whose_one_save_failed_is_saved_later_and_the_latch_is_not_forgotten,
        marks.test_sz1_it_is_tried_at_every_poll_until_it_is_written_and_not_after,
        marks.test_sz1_that_a_latch_stood_is_saved_later_too,
    ],
    ids=["one_failed", "every_poll", "stood"],
)
def test_joined_a_mark_whose_save_failed_for_another_reason_than_the_disk_is_saved_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scene: Callable[[Path], None]
) -> None:
    """What a full disk refused the order manager writes again (F4, `OMS.save_again`). A save that fails in any other
    way it does not: there the marks have only the standing stops to try them again (SZ-1)."""

    def fails(*_: object, **__: object) -> None:
        raise RuntimeError("a save that fails in a way nobody foresaw")

    monkeypatch.setattr(marks, "_full_disk", fails)
    scene(tmp_path)


def test_joined_a_mark_the_order_manager_made_is_saved_later_when_its_save_failed_for_another_reason_than_the_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same for the third refusal's mark, which the order manager makes itself. Its save fails in such a way, and so
    does the one that counts the stop's fill (that poll ends there, as it did before). The trade is closed then, and
    nothing but the standing stops writes its file again."""

    def fails(*_: object, **__: object) -> None:
        raise RuntimeError("a save that fails in a way nobody foresaw")

    def refuse(req: OrderRequest) -> None:
        if req.side == "sell" and req.type in ("limit", "market"):
            raise BrokerRejected(403, "refused")

    r = PatientRig(tmp_path)
    r.arm()
    t = marks._bought(r)
    run(r, 10)
    monkeypatch.setattr(r.gw.latches, "trip", marks._full_disk)
    real = r.oms.store.save
    monkeypatch.setattr(marks, "_full_disk", fails)
    tried = marks._saves_fail(r, "sell_refused", 10_000)
    r.b.on_place.append(refuse)
    for _ in range(MAX_SELL_REFUSALS):
        marks._out(r)
    assert t.broker_sell_refusals == MAX_SELL_REFUSALS and tried
    run(r, 10)  # its stop is back
    r.b.fill(r.b.resting_stops(OCC)[0].id, "1.50")
    with contextlib.suppress(RuntimeError):
        run(r, 10)
    assert not t.active and not r.oms._unsaved and marks._on_file(r, t) == {}
    monkeypatch.setattr(r.oms.store, "save", real)
    run(r, 10)
    assert marks._on_file(r, t) == {"sell_refused": False}


@pytest.mark.parametrize(
    "scene",
    [
        flat.test_qp_a_start_that_cannot_be_saved_counts_from_the_restart_and_the_page_still_goes_out,
        flat.test_qp_a_trade_number_that_cannot_be_saved_does_not_hold_the_page_back,
    ],
    ids=["start", "number"],
)
def test_joined_a_save_that_fails_for_another_reason_than_the_disk_does_not_hold_the_page_of_a_close_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scene: Callable[[Path], None]
) -> None:
    """The same two scenes: what a full disk refuses is no longer raised (F4), any other failure is, and the page of a
    close that does not work waits for neither."""
    monkeypatch.setattr(flat, "OSError", RuntimeError, raising=False)  # what the scenes' saves fail with
    scene(tmp_path)
