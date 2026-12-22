"""The recorded histories against the real tool: they hold private records, so they are played only where they lie."""

from concurrent.futures import ThreadPoolExecutor

import pytest
import replay_run
import ship_driver
from test_replay import BLOCKED, RECORDED_HISTORIES


@pytest.mark.skipif(bool(RECORDED_HISTORIES), reason="the recorded histories show more")
def test_an_invented_history_comes_out_as_the_rules_say(tmp_path):
    assert replay_run.play(BLOCKED, ship_driver.ShipDriver(tmp_path)) is None


@pytest.mark.skipif(not RECORDED_HISTORIES, reason="no recorded histories on this machine")
def test_the_real_tool_agrees_with_the_recorded_histories():
    with ThreadPoolExecutor() as pool:  # they spend their time in processes of their own
        assert [difference for difference in pool.map(ship_driver.play, RECORDED_HISTORIES) if difference] == []
