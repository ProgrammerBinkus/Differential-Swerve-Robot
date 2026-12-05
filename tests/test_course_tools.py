"""The session tools: steer-only course and trace, the A/B course runner, and the preflight check."""

import csv

from common.config import MODULE_NAMES, default_config
from robot.hardware import open_hardware
from robot.swerve.drivetrain import Drivetrain
from tools import ab_course, preflight, real_steering
from tools.real_steering import CourseResult


def sim():
    config = default_config()
    return config, open_hardware(config, simulate=True)


def test_steer_only_aims_the_wheels_without_rolling_them():
    config, hardware = sim()
    drivetrain = Drivetrain.from_config(hardware, config)
    drivetrain.read_sensors()
    drivetrain.drive(0.0, 0.5, 0.0, steer_only=True)
    assert all(m.drive == 0.0 for m in drivetrain.modules)
    assert any(m.target_rad is not None for m in drivetrain.modules)


def test_the_course_trace_has_a_row_per_loop_and_no_drive_when_steering_only(tmp_path):
    config, hardware = sim()
    path = tmp_path / "trace.csv"
    result = real_steering.run(config, hardware, log=lambda _: None, steer_only=True, trace_path=str(path),
                               sleep=lambda _: None)
    with open(path) as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == sum(int(s / real_steering.DT) for *_, s in real_steering.COURSE)
    assert all(float(row[f"{n}_drive"]) == 0.0 for row in rows for n in MODULE_NAMES)
    assert set(result.scores) == set(MODULE_NAMES)
    assert set(result.raw_span) == set(MODULE_NAMES)


def test_a_skipped_wheel_gets_no_power_and_no_score(tmp_path):
    config, hardware = sim()
    path = tmp_path / "trace.csv"
    result = real_steering.run(config, hardware, log=lambda _: None, trace_path=str(path), skip=("FR",),
                               sleep=lambda _: None)
    with open(path) as f:
        rows = list(csv.DictReader(f))
    assert all(float(row["FR_a"]) == 0.0 and float(row["FR_b"]) == 0.0 for row in rows)
    assert any(float(row["FL_a"]) != 0.0 for row in rows)
    assert result.scores["FR"] == [] and result.average("FR") is None and "FR" not in result.raw_span


def fake_result(error, span=100, stuck=False):
    scores = {n: [{"settle_s": 0.5, "error_deg": error}] for n in MODULE_NAMES}
    return CourseResult(scores, stalls={n: 0 for n in MODULE_NAMES}, stuck={n: stuck for n in MODULE_NAMES},
                        faults={n: False for n in MODULE_NAMES}, raw_span={n: span for n in MODULE_NAMES},
                        timeouts={n: 0 for n in MODULE_NAMES})


class FakeHardware:
    def __init__(self):
        self.applied = []

    def apply_tuning(self, config):
        self.applied.append(config["tuning"]["steer_kp"])


def test_ab_course_interleaves_the_settings_and_summarises_them():
    config = default_config()
    hardware = FakeHardware()
    order = []

    def course(cfg, hw, **_):
        order.append(cfg["tuning"]["steer_kp"])
        return fake_result(10.0 if cfg["tuning"]["steer_kp"] == 2.0 else 20.0)

    results = ab_course.compare(config, hardware, ["", "steer_kp=2"], 3, log=lambda _: None, course=course,
                                sleep=lambda _: None)
    saved_kp = config["tuning"]["steer_kp"]
    assert order == [saved_kp, 2.0] * 3
    assert config["tuning"]["steer_kp"] == saved_kp            # the base settings are never changed
    lines = ab_course.summary(results)
    assert lines[1].startswith("saved") and "20.0±0.0" in lines[1]
    assert lines[2].startswith("steer_kp=2") and "10.0±0.0" in lines[2]


def test_ab_course_stops_when_a_sensor_reading_never_changes():
    lines = []
    results = ab_course.compare(default_config(), FakeHardware(), ["", "steer_kp=2"], 5, log=lines.append,
                                course=lambda *a, **k: fake_result(5.0, span=0), sleep=lambda _: None)
    assert sum(len(v) for v in results.values()) == 1
    assert any(line.startswith("STOPPED") for line in lines)


def test_ab_course_stops_when_the_stuck_sensor_check_fires():
    assert "stuck" in ab_course.stop_reason(fake_result(5.0, stuck=True))
    assert ab_course.stop_reason(fake_result(5.0)) is None
    dropout = fake_result(5.0)
    dropout.faults["FL"] = True                    # a brief bus dropout: reported, not a reason to stop
    assert ab_course.stop_reason(dropout) is None


def test_preflight_flags_the_chip_that_differs_from_the_others():
    normal = [0, 0, 0, 0x65, 0x70] + [0] * 11
    locked = [0, 0, 0, 0x1D, 0xD8] + [0] * 8 + [0xFF, 0xFF, 0]     # FL on 2026-12-04
    problems = preflight.odd_chips({"FL": locked, "FR": normal, "BL": list(normal), "BR": list(normal)})
    assert set(problems) == {"FL"} and "0x0D (FF)" in problems["FL"] and "0x0E (FF)" in problems["FL"]
    assert preflight.odd_chips({"FL": normal, "FR": normal, "BL": normal, "BR": [0] * 3 + [9, 9] + [0] * 11}) == {}
    assert preflight.odd_chips({"FL": None, "FR": normal, "BL": normal, "BR": normal}) == {"FL": "not answering"}


def test_preflight_battery_and_nudge_verdicts():
    assert preflight.battery_verdict(30.0)[0]
    assert "soon" in preflight.battery_verdict(80.0)[1]
    assert not preflight.battery_verdict(95.0)[0]
    problems = preflight.nudge_problems({
        "FL": [(0.6, 0.0), (-0.6, 0.0), (0.6, 1.0), (-0.6, -0.5)],     # never moved
        "FR": [(0.6, 30.0), (-0.6, -25.0), (0.6, 40.0), (-0.6, -30.0)],
        "BL": [(0.6, -30.0), (-0.6, 5.0), (0.6, 25.0), (-0.6, 10.0)],  # right way once
    })
    assert "stuck" in problems["FL"] and "FR" not in problems and "weak" in problems["BL"]


def test_preflight_passes_healthy_chips_without_nudging():
    lines = []
    normal = [0, 0, 0, 1, 2] + [0] * 11
    assert preflight.check(default_config(), None, log=lines.append, dumps={n: normal for n in MODULE_NAMES},
                           minutes=10.0)
    assert lines[-1] == "PASS"
