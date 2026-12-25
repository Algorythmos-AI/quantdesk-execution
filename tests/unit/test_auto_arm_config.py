"""Where the order service finds root's decisions folder: `QD_AUTO_ARM_DECISIONS`, and nowhere when it is not set
(then no automatic arming is ever confirmed)."""

from __future__ import annotations

from pathlib import Path

from quantdesk_execution.config import Settings, paths_from


def test_config_the_decisions_folder_comes_from_the_environment() -> None:
    p = paths_from({"QD_DATA": "/data", "QD_CONTROL": "/control", "QD_AUTO_ARM_DECISIONS": "/decisions"})
    assert p.auto_arm_decisions == Path("/decisions")
    s = Settings.from_environ({"QD_ACCOUNT_REF": "desk-main", "QD_AUTO_ARM_DECISIONS": "/mnt/d"})
    assert s.paths.auto_arm_decisions == Path("/mnt/d")


def test_config_no_decisions_folder_is_none_never_a_default() -> None:
    assert paths_from({}).auto_arm_decisions is None
    assert paths_from({"QD_AUTO_ARM_DECISIONS": ""}).auto_arm_decisions is None
    assert paths_from({"QD_AUTO_ARM_DECISIONS": "   "}).auto_arm_decisions is None
