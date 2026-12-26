"""Whose turn a lookup by broker id is, while some of them get no answer (C3-P5, C3-P6).

A lookup that gets no answer can take its whole timeout, inside the poll that also reads the account and rests the
stops. So in one round (a poll, or one intent) nothing more is looked up by id after the first that got no answer.
Orders are asked about in the order the trades are worked, so an order that never answers would then keep one asked
after it unread for as long as it lasts. In a poll it therefore stands back while an order that was kept waiting in
the poll before has not had its turn: one that never failed first, then the one whose failure is longest ago, and of
two alike a stop or a sell before an entry.

Refusals that sent nothing (a pause, no call left) count as no failure. Nothing is held back outside a round: a job,
which has no polls, looks up as it always did."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager


class LookupTurns:
    def __init__(self) -> None:
        self.round = 0
        self.spent = False  # a lookup by id got no answer in this round
        self._in = ""  # "poll", "intent", or outside both
        self._failed: dict[str, int] = {}  # order -> when its last lookup failed, counted in failures
        self._n = 0
        self._due: dict[str, bool] = {}  # kept waiting in the last poll and not had its turn in this one -> protective
        self._next: dict[str, bool] = {}  # kept waiting in this poll

    @contextmanager
    def one(self, kind: str) -> Iterator[None]:
        """One round: "poll", or "intent". An intent has a lookup of its own whoever waits: nobody makes it again by
        itself. One carried out inside a poll (an exit held over a lost lease store) has that lookup too, and the poll goes on
        as it was, less what the intent has spent."""
        outer, spent = self._in, self.spent
        if not outer:
            self.round += 1
        self.spent, self._in = False, kind
        if kind == "poll":
            self._due, self._next = self._next, {}
        try:
            yield
        finally:
            self.spent, self._in = bool(outer) and (spent or self.spent), outer

    def _key(self, broker_id: str, protective: bool) -> tuple[int, bool]:
        return self._failed.get(broker_id, 0), not protective

    def may(self, broker_id: str, protective: bool) -> bool:
        if not self._in:
            return True
        mine = self._key(broker_id, protective)
        poll = self._in == "poll"
        if self.spent or (poll and any(self._key(x, p) < mine for x, p in self._due.items() if x != broker_id)):
            if poll:
                self._next[broker_id] = protective
            return False
        return True

    def had(self, broker_id: str, answered: bool | None) -> None:
        """It had its turn. `answered` None: it was refused before anything was sent."""
        self._due.pop(broker_id, None)
        if answered:
            self._failed.pop(broker_id, None)
        elif answered is False:
            self._n += 1
            self._failed[broker_id] = self._n
            self.spent = bool(self._in)
