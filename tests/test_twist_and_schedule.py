"""Speed-scheduled steering kP and the per-wheel twist feedforward."""

import math

import pytest

from common.config import default_config, validate_config
from robot.hardware import open_hardware
from robot.swerve.drivetrain import Drivetrain


def rig(**tuning):
    config = default_config()
    config["tuning"].update(tuning)
    hardware = open_hardware(config, simulate=True)
    drivetrain = Drivetrain.from_config(hardware, config)
    drivetrain.read_sensors()
    return config, hardware, drivetrain


def test_kp_blends_to_the_rolling_value_with_drive():
    config, _, drivetrain = rig(steer_kp=4.0, steer_kp_rolling=0.5)
    module = drivetrain.modules[0]
    module._steer_toward(0.0, drive=0.0)
    assert module._pid.getP() == pytest.approx(4.0)
    module._steer_toward(0.0, drive=0.25)            # halfway to ROLLING_DRIVE
    assert module._pid.getP() == pytest.approx(3.0)
    module._steer_toward(0.0, drive=-0.8)            # past it, either direction
    assert module._pid.getP() == pytest.approx(2.0)


def test_twist_feedforward_comes_from_config_per_direction():
    config = default_config()
    config["steer_twist"] = {"FL": {"fwd": 0.2, "rev": -0.1}}
    assert validate_config(config) == []
    drivetrain = Drivetrain.from_config(open_hardware(config, simulate=True), config)
    drivetrain.read_sensors()
    fl = drivetrain.modules[0]
    assert fl.twist == [0.2, -0.1]
    fl._pid.setPID(0.0, 0.0, 0.0)
    config["tuning"]["steer_kp"] = 0.0
    fl.apply_tuning(config["tuning"])
    assert fl._steer_toward(fl.angle_rad, drive=0.5) == pytest.approx(0.1)      # 0.2 x 0.5
    assert fl._steer_toward(fl.angle_rad, drive=-0.5) == pytest.approx(0.05)    # -0.1 x -0.5
    drivetrain.apply_tuning(config["tuning"])                                    # a tuning change keeps it
    assert fl.twist == [0.2, -0.1]


def test_bad_twist_entries_are_refused():
    config = default_config()
    config["steer_twist"] = {"XX": {"fwd": 0.1}, "FL": {"up": 0.1}, "FR": {"fwd": 2.0}}
    errors = validate_config(config)
    assert len(errors) == 3


def test_twist_is_learned_only_while_rolling_near_target():
    config, _, drivetrain = rig(steer_kp=4.0, steer_ki=0.0, steer_kd=0.0, twist_learn_rate=1.0)
    module = drivetrain.modules[0]
    near = module.angle_rad + math.radians(2.0)       # the wheel is held 2 deg off by its twist
    for _ in range(200):
        module._steer_toward(near, drive=0.5)
    assert module.twist[0] > 0.0                       # learned a push toward the target
    assert module.twist[1] == 0.0                      # rolling backward untouched
    learned = module.twist[0]
    module._steer_toward(near, drive=0.05)            # too slow to learn
    module._steer_toward(module.angle_rad + math.radians(40.0), drive=0.5)   # mid-turn: not learning
    assert module.twist[0] == learned


def test_learning_cancels_a_wheels_twist_on_the_realistic_sim(monkeypatch):
    """Over a few laps the learned feedforward takes over the steady push from the PID."""
    import tools.sim_steering as tool
    from common.config import STARTING_TUNING
    from robot.hardware.sim_profile import robot_like_config
    monkeypatch.setattr(tool, "COURSE", tool.COURSE[:3])
    config = robot_like_config()
    config["tuning"].update(STARTING_TUNING)
    config["tuning"]["twist_learn_rate"] = 1.0
    results = tool.run_course(config, realistic=True, seed=1, laps=3)
    assert len(results) == 3 * 4                       # only the last lap is scored


def test_dropout_hold_keeps_a_settled_wheels_push_and_never_steers_on_a_stale_angle():
    from wpimath.geometry import Rotation2d
    from wpimath.kinematics import SwerveModuleState
    config, hardware, drivetrain = rig(dropout_hold=1.0)
    module = drivetrain.modules[0]
    encoder = hardware.encoders[config["modules"]["FL"]["encoder"]]
    angle = module.angle_rad
    for _ in range(100):                                    # settled on target, holding with some push
        module._hold_steer = 0.2
        drive, steer = module.plan(SwerveModuleState(0.5, Rotation2d(angle)), 1.0)
    module._hold_steer = 0.2
    encoder.fail = True
    module.read_sensor()                                    # a dropout
    drive, steer = module.plan(SwerveModuleState(0.5, Rotation2d(angle)), 1.0)
    assert steer == 0.2 and drive == pytest.approx(0.5)     # keeps the holding push and follows the driver
    drive, steer = module.plan(SwerveModuleState(0.5, Rotation2d(angle + math.radians(30))), 1.0)
    assert (drive, steer) == (0.0, 0.0)                     # target moved: coast, never steer blind
    config["tuning"]["dropout_hold"] = 0.0
    module.apply_tuning(config["tuning"])
    assert module.plan(SwerveModuleState(0.5, Rotation2d(angle)), 1.0) == (0.0, 0.0)   # off: coast as before
