"""Fail when the core pin is inconsistent: core.pin, pyproject's git dependency and the installed core must name the
same commit's contracts. The installed core's bundle digest must equal the vendored lock's.

    python scripts/check_core_pin.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def problems() -> list[str]:
    out = []
    pin = (ROOT / "core.pin").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", pin):
        out.append("core.pin is not a full commit sha")
    py = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if f"quantdesk-core@{pin}" not in py:
        out.append("pyproject.toml does not pin quantdesk-core at core.pin")
    lock = json.loads((ROOT / "contracts" / "contracts.lock.json").read_text(encoding="utf-8"))
    try:
        from quantdesk_core import contracts

        if contracts.assert_lock() != lock["bundle_sha256"]:
            out.append("the installed quantdesk-core's contracts differ from the vendored bundle")
    except Exception as e:  # noqa: BLE001
        out.append(f"quantdesk-core not importable or its lock is broken ({e.__class__.__name__})")
    return out


if __name__ == "__main__":
    p = problems()
    for x in p:
        print(f"core pin: {x}", file=sys.stderr)
    if not p:
        print("core pin consistent")
    raise SystemExit(1 if p else 0)
