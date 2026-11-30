"""slow_steer's summary of a speed scan."""

from tools.slow_steer import summarize


def test_slowest_speed_and_steadiness():
    rates = {0.03: 0.0, 0.05: 2.0, 0.08: -40.0, 0.12: -90.0, 0.18: -160.0}
    assert summarize(rates) == {"first_command": 0.08, "slowest_dps": 40, "steady": True}


def test_a_motor_that_slows_down_at_more_power_is_uneven():
    rates = {0.05: 300.0, 0.12: 900.0, 0.25: 200.0}
    assert summarize(rates)["steady"] is False


def test_never_moving_or_no_readings():
    assert summarize({0.05: None, 0.1: 1.0}) == {"first_command": None, "slowest_dps": None, "steady": False}
