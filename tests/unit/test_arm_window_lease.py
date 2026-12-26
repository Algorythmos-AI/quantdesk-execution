"""W1 and W6 (plan-safety 2026-12-18, A4): the 09:20 arm-window check decides "the gateway is running" from the lease
store, the journal's lease record and serve's health document, never from its own holder id; and it applies the same
refusals as an arming, from one function."""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger

from doubles.rig import Rig
from quantdesk_execution import jobs
from quantdesk_execution.gateway import Gateway
from quantdesk_execution.lease import bounded
from quantdesk_execution.lease.bounded import BoundedStore
from quantdesk_execution.reconcile import eod
from quantdesk_execution.risk.latches import Latches


def _serve_and_job(tmp_path: Path) -> tuple[Rig, Gateway]:
    """serve armed and polling (it has journalled its lease and written its health), then a job process beside it,
    with its own holder id, as `docker compose run --rm job arm-window-check` is in production."""
    r = Rig(tmp_path)
    r.arm()
    serve = r.gw
    jobs.write_health(serve, r.data / "health.json", "1.0.0")
    r.build(job=True)
    assert r.gw.lease.holder != serve.lease.holder
    return r, serve


def _lease_records(r: Rig) -> list[dict[str, Any]]:
    return [x for x in r.journal.records() if x.get("schema") == "quantdesk/control@1" and x.get("type") == "lease"]


def test_arm_window_check_passes_with_a_live_gateway_holding_the_lease(tmp_path: Path) -> None:
    r, serve = _serve_and_job(tmp_path)
    recs = _lease_records(r)
    assert [(x["holder"], x["token"]) for x in recs] == [(serve.lease.holder, serve.lease.token)]  # once, not per poll
    assert jobs.readiness_codes(r.gw) == []
    assert jobs.arm_window_check(r.gw) == jobs.OK and "ARM_WINDOW_NOT_READY" not in r.pages


def test_arm_window_check_refuses_when_the_lease_is_expired(tmp_path: Path) -> None:
    r, serve = _serve_and_job(tmp_path)
    r.clock.sleep(150)  # serve stopped renewing: the two-minute lease has run out
    jobs.write_health(serve, r.data / "health.json", "1.0.0")  # and its health is fresh: only the lease says no
    _say(r, serve.lease.holder, serve.lease.token)  # (the lease it wrote beside it agrees with the row)
    assert jobs.readiness_codes(r.gw) == ["GATEWAY_NOT_RUNNING"]
    assert jobs.arm_window_check(r.gw) == jobs.REFUSED and "ARM_WINDOW_NOT_READY" in r.pages
    r.lease_store.rows.clear()  # no row at all
    assert jobs.readiness_codes(r.gw) == ["GATEWAY_NOT_RUNNING"]
    r.lease_store.down = True  # a store that cannot be read
    assert jobs.readiness_codes(r.gw) == ["GATEWAY_NOT_RUNNING"]


@pytest.mark.parametrize("how", ["stale", "down", "ahead", "missing", "garbage", "no_checks"])
def test_arm_window_check_refuses_when_serves_health_is_stale_or_down(tmp_path: Path, how: str) -> None:
    r, _ = _serve_and_job(tmp_path)
    p = r.data / "health.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    if how == "stale":
        r.clock.sleep(61)  # the lease (two minutes) still runs: serve wrote nothing for over 60 s
    elif how == "down":
        doc["status"] = "down"
    elif how == "ahead":
        doc["ts"] = (r.clock() + dt.timedelta(seconds=30)).astimezone(dt.UTC).isoformat()
    elif how == "missing":
        p.unlink()
    elif how == "garbage":
        p.write_text("{", encoding="utf-8")
    else:
        del doc["checks"]
    if how in ("down", "ahead", "no_checks"):
        p.write_text(json.dumps(doc), encoding="utf-8")
    assert jobs.readiness_codes(r.gw) == ["GATEWAY_NOT_RUNNING"]


def test_arm_window_check_reports_serves_own_reconcile_and_calendar_checks(tmp_path: Path) -> None:
    r, serve = _serve_and_job(tmp_path)
    serve.reconcile_clean = False
    serve.calendar = None
    jobs.write_health(serve, r.data / "health.json", "1.0.0")
    # no calendar held: not covered, and never fetched today (CALENDAR_STALE)
    assert jobs.readiness_codes(r.gw) == ["RECONCILE_UNCLEAN", "CALENDAR_NOT_COVERED", "CALENDAR_STALE"]


