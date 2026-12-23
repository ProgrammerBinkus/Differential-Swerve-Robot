"""Find out why a motor doesn't respond in one direction (M6 by default), and what fixes it.

    python -m tools.direction_check                     # M6 and its partner M7, at 20 kHz, 1 kHz and 200 Hz
    python -m tools.direction_check M6 --freqs 20000    # quicker: M6 only, the robot's own frequency
    python -m tools.direction_check M8 M1 --out ~/m8.json

Wheels must be off the ground. The robot program is paused while this runs, and the Pi's
robot_config.json is never changed: the tool only prints what to set.

For each motor, PWM frequency and direction, the motor starts from rest at a row of duties, one
at a time, while its partner in the module is braked. With the partner held, every turn of the
motor turns the steering, so the steering encoder measures this one motor's speed. (With the
partner coasting instead, one motor mostly spins its partner round, which is why single-motor
tests misled us on Nov 26-27.) At each duty it records:

* the steering speed: does the motor move from rest, and how fast
* how often the encoder had no reading: M6 and M8's electrical noise

From that it reports, per direction, where the motor starts moving, where it is fastest, and
where it fades (past that the H-bridge's 4.2 A cut-out trips and it hums). It then checks the
robot's power band for that motor and direction against them, which is the usual reason a motor
"does nothing" one way: a band that starts below where the motor moves leaves small commands dead.

Why several frequencies: forward on these boards coasts between PWM pulses (fast decay), so at
20 kHz the current never builds and forward needs far more duty than reverse. At a few hundred
Hz each pulse lasts longer than the motor's current takes to build, so forward may come close
to reverse. If it does, a lower ``pwm_frequency_hz`` evens the two directions out for free.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from common.config import MOTOR_IDS, module_of_motor, motor_band
from robot.swerve.steering_angle import SteeringAngleTracker
from tools.tune_wheels import FAST_DPS, creep_rate, turned_too_far

# Capped below the board's worst stall currents (2026-12-04: the boards were overheating). Every
# motor's band tops out under these, so nothing useful is lost.
SCAN = {"forward": [round(0.30 + 0.05 * i, 2) for i in range(12)],    # 0.30 .. 0.85
        "reverse": [round(0.04 + 0.04 * i, 2) for i in range(11)]}    # 0.04 .. 0.44
SPIN_UP_S = 0.2     # ramp from rest to each duty, like the robot's soft start
SETTLE_S = 0.3
MEASURE_S = 0.6
REST_S = 1.0        # between duties: every duty starts from a standstill, and the board cools
STEP_S = 0.005
MIN_DPS = 15.0      # slower than this counts as not moving
FADE = 0.5          # past its fastest, a motor below this share of its top speed has faded (tripping)


# ------------------------------------------------------------------ pure logic (tested)

@dataclass
class Point:
    duty: float
    dps: Optional[float]     # steering speed, signed; None when the encoder gave too few readings
    dropout: float           # share of readings that failed


def analyze(points: list[Point]) -> dict[str, Any]:
    """Where a motor starts moving, where it is fastest, where it fades, and how noisy it was.

    "start" is the first duty from which the motor keeps moving at the next duty too, so one
    lucky twitch doesn't count. "fades" is the first duty past the fastest where the speed drops
    below ``FADE`` of the top: the H-bridge tripping.
    """
    speeds = [(p.duty, abs(p.dps) if p.dps is not None else None) for p in points]
    moving = [s is not None and s >= MIN_DPS for _, s in speeds]
    start = None
    for i, (duty, _) in enumerate(speeds):
        if moving[i] and (i + 1 == len(speeds) or moving[i + 1]):
            start = duty
            break
    dropout = round(sum(p.dropout for p in points) / len(points), 2) if points else 0.0
    if start is None:
        return {"start": None, "peak_duty": None, "peak_dps": None, "fades": None,
                "sign": 0, "dropout": dropout}
    known = [(d, s) for d, s in speeds if s is not None]
    peak_duty, peak = max(known, key=lambda item: item[1])
    fades = next((d for d, s in known if d > peak_duty and s < FADE * peak), None)
    signs = [math.copysign(1, p.dps) for p in points if p.dps is not None and abs(p.dps) >= MIN_DPS]
    sign = 1 if sum(signs) > 0 else -1
    return {"start": start, "peak_duty": peak_duty, "peak_dps": round(peak), "fades": fades,
            "sign": sign, "dropout": dropout}


def band_advice(motor: str, direction: str, result: dict[str, Any], band: tuple[float, float],
                step: float) -> list[str]:
    """What is wrong with the robot's power band for this motor and direction, in plain words."""
    lo, hi = band
    if result["start"] is None:
        return [f"{motor} never moved {direction} at any duty. Not a tuning problem: check its two input "
                f"wires (docs/orange-pi.md, 'When the motors don't move'), then the motor's own leads."]
    start, peak, fades = result["start"], result["peak_duty"], result["fades"]
    notes = []
    if lo < start - step / 2:
        dead = (start - lo) / (hi - lo) if hi > lo else 1.0
        notes.append(f"Band starts at {lo:.2f} but {motor} only moves {direction} from {start:.2f}: "
                     f"commands below about {min(dead, 1.0):.0%} do nothing.")
    if hi < start:
        notes.append(f"Band tops out at {hi:.2f}, below where {motor} moves at all: it can never move {direction}.")
    if fades is not None and hi >= fades:
        notes.append(f"Band goes up to {hi:.2f}, past where {motor} fades ({fades:.2f}): big commands trip and hum.")
    if not notes:
        notes.append(f"Band {lo:.2f}-{hi:.2f} fits: {motor} moves {direction} from {start:.2f}.")
    if result["dropout"] >= 0.2:
        notes.append(f"Running {direction}, {motor}'s electrical noise blanked {result['dropout']:.0%} of the "
                     f"encoder readings: the robot can't steer this wheel while it can't see it.")
    return notes


