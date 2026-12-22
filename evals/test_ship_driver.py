"""The recorded histories against the real tool: they hold private records, so they are played only where they lie."""

import pytest
import replay_run
import ship_driver
from test_replay import BLOCKED, RECORDED_HISTORIES


def test_an_invented_history_comes_out_as_the_rules_say(tmp_path):
    assert replay_run.play(BLOCKED, ship_driver.ShipDriver(tmp_path)) is None


@pytest.mark.skipif(not RECORDED_HISTORIES, reason="no recorded histories on this machine")
@pytest.mark.parametrize("path", RECORDED_HISTORIES, ids=lambda p: p.stem)
def test_the_real_tool_agrees_with_the_recorded_histories(path):
    assert ship_driver.play(path) is None