def _say(r: Rig, holder: str, token: int | None) -> None:
    """Rewrite the lease serve wrote beside its health (fresh, valid): only the case under test then disagrees."""
    p = r.data / jobs.HEALTH_LEASE_FILE
    doc = json.loads(p.read_text(encoding="utf-8"))
    p.write_text(json.dumps({**doc, "holder": holder, "token": token}), encoding="utf-8")


@pytest.mark.parametrize("how", ["token", "holder", "account", "no_record"])
def test_arm_window_check_refuses_when_lease_token_disagrees_with_journal(tmp_path: Path, how: str) -> None:
    if how == "no_record":  # a serve that never journalled its lease, on an intact chain
        r = Rig(tmp_path)
        r.gw._journal_lease = lambda: None  # type: ignore[method-assign]
        r.arm()
        jobs.write_health(r.gw, r.data / "health.json", "1.0.0")
        r.build(job=True)
        assert jobs.readiness_codes(r.gw) == ["GATEWAY_NOT_RUNNING"]
        return
    r, serve = _serve_and_job(tmp_path)
    row = r.lease_store.rows["live-main"]
    if how == "token":
        row[1] += 1  # the row's token moved on, and no record of it was journalled
        _say(r, row[0], row[1])
    elif how == "holder":
        row[0] = "execution.other.1.abcdef"  # another writer holds the row with the journalled token
        _say(r, row[0], row[1])
    else:  # the last lease record, valid and chained, is another account's
        rec = serve.lease.record()
        assert rec is not None
        serve.j.append({**rec, "account_ref": "live-other"})
    assert ledger.verify_chain(r.journal.path) == []
    assert jobs.readiness_codes(r.gw) == ["GATEWAY_NOT_RUNNING"]


