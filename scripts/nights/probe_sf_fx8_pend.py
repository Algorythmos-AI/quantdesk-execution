"""FX-8: a stop shown late whose cancel the broker takes and never carries out (pending_cancel for ever)."""
from probe_sf_lib import *


@pytest.mark.parametrize("other", [0, 10])
@pytest.mark.parametrize("sells", [False, True])
def test_pend(tmp_path, monkeypatch, other, sells):
    h = H(tmp_path, monkeypatch)
    r = h.r
    h.opened()
    h.full = {"journal", "trade"}
    r.submit(r.intent("protect", stop=19.5, reason="TRAIL"))
    late = [o for o in r.b.resting_stops(SYM)][0]
    late.hidden, late.lag = True, 10**6
    r.b.pos[SYM][0] += 10
    h.full = set()
    h.restart(120)
    h.polls(5)
    r.b.pos[SYM][0] += other - 10
    late.hidden, late.lag = False, 0
    inner, asked = r.b.cancel, []

    def cancel(i, **kw):
        if i == late.id:
            asked.append(r.clock())
            late.status = "pending_cancel"
            return None
        return inner(i, **kw)
    r.b.cancel = cancel
    n0, t0, first = len(r.pages), r.clock(), {}
    for i in range(600):
        h.polls(1)
        if sells and i == 100:
            for o in r.b.resting_stops(SYM):
                if o.id != late.id:
                    r.b.fill(o.id, "19.0")
        if sells and i == 150 and late.status == "pending_cancel":
            late.status = "new"
            r.b.fill(late.id, "18.9")
        for p in r.pages[n0:]:
            first.setdefault(p, (r.clock() - t0).total_seconds())
    t = h.T()
    print(f"\\nRESULT other={other} sells={sells}: 1200 s: asked at {[(x - t0).total_seconds() for x in asked]}; {t.state} held {t.held} sells {t.sells}; at broker {r.b.held_qty(SYM)}; {h.orders()}; viol {h.viol[:2]}\\n   pages {first}")
