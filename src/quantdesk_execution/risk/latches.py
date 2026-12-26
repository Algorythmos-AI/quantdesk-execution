# Ported from trading-lab-research@96b66c09 src/wt/risk/options_guard.py (Latches) + src/wt/risk/virtual_account.py (durable writes); changes: dollar latches from broker equity, per engine, correlated, no virtual book.
"""Dollar loss latches, as files, durable before they are believed.

  day         account equity - last_equity <= -per_day_max_loss (the broker's own figures, read fresh)
  week        the week's closed days (recorded at each session's end) plus today <= -per_week_max_loss
  engine:<e>  an engine's realised loss today <= -per_trade_max_loss x 2 (it keeps losing: it stops)
  correlated  two engines each down more than `correlated_loss_usd` today: every engine stops

A latch is a file under `root`, written atomically and fsynced with its folder. An unreadable latch file is a latch in
force: a latch is never assumed away. The day and week latches end with their key (the New York date, the ISO week);
nothing in code clears one early. The owner removes a file by hand, which the journal records at the next arming.
Latched means: entries off and the session disarmed (reason LATCH); exits and protection carry on.

Some latches are standing: they have no date and hold across sessions until the owner removes the file, after finding
the cause. They are execution faults, not losses:

  unprotected     an open trade, with no exit under way, had no resting stop at `unprotected_polls_latch` fresh
                  polls in a row (the stop could not be put back)
  stop_slippage   `stop_slips_latch` stop exits since the latch was last cleared each filled past its stop by more
                  than the larger of `stop_slip_r` R and `stop_slip_min_usd` a share: the stops do not hold the
                  planned loss, so sizing on the stop distance is not safe
  engine_silent   an engine sent no heartbeat for `engine_silent_s` of the session while a trade of its own held
                  (risk/standing.py, which also closes that engine's trades)
  exit_not_flat   an engine's exit or flatten of a whole trade was first asked `exit_not_flat_s` ago and the trade
                  still holds
  sell_refused    the broker refused a trade's sell `MAX_SELL_REFUSALS` times with none taken in between (a sell this
                  gateway's own call budget turned away does not count: that blocks the trade, and trips nothing)
  held_past_close a trade still held a position after its session's close (tripped also when nothing is armed)
  blind_exits     an engine posted its first blind exit (EXIT_BLIND, EXIT_BLIND_R<n>) of a second trade on one day
  database_lost   the lease store could not be reached for 45 s while the gateway was armed or held a trade
                  (risk/database_lost.py, which also closes the trades)
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Final

KINDS: Final = ("week", "day", "correlated")
# no date: in force until the owner removes the file
STANDING: Final = (
    "unprotected",
    "stop_slippage",
    "engine_silent",
    "exit_not_flat",
    "sell_refused",
    "held_past_close",
    "blind_exits",
    "database_lost",
)


def week_key(d: dt.date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def _fsync_dir(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def durable_write(path: Path, text: str) -> None:
    """Temp file, fsync, rename, fsync the folder: after this returns the content survives a power cut."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)
    _fsync_dir(path.parent)


def durable_remove(path: Path) -> None:
    """Remove `path` (unlink is atomic) and fsync its folder: after this returns the removal survives a power cut.
    A file or folder already gone is removed; any other failure raises OSError."""
    try:
        path.unlink()
    except FileNotFoundError:
        if not path.parent.is_dir():
            return
    _fsync_dir(path.parent)


