"""The four-module drivetrain: chassis speeds in, motor commands out."""

from __future__ import annotations

import math
from typing import Any, Optional

from wpimath.geometry import Rotation2d, Translation2d
from wpimath.kinematics import ChassisSpeeds, SwerveDrive4Kinematics

from common.config import MODULE_NAMES, steer_scale, steer_twist
from robot.hardware import Hardware
from robot.swerve.mixing import steer_first_scale
from robot.swerve.module import DiffSwerveModule


class Drivetrain:
    """Runs the swerve pipeline for all four modules.

    Each loop, :meth:`drive` does:

    1. Scale the driver's fractions to real units (m/s and rad/s).
    2. Rotate to field-relative if a heading is supplied.
    3. ``toSwerveModuleStates``: chassis speeds -> one speed and angle per module.
    4. ``desaturateWheelSpeeds``: scale all four down together if any is over 100%.
    5. Per module: hold angle when stopped, optimize, cosine-scale, steer PID.
    6. Steer-first desaturation across all four, then the differential mix.
    """

    def __init__(self, modules: dict[str, DiffSwerveModule], config: dict[str, Any]) -> None:
        self.modules = [modules[name] for name in MODULE_NAMES]
        offset = config["geometry"]["module_offset_m"]
        positions = {"FL": (offset, offset), "FR": (offset, -offset),
                     "BL": (-offset, offset), "BR": (-offset, -offset)}
        self._kinematics = SwerveDrive4Kinematics(*(Translation2d(*positions[name]) for name in MODULE_NAMES))
        self._module_radius_m = math.hypot(offset, offset)
        self.apply_tuning(config["tuning"])

    @classmethod
    def from_config(cls, hardware: Hardware, config: dict[str, Any]) -> "Drivetrain":
        period_s = 1.0 / config["loop_hz"]
        modules = {}
        for name in MODULE_NAMES:
            module_config = config["modules"][name]
            modules[name] = DiffSwerveModule(
                name,
                hardware.output_for_motor(config, module_config["motor_a"]),
                hardware.output_for_motor(config, module_config["motor_b"]),
                hardware.encoders[module_config["encoder"]],
                module_config,
                config["tuning"],
                period_s,
            )
        drivetrain = cls(modules, config)
        drivetrain.apply_steer_scale(config)
        for module in drivetrain.modules:   # only here: a tuning change must not wipe what was learned
            module.twist = list(steer_twist(config, module.name))
        return drivetrain

    def apply_steer_scale(self, config: dict[str, Any]) -> None:
        for module in self.modules:
            module.steer_scale = steer_scale(config, module.name)

    def twist_summary(self) -> dict[str, dict[str, float]]:
        """Each wheel's twist feedforward, as config steer_twist spells it."""
        return {m.name: {"fwd": round(m.twist[0], 3), "rev": round(m.twist[1], 3)} for m in self.modules}

    def apply_tuning(self, tuning: dict[str, float]) -> None:
        self.max_speed_mps = tuning["max_speed_mps"]
        # Full rotation stick asks for the configured turn rate, but never more than the wheels can
        # give (every wheel at full speed around the center). Without the cap a fast robot would be
        # asked to spin thousands of degrees a second, far past what the gyro can measure.
        self.max_omega_rad_s = min(self.max_speed_mps / self._module_radius_m,
                                   math.radians(tuning["max_turn_dps"]))
        self._home_tolerance_rad = math.radians(tuning["home_tolerance_deg"])
        self._course_keeping = tuning["course_keeping"]
        for module in self.modules:
            module.apply_tuning(tuning)

    @property
    def any_ready(self) -> bool:
        """True if at least one module has a working encoder."""
        return any(module.ready for module in self.modules)

    def read_sensors(self) -> None:
        for module in self.modules:
            module.read_sensor()

    def drive(self, vx: float, vy: float, omega: float, heading_deg: Optional[float] = None,
              steer_only: bool = False) -> None:
        """Drive with fractions (-1 to 1) of top speed: +vx forward, +vy left, +omega counter-clockwise.

        Pass ``heading_deg`` (from the gyro) for field-relative driving. ``steer_only`` aims the wheels
        as for this motion but doesn't roll them (a test on the floor that doesn't move the robot).
        """
        speeds = ChassisSpeeds(vx * self.max_speed_mps, vy * self.max_speed_mps, omega * self.max_omega_rad_s)
        if heading_deg is not None:
            speeds = ChassisSpeeds.fromFieldRelativeSpeeds(
                speeds.vx, speeds.vy, speeds.omega, Rotation2d.fromDegrees(heading_deg))
        states = self._kinematics.toSwerveModuleStates(speeds)
        states = SwerveDrive4Kinematics.desaturateWheelSpeeds(states, self.max_speed_mps)
        plans = [module.plan(state, self.max_speed_mps) for module, state in zip(self.modules, states)]
        factor = 0.0 if steer_only else self.course_factor()
        if factor < 1.0:
            plans = [(drive * factor, steer) for drive, steer in plans]
        self._output(plans)

    def course_factor(self) -> float:
        """Course keeping: how much every wheel slows while the worst-aimed one is still turning.

        A wheel off its angle pushes the robot partly sideways and, slowed by its own cosine, less than
        the others, so the robot is pulled off the commanded direction until it lines up. Slowing all
        four to match keeps the robot on its line, at the cost of speed during direction changes.
        """
        if self._course_keeping <= 0.0:
            return 1.0
        worst = min((module.alignment for module in self.modules if module.ready), default=1.0)
        return worst ** self._course_keeping

    def home(self) -> bool:
        """Steer every module to zero. Returns True once every working module is there.

        Returns False while no module is working, so callers never report a
        robot with dead encoders as parked.
        """
        self._output([module.plan_home() for module in self.modules])
        ready = [module for module in self.modules if module.ready and not module.stale]
        return bool(ready) and all(module.at_target(self._home_tolerance_rad) for module in ready)

    def _output(self, plans: list[tuple[float, float]]) -> None:
        scale = steer_first_scale(plans)
        for module, (drive, steer) in zip(self.modules, plans):
            if module.ready:
                module.output(drive * scale, steer)
            else:
                module.stop()

    def stop(self) -> None:
        """Coast every motor."""
        for module in self.modules:
            module.stop()

    def brake(self) -> None:
        """Brake every motor (wheels slow down, steering angles stay)."""
        for module in self.modules:
            module.brake()

    def hold_current_angles(self) -> None:
        for module in self.modules:
            module.hold_current_angle()

    def rezero(self) -> dict[str, int]:
        """Make every working module's current angle its zero. Returns the new offsets.

        A faulted module is skipped: its last reading is stale.
        """
        return {module.name: module.rezero() for module in self.modules if module.ready and not module.stale}

    def telemetry(self) -> dict[str, dict[str, Any]]:
        return {module.name: module.telemetry() for module in self.modules}
