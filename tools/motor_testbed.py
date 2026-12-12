"""Bare-bones motor testbed: spin each motor forward, then reverse, and say exactly which pins it sets.

    venv/bin/python -m tools.motor_testbed                 # all 8 motors, forward 80 %, reverse 35 %
    venv/bin/python -m tools.motor_testbed M3 M5           # just these motors
    venv/bin/python -m tools.motor_testbed M3 --fwd 90 --rev 45 --seconds 3
    venv/bin/python -m tools.motor_testbed --seconds 10 --gap 8     # time to read a meter on each

Wheels off the ground. Ctrl+C stops everything at once.

No robot code: PWM goes through the kernel's files in /sys/class/pwm, and the direction pin is a plain
GPIO line. Each AT8236 channel has two inputs (from its datasheet's truth table):

    IN1 (PWM pin)  IN2 (DIR pin)
        1              0          forward
        0              1          reverse
        1              1          brake
        0              0          coast

* Forward: DIR low, PWM duty = power. Between pulses the motor coasts.
* Reverse: DIR high, and the motor is driven while PWM is LOW, so duty = 100 % - power.
  Between pulses the motor brakes, which keeps its current flowing: the same power pushes much
  harder in reverse than forward. That is why the default forward power is higher.

Power rises over RAMP_S instead of jumping, which is easier on the gears.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import time

# ---- The wiring, from the robot's config (robot_config.json on the Pi, 2026-12-11) ----
# motor: (wheel, which motor of the wheel, H-bridge channel,
#         PWM chip, PWM channel, PWM header pin, DIR gpiochip, DIR line, DIR name, DIR header pin)
MOTORS = {
    "M1": ("BL", "a", "HB1 B", 0, 2, 33, "/dev/gpiochip0", 119, "PD23", 22),
    "M2": ("FL", "b", "HB1 A", 0, 0, 29, "/dev/gpiochip0", 97, "PD1", 31),
    "M3": ("FL", "a", "HB2 B", 0, 3, 35, "/dev/gpiochip0", 140, "PE12", 24),
    "M4": ("FR", "a", "HB2 A", 0, 4, 37, "/dev/gpiochip1", 12, "PL12", 13),
    "M5": ("FR", "b", "HB3 B", 0, 6, 36, "/dev/gpiochip1", 5, "PL5", 16),
    "M6": ("BR", "a", "HB3 A", 0, 5, 32, "/dev/gpiochip1", 8, "PL8", 12),
    "M7": ("BR", "b", "HB4 A", 0, 7, 38, "/dev/gpiochip1", 13, "PL13", 40),
    "M8": ("BL", "b", "HB4 B", 20, 2, 7, "/dev/gpiochip1", 6, "PL6", 8),
}
PERIOD_NS = 50_000     # 20 kHz, as the robot uses
RAMP_S = 0.5           # power rises from 0 to the set power over this long
PAUSE_S = 0.3          # coast between forward and reverse


class Pwm:
    """One PWM channel through /sys/class/pwm."""

    def __init__(self, chip: int, channel: int) -> None:
        self.dir = f"/sys/class/pwm/pwmchip{chip}/pwm{channel}"
        if not os.path.isdir(self.dir):
            with open(f"/sys/class/pwm/pwmchip{chip}/export", "w") as f:
                f.write(str(channel))
            time.sleep(0.2)                       # udev hands the new files to the gpio group
        if self._read("enable") == "1":
            self._write("duty_cycle", 0)
            self._write("enable", 0)
        self._write("duty_cycle", 0)
        self._write("period", PERIOD_NS)
        if self._read("polarity") != "normal":    # this kernel exports channels "inversed"
            self._write("polarity", "normal")
        self._write("enable", 1)

    def _read(self, name: str) -> str:
        with open(f"{self.dir}/{name}") as f:
            return f.read().strip()

    def _write(self, name: str, value) -> None:
        with open(f"{self.dir}/{name}", "w") as f:
            f.write(str(value))

    def duty(self, fraction: float) -> None:
        self._write("duty_cycle", int(max(0.0, min(1.0, fraction)) * PERIOD_NS))

    def off(self) -> None:
        try:
            self.duty(0.0)
            self._write("enable", 0)
        except OSError:
            pass


def run_motor(motor: str, fwd: float, rev: float, seconds: float) -> None:
    from periphery import GPIO

    wheel, slot, hb, pchip, pch, ppin, gchip, gline, gname, gpin = MOTORS[motor]
    print(f"\n=== {motor}: {wheel} wheel, motor {slot.upper()}, {hb}  "
          f"(PWM pin {ppin} = pwmchip{pchip}/pwm{pch}, DIR pin {gpin} = {gname})")
    pwm = Pwm(pchip, pch)
    dirpin = GPIO(gchip, gline, "low")
    try:
        for label, power, dir_high in (("FORWARD", fwd, False), ("REVERSE", rev, True)):
            dirpin.write(dir_high)
            if dir_high:
                print(f"  {label} {power:.0%}: DIR pin {gpin} HIGH, PWM pin {ppin} duty {1 - power:.0%} "
                      f"(driven while PWM is low)")
            else:
                print(f"  {label} {power:.0%}: DIR pin {gpin} LOW, PWM pin {ppin} duty {power:.0%}")
            t0 = time.monotonic()
            while (t := time.monotonic() - t0) < seconds:
                p = power * min(1.0, t / RAMP_S)
                pwm.duty(1.0 - p if dir_high else p)
                time.sleep(0.01)
            pwm.duty(0.0)                          # coast: both inputs low
            dirpin.write(False)
            print("  coast")
            time.sleep(PAUSE_S)
    finally:
        pwm.duty(0.0)
        dirpin.write(False)
        dirpin.close()
        pwm.off()


def main() -> None:
    parser = argparse.ArgumentParser(prog="motor_testbed", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("motors", nargs="*", default=sorted(MOTORS), help="motors to run (default all)")
    parser.add_argument("--fwd", type=float, default=80.0, help="forward power, percent (default 80)")
    parser.add_argument("--rev", type=float, default=35.0, help="reverse power, percent (default 35)")
    parser.add_argument("--seconds", type=float, default=2.0, help="seconds each way (default 2)")
    parser.add_argument("--gap", type=float, default=0.5, help="seconds between motors, e.g. to move meter probes")
    args = parser.parse_args()
    unknown = [m for m in args.motors if m not in MOTORS]
    if unknown:
        parser.error(f"unknown motor(s): {', '.join(unknown)}")

    print("Each motor alone (its partner coasts): forward, a short coast, then reverse.")
    print("With one motor pushing, its wheel rolls, turns, or both. Look for: it moves one way,")
    print("then clearly the other way, with similar strength. Humming with no movement = too weak.")
    print("Stopping the robot program so it lets go of the pins ...")
    subprocess.run(["sudo", "systemctl", "stop", "swerve-robot"], check=False)
    try:
        for i, motor in enumerate(args.motors):
            if i and args.gap > 1.0:
                print(f"\n... next: {motor} in {args.gap:.0f} s (move the probes now)", flush=True)
            time.sleep(args.gap if i else 0.0)
            run_motor(motor, args.fwd / 100.0, args.rev / 100.0, args.seconds)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        print("Starting the robot program again.")
        subprocess.run(["sudo", "systemctl", "start", "swerve-robot"], check=False)


if __name__ == "__main__":
    main()
