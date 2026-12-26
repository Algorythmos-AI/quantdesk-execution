"""QD-DEC-0005 (D-032): execution verifies the broker account before it sends anything, in every process that sends.

B1: the gate is in the broker adapter's `_send`, so no POST or DELETE (order, cancel, do-not-exercise) leaves a
process, serve or any job, until that process's own read of the account passed the owner's policy. B3: F5's options
level is exact. Plus: a journal of another account refuses to start, and QD_ACCOUNT_REF has no default."""

from __future__ import annotations

import ast
import datetime as dt
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import quantdesk_core.config as core_config
from pydantic import SecretStr
from quantdesk_core.clock import ET
from quantdesk_core.config import Environment
from quantdesk_core.errors import FailClosedError
from quantdesk_core.ids import client_order_id

from doubles.rig import Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution import jobs, runtime
from quantdesk_execution.broker.alpaca import TIMEOUT, VERIFY_TRIES, VERIFY_WAIT_S, AlpacaBroker
from quantdesk_execution.broker.base import AccountUnverified, BrokerRejected, TransportError
from quantdesk_execution.config import Settings
from quantdesk_execution.outbox.journal import Journal
from quantdesk_execution.risk import guard
from quantdesk_execution.risk.limits import Limits
from quantdesk_execution.types import AssetClass, OrderRequest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "quantdesk_execution"
KEY = SecretStr("k")
NUMBER = "LV0000AAA1"
ACCOUNT_DOC = {
    "account_number": NUMBER,
    "equity": "1000",
    "last_equity": "1000",
    "buying_power": "1000",
    "options_buying_power": "1000",
    "status": "ACTIVE",
    "multiplier": "1",
    "shorting_enabled": False,
    "options_approved_level": 2,
    "options_trading_level": 2,
}
ORDER = OrderRequest("qd-x-entry-0", "ABC", "buy", 1, "limit", "day", AssetClass.STOCK, limit_price=Decimal(20))


class Wire:
    """A mock Trading API: the account answers as set; every other request is counted and answered 200."""

    def __init__(self, account: Any = ACCOUNT_DOC, status: int = 200) -> None:
        self.account, self.status = account, status
        self.requests: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(f"{req.method} {req.url.path}")
        if req.url.path == "/v2/account":
            return httpx.Response(self.status, json=self.account)
        return httpx.Response(200, json={})

    def sends(self) -> list[str]:
        return [r for r in self.requests if not r.startswith("GET ")]


def adapter(wire: Wire, check: Any = lambda _n: [], sleeps: list[float] | None = None) -> AlpacaBroker:
    now = [1000.0]
    slept = [] if sleeps is None else sleeps

    def sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    return AlpacaBroker(
        KEY,
        KEY,
        Environment.LIVE,
        transport=httpx.MockTransport(wire),
        sleep=sleep,
        monotonic=lambda: now[0],
        account_check=check,
    )


# ---- B1: the adapter sends nothing before its own account read passed ---------------------------------------------
def test_b1_send_refused_until_verified() -> None:
    w = Wire()
    b = adapter(w)
    taken: list[str] = []
    real_take = b.budget.take

    def take(pool: Any) -> None:
        taken.append(pool)
        real_take(pool)

    b.budget.take = take  # type: ignore[method-assign,assignment]
    for send in (lambda: b.place(ORDER), lambda: b.cancel("b-1"), lambda: b.do_not_exercise("ABC261204C00020000")):
        with pytest.raises(AccountUnverified) as e:
            send()
        assert e.value.code == "ACCOUNT_UNVERIFIED"
    assert w.requests == [] and taken == []  # no request, and the rate budget untouched: nothing to resolve
    assert not b.account_verified


def test_b1_first_good_read_verifies_and_then_sends_go_out() -> None:
    w = Wire()
    asked: list[str] = []

    def check(n: str) -> list[str]:
        asked.append(n)
        return []

    b = adapter(w, check=check)
    b.account()
    assert b.account_verified and asked == [NUMBER]
    b.cancel("b-1")
    b.do_not_exercise("ABC261204C00020000")
    assert w.sends() == ["DELETE /v2/orders/b-1", "POST /v2/positions/ABC261204C00020000/do-not-exercise"]
    b.account()
    assert asked == [NUMBER]  # decided once: later reads are not checked again


