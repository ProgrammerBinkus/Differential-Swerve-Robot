"""Score the steering on the real robot: the simulator scorer's course, wheels off the ground.

    python -m tools.real_steering                                  # the robot's own settings
    python -m tools.real_steering steer_limit=1 course_keeping=50  # tuning changes for this run only
    python -m tools.real_steering rev_start=0.25 rev_top=0.37      # every motor's band, this run only
    python -m tools.real_steering --steer-only                     # aim the wheels, never roll them
    python -m tools.real_steering --trace fr.csv                   # also record every loop to a file

Drives ``tools.sim_steering.COURSE`` (9 moves of 1.5 s: forward, left, back-right, ... a spin, slow
driving) through the robot's own drivetrain code at 200 Hz and prints, per move and wheel, the settle
time (s until within 3 deg for good; 1.50 = never) and the average error over the move's last 0.5 s.
Nothing is saved. Runs vary a lot from one to the next on this robot: compare settings over several
runs (``tools.ab_course`` does that).

``--steer-only`` turns the wheels to the same angles without rolling them, so it is safe with the
robot on the floor: it measures steering against the tires' grip. ``--trace`` writes, every loop, each
wheel's angle, target, drive, steer, both motors' power and whether the reading was stale.
"""

from __future__ import annotations

import argparse
import csv
import statistics
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from common.config import MODULE_NAMES, MOTOR_IDS, motor_band
from robot.swerve.drivetrain import Drivetrain
from robot.swerve.mixing import RateLimiter
from tools.sim_steering import COURSE, DT, _score

MOVES = ["fwd", "left", "back-right", "fwd-right", "right", "fwd-left", "spin", "slow", "back"]
BAND_KEYS = {"fwd_start": ("forward", 0), "fwd_top": ("forward", 1), "rev_start": ("reverse", 0),
             "rev_top": ("reverse", 1)}
TRACE_FIELDS = ["angle", "target", "drive", "steer", "a", "b", "stale"]


@dataclass
class CourseResult:
    """One course run: per wheel, the per-move scores and what went wrong along the way."""

    scores: dict[str, list[dict[str, float]]]
    stalls: dict[str, int] = field(default_factory=dict)
    stuck: dict[str, bool] = field(default_factory=dict)      # the stuck-sensor check fired
    faults: dict[str, bool] = field(default_factory=dict)     # the encoder stopped answering
    raw_span: dict[str, int] = field(default_factory=dict)    # how far the raw reading moved (0 = frozen)
    timeouts: dict[str, int] = field(default_factory=dict)    # moves that never settled
    dropouts: dict[str, int] = field(default_factory=dict)

    def average(self, name: str) -> Optional[float]:
        rows = self.scores.get(name) or []
        return statistics.fmean(s["error_deg"] for s in rows) if rows else None

    def settle(self, name: str) -> Optional[float]:
        rows = self.scores.get(name) or []
        return statistics.fmean(s["settle_s"] for s in rows) if rows else None

    def frozen(self) -> list[str]:
        """Wheels whose reading never changed in the whole run: a stuck sensor chip (or no data)."""
        return [name for name, span in self.raw_span.items() if span == 0]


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