def suggested_band(result: dict[str, Any], step: float) -> Optional[tuple[float, float]]:
    """A band from just under where the motor starts to its fastest duty (short of any fade)."""
    if result["start"] is None:
        return None
    lo = round(max(0.0, result["start"] - step / 2), 3)
    hi = result["peak_duty"]
    if result["fades"] is not None:
        hi = min(hi, round(result["fades"] - step, 3))
    return lo, max(hi, round(lo + 0.01, 3))


def direction_wire_verdict(motor: str, forward: dict[str, Any], reverse: dict[str, Any]) -> Optional[str]:
    """Forward and reverse turning the motor the same way means its direction input never switches."""
    if forward["start"] is None or reverse["start"] is None or forward["sign"] != reverse["sign"]:
        return None
    return (f"{motor} turns the SAME way for forward and reverse: its direction input (IN2) isn't switching. "
            f"Check that wire and its header pin (the driver station's Wiring tab) with the multimeter: about 0 V while the "
            f"Motors tab runs {motor} forward, about 3.3 V in reverse.")


def frequency_verdict(by_freq: dict[float, dict[str, dict[str, Any]]]) -> str:
    """Which PWM frequency treats forward and reverse most alike (both moving, closest top speeds)."""
    best, best_gap, gaps = None, None, []
    for freq, result in by_freq.items():
        f, r = result["forward"], result["reverse"]
        if f["start"] is None or r["start"] is None:
            continue
        gap = abs(f["peak_dps"] - r["peak_dps"]) / max(f["peak_dps"], r["peak_dps"])
        gaps.append(gap)
        if best_gap is None or gap < best_gap:
            best, best_gap = freq, gap
    if best is None:
        return "No frequency got the motor moving both ways."
    if len(gaps) > 1 and max(gaps) - min(gaps) < 0.1:
        return "The PWM frequency made little difference to forward against reverse: keep the robot's."
    return (f"{best:g} Hz evens out the two directions best (top speeds {best_gap:.0%} apart). "
            f"Try pwm_frequency_hz {best:g} on the whole robot and re-run steer_speed.")


