from __future__ import annotations

from pathlib import Path

from doubles.rig import Rig


def test_arm_enter_fill_and_the_oto_leg_protects(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed(), (r.gw.arm_refused, r.gw.disarmed)
    _, t = r.entered()
    assert t.state == "open" and t.filled_qty == 10
    assert t.stop_is_leg and r.b.orders[t.stop_broker_id].status == "new"
