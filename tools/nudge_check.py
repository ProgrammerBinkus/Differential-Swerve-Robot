"""Quick steering health check: short nudges each way on every wheel, counted right or wrong.

    python -m tools.nudge_check                       # the robot's own settings, 1 round
    python -m tools.nudge_check --rounds 3            # 3 rounds (12 nudges per wheel)
    python -m tools.nudge_check --bands robot_config.json.bak-before-trip-bands   # another file's power bands

Each nudge steers one wheel at command ``STEER`` (both motors, through the power bands and soft start,
like the robot program) for at most ``NUDGE_S`` and reports how far it turned. A nudge that turned at
least ``RIGHT_DEG`` the asked way counts as right. Pulses are short (no stall risk) and the power is cut
early if the wheel hasn't moved by the end. Use it to compare band settings, to check nothing was
damaged after an incident, and as the battery watch (a falling score with nothing else changed).
"""

from __future__ import annotations

import argparse
import json
import math
import time
from typing import Any, Callable, Optional

from common.config import MODULE_NAMES
from robot.swerve.mixing import mix
from robot.swerve.steering_angle import SteeringAngleTracker

STEER = 0.6
NUDGE_S = 0.3
SETTLE_S = 0.3
REST_S = 0.7
RIGHT_DEG = 20.0


def run(config: dict[str, Any], hardware, rounds: int = 1, log: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep, now: Callable[[], float] = time.monotonic,
        per_wheel: Optional[dict[str, list[tuple[float, float]]]] = None) -> tuple[int, int]:
    """Nudge every wheel; returns (right, total). ``per_wheel`` gets each wheel's (steer, deg turned)."""
    right = total = 0
    log("wheel " + "  ".join(f"{'+' if i % 2 == 0 else '-'}nudge" for i in range(4 * rounds)) + "   (deg turned)")
    for name in MODULE_NAMES:
        m = config["modules"][name]
        outs = [hardware.output_for_motor(config, m["motor_a"]), hardware.output_for_motor(config, m["motor_b"])]
        signs = [-1.0 if m["invert_a"] else 1.0, -1.0 if m["invert_b"] else 1.0]
        encoder = hardware.encoders[m["encoder"]]
        tracker = SteeringAngleTracker(m["offset"], m["invert_encoder"])

        def angle() -> float:
            for _ in range(20):
                try:
                    tracker.update(encoder.read_raw())
                    break
                except OSError:
                    sleep(0.005)
            return math.degrees(tracker.angle_rad)

        cells = []
        for steer in (STEER, -STEER) * (2 * rounds):
            start, t0 = angle(), now()
            try:
                while now() - t0 < NUDGE_S:
                    for out, sign, command in zip(outs, signs, mix(0.0, steer)):
                        out.set(sign * command)
                    sleep(0.005)
            finally:
                for out in outs:
                    out.stop()
            sleep(SETTLE_S)
            moved = angle() - start
            total += 1
            right += moved * steer > 0.0 and abs(moved) >= RIGHT_DEG
            if per_wheel is not None:
                per_wheel.setdefault(name, []).append((steer, moved))
            cells.append(f"{moved:+6.0f}")
            sleep(REST_S)
        log(f"{name:5s} " + "  ".join(cells))
    log(f"right way ({RIGHT_DEG:.0f} deg or more): {right} of {total}")
    return right, total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--bands", help="take motor_bands from this config file (for this run only)")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from robot.hardware import open_hardware
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused

    config = load_config()
    if args.bands:
        with open(args.bands) as f:
            config["motor_bands"] = json.load(f)["motor_bands"]
        print("power bands from", args.bands)
    if not args.yes:
        confirm_wheels_off_ground()
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        hardware.apply_tuning(config)
        try:
            run(config, hardware, args.rounds)
        finally:
            hardware.stop_all()
            hardware.close()


if __name__ == "__main__":
    main()