# ---------------------------------------------------------------------- hardware

class Clock:
    """Real time on the robot; on the simulator, time advances only as the plant is stepped."""

    def __init__(self, hardware) -> None:
        self.hardware = hardware
        self.sim_time = 0.0

    def now(self) -> float:
        return self.sim_time if self.hardware.simulated else time.monotonic()

    def wait(self, seconds: float) -> None:
        if self.hardware.simulated:
            self.hardware.step(seconds)
            self.sim_time += seconds
        else:
            time.sleep(seconds)


def measure(config: dict[str, Any], hardware, clock: Clock, motor: str, duty: float) -> Point:
    """Run ``motor`` from rest at signed ``duty`` with its partner braked; the steering speed it gives."""
    name, slot = module_of_motor(config, motor)
    module = config["modules"][name]
    out = hardware.output_for_motor(config, motor)
    partner = hardware.output_for_motor(config, module["motor_b" if slot == "a" else "motor_a"])
    encoder = hardware.encoders[module["encoder"]]
    tracker = SteeringAngleTracker(module["offset"], module["invert_encoder"])
    points: list[tuple[float, float]] = []
    every: list[tuple[float, float]] = []      # all readings, for the rate if the wheel turns too far
    start = None
    stopped_early = False
    reads = fails = 0
    t0 = clock.now()
    try:
        while (t := clock.now() - t0) < SPIN_UP_S + SETTLE_S + MEASURE_S:
            partner.brake()
            out.set_raw(duty * min(1.0, t / SPIN_UP_S))
            reads += 1
            try:
                tracker.update(encoder.read_raw())
                if start is None:
                    start = tracker.angle_rad
                every.append((clock.now(), tracker.angle_rad))
                if t > SPIN_UP_S + SETTLE_S:
                    points.append((clock.now(), tracker.angle_rad))
                if turned_too_far(start, tracker.angle_rad):
                    stopped_early = True
                    break
            except OSError:
                fails += 1
            clock.wait(STEP_S)
    finally:
        out.stop()
        partner.stop()
    clock.wait(REST_S)
    rate = creep_rate(points)
    if stopped_early and rate is None:
        rate = creep_rate(every, min_elapsed_s=0.03)
    return Point(duty, rate, fails / max(1, reads))


def sweep(config: dict[str, Any], hardware, clock: Clock, motor: str, direction: str,
          log: Callable[[str], None]) -> list[Point]:
    """Every duty in the scan for one direction; stops early once the motor has clearly faded."""
    sign = 1.0 if direction == "forward" else -1.0
    points: list[Point] = []
    for duty in SCAN[direction]:
        point = measure(config, hardware, clock, motor, sign * duty)
        point.duty = duty
        points.append(point)
        log(f"      {duty:.2f}: {'  ?' if point.dps is None else f'{point.dps:+6.0f}'} deg/s"
            f"{f'   ({point.dropout:.0%} no reading)' if point.dropout >= 0.05 else ''}")
        result = analyze(points)
        if result["fades"] is not None and points[-1].duty >= result["fades"] + 0.05:
            log("      (faded: stopping this direction early)")
            break
        if point.dps is not None and abs(point.dps) >= FAST_DPS:
            log(f"      (over {FAST_DPS:.0f} deg/s: stopping this direction to spare the hardware)")
            break
    return points


