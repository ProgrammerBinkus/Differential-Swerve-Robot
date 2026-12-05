"""Compare steering settings fairly: the course run for each setting in turn, several rounds, interleaved.

    python -m tools.ab_course "" "steer_ki=2 steer_izone_deg=40"            # saved vs one change, 5 rounds
    python -m tools.ab_course --rounds 3 "" "steer_kp_rolling=1.5" "twist_learn_rate=1"
    python -m tools.ab_course --steer-only ""                                # on the floor, no rolling

Each setting is a space-separated list of ``key=value`` changes (as ``tools.real_steering`` takes);
"" means the saved settings. The order is A B C A B C ..., so a battery running down or motors warming
up affects every setting alike. Runs vary a lot on this robot, so judge by the mean over the rounds
and look at the spread (sd) too: a difference smaller than the spread is noise.

It stops on its own if a wheel's sensor sticks (its reading never changes in a run, or the robot's
stuck-sensor check fires): then run ``tools.preflight``. A brief encoder dropout is only reported.
``--trace-dir`` keeps a trace of every run. Nothing is saved to the robot's settings.
"""

from __future__ import annotations

import argparse
import copy
import os
import statistics
import time
from typing import Any, Callable, Optional

from common.config import MODULE_NAMES
from tools.real_steering import CourseResult, apply_overrides, run

REST_S = 3.0


def label_of(variant: str) -> str:
    return variant.strip() or "saved"


def stop_reason(result: CourseResult) -> Optional[str]:
    """Why the comparison must stop after this run, or None to go on.

    An encoder that stops answering for a moment (the Pi's ~0.5-1 s I2C bus recovery) disables its
    module until it answers again, so that alone doesn't stop the comparison; a stuck reading does.
    """
    for name in MODULE_NAMES:
        if result.stuck.get(name):
            return f"{name}'s stuck-sensor check fired"
    frozen = result.frozen()
    if frozen:
        return f"{', '.join(frozen)}: reading never changed in the whole run (sensor chip stuck?)"
    return None


def _mean_sd(values: list[float]) -> str:
    if not values:
        return "-"
    if len(values) == 1:
        return f"{values[0]:.1f}"
    return f"{statistics.fmean(values):.1f}±{statistics.stdev(values):.1f}"


def summary(results: dict[str, list[CourseResult]]) -> list[str]:
    """The comparison table: per setting, each wheel's mean ± sd error over the rounds, and more."""
    lines = [f"{'setting':34s}" + "".join(f"{n:>11s}" for n in MODULE_NAMES)
             + f"{'all':>11s}{'settle s':>10s}{'no-settle':>11s}{'stalls':>8s}{'runs':>6s}"]
    for variant, runs in results.items():
        cells = []
        overall = []
        for name in MODULE_NAMES:
            values = [a for a in (r.average(name) for r in runs) if a is not None]
            cells.append(f"{_mean_sd(values):>11s}")
        for r in runs:
            per_wheel = [a for a in (r.average(n) for n in MODULE_NAMES) if a is not None]
            if per_wheel:
                overall.append(statistics.fmean(per_wheel))
        settles = [s for r in runs for s in (r.settle(n) for n in MODULE_NAMES) if s is not None]
        timeouts = sum(sum(r.timeouts.values()) for r in runs)
        moves = sum(len(v) for r in runs for v in r.scores.values())
        stalls = sum(sum(r.stalls.values()) for r in runs)
        lines.append(f"{label_of(variant)[:34]:34s}" + "".join(cells) + f"{_mean_sd(overall):>11s}"
                     + f"{(statistics.fmean(settles) if settles else 0.0):>10.2f}"
                     + f"{f'{timeouts}/{moves}':>11s}{stalls:>8d}{len(runs):>6d}")
    lines.append("error = average degrees off over each move's last 0.5 s (mean±sd over runs); "
                 "no-settle = moves that never got within 3 deg")
    return lines


def compare(base: dict[str, Any], hardware, variants: list[str], rounds: int, *, steer_only: bool = False,
            trace_dir: Optional[str] = None, skip: tuple[str, ...] = (), log: Callable[[str], None] = print,
            course: Callable[..., CourseResult] = run, sleep: Callable[[float], None] = time.sleep,
            rest_s: float = REST_S) -> dict[str, list[CourseResult]]:
    results: dict[str, list[CourseResult]] = {v: [] for v in variants}
    for round_no in range(1, rounds + 1):
        for index, variant in enumerate(variants):
            config = copy.deepcopy(base)
            apply_overrides(config, variant.split())
            hardware.apply_tuning(config)
            trace = os.path.join(trace_dir, f"r{round_no}-v{index + 1}.csv") if trace_dir else None
            result = course(config, hardware, log=lambda _line: None, steer_only=steer_only, trace_path=trace,
                            skip=skip)
            results[variant].append(result)
            averages = "  ".join(f"{n} {result.average(n):3.0f}" if result.average(n) is not None else f"{n}   -"
                                 for n in MODULE_NAMES)
            stalls = sum(result.stalls.values())
            faults = [n for n in MODULE_NAMES if result.faults.get(n)]
            log(f"round {round_no} {label_of(variant)[:30]:30s} {averages}" + (f"   stalls {stalls}" if stalls else "")
                + (f"   encoder dropout: {', '.join(faults)}" if faults else ""))
            reason = stop_reason(result)
            if reason:
                log(f"STOPPED: {reason}. Run tools.preflight before going on.")
                return results
            sleep(rest_s)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("variants", nargs="+", help='settings to compare, e.g. "" "steer_ki=2 steer_izone_deg=40"')
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--steer-only", action="store_true", help="aim the wheels without rolling them")
    parser.add_argument("--trace-dir", help="keep a trace of every run in this folder")
    parser.add_argument("--skip", nargs="*", default=[], choices=MODULE_NAMES, help="wheels to leave unpowered")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from robot.hardware import open_hardware
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused
    from tools.preflight import battery_minutes, battery_verdict

    config = load_config()
    for variant in args.variants:
        apply_overrides(copy.deepcopy(config), variant.split())     # reject a typo before anything moves
    if args.trace_dir:
        os.makedirs(args.trace_dir, exist_ok=True)
    if not args.yes and not args.steer_only:
        confirm_wheels_off_ground()
    with robot_program_paused():
        hardware = open_hardware(config, simulate=False)
        try:
            results = compare(config, hardware, args.variants, args.rounds, steer_only=args.steer_only,
                              trace_dir=args.trace_dir, skip=tuple(args.skip))
        finally:
            hardware.stop_all()
            hardware.close()
    print()
    for line in summary(results):
        print(line)
    print(battery_verdict(battery_minutes())[1])


if __name__ == "__main__":
    main()
