"""The Wiring tab: its pins follow common/config.py and its names follow the robot."""

import json
import re

import pytest

from common.config import default_config
from station.views.wiring_tab import WiringTab
from station.wiring import (
    BUILT_ROBOT_NAMES, PLACEHOLDER, load_names, names_from_config, page_data, pin_differences, render_page,
)


def drawn_config(html):
    return json.loads(re.search(r"^const CFG = (.*);$", html, re.MULTILINE).group(1))


@pytest.fixture
def tab(tk_root, tmp_path):
    tab = WiringTab(tk_root, on_space=lambda: None, data_dir=tmp_path)
    tab.pane.start = lambda: None
    yield tab
    tab.destroy()


def test_page_draws_the_pins_the_robot_code_uses():
    html = render_page(BUILT_ROBOT_NAMES)
    assert PLACEHOLDER not in html
    drawn = drawn_config(html)
    config = default_config()
    assert drawn["hbridges"] == config["hbridges"]
    assert drawn["encoders"] == config["encoders"]
    assert drawn["imu"] == config["imu"]


def test_no_header_pin_is_used_twice_or_is_a_power_pin():
    data = page_data(BUILT_ROBOT_NAMES)
    pins = [channel[signal]["header_pin"] for bridge in data["hbridges"].values()
            for channel in bridge.values() for signal in ("pwm", "dir")]
    pins += [encoder[key] for encoder in data["encoders"].values() for key in ("sda_pin", "scl_pin")]
    assert len(pins) == len(set(pins)) == 24
    assert not set(pins) & {1, 2, 4, 6, 9, 14, 17, 20, 25, 30, 34, 39}


def test_built_robot_names_cover_every_motor_once():
    slots = [(entry["hbridge"], entry["channel"]) for entry in BUILT_ROBOT_NAMES["motors"].values()]
    assert len(set(slots)) == 8
    motors = [module[key] for module in BUILT_ROBOT_NAMES["modules"].values() for key in ("motor_a", "motor_b")]
    assert sorted(motors) == sorted(BUILT_ROBOT_NAMES["motors"])


def test_names_from_the_robot_are_drawn_and_remembered(tab, tmp_path):
    tab.show()
    config = default_config()
    tab.load(config)
    assert drawn_config(tab.page_path.read_text(encoding="utf-8"))["motors"] == names_from_config(config)["motors"]
    assert load_names(tmp_path / "wiring_names.json") == names_from_config(config)


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"motors": 3, "modules": {}}'])
def test_a_damaged_names_file_falls_back_to_the_built_robot(tmp_path, text):
    path = tmp_path / "wiring_names.json"
    path.write_text(text, encoding="utf-8")
    assert load_names(path) == BUILT_ROBOT_NAMES


def test_pin_differences_name_the_input_and_both_pins():
    config = default_config()
    assert pin_differences(config) == []
    config["hbridges"]["HB2"]["A"]["dir"]["header_pin"] = 15
    assert pin_differences(config) == ["HB2 AIN2: robot uses pin 15, diagram shows pin 13"]
