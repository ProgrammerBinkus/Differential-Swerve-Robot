"""The stall guard: a wheel pushed to steer that doesn't turn gets its motors cut for a while."""

import math

from common.config import default_config
from robot.hardware import open_hardware
from robot.swerve.drivetrain import Drivetrain


def rig():
    config = default_config()
    hardware = open_hardware(config, simulate=True)
    drivetrain = Drivetrain.from_config(hardware, config)
    drivetrain.read_sensors()
    module = drivetrain.modules[0]
    module._target_rad = module.angle_rad + math.radians(45.0)   # far from where it is
    return module


def set_angle(module, angle_rad):
    t = module._tracker
    t._total = round(angle_rad * t._counts * t._ratio / (2 * math.pi))


def loops(module, seconds):
    return round(seconds / module._period_s)


def test_a_wheel_that_does_not_turn_is_cut_after_the_stall_time_then_tries_again():
    module = rig()
    for _ in range(loops(module, module.STALL_S) + 2):     # the angle never changes: a stalled wheel
        module.output(0.0, 0.5)
    assert module.stalls == 1
    assert module.steer == 0.0 and module._motor_a.output == 0.0 and module._motor_b.output == 0.0
    for _ in range(loops(module, module.STALL_REST_S) - 3):
        module.output(0.0, 0.5)
        assert module._motor_a.output == 0.0               # still resting
    for _ in range(5):
        module.output(0.0, 0.5)
    assert module._motor_a.output != 0.0                   # pushing again after the rest
    assert module.telemetry()["stalls"] == 1


def test_a_turning_wheel_is_never_cut():
    module = rig()
    for i in range(loops(module, 3 * module.STALL_S)):
        set_angle(module, module._target_rad - math.radians(40.0) + math.radians(6.0) * (i // 100))
        module.output(0.0, 0.5)
    assert module.stalls == 0


def stall_once(module, wiggle=False):
    """Push until the guard cuts once, then sit out the rest. ``wiggle`` flexes the reading a count."""
    start = module.stalls
    for i in range(loops(module, 2 * module.STALL_S)):
        if wiggle:
            module.raw = module.raw + (1 if i % 2 else -1)
        module.output(0.0, 0.5)
        if module.stalls > start:
            break
    for _ in range(loops(module, module.STALL_REST_S) + 1):
        module.output(0.0, 0.5)


def test_a_reading_that_never_changes_while_pushed_is_flagged_stuck_and_motors_stay_off():
    module = rig()
    for _ in range(module.STUCK_AFTER):
        stall_once(module)
    assert module.sensor_stuck and module.telemetry()["sensor_stuck"]
    for _ in range(loops(module, 3 * module.STALL_S)):
        module.output(0.0, 0.5)
        assert module._motor_a.output == 0.0 and module._motor_b.output == 0.0
    module._encoder.raw = (module.raw + 40) % 16384          # someone turns the wheel by hand
    module.read_sensor()
    assert not module.sensor_stuck
    module.output(0.0, 0.5)
    assert module._motor_a.output != 0.0


def test_a_jammed_wheel_whose_reading_flexes_is_never_called_stuck():
    module = rig()
    for _ in range(module.STUCK_AFTER + 2):
        stall_once(module, wiggle=True)
    assert module.stalls >= module.STUCK_AFTER and not module.sensor_stuck


def test_holding_on_target_or_a_light_push_never_counts():
    module = rig()
    module._target_rad = module.angle_rad + math.radians(3.0)       # on target: holding push
    for _ in range(loops(module, 3 * module.STALL_S)):
        module.output(0.0, 0.5)
    module._target_rad = module.angle_rad + math.radians(45.0)      # far off, but a light push
    for _ in range(loops(module, 3 * module.STALL_S)):
        module.output(0.0, 0.1)
    assert module.stalls == 0
