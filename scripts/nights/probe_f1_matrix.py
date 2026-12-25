"""Reviewer probe (uncommitted): full disk x death point x sell fate x restart, on whatever source is on sys.path.

Run as a script:  PYTHONPATH=<src>:tests python tests/probe_f1_matrix.py <label> [scenario ...]
It prints one JSON line per (scenario, disk, fate, after, drive, holder) cell: the worst over every death point.

What is measured, by what the broker saw (never by how the gateway got there):
  oversell   a sell was SENT for more than the account held free of other working sells (the double refuses it, a
             real broker might not): an attempt at a double sell
  multi      two limit/market sells of the symbol working at once
  sold_over  more sold than bought
  bare       polls in a row, after the restart, with lots held and not all of them under a stop or a working sell
  bare_end   lots held and not covered when the run ends
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from multiprocessing import Pool
from pathlib import Path
from typing import Any

from quantdesk_core import ledger

from doubles.rig import Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import BrokerRejected
from quantdesk_execution.oms.trades import TradeStore
from quantdesk_execution.types import OrderRequest

SYM, LOTS, POLL_S = "ABC", 10, 2.0
os.fsync = lambda fd: None  # type: ignore[assignment]  # the probe needs no durability; 18 workers on one disk do


class Died(BaseException):
    """The process ends here."""


class Faults:
    def __init__(self) -> None:
        self.trades_full = False
        self.journal_full = False
        self.die_at: int | None = None
        self.events = 0
        self.kinds: list[str] = []
        self._save, self._append = TradeStore.save, ledger.append
        f = self

        def save(store: TradeStore, t: Any, *a: Any, **k: Any) -> Any:
            if f.trades_full:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            return f._save(store, t, *a, **k)

        def append(path: Path, rec: Any) -> Any:
            if f.journal_full:
                raise ledger.LedgerWriteError("no space left on device")
            out = f._append(path, rec)
            f.tick("journal")
            return out

        TradeStore.save = save  # type: ignore[method-assign]
        ledger.append = append  # type: ignore[assignment]

    def tick(self, what: str) -> None:
        self.events += 1
        self.kinds.append(what)
        if self.die_at is not None and self.events == self.die_at:
            self.die_at = None
            raise Died(what)

    def close(self) -> None:
        TradeStore.save = self._save  # type: ignore[method-assign]
        ledger.append = self._append  # type: ignore[assignment]


def committed(r: Rig, sym: str) -> int:
    return sum(
        x.qty - x.filled
        for x in r.b.orders.values()
        if x.symbol == sym and x.side == "sell" and statuses.can_fill(x.status) and x.status != "held"
    )


def covered(r: Rig) -> bool:
    held = r.b.held_qty(SYM)
    return held <= 0 or committed(r, SYM) >= held


def wire(r: Rig, f: Faults, seen: dict[str, Any]) -> None:
    place, cancel = r.b.place, r.b.cancel

    def p(req: OrderRequest) -> Any:
        if req.side == "sell":
            free = r.b.held_qty(req.symbol) - committed(r, req.symbol)
            if req.qty > free and req.client_order_id not in r.b.by_cid:
                seen["oversell"].append([seen["phase"], req.type, req.qty, r.b.held_qty(req.symbol), free])
        try:
            return place(req)
        finally:
            f.tick("place")

    def c(oid: str, **k: Any) -> Any:
        out = cancel(oid, **k)
        f.tick("cancel")
        return out

    r.b.place = p  # type: ignore[method-assign]
    r.b.cancel = c  # type: ignore[method-assign]

    def on_sleep() -> None:
        check(r, seen)
        f.tick("sleep")

    r.clock.on_sleep.append(on_sleep)


def check(r: Rig, seen: dict[str, Any]) -> None:
    working = [x for x in r.b.working(SYM) if x.type in ("limit", "market")]
    if len(working) > 1:
        seen["multi"] += 1
    if sum(x.qty for x in r.b.fill_log if x.side == "sell") > LOTS or r.b.held_qty(SYM) < 0:
        seen["sold_over"] += 1


def exit_doc(r: Rig, qty: int = LOTS, limit: float = 19.98) -> dict[str, Any]:
    return r.intent("exit", qty=qty, limit=limit, stop=None)


def flatten_doc(r: Rig) -> dict[str, Any]:
    return r.intent("flatten", qty=LOTS, limit=None, stop=None, otype="market", reason="KILL")


def polls(r: Rig, n: int, each: Callable[[], None] = lambda: None) -> None:
    for _ in range(n):
        r.clock.sleep(POLL_S)
        r.beat()
        try:
            r.gw.poll()
        except Exception as e:  # noqa: BLE001 — the serving loop goes on to the next poll; counted
            r.pages.append(f"POLL_RAISED_{type(e).__name__}")
        each()


def submit(r: Rig, doc: dict[str, Any]) -> Any:
    try:
        return r.submit(doc)
    except Exception as e:  # noqa: BLE001
        r.pages.append(f"SUBMIT_RAISED_{type(e).__name__}")
        return None


# ---- scenarios: prep(r, ctx) is run on a healthy disk; the returned act runs with the fault and the death armed ----
Ctx = dict[str, Any]


def _fills(r: Rig) -> None:
    r.fill_sells_when_sleeping(SYM)


def s_exit_fill(r: Rig, c: Ctx) -> Callable[[], None]:
    _fills(r)
    c["doc"] = exit_doc(r)
    return lambda: (submit(r, c["doc"]), polls(r, 2))[1]


def s_exit_unfilled(r: Rig, c: Ctx) -> Callable[[], None]:
    c["doc"] = exit_doc(r)
    return lambda: (submit(r, c["doc"]), polls(r, 3))[1]


def s_exit_refused(r: Rig, c: Ctx) -> Callable[[], None]:
    def refuse(req: OrderRequest) -> None:
        if req.side == "sell" and req.type == "limit" and not c.get("restarted"):
            raise BrokerRejected(403, "refused")

    r.b.on_place.append(refuse)
    c["doc"] = exit_doc(r)
    return lambda: (submit(r, c["doc"]), polls(r, 2))[1]


def s_exit_unknown(r: Rig, c: Ctx) -> Callable[[], None]:
    """The sell is placed, its answer is lost and the broker's lookups and lists lag (hidden until `unhide`)."""

    def lose(req: OrderRequest) -> None:
        if req.side == "sell" and req.type == "limit" and not c.get("lost"):
            c["lost"] = True
            r.b.fail_next_place, r.b.lookup_lag, r.b.hide_new = "lost_response", 50, True
            c["reset"] = True

    def after(req: OrderRequest) -> None:  # the next order is normal again
        if c.pop("reset_now", False):
            r.b.lookup_lag, r.b.hide_new = 0, False
        if c.pop("reset", False):
            c["reset_now"] = True

    r.b.on_place.extend([lose, after])
    c["doc"] = exit_doc(r)

    def unhide() -> None:
        r.b.lookup_lag, r.b.hide_new = 0, False
        for x in r.b.orders.values():
            x.hidden, x.lag = False, 0

    c["unhide"] = unhide
    return lambda: (submit(r, c["doc"]), polls(r, 3))[1]


