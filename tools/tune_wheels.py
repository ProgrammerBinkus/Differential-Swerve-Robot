"""Match the two motors in each wheel so it rolls without steering by itself.

    python -m tools.tune_wheels BR            # suggest new power bands for back-right
    python -m tools.tune_wheels FL FR --apply # ... and write them to robot_config.json

Wheels must be off the ground. For each roll direction (forward, reverse) the wheel rolls with
both motors, one held at a fixed duty, while the other steps through its whole duty range; the
steering encoder shows which way the wheel creeps at each step. The duty where the creep crosses
zero is where the two motors match. This is done at two speeds: 100% (the held motor at its band
max) and 30% (the held motor 30% of the way up its band). The scanned motor's band is then set so
a 30% and a 100% command land on those matching duties.

The whole range is scanned instead of searched by halving because the AT8236 is not monotonic:
in reverse, a motor can run *faster* at a lower duty (above ~0.35 it starts tripping its
overcurrent cut-out), which fools any search that assumes less duty means slower.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any, Callable, Optional

from common.config import MODULE_NAMES, motor_band, validate_config
from robot.config_store import ConfigStore
from robot.swerve.steering_angle import SteeringAngleTracker
from tools._common import PROJECT_ROOT, confirm_wheels_off_ground, load_config, robot_program_paused

SETTLE_S = 0.35      # after each duty change, before measuring
MEASURE_S = 1.2
MAX_GAP_S = 0.03     # readings further apart than this (a bus lock-up) are not used for the rate
OK_DPS = 5.0         # creep this small counts as matched
LOW_COMMAND = 0.3
# Hardware safety for every tool that runs the motors with the wheels in the air: a measurement
# stops once its wheel has steered this far, and a sweep of rising duties stops once a wheel
# steers this fast (higher duties only go faster). Back-right reached ~1400 deg/s on 2026-12-04.
MAX_TURN_DEG = 180.0
FAST_DPS = 500.0
SCAN = {"forward": [round(0.50 + 0.02 * i, 2) for i in range(18)],    # 0.50 .. 0.84
        "reverse": [round(0.04 + 0.02 * i, 2) for i in range(24)]}    # 0.04 .. 0.50


# ------------------------------------------------------------------ pure logic (tested)

def turned_too_far(start_rad: Optional[float], angle_rad: float) -> bool:
    """True once a wheel has steered ``MAX_TURN_DEG`` from where the measurement began."""
    return start_rad is not None and abs(math.degrees(angle_rad - start_rad)) >= MAX_TURN_DEG


def creep_rate(points: list[tuple[float, float]], min_elapsed_s: float = 0.2) -> Optional[float]:
    """Steering rate in deg/s from (time, angle rad) readings, using only closely spaced pairs.

    A gap (an I2C bus locked by motor noise) could hide a whole turn, so pairs further apart
    than ``MAX_GAP_S`` are skipped rather than trusted.
    """
    turned = elapsed = 0.0
    for (t0, a0), (t1, a1) in zip(points, points[1:]):
        if 0.0 < t1 - t0 <= MAX_GAP_S:
            turned += a1 - a0
            elapsed += t1 - t0
    if elapsed < min_elapsed_s:
        return None
    return math.degrees(turned) / elapsed


def find_match(scan: list[tuple[float, Optional[float]]]) -> Optional[float]:
    """The duty where the creep really crosses zero (interpolated), or None.

    Only a crossing counts: the creep must be clearly one way on one side and clearly the other
    way on the other (more than ``OK_DPS`` each side). Zero creep on its own proves nothing, since
    a wheel whose motors are both stalled does not creep either.
    """
    good = [(d, c) for d, c in scan if c is not None and abs(c) > OK_DPS]
    for (d0, c0), (d1, c1) in zip(good, good[1:]):
        if c0 * c1 < 0:
            return round(d0 + (d1 - d0) * abs(c0) / (abs(c0) + abs(c1)), 3)
    return None


def fit_band(low_duty: float, high_duty: float, low_command: float = LOW_COMMAND) -> tuple[float, float]:
    """The (start, max) band that maps ``low_command`` to ``low_duty`` and 100% to ``high_duty``."""
    top = high_duty
    start = (low_duty - low_command * top) / (1.0 - low_command)
    start = max(0.0, min(start, top - 0.01))
    return round(start, 3), round(top, 3)


# ---------------------------------------------------------------------- hardware

class Wheel:
    """One module's two motors driven at raw duties, and its steering encoder."""

    def __init__(self, config: dict[str, Any], hardware, name: str) -> None:
        self.mc = config["modules"][name]
        self.name = name
        self.out = {k: hardware.output_for_motor(config, self.mc[k]) for k in ("motor_a", "motor_b")}
        self.encoder = hardware.encoders[self.mc["encoder"]]
        self.tracker = SteeringAngleTracker(self.mc["offset"], self.mc["invert_encoder"])

    def direction(self, key: str, roll: int) -> str:
        """Which band ("forward"/"reverse") this motor uses when the wheel rolls in direction ``roll``."""
        inverted = self.mc["invert_" + key[-1]]
        return "forward" if (roll > 0) != inverted else "reverse"

    def apply(self, duties: dict[str, float], roll: int) -> None:
        for key, duty in duties.items():
            self.out[key].set_raw(duty if self.direction(key, roll) == "forward" else -duty)

    def measure(self, duties: dict[str, float], roll: int) -> Optional[float]:
        points = []
        t0 = time.monotonic()
        while (t := time.monotonic() - t0) < SETTLE_S + MEASURE_S:
            self.apply(duties, roll)
            try:
                self.tracker.update(self.encoder.read_raw())
                if t > SETTLE_S:
                    points.append((time.monotonic(), self.tracker.angle_rad))
            except OSError:
                pass
            time.sleep(0.005)
        return creep_rate(points)

    def spin_up(self, duties: dict[str, float], roll: int, seconds: float = 0.5) -> None:
        """Ramp from rest so a stalled motor's start-up surge does not trip the H-bridge."""
        t0 = time.monotonic()
        while (f := (time.monotonic() - t0) / seconds) < 1.0:
            self.apply({k: d * f for k, d in duties.items()}, roll)
            time.sleep(0.005)

    def stop(self) -> None:
        for output in self.out.values():
            output.stop()
        time.sleep(1.0)


