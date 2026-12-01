"""Start the robot: ``python -m robot`` (add ``--sim`` to run without hardware)."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
from pathlib import Path

from common.config import ConfigError
from common.protocol import TCP_PORT, UDP_PORT
from common.timing import request_steady_timers
from robot.hardware import HardwareError

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="robot", description="Differential swerve robot control loop.")
    parser.add_argument("--sim", action="store_true", help="simulate motors and encoders (no hardware needed)")
    parser.add_argument("--realistic", action="store_true",
                        help="with --sim: make the simulated motors behave like the real robot's AT8236 boards")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "robot_config.json",
                        help="configuration file (default: robot_config.json in the project folder)")
    parser.add_argument("--udp-port", type=int, default=UDP_PORT, help=f"command port (default {UDP_PORT})")
    parser.add_argument("--tcp-port", type=int, default=TCP_PORT, help=f"control port (default {TCP_PORT})")
    parser.add_argument("--verbose", action="store_true", help="log debug messages")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    request_steady_timers()  # matters for the simulator on a Windows laptop; no-op on the Pi

    # Imported here so --help works on a machine without wpimath installed.
    from robot.robot import Robot

    if args.sim and args.realistic and not args.config.exists():
        # Start the realistic simulator where the real robot is: its mapping, power bands and tuning.
        from robot.config_store import ConfigStore
        from robot.hardware.sim_profile import robot_like_config
        ConfigStore(args.config).save(robot_like_config())

    try:
        robot = Robot(args.config, simulate=args.sim, udp_port=args.udp_port, tcp_port=args.tcp_port,
                      realistic=args.realistic)
    except (ConfigError, HardwareError, OSError) as exc:
        logging.getLogger("robot").error("%s", exc)
        return 1

    def stop(signum, frame):
        robot.request_stop()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    robot.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
