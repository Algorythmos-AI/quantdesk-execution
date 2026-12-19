"""Core v0.3.1: the gateway and its jobs page under their own roles (`owner`).

core 0.3.1 records, in a priority-5 page's 60 s marker, the role and the `Alerts` instance that raised it. That
instance claims the marker at 60 s; any other one (another role, a sibling, a restarted successor) only at 120 s, and
leaves a tombstone from which the raising instance raises it too. With a role, `Pager.close` also counts the
instance's own spooled, still unsent priority-5 pages as lost. `owner=None` is core 0.3.0: anyone claims at 60 s.

These tests use core's real `Alerts` and `Pager` on a tmp root, a wire that fails, and a clock the test moves. The
construction sites are reached through `runtime.build` and the `pager-check` command themselves, with only the
secrets (and the wire under `Alerts.from_secrets`) replaced.
"""

from __future__ import annotations

import ast
import contextlib
import functools
import inspect
import json
import re
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core import alerts as core_alerts
from quantdesk_core.alerts import Alerts, PageLostError, Pager
from quantdesk_core.pushover import PushoverTarget
from quantdesk_core.telegram import TelegramTarget

import check_core_pin
from doubles.rig import Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution import jobs, runtime
from quantdesk_execution.config import ExecutionSecrets, Settings

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "quantdesk_execution"
TG = TelegramTarget.of(SecretStr("4242:test-token-for-tests-only_x"), "-1007")  # test values, real shapes only
PO = PushoverTarget(SecretStr("t" * 30), SecretStr("u" * 30))
UP = "PROTECT_FAILED"  # a priority-5 page (runtime.page_priority)


