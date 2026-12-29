"""One entry a night, also after a clean first night: it stays, night after night, until the owner's own file takes it off, and
that counts from the next arming on. One entry a night, whatever became of the first, and under the owner's own arming too."""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from quantdesk_execution.auto_arm import first_night, night
from unit import auto_arm_rig as proto
from unit.test_auto_arm_holes import _end_of_day, _first_night, _stopped_out, confirm, next_night, taken_and_confirmed

A, B = "ABC261218C00020000", "XYZ261218C00020000"
ONE_ENTRY = "AUTO_FIRST_NIGHT_ONE_ENTRY"


def _polls(r: Any, n: int, s: float = 5) -> None:
    for _ in range(n):
        r.clock.sleep(s)
        r.beat()
        r.gw.poll()


def _option(r: Any, occ: str, engine: str = "options_clone", qty: int = 1) -> tuple[dict[str, Any], Any]:
    r.beat()
    r.quotes.set(occ, "0.79", "0.81")
    doc = r.intent(engine=engine, option=True, occ=occ, symbol=occ[:3], qty=qty, limit=0.81, stop=0.4, max_loss=1000)
    return doc, r.submit(doc)


def _armed(r: Any) -> None:
    """Tonight's automatic arming, one position at most, taken and confirmed; the clock is in the session."""
    r.auto["grant_figures"]["max_positions"] = 1
    proto.issue(r, max_positions=1)
    r.gw.poll()
    confirm(r)
    assert r.gw.armed() and r.gw.arming.actor == "auto.standing", r.gw.arm_refused
    r.clock.t = r.clock.t.replace(hour=10, minute=5)
    _polls(r, 2)


def _after_a_clean_first_night(tmp_path: Path) -> Any:
    """Judged clean by the end-of-day job itself; then the next session day, a new process."""
    r = _first_night(tmp_path)
    taken_and_confirmed(r)
    _stopped_out(r)
    assert _end_of_day(r)["clean"] and first_night.state(r.data) == "passed"
    next_night(r, restart=True)
    return r


def _working(r: Any) -> None:
    assert _option(r, A)[1].status == "accepted"


def _unknown(r: Any) -> None:
    r.b.fail_next_place, r.b.hide_new, r.b.lookup_lag = "lost_response", True, 10_000
    assert _option(r, A)[1].status == "unknown"
    r.b.hide_new, r.b.lookup_lag = False, 0


def _lagging(r: Any) -> None:
    """Filled, and the broker's list of positions does not show it yet."""
    doc, res = _option(r, A)
    assert res.status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "0.80")
    real = r.b.positions
    r.b.positions = lambda: [p for p in real() if p.symbol != A]


def _absent(r: Any) -> None:
    """Never found at the broker: given up, and the engine is told NOT_PLACED. It may still fill late."""
    _unknown(r)
    for _ in range(60):
        _polls(r, 1)
        if any(t.state == "absent" for t in r.oms.active()):
            return
    raise AssertionError("the first entry was never given up")


FIRST: dict[str, Callable[[Any], None]] = {
    "working": _working, "unknown": _unknown, "lagging": _lagging, "absent": _absent,
}  # fmt: skip


@pytest.mark.parametrize("engine", ["options_clone", "gap_hunter"])
@pytest.mark.parametrize("first", FIRST)
def test_cap_after_a_clean_first_night_a_night_still_takes_one_entry(tmp_path: Path, first: str, engine: str) -> None:
    r = _after_a_clean_first_night(tmp_path)
    _armed(r)
    FIRST[first](r)
    sent = len(r.b.placed)
    res = _option(r, B, engine)[1]
    assert res.status == "refused" and ONE_ENTRY in res.codes and len(r.b.placed) == sent


@pytest.mark.parametrize("his_file", [False, True])
def test_cap_a_restart_in_the_same_night_does_not_free_the_entry(tmp_path: Path, his_file: bool) -> None:
    """Also with the owner's file written after tonight's arming was taken: it is the next arming's."""
    r = _after_a_clean_first_night(tmp_path)
    _armed(r)
    _working(r)
    if his_file:
        proto.lift(r.data)
    r.restart()
    _polls(r, 3)
    res = _option(r, B)[1]
    assert res.status == "refused" and ONE_ENTRY in res.codes


