"""The host clock is truly 3 s off and the broker's clock answers slowly: does it disarm, how long do entries go on?"""
import datetime as dt
import pytest
from probe_sf_lib import *


@pytest.mark.parametrize("skew", [3, -3, 10, -10])
@pytest.mark.parametrize("slow", [0.0, 2.0, 5.0])
def test_skew(tmp_path, monkeypatch, skew, slow):
    h = H(tmp_path, monkeypatch)
    r = h.r
    h.opened()
    r.b.clock_skew = dt.timedelta(seconds=skew)
    real = r.b.clock
    def clock():
        r.clock.sleep(slow / 2)
        c = real()
        r.clock.sleep(slow / 2)
        return c
    r.b.clock = clock
    r.quotes.set("NEW", "19.99", "20.01")
    t0, last_ok, dis, code = r.clock(), None, None, []
    for i in range(120):
        h.polls(1)
        at = (r.clock() - t0).total_seconds()
        if dis is None and "CLOCK_SKEW" in {str(x) for x in r.gw.disarmed}:
            dis = at
        if i % 5 == 0:
            r.beat()
            res = r.submit(r.intent(symbol="NEW", qty=1, limit=20.0, stop=19.0, ttl=1))
            if res.status == "accepted":
                last_ok = at
            else:
                code = res.codes
    print("CLOCK", dict(skew=skew, slow=slow), "disarmed at", dis, "last entry accepted at", last_ok, "last codes", code[:4])