class Clock:
    """core's `Alerts` clock (epoch seconds), moved by the test."""

    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Wire:
    """Both channels' wire: every request recorded, every answer `status` until the test changes it."""

    def __init__(self, status: int = 503) -> None:
        self.status = status
        self.requests: list[httpx.Request] = []

    def _answer(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if self.status == 200:
            ok = {"ok": True} if "telegram" in str(req.url) else {"status": 1, "request": "r"}
            return httpx.Response(200, json=ok)
        if self.status in (400, 401):  # refused: Telegram 401, Pushover 400
            return httpx.Response(self.status, json={"ok": False, "status": 0})
        return httpx.Response(self.status)

    def alerts(self, root: Path, clock: Clock, owner: str | None) -> Alerts:
        t = httpx.MockTransport(self._answer)
        return Alerts(root, TG, transport=t, pushover_target=PO, pushover_transport=t, clock=clock, owner=owner)


class _Built(BaseException):
    """Stops `runtime.build` right after it built its Pager (not an Exception: build catches those)."""


class Host:
    """`runtime.build` and the `pager-check` command on a tmp data dir. `Alerts.from_secrets` hands out core's real
    Alerts on the test wire and clock, with the root and owner the caller passed; every call is recorded."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wire: Wire, clock: Clock) -> None:
        self.data = tmp_path / "host"
        self.data.mkdir()
        self.wire, self.clock, self.mp = wire, clock, monkeypatch
        self.built: list[tuple[Path, str | None]] = []
        self.pagers: list[Pager] = []

        def from_secrets(root: Path, *a: Any, owner: str | None = None, **k: Any) -> Alerts:
            self.built.append((root, owner))
            return wire.alerts(root, clock, owner)

        monkeypatch.setattr(Alerts, "from_secrets", staticmethod(from_secrets))
        monkeypatch.setattr(ExecutionSecrets, "load", staticmethod(lambda *a, **k: object()))
        monkeypatch.setenv("QD_DATA", str(self.data))
        monkeypatch.setenv("QD_CONTROL", str(self.data))

    def pager(self, *, job: bool) -> Pager:
        """The Pager `runtime.build` builds, its watchdog ticking fast so a test waits milliseconds, not seconds."""
        got: list[Pager] = []

        def pages(pager: Pager | None, *a: Any, **k: Any) -> Any:
            assert pager is not None, "build could not build its pager"
            got.append(pager)
            raise _Built

        with self.mp.context() as m:
            m.setattr(runtime, "Pager", functools.partial(Pager, tick_s=0.01, flush_every_s=0.01))
            m.setattr(runtime, "Pages", pages)
            with pytest.raises(_Built):
                runtime.build(Settings.from_environ({"QD_DATA": str(self.data)}), {}, job=job)
        self.pagers.append(got[0])
        return got[0]

    def close(self) -> None:
        for p in self.pagers:
            with contextlib.suppress(PageLostError):  # a test may leave a loss for close to raise
                p.close(1.0)


def _until(cond: Callable[[], bool], s: float = 3.0) -> bool:
    for _ in range(int(s / 0.01)):
        if cond():
            return True
        threading.Event().wait(0.01)
    return cond()


def _markers(root: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((root / "spool" / ".p5").glob("*.json"))]


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Host]:
    h = Host(monkeypatch, tmp_path, Wire(), Clock())
    yield h
    h.close()


# ---- every construction site passes its role --------------------------------------------------------------------


def test_every_alerts_the_execution_builds_names_its_role(host: Host) -> None:
    """The serving gateway's Pager is `exec-gateway` on /data/alerts; a job's is `exec-jobs` on /data/alerts-jobs; the
    09:05 pager check's Alerts is `exec-jobs` on /data/alerts (whose channels it tests). A site that lost its role
    would claim every marker on its root at 60 s, a predecessor's or a sibling's included, as core 0.3.0 did."""
    gw = host.pager(job=False)
    job = host.pager(job=True)
    assert cli.main(["pager-check"]) in (jobs.OK, jobs.REFUSED)  # the wire refuses: the verdict does not matter here
    assert host.built == [
        (host.data / "alerts", "exec-gateway"),
        (host.data / "alerts-jobs", "exec-jobs"),
        (host.data / "alerts", "exec-jobs"),
    ]
    assert gw.alerts.owner == "exec-gateway" and job.alerts.owner == "exec-jobs"
    gw.fire("k", "QD execution", "execution: protect_failed", 5)  # the role is on the disk too, in the 60 s marker
    assert _until(lambda: [m.get("owner") for m in _markers(host.data / "alerts")] == ["exec-gateway"])


def test_no_alerts_in_src_is_built_without_a_role() -> None:
    """Every construction of core's Alerts under src passes `owner=` (a new site must choose its role), and each
    role is one core accepts: a name core refuses (ValueError) would leave the gateway with no pager at all."""
    calls: list[str] = []
    for f in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            direct = isinstance(fn, ast.Name) and fn.id == "Alerts"
            factory = (
                isinstance(fn, ast.Attribute)
                and isinstance(fn.value, ast.Name)
                and fn.value.id == "Alerts"
                and fn.attr in ("from_secrets", "for_relay", "for_relay_from_secrets")
            )
            if direct or factory:
                where = f"{f.relative_to(SRC)}:{node.lineno}"
                calls.append(where)
                assert any(k.arg == "owner" for k in node.keywords), f"{where} builds Alerts without a role"
    assert len(calls) == 2, calls  # runtime.pager_alerts and runtime.probe_alerts; a new site needs a look
    roles = {runtime.alerts_role(job=False), runtime.alerts_role(job=True), runtime.JOBS_ROLE}
    assert roles == {"exec-gateway", "exec-jobs"}
    assert all(core_alerts.ROLE_PATTERN.fullmatch(r) for r in roles)


# ---- the gateway's own lost page --------------------------------------------------------------------------------


def test_the_gateway_raises_its_own_lost_priority_5_page_at_60_s(host: Host, tmp_path: Path) -> None:
    """Both channels answer 503: the page is spooled on each, so only its 60 s marker (on core's clock) can tell the
    gateway it was never sent. The instance that raised it claims it at 60 s, not 120 s: PAGE_LOST, entries off."""
    pages = runtime.Pages(host.pager(job=False), lambda c: c.lower(), lambda e, **f: None)
    r = Rig(tmp_path)
    r.arm()
    r.gw.pager_check = pages.check
    pages.page(UP)
    root = host.data / "alerts"
    assert _until(lambda: len(list((root / "spool").rglob("*-*.json"))) == 2)  # spooled on both channels
    host.clock.t += 59
    for _ in range(30):  # 0.3 s of watchdog sweeps
        threading.Event().wait(0.01)
        r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off and len(_markers(root)) == 1
    host.clock.t += 2  # 61 s

    def lost() -> bool:
        r.gw.poll()
        return "PAGE_LOST" in r.gw.entries_off

    assert _until(lost)
    assert _markers(root) == [] and not list((root / "spool" / ".p5").glob("*.taken"))  # its own claim: no tombstone


def test_a_restarted_gateway_raises_its_predecessor_s_lost_page_at_120_s(host: Host) -> None:
    """The role's cost, accepted (core 0.3.1): a restarted gateway is a new instance, so a lost page its predecessor
    raised is claimed at 120 s, not 60 s (the predecessor, had it lived, would have raised it at 60 s). Never later:
    at 120 s the successor counts it, and leaves a tombstone the raising instance collects if it still runs."""
    root = host.data / "alerts"
    first = runtime.pager_alerts(host.data, None, job=False)
    assert first.fire("k", "QD execution", "execution: protect_failed", 5)  # spooled on both channels (503)
    successor = runtime.pager_alerts(host.data, None, job=False)  # the same role, a new process
    host.clock.t += 61
    assert successor.flush().lost == 0  # the predecessor's to claim first
    assert len(_markers(root)) == 1
    host.clock.t += 60  # 121 s
    assert successor.flush().lost == 1
    assert _markers(root) == [] and len(list((root / "spool" / ".p5").glob("*.taken"))) == 1
    with pytest.raises(PageLostError):  # the predecessor, still running, hears of it from the tombstone
        first.flush_and_check()


# ---- a job's lost page at exit ------------------------------------------------------------------------------------


def _run_job(monkeypatch: pytest.MonkeyPatch, pages: runtime.Pages) -> int:
    def build(*a: Any, **k: Any) -> Any:
        return object(), object(), object(), pages

    def job(gw: Any) -> int:
        pages.page(UP)
        return jobs.OK

    monkeypatch.setattr(runtime, "build", build)
    monkeypatch.setattr(jobs, "arm_window_check", job)
    return cli.main(["arm-window-check"])


@pytest.mark.parametrize("status", [401, 503], ids=["refused", "spooled"])
def test_a_job_s_lost_page_at_exit_exits_1_counted_once(
    host: Host, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """A job's priority-5 page refused on both channels (lost when it settles) or spooled on both (still unsent at
    exit): the job exits 1, and the page is counted once. With its role, core's `Pager.close` raises for the spooled
    page itself, beside `Pages.close`'s own spool count; `Pages.close` folds both into one verdict and one log line."""
    host.wire.status = status
    pager = host.pager(job=True)
    seen: list[tuple[str, dict[str, Any]]] = []
    pages = runtime.Pages(pager, lambda c: c.lower(), lambda e, **f: seen.append((e, f)))
    assert _run_job(monkeypatch, pages) == jobs.FAILED
    assert pager.lost == 1  # one page, one loss: the Pager's close, its sweep and the last flush never add a second
    assert seen.count(("page_lost", {"code": "JOB_EXIT"})) == 1
    host.pagers.remove(pager)  # closed by the job


def test_a_job_page_spooled_at_close_counts_lost_even_if_the_last_flush_sends_it(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stricter than core 0.3.0, on purpose: the page is still spooled when the job's Pager closes, so core 0.3.1's
    `Pager.close` counts it lost (no later sweep of this process would see it). `Pages.close`'s one retry then sends
    it, yet the job still exits 1: a late page is a false alarm on the fail-closed side, and the exception is never
    swallowed. Under 0.3.0 this job exited 0."""
    pager = host.pager(job=True)
    pages = runtime.Pages(pager, lambda c: c.lower(), lambda e, **f: None)
    close = pager.close

    def close_then_recover(timeout_s: float = 15.0) -> None:
        try:
            close(timeout_s)
        finally:
            host.wire.status = 200  # the channels are back for Pages.close's retry flush,
            host.clock.t += 6  # past Pushover's retry gap, well inside the page's 60 s

    monkeypatch.setattr(pager, "close", close_then_recover)
    assert _run_job(monkeypatch, pages) == jobs.FAILED
    assert pager.lost == 1 and pager.alerts.spool_count() == 0  # it went out on the retry, and still counted
    host.pagers.remove(pager)


# ---- the pin ------------------------------------------------------------------------------------------------------


def _pin_mentions(root: Path, pin: str) -> list[str]:
    """The files under `root` that name a core commit, each checked against `pin`. Hidden folders (but .github), the
    vendored `_core` checkout and a local `mutants/` copy (mutmut's, which holds its own copies of these files) are
    not the repository's own files."""
    seen: list[str] = []
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        hidden = any(x.startswith(".") and x != ".github" for x in rel.parts)
        if not f.is_file() or hidden or rel.parts[0] in ("_core", "mutants") or f.suffix == ".pyc":
            continue
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for sha in re.findall(r"quantdesk-core@([0-9a-f]{7,40})", text):
            seen.append(str(rel))
            assert sha == pin, f"{rel} pins quantdesk-core at another commit"
        for sha in re.findall(r"[Cc]ore v\d+\.\d+\.\d+ \(([0-9a-f]{7,40})\)", text):
            seen.append(str(rel))
            assert pin.startswith(sha), f"{rel} names another core commit"
    return seen


def test_the_pin_scan_skips_a_local_mutants_folder(tmp_path: Path) -> None:
    """mutmut leaves `mutants/` in the checkout with copies of these files: an older copy there is not a second pin."""
    pin = "a" * 40
    (tmp_path / "pyproject.toml").write_text(f"quantdesk-core@{pin}", encoding="utf-8")
    (tmp_path / "mutants").mkdir()
    (tmp_path / "mutants" / "pyproject.toml").write_text(f"quantdesk-core@{'b' * 40}", encoding="utf-8")
    assert _pin_mentions(tmp_path, pin) == ["pyproject.toml"]


def test_the_core_pin_is_the_same_everywhere() -> None:
    """core.pin is the one source: pyproject's git dependency names it, the Makefile and CI read it (no sha of their
    own), every `quantdesk-core@<sha>` and every 'Core vX.Y.Z (<sha>)' note in the repository names it, and the
    installed core has the roles this repository passes (`owner`, core 0.3.1)."""
    pin = (ROOT / "core.pin").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"[0-9a-f]{40}", pin)
    assert check_core_pin.problems() == []
    seen = _pin_mentions(ROOT, pin)
    assert "pyproject.toml" in seen and "docs/tests.md" in seen
    for name in ("Makefile", ".github/workflows/ci.yml"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "core.pin" in text and pin not in text  # read from core.pin, never written twice
    assert "owner" in inspect.signature(Alerts.from_secrets).parameters
