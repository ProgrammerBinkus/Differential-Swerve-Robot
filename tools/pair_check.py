"""Work out a wheel's motor order and invert flags from how its two motors move the steering together.

    python -m tools.pair_check BR

Runs the wheel's two motors together in all four direction combinations (both forward, both
reverse, and each one way against the other), at duties where each really moves, and measures
the steering. The two combinations that barely move the steering are the ones that roll the
wheel; the other two steer it. From the steering direction it prints the two motor_a/motor_b/
invert settings that give correct steering. They differ only in which way the wheel rolls for
"forward", so one look at the wheel while driving picks between them. Wheels off the ground.
"""

from __future__ import annotations

import argparse
import time
from typing import Any, Optional

from common.config import MODULE_NAMES, motor_band
from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused
from tools.tune_wheels import Wheel, creep_rate, turned_too_far

FORWARD_DUTY = 0.70    # forward (the weak direction) needs about this much to move on every motor
HOLD_S = 1.5


def working_duty(config: dict[str, Any], motor: str, direction: str) -> float:
    return FORWARD_DUTY if direction == "forward" else motor_band(config, motor, "reverse")[1]


def recommend(results: dict[tuple[int, int], Optional[float]], motor_1: str, motor_2: str) -> list[dict[str, Any]]:
    """Settings that make +steer turn the wheel the encoder's positive way, from the four creeps.

    ``results`` maps (raw direction of motor_1, raw direction of motor_2) to the steering creep.
    """
    same = [results.get((1, 1)), results.get((-1, -1))]
    opposite = [results.get((1, -1)), results.get((-1, 1))]
    if any(c is None for c in same + opposite):
        raise ValueError("a combination gave no encoder readings")
    if max(map(abs, same)) < min(map(abs, opposite)):
        steer = (1, -1) if results[(1, -1)] > 0 else (-1, 1)      # raw directions that steer positive
    elif max(map(abs, opposite)) < min(map(abs, same)):
        steer = (1, 1) if results[(1, 1)] > 0 else (-1, -1)
    else:
        raise ValueError("rolling and steering combinations could not be told apart")
    x1, x2 = steer
    # A module turns +steer into raw (fa, -fb) and +drive into (fa, fb), with f = -1 where inverted.
    return [{"motor_a": motor_1, "motor_b": motor_2, "invert_a": x1 < 0, "invert_b": x2 > 0},
            {"motor_a": motor_2, "motor_b": motor_1, "invert_a": x2 < 0, "invert_b": x1 > 0}]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("module", choices=MODULE_NAMES)
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from robot.hardware import open_hardware

    config = load_config()
    if not args.yes:
        confirm_wheels_off_ground()
    mc = config["modules"][args.module]
    m1, m2 = mc["motor_a"], mc["motor_b"]
    results: dict[tuple[int, int], Optional[float]] = {}
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        try:
            wheel = Wheel(config, hardware, args.module)
            outs = {m1: wheel.out["motor_a"], m2: wheel.out["motor_b"]}
            for d1 in (1, -1):
                for d2 in (1, -1):
                    duty = {m: s * working_duty(config, m, "forward" if s > 0 else "reverse")
                            for m, s in ((m1, d1), (m2, d2))}
                    points, every, start, t0 = [], [], None, time.monotonic()
                    stopped_early = False
                    try:
                        while (t := time.monotonic() - t0) < HOLD_S:
                            ramp = min(1.0, t / 0.4)
                            for m, out in outs.items():
                                out.set_raw(duty[m] * ramp)
                            try:
                                wheel.tracker.update(wheel.encoder.read_raw())
                                if start is None:
                                    start = wheel.tracker.angle_rad
                                every.append((time.monotonic(), wheel.tracker.angle_rad))
                                if t > 0.5:
                                    points.append((time.monotonic(), wheel.tracker.angle_rad))
                                if turned_too_far(start, wheel.tracker.angle_rad):
                                    stopped_early = True     # half a turn: plenty to tell, spares the hardware
                                    break
                            except OSError:
                                pass
                            time.sleep(0.005)
                    finally:
                        wheel.stop()
                    rate = creep_rate(points)
                    if stopped_early and rate is None:
                        rate = creep_rate(every, min_elapsed_s=0.03)
                    results[(d1, d2)] = rate
                    c = results[(d1, d2)]
                    print(f"{m1} {'fwd' if d1 > 0 else 'rev'} {abs(duty[m1]):.2f}, {m2} {'fwd' if d2 > 0 else 'rev'} "
                          f"{abs(duty[m2]):.2f}: steering {'?' if c is None else f'{c:+.0f}'} deg/s", flush=True)
        finally:
            hardware.stop_all()
            hardware.close()
    print(f"now: motor_a={m1} motor_b={m2} invert_a={mc['invert_a']} invert_b={mc['invert_b']}")
    try:
        options = recommend(results, m1, m2)
    except ValueError as exc:
        print(f"no answer: {exc}")
        return
    for i, option in enumerate(options, 1):
        print(f"option {i}: " + " ".join(f"{k}={v}" for k, v in option.items()))
    print("Both steer correctly; they roll opposite ways. Use option 1, drive forward, and if this wheel "
          "rolls backwards compared with the others, use option 2.")


if __name__ == "__main__":
    main()
