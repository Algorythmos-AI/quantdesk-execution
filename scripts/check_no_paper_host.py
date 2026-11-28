"""Fail when a broker paper host appears in shipped code or docs (audit M1). The live hosts live in quantdesk-core.

python scripts/check_no_paper_host.py PATH [PATH ...]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PAPER = re.compile(r"paper-api\." + r"alpaca|paper\." + r"alpaca", re.IGNORECASE)


def offenders(paths: list[Path]) -> list[str]:
    out = []
    for root in paths:
        files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file())
        for f in files:
            if f.suffix in {".pyc"}:
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if PAPER.search(text):
                out.append(str(f))
    return out


def main(argv: list[str]) -> int:
    bad = offenders([Path(a) for a in argv])
    for b in bad:
        print(f"paper host in shipped code or docs: {b}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
