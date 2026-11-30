"""Score the steering controller on the simulator: how accurately and quickly each wheel follows.

    python -m tools.sim_steering                         # Real-motor sim, the robot's settings
    python -m tools.sim_steering --set steer_kd=0.02     # try a tuning change
    python -m tools.sim_steering --ideal                 # the ideal simulator instead
    python -m tools.sim_steering --config robot_config.json   # start from another config file

Runs on the laptop, nothing moves. The robot drives a fixed course, holding each direction for
1.5 s: forward, left, back-right, and so on, plus a spin and some slow driving. For every move it
measures, per wheel:

* settle: time until the wheel is within 3 degrees of its target and stays there
* error: the average angle error over the last 0.5 s of the move (accuracy)
* wobble: how much the angle moves about over that last 0.5 s (hunting)
* overshoot: how far it swung past the target

Each run is repeated with several random seeds (start angles and encoder noise differ), and the
summary is the average over every wheel, move and seed. Lower is better everywhere.
"""

from __future__ import annotations

import argparse
import math
import random
import statistics
import sys
from pathlib import Path
from typing import Any

import robot.hardware.motor as motor_module
from common.config import TUNING_BY_KEY, default_config, validate_config
from robot.hardware import open_hardware
from robot.hardware.sim_profile import robot_like_config
from robot.swerve.drivetrain import Drivetrain
from robot.swerve.mixing import RateLimiter

DT = 0.005
SETTLE_DEG = 3.0
# (vx, vy, omega, seconds): a course of direction changes, then a spin and slow driving.
COURSE = [
    (0.5, 0.0, 0.0, 1.5), (0.0, 0.5, 0.0, 1.5), (-0.35, -0.35, 0.0, 1.5), (0.35, -0.35, 0.0, 1.5),
    (0.0, -0.5, 0.0, 1.5), (0.45, 0.2, 0.0, 1.5), (0.0, 0.0, 0.5, 1.5), (0.15, 0.1, 0.0, 1.5),
    (-0.5, 0.0, 0.0, 1.5),
]


class _Clock:
    """Simulated time for the H-bridge soft start (it reads time.monotonic)."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _wrap_deg(angle: float) -> float:
    return math.degrees(math.remainder(math.radians(angle), 2 * math.pi))


def _axis_error_deg(angle_rad: float, target_rad: float) -> float:
    """Error to the target line: a wheel facing exactly backward (it will roll in reverse) is on target."""
    return abs(math.degrees(math.remainder(angle_rad - target_rad, math.pi)))


def run_course(config: dict[str, Any], realistic: bool, seed: int) -> list[dict[str, float]]:
    clock = _Clock()
    real_monotonic = motor_module.time.monotonic
    motor_module.time.monotonic = clock
    try:
        hardware = open_hardware(config, simulate=True, realistic=realistic)
        plant = hardware._plant
        rng = random.Random(seed)
        plant._rng = rng
        for state in plant._states.values():
            state.angle_rad = math.radians(rng.uniform(-40.0, 40.0))
        hardware.apply_tuning(config)
        drivetrain = Drivetrain.from_config(hardware, config)
        limiters = [RateLimiter(config["tuning"]["accel_limit"]) for _ in range(3)]
        hardware.step(DT)
        drivetrain.read_sensors()
        drivetrain.hold_current_angles()
        results = []
        for vx, vy, omega, seconds in COURSE:
            steps = int(seconds / DT)
            history: dict[str, list[tuple[float, float]]] = {m.name: [] for m in drivetrain.modules}
            for step in range(steps):
                clock.now += DT
                hardware.step(DT)
                drivetrain.read_sensors()
                cmd = [lim.calculate(v, DT) for lim, v in zip(limiters, (vx, vy, omega))]
                drivetrain.drive(*cmd)
                for module in drivetrain.modules:
                    if module.target_rad is not None:
                        history[module.name].append((step * DT, module.angle_rad, module.target_rad))
            for name, rows in history.items():
                results.append(_score(rows, seconds))
        return results
    finally:
        motor_module.time.monotonic = real_monotonic


def _score(rows: list[tuple[float, float, float]], seconds: float) -> dict[str, float]:
    final_target = rows[-1][2]
    errors = [(t, _axis_error_deg(a, final_target)) for t, a, _ in rows]
    settle = seconds
    for t, err in reversed(errors):
        if err > SETTLE_DEG:
            break
        settle = t
    tail = [(a, err) for (t, a, _), (_, err) in zip(rows, errors) if t >= seconds - 0.5]
    tail_errors = [err for _, err in tail]
    tail_angles = [math.degrees(a) for a, _ in tail]
    # Overshoot: the furthest the wheel went past the target line, on the far side from where it started.
    start_side = math.copysign(1.0, math.remainder(rows[0][1] - final_target, math.pi) or 1.0)
    past = [-start_side * math.degrees(math.remainder(a - final_target, math.pi)) for _, a, _ in rows]
    return {
        "settle_s": settle,
        "error_deg": statistics.fmean(tail_errors),
        "wobble_deg": max(tail_angles) - min(tail_angles),
        "overshoot_deg": max(0.0, max(past)),
    }


def summarize(results: list[dict[str, float]]) -> dict[str, float]:
    keys = results[0].keys()
    summary = {k: statistics.fmean(r[k] for r in results) for k in keys}
    summary["worst_error_deg"] = max(r["error_deg"] for r in results)
    summary["unsettled_pct"] = 100.0 * sum(r["settle_s"] >= 1.49 for r in results) / len(results)
    return summary


def evaluate(config: dict[str, Any], realistic: bool, seeds: int) -> dict[str, float]:
    results = []
    for seed in range(1, seeds + 1):
        results += run_course(config, realistic, seed)
    return summarize(results)


def format_summary(summary: dict[str, float]) -> str:
    return (f"settle {summary['settle_s']:.2f} s   error {summary['error_deg']:.1f} deg "
            f"(worst {summary['worst_error_deg']:.1f})   wobble {summary['wobble_deg']:.1f} deg   "
            f"overshoot {summary['overshoot_deg']:.1f} deg   never settled {summary['unsettled_pct']:.0f}%")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.sim_steering", description=__doc__.split("\n")[0])
    parser.add_argument("--ideal", action="store_true", help="use the ideal simulator instead of the Real-motor sim")
    parser.add_argument("--config", type=Path, help="start from this config file instead of the robot's settings")
    parser.add_argument("--seeds", type=int, default=5, help="runs with different random start angles and noise")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="override a tuning value")
    args = parser.parse_args(argv)

    if args.config:
        from tools._common import load_config
        config = load_config(args.config)
    else:
        config = default_config() if args.ideal else robot_like_config()
    for item in args.set:
        key, _, value = item.partition("=")
        if key not in TUNING_BY_KEY:
            sys.exit(f"unknown tuning key {key!r}")
        config["tuning"][key] = float(value)
    errors = validate_config(config)
    if errors:
        sys.exit("\n".join(errors))

    print(format_summary(evaluate(config, not args.ideal, args.seeds)))
    return 0


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.ERROR)
    sys.exit(main())
