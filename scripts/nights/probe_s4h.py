"""S4h: a refusal because the lots are held (LO-16), and a cancel whose answer was lost (LO-15), attacked."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.kill import KillState

from doubles.real_reads import RealReads
from doubles.rig import OCC, Rig
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from unit.test_gone_by_the_views import _bought
from unit.test_refused_second_stop import UNCOVERED, _cancel_does_not_land, _hidden, _refuses
from unit.test_t1_t2_exit_and_restart import ENGINE, exit_intent, is_stop, opened, polls


def on_sale(r: Rig) -> tuple[int, int, int]:
    w = [x for x in r.b.working(OCC) if x.side == "sell" and x.status != "held"]
    return r.b.held_qty(OCC), sum(x.qty - x.filled for x in w if x.type == "stop"), sum(x.qty - x.filled for x in w)


def go(r: Rig, seconds: float, every: float, each: Any = None) -> tuple[list[Any], float]:
    """What changed at the broker, and the longest stretch with a lot under no order at all."""
    t0, log, bare, worst = r.clock(), [], 0.0, 0.0
    while (at := (r.clock() - t0).total_seconds()) < seconds:
        if each is not None:
            each()
        polls(r, every, every=every)
        s, now = on_sale(r), (r.clock() - t0).total_seconds()
        bare = bare + now - at if s[2] < s[0] else 0.0
        worst = max(worst, bare)
        if not log or log[-1][1] != s:
            log.append((round(now, 1), s))
    return log[:14], round(worst, 1)


def notes(t: Any, n: int = 200) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in t.notes[-n:]:
        out[x[1]] = out.get(x[1], 0) + 1
    return out


def end(r: Rig) -> str:
    sold = sum(f.qty for f in r.b.fill_log if f.side == "sell")
    got = sum(f.qty for f in r.b.fill_log if f.side == "buy")
    return "OVER" if sold > got else "ok"


@pytest.mark.parametrize("every", [2.0, 5.0])
def test_h1_the_lost_exit_holds_the_lot(tmp_path: Path, every: float) -> None:
    """The sell rests at the broker, its answer was lost, every read of it says 404 and no list has it. The first stop
    ended by its own answer. The positions are honest. After 400 s everything is shown again."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    refused, plain, lost, on = _refuses(r, UNCOVERED), r.b.place, list[str](), [True]
    net = RealReads(r)

    def place(req: Any) -> Any:
        if req.side == "sell" and req.type == "limit" and not lost:
            lost.append(plain(req).id)
            raise TransportError("ReadTimeout")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]

    def change(kind: str, key: str, body: Any) -> Any:
        if not on[0] or not lost:
            return body
        if kind in ("id", "cid"):
            return None if body["id"] == lost[0] else body
        return [x for x in body if x["id"] != lost[0]]

    net.change = change
    r.submit(exit_intent(r))
    log, worst = go(r, 400, every)
    print(f"\nH1 every {every} hidden: {end(r)} {log} worst {worst} rerests {t.rerests} given up {t.protect_given_up} "
          f"sell refusals {t.sell_refusals} blocked {t.sell_blocked} refused {[x.type for x in refused]} {notes(t)}")
    on[0] = False
    log, worst = go(r, 300, every)
    print(f"H1 every {every} shown: {end(r)} {log} worst {worst} given up {t.protect_given_up} armed {r.gw.armed()} "
          f"pages {sorted({p for p in r.pages if '_T' not in p})}")


@pytest.mark.parametrize("how", ["kill3", "exit"])
def test_h2_a_close_beside_a_stop_settled_as_never_arrived(tmp_path: Path, how: str) -> None:
    r, t = _bought(tmp_path)
    refused, plain, sent = _refuses(r, UNCOVERED), r.b.place, list[str]()

    def place(req: Any) -> Any:
        if is_stop(req) and not sent:
            sent.append(plain(req).id)
            _hidden(r, sent[0], says_404=True)
            raise TransportError("ReadTimeout")
        return plain(req)

    r.b.place = place  # type: ignore[method-assign]
    r.b.fill(t.entry_cid, "2.00")
    polls(r, 60, every=2.0)
    if how == "kill3":
        r.kill(int(KillState.FLATTEN), ENGINE)
    n, t0, times = len(refused), r.clock(), list[float]()

    def each() -> None:
        if how == "exit" and t.active:
            r.submit(exit_intent(r))
        while len(times) < len(refused) - n:
            times.append(round((r.clock() - t0).total_seconds()))

    log, worst = go(r, 300, 2.0, each)
    print(f"\nH2 {how}: {end(r)} {log} refused {len(refused) - n} in 300 s at {times} "
          f"sell refusals {t.sell_refusals} blocked {t.sell_blocked} {notes(t)}"
          f" pages {sorted({p for p in r.pages if '_T' not in p})}")