def run(config: dict[str, Any], motors: list[str], freqs: list[float], open_hw: Callable[[dict[str, Any]], Any],
        log: Callable[[str], None] = print) -> dict[str, Any]:
    """The whole check; returns everything measured and concluded, keyed by motor."""
    report: dict[str, Any] = {}
    for motor in motors:
        report[motor] = {"by_freq": {}, "advice": [], "suggested": {}}
    for freq in freqs:
        cfg = copy.deepcopy(config)
        cfg["pwm_frequency_hz"] = freq
        hardware = open_hw(cfg)
        clock = Clock(hardware)
        try:
            for motor in motors:
                report[motor]["by_freq"][freq] = {}
                for direction in ("forward", "reverse"):
                    log(f"{motor} {direction} at {freq:g} Hz:")
                    points = sweep(cfg, hardware, clock, motor, direction, log)
                    result = analyze(points)
                    result["points"] = [[p.duty, None if p.dps is None else round(p.dps), round(p.dropout, 2)]
                                        for p in points]
                    report[motor]["by_freq"][freq][direction] = result
        finally:
            hardware.stop_all()
            hardware.close()
    base_freq = config["pwm_frequency_hz"]
    for motor in motors:
        entry = report[motor]
        at_robot = entry["by_freq"].get(base_freq) or entry["by_freq"][freqs[0]]
        for direction in ("forward", "reverse"):
            step = SCAN[direction][1] - SCAN[direction][0]
            result = at_robot[direction]
            entry["advice"] += band_advice(motor, direction, result, motor_band(config, motor, direction), step)
            entry["suggested"][direction] = suggested_band(result, step)
        wire = direction_wire_verdict(motor, at_robot["forward"], at_robot["reverse"])
        if wire:
            entry["advice"].insert(0, wire)
        if len(freqs) > 1:
            entry["advice"].append(frequency_verdict(entry["by_freq"]))
    return report


def print_report(report: dict[str, Any], log: Callable[[str], None] = print) -> None:
    for motor, entry in report.items():
        log(f"\n=== {motor}")
        log(f"{'':>10}{'direction':>10}{'moves from':>12}{'fastest at':>12}{'top deg/s':>11}{'fades at':>10}{'no reading':>12}")
        for freq, result in entry["by_freq"].items():
            for direction, r in result.items():
                cell = (lambda v, f="{:.2f}": "-" if v is None else f.format(v))
                log(f"{freq:>8g} Hz{direction:>10}{cell(r['start']):>12}{cell(r['peak_duty']):>12}"
                    f"{cell(r['peak_dps'], '{}'):>11}{cell(r['fades']):>10}{r['dropout']:>12.0%}")
        for note in entry["advice"]:
            log(f" - {note}")
        for direction, band in entry["suggested"].items():
            if band:
                log(f" - Suggested {direction} band at the robot's frequency: {band[0]:.2f}-{band[1]:.2f}")


def main() -> None:
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("motors", nargs="*", default=["M6", "M7"], choices=MOTOR_IDS,
                        help="motors to check (default: M6 and its partner M7)")
    parser.add_argument("--freqs", default="20000,1000,200", help="PWM frequencies to try, in Hz")
    parser.add_argument("--sim", action="store_true", help="run on the Real-motor sim instead (a dry run)")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    parser.add_argument("--out", type=Path, default=Path.home() / "direction_check.json")
    args = parser.parse_args()
    from robot.hardware import open_hardware

    if args.sim:
        from robot.hardware.sim_profile import robot_like_config
        config = robot_like_config()
    else:
        config = load_config()
    for motor in args.motors:
        if module_of_motor(config, motor) is None:
            parser.error(f"{motor} isn't in any module in the robot's settings")
    freqs = [float(f) for f in args.freqs.split(",")]

    def open_hw(cfg: dict[str, Any]):
        hardware = open_hardware(cfg, simulate=args.sim, realistic=args.sim)
        hardware.apply_tuning(cfg)
        return hardware

    if args.sim:
        report = run(config, args.motors, freqs, open_hw)
    else:
        if not args.yes:
            confirm_wheels_off_ground()
        with robot_program_paused():
            report = run(config, args.motors, freqs, open_hw)
    print_report(report)
    args.out.write_text(json.dumps(report, indent=2, default=str))
    print(f"\nsaved to {args.out}")


if __name__ == "__main__":
    main()