def s_partial_fill(r: Rig, c: Ctx) -> Callable[[], None]:
    _fills(r)
    c["doc"] = exit_doc(r, qty=4)
    return lambda: (submit(r, c["doc"]), polls(r, 2))[1]


def s_partial_unfilled(r: Rig, c: Ctx) -> Callable[[], None]:
    c["doc"] = exit_doc(r, qty=4)
    return lambda: (submit(r, c["doc"]), polls(r, 3))[1]


def s_flatten_fill(r: Rig, c: Ctx) -> Callable[[], None]:
    _fills(r)
    c["doc"] = flatten_doc(r)
    return lambda: (submit(r, c["doc"]), polls(r, 2))[1]


def s_flatten_unfilled(r: Rig, c: Ctx) -> Callable[[], None]:
    c["doc"] = flatten_doc(r)

    def act() -> None:
        for _ in range(3):
            submit(r, c["doc"])
            polls(r, 2)

    return act


def s_kill3_fill(r: Rig, c: Ctx) -> Callable[[], None]:
    _fills(r)
    c["doc"] = exit_doc(r)

    def act() -> None:
        r.kill(3)
        polls(r, 4)

    return act


def s_kill3_unfilled(r: Rig, c: Ctx) -> Callable[[], None]:
    c["doc"] = exit_doc(r)

    def act() -> None:
        r.kill(3)
        polls(r, 2)

    return act