class Latches:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, kind: str) -> Path:
        return self.root / kind.replace(":", "_")

    def trip(self, kind: str, key: str, code: str, at: dt.datetime) -> None:
        durable_write(self._path(kind), json.dumps({"key": key, "code": code, "at": at.isoformat()}))

    def _key_live(self, kind: str, key: str, day: dt.date) -> bool:
        if kind == "week":
            return key == week_key(day)
        return key == day.isoformat()

    def active(self, day: dt.date, engine: str | None = None) -> list[str]:
        """Every latch in force on `day` (for `engine`, when given). Unreadable files count as in force."""
        names = [*KINDS, *STANDING, *([f"engine:{engine}"] if engine else [])]
        out = []
        for kind in names:
            p = self._path(kind)
            try:
                if not p.exists():
                    continue
                key = str(json.loads(p.read_text(encoding="utf-8"))["key"])
            except (OSError, ValueError, KeyError, TypeError):
                out.append(f"{kind}:unreadable")
                continue
            if kind in STANDING or self._key_live(kind if kind == "week" else "day", key, day):
                out.append(kind)
        if not self.root.exists():
            return out
        try:
            next(iter(self.root.iterdir()), None)
        except OSError:
            out.append("folder:unreadable")
        return out

    # ---- the standing latches ----------------------------------------------------------------------------------
    def _slips_path(self) -> Path:
        return self.root / "stop_slips.json"

    def stop_slips(self) -> list[str]:
        """The trades whose stop slipped since the stop-slippage latch was last cleared. Unreadable raises."""
        p = self._slips_path()
        if not p.exists():
            return []
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
            raise ValueError("stop_slips.json is not a list of trade ids")
        return list(data)

    def record_slip(self, trade_id: str, latch_at: int, at: dt.datetime) -> bool:
        """Count one slipped stop (once a trade). At `latch_at` the latch trips and the count starts again, so the
        owner's removal of the latch file is a clean start. True when this call tripped it."""
        slips = self.stop_slips()
        if trade_id in slips:
            return False
        slips.append(trade_id)
        if len(slips) >= latch_at:
            self.trip("stop_slippage", at.date().isoformat(), "STOP_SLIPPAGE", at)
            durable_write(self._slips_path(), "[]")
            return True
        durable_write(self._slips_path(), json.dumps(slips))
        return False

    # ---- the week's record of closed days --------------------------------------------------------------------
    def _days_path(self) -> Path:
        return self.root / "days.json"

    def closed_days(self) -> dict[str, str]:
        p = self._days_path()
        if not p.exists():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))  # unreadable raises: the caller refuses to arm
        return {str(k): str(v) for k, v in data.items()}

    def record_day(self, day: dt.date, pnl: Decimal) -> None:
        days = self.closed_days()
        days[day.isoformat()] = str(pnl)
        keep = {k: v for k, v in days.items() if (day - dt.date.fromisoformat(k)).days < 14}
        durable_write(self._days_path(), json.dumps(keep, sort_keys=True))

    def week_pnl(self, day: dt.date, today_pnl: Decimal) -> Decimal:
        wk = week_key(day)
        past = sum(
            (
                Decimal(v)
                for k, v in self.closed_days().items()
                if week_key(dt.date.fromisoformat(k)) == wk and k != day.isoformat()
            ),
            Decimal(0),
        )
        return past + today_pnl

    # ---- evaluation --------------------------------------------------------------------------------------------
    def check(
        self,
        day: dt.date,
        now: dt.datetime,
        *,
        equity: Decimal,
        last_equity: Decimal,
        per_day: Decimal,
        per_week: Decimal,
        per_trade: Decimal,
        engine_realised: Mapping[str, Decimal],
        correlated_usd: Decimal,
    ) -> list[str]:
        """Trip whatever the numbers reach and return the latches in force (account-wide ones only)."""
        today = equity - last_equity
        if today <= -per_day:
            self.trip("day", day.isoformat(), "DAY_LOSS", now)
        if self.week_pnl(day, today) <= -per_week:
            self.trip("week", week_key(day), "WEEK_LOSS", now)
        losers = [e for e, pnl in engine_realised.items() if pnl < -correlated_usd]
        if len(losers) >= 2:
            self.trip("correlated", day.isoformat(), "CORRELATED_LOSS", now)
        for e, pnl in engine_realised.items():
            if pnl <= -2 * per_trade:
                self.trip(f"engine:{e}", day.isoformat(), "ENGINE_LOSS", now)
        return self.active(day)
