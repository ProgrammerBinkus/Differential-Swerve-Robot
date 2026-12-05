"""Start-of-battery check: battery time, the four steering sensors, and one nudge round. Ends PASS or FAIL.

    python -m tools.preflight            # wheels in the air (it nudges every wheel)
    python -m tools.preflight --no-nudge # sensors and battery only, nothing moves

Checks, in order:

1. Battery time. The Pi runs off the battery, so its uptime is the battery's time on. Swap at about
   ``SWAP_MIN`` minutes of testing (docs/motor-findings-2026-12.md, "Battery watch").
2. Sensor chips. Reads registers 0x00-0x0F of every MT6701 and compares each chip with the others,
   leaving out the angle (0x03-0x04). On 2026-12-04 FL's chip locked up on one angle and read FF FF at
   0x0D-0x0E where the others read 00 00; only a power cycle (battery off 10 s) cleared it.
3. One nudge round (``tools.nudge_check``): a wheel that turns 0 deg on every nudge has a stuck sensor or
   a stuck wheel; one that goes the right way on fewer than half is flagged as weak.
"""

from __future__ import annotations

import argparse
from collections import Counter
from typing import Any, Callable, Optional

from common.config import MODULE_NAMES

SWAP_MIN = 90.0
WARN_MIN = 75.0
ADDRESS = 0x06
ANGLE_BYTES = (0x03, 0x04)
STILL_DEG = 2.0


def battery_minutes(path: str = "/proc/uptime") -> Optional[float]:
    try:
        with open(path) as f:
            return float(f.read().split()[0]) / 60.0
    except (OSError, ValueError, IndexError):
        return None


def battery_verdict(minutes: Optional[float]) -> tuple[bool, str]:
    if minutes is None:
        return True, "battery time unknown (no /proc/uptime)"
    text = f"battery on for {minutes:.0f} min (swap at about {SWAP_MIN:.0f})"
    if minutes >= SWAP_MIN:
        return False, text + ": SWAP NOW (shut the Pi down first)"
    if minutes >= WARN_MIN:
        return True, text + ": swap soon"
    return True, text


def read_registers(bus: str) -> Optional[list[int]]:
    """Registers 0x00-0x0F of the MT6701 on ``bus``, or None if it doesn't answer."""
    from periphery import I2C

    try:
        i2c = I2C(bus)
    except Exception:  # noqa: BLE001 - any failure to open means "not answering"
        return None
    try:
        for _ in range(5):
            messages = [I2C.Message([0x00]), I2C.Message([0] * 16, read=True)]
            try:
                i2c.transfer(ADDRESS, messages)
                return list(messages[1].data)
            except OSError:
                continue
        return None
    finally:
        i2c.close()


def odd_chips(dumps: dict[str, Optional[list[int]]]) -> dict[str, str]:
    """Wheels whose sensor chip doesn't answer, or whose registers (angle left out) differ from the rest."""
    problems: dict[str, str] = {}
    patterns: dict[str, tuple[int, ...]] = {}
    for name, regs in dumps.items():
        if regs is None:
            problems[name] = "not answering"
        else:
            patterns[name] = tuple(v for i, v in enumerate(regs) if i not in ANGLE_BYTES)
    if len(patterns) < 2:
        return problems
    usual, count = Counter(patterns.values()).most_common(1)[0]
    if count * 2 <= len(patterns):
        return problems          # no majority: can't tell which chip is the odd one
    for name, pattern in patterns.items():
        if pattern != usual:
            regs = dumps[name] or []
            others = [i for i in range(len(regs)) if i not in ANGLE_BYTES]
            where = [i for i, (mine, theirs) in zip(others, zip(pattern, usual)) if mine != theirs]
            problems[name] = ("registers differ from the other chips at "
                              + ", ".join(f"0x{i:02X} ({regs[i]:02X})" for i in where)
                              + ": chip probably locked up. Power-cycle the robot (battery off 10 s)")
    return problems


def nudge_problems(per_wheel: dict[str, list[tuple[float, float]]]) -> dict[str, str]:
    problems = {}
    for name, nudges in per_wheel.items():
        if all(abs(moved) < STILL_DEG for _, moved in nudges):
            problems[name] = "didn't turn on any nudge: stuck sensor or stuck wheel"
        else:
            right = sum(1 for steer, moved in nudges if moved * steer > 0.0 and abs(moved) >= 20.0)
            if right * 2 < len(nudges):
                problems[name] = f"weak: right way on only {right} of {len(nudges)} nudges"
    return problems


def check(config: dict[str, Any], hardware=None, log: Callable[[str], None] = print,
          dumps: Optional[dict[str, Optional[list[int]]]] = None, minutes: Optional[float] = None) -> bool:
    """Run the checks and print a verdict. Pass ``hardware`` to include the nudge round."""
    ok, text = battery_verdict(minutes)
    log(("ok    " if ok else "FAIL  ") + text)
    if dumps is None:
        dumps = {name: read_registers(config["encoders"][config["modules"][name]["encoder"]]["bus"])
                 for name in MODULE_NAMES}
    chip_problems = odd_chips(dumps)
    for name in MODULE_NAMES:
        problem = chip_problems.get(name)
        log(("FAIL  " if problem else "ok    ") + f"{name} sensor chip" + (f": {problem}" if problem else ""))
    ok = ok and not chip_problems
    if hardware is not None and ok:
        from tools import nudge_check

        per_wheel: dict[str, list[tuple[float, float]]] = {}
        nudge_check.run(config, hardware, 1, log=log, per_wheel=per_wheel)
        nudge = nudge_problems(per_wheel)
        for name in MODULE_NAMES:
            problem = nudge.get(name)
            log(("FAIL  " if problem else "ok    ") + f"{name} nudges" + (f": {problem}" if problem else ""))
        ok = ok and not nudge
    elif hardware is not None:
        log("skipped the nudges: fix the failures above first")
    log("PASS" if ok else "FAIL")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--no-nudge", action="store_true", help="sensors and battery only; nothing moves")
    parser.add_argument("--yes", action="store_true", help="skip the wheels-off-the-ground question")
    args = parser.parse_args()
    from tools._common import confirm_wheels_off_ground, load_config, robot_program_paused

    config = load_config()
    if not args.no_nudge and not args.yes:
        confirm_wheels_off_ground()
    with robot_program_paused():
        dumps = {name: read_registers(config["encoders"][config["modules"][name]["encoder"]]["bus"])
                 for name in MODULE_NAMES}
        if args.no_nudge:
            ok = check(config, None, dumps=dumps, minutes=battery_minutes())
        else:
            from robot.hardware import open_hardware

            hardware = open_hardware(config, simulate=False)
            hardware.apply_tuning(config)
            try:
                ok = check(config, hardware, dumps=dumps, minutes=battery_minutes())
            finally:
                hardware.stop_all()
                hardware.close()
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
