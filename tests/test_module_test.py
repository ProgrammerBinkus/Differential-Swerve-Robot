"""The module test's steering watch: direction, wrap-around and the stall cutoff."""

from robot.hardware.encoder import SimEncoder
from tools.module_test import STEPS, SteeringWatch, steps_for


def test_counts_through_the_wrap_with_counter_clockwise_positive():
    encoder = SimEncoder(100)
    watch = SteeringWatch(encoder)
    encoder.raw = 16384 - 810
    watch.update(0.01)
    assert round(watch.turned, 1) == 10.0


def test_a_still_wheel_is_stuck_only_after_the_ramp():
    encoder = SimEncoder(5000)
    watch = SteeringWatch(encoder)
    for step in range(120):
        watch.update(step / 100)
    assert not watch.stuck(0.9)
    assert watch.stuck(1.19)


def test_a_turning_wheel_is_not_stuck_and_missing_readings_are_noticed():
    encoder = SimEncoder(5000)
    watch = SteeringWatch(encoder)
    for step in range(120):
        encoder.raw = 5000 + step * 20
        watch.update(step / 100)
    assert not watch.stuck(1.19) and not watch.lost
    encoder.fail = True
    for step in range(10):
        watch.update(1.2 + step / 100)
    assert watch.lost


def test_only_one_motor_is_ever_run_alone():
    assert steps_for(None) == STEPS
    assert [step[1:3] for step in steps_for("b")] == [(None, True), (None, False)]
    assert [step[1:3] for step in steps_for("a")] == [(True, None), (False, None)]
