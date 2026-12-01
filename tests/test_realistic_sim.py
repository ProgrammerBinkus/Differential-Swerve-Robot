"""The realistic simulator: motors that behave like the real robot's AT8236 boards."""

import json
import math

import pytest

import robot.hardware.motor as motor_module
from common.config import default_config, validate_config
from robot.hardware import open_hardware
from robot.hardware.motor import HBridgeChannel, SimMotorOutput
from robot.hardware.sim_profile import REAL_MOTORS, DirectionProfile, MotorProfile, motor_speed, robot_like_config
from robot.swerve.drivetrain import Drivetrain

DT = 0.005


@pytest.fixture
def clock(monkeypatch):
    """A fake clock for the H-bridge soft start, which reads time.monotonic()."""
    now = [100.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: now[0])
    return now


PROFILE = MotorProfile(DirectionProfile(0.6, 0.7, 0.75, 0.5), DirectionProfile(0.2, 0.35, 0.4, 1.0))


def test_no_movement_below_the_start_duty():
    assert motor_speed(PROFILE, 0.55) == 0.0
    assert motor_speed(PROFILE, -0.15) == 0.0


def test_forward_is_weaker_than_reverse_and_signs_follow_the_duty():
    assert 0.0 < motor_speed(PROFILE, 0.7) < -motor_speed(PROFILE, -0.4)
    assert motor_speed(PROFILE, -0.3) < 0.0


def test_more_duty_past_the_trip_point_is_slower():
    """The AT8236's current limit: above the trip the motor only hums."""
    at_trip = motor_speed(PROFILE, -0.4)
    assert abs(motor_speed(PROFILE, -0.5)) < 0.2 * abs(at_trip)


def test_every_real_motor_has_a_working_band():
    for profile in REAL_MOTORS.values():
        for side in (profile.forward, profile.reverse):
            assert 0.0 < side.start < side.full < side.trip <= 1.0


def test_full_speed_holds_from_the_band_top_to_the_trip():
    assert motor_speed(PROFILE, -0.35) == motor_speed(PROFILE, -0.39) == -1.0


def test_sim_motors_follow_the_robots_own_bands():
    """The truth comes from the robot's calibrated bands: a motor's start and full duty are its band's."""
    m1 = REAL_MOTORS["M1"]
    assert (m1.reverse.start, m1.reverse.full) == (0.21, 0.223)
    assert m1.forward.strength == m1.reverse.strength          # the bands already allow for weak forward
    assert REAL_MOTORS["M8"].forward.strength < REAL_MOTORS["M8"].reverse.strength


def test_driving_straight_keeps_the_wheels_straight(monkeypatch):
    """With the starting values, every wheel stays near 0 and the heading barely moves (the screenshot bug)."""
    import math as m
    import robot.hardware.motor as mm
    from common.config import STARTING_TUNING
    from robot.swerve.heading_hold import HeadingHold
    now = [100.0]
    monkeypatch.setattr(mm.time, "monotonic", lambda: now[0])
    config = robot_like_config()
    config["tuning"].update(STARTING_TUNING)
    hardware = open_hardware(config, simulate=True, realistic=True)
    for state in hardware._plant._states.values():
        state.angle_rad = 0.0
    hardware._plant.BUS_LOCK_PER_S = hardware._plant.GLITCH_PER_S = 0.0   # no noise: test the physics
    hardware.apply_tuning(config)
    drivetrain = Drivetrain.from_config(hardware, config)
    hold = HeadingHold(config["tuning"]["heading_hold_kp"])
    for _ in range(400):
        now[0] += DT
        hardware.step(DT)
        hardware.imu.update(DT)
    drivetrain.read_sensors()
    drivetrain.hold_current_angles()
    for _ in range(int(3.0 / DT)):
        now[0] += DT
        hardware.step(DT)
        hardware.imu.update(DT)
        drivetrain.read_sensors()
        drivetrain.drive(0.5, 0.0, hold.update(0.5, 0.0, 0.0, hardware.imu.heading_deg, DT))
    for module in drivetrain.modules:
        assert abs(m.degrees(m.remainder(module.angle_rad, m.pi))) < 8.0
    assert abs(m.degrees(hardware._plant.chassis_heading_rad)) < 5.0


def test_robot_like_config_is_valid_and_matches_the_robot():
    config = robot_like_config()
    assert validate_config(config) == []
    assert config["modules"]["BR"]["motor_a"] == "M7"
    assert config["motor_bands"]["M1"]["reverse"] == [0.21, 0.223]


def test_realistic_hardware_runs_the_real_hbridge_logic():
    config = default_config()
    assert all(isinstance(o, SimMotorOutput) for o in open_hardware(config, simulate=True).outputs.values())
    hardware = open_hardware(config, simulate=True, realistic=True)
    assert all(isinstance(o, HBridgeChannel) for o in hardware.outputs.values())


