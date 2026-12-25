"""The word rule and its ONE exception. The check (`scripts/check_no_paper_host.py`) forbids the environment's word
in shipped source past a file's first line. Automatic arming is refused unless it is for that one environment, and
the line that says so is the single line the check lets through: that exact text, in that one file, once."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TAKE = ROOT / "src" / "quantdesk_execution" / "auto_arm" / "take.py"


def check() -> Any:
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_no_paper_host

    return check_no_paper_host


def tree(tmp: Path, body: str, rel: str = "quantdesk_execution/auto_arm/take.py") -> Path:
    f = tmp / "src" / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text('"""First line."""\n' + body, encoding="utf-8")
    return f


def test_word_the_shipped_tree_passes_and_holds_the_line_exactly_once() -> None:
    c = check()
    assert c.offenders([ROOT / "src", ROOT / "docs", ROOT / "README.md"]) == []
    named = [line for line in TAKE.read_text(encoding="utf-8").splitlines()[1:] if c.WORD.search(line)]
    assert named == [c.ALLOWED_LINE]
    assert TAKE.relative_to(ROOT).parts[-len(c.ALLOWED_FILE) :] == c.ALLOWED_FILE


def test_word_the_one_line_alone_passes(tmp_path: Path) -> None:
    c = check()
    tree(tmp_path, f"X = 1\n{c.ALLOWED_LINE}\nY = 2\n")
    assert c.offenders([tmp_path / "src"]) == []


def test_word_a_second_line_in_the_same_file_still_fails(tmp_path: Path) -> None:
    c = check()
    f = tree(tmp_path, f'{c.ALLOWED_LINE}\nOTHER = "paper"\n')
    assert c.offenders([tmp_path / "src"]) == [f"the word paper in shipped source past its first line: {f}:3"]


def test_word_the_same_line_twice_fails(tmp_path: Path) -> None:
    c = check()
    f = tree(tmp_path, f"{c.ALLOWED_LINE}\n{c.ALLOWED_LINE}\n")
    assert c.offenders([tmp_path / "src"]) == [f"the word paper in shipped source past its first line: {f}:2"]


@pytest.mark.parametrize(
    "rel",
    ["quantdesk_execution/auto_arm/chain.py", "quantdesk_execution/take.py", "quantdesk_execution/gateway.py",
     "other/auto_arm/take.py", "quantdesk_execution/auto_arm/sub/take.py"],
)  # fmt: skip
def test_word_the_same_text_in_any_other_file_fails(tmp_path: Path, rel: str) -> None:
    c = check()
    f = tree(tmp_path, f"{c.ALLOWED_LINE}\n", rel)
    assert c.offenders([tmp_path / "src"]) == [f"the word paper in shipped source past its first line: {f}:2"]


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.replace('{"paper": True}', '{"paper": True, "live": True}'),
        lambda s: s.replace("True}", "False}"),
        lambda s: "    " + s,
        lambda s: s + "  # and more",
        lambda s: s.replace("ALLOWED_ENV", "PAPER_ENV"),
        lambda s: s.upper(),
    ],
)
def test_word_the_line_changed_in_any_way_fails(tmp_path: Path, change: Any) -> None:
    c = check()
    f = tree(tmp_path, change(c.ALLOWED_LINE) + "\n")
    assert c.offenders([tmp_path / "src"]) == [f"the word paper in shipped source past its first line: {f}:2"]


def test_word_a_host_on_the_allowed_line_is_still_a_host(tmp_path: Path) -> None:
    c = check()
    f = tree(tmp_path, f"{c.ALLOWED_LINE}\n# https://paper-api." + "alpaca.markets\n")
    assert c.offenders([tmp_path / "src"]) == [f"paper host in shipped code or docs: {f}"]


def test_word_the_main_entry_still_fails_on_a_second_line(tmp_path: Path) -> None:
    c = check()
    tree(tmp_path, f'{c.ALLOWED_LINE}\nB = "Paper"\n')
    assert c.main([str(tmp_path / "src")]) == 1
    tree(tmp_path, f"{c.ALLOWED_LINE}\n")
    assert c.main([str(tmp_path / "src")]) == 0
