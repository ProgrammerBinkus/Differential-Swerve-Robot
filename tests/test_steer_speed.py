"""steer_speed's maths: scaling every wheel to the slowest, and its verdicts."""

from tools.steer_speed import new_scales, verdict


def test_new_scales_bring_each_wheel_to_the_target():
    rates = {("BR", 1): -1000.0, ("FL", 1): 200.0, ("FR", -1): None, ("BL", -1): 5.0}
    scales = {k: 1.0 for k in rates}
    out = new_scales(rates, scales, target=200.0)
    assert out[("BR", 1)] == 0.2
    assert out[("FL", 1)] == 1.0
    assert out[("FR", -1)] == 1.0 and out[("BL", -1)] == 1.0     # unmeasurable: left alone


def test_verdicts_name_the_problem():
    assert verdict(300.0, 1) == "ok"
    assert verdict(-300.0, 1) == "STEERS THE WRONG WAY"
    assert verdict(3.0, -1) == "does not steer this way"
    assert verdict(None, 1) == "no encoder readings"
