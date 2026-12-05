from robot.hardware import open_hardware
from robot.hardware.sim_profile import robot_like_config
from tools.signal_map import run, verdict


def test_verdicts():
    assert verdict("FL", {"FL": 40.0, "FR": 0.0, "BL": 1.0, "BR": 0.0}) == "ok"
    assert verdict("FL", {"FL": 2.0, "FR": 0.0, "BL": 1.0, "BR": 0.0}) == "NOTHING MOVED"
    assert verdict("FL", {"FL": 0.0, "FR": 50.0, "BL": 0.0, "BR": 0.0}) == "MOVED THE WRONG WHEEL: FR"
    assert verdict("FL", {"FL": 30.0, "FR": 50.0, "BL": 0.0, "BR": 0.0}) == "ok, but also moved FR"


def test_dry_run_on_the_real_motor_sim_moves_only_the_own_wheel():
    config = robot_like_config()
    hardware = open_hardware(config, simulate=True, realistic=True)
    hardware.apply_tuning(config)
    report = run(config, hardware, log=lambda _: None)
    assert set(report) == {f"M{i}" for i in range(1, 9)}
    for motor, by_direction in report.items():
        for direction, result in by_direction.items():
            assert "WRONG WHEEL" not in result, (motor, direction, result)