def test_d032_startup_mismatch_refuses_every_send_and_is_never_undone() -> None:
    w = Wire()
    codes, asked = ["ACCOUNT_MISMATCH"], []

    def check(n: str) -> list[str]:
        asked.append(n)
        return list(codes)

    b = adapter(w, check=check)
    assert b.verify_account() is False
    assert b.account_refused == ("ACCOUNT_MISMATCH",) and not b.account_verified
    codes[:] = ["ACCOUNT_DENYLISTED"]  # a later read is never judged again: the first refusal stands
    b.account()
    codes.clear()  # nor does a read the policy would pass undo it
    b.account()
    assert not b.account_verified and b.account_refused == ("ACCOUNT_MISMATCH",) and len(asked) == 1
    with pytest.raises(AccountUnverified):
        b.place(ORDER)
    assert w.sends() == []
    assert w.requests.count("GET /v2/account") == 3  # one try at the start was enough: a refusal is not retried


@pytest.mark.parametrize("status", [503, 401, 403])
def test_d032_startup_unreadable_starts_unverified(status: int) -> None:
    w, sleeps = Wire(status=status), list[float]()
    b = adapter(w, sleeps=sleeps)
    assert b.verify_account() is False
    assert b.account_refused == () and not b.account_verified  # not refused: unverified, held
    assert w.requests == ["GET /v2/account"] * VERIFY_TRIES
    assert sleeps == [VERIFY_WAIT_S] * (VERIFY_TRIES - 1)  # about 30 s in all
    w.status = 200
    b._sleep(VERIFY_WAIT_S)  # the next poll, past the read's back-off
    b.account()  # a poll's own read passes: verified from then on
    assert b.account_verified


def test_b1_verified_flag_is_per_process() -> None:
    a, b = adapter(Wire()), adapter(Wire())
    a.account()
    assert a.account_verified and not b.account_verified  # never shared, copied or inherited


def test_b1_only_the_adapter_sets_the_verified_flag() -> None:
    """The flag is set by the adapter's own account read and nowhere else in shipped code."""
    setters = []
    for f in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            targets = node.targets if isinstance(node, ast.Assign) else []
            for t in targets:
                if isinstance(t, ast.Attribute) and t.attr in ("_verified", "account_verified", "account_refused"):
                    setters.append(f"{f.relative_to(SRC)}:{t.attr}")
    assert sorted(set(setters)) == [
        "broker/alpaca.py:_verified",
        "broker/alpaca.py:account_refused",
    ]


