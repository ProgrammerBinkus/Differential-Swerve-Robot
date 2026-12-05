"""Course keeping: every wheel slows to match the worst-aimed one, so the robot keeps its direction."""

import math

import pytest

from common.config import default_config
from robot.hardware import open_hardware
from robot.swerve.drivetrain import Drivetrain
from tools.sim_steering import evaluate


def rig(angles_deg=None, **tuning):
    config = default_config()
    config["tuning"].update(tuning)
    hardware = open_hardware(config, simulate=True)
    for name, state in hardware._plant._states.items():
        state.angle_rad = math.radians((angles_deg or {}).get(name, 0.0))
    hardware._plant._write_encoders()
    drivetrain = Drivetrain.from_config(hardware, config)
    drivetrain.read_sensors()
    drivetrain.hold_current_angles()
    return hardware, drivetrain


def test_on_by_default_but_gently():
    _, drivetrain = rig({"BL": 30.0})
    drivetrain.drive(0.5, 0.0, 0.0)
    assert drivetrain.course_factor() == pytest.approx(math.cos(math.radians(30.0)) ** 0.5, abs=0.01)   # ~0.93


def test_zero_turns_it_off():
    _, drivetrain = rig({"BL": 30.0}, course_keeping=0.0)
    drivetrain.drive(0.5, 0.0, 0.0)
    assert drivetrain.course_factor() == 1.0


@pytest.mark.parametrize("power", [1.0, 2.0])
def test_all_wheels_slow_to_the_worst_aimed_one(power):
    _, drivetrain = rig({"BL": 30.0}, course_keeping=power)   # one wheel lagging 30 degrees
    drivetrain.drive(0.5, 0.0, 0.0)
    assert drivetrain.course_factor() == pytest.approx(math.cos(math.radians(30.0)) ** power, abs=0.01)
    drives = {m.name: m.drive for m in drivetrain.modules}
    on_target = drives["FL"]
    assert on_target == pytest.approx(0.5 * math.cos(math.radians(30.0)) ** power, abs=0.02)
    assert drives["FR"] == pytest.approx(on_target, abs=1e-6)


def test_lined_up_wheels_lose_no_speed():
    _, drivetrain = rig(course_keeping=2.0)
    drivetrain.drive(0.5, 0.0, 0.0)
    assert drivetrain.course_factor() == pytest.approx(1.0)


def test_scorer_reports_off_course_and_speed():
    config = default_config()
    summary = evaluate(config, realistic=False, seeds=1)
    assert 0.0 <= summary["off_course_m"] < 0.1
    assert 0.8 < summary["speed_share"] < 1.1
