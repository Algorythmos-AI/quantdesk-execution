"""A small world for the automatic-arming chain's own tests: real files, a real kill folder and real latch files
around `auto_arm.Chain`, with the api, the pager and the clock in the test's hands. No gateway is built here; the
tests that need one are in `test_auto_arm_holes.py`. Not collected (no `test_` name)."""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from quantdesk_core.clock import ET
from quantdesk_core.config import Environment
from quantdesk_core.ids import canonical_json, intent_id
from quantdesk_core.kill import KillFiles, KillState
from quantdesk_core.safety import ArmingRecord

from quantdesk_execution import auto_arm
from quantdesk_execution.risk.latches import Latches

T = dt.datetime(2026, 12, 1, 9, 48, 0, tzinfo=ET)  # Tue 1 Dec 2026: the first second of the request window
SHA = "ab" * 32
ENGINES = ("gap_hunter", "options_clone")
AUTO_ENV = Environment("paper")
OTHER_ENV = Environment("live")


def figures() -> dict[str, Any]:
    """The six figures of an arming, invented: the standing yes's and the served arming's."""
    return {
        "budgets": [{"engine": e, "usd": 5000} for e in ENGINES],
        "per_trade_max_loss_usd": 200,
        "per_day_max_loss_usd": 500,
        "per_week_max_loss_usd": 1000,
        "max_positions": 4,
        "max_gross_usd": 20000,
    }


