"""The crash sweep in parts: the process ends at every write and every call to the broker, one step further each time.

    PYTHONPATH=src:tests python tests/probe_crash_sweep.py <story>|all strict|lax|both [others: a part of the case's id]

It runs the sweep of `tests/unit/test_own_stop_after_restart.py` as the commit under test has it, with the cases that
test names itself, so nothing is copied here. One JSON line per case: the steps at which the process ended, and what
went wrong ([step, what]). Exit code 1 when a case is bad, fails, or none was asked for. SWEEP_PROCS: 4 by default.
"""

from __future__ import annotations

import itertools
import json
import os
import sys
import tempfile
import time
import traceback
from multiprocessing import Pool
from pathlib import Path
from typing import Any

import pytest

from unit import test_own_stop_after_restart as t

SWEEP = t.test_fx_a_process_that_ends_at_any_step_sells_no_lot_twice_and_leaves_none_behind


def cases() -> list[tuple[str, dict[str, Any]]]:
    """(id, arguments) of every case, from the test's own parametrize marks."""
    parts = []
    for m in SWEEP.pytestmark:  # type: ignore[attr-defined]
        if m.name != "parametrize":
            continue
        names = m.args[0] if isinstance(m.args[0], tuple) else (m.args[0],)
        ids = m.kwargs.get("ids") or [str(v) for v in m.args[1]]
        rows = [v if len(names) > 1 else (v,) for v in m.args[1]]
        parts.append([(i, dict(zip(names, r, strict=True))) for i, r in zip(ids, rows, strict=True)])
    out = []
    for combo in itertools.product(*parts):
        args: dict[str, Any] = {}
        for _, a in combo:
            args |= a
        out.append((" ".join(i for i, _ in combo), args))
    return out


def run(case: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    name, args = case
    steps, start, init = [0], time.monotonic(), t.World.__init__

    def counted(self: Any, *a: Any, **k: Any) -> None:
        steps[0] += 1
        init(self, *a, **k)

    out: dict[str, Any] = {"sweep": name, "steps": 0, "bad": [], "error": None}
    t.World.__init__ = counted  # type: ignore[method-assign]
    try:
        with tempfile.TemporaryDirectory() as d, pytest.MonkeyPatch.context() as mp:
            SWEEP(Path(d), mp, **args)
    except AssertionError as e:
        tb = e.__traceback__
        while tb is not None and tb.tb_next is not None and "bad" not in tb.tb_frame.f_locals:
            tb = tb.tb_next
        out["bad"] = (tb.tb_frame.f_locals.get("bad") if tb is not None else None) or [["?", traceback.format_exc()[-600:]]]
    except Exception:  # noqa: BLE001 — a case that cannot run is a bad case, never a missing one
        out["error"] = traceback.format_exc()[-900:]
    finally:
        t.World.__init__ = init  # type: ignore[method-assign]
    out["steps"], out["seconds"] = steps[0], round(time.monotonic() - start)
    return out


def main(argv: list[str]) -> int:
    story, how = argv[1], argv[2]
    todo = [
        (n, a)
        for n, a in cases()
        if story in ("all", a["story"]) and how in ("both", "lax" if a["lax"] else "strict") and all(w in n for w in argv[3:])
    ]
    bad = steps = 0
    with Pool(int(os.environ.get("SWEEP_PROCS", "4"))) as pool:
        for r in pool.imap_unordered(run, todo, chunksize=1):
            print(json.dumps(r), flush=True)
            bad += bool(r["bad"] or r["error"])
            steps += r["steps"]
    print(f"SWEEP {story} {how}: {len(todo)} of {len(cases())} cases, {steps} steps, {bad} bad", flush=True)
    return int(bad > 0 or not todo)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
