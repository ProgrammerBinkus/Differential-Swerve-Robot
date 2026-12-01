"""The built-in robot simulator behind the "Simulator" connection mode.

It is the robot program itself (``robot --sim``), run as a hidden child
process that listens on localhost. It keeps its own config file in AppData,
so its zero offsets, mapping and tuning never mix with the real robot's.

The "realistic" simulator is the same program with ``--realistic``: its motors
behave like the real robot's AT8236 boards. It has a config file of its own,
which starts out with the real robot's mapping, power bands and tuning.
"""

from __future__ import annotations

import logging
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import IO, Optional

from common.protocol import TCP_PORT, UDP_PORT
from station.settings import DATA_DIR
from station.windows import IS_WINDOWS, LOG_DIR, ChildJob

log = logging.getLogger(__name__)

SIMULATOR_CONFIG_PATH = DATA_DIR / "simulator_config.json"
REALISTIC_SIMULATOR_CONFIG_PATH = DATA_DIR / "simulator_realistic_config.json"
SIMULATOR_LOG_PATH = LOG_DIR / "simulator.log"
RUN_SIMULATOR_FLAG = "--run-simulator"   # the packaged app runs as the simulator when given this
START_FAILED = "Could not start the built-in simulator"
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CREATE_NO_WINDOW = 0x08000000


def robot_ports_in_use(port: int = UDP_PORT) -> bool:
    """True if something on this computer (a simulator started by hand, say) already has the robot's port."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("", port))
    except OSError:
        return True
    finally:
        probe.close()
    return False


def simulator_command(config_path: Path, realistic: bool = False,
                      ports: tuple[int, int] = (UDP_PORT, TCP_PORT)) -> list[str]:
    extra = ["--udp-port", str(ports[0]), "--tcp-port", str(ports[1])] if ports != (UDP_PORT, TCP_PORT) else []
    extra += ["--realistic"] if realistic else []
    if getattr(sys, "frozen", False):
        return [sys.executable, RUN_SIMULATOR_FLAG, "--config", str(config_path), *extra]
    return [sys.executable, str(_PROJECT_ROOT / "main.py"), "robot", "--sim", "--config", str(config_path), *extra]


class LocalSimulator:
    """Starts, watches and stops the simulator child process."""

    PORT_RELEASE_TIMEOUT_S = 0.5

    def __init__(self, config_path: Path = SIMULATOR_CONFIG_PATH, realistic: bool = False,
                 realistic_config_path: Path = REALISTIC_SIMULATOR_CONFIG_PATH,
                 ports: tuple[int, int] = (UDP_PORT, TCP_PORT), log_path: Optional[Path] = None) -> None:
        self.ports = ports
        self._log_path = log_path or SIMULATOR_LOG_PATH
        self._ideal_config_path = config_path
        self._realistic_config_path = realistic_config_path
        self.realistic = realistic
        self._config_path = realistic_config_path if realistic else config_path
        self._process: Optional[subprocess.Popen] = None
        self._job: Optional[ChildJob] = None
        self._log_file: Optional[IO[bytes]] = None

    def set_realistic(self, realistic: bool) -> None:
        """Choose the ideal or the realistic simulator; a running one of the other kind is stopped."""
        if realistic == self.realistic:
            return
        self.stop()
        self.realistic = realistic
        self._config_path = self._realistic_config_path if realistic else self._ideal_config_path

    @property
    def config_path(self) -> Path:
        return self._config_path

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> str:
        """Start the simulator unless one is already running. Returns a message for the terminal."""
        kind = "realistic simulator" if self.realistic else "simulator"
        if self.running:
            return f"Built-in {kind} already running"
        if robot_ports_in_use(self.ports[0]):
            return "Using the simulator already running on this computer"
        try:
            self._config_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(self._log_path, "ab")
            self._process = subprocess.Popen(
                simulator_command(self._config_path, self.realistic, self.ports), cwd=str(_PROJECT_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=self._log_file, stderr=subprocess.STDOUT,
                creationflags=_CREATE_NO_WINDOW if IS_WINDOWS else 0,
            )
        except OSError as exc:
            log.error("Could not start the simulator: %s", exc)
            self._cleanup()
            return f"{START_FAILED}: {exc}"
        self._job = ChildJob(int(self._process._handle)) if IS_WINDOWS else None
        log.info("Started the %s (pid %d)", kind, self._process.pid)
        return f"Starting the built-in {kind}"

    def check(self) -> Optional[str]:
        """A message if the simulator stopped on its own since the last check, else ``None``."""
        if self._process is None or self._process.poll() is None:
            return None
        code = self._process.returncode
        self._cleanup()
        return f"The built-in simulator stopped (exit code {code}). Details: {self._log_path}"

    def stop(self) -> None:
        if self._process is None:
            return
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._process.kill()
            log.info("Stopped the simulator")
        self._cleanup()
        # Closing the job ends the simulator's own child too, a moment later. Wait (briefly) for it to
        # let go of the robot ports, so an immediate restart doesn't mistake it for a running simulator.
        deadline = time.monotonic() + self.PORT_RELEASE_TIMEOUT_S
        while robot_ports_in_use(self.ports[0]) and time.monotonic() < deadline:
            time.sleep(0.02)

    def _cleanup(self) -> None:
        if self._job is not None:
            self._job.close()  # also ends anything the simulator started
            self._job = None
        if self._log_file is not None:
            self._log_file.close()
            self._log_file = None
        self._process = None