def s_move(r: Rig, c: Ctx) -> Callable[[], None]:
    c["doc"] = exit_doc(r)
    move = r.intent("protect", stop=19.5, reason="TRAIL")
    return lambda: (submit(r, move), polls(r, 2))[1]


def s_move_slow(r: Rig, c: Ctx) -> Callable[[], None]:
    """The old stop's cancel lands late: the move is deferred and made at a later poll."""
    c["doc"] = exit_doc(r)
    move = r.intent("protect", stop=19.5, reason="TRAIL")

    def act() -> None:
        r.b.slow_cancel = True
        submit(r, move)
        polls(r, 1)
        r.b.slow_cancel = False
        r.b.settle()
        polls(r, 3)

    c["settle"] = lambda: (setattr(r.b, "slow_cancel", False), r.b.settle())
    return act


def s_stop_missing(r: Rig, c: Ctx) -> Callable[[], None]:
    c["doc"] = exit_doc(r)

    def act() -> None:
        r.b.cancel(r.b.resting_stops(SYM)[0].id)
        polls(r, 3)

    return act


def s_stop_partfill_exit(r: Rig, c: Ctx) -> Callable[[], None]:
    """The stop fills four lots, then the engine exits what is left."""
    _fills(r)
    c["doc"] = exit_doc(r)

    def act() -> None:
        r.b.fill(r.b.resting_stops(SYM)[0].id, "18.90", qty=4)
        submit(r, c["doc"])
        polls(r, 2)

    return act


SCENARIOS: dict[str, Callable[[Rig, Ctx], Callable[[], None]]] = {
    f.__name__[2:]: f
    for f in (
        s_exit_fill,
        s_exit_unfilled,
        s_exit_refused,
        s_exit_unknown,
        s_partial_fill,
        s_partial_unfilled,
        s_flatten_fill,
        s_flatten_unfilled,
        s_kill3_fill,
        s_kill3_unfilled,
        s_move,
        s_move_slow,
        s_stop_missing,
        s_stop_partfill_exit,
    )
}

FATES = ("asis", "fill", "partfill", "cancel", "stopfill")
DISKS = tuple(os.environ.get("PF1_DISKS", "trades,both").split(","))  # "none": a healthy disk
AFTERS = ("room", "full")
DRIVES = ("polls", "repost", "kill3")
HOLDERS = ("same", "new")


