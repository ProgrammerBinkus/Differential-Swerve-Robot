"""The Wiring tab's data: header pins from common/config.py, motor and wheel names from the robot."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from common.config import HBRIDGE_CHANNELS, HBRIDGE_IDS, default_config
from station.windows import resource_path

log = logging.getLogger(__name__)

PLACEHOLDER = "__WIRING__"

BUILT_ROBOT_NAMES: dict[str, Any] = {
    "motors": {
        "M1": {"hbridge": "HB1", "channel": "B"}, "M2": {"hbridge": "HB1", "channel": "A"},
        "M3": {"hbridge": "HB2", "channel": "B"}, "M4": {"hbridge": "HB2", "channel": "A"},
        "M5": {"hbridge": "HB3", "channel": "B"}, "M6": {"hbridge": "HB3", "channel": "A"},
        "M7": {"hbridge": "HB4", "channel": "A"}, "M8": {"hbridge": "HB4", "channel": "B"},
    },
    "modules": {
        "FL": {"motor_a": "M3", "motor_b": "M2", "encoder": "E2"},
        "FR": {"motor_a": "M4", "motor_b": "M5", "encoder": "E3"},
        "BL": {"motor_a": "M1", "motor_b": "M8", "encoder": "E1"},
        "BR": {"motor_a": "M6", "motor_b": "M7", "encoder": "E4"},
    },
}


def names_from_config(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "motors": {motor: {key: entry[key] for key in ("hbridge", "channel")}
                   for motor, entry in config["motors"].items()},
        "modules": {name: {key: module[key] for key in ("motor_a", "motor_b", "encoder")}
                    for name, module in config["modules"].items()},
    }


def page_data(names: dict[str, Any]) -> dict[str, Any]:
    pins = default_config()
    return {"hbridges": pins["hbridges"], "encoders": pins["encoders"], "imu": pins["imu"], **names}


def render_page(names: dict[str, Any]) -> str:
    template = resource_path("wiring.html").read_text(encoding="utf-8")
    return template.replace(PLACEHOLDER, json.dumps(page_data(names)))


def pin_differences(config: dict[str, Any]) -> list[str]:
    """H-bridge pins where the robot's own configuration disagrees with the diagram."""
    drawn = default_config()["hbridges"]
    differences = []
    for hbridge in HBRIDGE_IDS:
        for channel in HBRIDGE_CHANNELS:
            for signal, input_number in (("pwm", 1), ("dir", 2)):
                expected = drawn[hbridge][channel][signal]["header_pin"]
                actual = config["hbridges"][hbridge][channel][signal].get("header_pin")
                if actual != expected:
                    differences.append(f"{hbridge} {channel}IN{input_number}: robot uses pin {actual}, "
                                       f"diagram shows pin {expected}")
    return differences


def load_names(path: Path) -> dict[str, Any]:
    try:
        return names_from_config(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return BUILT_ROBOT_NAMES
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log.warning("Ignoring unreadable %s: %s", path, exc)
        return BUILT_ROBOT_NAMES


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)
