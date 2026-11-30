"""The Motors tab: manual duties, safety resets and the steering rate readout."""

from common.config import MOTOR_IDS, default_config
from station.views.motors_tab import MotorsTab, wrap_deg


def test_wrap_deg():
    assert wrap_deg(350.0) == -10.0
    assert wrap_deg(-190.0) == 170.0


def test_only_ticked_motors_get_their_duty_and_stop_all_resets(tk_root):
    tab = MotorsTab(tk_root, toggle_enable=lambda: None)
    tab.load(default_config())
    assert set(tab.duties()) == set(MOTOR_IDS) and not any(tab.duties().values())
    tab._rows["M6"].duty.set(-0.4)
    assert tab.duties()["M6"] == 0.0                  # not ticked yet: stays off
    tab._rows["M6"].on.set(True)
    tab._rows["M7"].on.set(True)
    tab._rows["M7"].duty.set(0.3)
    assert tab.duties()["M6"] == -0.4 and tab.duties()["M7"] == 0.3
    tab.load(default_config())                        # a config refresh keeps what was set
    assert tab.duties()["M6"] == -0.4
    tab.stop_all()
    assert not any(tab.duties().values())
    assert not tab._rows["M6"].on.get()
    tab.destroy()


def test_steering_rate_from_telemetry(tk_root):
    now = [10.0]
    tab = MotorsTab(tk_root, toggle_enable=lambda: None, clock=lambda: now[0])
    tab.add_telemetry({"modules": {"FL": {"angle": 170.0}}})
    now[0] += 0.5
    tab.add_telemetry({"modules": {"FL": {"angle": -170.0}}})   # crossed 180: +20 deg, not -340
    assert tab.rate("FL") == 40.0
    tab.destroy()
