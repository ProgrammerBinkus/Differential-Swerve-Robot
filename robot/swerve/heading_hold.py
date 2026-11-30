"""Keep the robot pointing the same way while it drives without being told to turn."""

from __future__ import annotations

import math
from typing import Optional

from robot.swerve.mixing import clamp


class HeadingHold:
    """Turns the gyro heading into a small turn command that cancels unwanted turning.

    The wheels are driven open-loop (no drive encoders), and the two motors in a wheel never push
    exactly alike, so a robot told to drive straight slowly turns. While the driver drives without
    asking to turn, this remembers the heading and asks for just enough turn to stay on it. As soon
    as the driver turns, it lets go, and it picks up the new heading once they stop turning and the
    robot has stopped rotating. Standing still, it does nothing (no twitching in place).

    ``kp`` is turn command (fraction of full) per degree of heading error; 0 turns it off.
    """

    TURN_DEADBAND = 0.02     # a turn command smaller than this counts as "not turning"
    MOVING = 0.05            # a drive command smaller than this counts as standing still
    SETTLED_DPS = 15.0       # pick up the heading once the robot turns slower than this
    MAX_CORRECTION = 0.5     # never ask for more than half the full turn rate

    def __init__(self, kp: float = 0.0) -> None:
        self.kp = kp
        self.target_deg: Optional[float] = None
        self._last_heading: Optional[float] = None

    def reset(self) -> None:
        self.target_deg = None
        self._last_heading = None

    def update(self, vx: float, vy: float, omega: float, heading_deg: Optional[float], dt: float) -> float:
        """The turn command to use: the driver's ``omega``, plus a correction while holding."""
        last, self._last_heading = self._last_heading, heading_deg
        if self.kp <= 0.0 or heading_deg is None:
            self.target_deg = None
            return omega
        if abs(omega) > self.TURN_DEADBAND or math.hypot(vx, vy) < self.MOVING:
            self.target_deg = None              # the driver is turning, or the robot is standing still
            return omega
        if self.target_deg is None:
            rate = 0.0 if last is None or dt <= 0.0 else _wrap(heading_deg - last) / dt
            if abs(rate) > self.SETTLED_DPS:
                return omega                    # still swinging round from the last turn
            self.target_deg = heading_deg
        error = _wrap(self.target_deg - heading_deg)
        return omega + clamp(self.kp * error, self.MAX_CORRECTION)


def _wrap(angle_deg: float) -> float:
    return math.degrees(math.remainder(math.radians(angle_deg), 2 * math.pi))
