"""Fail when a broker paper host appears in shipped code or docs (audit M1), or the word "paper" appears in shipped
source anywhere but a file's first line (D-032: the environment is the owner's account policy's, never a word in the
code; the first line is a ported file's provenance). The hosts live in quantdesk-core.

ONE exception to the word rule, and only one: ALLOWED_LINE, in the file whose path ends ALLOWED_FILE. Automatic
arming is refused unless it is for that one environment, and this is the line that says so. It passes only as that
exact text (no indent, no change, no addition), in that one file, exactly once. Any other line with the word, in that
file or elsewhere, the same text in another file, and the same line a second time all fail as before.

python scripts/check_no_paper_host.py PATH [PATH ...]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PAPER = re.compile(r"paper-api\." + r"alpaca|paper\." + r"alpaca", re.IGNORECASE)
WORD = re.compile(r"paper", re.IGNORECASE)
ALLOWED_FILE = ("src", "quantdesk_execution", "auto_arm", "take.py")
ALLOWED_LINE = (
    'ALLOWED_ENV: Final = {"paper": True}'
    "  # the one line of shipped source that names it: scripts/check_no_paper_host.py"
)


def _source(f: Path) -> bool:
    """Shipped source: a file under a `src` folder. docs/ and README.md keep only the host ban."""
    return "src" in f.parts


def _but_the_one(f: Path, text: str, lines: list[int]) -> list[int]:
    """`lines` without the one allowed line, when `f` is the one file and holds that exact line exactly once."""
    if f.parts[-len(ALLOWED_FILE) :] != ALLOWED_FILE:
        return lines
    rows = text.splitlines()
    exact = [n for n in lines if rows[n - 1] == ALLOWED_LINE]
    return [n for n in lines if n not in exact] if len(exact) == 1 else lines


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
                lines = _but_the_one(f, text, lines)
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
