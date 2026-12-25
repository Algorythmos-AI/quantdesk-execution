"""The 18 cases of test_lost_sell, told apart: sold more than bought, or only on sale twice, before or after x0 is shown."""
from probe_sf_lib import *
from probe_sf_lost import crash_with_sell_out, sold


@pytest.mark.parametrize("lax,others", [(True, 0), (False, 10), (True, 10)])
@pytest.mark.parametrize("seen", ["never", "later"])
@pytest.mark.parametrize("after", ["kill3", "exit", "nothing"])
def test_triage(tmp_path, monkeypatch, lax, others, seen, after):
    h = H(tmp_path, monkeypatch, lax=lax)
    crash_with_sell_out(h)
    x0 = [o for o in h.r.b.working(SYM)][0]
    if others:
        h.r.b.pos[SYM][0] += others
    x0.hidden, x0.lag = True, 10**6
    h.full = set()
    h.restart(120)
    h.polls(3)
    if after == "exit":
        h.exit(19.97)
    if after == "kill3":
        h.r.kill(3)
    h.polls(20)
    v0 = len(h.viol)
    if seen == "later":
        x0.hidden, x0.lag = False, 0
    h.polls(5)
    v1, st = len(h.viol), x0.status
    if statuses.can_fill(x0.status):
        h.r.b.fill(x0.id, "19.98")
    h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.9")
    h.polls(60)
    d = sold(h)
    print(f"TRIAGE lax={lax} others={others} seen={seen} after={after}: bought {d['bought']} sold {d['sold']} | x0 {st} after 5 polls | on sale twice: before shown {v0}, in the 5 polls {v1 - v0}, later {len(h.viol) - v1} | {h.T().state}")
