"""Which wheel each motor's signals actually move: finds wires on the wrong header pin.

    python -m tools.signal_map            # on the robot (wheels off the ground)
    python -m tools.signal_map --sim      # dry run on the Real-motor sim

Each motor in turn gets a short forward pulse, then a short reverse pulse, with its partner in the
wheel braked, while all four steering encoders are watched. A healthy motor moves its own wheel and
nothing else. A wire on the wrong pin shows up as the pulse moving a *different* wheel, or none.
Pulses are short and stop as soon as any wheel has turned ``STOP_DEG``, to spare the hardware.
"""

from __future__ import annotations

import argparse
import math
from typing import Any, Callable

from common.config import MODULE_NAMES, MOTOR_IDS, module_of_motor, motor_band
from robot.swerve.steering_angle import SteeringAngleTracker
from tools.direction_check import Clock

DIRECTIONS = ("forward", "reverse")   # each pulse is at the top of the motor's own power band
PULSE_S = 0.4
RAMP_S = 0.15       # power rises over this, so a motor never starts from rest at full duty (stall current)
SETTLE_S = 0.4      # after the pulse, still watching: a wheel can coast on
REST_S = 1.5         # a coasting wheel stops, and the board cools, before the next pulse
STEP_S = 0.005
STOP_DEG = 90.0
MOVED_DEG = 10.0    # a wheel that turned less than this counts as still


def verdict(own: str, moved: dict[str, float]) -> str:
    """Plain-words verdict from how far (deg) each wheel turned during one pulse."""
    movers = [name for name, deg in moved.items() if deg >= MOVED_DEG]
    if not movers:
        return "NOTHING MOVED"
    if movers == [own]:
        return "ok"
    if own in movers:
        return "ok, but also moved " + ", ".join(m for m in movers if m != own)
    return "MOVED THE WRONG WHEEL: " + ", ".join(movers)


def pulse(config: dict[str, Any], hardware, clock: Clock, motor: str, duty: float) -> dict[str, float]:
    """Pulse one motor at ``duty`` (partner braked); how far each wheel turned, in degrees."""
    name, slot = module_of_motor(config, motor)
    out = hardware.output_for_motor(config, motor)
    partner = hardware.output_for_motor(config, config["modules"][name]["motor_b" if slot == "a" else "motor_a"])
    trackers = {n: SteeringAngleTracker(config["modules"][n]["offset"], config["modules"][n]["invert_encoder"])
                for n in MODULE_NAMES}
    start: dict[str, float] = {}
    peak = {n: 0.0 for n in MODULE_NAMES}      # furthest from the start so far: only for the safety stop

    def read() -> None:
        for n in MODULE_NAMES:
            try:
                trackers[n].update(hardware.encoders[config["modules"][n]["encoder"]].read_raw())
            except OSError:
                continue
            start.setdefault(n, trackers[n].angle_rad)
            peak[n] = max(peak[n], abs(math.degrees(trackers[n].angle_rad - start[n])))

    read()
    t0 = clock.now()
    try:
        while clock.now() - t0 < PULSE_S and max(peak.values()) < STOP_DEG:
            partner.brake()
            out.set_raw(duty * min(1.0, (clock.now() - t0) / RAMP_S))
            clock.wait(STEP_S)
            read()
    finally:
        out.stop()
        partner.stop()
    t1 = clock.now()
    while clock.now() - t1 < SETTLE_S:
        clock.wait(STEP_S)
        read()
    clock.wait(REST_S)
    # Where each wheel ended up, not its furthest point: a noise glitch on an encoder is a brief
    # jump that comes back, while a real turn stays turned.
    return {n: abs(math.degrees(trackers[n].angle_rad - start[n])) if n in start else 0.0 for n in MODULE_NAMES}


def run(config: dict[str, Any], hardware, log: Callable[[str], None] = print) -> dict[str, dict[str, str]]:
    clock = Clock(hardware)
    report: dict[str, dict[str, str]] = {}
    for motor in MOTOR_IDS:
        located = module_of_motor(config, motor)
        if located is None:
            continue
        own = located[0]
        report[motor] = {}
        for direction in DIRECTIONS:
            duty = motor_band(config, motor, direction)[1] * (1.0 if direction == "forward" else -1.0)
            moved = pulse(config, hardware, clock, motor, duty)
            report[motor][direction] = verdict(own, moved)
            turned = "  ".join(f"{n} {moved[n]:4.0f}" for n in MODULE_NAMES)
            log(f"{motor} ({own}) {direction:7s} {abs(duty):.2f}  {turned}   {report[motor][direction]}")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sim", action="store_true", help="run on the Real-motor sim instead (a dry run)")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from robot.hardware import open_hardware
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused

    if args.sim:
        from robot.hardware.sim_profile import robot_like_config
        config = robot_like_config()
        hardware = open_hardware(config, simulate=True, realistic=True)
        hardware.apply_tuning(config)
        run(config, hardware)
        return
    config = load_config()
    if not args.yes:
        confirm_wheels_off_ground()
    print("Degrees each wheel turned during each motor's pulse:", flush=True)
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
