"""Check that H-bridge direction wires reach their boards, without a multimeter. BATTERY OFF.

    python -m tools.dir_wire_check            # M6 (HB3 A, header pin 12) against M5 (HB3 B, pin 16)
    python -m tools.dir_wire_check M6 M1 M5

Each AT8236 board has a pull-up resistor (about 1 kOhm to its logic supply) on every input. The tool
stops driving each listed motor's direction pin and just listens to it, with the Pi's own weak
pull-down switched on (about 50 kOhm), so the pin reads:

* HIGH: the wire reaches a powered board, whose much stronger pull-up wins
* LOW: nothing is pulling it up: the wire is loose or on the wrong pin (or the board has no logic power)

A motor whose wire is known to work (M5 on the same board, by default) is the reference: if it reads
LOW too, the board's logic isn't powered, and the test can't tell anything.

The robot program is paused while it runs, because it holds every pin. With it paused nothing
drives the boards, so with the battery ON the motors would run: the battery must be OFF.
"""

from __future__ import annotations

import argparse
import time
from typing import Any

from common.config import MOTOR_IDS, motor_channel
from robot.hardware.gpio import chip_and_line, sunxi_number
from tools._common import load_config, robot_program_paused

READS = 20


def listen(name: str) -> tuple[int, int]:
    """(reads HIGH, reads LOW) of a direction line set to input with the Pi's pull-down on."""
    from periphery import CdevGPIO

    located = chip_and_line(sunxi_number(name))
    if located is None:
        raise SystemExit(f"Can't find GPIO {name}")
    gpio = CdevGPIO(located[0], located[1], "in", bias="pull_down")
    try:
        high = 0
        for _ in range(READS):
            high += bool(gpio.read())
            time.sleep(0.02)
        return high, READS - high
    finally:
        gpio.close()


def verdict(high: int) -> str:
    if high == READS:
        return "HIGH: the wire reaches the board"
    if high == 0:
        return "LOW: nothing pulls it up (loose wire, wrong pin, or the board's logic is unpowered)"
    return "FLICKERS between high and low: a wire making poor contact"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("motors", nargs="*", default=["M6", "M5"], choices=MOTOR_IDS)
    parser.add_argument("--battery-off", action="store_true", help="confirm the battery is switched off")
    args = parser.parse_args()
    if not args.battery_off:
        answer = input("With the robot program paused the motors run if the battery is on. Is the battery OFF? [y/N] ")
        if answer.strip().lower() != "y":
            raise SystemExit("Cancelled.")
    config: dict[str, Any] = load_config()
    with robot_program_paused():
        for motor in args.motors:
            hb, ch = motor_channel(config, motor)
            spec = config["hbridges"][hb][ch]["dir"]
            high, _ = listen(spec["name"])
            print(f"{motor} ({hb} {ch}IN2, Pi header pin {spec['header_pin']}, {spec['name']}): "
                  f"{high}/{READS} high -> {verdict(high)}", flush=True)


if __name__ == "__main__":
    main()
