"""Measure how fast each wheel steers, both ways, and set steer_scale so they all match the slowest.

    python -m tools.steer_speed            # measure and suggest
    python -m tools.steer_speed --apply    # ... and write steer_scale to robot_config.json

Wheels must be off the ground. Each wheel steers at the robot's full steering command
(tuning.steer_limit), both motors together exactly as when driving, first positive then negative,
and the encoder gives the speed. The target is the slowest of the eight; every other wheel and
direction gets a scale that brings it down to the target. Because the H-bridges are not linear,
the scales are then measured again and corrected, twice.

Every result is printed with its verdict, so a wheel that steers the wrong way or not at all is
named outright rather than left for another test.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Optional

from common.config import MODULE_NAMES, steer_scale, validate_config
from robot.config_store import ConfigStore
from robot.swerve.mixing import mix
from tools._common import PROJECT_ROOT, confirm_wheels_off_ground, load_config, robot_program_paused
from tools.tune_wheels import Wheel, creep_rate, turned_too_far

SETTLE_S, MEASURE_S = 0.6, 1.0
REST_S = 1.0            # after each wheel, so the boards cool between measurements
MIN_DPS = 20.0          # slower than this counts as not steering
PASSES = 3              # measure, correct, measure, correct, measure


def new_scales(rates: dict[tuple[str, int], Optional[float]], scales: dict[tuple[str, int], float],
               target: float) -> dict[tuple[str, int], float]:
    """Scale each (wheel, direction) so its speed lands on ``target`` (speed taken as proportional)."""
    out = {}
    for key, rate in rates.items():
        if rate is None or abs(rate) < MIN_DPS:
            out[key] = scales[key]                     # can't correct what doesn't move
        else:
            out[key] = round(max(0.05, min(1.0, scales[key] * target / abs(rate))), 3)
    return out


def verdict(rate: Optional[float], sign: int) -> str:
    if rate is None:
        return "no encoder readings"
    if abs(rate) < MIN_DPS:
        return "does not steer this way"
    if (rate > 0) != (sign > 0):
        return "STEERS THE WRONG WAY"
    return "ok"


def measure(config: dict[str, Any], hardware, name: str, steer: float) -> Optional[float]:
    wheel = Wheel(config, hardware, name)
    mc = wheel.mc
    a, b = mix(0.0, steer)
    points, every, start, t0 = [], [], None, time.monotonic()
    stopped_early = False
    try:
        while (t := time.monotonic() - t0) < SETTLE_S + MEASURE_S:
            wheel.out["motor_a"].set(-a if mc["invert_a"] else a)
            wheel.out["motor_b"].set(-b if mc["invert_b"] else b)
            try:
                wheel.tracker.update(wheel.encoder.read_raw())
                if start is None:
                    start = wheel.tracker.angle_rad
                every.append((time.monotonic(), wheel.tracker.angle_rad))
                if t > SETTLE_S:
                    points.append((time.monotonic(), wheel.tracker.angle_rad))
                if turned_too_far(start, wheel.tracker.angle_rad):
                    stopped_early = True       # half a turn is plenty to time, and spares the hardware
                    break
            except OSError:
                pass
            time.sleep(0.005)
    finally:
        wheel.stop()
    time.sleep(REST_S)
    rate = creep_rate(points)
    if stopped_early and rate is None:
        rate = creep_rate(every, min_elapsed_s=0.03)
    return rate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write steer_scale to robot_config.json")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    parser.add_argument("--out", type=Path, default=Path.home() / "steer_speed.json")
    args = parser.parse_args()
    from robot.hardware import open_hardware

    config = load_config()
    if not args.yes:
        confirm_wheels_off_ground()
    limit = config["tuning"]["steer_limit"]
    keys = [(name, sign) for name in MODULE_NAMES for sign in (1, -1)]
    scales = {(n, s): steer_scale(config, n)[0 if s > 0 else 1] for n, s in keys}
    target: Optional[float] = None
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        hardware.apply_tuning(config)
        try:
            for pass_no in range(1, PASSES + 1):
                rates = {(n, s): measure(config, hardware, n, s * limit * scales[(n, s)]) for n, s in keys}
                print(f"pass {pass_no}:", flush=True)
                for (n, s), rate in rates.items():
                    shown = "?" if rate is None else f"{rate:+.0f} deg/s"
                    print(f"   {n} {'+' if s > 0 else '-'} scale {scales[(n, s)]:.3f}: {shown:>12}  "
                          f"{verdict(rate, s)}", flush=True)
                good = [abs(r) for (n, s), r in rates.items() if verdict(r, s) == "ok"]
                if not good:
                    print("no wheel steered correctly: nothing to match", flush=True)
                    return
                if target is None:
                    target = min(good)
                    print(f"   target: {target:.0f} deg/s (the slowest)", flush=True)
                if pass_no < PASSES:
                    scales = new_scales({k: (r if verdict(r, k[1]) == "ok" else None) for k, r in rates.items()},
                                        scales, target)
        finally:
            hardware.stop_all()
            hardware.close()
    result = {n: {"pos": scales[(n, 1)], "neg": scales[(n, -1)]} for n in MODULE_NAMES}
    args.out.write_text(json.dumps(result, indent=2))
    print(f"suggested steer_scale: {json.dumps(result)} (saved to {args.out})")
    if args.apply:
        store = ConfigStore(PROJECT_ROOT / "robot_config.json")
        stored = store.load()
        stored["steer_scale"] = result
        errors = validate_config(stored)
        if errors:
            print("not applied: " + "; ".join(errors))
        else:
            store.save(stored)
            print("applied to robot_config.json")


if __name__ == "__main__":
    main()
