"""`python -m quantdesk_execution <command>`. Exit codes tell the truth (#724):

    0  done, and nothing was refused        2  usage error
    1  failed (an error, or the check could not be completed)
    3  refused: the check ran and the answer is no (not armed-ready, a reconcile mismatch, ...)

Commands: `serve` (the gateway), `arm-window-check` (09:20 NY), `eod-reconcile` (16:45 NY), `expiry-sweep`
(15:12 NY), `health` (the image's HEALTHCHECK: reads /data/health.json).
"""

from __future__ import annotations

import datetime as dt
import json
import signal
import sys
import threading
import time
from pathlib import Path

from quantdesk_core.errors import FailClosedError

OK, FAILED, USAGE, REFUSED = 0, 1, 2, 3


def _health(path: Path, max_age_s: float = 60.0, now: dt.datetime | None = None) -> int:
    """OK when the gateway wrote a health document in the last `max_age_s` and it is not down. A document stamped in
    the future is not believed (a clock that jumped)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        age = ((now or dt.datetime.now(dt.UTC)) - dt.datetime.fromisoformat(doc["ts"])).total_seconds()
    except (OSError, ValueError, KeyError, TypeError):
        return FAILED
    if age > max_age_s or age < -5 or doc.get("status") == "down":
        return FAILED
    return OK


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("serve", "arm-window-check", "eod-reconcile", "expiry-sweep", "health"):
        sys.stderr.write(
            "usage: python -m quantdesk_execution serve|arm-window-check|eod-reconcile|expiry-sweep|health\n"
        )
        return USAGE
    from quantdesk_execution.config import Settings, environ

    settings = Settings.from_environ(environ())
    if argv[0] == "health":
        return _health(settings.paths.health)
    from quantdesk_execution import __version__, jobs
    from quantdesk_execution.lease.locks import process_lock
    from quantdesk_execution.runtime import build, log

    try:
        gw, broker, secrets = build(settings, dict(environ()), job=argv[0] != "serve")
    except FailClosedError as e:
        log("refused_to_start", codes=list(e.codes))
        return REFUSED
    if argv[0] == "arm-window-check":
        return jobs.arm_window_check(gw)
    if argv[0] == "eod-reconcile":
        return jobs.eod_reconcile(gw, broker, settings.paths.data)
    if argv[0] == "expiry-sweep":
        return jobs.expiry_sweep(gw)
    with process_lock(settings.paths.lock) as got:
        if not got:
            log("refused_to_start", codes=["GATEWAY_ALREADY_RUNNING"])
            return REFUSED
        from quantdesk_core.config import Environment

        from quantdesk_execution.broker.stream import TradeUpdatesStream, ws_connector
        from quantdesk_execution.http_api import EngineKeys, Server

        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        stream = TradeUpdatesStream(
            secrets.qd_alpaca_live_key_id,
            secrets.qd_alpaca_live_secret_key,
            Environment.LIVE,
            gw.on_trade_update,
            on_state=gw.on_stream_state,
            connect=ws_connector(settings.proxy_url),
        )
        threading.Thread(target=stream.run, args=(stop,), name="trade-updates", daemon=True).start()
        srv = Server(gw, EngineKeys.parse(secrets.qd_engine_keys), __version__, settings.internal_port)
        srv.start()
        hc = jobs.dead_mans_switch(log, settings.proxy_url)
        last_ping = 0.0
        while not stop.is_set():
            try:
                gw.poll()
                jobs.write_health(gw, settings.paths.health, __version__)
                if hc is not None and time.monotonic() - last_ping >= 60 and gw.j.healthy:
                    hc.ping_async(jobs.HC_SLUG)  # off-host: silence pages within 2 minutes (#636)
                    last_ping = time.monotonic()
            except Exception as e:  # noqa: BLE001 — the loop never dies; the broker-side stops are the backstop
                log("poll_failed", error=e.__class__.__name__)
            stop.wait(2.0 if gw.stream_healthy else 1.0)
        srv.stop()
        time.sleep(0.1)
    return OK


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