def run(config: dict[str, Any], hardware, log: Callable[[str], None] = print, *, steer_only: bool = False,
        trace_path: Optional[str] = None, skip: tuple[str, ...] = (), sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.monotonic) -> CourseResult:
    """One course run. Wheels named in ``skip`` keep their motors off the whole time (scored as no data)."""
    drivetrain = Drivetrain.from_config(hardware, config)
    drivetrain.apply_tuning(config["tuning"])
    for m in drivetrain.modules:
        if m.name in skip:
            m.output = lambda _drive, _steer, m=m: m.stop()     # type: ignore[method-assign]
    limiters = [RateLimiter(config["tuning"]["accel_limit"]) for _ in range(3)]
    modules = drivetrain.modules
    result = CourseResult({m.name: [] for m in modules})
    raw_range: dict[str, list[int]] = {}
    trace_file = open(trace_path, "w", newline="") if trace_path else None
    writer = csv.writer(trace_file) if trace_file else None
    if writer:
        writer.writerow(["t", "move"] + [f"{m.name}_{f}" for m in modules for f in TRACE_FIELDS])
    try:
        drivetrain.read_sensors()
        drivetrain.hold_current_angles()
        log("move        " + "".join(f"{m.name:>16s}" for m in modules) + "     (settle s / error deg)"
            + ("  steering only" if steer_only else ""))
        t_run = 0.0
        for label, (vx, vy, omega, seconds) in zip(MOVES, COURSE):
            history: dict[str, list[tuple[float, float, float]]] = {m.name: [] for m in modules}
            steps = int(seconds / DT)
            t0 = now()
            for step in range(steps):
                drivetrain.read_sensors()
                drivetrain.drive(*(lim.calculate(v, DT) for lim, v in zip(limiters, (vx, vy, omega))),
                                 steer_only=steer_only)
                for m in modules:
                    if m.raw is not None:
                        lo_hi = raw_range.setdefault(m.name, [m.raw, m.raw])
                        lo_hi[0], lo_hi[1] = min(lo_hi[0], m.raw), max(lo_hi[1], m.raw)
                    if m.target_rad is not None and m.ready and m.name not in skip:
                        history[m.name].append((step * DT, m.angle_rad, m.target_rad))
                if writer:
                    writer.writerow([round(t_run + step * DT, 3), label] + [v for m in modules for v in m.trace_row()])
                sleep(max(0.0, t0 + (step + 1) * DT - now()))
            t_run += steps * DT
            cells = []
            for m in modules:
                rows = history[m.name]
                if len(rows) < 20:
                    cells.append(f"{'no data':>16s}")
                    continue
                score = _score(rows, seconds)
                result.scores[m.name].append(score)
                result.timeouts[m.name] = result.timeouts.get(m.name, 0) + (score["settle_s"] >= seconds - 1e-6)
                cells.append(f"{score['settle_s']:>9.2f} / {score['error_deg']:4.0f}")
            log(f"{label:12s}" + "".join(cells))
        log("average     " + "".join(
            f"{result.settle(n):>9.2f} / {result.average(n):4.0f}" if result.scores[n] else f"{'-':>16s}"
            for n in result.scores))
        log("stall cut-offs: " + ", ".join(f"{m.name} {m.stalls}" for m in modules))
    finally:
        drivetrain.stop()
        if trace_file:
            trace_file.close()
    for m in modules:
        result.stalls[m.name] = m.stalls
        result.stuck[m.name] = m.sensor_stuck
        result.faults[m.name] = m.fault
        result.dropouts[m.name] = m.dropouts
        if m.name not in skip:      # a skipped wheel never moves, so its reading says nothing
            lo, hi = raw_range.get(m.name, (0, 0))
            result.raw_span[m.name] = hi - lo
    for name in result.frozen():
        log(f"WARNING: {name}'s reading never changed in the whole run: its sensor chip may be stuck "
            "(see tools.preflight)")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("overrides", nargs="*", help="key=value: a tuning key, or fwd_start/fwd_top/rev_start/rev_top")
    parser.add_argument("--steer-only", action="store_true", help="aim the wheels without rolling them")
    parser.add_argument("--trace", help="write every loop to this CSV file")
    parser.add_argument("--skip", nargs="*", default=[], choices=MODULE_NAMES, help="wheels to leave unpowered")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from robot.hardware import open_hardware
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused

    config = load_config()
    apply_overrides(config, args.overrides)
    if not args.yes and not args.steer_only:
        confirm_wheels_off_ground()
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        hardware.apply_tuning(config)
        try:
            run(config, hardware, steer_only=args.steer_only, trace_path=args.trace, skip=tuple(args.skip))
        finally:
            hardware.stop_all()
            hardware.close()


if __name__ == "__main__":
    main()
