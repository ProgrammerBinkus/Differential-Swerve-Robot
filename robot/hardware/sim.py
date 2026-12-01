"""Simulated module physics, so the full stack runs on a laptop with ``--sim``."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any

from wpimath.geometry import Rotation2d, Translation2d
from wpimath.kinematics import SwerveDrive4Kinematics, SwerveModuleState

from common.config import ENCODER_COUNTS, MODULE_NAMES, motor_channel
from robot.constants import ENCODER_TO_MODULE_RATIO, TAU
from robot.hardware.encoder import SimEncoder
from robot.hardware.motor import MotorOutput
from robot.hardware.sim_profile import NOISY_MOTORS, REAL_MOTORS, motor_speed


@dataclass
class _ModuleState:
    angle_rad: float
    zero_raw: int
    rate_rad_s: float = 0.0
    steer: float = 0.0   # realistic mode: steering speed, as a share of what full motor speed gives
    roll: float = 0.0    # realistic mode: wheel rolling speed, as a share of top speed


@dataclass
class _Wiring:
    state: _ModuleState
    motor_a: str
    out_a: MotorOutput
    sign_a: float
    motor_b: str
    out_b: MotorOutput
    sign_b: float
    encoder: SimEncoder
    encoder_sign: float


class SimPlant:
    """Treats each module as an ideal differential, and the chassis as turning freely.

    Steering rate follows (a - b) / 2 with a short lag, and the encoder reading
    is generated from the steering angle through the 2:1 gearing. Each wheel
    rolls at (a + b) / 2 of the configured top speed in the direction it
    points; forward kinematics turns the four wheel velocities into the
    chassis' turning rate, which :class:`SimGyro` reports like an MPU-6050.

    The plant assumes the config's invert flags match the "physical" robot, so
    it checks the software, not the wiring. Modules start a random amount
    (within 40 degrees) away from zero, as they would after being pushed
    around by hand.

    ``realistic=True`` makes the motors behave like the real robot's
    (:mod:`robot.hardware.sim_profile`): each motor only turns inside its own
    duty band, forward is weaker than reverse, too much duty trips the
    H-bridge into a hum, and while M6 or M8 are powered their electrical noise
    now and then locks an encoder's bus or corrupts a reading. The motor
    outputs must then run the real H-bridge logic (power bands and soft
    start), so the plant sees the duty actually on the pins.

    Realistic mode also models a module as two motors pushing on one
    differential rather than each motor simply running at its own speed. Each
    motor's push is its free-running speed less its actual speed (a DC motor's
    torque falls as it speeds up), so a stronger motor drags a weaker one along
    rather than leaving it behind. The wheels are on the floor: tyre scrub
    resists steering (a stopped wheel needs ``SCRUB_STATIC`` of net push to
    start turning, and a turning one is slowed in proportion to its speed), so
    two slightly unequal motors only twist a wheel slowly, which the steering
    loop can hold. A coasting motor (both inputs low) pushes nothing; a
    braked one resists being turned.
    """

    STEER_RATE_AT_FULL_RAD_S = TAU * 3.0
    RESPONSE_TIME_S = 0.06
    # Realistic mode: the Nov 2026 steer_speed runs saw up to ~2400 deg/s, so the modules steer
    # about twice as fast per unit of motor speed, and react more slowly.
    REAL_STEER_RATE_AT_FULL_RAD_S = TAU * 6.0
    REAL_RESPONSE_TIME_S = 0.1
    STEER_INERTIA_S = 0.1         # how long a module takes to reach a new steering speed
    ROLL_INERTIA_S = 0.15         # ... and a wheel a new rolling speed
    SCRUB_STATIC = 0.06           # net steering push a stopped wheel on the floor needs before it turns
    SCRUB_VISCOUS = 1.0           # tyre scrub on a turning wheel, in proportion to its steering speed
    ROLL_DRAG = 0.1               # rolling resistance
    BRAKE = 2.0                   # how hard a braked motor resists being turned
    BUS_LOCK_PER_S = 0.5          # bus lock-ups a second per noisy motor that is powered
    BUS_LOCK_S = (0.2, 0.7)
    GLITCH_PER_S = 0.3            # corrupted readings a second per noisy motor that is powered

    def __init__(self, outputs: dict[str, MotorOutput], encoders: dict[str, SimEncoder],
                 seed: int = 1, realistic: bool = False) -> None:
        self._outputs = outputs
        self._encoders = encoders
        self._rng = random.Random(seed)
        self.realistic = realistic
        self._time_s = 0.0
        self._locked_until: dict[str, float] = {}   # encoder ID -> sim time its bus frees up
        self._noisy: list[tuple[str, MotorOutput]] = []
        self._states: dict[str, _ModuleState] = {}
        self._wiring: list[_Wiring] = []
        self._kinematics: SwerveDrive4Kinematics | None = None
        self._max_speed_mps = 1.0
        self.chassis_rate_rad_s = 0.0   # counter-clockwise
        self.chassis_heading_rad = 0.0
        self.chassis_vx_mps = 0.0       # robot frame: +x forward, +y left
        self.chassis_vy_mps = 0.0

    def configure(self, config: dict[str, Any]) -> None:
        offset = config["geometry"]["module_offset_m"]
        positions = {"FL": (offset, offset), "FR": (offset, -offset), "BL": (-offset, offset), "BR": (-offset, -offset)}
        self._kinematics = SwerveDrive4Kinematics(*(Translation2d(*positions[name]) for name in MODULE_NAMES))
        self._max_speed_mps = config["tuning"]["max_speed_mps"]
        self._wiring = []
        for name in MODULE_NAMES:
            module = config["modules"][name]
            if name not in self._states:
                self._states[name] = _ModuleState(
                    angle_rad=math.radians(self._rng.uniform(-40.0, 40.0)), zero_raw=module["offset"])
            self._wiring.append(_Wiring(
                self._states[name],
                module["motor_a"], self._output(config, module["motor_a"]), -1.0 if module["invert_a"] else 1.0,
                module["motor_b"], self._output(config, module["motor_b"]), -1.0 if module["invert_b"] else 1.0,
                self._encoders[module["encoder"]], -1.0 if module["invert_encoder"] else 1.0,
            ))
        self._noisy = [(motor_id, self._output(config, motor_id)) for motor_id in NOISY_MOTORS]
        self._write_encoders()

    def _output(self, config: dict[str, Any], motor_id: str) -> MotorOutput:
        return self._outputs[".".join(motor_channel(config, motor_id))]

    @staticmethod
    def _on_pins(output: MotorOutput) -> float:
        """The signed duty a motor output really puts on its pins (after power band and soft start)."""
        return getattr(output, "applied", output.output)

    def _motor_speed(self, motor_id: str, output: MotorOutput) -> float:
        """How fast a motor turns (signed, a fraction of an ideal motor at full power)."""
        if not self.realistic:
            return output.output
        return motor_speed(REAL_MOTORS[motor_id], self._on_pins(output))

    def step(self, dt: float) -> None:
        self._time_s += dt
        response = self.REAL_RESPONSE_TIME_S if self.realistic else self.RESPONSE_TIME_S
        full_rate = self.REAL_STEER_RATE_AT_FULL_RAD_S if self.realistic else self.STEER_RATE_AT_FULL_RAD_S
        blend = min(1.0, dt / response)
        wheels = []
        for w in self._wiring:
            if self.realistic:
                roll = self._step_module(w, dt)
                w.state.rate_rad_s = w.state.steer * full_rate
            else:
                a = self._motor_speed(w.motor_a, w.out_a) * w.sign_a
                b = self._motor_speed(w.motor_b, w.out_b) * w.sign_b
                w.state.rate_rad_s += ((a - b) / 2.0 * full_rate - w.state.rate_rad_s) * blend
                roll = (a + b) / 2.0
            w.state.angle_rad += w.state.rate_rad_s * dt
            wheels.append(SwerveModuleState(roll * self._max_speed_mps, Rotation2d(w.state.angle_rad)))
        if self._kinematics is not None and len(wheels) == len(MODULE_NAMES):
            speeds = self._kinematics.toChassisSpeeds(tuple(wheels))
            self.chassis_vx_mps, self.chassis_vy_mps = speeds.vx, speeds.vy
            self.chassis_rate_rad_s = speeds.omega
            self.chassis_heading_rad += self.chassis_rate_rad_s * dt
        if self.realistic:
            self._make_noise(dt)
        self._write_encoders()

    def place_module(self, name: str, angle_rad: float) -> None:
        """Put a module's wheel at ``angle_rad``, standing still, and update its encoder."""
        state = self._states[name]
        state.angle_rad = angle_rad
        state.rate_rad_s = state.steer = state.roll = 0.0
        self._write_encoders()

    def _push(self, motor_id: str, output: MotorOutput, sign: float, speed: float) -> float:
        """One motor's push on the differential (module frame) while turning at ``speed``."""
        if output.braking:
            return -self.BRAKE * speed
        duty = self._on_pins(output)
        if duty == 0.0:
            return 0.0                                  # coasting: both inputs low, no current
        return motor_speed(REAL_MOTORS[motor_id], duty) * sign - speed

    def _step_module(self, w: _Wiring, dt: float) -> float:
        """Advance one module's steering and rolling speeds; returns the rolling speed (share of top speed)."""
        s = w.state
        push_a = self._push(w.motor_a, w.out_a, w.sign_a, s.roll + s.steer)
        push_b = self._push(w.motor_b, w.out_b, w.sign_b, s.roll - s.steer)
        steer_push, roll_push = (push_a - push_b) / 2.0, (push_a + push_b) / 2.0
        if s.steer == 0.0 and abs(steer_push) <= self.SCRUB_STATIC:
            pass                                        # held by the tyre on the floor
        else:
            direction = math.copysign(1.0, s.steer if s.steer != 0.0 else steer_push)
            net = steer_push - self.SCRUB_VISCOUS * s.steer - self.SCRUB_STATIC * direction
            new = s.steer + net * dt / self.STEER_INERTIA_S
            s.steer = 0.0 if new * direction < 0.0 else new   # scrub stops a wheel; it never reverses it
        s.roll += (roll_push - self.ROLL_DRAG * s.roll) * dt / self.ROLL_INERTIA_S
        return s.roll

    def _make_noise(self, dt: float) -> None:
        """While M6 or M8 is powered, now and then lock an encoder's bus or corrupt one reading."""
        for encoder_id, until in list(self._locked_until.items()):
            if self._time_s >= until:
                self._encoders[encoder_id].fail = False
                del self._locked_until[encoder_id]
        powered = sum(1 for _, output in self._noisy if self._on_pins(output) != 0.0)
        if not powered:
            return
        encoder_ids = sorted(self._encoders)
        if self._rng.random() < self.BUS_LOCK_PER_S * powered * dt:
            encoder_id = self._rng.choice(encoder_ids)
            self._encoders[encoder_id].fail = True
            self._locked_until[encoder_id] = self._time_s + self._rng.uniform(*self.BUS_LOCK_S)
        if self._rng.random() < self.GLITCH_PER_S * powered * dt:
            self._encoders[self._rng.choice(encoder_ids)].glitch = self._rng.randrange(ENCODER_COUNTS)

    def _write_encoders(self) -> None:
        for w in self._wiring:
            counts = w.encoder_sign * w.state.angle_rad * ENCODER_TO_MODULE_RATIO / TAU * ENCODER_COUNTS
            w.encoder.raw = int(round(w.state.zero_raw + counts)) % ENCODER_COUNTS


class SimGyro:
    """Reports the simulated chassis' turning like an MPU-6050 lying flat (no bias, no noise)."""

    bus_path = "sim"

    def __init__(self, plant: SimPlant) -> None:
        self._plant = plant

    def read_rate_dps(self) -> float:
        return math.degrees(self._plant.chassis_rate_rad_s)

    def read_sample(self) -> dict[str, Any]:
        rate = round(self.read_rate_dps(), 2)
        return {"accel": [0.0, 0.0, 1.0], "gyro": [0.0, 0.0, rate], "temp": 30.0}

    def close(self) -> None:
        pass
