"""Find how slowly a wheel can steer: try PWM frequencies and burst mode, and measure the speeds.

    python -m tools.slow_steer FL                          # 20 kHz, 2 kHz, 500, 200 and 100 Hz
    python -m tools.slow_steer FL --freqs 20000,1000 --burst 0.15,40
    python -m tools.slow_steer FL BR --out ~/slow.json

Wheels must be off the ground. The robot program is paused while this runs, and the Pi's
robot_config.json is never changed: the frequency and burst settings only last for the test.

For each PWM frequency, the wheel steers at a row of small commands (both motors together,
exactly as when driving, so the power bands and soft start apply), first one way and then the
other, and the encoder gives the steering speed. A good setting has:

* a slow smallest speed: the wheel turns at the smallest command, but slowly
* speeds that rise steadily with the command (no jumps, no slowing down at bigger commands)

Why frequency might matter: at 20 kHz each pulse is too short for the motor current to build,
so a motor needs a lot of duty before it moves at all, and then it moves fast. At a few hundred
Hz each pulse is a real kick. The AT8236 (a copy of TI's DRV8870) accepts 0-100 kHz.
"""

from __future__ import annotations

import argparse
import copy
import json
import time
from pathlib import Path
from typing import Any, Optional

from common.config import MODULE_NAMES
from robot.swerve.mixing import mix
from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused
from tools.tune_wheels import Wheel, creep_rate

COMMANDS = (0.03, 0.05, 0.08, 0.12, 0.18, 0.25, 0.35)
SETTLE_S, MEASURE_S = 0.5, 0.8
MIN_DPS = 5.0     # slower than this counts as not moving


def measure(config: dict[str, Any], hardware, name: str, steer: float) -> Optional[float]:
    wheel = Wheel(config, hardware, name)
    mc = wheel.mc
    a, b = mix(0.0, steer)
    points, t0 = [], time.monotonic()
    while (t := time.monotonic() - t0) < SETTLE_S + MEASURE_S:
        wheel.out["motor_a"].set(-a if mc["invert_a"] else a)
        wheel.out["motor_b"].set(-b if mc["invert_b"] else b)
        try:
            wheel.tracker.update(wheel.encoder.read_raw())
            if t > SETTLE_S:
                points.append((time.monotonic(), wheel.tracker.angle_rad))
        except OSError:
            pass
        time.sleep(0.005)
    wheel.stop()
    time.sleep(0.3)   # let the wheel stop before the next command
    return creep_rate(points)


def summarize(rates: dict[float, Optional[float]]) -> dict[str, Any]:
    """The smallest command that moves, its speed, and whether speed rises steadily with command."""
    moving = [(c, abs(r)) for c, r in sorted(rates.items()) if r is not None and abs(r) >= MIN_DPS]
    if not moving:
        return {"first_command": None, "slowest_dps": None, "steady": False}
    speeds = [s for _, s in moving]
    steady = all(later >= 0.8 * earlier for earlier, later in zip(speeds, speeds[1:]))
    return {"first_command": moving[0][0], "slowest_dps": round(min(speeds)), "steady": steady}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("wheels", nargs="+", choices=MODULE_NAMES)
    parser.add_argument("--freqs", default="20000,2000,500,200,100", help="PWM frequencies to try, in Hz")
    parser.add_argument("--burst", default="0,40",
                        help="burst mode as BELOW,PERIOD_MS (default 0,40: off). Try 0.15,40")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    parser.add_argument("--out", type=Path, default=Path.home() / "slow_steer.json")
    args = parser.parse_args()
    from robot.hardware import open_hardware

    base = load_config()
    freqs = [float(f) for f in args.freqs.split(",")]
    burst_below, burst_ms = (float(x) for x in args.burst.split(","))
    if not args.yes:
        confirm_wheels_off_ground()
    results: dict[str, Any] = {}
    with robot_program_paused():
        for freq in freqs:
            config = copy.deepcopy(base)
            config["pwm_frequency_hz"] = freq
            config["tuning"]["burst_below"] = burst_below
            config["tuning"]["burst_period_ms"] = burst_ms
            hardware = open_hardware(config, simulate=False)
            hardware.apply_tuning(config)
            try:
                for name in args.wheels:
                    for sign in (1, -1):
                        rates = {c: measure(config, hardware, name, sign * c) for c in COMMANDS}
                        summary = summarize(rates)
                        key = f"{name} {'+' if sign > 0 else '-'} {freq:g} Hz"
                        results[key] = {"rates": {str(c): (None if r is None else round(r)) for c, r in rates.items()},
                                        **summary}
                        row = "  ".join(f"{c:.2f}:{'?' if r is None else f'{r:+.0f}'}" for c, r in rates.items())
                        verdict = ("never moved" if summary["first_command"] is None else
                                   f"moves from {summary['first_command']:.2f} at {summary['slowest_dps']} deg/s, "
                                   f"{'steady' if summary['steady'] else 'UNEVEN'}")
                        print(f"{key:>16}: {row}\n{'':>18}{verdict}", flush=True)
            finally:
                hardware.stop_all()
                hardware.close()
    args.out.write_text(json.dumps(results, indent=2))
    print(f"saved to {args.out}")


if __name__ == "__main__":
    main()