@pytest.mark.parametrize("asks", ["every 2 s", "every 5 s", "every 10 s", "every 30 s", "once", "kill3", "stop move"])
@pytest.mark.parametrize("lands", ["after the refusal", "answer lost", "answered"])
def test_h3_how_long_bare(tmp_path: Path, lands: str, asks: str) -> None:
    """The gateway polls every 2 s. A close (or a stop move) cancels the stop. No lookup and no history answers any
    more; open orders and positions do, honestly once the cancel has landed. It lands right after the first refusal, or
    at once (its answer lost, or answered). Nobody buys. `under`: seconds until a stop rests again."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    own = t.stop_broker_id
    refused = _refuses(r, UNCOVERED)
    if lands == "after the refusal":
        _cancel_does_not_land(r, own)
    else:
        net, plain = RealReads(r), r.b.cancel

        def cancel(oid: str, **kw: Any) -> None:
            plain(oid, **kw)
            if oid == own:
                net.dead = lambda kind, key: kind in ("id", "cid", "list")
                if lands == "answer lost":
                    raise TransportError("ReadTimeout")

        r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    done: list[int] = []
    n = [0]
    if asks == "kill3":
        r.kill(int(KillState.FLATTEN), ENGINE)
    step = {"every 2 s": 1, "every 5 s": 2.5, "every 10 s": 5, "every 30 s": 15}.get(asks, 0)
    places: list[tuple[float, str]] = []
    t0, put = r.clock(), r.b.place

    def place(req: Any) -> Any:
        places.append((round((r.clock() - t0).total_seconds()), req.type))
        return put(req)

    r.b.place = place  # type: ignore[method-assign]

    def each() -> None:
        if refused and not done and lands == "after the refusal":
            done.append(1)
            r.b._cancel_now(r.b.orders[own])
        if t.active and ((step and n[0] % step < 1) or (asks == "once" and n[0] == 0)):
            r.submit(exit_intent(r))
        if asks == "stop move" and n[0] == 0:
            r.submit(r.intent("protect", engine=ENGINE, option=True, stop=1.7, reason="TRAIL"))
        n[0] += 1

    log, worst = go(r, 300, 2.0, each)
    print(f"\nH3 {lands}, asked {asks}: {end(r)} {log[:5]} worst bare {worst} first sends {places[:4]} "
          f"{ {k: v for k, v in notes(t).items() if 'BUDGET' in k or 'HELD' in k or 'UNCONF' in k} }")


@pytest.mark.parametrize("text", ["other", "held"])
def test_h4_after_the_give_up(tmp_path: Path, text: str) -> None:
    """The stop ends by itself. The broker refuses four stops in a row and is well from then on; nobody buys."""
    r, t = opened(tmp_path)
    polls(r, 4, every=2.0)
    plain, left = r.b.place, [4]
    RealReads(r)
    charged = r.b.place

    def place(req: Any) -> Any:
        if is_stop(req) and left[0]:
            left[0] -= 1
            raise BrokerRejected(403, UNCOVERED if text == "held" else "forbidden")
        return charged(req)

    r.b.place = place  # type: ignore[method-assign]
    r.b._cancel_now(r.b.orders[t.stop_broker_id])
    log, worst = go(r, 600, 2.0)
    print(f"\nH4 {text}: {end(r)} {log} sells tried {len(t.exit_cids)} stops tried {len(t.protect_cids)} worst {worst} given up {t.protect_given_up} rerests {t.rerests} {notes(t)}")