def one(scenario: str, disk: str, die_at: int | None, fate: str, after: str, drive: str, holder: str) -> dict[str, Any]:
    tmp = Path(tempfile.mkdtemp(prefix="pf1-", dir=os.environ.get("PF1_TMP")))
    f = Faults()
    seen: dict[str, Any] = {"oversell": [], "multi": 0, "sold_over": 0, "phase": "act"}
    out: dict[str, Any] = {"died": None}
    try:
        r = Rig(tmp)
        r.arm()
        r.entered()
        ctx: Ctx = {}
        act = SCENARIOS[scenario](r, ctx)
        wire(r, f, seen)
        f.trades_full, f.journal_full, f.die_at = disk != "none", disk == "both", die_at
        try:
            act()
        except Died as e:
            out["died"] = str(e)
        f.die_at = None
        out["events"] = f.events
        out["act_bare_end"] = not covered(r)
        out["act_pages"] = sorted(set(r.pages))
        if die_at == -1:  # only counting
            return out
        # ---- the market, while no process runs ----
        if "settle" in ctx:
            ctx["settle"]()
        lim = [x for x in r.b.working(SYM) if x.type in ("limit", "market")]
        if fate == "fill":
            for x in lim:
                r.b.fill(x.id, str(x.limit or "19.98"))
        elif fate == "partfill":
            for x in lim:
                if x.qty - x.filled >= 2:
                    r.b.fill(x.id, str(x.limit or "19.98"), qty=(x.qty - x.filled) // 2)
        elif fate == "cancel":
            for x in lim:
                r.b._cancel_now(x)
        elif fate == "stopfill":
            for x in r.b.resting_stops(SYM):
                r.b.fill(x.id, "18.90")
        # ---- the next process ----
        seen["phase"] = "next"
        ctx["restarted"] = True
        f.journal_full = False
        f.trades_full = after == "full"
        if holder == "new":
            r.holder = "execution.serve.2"
        pages_before = len(r.pages)
        r.restart()
        bare = worst = 0
        n = [0]

        def each() -> None:
            nonlocal bare, worst
            check(r, seen)
            bare = 0 if covered(r) else bare + 1
            worst = max(worst, bare)
            n[0] += 1
            if n[0] == 6 and "unhide" in ctx:
                ctx["unhide"]()
            if drive == "repost":
                submit(r, dict(ctx["doc"]))
                if n[0] % 5 == 0:
                    submit(r, exit_doc(r, limit=19.97 - n[0] / 1000))
            check(r, seen)

        if drive == "kill3":
            r.kill(3)
        if drive == "repost":
            submit(r, dict(ctx["doc"]))
            submit(r, exit_doc(r, limit=19.96))
        polls(r, 100 if scenario == "exit_unknown" else 80, each)
        ts = list(r.oms.trades.values())
        out.update(
            oversell=seen["oversell"],
            multi=seen["multi"],
            sold_over=seen["sold_over"],
            bare=worst,
            bare_end=not covered(r),
            held=r.b.held_qty(SYM),
            sold=sum(x.qty for x in r.b.fill_log if x.side == "sell"),
            stops=len(r.b.resting_stops(SYM)),
            working=len([x for x in r.b.working(SYM) if x.type in ("limit", "market")]),
            state=[t.state for t in ts],
            book_held=[t.held for t in ts],
            pages=sorted(set(r.pages[pages_before:])),
        )
        return out
    finally:
        f.close()
        shutil.rmtree(tmp, ignore_errors=True)


def cell(args: tuple[str, str, str, str, str, str]) -> dict[str, Any]:
    scenario, disk, fate, after, drive, holder = args
    events = one(scenario, disk, -1, fate, after, drive, holder)["events"]
    agg: dict[str, Any] = {
        "cell": list(args),
        "points": 0,
        "oversell": 0,
        "oversell_eg": None,
        "multi": 0,
        "sold_over": 0,
        "bare_max": 0,
        "bare_max_at": None,
        "bare_end": 0,
        "bare_end_at": [],
        "stuck": 0,
        "raised": 0,
        "error": 0,
        "error_eg": None,
    }
    for die_at in [*range(1, events + 1), None]:
        try:
            o = one(scenario, disk, die_at, fate, after, drive, holder)
        except Exception as e:  # noqa: BLE001
            agg["error"] += 1
            agg["error_eg"] = agg["error_eg"] or f"{die_at}: {type(e).__name__}: {e}"[:300]
            continue
        agg["points"] += 1
        if o["oversell"]:
            agg["oversell"] += 1
            agg["oversell_eg"] = agg["oversell_eg"] or [die_at, o["died"], o["oversell"][:3]]
        agg["multi"] += bool(o["multi"])
        agg["sold_over"] += bool(o["sold_over"])
        if o["bare"] > agg["bare_max"]:
            agg["bare_max"], agg["bare_max_at"] = o["bare"], [die_at, o["died"]]
        if o["bare_end"]:
            agg["bare_end"] += 1
            if len(agg["bare_end_at"]) < 3:
                agg["bare_end_at"].append([die_at, o["died"], o["held"], o["stops"], o["working"], o["state"]])
        # the books say lots are held that the account does not hold, or the reverse, at the end
        agg["stuck"] += sum(o["book_held"]) != o["held"]
        agg["raised"] += any(p.startswith(("POLL_RAISED", "SUBMIT_RAISED")) for p in o["pages"])
    return agg


def main(argv: list[str]) -> None:
    label = argv[1]
    scen = argv[2:] or list(SCENARIOS)
    quick = os.environ.get("PF1_QUICK") == "1"
    cells = [
        (s, d, fa, af, dr, ho)
        for s in scen
        for d in DISKS
        for fa in FATES
        for af in (("room",) if quick else AFTERS)
        for dr in DRIVES
        for ho in (("same",) if quick else HOLDERS)
    ]
    with Pool(int(os.environ.get("PF1_PROCS", "14"))) as pool:
        for agg in pool.imap_unordered(cell, cells, chunksize=1):
            agg["label"] = label
            print(json.dumps(agg), flush=True)


if __name__ == "__main__":
    main(sys.argv)
