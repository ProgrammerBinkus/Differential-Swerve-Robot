"""The wheel tuning tool's maths: creep from noisy readings, the matching duty, the fitted band."""

import math

from tools.tune_wheels import OK_DPS, creep_rate, find_match, fit_band


def test_creep_rate_skips_gaps_from_bus_lockups():
    deg = math.radians
    points = [(0.00, deg(0)), (0.01, deg(1)), (0.02, deg(2)), (0.60, deg(200)),   # 0.58 s gap: ignored
              (0.61, deg(201)), (0.62, deg(202))] + [(0.62 + 0.01 * i, deg(202 + i)) for i in range(1, 30)]
    assert math.isclose(creep_rate(points), 100.0)   # 1 degree per 10 ms
    assert creep_rate([(0.0, 0.0), (0.01, 0.0)]) is None   # too little to judge


def test_find_match_interpolates_the_zero_crossing():
    scan = [(0.10, -40.0), (0.12, -20.0), (0.14, 20.0), (0.16, 60.0)]
    assert find_match(scan) == 0.13


def test_find_match_handles_a_motor_that_is_not_monotonic():
    # Faster at low duty, bogging down near the cut-out: still finds the duty with zero creep.
    scan = [(0.04, -300.0), (0.10, -500.0), (0.20, -80.0), (0.24, 0.5 * OK_DPS), (0.30, 120.0)]
    assert math.isclose(find_match(scan), 0.24, abs_tol=0.01)


def test_find_match_needs_a_real_crossing():
    assert find_match([(0.5, 40.0), (0.6, 12.0), (0.7, 30.0)]) is None     # never crosses
    assert find_match([(0.1, 0.0), (0.2, -0.0), (0.3, 0.0)]) is None       # stalled wheel: no creep at all
    assert find_match([(0.5, None)]) is None


def test_fit_band_puts_30_and_100_percent_on_the_matching_duties():
    start, top = fit_band(low_duty=0.25, high_duty=0.40)
    assert top == 0.40
    assert math.isclose(start + 0.3 * (top - start), 0.25, abs_tol=0.002)
    assert fit_band(low_duty=0.05, high_duty=0.40)[0] == 0.0     # never below zero


def test_a_measurement_stops_after_half_a_turn():
    import math

    from tools.tune_wheels import MAX_TURN_DEG, turned_too_far

    assert not turned_too_far(None, 10.0)
    assert not turned_too_far(1.0, 1.0 + math.radians(MAX_TURN_DEG - 1))
    assert turned_too_far(1.0, 1.0 - math.radians(MAX_TURN_DEG))


def test_a_short_fast_stretch_still_gives_a_rate():
    from tools.tune_wheels import creep_rate

    points = [(i * 0.005, i * 0.005 * 10.0) for i in range(20)]      # 0.095 s at 10 rad/s
    assert creep_rate(points) is None                                  # too short for a normal reading
    assert abs(creep_rate(points, min_elapsed_s=0.03) - 573.0) < 1.0