# ---- the gateway while unverified ----------------------------------------------------------------------------------
def test_d032_unverified_gateway_takes_no_entry_refuses_arming_and_pages(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.b.account_verified = False
    r.restart()  # a new process whose account read has not passed yet
    assert "ACCOUNT_UNVERIFIED" in r.gw.entries_off  # before its first poll too
    r.arm()
    assert not r.gw.armed() and "ACCOUNT_UNVERIFIED" in r.gw.arm_refused
    assert "ACCOUNT_UNVERIFIED" in r.pages
    r.quotes.set("ABC", "19.99", "20.01")
    assert "ACCOUNT_UNVERIFIED" in r.submit(r.intent()).codes and not r.b.placed
    r.b.account_verified = True  # a poll's read passed
    r.arm()
    assert r.gw.armed() and "ACCOUNT_UNVERIFIED" not in r.gw.entries_off
    assert r.submit(r.intent(qty=5)).status == "accepted"


def test_d032_unverified_refuses_every_send(tmp_path: Path) -> None:
    """Exits, stops, cancels and do-not-exercise are held before anything is journalled, and none of them counts as
    a broker refusal (no give-up, no refused-sell block): once verified they go out as before."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    stop_id = t.stop_broker_id
    _, w = r.entered(fill=False, symbol="XYZ")  # a working entry, for kill 1 to cancel
    wid = r.oms.s.ob.legs[w.entry_cid].broker_id or ""
    lines = len(r.journal.records())
    r.b.account_verified = False
    orders = len(r.b.orders)
    r.submit(r.intent("exit", qty=10, limit=19.98, stop=None))  # waits on the stop's cancel, which is held
    r.kill(1)  # cancels working entries
    r.gw.poll()
    r.gw._dne_now("ABC261204C00020000")
    assert r.b.unverified_sends == 1  # only the direct do-not-exercise reached the adapter's own gate
    assert len(r.b.orders) == orders and t.state == "open"
    assert not r.b.dne and r.b.orders[stop_id].status == "new" and r.b.orders[wid].status == "new"
    sent = [x for x in r.journal.records()[lines:] if x.get("event") in ("sent", "cancel_requested")]
    assert sent == []  # no leg was written for a send that never left
    assert t.sell_refusals == 0 and not t.sell_blocked and not t.protect_given_up
    r.b.account_verified = True
    r.fill_sells_when_sleeping("ABC")
    r.gw.poll()
    r.submit(r.intent("exit", qty=10, limit=19.97, stop=None))  # the engine asks again
    r.gw.poll()
    assert t.state == "closed" and r.b.orders[wid].status == "canceled"


def test_d032_a_refused_account_read_is_no_view_not_a_failed_poll(tmp_path: Path) -> None:
    """A key the host does not know (401/403) leaves the poll without a view (BROKER_VIEW_STALE), never a poll that
    raises before its health is written."""
    r = Rig(tmp_path)
    r.arm()

    def refused() -> Any:
        raise BrokerRejected(401, "read refused")

    r.b.account = refused  # type: ignore[method-assign]
    r.clock.t += dt.timedelta(seconds=60)
    r.gw.poll()
    assert "BROKER_VIEW_STALE" in r.pages


# ---- serve and the sending job --------------------------------------------------------------------------------------
class Pages:
    def __init__(self) -> None:
        self.paged: list[str] = []
        self.closed = 0

    def page(self, code: str) -> None:
        self.paged.append(code)

    def close(self, timeout_s: float) -> bool:
        self.closed += 1
        return False


def _serve(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, broker: Any, poll: Any, ran: list[str], auto: Any = None
) -> Pages:
    from quantdesk_execution import api_client, http_api
    from quantdesk_execution.broker import stream

    pages = Pages()
    auto = auto or SimpleNamespace(started=lambda: None)
    gw = SimpleNamespace(poll=poll, stream_healthy=False, on_trade_update=None, on_stream_state=None, auto=auto)
    secrets = SimpleNamespace(qd_engine_keys=KEY, qd_publish_key=KEY)
    broker.env = Environment.LIVE
    broker.streams = []

    def keys(env: Any) -> tuple[Any, Any]:
        broker.streams.append(("keys", env))
        return KEY, KEY

    monkeypatch.setattr(core_config, "read_broker_keys", keys)
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    monkeypatch.setenv("QD_ACCOUNT_REF", "live-main")
    monkeypatch.setattr(runtime, "build", lambda *_a, **_k: (gw, broker, secrets, pages))

    def trade_stream(*a: Any, **_k: Any) -> Any:
        ran.append("stream")
        broker.streams.append(("stream", *a[:3]))
        return SimpleNamespace(run=lambda _stop: None)

    monkeypatch.setattr(stream, "TradeUpdatesStream", trade_stream)
    monkeypatch.setattr(http_api.EngineKeys, "parse", lambda _s: None)
    monkeypatch.setattr(
        http_api, "Server", lambda *_a: SimpleNamespace(start=lambda: ran.append("http"), stop=lambda: None)
    )
    monkeypatch.setattr(api_client, "ApiClient", lambda *_a: None)
    monkeypatch.setattr(jobs, "dead_mans_switch", lambda *_a: None)
    monkeypatch.setattr(jobs, "write_health", lambda *_a: ran.append("health"))
    monkeypatch.setattr(jobs, "event_publisher", lambda *_a: SimpleNamespace(join=lambda _t: None))
    monkeypatch.setattr(jobs, "minute_tick", lambda *_a: None)
    monkeypatch.setattr("signal.signal", lambda *_a: None)
    real = cli.serve_loop

    def loop(stop: threading.Event, *args: Any, **kwargs: Any) -> None:
        polls = [0]

        def wait(_timeout: float | None = None) -> bool:
            polls[0] += 1
            if polls[0] >= 3:
                stop.set()
            return stop.is_set()

        real(stop, wait, **kwargs)

    monkeypatch.setattr(cli, "serve_loop", loop)
    return pages


def test_d032_serve_refuses_to_start_on_a_refused_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broker = SimpleNamespace(verify_account=lambda: False, account_refused=("ACCOUNT_DENYLISTED",))
    ran: list[str] = []
    pages = _serve(monkeypatch, tmp_path, broker, lambda: ran.append("poll"), ran)
    assert cli.main(["serve"]) == cli.REFUSED
    assert ran == [] and pages.paged == ["ACCOUNT_DENYLISTED"] and pages.closed == 1  # no stream, no poll


def test_d032_serve_starts_unverified_and_exits_when_a_poll_finds_another_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker = SimpleNamespace(verify_account=lambda: False, account_refused=())

    ran: list[str] = []

    def poll() -> None:
        ran.append("poll")
        broker.account_refused = ("ACCOUNT_MISMATCH",)  # the first read that worked

    pages = _serve(monkeypatch, tmp_path, broker, poll, ran)
    assert cli.main(["serve"]) == cli.REFUSED
    assert ran == ["stream", "http", "poll", "health"]  # it started (unverified), and one poll ended it
    assert pages.paged == ["ACCOUNT_MISMATCH"] and pages.closed == 1


def test_d032_serve_with_a_verified_account_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broker = SimpleNamespace(verify_account=lambda: True, account_refused=())
    ran: list[str] = []
    pages = _serve(monkeypatch, tmp_path, broker, lambda: ran.append("poll"), ran)
    assert cli.main(["serve"]) == cli.OK
    assert ran.count("poll") == 3 and pages.paged == []
    # D-032: the trade stream is the adapter's env, with that env's own key pair
    assert broker.streams == [("keys", Environment.LIVE), ("stream", KEY, KEY, Environment.LIVE)]


def _job(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, broker: Any) -> tuple[Pages, list[str]]:
    pages, swept = Pages(), []
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    monkeypatch.setenv("QD_ACCOUNT_REF", "live-main")
    monkeypatch.setattr(runtime, "build", lambda *_a, **_k: (object(), broker, object(), pages))

    def sweep(_gw: Any, **_k: Any) -> int:
        swept.append("sweep")
        return jobs.OK

    monkeypatch.setattr(jobs, "expiry_sweep", sweep)
    return pages, swept


@pytest.mark.parametrize(
    ("refused", "paged"), [((), ["ACCOUNT_UNVERIFIED"]), (("ACCOUNT_NOT_PAPER",), ["ACCOUNT_NOT_PAPER"])]
)
def test_b1_expiry_sweep_verifies_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refused: tuple[str, ...], paged: list[str]
) -> None:
    """An unreadable or another account: the job exits refused and sends no do-not-exercise."""
    broker = SimpleNamespace(verify_account=lambda: False, account_refused=refused)
    pages, swept = _job(monkeypatch, tmp_path, broker)
    assert cli.main(["expiry-sweep"]) == cli.REFUSED
    assert swept == [] and pages.paged == paged and pages.closed == 1


def test_b1_expiry_sweep_runs_once_verified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broker = SimpleNamespace(verify_account=lambda: True, account_refused=())
    pages, swept = _job(monkeypatch, tmp_path, broker)
    assert cli.main(["expiry-sweep"]) == cli.OK
    assert swept == ["sweep"] and pages.paged == []


def test_d032_the_sweeps_budget_counts_the_account_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """systemd's limit runs from the job's start, so the time the account check took comes off the sweep's budget:
    two reads that time out, then 60 contracts on a hung broker, and DNE_SWEEP_FAILED still goes out with the reserve
    in hand (#43's rule), never after the job was killed."""
    r = Rig(tmp_path, now=dt.datetime.combine(dt.date(2026, 12, 4), dt.time(14, 55), tzinfo=ET))
    for i in range(60):
        r.b.pos[f"ABC261204C{10_000 + i * 500:08d}"] = [1, Decimal("2.00"), AssetClass.OPTION]
    call = float(TIMEOUT.connect or 0) + float(TIMEOUT.read or 0)

    def slow(contract: str) -> None:
        r.clock.sleep(call)
        raise TransportError("read timeout")

    r.b.do_not_exercise = slow  # type: ignore[method-assign]

    def verify() -> bool:
        r.clock.sleep(2 * (call + VERIFY_WAIT_S))
        return True

    pages = Pages()
    paged_at: list[float] = []
    r.gw.page = lambda code: paged_at.append(r.clock().timestamp()) if code == "DNE_SWEEP_FAILED" else None
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    monkeypatch.setenv("QD_ACCOUNT_REF", "live-main")
    broker = SimpleNamespace(verify_account=verify, account_refused=())
    monkeypatch.setattr(runtime, "build", lambda *_a, **_k: (r.gw, broker, object(), pages))
    sweep = jobs.expiry_sweep

    def now() -> float:
        return r.clock().timestamp()

    monkeypatch.setattr(jobs, "expiry_sweep", lambda gw, **k: sweep(gw, r.clock.sleep, now, **k))
    monkeypatch.setattr(time, "monotonic", now)  # the job's own clock: main reads it before the account check
    start = r.clock().timestamp()
    assert cli.main(["expiry-sweep"]) == jobs.FAILED
    assert len(paged_at) == 1 and paged_at[0] - start <= jobs.EXPIRY_SWEEP_TIMEOUT_S - jobs.dne_reserve_s() + call


def test_d032_an_exit_refused_while_unverified_goes_out_on_a_re_post(tmp_path: Path) -> None:
    """A bare position's exit refused because the account was not yet verified: the identical exit, which has the same
    id all day, is tried again once it is, never refused from the cache for the session (#712)."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    r.b.orders[t.stop_broker_id].status = "canceled"
    r.b.account_verified = False
    r.gw.poll()
    doc = r.intent("exit", qty=10, limit=19.98, stop=None)
    assert r.submit(doc).codes == ["ACCOUNT_UNVERIFIED"]
    assert r.submit(doc).codes == ["ACCOUNT_UNVERIFIED"]  # still unverified: refused again, nothing sent
    r.b.account_verified = True
    r.fill_sells_when_sleeping("ABC")
    assert r.submit(doc).status == "accepted"
    r.gw.poll()
    assert t.state == "closed"


# ---- the journal is one account's; the ref has no default ----------------------------------------------------------
def test_d032_old_journal_ref_refused(tmp_path: Path) -> None:
    jp = tmp_path / "journal" / "execution.jsonl"
    assert runtime.journal_account_codes(Journal(jp), "paper-main") == []  # none yet: JOURNAL_MISSING at arming
    Journal.create(jp, "live-main", dt.datetime(2026, 12, 1, tzinfo=dt.UTC))
    assert runtime.journal_account_codes(Journal(jp), "live-main") == []
    assert runtime.journal_account_codes(Journal(jp), "paper-main") == ["JOURNAL_ACCOUNT_MISMATCH"]
    assert runtime.journal_account_codes(Journal(jp, read_only=True), "paper-main") == ["JOURNAL_ACCOUNT_MISMATCH"]


def test_d032_account_ref_required(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for env in ({}, {"QD_ACCOUNT_REF": ""}, {"QD_ACCOUNT_REF": "  "}):
        with pytest.raises(FailClosedError) as e:
            Settings.from_environ(env)
        assert e.value.codes == ("ACCOUNT_REF_NOT_ALLOWED",)
    assert Settings.from_environ({"QD_ACCOUNT_REF": "paper-main"}).account_ref == "paper-main"
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    monkeypatch.delenv("QD_ACCOUNT_REF", raising=False)
    monkeypatch.setattr(runtime, "build", lambda *_a, **_k: pytest.fail("built without an account ref"))
    assert cli.main(["arm-window-check"]) == cli.REFUSED
    assert cli.main(["health"]) == cli.FAILED  # the healthcheck needs no account: no file, not healthy


# ---- B3: F5's trading level is exact and its approved level at least that (owner, 21 Dec 2026) ----------------------
@pytest.mark.parametrize(
    ("approved", "trading", "ok"),
    [
        (2, 2, True),
        (3, 2, True),  # Alpaca's paper accounts: approved at 3, the trading level lowered to 2 by the owner's setting
        (4, 2, True),
        (2, 3, False),
        (3, 3, False),
        (1, 2, False),
        (2, 1, False),
        (1, 1, False),
        (None, 2, False),
        (2, None, False),
        (None, None, False),
    ],
)
def test_b3_f5_trading_level_equals_the_limit_and_approved_level_is_at_least_it(
    approved: int | None, trading: int | None, ok: bool
) -> None:
    acct = SimpleNamespace(
        multiplier="1", shorting_enabled=False, options_approved_level=approved, options_trading_level=trading
    )
    assert guard.account_fact_codes(acct, Limits()) == ([] if ok else ["ACCOUNT_FACTS_MISMATCH"])  # type: ignore[arg-type]


def test_b3_an_account_trading_above_level_2_cannot_arm(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.b.options_approved_level = r.b.options_trading_level = 3
    r.arm()
    assert not r.gw.armed() and "ACCOUNT_FACTS_MISMATCH" in r.gw.arm_refused


def test_b3_an_account_approved_at_3_and_trading_at_2_arms(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.b.options_approved_level = 3
    r.arm()
    assert r.gw.armed(), r.gw.arm_refused


# ---- the word rule --------------------------------------------------------------------------------------------------
def test_d032_no_paper_word_in_src_but_provenance(tmp_path: Path) -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    from check_no_paper_host import offenders

    src = tmp_path / "src" / "pkg"
    src.mkdir(parents=True)
    (src / "ported.py").write_text("# Ported from x@1 a/paper.py; changes: none\nX = 1\n", encoding="utf-8")
    assert offenders([tmp_path / "src"]) == []  # the provenance line may name it
    (src / "mode.py").write_text('"""One adapter."""\nWORD = "PAPER"\n', encoding="utf-8")
    assert offenders([tmp_path / "src"]) == [f"the word paper in shipped source past its first line: {src}/mode.py:2"]
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "d.md").write_text("title\nthe paper account (D-032)\n", encoding="utf-8")
    assert offenders([tmp_path / "docs"]) == []  # docs keep the host ban only
    assert offenders([ROOT / "src", ROOT / "docs", ROOT / "README.md"]) == []


def test_d032_the_sender_holds_a_send_before_journalling(tmp_path: Path) -> None:
    """The sender's own check, before the outbox: a held send leaves no leg and no journal line, and never reaches
    the adapter (which would hold it too, but only after the leg was written)."""
    r = Rig(tmp_path)
    r.arm()
    _, t = r.entered()
    lines = len(r.journal.records())
    r.b.account_verified = False
    cid = client_order_id(t.trade_id, "exit", 9)
    req = OrderRequest(cid, "ABC", "sell", 1, "limit", "day", AssetClass.STOCK, limit_price=Decimal("19.90"))
    with pytest.raises(AccountUnverified):
        r.sender.send("exit", t.trade_id, t.engine, req, entry=False)
    assert r.b.unverified_sends == 0 and cid not in r.outbox.legs and r.journal.records()[lines:] == []
