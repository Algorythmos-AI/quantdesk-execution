"""Fail when a broker paper host appears in shipped code or docs (audit M1), or the word "paper" appears in shipped
source anywhere but a file's first line (D-032: the environment is the owner's account policy's, never a word in the
code; the first line is a ported file's provenance). The hosts live in quantdesk-core.

python scripts/check_no_paper_host.py PATH [PATH ...]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PAPER = re.compile(r"paper-api\." + r"alpaca|paper\." + r"alpaca", re.IGNORECASE)
WORD = re.compile(r"paper", re.IGNORECASE)


def _source(f: Path) -> bool:
    """Shipped source: a file under a `src` folder. docs/ and README.md keep only the host ban."""
    return "src" in f.parts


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
                out.append(f"paper host in shipped code or docs: {f}")
            elif _source(f):
                lines = [n for n, line in enumerate(text.splitlines(), 1) if n > 1 and WORD.search(line)]
                if lines:
                    out.append(f"the word paper in shipped source past its first line: {f}:{lines[0]}")
    return out


def main(argv: list[str]) -> int:
    bad = offenders([Path(a) for a in argv])
    for b in bad:
        print(b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
