"""The AT8236 channel logic, with fake PWM and GPIO objects."""

from robot.hardware.motor import HBridgeChannel


class FakePwm:
    def __init__(self):
        self.duty_cycle = 0.0


class FakePin:
    def __init__(self):
        self.value = False

    def write(self, value):
        self.value = value


def channel():
    pwm, pin = FakePwm(), FakePin()
    return HBridgeChannel("HB1.A", pwm, pin), pwm, pin


def test_forward_and_reverse():
    motor, pwm, pin = channel()
    motor.set(0.3)
    assert (pin.value, pwm.duty_cycle) == (False, 0.3)       # IN2 low, IN1 30%: forward/coast
    motor.set(-0.3)
    assert (pin.value, round(pwm.duty_cycle, 6)) == (True, 0.7)  # IN2 high, IN1 70%: 30% reverse


def test_brake_drives_both_inputs_high_and_driving_resumes_after():
    motor, pwm, pin = channel()
    motor.set(0.5)
    motor.brake()
    assert (pin.value, pwm.duty_cycle, motor.braking) == (True, 1.0, True)
    motor.set(0.2)
    assert (pin.value, pwm.duty_cycle, motor.braking) == (False, 0.2, False)
    motor.stop()
    assert (pin.value, pwm.duty_cycle) == (False, 0.0)       # both low: coast


def test_each_direction_maps_onto_its_power_band():
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.6, 0.8), reverse_band=(0.15, 0.4), ramp_per_s=None)
    motor.set(0.5)
    assert (pin.value, round(pwm.duty_cycle, 6)) == (False, 0.7)   # halfway through 60-80%
    motor.set(1.0)
    assert round(pwm.duty_cycle, 6) == 0.8                          # never past the max
    motor.set(-1.0)
    assert (pin.value, round(pwm.duty_cycle, 6)) == (True, 0.6)    # 40% reverse
    motor.set(-0.01)
    assert (pin.value, pwm.duty_cycle) == (False, 0.0)              # inside the deadzone: off
    assert motor.output == -0.01


def test_invalid_power_band_is_rejected():
    from common.config import default_config, validate_config
    config = default_config()
    config["tuning"].update(forward_start=0.8, forward_max=0.6)
    assert any("Forward power start" in e for e in validate_config(config))


def test_power_rises_at_the_ramp_rate_and_falls_at_once(monkeypatch):
    import robot.hardware.motor as motor_module
    clock = [100.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: clock[0])
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.0, 1.0), reverse_band=(0.0, 1.0), ramp_per_s=5.0)
    motor.set(0.8)                       # first call: no time has passed, nothing applied yet
    assert pwm.duty_cycle == 0.0
    for _ in range(4):                   # 4 loops of 10 ms at 5/s: +0.05 each
        clock[0] += 0.01
        motor.set(0.8)
    assert round(pwm.duty_cycle, 6) == 0.2
    clock[0] += 0.01
    motor.set(0.1)                       # less power: at once
    assert round(pwm.duty_cycle, 6) == 0.1
    clock[0] += 0.01
    motor.set(-0.8)                      # reversing starts again from zero, then ramps
    assert pin.value is True and round(pwm.duty_cycle, 6) == 0.95  # 5% reverse
    clock[0] += 0.01
    motor.set(-0.8)
    assert round(pwm.duty_cycle, 6) == 0.9                         # 10% reverse


def test_a_long_gap_does_not_let_the_power_jump(monkeypatch):
    import robot.hardware.motor as motor_module
    clock = [0.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: clock[0])
    motor, pwm, _ = channel()
    motor.configure(forward_band=(0.0, 1.0), reverse_band=(0.0, 1.0), ramp_per_s=5.0)
    motor.set(0.0)
    clock[0] += 10.0
    motor.set(1.0)
    assert round(pwm.duty_cycle, 6) == 0.25                       # at most 50 ms' worth


def test_brake_resets_the_ramp(monkeypatch):
    import robot.hardware.motor as motor_module
    clock = [0.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: clock[0])
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.0, 1.0), reverse_band=(0.0, 1.0), ramp_per_s=5.0)
    motor.set(0.5)
    for _ in range(20):
        clock[0] += 0.01
        motor.set(0.5)
    assert round(pwm.duty_cycle, 6) == 0.5
    motor.brake()
    clock[0] += 0.01
    motor.set(0.5)
    assert pin.value is False and round(pwm.duty_cycle, 6) == 0.05


