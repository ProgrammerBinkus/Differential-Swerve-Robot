"""One differential swerve module."""

from __future__ import annotations

import logging
import math
from typing import Any, Optional

from wpimath.controller import PIDController
from wpimath.geometry import Rotation2d
from wpimath.kinematics import SwerveModuleState

from common.config import ENCODER_COUNTS
from robot.hardware.encoder import AngleSensor
from robot.hardware.motor import MotorOutput
from robot.swerve.mixing import clamp, mix
from robot.swerve.steering_angle import SteeringAngleTracker

log = logging.getLogger(__name__)


def _wrap(angle_rad: float) -> float:
    """Wrap an angle into [-pi, pi]."""
    return math.remainder(angle_rad, 2 * math.pi)


class DiffSwerveModule:
    """Two motors that share driving and steering, plus a steering encoder.

    Each loop the drivetrain calls :meth:`read_sensor`, then :meth:`plan` (or
    :meth:`plan_home`) to get a (drive, steer) pair, then :meth:`output` with
    the drive scaled by the steer-first desaturation.

    * Steering is closed-loop: a PID on the module angle from the encoder.
    * Driving is open-loop: there are no drive encoders, so drive is the
      wanted wheel speed divided by the measured top speed.

    While the encoder has no fresh reading (motor noise can lock an I2C bus for ~0.6 s) the
    module holds still: steering on a stale angle would keep turning the wheel past its
    target without seeing it move. Only after ``MAX_CONSECUTIVE_READ_ERRORS`` loops in a row
    without a reading is it marked faulted, and it coasts until readings come back.
    """

    MAX_CONSECUTIVE_READ_ERRORS = 200  # 1 s at 200 Hz: rides through the bus lock-ups motor noise causes
    # The most the encoder can really move in one loop: 1/8 of a turn is 22.5 degrees of
    # steering in 5 ms (12 module turns a second; the real modules were measured at 6.5).
    # A reading further than this from the last good one is I2C noise, not motion. It must
    # stay well under half a turn, where the shortest-step unwrapping would miscount.
    MAX_STEP_PER_READ = ENCODER_COUNTS // 8

    def __init__(self, name: str, motor_a: MotorOutput, motor_b: MotorOutput, encoder: AngleSensor,
                 module_config: dict[str, Any], tuning: dict[str, float], period_s: float) -> None:
        self.name = name
        self._motor_a = motor_a
        self._motor_b = motor_b
        self._invert_a = module_config["invert_a"]
        self._invert_b = module_config["invert_b"]
        # The drive sign that runs both motors in reverse (the AT8236's strong direction): with no
        # inverts, a negative drive. With the two motors inverted differently there is no such sign.
        self._reverse_drive_sign = None if self._invert_a != self._invert_b else (1.0 if self._invert_a else -1.0)
        self._encoder = encoder
        self._tracker = SteeringAngleTracker(module_config["offset"], module_config["invert_encoder"])
        self._pid = PIDController(0.0, 0.0, 0.0, period_s)
        self._pid.enableContinuousInput(-math.pi, math.pi)
        self._target_rad: Optional[float] = None
        self._read_errors = 0   # reads in a row that failed or were ignored
        self.rejected_reads = 0
        self.dropouts = 0       # times the readings stopped (each ended once a good one came back)
        self.steer_scale = (1.0, 1.0)   # (positive, negative) steering strength: config steer_scale
        # Twist feedforward: steering push per unit of drive that cancels this wheel's two motors pushing
        # unequally, [rolling forward, rolling backward]. Starts from config steer_twist; learned while driving.
        self.twist = [0.0, 0.0]
        # Dropout hold: the average steering push of the last ~0.2 s (what was holding the wheel at its
        # angle), kept on while the encoder has no fresh reading.
        self._hold_steer = 0.0
        self._settled = False   # the wheel was within HOLD_MAX_ERROR of its target on the last good reading
        # How well the wheel points where it should roll: cos of its angle error (1 when on target or not
        # rolling). The drivetrain's course keeping slows every wheel to the worst one's.
        self.alignment = 1.0
        self._period_s = period_s
        self._stall_anchor: Optional[float] = None   # stall guard: angle when the current push started
        self._stall_loops = 0
        self._rest_loops = 0
        self.stalls = 0
        self._stall_raw: Optional[tuple[int, int]] = None   # lowest and highest raw reading in the current push
        self._frozen_stalls = 0       # stalls in a row where the raw reading never changed by a single count
        self.sensor_stuck = False

        self.raw: Optional[int] = None
        self.fault = False
        self.drive = 0.0
        self.steer = 0.0
        self.apply_tuning(tuning)

    # ----------------------------------------------------------------- state

    @property
    def ready(self) -> bool:
        """True once the angle is known and the encoder is answering."""
        return self._tracker.initialized and not self.fault

    @property
    def stale(self) -> bool:
        """True while the latest reading failed or was ignored: the angle may be out of date."""
        return self._read_errors > 0

    @property
    def angle_rad(self) -> float:
        return self._tracker.angle_rad

    @property
    def target_rad(self) -> Optional[float]:
        return self._target_rad

    def apply_tuning(self, tuning: dict[str, float]) -> None:
        self._pid.setPID(tuning["steer_kp"], tuning["steer_ki"], tuning["steer_kd"])
        self._kp = tuning["steer_kp"]
        self._kp_rolling = tuning["steer_kp_rolling"]
        self._twist_rate = tuning["twist_learn_rate"]
        self._dropout_hold = tuning["dropout_hold"] >= 0.5
        izone = tuning["steer_izone_deg"]
        self._pid.setIZone(math.radians(izone) if izone > 0.0 else math.inf)
        self._steer_limit = tuning["steer_limit"]
        self._coupling = tuning["steer_coupling"]
        self._hold_threshold = tuning["hold_threshold"]
        self._one_way = tuning["one_way_drive"] >= 0.5 and self._reverse_drive_sign is not None

    # --------------------------------------------------------------- sensing

    def read_sensor(self) -> None:
        try:
            raw = self._encoder.read_raw()
        except OSError as exc:
            self._read_errors += 1
            if self._read_errors == 1:
                self.dropouts += 1
                if self.dropouts == 1 or self.dropouts % 50 == 0:
                    log.warning("%s: encoder reading missed, holding the wheel still (%d dropouts so far)",
                                self.name, self.dropouts)
            if self._read_errors >= self.MAX_CONSECUTIVE_READ_ERRORS and not self.fault:
                self.fault = True
                log.error("%s: encoder stopped answering (%s); module disabled", self.name, exc)
            return
        if self._tracker.initialized and self._is_impossible_jump(raw):
            self._read_errors += 1
            self.rejected_reads += 1
            if self.rejected_reads == 1 or self.rejected_reads % 100 == 0:
                log.warning("%s: ignored an encoder reading that jumped too far (%d so far)",
                            self.name, self.rejected_reads)
            return
        if self.fault:
            log.warning("%s: encoder answering again; check the wheel angle before driving", self.name)
            self.fault = False
        self._read_errors = 0
        if self.sensor_stuck and raw != self.raw:
            log.warning("%s: encoder reading is changing again; steering back on", self.name)
            self.sensor_stuck = False
            self._frozen_stalls = self._rest_loops = 0
        self.raw = raw
        self._tracker.update(raw)
        if self._target_rad is None:
            self._target_rad = self._tracker.angle_rad

    def _is_impossible_jump(self, raw: int) -> bool:
        """True if ``raw`` is further from the last good reading than the wheel could have turned.

        The allowance grows with each read missed or ignored since, so a wheel that really
        did move fast is followed again within a few loops. Once it reaches half a turn every
        reading is possible, so after a long gap (or a fault) the encoder is simply trusted,
        as it always was. The very first reading, at start-up, is never checked: there is
        nothing to compare it with.
        """
        allowance = self.MAX_STEP_PER_READ * (self._read_errors + 1)
        return allowance < ENCODER_COUNTS // 2 and abs(self._tracker.step_to(raw)) > allowance

    # -------------------------------------------------------------- planning

    HOLD_AVERAGE_S = 0.2                    # the steering push averaged for the dropout hold
    HOLD_MAX_ERROR_RAD = math.radians(5.0)  # only a wheel this close to a target that hasn't moved is held

    def plan(self, desired: SwerveModuleState, max_speed_mps: float) -> tuple[float, float]:
        """(drive, steer) toward a wanted state. ``desired`` is modified in place."""
        self.alignment = 1.0
        holding = self.ready and self.stale and self._dropout_hold
        if not self.ready or (self.stale and not holding):
            return 0.0, 0.0
        current = Rotation2d(self.angle_rad)
        if abs(desired.speed) <= self._hold_threshold * max_speed_mps:
            # Nearly stopped: keep the last angle so the wheels do not snap back to 0.
            drive = 0.0
        else:
            desired.optimize(current)     # never turn more than 90 degrees; reverse instead
            if self._one_way and desired.speed * self._reverse_drive_sign < 0.0:
                # Roll one direction only: turn the wheel around rather than drive its motors forward.
                desired.speed = -desired.speed
                desired.angle = desired.angle.rotateBy(Rotation2d(math.pi))
            # Do not push while still turning toward the target, and never backward while more than
            # 90 degrees off (possible after a one-way flip).
            alignment = max(0.0, math.cos(_wrap(desired.angle.radians() - current.radians())))
            desired.speed *= alignment
            if not self.stale:
                self.alignment = alignment
            self._target_rad = desired.angle.radians()
            drive = desired.speed / max_speed_mps
        if holding:
            # No fresh angle: never steer on the stale one (that keeps turning the wheel past its target).
            # A wheel that was settled, with a target that hasn't moved, keeps the push that was holding it
            # there rather than coasting off under its motors' twist; any other wheel coasts as before.
            if not self._settled or abs(_wrap(self._target_rad - self.angle_rad)) > self.HOLD_MAX_ERROR_RAD:
                return 0.0, 0.0
            return drive - self._coupling * self._hold_steer, self._hold_steer
        steer = self._steer_toward(self._target_rad, drive)
        self._settled = abs(_wrap(self._target_rad - self.angle_rad)) <= self.HOLD_MAX_ERROR_RAD
        self._hold_steer += (steer - self._hold_steer) * min(1.0, self._period_s / self.HOLD_AVERAGE_S)
        return drive - self._coupling * steer, steer

    def plan_home(self) -> tuple[float, float]:
        """(drive, steer) toward the zero angle, with the wheel not rolling.

        The PID's continuous input treats every multiple of 360 degrees as
        zero, so the module takes the shortest way to a true zero (never the
        180-degree flip, which the encoder could not tell apart at start-up).
        """
        if not self.ready or self.stale:
            return 0.0, 0.0
        self._target_rad = 0.0
        return 0.0, self._steer_toward(0.0)

    def at_target(self, tolerance_rad: float) -> bool:
        if self._target_rad is None:
            return False
        return abs(_wrap(self._target_rad - self.angle_rad)) <= tolerance_rad

    # Speed scheduling: kP reaches kP x steer_kp_rolling at this drive fraction (blended in from standing still).
    ROLLING_DRIVE = 0.5
    # Twist learning only runs while the wheel really rolls and is near its target, where the PID's output is
    # the steady push holding it there, not a turn in progress.
    LEARN_MIN_DRIVE = 0.1
    LEARN_MAX_ERROR_RAD = math.radians(10.0)

    def _steer_toward(self, target_rad: float, drive: float = 0.0) -> float:
        rolling = min(1.0, abs(drive) / self.ROLLING_DRIVE)
        self._pid.setP(self._kp * (1.0 + (self._kp_rolling - 1.0) * rolling))
        feedback = self._pid.calculate(self.angle_rad, target_rad)
        side = 0 if drive >= 0.0 else 1
        if (self._twist_rate > 0.0 and abs(drive) >= self.LEARN_MIN_DRIVE
                and abs(_wrap(target_rad - self.angle_rad)) <= self.LEARN_MAX_ERROR_RAD):
            # Whatever steady push the PID still has to add, move into the feedforward, a little each loop.
            learned = self.twist[side] + self._twist_rate * self._period_s * feedback / drive
            self.twist[side] = clamp(learned, 1.0)
        steer = clamp(feedback + self.twist[side] * drive, self._steer_limit)
        return steer * (self.steer_scale[0] if steer > 0.0 else self.steer_scale[1])

    # ---------------------------------------------------------------- output

    # Stall guard: a wheel pushed to steer that doesn't turn for STALL_S has its motors cut for STALL_REST_S.
    # A stalled motor turns all its power into heat (these motors draw several amps stalled), and nothing
    # else on the robot would notice: there is no current sensing. "Pushed" means at least STALL_MIN_STEER
    # of steering with the wheel more than STALL_MIN_ERROR off its target; "doesn't turn" means it moved
    # less than STALL_MOVE in that time on fresh readings. Holding a wheel on target never counts.
    STALL_S = 2.0
    STALL_REST_S = 1.0
    STALL_MIN_STEER = 0.15
    STALL_MIN_ERROR_RAD = math.radians(10.0)
    STALL_MOVE_RAD = math.radians(5.0)
    # Stuck sensor: an MT6701 chip can lock up and keep answering with one fixed angle (seen on FL, 2026-12-05;
    # a power cycle cleared it). A real jammed wheel still flexes a count or two under push; a locked chip
    # repeats exactly the same number. After STUCK_AFTER stalls in a row without a single count of change,
    # the module's motors stay off until the reading changes (turning the wheel by hand shows which it is).
    STUCK_AFTER = 3

    def _stalled(self, steer: float) -> bool:
        """Update the stall guard for this loop; True while the motors must stay off."""
        if self.sensor_stuck:
            return True
        if self._rest_loops > 0:
            self._rest_loops -= 1
            return True
        pushing = (abs(steer) >= self.STALL_MIN_STEER and self._target_rad is not None and self.ready
                   and abs(_wrap(self._target_rad - self.angle_rad)) > self.STALL_MIN_ERROR_RAD)
        if not pushing:
            self._stall_anchor, self._stall_loops = None, 0
            return False
        if self.stale:
            return False          # no fresh angle: neither count nor reset
        if self._stall_anchor is None or abs(self.angle_rad - self._stall_anchor) >= self.STALL_MOVE_RAD:
            self._stall_anchor, self._stall_loops = self.angle_rad, 0
            self._stall_raw = (self.raw, self.raw) if self.raw is not None else None
            return False
        self._stall_loops += 1
        if self._stall_raw is not None and self.raw is not None:
            self._stall_raw = (min(self._stall_raw[0], self.raw), max(self._stall_raw[1], self.raw))
        if self._stall_loops * self._period_s < self.STALL_S:
            return False
        self.stalls += 1
        frozen = self._stall_raw is not None and self._stall_raw[0] == self._stall_raw[1]
        self._frozen_stalls = self._frozen_stalls + 1 if frozen else 0
        if self._frozen_stalls >= self.STUCK_AFTER:
            self.sensor_stuck = True
            log.error("%s: encoder reading hasn't changed by a single count in %d hard pushes: the sensor chip "
                      "is probably stuck. Motors off until it changes. Turn the wheel by hand: if the reading "
                      "still doesn't move, power-cycle the robot (battery off 10 s).", self.name, self.STUCK_AFTER)
        else:
            log.warning("%s: steering pushed for %.0f s without turning: motors off for %.0f s (%d so far)",
                        self.name, self.STALL_S, self.STALL_REST_S, self.stalls)
        self._stall_anchor, self._stall_loops = None, 0
        self._rest_loops = max(1, round(self.STALL_REST_S / self._period_s))
        self._pid.reset()
        return True

    def output(self, drive: float, steer: float) -> None:
        if self._stalled(steer):
            self.drive = self.steer = 0.0
            self._motor_a.stop()
            self._motor_b.stop()
            return
        self.drive, self.steer = drive, steer
        a, b = mix(drive, steer)
        self._motor_a.set(-a if self._invert_a else a)
        self._motor_b.set(-b if self._invert_b else b)

    def stop(self) -> None:
        """Coast both motors and forget accumulated PID state."""
        self.drive = self.steer = 0.0
        self._motor_a.stop()
        self._motor_b.stop()
        self._pid.reset()
        self._hold_steer = 0.0

    def brake(self) -> None:
        """Brake both motors: the wheel slows down and the steering angle stays where it is."""
        self.drive = self.steer = 0.0
        self._motor_a.brake()
        self._motor_b.brake()
        self._pid.reset()
        self._hold_steer = 0.0

    def run_one_motor(self, slot: str, command: float) -> None:
        """Drive motor ``slot`` ("a" or "b") alone, the other braked (the motor check).

        With one side of the differential held, the driven motor turns the
        steering (steer = (a - b) / 2), so the encoder shows whether it ran.
        """
        self.drive = self.steer = 0.0
        active, held = (self._motor_a, self._motor_b) if slot == "a" else (self._motor_b, self._motor_a)
        held.brake()
        active.set(command)

    def hold_current_angle(self) -> None:
        """Aim at wherever the wheel is now (used on enable, so nothing jumps)."""
        if self._tracker.initialized:
            self._target_rad = self.angle_rad
        self._pid.reset()
        self._hold_steer = 0.0

    def rezero(self) -> int:
        """Make the current position zero. Returns the new encoder offset."""
        offset = self._tracker.zero_here()
        self._target_rad = 0.0
        self._pid.reset()
        self._hold_steer = 0.0
        return offset

    def trace_row(self) -> list[Any]:
        """angle, target, drive, steer, motor A and B power on the pins, stale: one module's line in a trace."""
        return [round(math.degrees(_wrap(self.angle_rad)), 1) if self._tracker.initialized else "",
                round(math.degrees(_wrap(self._target_rad)), 1) if self._target_rad is not None else "",
                round(self.drive, 3), round(self.steer, 3),
                round(getattr(self._motor_a, "applied", 0.0), 3), round(getattr(self._motor_b, "applied", 0.0), 3),
                int(self.stale or self.fault)]

    def telemetry(self) -> dict[str, Any]:
        a, b = mix(self.drive, self.steer)
        return {
            "angle": round(math.degrees(_wrap(self.angle_rad)), 2) if self._tracker.initialized else None,
            "target": round(math.degrees(_wrap(self._target_rad)), 2) if self._target_rad is not None else None,
            "drive": round(self.drive, 4),
            "steer": round(self.steer, 4),
            "motors": [round(a, 4), round(b, 4)],
            "raw": self.raw,
            "offset": self._tracker.offset,
            "fault": self.fault,
            "stale": self.stale,          # no fresh encoder reading this loop: the wheel is holding still
            "dropouts": self.dropouts,
            "stalls": self.stalls,
            "sensor_stuck": self.sensor_stuck,
            "twist": [round(self.twist[0], 4), round(self.twist[1], 4)],
        }
