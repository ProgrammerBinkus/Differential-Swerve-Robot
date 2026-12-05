"""Where each wheel starts to steer, and where pushing harder stops helping, with both motors pushing.

    python -m tools.power_scan                 # every wheel: starting power, both steering ways
    python -m tools.power_scan FL BR           # just these wheels
    python -m tools.power_scan --trip          # also find each motor's trip point (about 3.5 minutes)

Single-motor tests (partner braked) say "nothing moved" for motors that work: since the new pinions a
module needs both motors pushing. This tool always drives both, at raw duties (no bands, no soft start):

* start: both motors step up together (forward-running / reverse-running duty) until the wheel turns
  more than ``MOVED_DEG`` in a pulse. That pair is where its band should start.
* --trip: one motor held a little above its band start while the other steps up past it. Movement that
  collapses at higher power is the H-bridge's 4.2 A overcurrent trip: band tops must stay below it.

Each step is a short pulse from rest, stopped once the wheel has turned ``STOP_DEG``.
"""

from __future__ import annotations

import argparse
import math
import time
from typing import Any, Callable

from common.config import MODULE_NAMES, motor_band
from robot.swerve.steering_angle import SteeringAngleTracker

START_STEPS = list(zip([0.54, 0.57, 0.60, 0.63, 0.66, 0.69, 0.72], [0.10, 0.13, 0.16, 0.19, 0.22, 0.25, 0.28]))
TRIP_FWD = [0.60, 0.63, 0.66, 0.69, 0.72, 0.75, 0.78, 0.81, 0.84]
TRIP_REV = [0.13, 0.16, 0.19, 0.22, 0.25, 0.28, 0.31, 0.34, 0.37, 0.40, 0.43]
PULSE_S = 0.4
REST_S = 1.0
MOVED_DEG = 20.0
STOP_DEG = 90.0


class Wheel:
    def __init__(self, config: dict[str, Any], hardware, name: str) -> None:
        m = config["modules"][name]
        self.name = name
        self.motors = [m["motor_a"], m["motor_b"]]
        self.outs = [hardware.output_for_motor(config, x) for x in self.motors]
        self.signs = [-1.0 if m["invert_a"] else 1.0, -1.0 if m["invert_b"] else 1.0]
        self.encoder = hardware.encoders[m["encoder"]]
        self.offset, self.invert = m["offset"], m["invert_encoder"]

    def roles(self, steer: int) -> tuple[int, int]:
        """(index of the forward-running motor, index of the reverse-running one) when steering ``steer``."""
        ways = [sign * c * steer for sign, c in zip(self.signs, (1.0, -1.0))]   # mix(0, steer) = (+, -)
        return (0, 1) if ways[0] > 0 else (1, 0)

    def pulse(self, duties: list[float]) -> float:
        """Signed raw duties on (motor_a, motor_b) for ``PULSE_S``; degrees turned (signed)."""
        tracker = SteeringAngleTracker(self.offset, self.invert)

        def read() -> bool:
            try:
                tracker.update(self.encoder.read_raw())
                return True
            except OSError:
                return False

        for _ in range(50):
            if read():
                break
            time.sleep(0.005)
        start, t0, peak = tracker.angle_rad, time.monotonic(), 0.0
        try:
            while time.monotonic() - t0 < PULSE_S and peak < STOP_DEG:
                for out, duty in zip(self.outs, duties):
                    out.set_raw(duty)
                time.sleep(0.005)
                if read():
                    peak = max(peak, abs(math.degrees(tracker.angle_rad - start)))
        finally:
            for out in self.outs:
                out.stop()
        time.sleep(0.3)
        read()
        return math.degrees(tracker.angle_rad - start)


def scan_start(wheel: Wheel, log: Callable[[str], None]) -> None:
    for steer in (+1, -1):
        fi, ri = wheel.roles(steer)
        cells, found = [], None
        for fwd, rev in START_STEPS:
            duties = [0.0, 0.0]
            duties[fi], duties[ri] = fwd, -rev
            moved = wheel.pulse(duties)
            cells.append(f"{fwd:.2f}/{rev:.2f}:{moved:+.0f}")
            time.sleep(REST_S)
            if abs(moved) >= MOVED_DEG:
                found = (fwd, rev, moved)
                break
        way = "+" if steer > 0 else "-"
        if found is None:
            note = "never moved"
        elif found[2] * steer < 0:
            note = f"STEERS THE WRONG WAY (swap {wheel.name}'s motor_a and motor_b)"
        else:
            note = f"starts at {wheel.motors[fi]} forward {found[0]:.2f} + {wheel.motors[ri]} reverse {found[1]:.2f}"
        log(f"{wheel.name} steer{way}  " + "  ".join(cells) + f"   {note}")


def scan_trip(config: dict[str, Any], wheel: Wheel, log: Callable[[str], None]) -> None:
    for steer in (+1, -1):
        fi, ri = wheel.roles(steer)
        fm, rm = wheel.motors[fi], wheel.motors[ri]
        for scanned, levels, hold in ((fm, TRIP_FWD, motor_band(config, rm, "reverse")[0] + 0.03),
                                      (rm, TRIP_REV, motor_band(config, fm, "forward")[0] + 0.03)):
            cells = []
            for power in levels:
                duties = [0.0, 0.0]
                if scanned == fm:
                    duties[fi], duties[ri] = power, -hold
                else:
                    duties[fi], duties[ri] = hold, -power
                cells.append(f"{power:.2f}:{abs(wheel.pulse(duties)):.0f}")
                time.sleep(REST_S)
            direction = "forward" if scanned == fm else "reverse"
            log(f"{wheel.name} steer{'+' if steer > 0 else '-'}  {scanned} {direction} (partner {hold:.2f}): "
                + "  ".join(cells))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("wheels", nargs="*", help=f"wheels to scan ({', '.join(MODULE_NAMES)}); default all")
    parser.add_argument("--trip", action="store_true", help="also scan each motor's trip point")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from robot.hardware import open_hardware
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused

    names = args.wheels or list(MODULE_NAMES)
    bad = [n for n in names if n not in MODULE_NAMES]
    if bad:
        raise SystemExit(f"unknown wheel(s): {', '.join(bad)} (use {', '.join(MODULE_NAMES)})")
    config = load_config()
    if not args.yes:
        confirm_wheels_off_ground()
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        try:
            for name in names:
                wheel = Wheel(config, hardware, name)
                scan_start(wheel, print)
                if args.trip:
                    scan_trip(config, wheel, print)
        finally:
            hardware.stop_all()
            hardware.close()


if __name__ == "__main__":
    main()
