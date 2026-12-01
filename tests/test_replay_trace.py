"""replay_trace: a trace the Real-motor sim made itself must replay as a match, and dropouts are counted."""

import csv
import logging

import robot.hardware.motor as motor_module
from common.config import MODULE_NAMES
from robot.hardware import open_hardware
from robot.hardware.sim_profile import robot_like_config
from robot.swerve.drivetrain import Drivetrain
from tools.replay_trace import Compare, Row, dropouts, read_trace, replay, verdict


def make_trace(path, monkeypatch, seconds=6.0):
    dt_s, now = 0.005, [1000.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: now[0])
    logging.disable(logging.CRITICAL)
    config = robot_like_config()
    hw = open_hardware(config, simulate=True, realistic=True)
    hw.apply_tuning(config)
    drivetrain = Drivetrain.from_config(hw, config)
    rows = []
    for i in range(int(seconds / dt_s)):
        now[0] += dt_s
        hw.step(dt_s)
        drivetrain.read_sensors()
        drivetrain.drive(0.4, 0.0, 0.0) if i * dt_s < seconds / 2 else drivetrain.drive(0.0, 0.4, 0.0)
        row = [round(now[0], 3), "teleop", 0, 0, 0]
        for module in drivetrain.modules:
            row += module.trace_row()
        rows.append(row)
    logging.disable(logging.NOTSET)
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["t", "mode", "vx", "vy", "omega"] + [f"{m}_{k}" for m in MODULE_NAMES
                                                           for k in ("angle", "target", "drive", "steer", "a", "b", "stale")])
        out.writerows(rows)
    return config


def test_the_sims_own_trace_replays_as_a_match(tmp_path, monkeypatch):
    config = make_trace(tmp_path / "t.csv", monkeypatch)
    rows = read_trace(tmp_path / "t.csv")
    compare, _ = replay(rows, config)
    for name in MODULE_NAMES:
        s = compare[name].summary()
        assert s["stretches"] > 10
        assert s["avg_miss_dps"] <= max(3, 0.2 * s["real_avg_dps"]), (name, s)


def test_verdicts():
    assert verdict("BR", Compare([(100.0, 300.0)] * 5).summary()).endswith("stronger than the real ones")
    assert "WRONG WAY" in verdict("BR", Compare([(100.0, -100.0)] * 5).summary())
    assert verdict("BR", Compare([(100.0, 105.0)] * 5).summary()).endswith("close")


def test_dropouts_counted_per_wheel():
    def row(t, br_angle, a=0.0):
        angles = {m: 0.0 for m in MODULE_NAMES}
        angles["BR"] = br_angle
        return Row(t, angles, {m: a for m in MODULE_NAMES}, {m: a for m in MODULE_NAMES})
    rows = [row(0.0, 1.0), row(0.1, None), row(0.2, None), row(0.3, 2.0), row(0.4, None), row(0.5, 3.0), row(1.0, 3.0)]
    d = dropouts(rows, [True] * len(rows))
    assert d["BR"]["dropouts"] == 2 and d["BR"]["longest_s"] == 0.2
    assert d["BR"]["no_reading"] == 0.3 and d["FL"]["dropouts"] == 0
    assert d["BR"]["per_s_while_noisy_powered"] == 2.0
