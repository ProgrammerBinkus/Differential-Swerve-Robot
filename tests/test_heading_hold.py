"""The heading hold: cancels unwanted turning while driving straight."""

import pytest

from robot.swerve.heading_hold import HeadingHold

DT = 0.005


def test_off_by_default_and_without_a_gyro():
    assert HeadingHold().update(0.5, 0.0, 0.0, 10.0, DT) == 0.0
    assert HeadingHold(0.02).update(0.5, 0.0, 0.0, None, DT) == 0.0


def test_holds_the_heading_it_started_driving_with():
    hold = HeadingHold(0.02)
    assert hold.update(0.5, 0.0, 0.0, 30.0, DT) == 0.0      # picks up 30 deg
    assert hold.update(0.5, 0.0, 0.0, 25.0, DT) == pytest.approx(0.1)   # 5 deg clockwise: turn back left
    assert hold.update(0.5, 0.0, 0.0, 179.0, DT) < 0.0       # the short way round, across +/-180
    assert hold.update(0.5, 0.0, 0.0, -90.0, DT) == 0.5      # 120 deg off: capped at half the full turn rate


def test_lets_go_while_the_driver_turns_or_stands_still():
    hold = HeadingHold(0.02)
    hold.update(0.5, 0.0, 0.0, 0.0, DT)
    assert hold.update(0.5, 0.0, 0.3, 20.0, DT) == 0.3       # driver turning: their command only
    assert hold.target_deg is None
    assert hold.update(0.0, 0.0, 0.0, 40.0, DT) == 0.0       # standing still: nothing
    assert hold.target_deg is None


def test_after_a_turn_waits_for_the_robot_to_stop_rotating():
    hold = HeadingHold(0.02)
    hold.update(0.5, 0.0, 0.5, 0.0, DT)                       # the driver is turning
    assert hold.update(0.5, 0.0, 0.0, 1.0, DT) == 0.0         # let go, still swinging at 200 deg/s
    assert hold.target_deg is None
    hold.update(0.5, 0.0, 0.0, 1.01, DT)                      # settled
    assert hold.target_deg == 1.01
