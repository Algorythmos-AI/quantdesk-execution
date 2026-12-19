"""A scheduled job's `timeout_s` (systemd RuntimeMaxSec: the run is killed when it is hit) leaves room for what it
must do last, so a job that fails pages before it is killed instead of being killed before it pages."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import pytest
from quantdesk_core.clock import ET

from doubles.rig import Rig
from quantdesk_execution import jobs
from quantdesk_execution.broker.alpaca import TIMEOUT
from quantdesk_execution.broker.base import CALL_CONNECT_S, CALL_READ_S, TransportError
from quantdesk_execution.gateway import DNE_RETRY_S
from quantdesk_execution.types import AssetClass

ROOT = Path(__file__).resolve().parents[2]
FRI = dt.date(2026, 12, 4)  # the rig's options expire this Friday


def _timeout_s(job: str) -> int:
    text = (ROOT / "jobs.yaml").read_text(encoding="utf-8")
    block = re.search(rf"- name: {re.escape(job)}\n((?:    .*\n)+)", text)
    assert block is not None, job
    m = re.search(r"^    timeout_s: (\d+)$", block.group(1), re.M)
    assert m is not None, job
    return int(m.group(1))


def test_the_budgeted_call_is_the_adapter_s_timeout() -> None:
    assert (TIMEOUT.connect, TIMEOUT.read) == (CALL_CONNECT_S, CALL_READ_S)


def test_expiry_sweep_budgets_against_the_timeout_jobs_yaml_gives_it() -> None:
    """The budget is the systemd limit itself, less a reserve that leaves the page, the close and the start room;
    what is left still holds the first try and every retry wait."""
    assert _timeout_s("expiry-sweep") == jobs.EXPIRY_SWEEP_TIMEOUT_S
    assert jobs.EXPIRY_SWEEP_TIMEOUT_S - jobs.dne_reserve_s() > sum(DNE_RETRY_S) + 60


@pytest.mark.parametrize("n", [12, 60], ids=["retries-overrun", "one-try-overruns"])
def test_expiry_sweep_pages_before_its_timeout_however_many_contracts_expire(tmp_path: Path, n: int) -> None:
    """`n` contracts expire today and the broker hangs: every do-not-exercise times out at the broker's whole timeout.
    With 12 a try fits but the retries would run past the job's limit; with 60 one try alone would. The job stops
    sending once its budget is spent (one call may be in flight), logs the contracts left and pages DNE_SWEEP_FAILED
    with the reserve still in hand."""
    r = Rig(tmp_path, now=dt.datetime.combine(FRI, dt.time(14, 55), tzinfo=ET))
    contracts = [f"ABC261204C{10_000 + i * 500:08d}" for i in range(n)]
    for c in contracts:
        r.b.pos[c] = [1, Decimal("2.00"), AssetClass.OPTION]
    call = float(TIMEOUT.connect or 0) + float(TIMEOUT.read or 0)

    def slow(contract: str) -> None:
        r.clock.sleep(call)
        raise TransportError("read timeout")

    r.b.do_not_exercise = slow  # type: ignore[method-assign]
    paged_at: list[float] = []
    page = r.gw.page

    def stamp(code: str) -> None:
        if code == "DNE_SWEEP_FAILED":
            paged_at.append(r.clock().timestamp())
        page(code)

    r.gw.page = stamp
    start = r.clock().timestamp()
    assert jobs.expiry_sweep(r.gw, sleep=r.clock.sleep, monotonic=lambda: r.clock().timestamp()) == jobs.FAILED
    assert len(paged_at) == 1 and paged_at[0] - start <= jobs.EXPIRY_SWEEP_TIMEOUT_S - jobs.dne_reserve_s() + call
    left = [f for e, f in r.logs if e == "dne_sweep_failed"]
    assert left and set(left[-1]["contracts"]) == set(contracts)  # none could be instructed: all named
    assert left[-1]["out_of_time"] is True
