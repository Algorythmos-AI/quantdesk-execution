"""The flat view: `flat-view.json` in the data folder, for the host's nightly decision whether to ask for an arming.

    {"schema": "quantdesk-execution/flat-view@1", "ts": <when written>, "as_of": <when the broker was read>,
     "positions": n, "working_orders": n}

`as_of` IS THE WHOLE POINT. It is the time the broker's positions came back, in the last view that came back whole
(the account, the open orders just before, the positions), and never the time of writing. The gateway keeps its last
view and goes on working from it while the broker cannot be read; this file does not follow it: with no new good view
nothing is written, the file's `as_of` grows old, and the reader finds it stale. So it is after a restart: a process
that has read nothing yet writes nothing (its empty memory is not a flat account). Nor is anything written until the
account behind the key is the one the owner's policy names, nor (FW-1) from a view with a row that says nothing (no
object, no quantity that reads as a number, no client order id): such a row is not "nothing held".

    positions        the symbols the broker shows with a quantity other than zero, a part of a share too, whoever
                     opened them
    working_orders   the orders in the broker's open list that it does not say are over (an unknown status, or one
                     done for the day that may wake again, is working), and every order this service sent whose fate
                     is not known and which that list does not show

It never raises into the serving loop. A write that fails leaves the last whole file and is tried again at every
poll; one log line when the failing starts.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from quantdesk_core.clock import to_utc_iso

from quantdesk_execution.broker import statuses
from quantdesk_execution.risk.latches import durable_write

if TYPE_CHECKING:
    from quantdesk_execution.gateway import Gateway

FILE: Final = "flat-view.json"
SCHEMA: Final = "quantdesk-execution/flat-view@1"


def counts(gw: Gateway) -> tuple[dt.datetime, int, int] | None:
    """(when the positions were read, positions, working orders) of the gateway's last good view, or None when this
    process has none of the owner's account or that view was not read whole. One moment's state:
    read under the gateway's lock."""
    with gw.lock:
        read_at = gw._positions_at
        if read_at is None or gw.b.account_verified is not True or not gw._view_whole:
            return None
        listed = [o for o in gw.open_orders if o.status not in statuses.TERMINAL]
        shown = {o.client_order_id for o in gw.open_orders}
        unseen = [x for x in gw.oms.s.ob.unresolved() if x.cid not in shown]
        return read_at, sum(1 for p in gw.positions.values() if p.is_held), len(listed) + len(unseen)


class Writer:
    """The serving process's: `write` after every poll."""

    def __init__(self, gw: Gateway, data_dir: Path, log: Callable[..., object]) -> None:
        self.gw, self.path, self._log = gw, data_dir / FILE, log
        self._written: tuple[dt.datetime, int, int] | None = None
        self._failing = False

    def write(self) -> None:
        try:
            got = counts(self.gw)
            if got is None or got == self._written:
                return
            as_of, positions, working = got
            doc: dict[str, Any] = {
                "schema": SCHEMA,
                "ts": to_utc_iso(self.gw.now()),
                "as_of": to_utc_iso(as_of),
                "positions": positions,
                "working_orders": working,
            }
            durable_write(self.path, json.dumps(doc, sort_keys=True))
        except Exception:  # noqa: BLE001 — not written: the file grows old, and the reader refuses it
            if not self._failing:
                self._failing = True
                with contextlib.suppress(Exception):
                    self._log("flat_view_unwritten")
            return
        self._written, self._failing = got, False
