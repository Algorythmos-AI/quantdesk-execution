"""late_view.py: an ordinary sale (the bot's exit, or the stop) is told by the stream or by the sell's own answer, and the broker's positions show
the sold lot for a few seconds more. Does the service page UNKNOWN_POSITION and disarm? One trade, one contract, strict and lax."""
import dataclasses
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from dbsim import Sim  # noqa: E402
from doubles.rig import OCC  # noqa: E402
from quantdesk_execution.broker.stream import TradeUpdate  # noqa: E402


def go(what: str, told: str, second: str, late: float, lax: bool, wait: float) -> str:
    with tempfile.TemporaryDirectory() as d:
        s = Sim(Path(d))
        r, b = s.r, s.r.b
        b.holds_lots_back = not lax
        s.poll()
        old = [dataclasses.replace(p, qty_available=1) for p in type(b).positions(b)]
        till = [0.0]
        one, many, place = b.position, b.positions, b.place
        b.position = lambda x: old[0] if r.clock().timestamp() < till[0] else one(x)
        b.positions = lambda *a, **k: list(old) if r.clock().timestamp() < till[0] else many(*a, **k)

        def sold(oid: str) -> None:
            b.fill(oid, "1.90")
            till[0] = r.clock().timestamp() + late

        def answered(req):
            out = place(req)
            if told == "answer" and req.side == "sell" and req.type == "limit":
                sold(out.id)
                return type(b).get(b, out.id)
            return out

        b.place = answered
        n = len(b.orders)
        r.pages.clear()
        post = lambda kind, why, px: r.submit(r.intent(kind, engine="options_clone", option=True, qty=1, limit=px, stop=None, reason=why,
                                                       otype="limit" if kind == "exit" else "market"))
        if what == "exit":
            post("exit", "TARGET", 1.9)
            x = s.working("limit")[0] if told == "stream" else None
        else:
            x = s.working("stop")[0]
        if told == "stream":
            r.clock.sleep(wait)
            sold(x.id)
            r.gw.on_trade_update(TradeUpdate("fill", b.view(x), Decimal("1.90"), 1, 0, "x", ""))
        if second != "none":
            r.clock.sleep(0.2)
            try:
                a = post("flatten", "EOD", None) if second == "flatten" else post("exit", "EOD", 1.8)
                ans = f"{a.status} {getattr(a, 'flat', '')} {' '.join(a.codes)}"
            except Exception as e:  # noqa: BLE001
                ans = f"{type(e).__name__} {e}"[:60]
        else:
            ans = "-"
        sent = [(o.type, o.qty, o.status) for o in list(b.orders.values())[n:]][1 if what == "exit" else 0:]
        for _ in range(8):
            s.poll()
        off = any("DISARM" in p for p in r.pages)
        return f"{what:4} told by {told:6} then {second:7} positions late {late:4.1f} wait {wait} {'lax' if lax else 'strict':6} | {'DISARMED' if off else 'armed'} | more orders {sent} | answer {ans} | {s.t.state} | {' '.join(dict.fromkeys(r.pages))}"


for what, told in (("exit", "stream"), ("exit", "answer"), ("stop", "stream")):
    for second in ("none", "exit", "flatten"):
        for late in (0.0, 1.0, 2.0, 3.0, 5.0, 10.0):
            for lax in (False, True):
                for wait in (0.3, 1.5):
                    if told == "answer" and wait > 1:
                        continue
                    try:
                        print(go(what, told, second, late, lax, wait), flush=True)
                    except Exception as e:  # noqa: BLE001
                        print(what, told, second, late, lax, wait, "ERROR", type(e).__name__, str(e)[:200], flush=True)
