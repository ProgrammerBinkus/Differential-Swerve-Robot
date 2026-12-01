"""How the real robot's motors and H-bridges behave, for the realistic simulator (``--sim --realistic``).

The ideal simulator treats every motor as perfect: twice the command is twice the speed, both
directions are equally strong and all eight motors match. The real AT8236 boards are nothing
like that, and a steering controller tuned on the ideal model overshoots, stalls or hunts on
the robot. This profile is what the bench tests measured (docs/orange-pi.md, the Pi's
``motor_bands`` and its Nov 2026 test logs), so the simulator can misbehave the same way.

Each motor has, per direction, the duty where it starts to move and the duty where the
H-bridge's 4.2 A overcurrent protection trips. In between, its speed rises with duty; above the trip it
collapses to a hum, so more duty can mean *less* speed. Forward (direction pin low) coasts
between PWM pulses and is much weaker than reverse.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from common.config import default_config, validate_config


@dataclass(frozen=True)
class DirectionProfile:
    start: float      # duty where the motor first turns
    full: float       # duty where it reaches its full speed (the top of the robot's power band)
    trip: float       # duty above which the H-bridge's 4.2 A overcurrent trip cuts it out
    strength: float   # speed at ``full``, as a fraction of an ideal motor's at 100%


@dataclass(frozen=True)
class MotorProfile:
    forward: DirectionProfile
    reverse: DirectionProfile


# Motors whose current surges corrupt the I2C buses on the real robot.
NOISY_MOTORS = ("M6", "M8")

HUM_STRENGTH = 0.12      # what is left of a motor's speed once its H-bridge has tripped
TRIP_MARGIN = 0.05       # the robot's band tops were set just under the trip: it trips this much higher
TRIP_FALLOFF = 0.05      # duty over the trip point where the speed has fallen to the hum
BREAKAWAY = 0.25         # a motor that starts turning jumps straight to this share of its strength
# Forward (drive/coast PWM) is much weaker than reverse at the same duty, but the robot's bands already
# allow for that (forward 60-72% duty against reverse 15-32%), so at the top of each band both
# directions are taken to give the same speed.
FORWARD_STRENGTH = 1.0
# How far each motor is from a perfect match with the others: the robot's bands were tuned to match
# the motors, but only to within about 10%. Fixed values, so every run of the sim is the same robot.
MISMATCH = {"M1": 1.05, "M2": 0.95, "M3": 1.08, "M4": 0.93, "M5": 1.04, "M6": 0.96, "M7": 0.92, "M8": 1.06}
M8_FORWARD = 0.5         # M8 was noted as weak forward on 2026-11-26 (not re-checked since)


def motor_speed(profile: MotorProfile, duty: float) -> float:
    """Free-running speed (signed, fraction of an ideal motor at 100%) for a signed duty on the pins."""
    size = abs(duty)
    side = profile.forward if duty > 0.0 else profile.reverse
    if size < side.start:
        speed = 0.0
    elif size <= side.full:
        span = max(side.full - side.start, 1e-6)
        speed = side.strength * (BREAKAWAY + (1.0 - BREAKAWAY) * (size - side.start) / span)
    elif size <= side.trip:
        speed = side.strength
    else:
        over = min(1.0, (size - side.trip) / TRIP_FALLOFF)
        speed = side.strength * (1.0 - over * (1.0 - HUM_STRENGTH))
    return speed if duty > 0.0 else -speed


# The real robot's settings as of 2026-11-27, so the realistic simulator starts where the robot is.
_ROBOT_SETTINGS: dict[str, Any] = {
    "motors": {"M1": {"hbridge": "HB1", "channel": "B"}, "M2": {"hbridge": "HB1", "channel": "A"},
               "M3": {"hbridge": "HB2", "channel": "B"}, "M4": {"hbridge": "HB2", "channel": "A"},
               "M5": {"hbridge": "HB3", "channel": "B"}, "M6": {"hbridge": "HB3", "channel": "A"},
               "M7": {"hbridge": "HB4", "channel": "A"}, "M8": {"hbridge": "HB4", "channel": "B"}},
    "modules": {
        "FL": {"motor_a": "M3", "motor_b": "M2", "invert_a": False, "invert_b": False},
        "FR": {"motor_a": "M4", "motor_b": "M5", "invert_a": True, "invert_b": True},
        "BL": {"motor_a": "M1", "motor_b": "M8", "invert_a": False, "invert_b": False},
        "BR": {"motor_a": "M7", "motor_b": "M6", "invert_a": True, "invert_b": True},
    },
    "tuning": {"steer_kp": 1.1, "steer_ki": 0.0, "steer_kd": 0.0, "steer_izone_deg": 0.0, "steer_limit": 0.4,
               "forward_start": 0.60, "forward_max": 0.72, "reverse_start": 0.15, "reverse_max": 0.32,
               "motor_ramp": 5.0, "burst_below": 0.0, "ramp_from_start": 0.0, "heading_hold_kp": 0.0},
    "motor_bands": {
        "M1": {"forward": [0.64, 0.72], "reverse": [0.21, 0.223]},
        "M2": {"forward": [0.62, 0.664], "reverse": [0.15, 0.25]},
        "M3": {"forward": [0.61, 0.69], "reverse": [0.24, 0.337]},
        "M4": {"forward": [0.64, 0.70], "reverse": [0.23, 0.30]},
        "M5": {"reverse": [0.26, 0.312]},
        "M6": {"forward": [0.72, 0.85], "reverse": [0.08, 0.14]},
        "M7": {"forward": [0.70, 0.85], "reverse": [0.34, 0.38]},
        "M8": {"forward": [0.60, 0.663], "reverse": [0.34, 0.42]},
    },
}


def _band(motor_id: str, direction: str) -> tuple[float, float]:
    own = _ROBOT_SETTINGS["motor_bands"].get(motor_id, {}).get(direction)
    if own is not None:
        return own[0], own[1]
    tuning = _ROBOT_SETTINGS["tuning"]
    return tuning[f"{direction}_start"], tuning[f"{direction}_max"]


def _real_motor(motor_id: str) -> MotorProfile:
    """A motor that behaves as the robot's calibration says, give or take its mismatch."""
    sides = []
    for direction, strength in (("forward", FORWARD_STRENGTH), ("reverse", 1.0)):
        start, top = _band(motor_id, direction)
        strength *= MISMATCH[motor_id]
        if motor_id == "M8" and direction == "forward":
            strength *= M8_FORWARD
        sides.append(DirectionProfile(start, top, top + TRIP_MARGIN, strength))
    return MotorProfile(*sides)


# Each motor's start, full and trip duties come from the robot's own power bands (tuned on the robot
# on 2026-11-27, after the new pinions), so a command maps onto the same part of every motor's range,
# as it does on the robot. What is left over is each motor's mismatch and forward being weaker.
REAL_MOTORS: dict[str, MotorProfile] = {m: _real_motor(m) for m in MISMATCH}


def robot_like_config() -> dict[str, Any]:
    """A full config with the real robot's motor mapping, power bands and tuning (not its zero offsets)."""
    config = default_config()
    for section, entries in _ROBOT_SETTINGS.items():
        if section in ("motors", "modules"):
            for key, values in entries.items():
                config[section][key].update(copy.deepcopy(values))
        elif section == "tuning":
            config["tuning"].update(entries)
        else:
            config[section] = copy.deepcopy(entries)
    errors = validate_config(config)
    if errors:   # a bug in the snapshot above, not something a user can cause
        raise ValueError("robot-like simulator config is invalid: " + "; ".join(errors))
    return config
