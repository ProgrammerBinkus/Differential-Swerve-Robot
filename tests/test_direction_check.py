"""direction_check: reading a motor's duty sweep, judging its power band, and a dry run on the sim."""

from robot.hardware import open_hardware
from robot.hardware.sim_profile import robot_like_config
from tools.direction_check import (Point, analyze, band_advice, direction_wire_verdict, frequency_verdict, run,
                                   suggested_band)


def sweep(*pairs, dropout=0.0):
    return [Point(d, s, dropout) for d, s in pairs]


def test_start_peak_and_fade():
    r = analyze(sweep((0.6, 0.0), (0.65, 20.0), (0.7, 0.0), (0.75, 120.0), (0.8, 400.0), (0.85, 500.0), (0.9, 100.0)))
    assert r["start"] == 0.75          # the lone twitch at 0.65 doesn't count
    assert (r["peak_duty"], r["peak_dps"], r["fades"]) == (0.85, 500, 0.9)


def test_a_motor_that_never_moves():
    r = analyze(sweep((0.5, 0.0), (0.6, None), (0.7, 3.0)))
    assert r["start"] is None
    assert "never moved forward" in band_advice("M6", "forward", r, (0.72, 0.85), 0.05)[0]


def test_band_starting_below_the_motor_leaves_small_commands_dead():
    r = analyze(sweep((0.7, 0.0), (0.75, 0.0), (0.8, 200.0), (0.85, 300.0)))
    notes = band_advice("M6", "forward", r, (0.72, 0.85), 0.05)
    assert "only moves forward from 0.80" in notes[0] and "62%" in notes[0]
    assert suggested_band(r, 0.05) == (0.775, 0.85)


def test_band_past_the_fade_hums():
    r = analyze(sweep((0.08, 300.0), (0.12, 500.0), (0.16, 400.0), (0.2, 50.0)))
    notes = band_advice("M6", "reverse", r, (0.08, 0.24), 0.04)
    assert any("past where M6 fades (0.20)" in n for n in notes)
    assert suggested_band(r, 0.04) == (0.06, 0.12)


def test_noise_is_reported():
    r = analyze(sweep((0.1, 300.0), (0.2, 300.0), dropout=0.4))
    assert any("blanked 40%" in n for n in band_advice("M6", "reverse", r, (0.1, 0.2), 0.04))


def test_frequency_that_evens_the_directions():
    def res(f_peak, r_peak):
        return {"forward": {"start": 0.7, "peak_dps": f_peak}, "reverse": {"start": 0.1, "peak_dps": r_peak}}
    assert frequency_verdict({20000.0: res(100, 600), 200.0: res(500, 600)}).startswith("200 Hz")
    assert frequency_verdict({20000.0: res(500, 600), 200.0: res(510, 600)}).startswith("The PWM frequency made little")
    no_forward = {20000.0: {"forward": {"start": None, "peak_dps": None}, "reverse": {"start": 0.1, "peak_dps": 5}}}
    assert frequency_verdict(no_forward).startswith("No frequency")


def test_dry_run_on_the_real_motor_sim():
    config = robot_like_config()

    def open_hw(cfg):
        hardware = open_hardware(cfg, simulate=True, realistic=True)
        hardware.apply_tuning(cfg)
        return hardware

    report = run(config, ["M6"], [20000.0], open_hw, log=lambda _: None)
    m6 = report["M6"]["by_freq"][20000.0]
    assert m6["forward"]["start"] is not None and m6["reverse"]["start"] is not None
    assert m6["forward"]["start"] > m6["reverse"]["start"]     # forward needs far more duty on these boards
    assert set(report["M6"]["suggested"]) == {"forward", "reverse"}


def test_same_way_both_directions_means_a_stuck_direction_wire():
    fwd = analyze(sweep((0.7, -200.0), (0.8, -300.0)))
    rev = analyze(sweep((0.1, -250.0), (0.2, -300.0)))
    assert "isn't switching" in direction_wire_verdict("M6", fwd, rev)
    rev_ok = analyze(sweep((0.1, 250.0), (0.2, 300.0)))
    assert direction_wire_verdict("M6", fwd, rev_ok) is None


def test_a_fast_wheel_ends_the_sweep_early(monkeypatch):
    import tools.direction_check as dc

    monkeypatch.setattr(dc, "FAST_DPS", 200.0)       # the sim's motors are slower than the robot's
    config = robot_like_config()
    hardware = open_hardware(config, simulate=True, realistic=True)
    hardware.apply_tuning(config)
    lines = []
    points = dc.sweep(config, hardware, dc.Clock(hardware), "M6", "reverse", lines.append)
    assert [p.duty for p in points] == [0.04, 0.08, 0.12]          # stopped at the first duty over 200 deg/s
    assert abs(points[-1].dps) >= 200.0
    assert "spare the hardware" in lines[-1]
