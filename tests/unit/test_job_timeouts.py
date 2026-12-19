"""A scheduled job's `timeout_s` (systemd RuntimeMaxSec: the run is killed when it is hit) leaves room for its own
worst case, so a job that fails pages before it is killed instead of being killed before it pages."""

from __future__ import annotations

import re
from pathlib import Path

from quantdesk_core.alerts import JOIN_TIMEOUT_S

from quantdesk_execution.__main__ import JOB_PAGES_WAIT_S
from quantdesk_execution.broker.alpaca import CALENDAR_TIMEOUT, TIMEOUT
from quantdesk_execution.gateway import DNE_RETRY_S

ROOT = Path(__file__).resolve().parents[2]


def _timeout_s(job: str) -> int:
    text = (ROOT / "jobs.yaml").read_text(encoding="utf-8")
    block = re.search(rf"- name: {re.escape(job)}\n((?:    .*\n)+)", text)
    assert block is not None, job
    m = re.search(r"^    timeout_s: (\d+)$", block.group(1), re.M)
    assert m is not None, job
    return int(m.group(1))


def _worst(t: object) -> float:
    """One read's worst case: connect plus read timeout (an httpx.Timeout)."""
    return float(t.connect) + float(t.read)  # type: ignore[attr-defined]


EXPIRING_HELD: int = 4  # options expiring today held at once that the worst case below allows for (the canary: 1)


def test_expiry_sweep_timeout_outlasts_its_retries_its_page_and_its_close() -> None:
    """expiry-sweep, every try failing: its calendar and clock reads, then 1 + len(DNE_RETRY_S) tries, each a calendar
    refresh, a clock read, a positions read and one do-not-exercise per expiring contract (each at its timeout), the
    DNE_RETRY_S sleeps between them, then DNE_SWEEP_FAILED (a direct send waits at most JOIN_TIMEOUT_S), then the
    job's close (JOB_PAGES_WAIT_S) and one more flush per channel. Its timeout must exceed all of that, with room left
    for the start (journal, lease store, pager)."""
    short, long = _worst(CALENDAR_TIMEOUT), _worst(TIMEOUT)
    tries = 1 + len(DNE_RETRY_S)
    worst = (
        2 * short
        + sum(DNE_RETRY_S)
        + tries * (2 * short + long + EXPIRING_HELD * long)
        + JOIN_TIMEOUT_S
        + JOB_PAGES_WAIT_S
        + 2 * JOIN_TIMEOUT_S
    )
    assert worst > 500  # what the figure below is measured against (about 524 s with today's constants)
    assert _timeout_s("expiry-sweep") >= worst + 30
