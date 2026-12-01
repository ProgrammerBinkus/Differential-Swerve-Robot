"""The dashed comparison robot: what it is told, how it is kept on the robot, and how it is drawn."""

import math

import pytest

from common.config import default_config
from common.protocol import DriveCommand, MsgType
from robot.robot import Robot
from station.ghost import Ghost, config_update, sync_message
from station.views.field_view import FieldView

DT = 0.005


# ----------------------------------------------------------------------- settings

def test_settings_split_into_live_and_file_only():
    ghost = default_config()
    target = default_config()
    target["tuning"]["steer_kp"] = 3.0
    target["motor_bands"] = {"M6": {"forward": [0.72, 0.85]}}
    target["modules"]["BR"]["offset"] = 1234                  # the robot's zero: never copied
    target["hbridges"]["HB1"]["A"]["pwm"] = "something else"   # pins: never copied
    live, file_only = config_update(target, ghost)
    assert live == {"tuning": target["tuning"]}
    assert file_only == {"motor_bands": target["motor_bands"]}


def test_nothing_to_send_when_they_match():
    config = default_config()
    assert config_update(config, default_config()) == ({}, {})


def test_mapping_goes_live_without_offsets():
    ghost, target = default_config(), default_config()
    target["modules"]["FL"]["invert_a"] = not ghost["modules"]["FL"]["invert_a"]
    live, _ = config_update(target, ghost)
    assert "offset" not in live["modules"]["FL"] and live["modules"]["FL"]["invert_a"] == target["modules"]["FL"]["invert_a"]


def test_sync_message_from_telemetry():
    telemetry = {"modules": {"FL": {"angle": 30.0}, "FR": {"angle": None}},
                 "imu": {"heading": 12.0}, "pose": {"x": 1.0, "y": -2.0, "epoch": 3}}
    msg = sync_message(telemetry, new_path=True)
    assert msg == {"type": MsgType.SYNC_GHOST, "angles": {"FL": 30.0}, "heading": 12.0, "pose": [1.0, -2.0],
                   "new_path": True}
    assert sync_message({"modules": {}}, False) is None
    assert sync_message({"modules": {"FL": {"angle": 1.0}}, "imu": {}}, False)["pose"] == [0.0, 0.0]   # real robot


# ------------------------------------------------------------------ the robot side

@pytest.fixture
def sim(tmp_path):
    bot = Robot(tmp_path / "cfg.json", simulate=True, udp_port=0, tcp_port=0)
    bot.feed = DriveCommand(seq=1)
    bot._receiver.poll = lambda now: bot.feed
    bot.clock = 0.0
    yield bot
    bot._shutdown()


def run(bot, seconds, **command):
    bot.feed = DriveCommand(seq=1, **command)
    for _ in range(round(seconds / DT)):
        bot.clock += DT
        bot._step(bot.clock, DT)


def test_sync_puts_the_simulator_where_the_robot_is(sim):
    run(sim, 2.0)                                     # gyro calibrates
    sim._sync_ghost({"angles": {"FL": 150.0, "BR": -100.0}, "heading": 45.0, "pose": [1.5, -0.5], "new_path": True})
    run(sim, 0.05, enabled=False)
    angles = {m.name: math.degrees(m.angle_rad) for m in sim._drivetrain.modules}
    assert angles["FL"] == pytest.approx(150.0, abs=0.5)    # beyond 90 degrees: not folded back
    assert angles["BR"] == pytest.approx(-100.0, abs=0.5)
    assert sim._hardware.imu.heading_deg == pytest.approx(45.0, abs=0.5)
    assert (sim._pose_x, sim._pose_y) == (1.5, -0.5) and sim._pose_epoch == 1
    run(sim, 0.5, enabled=True)                       # and it holds them once enabled
    assert math.degrees(sim._drivetrain.modules[0].angle_rad) == pytest.approx(150.0, abs=3.0)


# --------------------------------------------------------------- the station side

class FakeLink:
    def __init__(self):
        self.sent, self.commands, self.inbox = [], [], []
        self.control_connected = self.telemetry_alive = True

    def poll(self):
        out, self.inbox = self.inbox, []
        return out

    def send_control(self, msg):
        self.sent.append(msg)
        return True

    def set_command(self, command):
        self.commands.append(command)

    def close(self):
        pass


class FakeSim:
    running, realistic = True, False
    config_path = None

    def set_realistic(self, realistic):
        self.realistic = realistic

    def start(self):
        return "started"

    def stop(self):
        pass

    def check(self):
        return None


def make_ghost():
    link = FakeLink()
    ghost = Ghost(FakeSim(), link_factory=lambda: link)
    ghost.set_kind("realistic")
    return ghost, link


TARGET = {"modules": {"FL": {"angle": 10.0}}, "imu": {"heading": 0.0}, "pose": None}


def test_follows_the_robot_while_disabled_then_runs_free():
    ghost, link = make_ghost()
    ghost.update(DriveCommand(enabled=False), TARGET, None, now=0.0)
    ghost.update(DriveCommand(enabled=False), TARGET, None, now=0.1)    # too soon to sync again
    ghost.update(DriveCommand(enabled=False), TARGET, None, now=0.3)
    syncs = [m for m in link.sent if m["type"] == MsgType.SYNC_GHOST]
    assert len(syncs) == 2
    ghost.update(DriveCommand(enabled=True, vx=0.5), TARGET, None, now=0.4)   # enabling: one last sync, a new path
    ghost.update(DriveCommand(enabled=True, vx=0.5), TARGET, None, now=1.0)
    ghost.update(DriveCommand(enabled=True, vx=0.5), TARGET, None, now=2.0)
    syncs = [m for m in link.sent if m["type"] == MsgType.SYNC_GHOST]
    assert len(syncs) == 3 and syncs[-1]["new_path"]
    assert link.commands[-1].vx == 0.5                # the same command the robot gets


def test_sends_the_robots_tuning_while_disabled():
    ghost, link = make_ghost()
    target_config, ghost_config = default_config(), default_config()
    target_config["tuning"]["steer_kp"] = 3.0
    link.inbox.append({"type": MsgType.CONFIG, "config": ghost_config})
    ghost.update(DriveCommand(enabled=False), None, target_config, now=0.0)
    ghost.update(DriveCommand(enabled=False), None, target_config, now=0.1)
    sets = [m for m in link.sent if m["type"] == MsgType.SET_CONFIG]
    assert len(sets) == 1 and sets[0]["config"]["tuning"]["steer_kp"] == 3.0


def test_comparison_is_drawn_with_its_gap(tk_root):
    view = FieldView(tk_root)
    modules = {"FL": {"angle": 10.0, "drive": 0.0}}
    view.update_ghost({"modules": {"FL": {"angle": 25.0}}, "heading": 5.0, "pose": {"x": 0.3, "y": 0.4, "epoch": 1},
                       "label": "ideal simulator"})
    view.update_state(modules, 0.0, {"x": 0.0, "y": 0.0, "epoch": 1}, 0.12)
    text = view.comparison_text()
    assert "ideal simulator" in text and "0.50 m away" in text and "heading +5°" in text and "15°" in text
    view.update_ghost(None)
    view.update_state(modules, 0.0, None, 0.12)
    assert view.comparison_text() == ""
    view.destroy()