def scan_motor(wheel: Wheel, held: str, held_duty: float, scanned: str, roll: int,
               log: Callable[[str], None]) -> list[tuple[float, Optional[float]]]:
    duties = SCAN[wheel.direction(scanned, roll)]
    wheel.spin_up({held: held_duty, scanned: duties[0]}, roll)
    scan = []
    for duty in duties:
        scan.append((duty, wheel.measure({held: held_duty, scanned: duty}, roll)))
    wheel.stop()
    log("      " + " ".join(f"{d:.2f}:{'?' if c is None else f'{c:+.0f}'}" for d, c in scan))
    return scan


def tune_direction(config: dict[str, Any], wheel: Wheel, roll: int,
                   log: Callable[[str], None]) -> dict[str, dict[str, list[float]]]:
    """Find the band for one motor that matches its partner when the wheel rolls in ``roll``."""
    label = "forward roll" if roll > 0 else "reverse roll"
    for held, scanned in (("motor_a", "motor_b"), ("motor_b", "motor_a")):
        held_id, scanned_id = wheel.mc[held], wheel.mc[scanned]
        start, top = motor_band(config, held_id, wheel.direction(held, roll))
        matches = []
        for command in (1.0, LOW_COMMAND):
            held_duty = round(start + command * (top - start), 3)
            log(f"{wheel.name} {label}: {held_id} held at {held_duty:.2f}, scanning {scanned_id} "
                f"({wheel.direction(scanned, roll)})")
            scan = scan_motor(wheel, held, held_duty, scanned, roll, log)
            match = find_match(scan)
            if match is None:
                signs = {c > 0 for d, c in scan if c is not None and abs(c) > OK_DPS}
                why = ("the creep never changed direction: the scanned motor can't catch up with or fall "
                       "behind the held one" if signs else "the wheel never creeped: the motors may be stalled")
                log(f"   no match for {scanned_id} at {command:.0%}: {why}")
                break
            matches.append(match)
        if len(matches) == 2:
            band = fit_band(low_duty=matches[1], high_duty=matches[0])
            log(f"   {scanned_id} {wheel.direction(scanned, roll)} band -> {band[0]:.3f}-{band[1]:.3f}")
            return {scanned_id: {wheel.direction(scanned, roll): list(band)}}
    log(f"   {wheel.name} {label}: could not match the two motors")
    return {}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("modules", nargs="*", choices=MODULE_NAMES, help="wheels to tune (default: all)")
    parser.add_argument("--apply", action="store_true", help="write the new bands to robot_config.json")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    parser.add_argument("--out", type=Path, default=Path.home() / "tune_wheels.json")
    args = parser.parse_args()
    from robot.hardware import open_hardware

    config = load_config()
    if not args.yes:
        confirm_wheels_off_ground()
    log = lambda text: print(text, flush=True)
    found: dict[str, dict[str, list[float]]] = {}
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        try:
            for name in args.modules or MODULE_NAMES:
                wheel = Wheel(config, hardware, name)
                for roll in (1, -1):
                    for motor, bands in tune_direction(config, wheel, roll, log).items():
                        found.setdefault(motor, {}).update(bands)
        finally:
            hardware.stop_all()
            hardware.close()
        args.out.write_text(json.dumps(found, indent=2))
        log(f"suggested motor_bands: {json.dumps(found)} (saved to {args.out})")
        if args.apply and found:
            store = ConfigStore(PROJECT_ROOT / "robot_config.json")
            config = store.load()
            for motor, bands in found.items():
                config.setdefault("motor_bands", {}).setdefault(motor, {}).update(bands)
            errors = validate_config(config)
            if errors:
                log("not applied: " + "; ".join(errors))
            else:
                store.save(config)
                log("applied to robot_config.json")


if __name__ == "__main__":
    main()