def test_arm_window_check_refuses_when_health_comes_from_a_process_without_the_lease(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()  # serve A holds the lease and journalled it; then it dies without a word
    r.holder = "execution.serve.b"
    r.restart()  # serve B, inside the lease's life: it cannot take the row
    r.gw.poll()
    assert not r.gw.lease.held()
    jobs.write_health(r.gw, r.data / "health.json", "1.0.0")  # fresh, from B
    r.build(job=True)
    assert jobs.readiness_codes(r.gw) == ["GATEWAY_NOT_RUNNING"]


def test_a_new_fencing_token_is_journalled_again_and_a_job_never_journals(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    r.gw.poll()
    first = _lease_records(r)
    assert len(first) == 1
    r.clock.sleep(150)  # the lease ran out between two polls: the next acquire takes a new token
    r.gw.poll()
    recs = _lease_records(r)
    assert [x["token"] for x in recs] == [first[0]["token"], first[0]["token"] + 1]
    jobs.write_health(r.gw, r.data / "health.json", "1.0.0")
    serve = r.gw
    n = len(r.journal.records())
    r.build(job=True)
    assert jobs.readiness_codes(r.gw) == []  # the LAST lease record is the one that counts
    r.gw.poll()
    assert len(r.journal.records()) == n
    job = r.gw
    job.lease.token = serve.lease.token  # even a job that thinks it holds a token writes no lease record
    calls: list[Any] = []

    def record(doc: Any) -> int:
        calls.append(doc)
        return 0

    job.j.append = record  # type: ignore[method-assign]
    job._journal_lease()
    assert calls == []


def test_a_lease_record_is_written_only_when_the_lease_was_just_granted(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.gw.poll()
    r.lease_store.down = True  # the store cannot be read: no renewal, the token is kept for its own life
    r.gw.lease.token = 99  # a token the store never granted this process
    r.gw.poll()
    assert [x["token"] for x in _lease_records(r)] == [1]


def test_a_failed_lease_record_never_runs_before_the_protective_work(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    r.entered()
    gw, order = r.gw, []
    for name in ("_execution_stops", "_session_rules", "_expiry_rules", "_dne_rules", "_journal_lease"):
        real = getattr(gw, name)

        def spy(*a: Any, _n: str = name, _f: Any = real, **k: Any) -> Any:
            order.append(_n)
            return _f(*a, **k)

        setattr(gw, name, spy)
    gw.poll()
    assert order[-1] == "_journal_lease" and {"_execution_stops", "_session_rules", "_dne_rules"} <= set(order)


def test_one_refusal_list_for_09_20_and_arming(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r, serve = _serve_and_job(tmp_path)
    job = r.gw
    rec = serve.arming
    assert rec is not None
    assert serve.pre_arm_codes(rec, r.b.account()) == [] and jobs.readiness_codes(job) == []
    # each shared refusal, made true in turn, is named by both the arming and the 09:20 check
    r.b.multiplier = "4"
    r.b.status = "ACCOUNT_CLOSED"
    eod.write_block(r.data, eod.EodResult(r.clock().date(), ["FILL_MISSING"]))
    r.contracts_ok = False
    r.gw.latches.trip("day", r.clock().date().isoformat(), "DAY_LOSS", r.clock())
    shared = {"ACCOUNT_FACTS_MISMATCH", "ACCOUNT_NOT_TRADABLE", "RECONCILE_BLOCK", "CONTRACT_MISMATCH", "LATCHED"}
    assert shared <= set(serve.pre_arm_codes(rec, r.b.account()))
    assert shared <= set(jobs.readiness_codes(job))

    # a latch store that cannot be listed, and a chain that cannot be checked, refuse in both
    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("unreadable")

    monkeypatch.setattr(Latches, "active", boom)
    monkeypatch.setattr(ledger, "verify_chain", boom)
    assert {"LATCHED", "JOURNAL_CHAIN_BROKEN"} <= set(serve.pre_arm_codes(rec, r.b.account()))
    assert {"LATCHED", "JOURNAL_CHAIN_BROKEN"} <= set(jobs.readiness_codes(job))
    monkeypatch.undo()
    # and both take them from the one function: what it returns, both return
    monkeypatch.setattr(Gateway, "common_arm_codes", lambda self, account, *, calendar_covered: ["SHARED_ONLY"])
    assert "SHARED_ONLY" in serve.pre_arm_codes(rec, r.b.account())
    assert "SHARED_ONLY" in jobs.readiness_codes(job)


# ---- a lease store whose first answer is slow, or fails once ------------------------------------------------------
class First:
    """The lease store as a job finds it: its first `fails` reads fail, and the first takes `first_s`."""

    def __init__(self, store: Any, *, fails: int = 0, first_s: float = 0.0) -> None:
        self.store, self.fails, self.first_s, self.reads = store, fails, first_s, 0

    def acquire(self, *a: Any) -> Any:
        return self.store.acquire(*a)

    def current(self, ref: str) -> Any:
        self.reads += 1
        if self.reads == 1:
            time.sleep(self.first_s)
        if self.reads <= self.fails:
            raise ConnectionError("no answer")
        return self.store.current(ref)


def test_arm_window_check_reads_the_lease_a_second_time_when_the_first_read_fails(tmp_path: Path) -> None:
    r, _ = _serve_and_job(tmp_path)
    r.gw.lease.store = store = First(r.lease_store, fails=1)
    waits: list[float] = []
    assert jobs.arm_window_check(r.gw, sleep=waits.append) == jobs.OK
    assert "ARM_WINDOW_NOT_READY" not in r.pages and store.reads == 2 and waits == [jobs.LEASE_RETRY_S]


def test_arm_window_check_passes_when_the_store_s_first_answer_is_later_than_its_limit(tmp_path: Path) -> None:
    """In small: the store's 2 s limit is 0.15 s here, and a first answer (connect and setup) takes 0.3 s."""
    r, _ = _serve_and_job(tmp_path)
    r.gw.lease.store = BoundedStore(First(r.lease_store, first_s=0.3), limit_s=0.15)
    assert jobs.arm_window_check(r.gw, sleep=lambda _: time.sleep(0.6)) == jobs.OK
    assert "ARM_WINDOW_NOT_READY" not in r.pages


def test_arm_window_check_pages_after_two_reads_of_a_store_that_is_down(tmp_path: Path) -> None:
    r, _ = _serve_and_job(tmp_path)
    r.gw.lease.store = store = First(r.lease_store, fails=99)
    waits: list[float] = []
    assert jobs.arm_window_check(r.gw, sleep=waits.append) == jobs.REFUSED
    assert r.pages.count("ARM_WINDOW_NOT_READY") == 1 and store.reads == 2 and len(waits) == 1


def test_arm_window_check_does_not_ask_again_about_a_row_it_has_read(tmp_path: Path) -> None:
    r, serve = _serve_and_job(tmp_path)
    r.clock.sleep(150)  # the lease has run out: an answer, not a failed read
    jobs.write_health(serve, r.data / "health.json", "1.0.0")
    r.gw.lease.store = store = First(r.lease_store)
    waits: list[float] = []
    assert jobs.arm_window_check(r.gw, sleep=waits.append) == jobs.REFUSED
    assert "ARM_WINDOW_NOT_READY" in r.pages and store.reads == 1 and waits == []


def test_the_second_read_comes_after_a_slow_setup_and_before_the_store_ends_its_first_call() -> None:
    """Connect, three statements of setup and the read, at 1.5 s each; the store ends a call at an ask after LINK_S."""
    assert 5 * 1.5 < bounded.LIMIT_S + jobs.LEASE_RETRY_S < bounded.LINK_S
