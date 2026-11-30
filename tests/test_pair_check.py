"""pair_check's reasoning: from four steering creeps to motor order and invert flags."""

import itertools

import pytest

from tools.pair_check import recommend


def simulate(p1, p2, c):
    """Creeps for motors with wiring polarities p1, p2; steering turns at c * (motor 1 - motor 2)."""
    return {(r1, r2): c * (p1 * r1 - p2 * r2) * 100.0 for r1, r2 in itertools.product((1, -1), repeat=2)}


def raw(option, d, s, m1="M6"):
    """Raw directions (motor 1, motor 2) a module with ``option`` sends for drive d, steer s."""
    fa = -1 if option["invert_a"] else 1
    fb = -1 if option["invert_b"] else 1
    a, b = fa * (d + s), fb * (d - s)
    return (a, b) if option["motor_a"] == m1 else (b, a)


@pytest.mark.parametrize("p1,p2,c", list(itertools.product((1, -1), (1, -1), (1, -1))))
def test_recommended_settings_steer_positive_and_roll_without_steering(p1, p2, c):
    creeps = simulate(p1, p2, c)
    for option in recommend(creeps, "M6", "M7"):
        r1, r2 = raw(option, 0.0, 1.0)
        assert c * (p1 * r1 - p2 * r2) > 0             # +steer turns the steering the positive way
        r1, r2 = raw(option, 1.0, 0.0)
        assert c * (p1 * r1 - p2 * r2) == 0            # +drive rolls without steering


def test_no_answer_without_readings():
    creeps = simulate(1, 1, 1)
    creeps[(1, 1)] = None
    with pytest.raises(ValueError):
        recommend(creeps, "M6", "M7")