def _steer_to_90(realistic: bool, clock) -> dict[str, float]:
    config = robot_like_config() if realistic else default_config()
    hardware = open_hardware(config, simulate=True, realistic=realistic)
    hardware.apply_tuning(config)
    drivetrain = Drivetrain.from_config(hardware, config)
    for _ in range(int(2.0 / DT)):
        clock[0] += DT
        drivetrain.read_sensors()
        drivetrain.drive(0.0, 0.5, 0.0)
        hardware.step(DT)
    errors = {}
    for module in drivetrain.modules:
        errors[module.name] = abs(math.degrees(math.remainder(module.angle_rad - math.pi / 2, math.pi)))
    return errors


def test_ideal_sim_steers_every_wheel_onto_target(clock):
    assert max(_steer_to_90(False, clock).values()) < 2.0


def test_realistic_sim_misses_like_the_robot_does(clock):
    """With the robot's tuning, the real motors leave wheels well off target (seen on the robot)."""
    assert max(_steer_to_90(True, clock).values()) > 5.0


def test_noisy_motors_drop_encoder_readings(clock):
    config = robot_like_config()
    hardware = open_hardware(config, simulate=True, realistic=True)
    hardware.apply_tuning(config)
    m6 = hardware.output_for_motor(config, "M6")
    failures = 0
    for _ in range(int(10.0 / DT)):
        clock[0] += DT
        m6.set(-0.5)
        hardware.step(DT)
        failures += sum(1 for e in hardware.encoders.values() if e.fail)
    assert failures > 0
    m6.stop()
    for _ in range(int(1.0 / DT)):
        hardware.step(DT)
    assert not any(e.fail for e in hardware.encoders.values())


def test_main_seeds_the_realistic_config_once(tmp_path, monkeypatch):
    import robot.__main__ as entry
    import robot.robot

    started = []

    class FakeRobot:
        def __init__(self, path, simulate, realistic=False, **ports):
            started.append((simulate, realistic))

        def run(self):
            pass

        def request_stop(self):
            pass

    monkeypatch.setattr(robot.robot, "Robot", FakeRobot)
    monkeypatch.setattr(entry.signal, "signal", lambda *args: None)
    path = tmp_path / "real.json"
    assert entry.main(["--sim", "--realistic", "--config", str(path)]) == 0
    assert started == [(True, True)]
    assert json.loads(path.read_text())["motor_bands"]["M8"]["reverse"] == [0.34, 0.42]
    path.write_text(json.dumps({"tuning": {"steer_kp": 2.0}}))
    entry.main(["--sim", "--realistic", "--config", str(path)])
    assert json.loads(path.read_text()) == {"tuning": {"steer_kp": 2.0}}   # never overwritten


def test_integral_zone_reaches_the_pid():
    config = default_config()
    config["tuning"].update({"steer_ki": 5.0, "steer_izone_deg": 10.0})
    drivetrain = Drivetrain.from_config(open_hardware(config, simulate=True), config)
    pid = drivetrain.modules[0]._pid
    assert pid.getI() == 5.0
    assert pid.getIZone() == pytest.approx(math.radians(10.0))
    config["tuning"]["steer_izone_deg"] = 0.0
    drivetrain.apply_tuning(config["tuning"])
    assert math.isinf(pid.getIZone())   # 0 means no zone: kI always builds up


def test_sim_steering_scores_a_tuning_change(monkeypatch):
    """The scoring tool runs, and the tuning found with it beats the robot's old tuning."""
    import tools.sim_steering as tool
    monkeypatch.setattr(tool, "COURSE", tool.COURSE[:3])
    old = tool.evaluate(robot_like_config(), realistic=True, seeds=1)
    config = robot_like_config()
    config["tuning"].update({"steer_kp": 4.0, "steer_ki": 5.0, "steer_kd": 0.25, "steer_limit": 0.5,
                             "steer_izone_deg": 10.0})
    new = tool.evaluate(config, realistic=True, seeds=1)
    assert new["error_deg"] < old["error_deg"]


def test_burst_mode_helps_on_the_realistic_sim(monkeypatch):
    import tools.sim_steering as tool
    monkeypatch.setattr(tool, "COURSE", tool.COURSE[:3])
    config = robot_like_config()
    config["tuning"].update({"steer_kp": 4.0, "steer_ki": 5.0, "steer_kd": 0.25, "steer_limit": 0.5,
                             "steer_izone_deg": 10.0})
    without = tool.evaluate(config, realistic=True, seeds=2)
    config["tuning"].update({"burst_below": 0.15, "burst_period_ms": 40.0})
    with_bursts = tool.evaluate(config, realistic=True, seeds=2)
    assert with_bursts["settle_s"] < without["settle_s"]


def test_low_pwm_frequencies_are_allowed():
    config = default_config()
    config["pwm_frequency_hz"] = 100
    assert validate_config(config) == []
    config["pwm_frequency_hz"] = 5
    assert validate_config(config)
