"""The Tuning tab's Load starting values button."""

from common.config import STARTING_TUNING, TUNING_BY_KEY, default_config
from robot.hardware.sim_profile import robot_like_config
from station.views.tuning_tab import TuningTab


def test_starting_values_are_the_defaults_and_in_range():
    for key, value in STARTING_TUNING.items():
        field = TUNING_BY_KEY[key]
        assert field.default == value
        assert field.minimum <= value <= field.maximum


def test_the_realistic_sim_still_starts_with_the_robots_old_tuning():
    tuning = robot_like_config()["tuning"]
    assert tuning["steer_kp"] == 1.1 and tuning["burst_below"] == 0.0 and tuning["heading_hold_kp"] == 0.0


def test_button_sends_the_starting_values_and_keeps_the_rest(tk_root):
    sent = []
    tab = TuningTab(tk_root, apply=lambda update: sent.append(update) or True)
    config = default_config()
    config["tuning"].update({"steer_kp": 1.1, "burst_below": 0.0, "max_speed_mps": 2.5})
    tab.load(config)
    tab.load_starting_values()
    assert not sent                                   # not connected: nothing happens
    tab.set_connected(True)
    tab.load_starting_values()
    tab._send()                                       # what the batching timer would do
    tuning = sent[-1]["tuning"]
    for key, value in STARTING_TUNING.items():
        assert tuning[key] == value
    assert tuning["max_speed_mps"] == 2.5             # everything else as it was
    tab.destroy()
