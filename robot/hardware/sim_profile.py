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
    trip: float       # duty above which the H-bridge's current limit cuts it out
    strength: float   # speed at the top of the working range, as a fraction of an ideal motor's


@dataclass(frozen=True)
class MotorProfile:
    forward: DirectionProfile
    reverse: DirectionProfile


def _motor(fwd: tuple[float, float, float], rev: tuple[float, float, float]) -> MotorProfile:
    return MotorProfile(DirectionProfile(*fwd), DirectionProfile(*rev))


# Start and trip duties from the single-motor ramp tests (2026-11-24/25), filled in with the
# shared bands where a motor was never measured. Strengths: forward about half of reverse on
# every motor, with a spread between motors like the one steer_speed measured. M8 hardly moves
# forward at all (the back-left drifts).
REAL_MOTORS: dict[str, MotorProfile] = {
    "M1": _motor((0.64, 0.76, 0.45), (0.21, 0.36, 0.95)),
    "M2": _motor((0.62, 0.79, 0.50), (0.15, 0.33, 1.00)),
    "M3": _motor((0.61, 0.73, 0.40), (0.24, 0.39, 0.85)),
    "M4": _motor((0.64, 0.70, 0.45), (0.17, 0.30, 0.90)),
    "M5": _motor((0.60, 0.78, 0.50), (0.26, 0.40, 0.90)),
    "M6": _motor((0.72, 0.85, 0.35), (0.08, 0.28, 1.00)),
    "M7": _motor((0.70, 0.85, 0.40), (0.20, 0.60, 0.95)),
    "M8": _motor((0.60, 0.66, 0.08), (0.34, 0.65, 0.90)),
}

# Motors whose current surges corrupt the I2C buses on the real robot.
NOISY_MOTORS = ("M6", "M8")

HUM_STRENGTH = 0.12      # what is left of a motor's speed once its H-bridge has tripped
TRIP_FALLOFF = 0.05      # duty over the trip point where the speed has fallen to the hum
BREAKAWAY = 0.25         # a motor that starts turning jumps straight to this share of its strength


def motor_speed(profile: MotorProfile, duty: float) -> float:
    """Signed speed (fraction of an ideal motor at full power) for a signed duty on the pins."""
    size = abs(duty)
    side = profile.forward if duty > 0.0 else profile.reverse
    if size < side.start:
        speed = 0.0
    elif size <= side.trip:
        span = max(side.trip - side.start, 1e-6)
        speed = side.strength * (BREAKAWAY + (1.0 - BREAKAWAY) * (size - side.start) / span)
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