class World:
    def __init__(self, tmp: Path, now: dt.datetime = T, *, switch: bool = False) -> None:
        self.tmp, self.t = tmp, now
        # `switch`: the chain also tells the api what the suspended marker says (kept in `switch_docs`, answered
        # with `switch_answers`, then 200); the send runs inside the step here, where the service uses a thread
        self.switch_on = switch
        self.switch_docs: list[dict[str, Any]] = []
        self.switch_answers: list[Any] = []
        self.data, self.control, self.decisions = tmp / "data", tmp / "control", tmp / "decisions"
        for d in (self.data, self.control, self.decisions):
            d.mkdir(parents=True, exist_ok=True)
        self.trades = self.data / "trades"
        self.latches = Latches(self.data / "latches")
        # the api's `auto` object: the owner's standing yes, given the evening before
        self.auto: Any = {
            "granted": True,
            "granted_at": (now - dt.timedelta(hours=14)).isoformat(),
            "grant_figures_sha256": SHA,
            "grant_figures": figures(),
        }
        self.reports: list[dict[str, Any]] = []
        # the api's next answers to a take report, as (http status or None, codes); then 200
        self.report_answers: list[Any] = []
        # the take report's send runs inside the poll that starts it, where the service uses a thread; a list here
        # keeps each send back until the test runs it
        self.held: list[Callable[[], None]] | None = None
        self.pages: list[str] = []
        self.logs: list[tuple[str, dict[str, Any]]] = []
        self.pre_arm: list[str] = []
        self.touch(now - dt.timedelta(days=1))
        self.chain = self.start()

    # ---- the world around the chain ----------------------------------------------------------------------------
    def now(self) -> dt.datetime:
        return self.t

    def later(self, s: float) -> None:
        self.t += dt.timedelta(seconds=s)

    def at(self, hh: int, mm: int, ss: int = 0) -> None:
        self.t = self.t.astimezone(ET).replace(hour=hh, minute=mm, second=ss, microsecond=0)

    def touch(self, t: dt.datetime | None = None) -> None:
        """The kill folder's last change, put on this world's clock (a real folder's is real time)."""
        ts = (t or self.t).timestamp()
        os.utime(self.control, (ts, ts))

    def _report(self, doc: Any) -> Any:
        self.reports.append(dict(doc))
        return self.report_answers.pop(0) if self.report_answers else (200, ())

    def _spawn(self, send: Callable[[], None]) -> None:
        if self.held is None:
            send()
        else:
            self.held.append(send)

    def _switch(self, doc: Any) -> Any:
        self.switch_docs.append(dict(doc))
        return self.switch_answers.pop(0) if self.switch_answers else (200, ())

    def _log(self, event: str, **fields: Any) -> None:
        self.logs.append((event, fields))

    def start(self, *, serving: bool = True) -> auto_arm.Chain:
        """A new process on the same disk."""
        told: dict[str, Any] = {"report_suspended": self._switch} if self.switch_on else {}
        self.chain = auto_arm.Chain(
            data_dir=self.data,
            trades_dir=self.trades,
            decisions_dir=self.decisions,
            kill_root=self.control,
            engines=ENGINES,
            account_ref="live-main",
            latches=self.latches,
            now=self.now,
            auto_state=lambda: self.auto,
            at_hand=lambda: self.auto,
            report_take=self._report,
            page=self.pages.append,
            log=self._log,
            serving=serving,
            **told,
        )
        self.chain.spawn = self._spawn
        if self.switch_on:
            assert self.chain.switch is not None
            self.chain.switch.spawn = lambda send: send()
        self.chain.started()
        return self.chain

    # ---- the night's steps -----------------------------------------------------------------------------------------
    def record(self, **over: Any) -> tuple[str, ArmingRecord]:
        """The automatic arming the api serves: issued this second, to the session's close."""
        end = self.t.astimezone(ET).replace(hour=16, minute=0, second=0, microsecond=0)
        doc: dict[str, Any] = {
            "schema": "quantdesk/control@1",
            "type": "arm",
            "account_ref": "live-main",
            "env": AUTO_ENV.value,
            **figures(),
            "issued_at": self.t.isoformat(),
            "expires_at": end.isoformat(),
            "actor": "auto.standing",
        }
        doc.update(over)
        return canonical_json(doc), ArmingRecord.from_dict(doc)

    def judge(
        self, raw: str, rec: ArmingRecord, *, env: Environment = AUTO_ENV, armed: bool = False, reconciled: bool = True
    ) -> Any:
        own = {"LEASE_NOT_HELD"} | (set() if reconciled else {"RECONCILE_UNCLEAN"})
        return self.chain.judge(
            raw,
            rec,
            env,
            lambda: list(self.pre_arm),
            armed=armed,
            starting=lambda: [c for c in self.pre_arm if c in own],
        )

    def take(self, **over: Any) -> ArmingRecord:
        """Everything green: judged, taken and settled, as the gateway does in one poll."""
        raw, rec = self.record(**over)
        codes = self.judge(raw, rec)
        assert codes == [], codes
        self.settle([])
        return rec

    def settle(self, codes: list[str]) -> None:
        """The judgement is settled, and the poll it was in ends: its one api call, the last thing in it. The answer is
        picked up as the next poll does it first of all."""
        self.chain.settle(codes)
        self.chain._send_report()
        self.chain._collect()

    def confirm(self, **over: Any) -> None:
        """Root's confirmation of tonight's arming, written now."""
        day = self.t.astimezone(ET).date().isoformat()
        doc = {
            "schema": "quantdesk-infra/arm-confirm@1",
            "ny_date": day,
            "ts": self.t.isoformat(),
            "figures_sha256": SHA,
        }
        (self.decisions / f"{day}.confirm.json").write_text(json.dumps({**doc, **over}))

    def taken_and_confirmed(self) -> ArmingRecord:
        rec = self.take()
        self.later(20)
        self.confirm()
        self.later(2)
        assert self.chain.step(rec) is None
        assert self.chain.entry_codes(rec) == []
        return rec

    def owner_record(self) -> ArmingRecord:
        return self.record(actor="owner")[1]

    def trade_file(self, engine: str = "gap_hunter", salt: str = "a", day: dt.date | None = None) -> Path:
        self.trades.mkdir(parents=True, exist_ok=True)
        d = day or self.t.astimezone(ET).date()
        p = self.trades / f"{intent_id(engine, d, canonical_json({'n': salt}))}.json"
        p.write_text("{}")
        return p

    def kill(self, state: int = 1, engine: str | None = None) -> None:
        kf = KillFiles(self.control, engine or ENGINES[0], engines=ENGINES)
        kf.set(KillState(state), "engine" if engine else "root", "owner", "TEST", self.t)
        self.touch()

    def kill_clear(self) -> None:
        KillFiles(self.control, ENGINES[0], engines=ENGINES).clear("root", "host", "HOST", self.t)
        self.touch()

    def marker(self) -> Any:
        return auto_arm.marker.read(self.data)

    def night(self) -> Any:
        return auto_arm.night.read(self.data)
