"""DB-3: on a night on which the lease store answers, the rule for a lost one changes nothing.

Seeded nights with one to four option trades behind the real call budget: engines' exits, parts, raised stops and a
close-all, slow calls, slow cancels, sells that fill or rest, and windows used up by other traffic. The store answers
all the time. What each night did (the calls to the broker that `Night` wraps, sent or refused by our own budget, with
their times; every note of every trade; every page) is compared with what the same night did without the rule: in the
join of every branch but the rule's (8a8ac78 with the lost orders 8b9385f and 5ab8d43 and the faults 60d824b). Switching
the rule off and on would not show what is wrong in a line that both ways run through, so the nights are recorded. Three
reads are not wrapped: `orders_since`, `closing_reads` and `clock` are in no record and take nothing from the test's
budget.

`NIGHTS` holds, for each seed, how many calls went out, how many were refused, the notes, the pages, and a digest of all
of them in their order. A change that is meant to act on ordinary nights records them again and says so:
`PYTHONPATH=src:tests python tests/unit/test_ordinary_nights.py` prints them for the source as it is."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import tempfile
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.alpaca import place_pool
from quantdesk_execution.broker.base import RateLimited, TransportError
from quantdesk_execution.broker.budget import BudgetExhausted, RateBudget
from quantdesk_execution.oms.manager import OmsConfig

NAMES = ("ABC", "DEF", "GHI", "JKL")
OCCS = tuple(f"{n}261204C000{i}000" for i, n in enumerate(NAMES, 20))
READS = ("account", "positions", "open_orders", "get", "get_by_client_id")


class Night:
    def __init__(self, tmp: Path, lots: tuple[int, ...], *, call_s: float, land_s: float, fills: bool) -> None:
        self.r = r = Rig(tmp, cfg=OmsConfig())
        r.sender.confirm_polls = 20  # production's
        r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=5000)
        self.trades: list[Any] = []
        for name, occ, qty in zip(NAMES, OCCS, lots, strict=False):
            r.quotes.set(occ, "1.95", "2.05")
            doc = r.intent(
                engine="options_clone", symbol=name, occ=occ, option=True, qty=qty, limit=2.0, stop=1.5, max_loss=1000
            )
            assert r.submit(doc).status == "accepted"
            t = r.trade(doc)
            r.b.fill(t.entry_cid, "2.00")
            r.gw.poll()
            self.trades.append(t)
        self.start = r.clock().timestamp()
        self.call_s, self.land_s, self.fills = call_s, land_s, fills
        self.landing: list[tuple[float, str]] = []
        self.calls: list[tuple[float, str, str, bool]] = []  # when, what, of which symbol, sent (or refused by us)
        self.bud = RateBudget(monotonic=lambda: r.clock().timestamp())
        r.b.budget = self.bud  # type: ignore[attr-defined]
        real = r.b.positions
        r.b.position = self._call(  # type: ignore[method-assign]
            "position", lambda s: next((p for p in real() if p.symbol == s), None)
        )
        for n in (*READS, "place", "cancel"):
            setattr(r.b, n, self._call(n, getattr(r.b, n)))

    @property
    def t(self) -> float:
        return round(self.r.clock().timestamp() - self.start, 2)

    def _call(self, name: str, real: Any) -> Any:
        def call(*a: Any, **k: Any) -> Any:
            rec = self.r.b.orders.get(a[0]) if name in ("cancel", "get") else None
            pool: Any = "routine"
            what, sym = name, rec.symbol if rec is not None else ""
            if name == "place":
                o = a[0]
                what, sym, pool = f"place {o.type} {o.qty} {o.limit_price} {o.stop_price}", o.symbol, place_pool(o)
            elif name == "cancel":
                pool = "cancel" if k.get("protective", True) else "entry_cancel"
            elif name.startswith("get"):
                pool = "priority" if k.get("priority") else "lookup"
            elif name == "position":
                sym, pool = a[0], "protect"
            if rec is not None:
                what = f"{name} {rec.type}"
            try:
                self.bud.take(pool)
            except BudgetExhausted as e:
                self.calls.append((self.t, what, sym, False))
                if name in ("place", "cancel"):
                    raise RateLimited("local budget") from e
                raise TransportError("RATE_BUDGET") from e
            self.r.clock.t += dt.timedelta(seconds=self.call_s)
            self.land()
            self.calls.append((self.t, what, sym, True))
            if name == "cancel" and self.land_s and rec is not None and statuses.can_fill(rec.status):
                self.landing.append((self.t + self.land_s, a[0]))
                return None
            out = real(*a, **k)
            if name == "place" and self.fills and a[0].type == "limit":
                self.r.b.fill(a[0].client_order_id, str(a[0].limit_price))
            return out

        return call

    def land(self) -> None:
        due = [x for x in self.landing if x[0] <= self.t]
        self.landing = [x for x in self.landing if x[0] > self.t]
        for _, oid in due:
            self.r.b._cancel_now(self.r.b.orders[oid])

    def use_up(self, leave: int) -> None:
        """Other traffic takes every call of the minute that no trade holds, but for `leave` of each window."""
        now = self.bud._t()
        for w in self.bud._w.values():
            w.calls = [now] * max(w.limit - w.held - leave, 0)

    def ask(self, kind: str, i: int, qty: int = 1, stop: float | None = None) -> None:
        self.r.submit(
            self.r.intent(
                kind,
                engine="options_clone",
                symbol=NAMES[i],
                occ=OCCS[i],
                option=True,
                qty=qty,
                limit=None if kind == "protect" else 1.9,
                stop=stop,
                reason="TARGET",
            )
        )

    def poll(self) -> None:
        self.r.beat()
        for occ in OCCS:
            self.r.quotes.set(occ, "1.95", "2.05")
        self.r.gw.poll()
        self.r.clock.t += dt.timedelta(seconds=2)
        self.land()

    def done(self) -> tuple[int, int, int, int, str]:
        notes = [[t.symbol, *n[1:]] for t in self.trades for n in t.notes]
        sent = sum(ok for *_, ok in self.calls)
        text = json.dumps([self.calls, notes, self.r.pages], default=str)
        digest = hashlib.sha256(text.encode()).hexdigest()[:16]
        return sent, len(self.calls) - sent, len(notes), len(self.r.pages), digest


def night(seed: int, tmp: Path) -> Night:
    rnd = random.Random(seed)
    lots = tuple(rnd.randint(1, 3) for _ in range(rnd.choice((1, 1, 2, 4))))
    s = Night(
        tmp,
        lots,
        call_s=rnd.choice((0.05, 0.15, 0.5, 1.0)),
        land_s=rnd.choice((0.0, 0.5, 3.0, 8.0)),
        fills=rnd.random() < 0.3,
    )
    asks = []
    for i, q in enumerate(lots):
        asks += [(rnd.uniform(2, 60), "exit", i, rnd.randint(1, q)), (rnd.uniform(2, 90), "exit", i, q)]
        if rnd.random() < 0.4:
            asks.append((rnd.uniform(2, 60), "protect", i, 0))
    asks.sort()
    close_all = rnd.uniform(60, 120) if rnd.random() < 0.3 else None
    busy = sorted((rnd.uniform(0, 120), rnd.choice((0, 0, 1, 3, 6))) for _ in range(rnd.randint(0, 5)))
    while s.t < 180:
        while busy and busy[0][0] <= s.t:
            s.use_up(busy.pop(0)[1])
        while asks and asks[0][0] <= s.t:
            _, kind, i, q = asks.pop(0)
            s.ask(kind, i, q, 1.7 if kind == "protect" else None)
        if close_all is not None and close_all <= s.t:
            s.r.kill(3)
            close_all = None
        s.poll()
    return s


def one_refused_cancel(tmp: Path) -> Night:
    """One trade of one contract. Its exit's sell works and does not fill, and when its time is up the cancel is refused
    by our own budget, poll after poll, for the rest of the minute."""
    s = Night(tmp, (1,), call_s=0.15, land_s=0.5, fills=False)
    s.ask("exit", 0)
    s.use_up(0)
    while s.t < 100:
        s.poll()
    return s


# Before each night that is not as at 724862b: why. The lots sold are the same in all, and never more is on sale than held.
NIGHTS: dict[str, tuple[int, int, int, int, str]] = {
    # the open orders asked for 17 times more, each refused by our own budget (LO-4)
    "one refused cancel": (64, 115, 8, 1, "6d70cabe396fa120"),
    # the open orders asked for 32 times more, each refused by our own budget (LO-4)
    "1": (151, 80, 14, 1, "1cd867e9735b95ce"),
    # the open orders asked for 14 times more, each refused by our own budget (LO-4)
    "2": (164, 88, 9, 2, "59964ce37913cfd1"),
    # a cancel is followed with held calls (LO-6): the exit goes on, longest bare time 55.1 -> 27.7 s
    # recorded again for KR-1 (5781662): a close that asked a stop away sells before a new stop is rested. Equal for the
    # trade, one more round of lookups: neither stop nor sell for 31.1 s in all, longest 27.75 s, before and after
    "3": (109, 239, 28, 3, "7f96d6190403dcdf"),
    "4": (274, 6, 6, 0, "3b99246783c530de"),
    # as 3, and no exit begins without its calls (LO-4)
    # recorded again for KR-1 (5781662), as 3. Worse in all, and only with two trades: longest time with neither stop nor
    # sell DEF 5.45 -> 22.75 s, ABC 7.10 -> 0.25 s; both together 12.90 -> 23.45 s in all
    "5": (179, 203, 37, 1, "dcf86f3728289897"),
    "6": (160, 0, 3, 0, "11ec91a2413bf57a"),
    # the open orders asked for 33 times more, each refused by our own budget (LO-4)
    "9": (191, 276, 63, 2, "9a6d59a6eb9a82c4"),
    # the open orders 31 times more, all refused, and NO_KNOWN_STOP told: 80 s bare, as before
    "15": (152, 153, 9, 3, "d3ed5072b660ed73"),
    # the open orders 28 times more, all refused, and 25 refused reads of the stop fewer
    "20": (124, 162, 9, 2, "2e9cbe519b2f3a9e"),
    # the open orders 24 times more, all refused, and NO_KNOWN_STOP told: 69 s bare, as before
    "24": (204, 148, 29, 3, "29b477871ae5bac6"),
    # the open orders asked for 14 times more, each refused by our own budget (LO-4)
    "29": (103, 118, 9, 1, "ddfb958da2615a58"),
    "34": (343, 65, 48, 0, "59ff6c9688e9fef0"),
}


def test_db3_a_cancel_our_own_budget_refuses_on_an_ordinary_day_goes_on_as_before_the_rule(tmp_path: Path) -> None:
    s = one_refused_cancel(tmp_path)
    assert any(what == "cancel limit" and not sent for _, what, _, sent in s.calls)
    assert s.done() == NIGHTS["one refused cancel"]


@pytest.mark.parametrize("seed", [int(k) for k in NIGHTS if k.isdigit()])
def test_db3_a_night_on_which_the_store_answers_is_the_night_before_the_rule(tmp_path: Path, seed: int) -> None:
    assert night(seed, tmp_path).done() == NIGHTS[str(seed)]


if __name__ == "__main__":
    import sys

    for key in ["one refused cancel", *(sys.argv[1:] or [k for k in NIGHTS if k.isdigit()])]:
        with tempfile.TemporaryDirectory() as d:
            got = (night(int(key), Path(d)) if key.isdigit() else one_refused_cancel(Path(d))).done()
        print(f'    "{key}": {got},'.replace("'", '"'), flush=True)
