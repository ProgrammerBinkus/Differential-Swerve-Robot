"""The comparison robot on the field view: a second simulator fed the same driver inputs.

Connected to the real robot, it is the Real-motor sim: where the robot *should* be, if the sim is
right. Connected to the Real-motor sim, it is the ideal simulator: where perfect motors would have
taken it. It runs as its own hidden child process on its own ports, with its own config file.

While the robot is disabled the comparison is kept on top of it (same wheel angles, heading and
position, a few times a second). From the moment the robot is enabled it runs free on the same
commands, so the gap between the two shows what the robot's motors cost. It also restarts from the
robot whenever field forward is set again.

It is given the robot's settings (but not the pins, buses or zero offsets, which belong to real
hardware), so both run the same control code with the same settings. Tuning and mapping go over the
link, live. The rest (power bands, steering scale, twist) can't be changed over a link, so they are
written into the comparison's own config file and it restarts, which only happens while disabled.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Callable, Optional

from common.config import EDITABLE_SECTIONS, deep_update
from common.protocol import TCP_PORT, UDP_PORT, DriveCommand, MsgType
from station.link import RobotLink
from station.settings import DATA_DIR
from station.simulator import LocalSimulator
from station.windows import LOG_DIR

log = logging.getLogger(__name__)

GHOST_PORTS = (UDP_PORT + 100, TCP_PORT + 100)
GHOST_IDEAL_CONFIG_PATH = DATA_DIR / "comparison_ideal_config.json"
GHOST_REALISTIC_CONFIG_PATH = DATA_DIR / "comparison_realistic_config.json"
GHOST_LOG_PATH = LOG_DIR / "comparison_simulator.log"

KIND_FOR_CONNECTION = {"robot": "realistic", "realistic": "ideal"}   # none for the ideal simulator itself
LABELS = {"realistic": "Real-motor sim", "ideal": "ideal simulator"}
CONFIG_SKIP = ("hbridges", "encoders", "imu")   # real hardware only
SYNC_EVERY_S = 0.25
RESTART_EVERY_S = 3.0


def config_update(target: dict[str, Any], ghost: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """What the comparison simulator needs to run with ``target``'s settings: (over the link, file only).

    Pins and buses are left out, and each module keeps the simulator's own zero offset: the
    simulated encoders were set up from it, so changing it would turn every wheel.
    """
    live: dict[str, Any] = {}
    file_only: dict[str, Any] = {}
    for key, value in target.items():
        if key in CONFIG_SKIP:
            continue
        if key == "modules" and isinstance(value, dict):
            value = {name: {k: v for k, v in module.items() if k != "offset"} for name, module in value.items()}
            current = {name: {k: v for k, v in module.items() if k != "offset"}
                       for name, module in ghost.get("modules", {}).items()}
        else:
            current = ghost.get(key)
        if current != value:
            (live if key in EDITABLE_SECTIONS else file_only)[key] = value
    return live, file_only


def sync_message(telemetry: dict[str, Any], new_path: bool) -> Optional[dict[str, Any]]:
    """Put the comparison where the robot in ``telemetry`` is, or ``None`` if it isn't known yet."""
    modules = telemetry.get("modules") or {}
    angles = {name: m["angle"] for name, m in modules.items() if m and m.get("angle") is not None}
    if not angles:
        return None
    pose = telemetry.get("pose")
    return {"type": MsgType.SYNC_GHOST, "angles": angles,
            "heading": (telemetry.get("imu") or {}).get("heading"),
            "pose": [pose["x"], pose["y"]] if pose else [0.0, 0.0], "new_path": new_path}