def test_cap_night_three_takes_one_entry_of_one_contract_too(tmp_path: Path) -> None:
    """And nothing here ever writes the owner's file."""
    r = _after_a_clean_first_night(tmp_path)
    for last in (False, True):
        _armed(r)
        doc, res = _option(r, A, qty=2)
        assert res.status == "accepted" and res.detail["qty"] == 1
        r.b.fill(r.trade(doc).entry_cid, "0.80")
        _polls(r, 2)
        r.b.fill(r.b.resting_stops(A)[0].id, "0.40")
        _polls(r, 3)
        assert not r.oms.active()  # over: one entry a night, not one at a time
        assert ONE_ENTRY in _option(r, B)[1].codes
        if not last:
            next_night(r, restart=True)
    assert not (r.data / "policy").exists() and first_night.state(r.data) == "passed"


def test_cap_the_owners_file_counts_from_the_next_arming_on(tmp_path: Path) -> None:
    r = _after_a_clean_first_night(tmp_path)
    _armed(r)
    doc, _ = _option(r, A)
    r.b.fill(r.trade(doc).entry_cid, "0.80")
    _polls(r, 2)
    r.b.fill(r.b.resting_stops(A)[0].id, "0.40")
    _polls(r, 3)
    his = proto.lift(r.data)
    assert ONE_ENTRY in _option(r, B)[1].codes and night.read(r.data).capped  # not in the middle of a night
    next_night(r, restart=True)
    _armed(r)
    assert not night.read(r.data).capped
    doc, res = _option(r, A, qty=2)
    assert res.status == "accepted" and res.detail["qty"] == 2
    r.b.fill(r.trade(doc).entry_cid, "0.80")
    _polls(r, 2)
    r.b.fill(r.b.resting_stops(A)[0].id, "0.40")
    _polls(r, 3)
    assert _option(r, B)[1].status == "accepted"
    his.unlink()  # taken away again: the cap is back at once
    assert ONE_ENTRY in _option(r, "QQQ261218C00020000")[1].codes


def test_cap_the_owners_file_put_there_in_the_night_changes_no_quantity(tmp_path: Path) -> None:
    """The night was taken with the cap: its one entry stays one contract, though the file would lift it now."""
    r = _after_a_clean_first_night(tmp_path)
    _armed(r)
    proto.lift(r.data)
    assert not first_night.capped(r.data, r.gw.ny_date()) and night.read(r.data).capped
    _doc, res = _option(r, A, qty=2)
    assert res.status == "accepted" and res.detail["qty"] == 1


def test_cap_the_owners_file_taken_away_holds_the_chains_own_cap_at_once(tmp_path: Path) -> None:
    """The chain by itself, without the gateway's own look at the file."""
    r = _after_a_clean_first_night(tmp_path)
    file = proto.lift(r.data)
    _armed(r)
    _working(r)
    assert r.chain.entry_codes(r.gw.arming) == [] and r.chain.cap_qty(r.gw.arming, 2) == 2
    file.unlink()
    assert r.chain.entry_codes(r.gw.arming) == [ONE_ENTRY] and r.chain.cap_qty(r.gw.arming, 2) == 1


def test_cap_a_night_the_version_before_took_is_capped(tmp_path: Path) -> None:
    """Its record has no `capped`. Taken over in the middle of the night, also with the owner's file there: one entry."""
    r = _after_a_clean_first_night(tmp_path)
    proto.lift(r.data)
    _armed(r)
    _working(r)
    p = r.data / night.FILE
    doc = json.loads(p.read_text())
    assert doc.pop("capped") is False and doc["status"] == "taken"
    p.write_text(json.dumps(doc, sort_keys=True))  # as the version before wrote it
    r.restart()
    _polls(r, 3)
    res = _option(r, B)[1]
    assert res.status == "refused" and ONE_ENTRY in res.codes
    assert json.loads(p.read_text())["capped"] is True  # written again by the restart


def test_cap_a_lifted_night_is_not_called_capped_after_a_restart(tmp_path: Path) -> None:
    r = _after_a_clean_first_night(tmp_path)
    proto.lift(r.data)
    _armed(r)
    _working(r)
    r.restart()
    _polls(r, 3)
    res = _option(r, B)[1]
    assert res.status == "refused" and ONE_ENTRY not in res.codes


def test_cap_the_owners_file_lifts_nothing_before_a_night_has_passed(tmp_path: Path) -> None:
    """The first night, and every night after one that was not clean, are as they were, and so is the verdict."""
    r = _first_night(tmp_path)
    proto.lift(r.data)
    taken_and_confirmed(r)
    assert night.read(r.data).capped
    _stopped_out(r)
    assert ONE_ENTRY in _option(r, B)[1].codes
    assert _end_of_day(r)["clean"] and first_night.state(r.data) == "passed"


