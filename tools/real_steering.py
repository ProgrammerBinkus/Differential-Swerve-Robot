"""Score the steering on the real robot: the simulator scorer's course, wheels off the ground.

    python -m tools.real_steering                                  # the robot's own settings
    python -m tools.real_steering steer_limit=1 course_keeping=50  # tuning changes for this run only
    python -m tools.real_steering rev_start=0.25 rev_top=0.37      # every motor's band, this run only

Drives ``tools.sim_steering.COURSE`` (9 moves of 1.5 s: forward, left, back-right, ... a spin, slow
driving) through the robot's own drivetrain code at 200 Hz and prints, per move and wheel, the settle
time (s until within 3 deg for good; 1.50 = never) and the average error over the move's last 0.5 s.
Nothing is saved. Runs vary a lot from one to the next on this robot: compare settings over several runs.
"""

from __future__ import annotations

import argparse
import statistics
import time
from typing import Any, Callable

from common.config import MOTOR_IDS, motor_band
from robot.swerve.drivetrain import Drivetrain
from robot.swerve.mixing import RateLimiter
from tools.sim_steering import COURSE, DT, _score

MOVES = ["fwd", "left", "back-right", "fwd-right", "right", "fwd-left", "spin", "slow", "back"]
BAND_KEYS = {"fwd_start": ("forward", 0), "fwd_top": ("forward", 1), "rev_start": ("reverse", 0),
             "rev_top": ("reverse", 1)}


def apply_overrides(config: dict[str, Any], overrides: list[str]) -> None:
    """``key=value`` pairs: a tuning key, or fwd_start / fwd_top / rev_start / rev_top for every motor's band."""
    for item in overrides:
        key, value = item.split("=", 1)
        if key in BAND_KEYS:
            direction, index = BAND_KEYS[key]
            for motor in MOTOR_IDS:
                band = list(motor_band(config, motor, direction))   # its own band, or the shared one
                band[index] = float(value)
                config.setdefault("motor_bands", {}).setdefault(motor, {})[direction] = band
        elif key in config["tuning"]:
            config["tuning"][key] = float(value)
        else:
            raise SystemExit(f"unknown setting {key!r}")


def run(config: dict[str, Any], hardware, log: Callable[[str], None] = print) -> dict[str, list[dict[str, float]]]:
    drivetrain = Drivetrain.from_config(hardware, config)
    drivetrain.apply_tuning(config["tuning"])
    limiters = [RateLimiter(config["tuning"]["accel_limit"]) for _ in range(3)]
    scores: dict[str, list[dict[str, float]]] = {m.name: [] for m in drivetrain.modules}
    try:
        drivetrain.read_sensors()
        drivetrain.hold_current_angles()
        log("move        " + "".join(f"{m.name:>16s}" for m in drivetrain.modules) + "     (settle s / error deg)")
        for label, (vx, vy, omega, seconds) in zip(MOVES, COURSE):
            history: dict[str, list[tuple[float, float, float]]] = {m.name: [] for m in drivetrain.modules}
            steps = int(seconds / DT)
            t0 = time.monotonic()
            for step in range(steps):
                drivetrain.read_sensors()
                drivetrain.drive(*(lim.calculate(v, DT) for lim, v in zip(limiters, (vx, vy, omega))))
                for m in drivetrain.modules:
                    if m.target_rad is not None and m.ready:
                        history[m.name].append((step * DT, m.angle_rad, m.target_rad))
                time.sleep(max(0.0, t0 + (step + 1) * DT - time.monotonic()))
            cells = []
            for m in drivetrain.modules:
                rows = history[m.name]
                if len(rows) < 20:
                    cells.append(f"{'no data':>16s}")
                    continue
                score = _score(rows, seconds)
                scores[m.name].append(score)
                cells.append(f"{score['settle_s']:>9.2f} / {score['error_deg']:4.0f}")
            log(f"{label:12s}" + "".join(cells))
        log("average     " + "".join(
            f"{statistics.fmean(s['settle_s'] for s in v):>9.2f} / {statistics.fmean(s['error_deg'] for s in v):4.0f}"
            if v else f"{'-':>16s}" for v in scores.values()))
        log("stall cut-offs: " + ", ".join(f"{m.name} {m.stalls}" for m in drivetrain.modules))
    finally:
        drivetrain.stop()
    return scores


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("overrides", nargs="*", help="key=value: a tuning key, or fwd_start/fwd_top/rev_start/rev_top")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from robot.hardware import open_hardware
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused

    config = load_config()
    apply_overrides(config, args.overrides)
    if not args.yes:
        confirm_wheels_off_ground()
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        hardware.apply_tuning(config)
        try:
            run(config, hardware)
        finally:
            hardware.stop_all()
            hardware.close()


if __name__ == "__main__":
    main()