class Ghost:
    """Starts, feeds and stops the comparison simulator."""

    def __init__(self, simulator: Optional[LocalSimulator] = None,
                 link_factory: Callable[[], RobotLink] = lambda: RobotLink("localhost", *GHOST_PORTS)) -> None:
        self._sim = simulator or LocalSimulator(GHOST_IDEAL_CONFIG_PATH, realistic_config_path=GHOST_REALISTIC_CONFIG_PATH,
                                                ports=GHOST_PORTS, log_path=GHOST_LOG_PATH)
        self._link_factory = link_factory
        self._link: Optional[RobotLink] = None
        self.kind: Optional[str] = None
        self._reset()

    def _reset(self) -> None:
        self.telemetry: Optional[dict[str, Any]] = None
        self._config: Optional[dict[str, Any]] = None
        self._sent_config: Optional[dict[str, Any]] = None
        self._written: Optional[dict[str, Any]] = None
        self._last_sync = -math.inf
        self._was_enabled = False
        self._target_epoch: Any = None
        self._started_at = -math.inf

    @property
    def label(self) -> str:
        return LABELS.get(self.kind or "", "")

    def set_kind(self, kind: Optional[str]) -> None:
        """``"realistic"``, ``"ideal"`` or ``None`` (no comparison: the simulator is stopped)."""
        if kind == self.kind:
            return
        self.stop()
        self.kind = kind
        if kind is not None:
            self._sim.set_realistic(kind == "realistic")
            self._start()
            self._link = self._link_factory()

    def _start(self) -> None:
        self._started_at = time.monotonic()
        message = self._sim.start()
        log.info("Comparison (%s): %s", self.label, message)

    def stop(self) -> None:
        if self._link is not None:
            self._link.close()
            self._link = None
        self._sim.stop()
        self.kind = None
        self._reset()

    def update(self, command: DriveCommand, target: Optional[dict[str, Any]],
               target_config: Optional[dict[str, Any]], now: float) -> None:
        """One station tick: the same command as the robot gets, its settings, and syncing to it."""
        link = self._link
        if link is None:
            return
        if not self._sim.running and now - self._started_at > RESTART_EVERY_S:
            self._sim.check()
            self._start()
        for msg in link.poll():
            kind = msg.get("type")
            if kind == MsgType.TELEMETRY:
                self.telemetry = msg
            elif kind == MsgType.CONFIG and isinstance(msg.get("config"), dict):
                self._config = msg["config"]
                self._sent_config = None
            elif kind == MsgType.RESULT and not msg.get("ok"):
                log.warning("Comparison simulator refused the robot's settings: %s %s", msg.get("message"),
                            msg.get("errors"))
        enabled = command.enabled
        if target_config and self._config and link.control_connected and not enabled:
            live, file_only = config_update(target_config, self._config)
            if file_only and file_only != self._written:
                self._rewrite_config(file_only, live)
                return
            if live and live != self._sent_config:
                link.send_control({"type": MsgType.SET_CONFIG, "tag": "comparison", "config": live})
                self._sent_config = live
        link.set_command(command)
        if target is not None and link.control_connected:
            epoch = (target.get("pose") or {}).get("epoch")
            new_path = (enabled and not self._was_enabled) or epoch != self._target_epoch
            if new_path or (not enabled and now - self._last_sync >= SYNC_EVERY_S):
                msg = sync_message(target, new_path)
                if msg is not None and link.send_control(msg):
                    self._last_sync = now
                    self._target_epoch = epoch
                    self._was_enabled = enabled
        if not enabled:
            self._was_enabled = False

    def _rewrite_config(self, file_only: dict[str, Any], live: dict[str, Any]) -> None:
        """Settings a link can't change: put them in the comparison's config file and restart it."""
        config = dict(self._config or {})
        for part in (file_only, live):
            for key, value in part.items():
                if key == "modules":
                    merged = {name: dict(m) for name, m in config.get("modules", {}).items()}
                    deep_update(merged, value)
                    value = merged
                config[key] = value
        self._sim.stop()
        try:
            from robot.config_store import ConfigStore
            ConfigStore(self._sim.config_path).save(config)
        except Exception as exc:   # a bad file would only stop the comparison, never the robot
            log.warning("Could not write the comparison simulator's settings: %s", exc)
        self._written = file_only
        self._config = self.telemetry = None
        self._start()
        log.info("Comparison restarted with the robot's %s", ", ".join(file_only))

    def view_state(self) -> Optional[dict[str, Any]]:
        """What the field view draws: wheels, heading and position, or ``None`` while it isn't running."""
        if self._link is None or not self._link.telemetry_alive or not self.telemetry:
            return None
        pose = self.telemetry.get("pose")
        return {"modules": self.telemetry.get("modules"), "heading": (self.telemetry.get("imu") or {}).get("heading"),
                "pose": pose, "label": self.label}
