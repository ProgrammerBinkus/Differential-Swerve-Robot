"""Whole-module test: both motors of one wheel together, drive and steer, and say what the wheel should do.

    venv/bin/python tools/module_test.py                    # back-left module (M1 + M8)
    venv/bin/python tools/module_test.py FL --fwd 85 --rev 60 --seconds 4

Wheels off the ground. Battery on only after the Pi has finished booting. Ctrl+C stops everything.

Each step drives both motors of the module at once, ramping up together:

    step            motor A    motor B    FL / BL wheel        FR / BR wheel
    DRIVE FORWARD   forward    forward    rolls forward        rolls back
    DRIVE BACK      reverse    reverse    rolls back           rolls forward
    STEER 1         forward    reverse    turns CCW            turns CW
    STEER 2         reverse    forward    turns CW             turns CCW

(From the single-motor checks: on FL/BL, motor A forward = roll forward + CCW and motor B forward = roll
forward + CW, so together they add up to a pure roll or a pure turn. FR/BR are mirrored.)

Forward and reverse aren't equally strong on these boards (see motor_testbed.py): forward coasts between
pulses, reverse brakes. So in the steer steps the reverse motor may win a little and the wheel may roll
slightly while it turns. That's expected; what matters is that it clearly turns.

Same plain pin control as motor_testbed.py: kernel PWM files and a GPIO line per motor, no robot code.
"""

from __future__ import annotations

import argparse
import subprocess
import time

try:
    from motor_testbed import MOTORS, Pwm          # run as a file: venv/bin/python tools/module_test.py
except ImportError:
    from tools.motor_testbed import MOTORS, Pwm    # run as a module: venv/bin/python -m tools.module_test

MODULES = {          # wheel: (motor A, motor B), from the robot's config
    "FL": ("M3", "M2"),
    "FR": ("M4", "M5"),
    "BL": ("M1", "M8"),
    "BR": ("M6", "M7"),
}
RAMP_S = 0.5         # both motors rise together from 0 to the set power over this long
PAUSE_S = 2.0        # coast between steps, so you can see each one start

# (name, motor A forward?, motor B forward?, what FL/BL does, what FR/BR does)
STEPS = (
    ("DRIVE FORWARD", True, True, "rolls FORWARD", "rolls BACK"),
    ("DRIVE BACK", False, False, "rolls BACK", "rolls FORWARD"),
    ("STEER 1", True, False, "turns COUNTER-CLOCKWISE", "turns CLOCKWISE"),
    ("STEER 2", False, True, "turns CLOCKWISE", "turns COUNTER-CLOCKWISE"),
)


class Motor:
    """One motor: its PWM channel and its direction line."""

    def __init__(self, name: str) -> None:
        from periphery import GPIO

        self.name = name
        (self.wheel, self.slot, self.hb, pchip, pch, self.ppin,
         gchip, gline, self.gname, self.gpin) = MOTORS[name]
        self.pwm = Pwm(pchip, pch)
        self.dir = GPIO(gchip, gline, "low")
        self.forward = True
        self.power = 0.0

    def describe(self) -> str:
        return (f"{self.name} (motor {self.slot.upper()}, {self.hb}, PWM pin {self.ppin}, "
                f"DIR pin {self.gpin} = {self.gname})")

    def aim(self, forward: bool, power: float) -> str:
        """Pick direction and target power (applied by set()); return what the pins will do."""
        self.forward, self.power = forward, power
        self.dir.write(not forward)
        if forward:
            return f"{self.name} FORWARD {power:.0%}: DIR pin {self.gpin} LOW, PWM pin {self.ppin} duty {power:.0%}"
        return (f"{self.name} REVERSE {power:.0%}: DIR pin {self.gpin} HIGH, PWM pin {self.ppin} duty "
                f"{1 - power:.0%} (driven while PWM is low)")

    def set(self, fraction_of_target: float) -> None:
        p = self.power * fraction_of_target
        self.pwm.duty(p if self.forward else 1.0 - p)

    def coast(self) -> None:
        self.pwm.duty(0.0)               # both inputs low
        self.dir.write(False)

    def close(self) -> None:
        try:
            self.coast()
        finally:
            self.dir.close()
            self.pwm.off()


def run_module(wheel: str, fwd: float, rev: float, seconds: float) -> None:
    a_name, b_name = MODULES[wheel]
    mirrored = wheel in ("FR", "BR")
    motors: list[Motor] = []
    try:
        motors = [Motor(a_name), Motor(b_name)]
        a, b = motors
        print(f"\n=== {wheel} module: motor A = {a.describe()}")
        print(f"              motor B = {b.describe()}")
        for name, a_fwd, b_fwd, normal, mirror in STEPS:
            print(f"\n--- {name}: the {wheel} wheel should {mirror if mirrored else normal}", flush=True)
            print("    " + a.aim(a_fwd, fwd if a_fwd else rev))
            print("    " + b.aim(b_fwd, fwd if b_fwd else rev), flush=True)
            t0 = time.monotonic()
            while (t := time.monotonic() - t0) < seconds:
                ramp = min(1.0, t / RAMP_S)
                a.set(ramp)
                b.set(ramp)
                time.sleep(0.01)
            a.coast()
            b.coast()
            print("    coast", flush=True)
            time.sleep(PAUSE_S)
    finally:
        for m in motors:
            m.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="module_test", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("wheel", nargs="?", default="BL", choices=sorted(MODULES),
                        help="which module to test (default BL: M1 + M8)")
    parser.add_argument("--fwd", type=float, default=85.0, help="forward power, percent (default 85)")
    parser.add_argument("--rev", type=float, default=60.0, help="reverse power, percent (default 60)")
    parser.add_argument("--seconds", type=float, default=4.0, help="seconds per step (default 4)")
    args = parser.parse_args()

    print("Both motors of one wheel together: drive forward, drive back, then steer each way.")
    print("Stopping the robot program so it lets go of the pins ...", flush=True)
    subprocess.run(["sudo", "systemctl", "stop", "swerve-robot"], check=False)
    try:
        run_module(args.wheel, args.fwd / 100.0, args.rev / 100.0, args.seconds)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        print("Starting the robot program again.")
        subprocess.run(["sudo", "systemctl", "start", "swerve-robot"], check=False)


if __name__ == "__main__":
    main()