def test_burst_mode_pulses_small_commands_at_the_burst_power(monkeypatch):
    import robot.hardware.motor as motor_module
    now = [0.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: now[0])
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.6, 0.8), reverse_band=(0.2, 0.4), ramp_per_s=5.0,
                    burst_below=0.2, burst_period_s=0.04)
    on = []
    for step in range(8):                      # one 40 ms burst period, 5 ms steps
        now[0] = step * 0.005
        motor.set(0.05)                        # a quarter of burst_below: on a quarter of the time
        on.append(motor.applied)
    assert [round(x, 6) for x in on[:2]] == [0.64, 0.64]            # the power a 0.2 command gets: 0.6 + 0.2 * (0.8 - 0.6)
    assert on[2:] == [0.0] * 6                 # coasting the rest of the period
    now[0] = 0.0
    motor.set(-0.15)
    assert round(motor.applied, 6) == -0.24    # reverse bursts at its own band's power, at once (no ramp)


def test_burst_mode_leaves_bigger_commands_and_off_alone(monkeypatch):
    import robot.hardware.motor as motor_module
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: 0.0)
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.0, 1.0), reverse_band=(0.0, 1.0), ramp_per_s=None, burst_below=0.2)
    motor.set(0.5)
    assert motor.applied == 0.5
    motor.set(0.01)                            # under the 2% deadzone: still off
    assert motor.applied == 0.0
    motor.configure(forward_band=(0.0, 1.0), reverse_band=(0.0, 1.0), ramp_per_s=None)
    motor.set(0.05)
    assert motor.applied == 0.05               # burst mode off by default


def test_soft_start_can_begin_at_the_band_start(monkeypatch):
    import robot.hardware.motor as motor_module
    now = [0.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: now[0])
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.6, 0.8), reverse_band=(0.2, 0.4), ramp_per_s=5.0)
    motor.set(0.0)
    now[0] = 0.005
    motor.set(1.0)
    assert round(motor.applied, 6) == 0.025                   # default: ramps up from zero
    motor.stop()
    motor.configure(forward_band=(0.6, 0.8), reverse_band=(0.2, 0.4), ramp_per_s=5.0, ramp_from_start=True)
    now[0] = 0.010
    motor.set(1.0)
    assert round(motor.applied, 6) == 0.625                   # jumps to the 0.6 start, then ramps
    motor.stop()
    now[0] = 0.015
    motor.set(-0.1)
    assert round(motor.applied, 6) == -0.22                   # a target below the ramp step: reached at once


def test_a_driving_motor_coasts_before_it_reverses(monkeypatch):
    import robot.hardware.motor as motor_module
    now = [0.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: now[0])
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.6, 0.8), reverse_band=(0.2, 0.4), ramp_per_s=None, reverse_coast_s=0.2)
    motor.set(1.0)
    assert motor.applied == 0.8                               # really driving forward
    now[0] = 0.1
    motor.set(-1.0)
    assert motor.applied == 0.0 and pwm.duty_cycle == 0.0     # reversed too soon: coasting
    now[0] = 0.19
    motor.set(-1.0)
    assert motor.applied == 0.0                               # still within 0.2 s of the last drive
    now[0] = 0.21
    motor.set(-1.0)
    assert motor.applied == -0.4                              # spun down: reverse drive allowed
    now[0] = 0.22
    motor.set(-0.5)
    assert round(motor.applied, 6) == -0.3                    # same direction: no coast


def test_reversing_is_immediate_when_the_coast_is_off_or_the_motor_was_not_driving(monkeypatch):
    import robot.hardware.motor as motor_module
    now = [0.0]
    monkeypatch.setattr(motor_module.time, "monotonic", lambda: now[0])
    motor, pwm, pin = channel()
    motor.configure(forward_band=(0.6, 0.8), reverse_band=(0.2, 0.4), ramp_per_s=None)
    motor.set(1.0)
    now[0] = 0.01
    motor.set(-1.0)
    assert motor.applied == -0.4                              # coast off (default)
    motor2, _, _ = channel()
    motor2.configure(forward_band=(0.6, 0.8), reverse_band=(0.2, 0.4), ramp_per_s=None, reverse_coast_s=0.2)
    motor2.set_raw(0.3)                                       # below the band start: not really driving
    now[0] = 0.02
    motor2.set(-1.0)
    assert motor2.applied == -0.4
