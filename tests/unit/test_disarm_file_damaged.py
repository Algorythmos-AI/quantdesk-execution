"""A disarm the journal could not take is in `disarms.json` alone (E18). A restart that finds the file there and cannot
read it does not know what it held: his arming comes back disarmed, never armed (FV-2)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core.safety import DisarmReason

from doubles.rig import Rig
from quantdesk_execution.outbox.journal import JournalError

DAMAGE = {
    "empty": "",
    "torn": '{"arm": "x", "codes": {"RECONC',
    "null": "null",
    "a list": "[]",
    "no codes": '{"arm": null}',
    "codes null": '{"arm": null, "codes": null}',
    "codes a list": '{"arm": null, "codes": []}',
    "no arming": '{"codes": {}}',
    "arming a number": '{"arm": 7, "codes": {}}',
    "too deep": "[" * 200_000,
}


def _polls(r: Rig, n: int) -> None:
    for _ in range(n):
        r.clock.sleep(2)
        r.beat()
        r.gw.poll()


def _rows(r: Rig) -> list[str]:
    """The disarms in the journal since his arming (a new journal begins with one, the owner's)."""
    recs = r.journal.records()
    armed = max(i for i, x in enumerate(recs) if x.get("type") == "arm")
    return [x["reason_code"] for x in recs[armed:] if x.get("type") == "disarm"]


def _disarmed_in_the_file_alone(tmp: Path) -> Rig:
    r = Rig(tmp)
    r.arm()
    real = r.journal.append

    def append(rec: Any, *a: Any, **k: Any) -> Any:
        if rec.get("type") == "disarm":
            raise JournalError("disk")
        return real(rec, *a, **k)

    r.journal.append = append  # type: ignore[method-assign, assignment]
    r.gw.disarm(DisarmReason.RECONCILE_MISMATCH)
    assert not r.gw.armed() and _rows(r) == []
    return r


def _refused(r: Rig) -> None:
    got = r.submit(r.intent(symbol="ABC"))
    assert got.status == "refused" and any(c.startswith("DISARMED_") for c in got.codes)


@pytest.mark.parametrize("damage", list(DAMAGE))
def test_fv2_a_damaged_file_never_brings_the_arming_back_armed(tmp_path: Path, damage: str) -> None:
    r = _disarmed_in_the_file_alone(tmp_path)
    (r.data / "disarms.json").write_text(DAMAGE[damage], encoding="utf-8")
    r.disarm_reports.clear()
    r.restart()
    _polls(r, 5)
    assert r.gw.arming is not None and not r.gw.armed() and list(r.gw.disarmed) == ["JOURNAL_FAILURE"]
    assert r.pages.count("DISARMED_JOURNAL_FAILURE") == 1
    assert [x["reason_code"] for x in r.disarm_reports] == ["RECONCILE_MISMATCH", "JOURNAL_FAILURE"]  # both are told
    assert not (r.data / "armed").exists()
    _refused(r)
    assert _rows(r) == ["JOURNAL_FAILURE"]
    assert list(json.loads((r.data / "disarms.json").read_text(encoding="utf-8"))["codes"]) == ["JOURNAL_FAILURE"]
    r.restart()  # known from both now: no second page, no second row
    _polls(r, 5)
    assert not r.gw.armed() and r.pages.count("DISARMED_JOURNAL_FAILURE") == 1 and _rows(r) == ["JOURNAL_FAILURE"]


def test_fv2_a_file_that_may_not_be_read(tmp_path: Path) -> None:
    r = _disarmed_in_the_file_alone(tmp_path)
    f = r.data / "disarms.json"
    f.unlink()
    f.mkdir()  # there, and every read of it is an OSError, whoever runs the test
    r.restart()
    _polls(r, 5)
    assert not r.gw.armed() and list(r.gw.disarmed) == ["JOURNAL_FAILURE"]


def test_fv2_a_file_that_reads_brings_back_its_own_disarm(tmp_path: Path) -> None:
    r = _disarmed_in_the_file_alone(tmp_path)
    r.restart()
    _polls(r, 5)
    assert list(r.gw.disarmed) == ["RECONCILE_MISMATCH"] and "DISARMED_JOURNAL_FAILURE" not in r.pages


@pytest.mark.parametrize("text", [None, '{"arm": "another", "codes": {"LATCH": "x"}}', '{"arm": null, "codes": {}}'])
def test_fv2_no_file_or_another_arming_s_file_is_the_usual_state(tmp_path: Path, text: str | None) -> None:
    r = Rig(tmp_path)
    r.arm()
    assert not (r.data / "disarms.json").exists()
    if text is not None:
        (r.data / "disarms.json").write_text(text, encoding="utf-8")
    r.restart()
    _polls(r, 5)
    assert r.gw.armed() and r.gw.disarmed == {} and _rows(r) == []


def test_fv2_a_disarm_the_journal_has_too_is_kept_beside_it(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.gw.disarm(DisarmReason.CLOCK_SKEW)
    (r.data / "disarms.json").write_text("{", encoding="utf-8")
    r.restart()
    _polls(r, 5)
    assert sorted(r.gw.disarmed) == ["CLOCK_SKEW", "JOURNAL_FAILURE"] and not r.gw.armed()


def test_fv2_the_armed_marker_goes_while_the_restore_still_waits(tmp_path: Path) -> None:
    """The api cannot be asked yet: an arming that will come back disarmed is not one that is about to be armed."""
    r = _disarmed_in_the_file_alone(tmp_path)
    (r.data / "disarms.json").write_text("{", encoding="utf-8")
    (r.data / "armed").write_text("x", encoding="utf-8")
    r.arm_down = True
    r.restart()
    _polls(r, 3)
    assert r.gw.arming is None and not (r.data / "armed").exists()


def test_fv2_his_next_arming_is_taken(tmp_path: Path) -> None:
    r = _disarmed_in_the_file_alone(tmp_path)
    (r.data / "disarms.json").write_text("{", encoding="utf-8")
    r.restart()
    _polls(r, 5)
    r.arm_record = json.loads(json.dumps(r.arm_doc(issued_at=r.clock().isoformat())))
    _polls(r, 3)
    assert r.gw.armed() and r.gw.disarmed == {}


def test_fv2_a_file_damaged_before_an_arming_was_taken_does_not_disarm_it_at_the_next_start(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    (r.data / "disarms.json").write_text("{", encoding="utf-8")
    r.arm()
    _polls(r, 2)
    assert r.gw.armed() and json.loads((r.data / "disarms.json").read_text())["codes"] == {}
    assert r.pages.count("DISARM_FILE_UNREADABLE") == 1
    r.restart()
    _polls(r, 5)
    assert r.gw.armed() and r.gw.disarmed == {}


def test_fv2_the_file_is_whole_again_also_when_the_journal_had_the_same_disarm(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _polls(r, 2)
    r.gw.disarm(DisarmReason.JOURNAL_FAILURE)
    (r.data / "disarms.json").write_text("{", encoding="utf-8")
    r.restart()
    _polls(r, 5)
    assert not r.gw.armed() and "JOURNAL_FAILURE" in json.loads((r.data / "disarms.json").read_text())["codes"]
