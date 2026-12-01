import sys
from pathlib import Path

from station.simulator import RUN_SIMULATOR_FLAG, simulator_command


def test_source_run_starts_the_robot_program_in_sim_mode(tmp_path):
    command = simulator_command(tmp_path / "sim.json")
    assert command[0] == sys.executable
    assert Path(command[1]).name == "main.py"
    assert command[2:4] == ["robot", "--sim"]
    assert command[-2:] == ["--config", str(tmp_path / "sim.json")]


def test_packaged_app_runs_itself_as_the_simulator(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    command = simulator_command(tmp_path / "sim.json")
    assert command[:2] == [sys.executable, RUN_SIMULATOR_FLAG]


def test_realistic_mode_adds_the_flag(tmp_path, monkeypatch):
    assert "--realistic" not in simulator_command(tmp_path / "sim.json")
    assert simulator_command(tmp_path / "sim.json", realistic=True)[-1] == "--realistic"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert simulator_command(tmp_path / "sim.json", realistic=True)[-1] == "--realistic"


def test_switching_kind_uses_its_own_config_file(tmp_path, monkeypatch):
    import subprocess

    from station import simulator
    monkeypatch.setattr(simulator, "robot_ports_in_use", lambda port=0: False)
    monkeypatch.setattr(simulator, "SIMULATOR_LOG_PATH", tmp_path / "sim.log")
    commands = []

    def record(command, **kwargs):
        commands.append(command)
        raise FileNotFoundError("not really starting")
    monkeypatch.setattr(subprocess, "Popen", record)
    sim = simulator.LocalSimulator(tmp_path / "ideal.json", realistic_config_path=tmp_path / "real.json")
    sim.start()
    sim.set_realistic(True)
    assert sim.start().startswith(simulator.START_FAILED)
    assert str(tmp_path / "ideal.json") in commands[0] and "--realistic" not in commands[0]
    assert str(tmp_path / "real.json") in commands[1] and commands[1][-1] == "--realistic"


def test_a_failed_launch_reports_instead_of_crashing(tmp_path, monkeypatch):
    import subprocess

    from station import simulator
    monkeypatch.setattr(simulator, "robot_ports_in_use", lambda port=0: False)
    monkeypatch.setattr(simulator, "SIMULATOR_LOG_PATH", tmp_path / "sim.log")

    def refuse(*args, **kwargs):
        raise FileNotFoundError("python.exe not found")
    monkeypatch.setattr(subprocess, "Popen", refuse)
    sim = simulator.LocalSimulator(tmp_path / "sim.json")
    message = sim.start()
    assert message.startswith(simulator.START_FAILED)
    assert not sim.running
