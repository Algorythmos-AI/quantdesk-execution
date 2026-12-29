"""The gateway rig for the automatic-arming hole tests (`test_auto_arm_holes.py`): the real gateway on doubles, with
the chain wired the way `runtime.build` wires it. Not collected (no `test_` name)."""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from quantdesk_core.clock import ET
from quantdesk_core.config import Environment
from quantdesk_core.safety import AccountPolicy

from doubles.rig import Rig
from quantdesk_execution import auto_arm
from unit.test_d032_env import LAB, PAPER_NUMBER

T = dt.datetime(2026, 12, 1, 9, 48, 0, tzinfo=ET)  # Tue 1 Dec 2026: the first second of the request window
SHA = "ab" * 32  # the figures hash of the owner's standing yes


FIGURES = (
    "budgets", "per_trade_max_loss_usd", "per_day_max_loss_usd", "per_week_max_loss_usd", "max_positions",
    "max_gross_usd",
)  # fmt: skip


class AutoRig(Rig):
    """`Rig` whose every build (the first, and each restart) gets a new chain on the same disk.

    The api is a double here: `auto` is the `auto` object of its state, and every take report is answered 200 (or
    with `take_answer`) and kept in `take_reports`. A test that joins the real api to this rig sets `auto_source`
    (called for the `auto` object) and `take_sink` (called with each report; returns `(http status, codes)`, as
    `ApiClient.report_take` does); both are read at every call, so they may be set after the rig is built."""

    lifts_one_entry = False  # the limit is one of the rules these tests are about: a test that lifts it says so
    decisions: Path
    auto: dict[str, Any]
    take_reports: list[dict[str, Any]]
    take_answer: Any = (200, ())
    auto_source: Callable[[], object] | None = None
    take_sink: Callable[[Mapping[str, Any]], object] | None = None
    chain: auto_arm.Chain
    spawn: Callable[[Callable[[], None]], None] = staticmethod(lambda send: send())
    last_auto: object = None

    def build(self, job: bool = False) -> None:
        super().build(job)
        self.last_auto = None  # a new process has read nothing yet
        if not hasattr(self, "auto"):
            self.decisions = self.tmp / "decisions"  # root's folder, read-only to the order service
            self.decisions.mkdir(exist_ok=True)
            given = self.clock() - dt.timedelta(hours=14)  # the owner's standing yes, the evening before
            self.auto = {"granted": True, "granted_at": given.isoformat(), "grant_figures_sha256": SHA}
            self.auto["grant_figures"] = {k: self.arm_doc()[k] for k in FIGURES}
            self.take_reports = []
        self.chain = auto_arm.Chain(
            data_dir=self.data,
            trades_dir=self.data / "trades",
            decisions_dir=self.decisions,
            kill_root=self.control,
            engines=self.engines,
            account_ref="live-main",
            latches=self.gw.latches,
            now=self.clock,
            auto_state=self._at_hand,
            at_hand=self._at_hand,
            report_take=self._take_report,
            page=self.page,
            log=self._log,
            serving=not job,
        )
        self.chain.spawn = self.spawn  # the send runs inside the poll that starts it; the service uses a thread
        self.chain.started()
        self.gw.auto = self.chain

    def _arm_source(self) -> dict[str, Any] | None:
        """As `ApiClient.arm_record` does it: the `auto` object comes with the arming, and none with a read that fails."""
        self.last_auto = None
        doc = super()._arm_source()
        self.last_auto = json.loads(json.dumps(self._auto_state()))
        return doc

    def _at_hand(self) -> object:
        return self.last_auto

    def _auto_state(self) -> object:
        return self.auto if self.auto_source is None else self.auto_source()

    def _take_report(self, doc: Any) -> Any:
        self.take_reports.append(dict(doc))
        return self.take_answer if self.take_sink is None else self.take_sink(doc)


def touch(r: Rig, t: dt.datetime | None = None) -> None:
    """The kill folder's time of last change is real time and the rig's clock is not: put it on the rig's clock."""
    ts = (t or r.clock()).timestamp()
    os.utime(r.control, (ts, ts))


def rig(tmp: Path, *, now: dt.datetime = T, polls: int = 2) -> AutoRig:
    """A gateway on the one account automatic arming exists for, with the pager check passed and two polls done."""
    r = AutoRig(tmp, now=now)
    r.b.account_number = PAPER_NUMBER
    r.policy = AccountPolicy(
        env=Environment("paper"), account_ref="live-main", account_number=PAPER_NUMBER, deny=frozenset({LAB})
    )
    r.build()
    r.verify_pager()
    touch(r, now - dt.timedelta(days=1))
    r.chain.started()  # the kill folder's time, as this process found it at its start
    r.beat()
    for _ in range(polls):
        r.gw.poll()
    r.pages.clear()
    return r


def issue(r: Rig, **over: Any) -> dict[str, Any]:
    """The automatic arming the api serves: issued this second, to the session's close."""
    end = r.clock().astimezone(ET).replace(hour=16, minute=0, second=0, microsecond=0)
    doc = r.arm_doc(env="paper", actor="auto.standing", issued_at=r.clock().isoformat(), expires_at=end.isoformat())
    r.arm_record = json.loads(json.dumps({**doc, **over}))
    return r.arm_record


def later(r: Rig, s: float) -> None:
    r.clock.t += dt.timedelta(seconds=s)


def arms(r: Rig) -> int:
    return sum(1 for x in r.journal.records() if x.get("type") == "arm")


def lift(data: Path, text: str = "off\n") -> Path:
    """The owner takes the one-entry cap off: his file, in his own policy folder (read-only to the service)."""
    p = data / "policy" / "auto-arm-cap"
    p.parent.mkdir(exist_ok=True)
    p.write_text(text)
    return p