@pytest.mark.parametrize("when", ["before_the_take", "in_the_night"])
@pytest.mark.parametrize(
    "mark", [None, "", "{", '{"state": "passed"}', '{"state": "passed", "ny_date": "soon"}', "null"]
)
def test_cap_a_mark_file_missing_or_damaged_keeps_one_entry_a_night(
    tmp_path: Path, mark: str | None, when: str
) -> None:
    """The first night's mark (`auto-arm-first-night`), with the owner's word given: no proof of a clean first night."""
    r = _after_a_clean_first_night(tmp_path)
    proto.lift(r.data)

    def damage() -> None:
        p = r.data / first_night.FILE
        p.unlink() if mark is None else p.write_text(mark)

    if when == "before_the_take":
        damage()
    _armed(r)
    _working(r)
    if when == "in_the_night":
        damage()
    res = _option(r, B)[1]
    assert res.status == "refused" and ONE_ENTRY in res.codes


def test_cap_the_owners_own_arming_has_it_too(tmp_path: Path) -> None:
    """By hand the owner's own figures, the guard and the engine's own limits hold, and this cap as well."""
    r = _after_a_clean_first_night(tmp_path)
    r.arm(env="paper")
    assert r.gw.armed() and r.gw.arming.actor == "owner"
    r.clock.t = r.clock.t.replace(hour=10, minute=5)
    _polls(r, 2)
    _working(r)
    res = _option(r, B)[1]
    assert res.status == "refused" and res.codes == [ONE_ENTRY]


# ---- the owner's file ------------------------------------------------------------------------------------------------
def _passed(data: Path) -> None:
    (data / first_night.FILE).write_text(json.dumps({"state": "passed", "ny_date": "2026-11-30"}))


def _capped(data: Path) -> bool:
    return first_night.capped(data, dt.date(2026, 12, 1))


@pytest.mark.parametrize("text", ["off", "off\n", " off \n"])
def test_cap_the_owners_word_takes_it_off(tmp_path: Path, text: str) -> None:
    _passed(tmp_path)
    assert _capped(tmp_path)
    proto.lift(tmp_path, text)
    assert not _capped(tmp_path)


@pytest.mark.parametrize(
    "text", ["", "\n", "on", "OFF", "off off", "cap off", '"off"', "off" + " " * 5000 + "x", "\0off"]
)
def test_cap_any_other_word_leaves_it_on(tmp_path: Path, text: str) -> None:
    _passed(tmp_path)
    proto.lift(tmp_path, text)
    assert _capped(tmp_path)


@pytest.mark.parametrize("what", ["link", "dangling", "folder", "pipe", "unreadable", "no_list", "no_folder_access"])
def test_cap_a_file_that_is_no_plain_readable_file_leaves_it_on(tmp_path: Path, what: str) -> None:
    assert os.geteuid() != 0
    _passed(tmp_path)
    p = proto.lift(tmp_path)
    assert not _capped(tmp_path)
    if what in ("link", "dangling"):
        p.rename(tmp_path / "elsewhere")
        p.symlink_to(tmp_path / ("elsewhere" if what == "link" else "nowhere"))
    elif what in ("folder", "pipe"):
        p.unlink()
        p.mkdir() if what == "folder" else os.mkfifo(p)
        if what == "pipe":
            pipe = os.open(p, os.O_RDWR)
            os.write(pipe, b"off")
    elif what == "unreadable":
        p.chmod(0)
    else:
        p.parent.chmod(0o311 if what == "no_list" else 0)
    try:
        assert _capped(tmp_path)
    finally:
        p.parent.chmod(0o755)


def test_cap_a_pipe_nobody_writes_to_is_not_waited_for(tmp_path: Path) -> None:
    _passed(tmp_path)
    p = proto.lift(tmp_path)
    p.unlink()
    os.mkfifo(p)
    got: list[bool] = []
    t = threading.Thread(target=lambda: got.append(_capped(tmp_path)), daemon=True)
    t.start()
    t.join(3)
    assert got == [True]


@pytest.mark.parametrize("value", ["missing", None, 0, "false", True])
def test_cap_a_nights_record_that_does_not_say_lifted_is_capped(tmp_path: Path, value: object) -> None:
    doc = {"ny_date": "2026-12-01", "status": "taken", "issued_at": None, "figures_sha256": None, "until": None}
    (tmp_path / night.FILE).write_text(json.dumps(doc if value == "missing" else {**doc, "capped": value}))
    assert night.read(tmp_path).status == "taken" and night.read(tmp_path).capped
