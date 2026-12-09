"""E5: the armed marker (`<data>/armed`, read by the host's deploy helpers) always says what `Gateway.armed()` says.

A marker left on disk by a process that ended while armed is taken away at the first poll of the next one unless
that poll restores the arming; nothing that leaves the gateway unarmed leaves the marker on."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from doubles.rig import Rig


def _left_armed(tmp_path: Path) -> Rig:
    """A gateway that was armed, and whose process then ended: the marker is still on the disk."""
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed() and (r.data / "armed").exists()
    return r


def test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_source_has_no_arming(
    tmp_path: Path,
) -> None:
    r = _left_armed(tmp_path)
    r.arm_record = None  # the owner disarmed while the gateway was down
    r.restart()
    assert (r.data / "armed").exists() and not r.gw.armed()  # nothing is armed, and the marker says it is
    r.gw.poll()
    assert not r.gw.armed() and not (r.data / "armed").exists()


def test_e5_a_marker_with_no_gateway_behind_it_at_all_is_gone_after_one_poll(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    (r.data / "armed").write_text("2026-12-01T00:00:00Z\n", encoding="utf-8")
    r.gw.poll()
    assert not r.gw.armed() and not (r.data / "armed").exists()


def test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_source_is_unreachable(
    tmp_path: Path,
) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    r.arm_down = True
    r.gw.poll()
    assert not r.gw.armed() and r.gw.arm_source_ok is False and not (r.data / "armed").exists()
    r.arm_down = False  # the source is back and the arming still stands: restored, and the marker with it
    r.beat()
    r.gw.poll()
    assert r.gw.armed() and (r.data / "armed").exists()


def test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_arm_record_is_invalid(
    tmp_path: Path,
) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    r.arm_record = {"schema": "quantdesk/control@1", "type": "arm"}  # not a record anything arms from
    r.gw.poll()
    assert not r.gw.armed() and r.gw.arm_refused == ["ARM_INVALID"] and not (r.data / "armed").exists()


def test_e5_a_marker_left_from_before_a_restart_is_gone_after_one_poll_when_the_pre_arm_checks_refuse_the_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    monkeypatch.setattr(r.gw, "_calendar_ok", lambda: False)  # refuses an arming; disarms nothing
    r.gw.poll()
    assert (
        not r.gw.armed()
        and "CALENDAR_NOT_COVERED" in r.gw.arm_refused
        and r.gw.disarmed == {}
        and not (r.data / "armed").exists()
    )


def test_e5_a_new_arming_the_pre_arm_checks_refuse_leaves_no_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    monkeypatch.setattr(r.gw, "_calendar_ok", lambda: False)  # refuses an arming; disarms nothing
    r.arm_record = r.arm_doc(per_trade_max_loss_usd=150)  # a record the journal has not seen
    r.gw.poll()
    assert (
        not r.gw.armed()
        and "CALENDAR_NOT_COVERED" in r.gw.arm_refused
        and r.gw.disarmed == {}
        and not (r.data / "armed").exists()
    )


def test_e5_a_restore_that_passes_keeps_the_marker_on_and_an_armed_gateway_keeps_it_poll_after_poll(
    tmp_path: Path,
) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    r.beat()
    r.gw.poll()  # the first poll has no reconciled view yet: the restore waits, and the marker stays on for it
    assert not r.gw.armed() and r.gw.arm_refused == ["RECONCILE_UNCLEAN"] and (r.data / "armed").exists()
    for _ in range(3):
        r.beat()
        r.gw.poll()
        assert r.gw.armed() and (r.data / "armed").exists()
    r.arm_down = True  # armed in this process, the source unreachable: still what `armed()` says
    r.gw.poll()
    assert (r.data / "armed").exists() is r.gw.armed()


def test_e5_a_restore_with_the_session_s_disarm_leaves_no_marker(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    r.gw.disarm("LATCH")
    (r.data / "armed").write_text("left behind\n", encoding="utf-8")  # as if the unlink had not reached the disk
    r.restart()
    r.beat()
    r.gw.poll()
    r.gw.poll()  # restored with its disarm: an arming is held, and the gateway is not armed
    assert r.gw.arming is not None and not r.gw.armed() and "LATCH" in r.gw.disarmed
    assert not (r.data / "armed").exists()


def test_e5_an_arming_that_ends_at_its_expiry_takes_the_marker_with_it(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    assert r.gw.arming is not None
    r.clock.t = r.gw.arming.expires_at
    r.gw.poll()
    assert not r.gw.armed() and not (r.data / "armed").exists()
    r.restart()
    (r.data / "armed").write_text("left behind\n", encoding="utf-8")
    r.gw.poll()  # the record is still what the api serves, and it has expired: nothing is restored
    assert not r.gw.armed() and not (r.data / "armed").exists()


def test_e5_a_gateway_that_does_not_hold_the_lease_never_takes_the_marker_away(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    # another process holds the account's lease: the marker on this disk may be that one's
    r.lease_store.rows["live-main"] = ["execution-2", 7, r.clock() + dt.timedelta(minutes=5)]
    r.arm_record = None
    for _ in range(3):
        r.gw.poll()
    assert not r.gw.armed() and (r.data / "armed").exists()
    r.lease_store.rows["live-main"][2] = r.clock()  # that lease has ended: this gateway takes it, and tidies up
    r.gw.poll()
    assert not r.gw.armed() and not (r.data / "armed").exists()


def test_e5_a_gateway_on_a_read_only_journal_never_takes_the_marker_away(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    r.gw.j.read_only = True  # a scheduled job's gateway, beside the serving one
    r.arm_record = None
    r.gw.poll()
    assert not r.gw.armed() and (r.data / "armed").exists()


def test_e5_an_armed_gateway_whose_marker_is_missing_writes_it_again_and_does_not_rewrite_one_that_is_there(
    tmp_path: Path,
) -> None:
    r = _left_armed(tmp_path)
    (r.data / "armed").unlink()
    r.beat()
    r.gw.poll()
    assert r.gw.armed() and (r.data / "armed").exists()
    (r.data / "armed").write_text("as written at the arming\n", encoding="utf-8")
    r.beat()
    r.gw.poll()
    assert (r.data / "armed").read_text(encoding="utf-8") == "as written at the arming\n"


def test_e5_a_restore_that_waits_for_the_first_reconcile_keeps_the_marker_only_for_the_journal_s_own_arming(
    tmp_path: Path,
) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    r.arm_record = r.arm_doc(per_trade_max_loss_usd=150)  # another record: a new arming, not a restore
    r.gw.poll()
    assert not r.gw.armed() and r.gw.arm_refused == ["RECONCILE_UNCLEAN"] and not (r.data / "armed").exists()


def test_e5_a_restore_that_waited_and_whose_arming_is_then_withdrawn_loses_the_marker(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    kept = r.arm_record
    r.restart()
    r.gw.reconcile_clean = False
    r.gw.poll()
    assert (r.data / "armed").exists() and r.gw.arm_refused == ["RECONCILE_UNCLEAN"]
    r.arm_record = None  # the refusal noted at the last poll says nothing about this one
    r.gw.poll()
    assert not r.gw.armed() and not (r.data / "armed").exists()
    r.arm_record = kept
    r.arm_down = True  # and a source that cannot be read is no pending restore either
    (r.data / "armed").write_text("left behind\n", encoding="utf-8")
    r.gw.poll()
    assert not r.gw.armed() and not (r.data / "armed").exists()


def test_e5_a_marker_left_from_before_a_restart_stays_while_a_trade_is_open(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    r.entered()
    r.arm_record = None  # the owner disarmed while the gateway was down, with the position still held
    r.restart()
    for _ in range(3):
        r.beat()
        r.gw.poll()
        assert not r.gw.armed() and r.gw.oms.active() and (r.data / "armed").exists()
    for x in r.gw.oms.active():
        x.state = "closed"
    r.gw.poll()
    assert not r.gw.oms.active() and not (r.data / "armed").exists()  # flat and unarmed: gone


@pytest.mark.parametrize("how", ["lease", "read_only"])
def test_e5_a_second_gateway_that_disarms_never_takes_the_serving_one_s_marker(tmp_path: Path, how: str) -> None:
    r = _left_armed(tmp_path)
    r.restart()
    if how == "lease":
        r.lease_store.rows["live-main"] = ["execution-2", 7, r.clock() + dt.timedelta(minutes=5)]
        r.gw.lease.acquire()
        assert not r.gw.lease.ok()
    else:
        r.gw.j.read_only = True
    r.gw.disarm("CONTRACT_MISMATCH")
    assert "CONTRACT_MISMATCH" in r.gw.disarmed and (r.data / "armed").exists()
    r.gw._marker(False)  # whichever caller: the expiry, an arming withdrawn, a restore with its disarms
    assert (r.data / "armed").exists()
    (r.data / "armed").unlink()
    r.gw._marker(True)  # nor does it write one
    assert not (r.data / "armed").exists()


def test_e5_the_gateway_that_holds_the_lease_takes_the_marker_away_when_it_disarms(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    r.gw.disarm("LATCH")
    assert not r.gw.armed() and not (r.data / "armed").exists()


def test_e5_a_gateway_that_disarms_with_a_trade_open_keeps_the_marker_until_the_trade_is_closed(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    r.entered()
    r.gw.disarm("LATCH")
    assert not r.gw.armed() and r.gw.oms.active() and (r.data / "armed").exists()
    r.arm_record = None  # the arming withdrawn as well: still managing the position
    r.gw.poll()
    assert r.gw.arming is None and (r.data / "armed").exists()
    for x in r.gw.oms.active():
        x.state = "closed"
    r.gw.poll()
    assert not (r.data / "armed").exists()


def test_e5_an_arming_that_expires_with_a_trade_open_keeps_the_marker(tmp_path: Path) -> None:
    r = _left_armed(tmp_path)
    r.entered()
    assert r.gw.arming is not None
    r.clock.t = r.gw.arming.expires_at
    r.beat()
    r.gw.poll()
    assert r.gw.arming is None and r.gw.oms.active() and (r.data / "armed").exists()
