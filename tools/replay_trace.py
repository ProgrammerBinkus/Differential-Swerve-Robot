"""Check the Real-motor sim against the real robot: replay a robot trace through it and compare.

    python -m tools.replay_trace traces/trace_20261202_153000.csv
    python -m tools.replay_trace traces/*.csv --config robot_config.json

Run it on the laptop, on traces copied off the Pi (~/robot/traces). Every enabled stretch the robot
drives is saved there: each wheel's angle, and the power each motor really had on its pins.

The sim's motors are given exactly the power the real motors had, a short stretch at a time
(``WINDOW_S``). Each stretch starts the sim's wheel at the real wheel's angle, so errors don't pile
up, and at its end the two steering speeds are compared. If the sim is right, they match.

It also counts the encoder dropouts in the trace (stretches where a wheel had no reading), per
wheel, and how often they happen while M6 or M8 is powered: the numbers the sim's noise model
(``BUS_LOCK_PER_S``, ``BUS_LOCK_S`` in robot/hardware/sim.py) should be set from.

``--config`` should be the robot_config.json the robot had when the trace was taken (copy it off
the Pi), so motors are matched to wheels the same way. Without it, the Nov 27 settings are used.
Braking isn't in the trace, so a motor with no power is replayed as coasting.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from common.config import MODULE_NAMES, motor_channel

WINDOW_S = 0.1       # short enough that a wheel can't turn half a turn in one (up to ~2400 deg/s)
SUBSTEP_S = 0.005
MOVING_DPS = 15.0    # slower than this counts as not moving
NOISY = ("M6", "M8")


# ------------------------------------------------------------------ pure logic (tested)

@dataclass
class Row:
    t: float
    angle: dict[str, Optional[float]]     # degrees, None while stale
    a: dict[str, float]
    b: dict[str, float]


def read_trace(path: Path) -> list[Row]:
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            angle = {}
            for m in MODULE_NAMES:
                fresh = r.get(f"{m}_stale", "0") in ("0", "") and r.get(f"{m}_angle", "") != ""
                angle[m] = float(r[f"{m}_angle"]) if fresh else None
            rows.append(Row(float(r["t"]), angle,
                            {m: float(r[f"{m}_a"] or 0) for m in MODULE_NAMES},
                            {m: float(r[f"{m}_b"] or 0) for m in MODULE_NAMES}))
    return rows


def wrapped(deg: float) -> float:
    return math.remainder(deg, 360.0)


@dataclass
class Compare:
    """Real against sim steering speeds (deg/s) over many short stretches, for one wheel."""
    pairs: list[tuple[float, float]] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        if not self.pairs:
            return {"stretches": 0}
        n = len(self.pairs)
        real = [r for r, _ in self.pairs]
        sim = [s for _, s in self.pairs]
        both_moving = [(r, s) for r, s in self.pairs if abs(r) >= MOVING_DPS or abs(s) >= MOVING_DPS]
        same_way = sum(1 for r, s in both_moving if r * s > 0) / len(both_moving) if both_moving else 1.0
        return {
            "stretches": n,
            "real_avg_dps": round(sum(map(abs, real)) / n),
            "sim_avg_dps": round(sum(map(abs, sim)) / n),
            "avg_miss_dps": round(sum(abs(r - s) for r, s in self.pairs) / n),
            "same_way": round(same_way, 2),
            "real_only": round(sum(1 for r, s in self.pairs if abs(r) >= MOVING_DPS > abs(s)) / n, 2),
            "sim_only": round(sum(1 for r, s in self.pairs if abs(s) >= MOVING_DPS > abs(r)) / n, 2),
        }


def dropouts(rows: list[Row], noisy_powered: list[bool]) -> dict[str, Any]:
    """Per wheel: share of time with no reading, how many dropouts, how long, and how often while M6/M8 run."""
    out: dict[str, Any] = {}
    powered_s = sum(r1.t - r0.t for r0, r1, p in zip(rows, rows[1:], noisy_powered) if p)
    for m in MODULE_NAMES:
        stretches, start = [], None
        stale_s = 0.0
        for r0, r1 in zip(rows, rows[1:]):
            if r0.angle[m] is None:
                stale_s += r1.t - r0.t
                if start is None:
                    start = r0.t
            elif start is not None:
                stretches.append(r0.t - start)
                start = None
        if start is not None:
            stretches.append(rows[-1].t - start)
        total = rows[-1].t - rows[0].t if len(rows) > 1 else 0.0
        out[m] = {"no_reading": round(stale_s / total, 3) if total else 0.0,
                  "dropouts": len(stretches),
                  "avg_s": round(sum(stretches) / len(stretches), 2) if stretches else 0.0,
                  "longest_s": round(max(stretches), 2) if stretches else 0.0,
                  "per_s_while_noisy_powered": round(len(stretches) / powered_s, 2) if powered_s else None}
    return out


# --------------------------------------------------------------------------- replay

class _Recorded:
    """A motor output that just holds the power the trace says was on the pins."""

    def __init__(self) -> None:
        self.applied = self.output = 0.0
        self.braking = False


def replay(rows: list[Row], config: dict[str, Any]) -> tuple[dict[str, Compare], list[bool]]:
    from robot.hardware.encoder import SimEncoder
    from robot.hardware.sim import SimPlant
    from common.config import ENCODER_IDS, HBRIDGE_CHANNELS, HBRIDGE_IDS

    outputs = {f"{hb}.{ch}": _Recorded() for hb in HBRIDGE_IDS for ch in HBRIDGE_CHANNELS}
    plant = SimPlant(outputs, {e: SimEncoder() for e in ENCODER_IDS}, realistic=True)
    plant.BUS_LOCK_PER_S = plant.GLITCH_PER_S = 0.0    # the trace has the real dropouts
    plant.configure(config)
    wires = {m: (outputs[".".join(motor_channel(config, config["modules"][m]["motor_a"]))],
                 outputs[".".join(motor_channel(config, config["modules"][m]["motor_b"]))])
             for m in MODULE_NAMES}
    noisy_out = [outputs[".".join(motor_channel(config, motor))] for motor in NOISY]
    compare = {m: Compare() for m in MODULE_NAMES}
    noisy_powered = []
    window: dict[str, Optional[tuple[float, float, float]]] = {m: None for m in MODULE_NAMES}  # start t, sim, real
    real_turned = {m: 0.0 for m in MODULE_NAMES}
    for i, row in enumerate(rows):
        for m in MODULE_NAMES:
            state = plant._states[m]
            if row.angle[m] is None:
                window[m] = None             # a dropout spoils this stretch
                continue
            if window[m] is not None:
                start_t, sim_start, _ = window[m]
                real_turned[m] += wrapped(row.angle[m] - rows[i - 1].angle[m])
                if row.t - start_t >= WINDOW_S - 1e-6:
                    elapsed = row.t - start_t
                    sim_turned = math.degrees(state.angle_rad - sim_start)
                    compare[m].pairs.append((real_turned[m] / elapsed, sim_turned / elapsed))
                    window[m] = None
            if window[m] is None:
                state.angle_rad = math.radians(row.angle[m])   # start the stretch where the real wheel is
                window[m] = (row.t, state.angle_rad, row.angle[m])
                real_turned[m] = 0.0
        for m in MODULE_NAMES:
            wires[m][0].applied = row.a[m]
            wires[m][1].applied = row.b[m]
        noisy_powered.append(any(o.applied != 0.0 for o in noisy_out))
        if i + 1 < len(rows):
            dt = min(max(rows[i + 1].t - row.t, 0.0), 0.1)
            steps = max(1, round(dt / SUBSTEP_S))
            for _ in range(steps):
                plant.step(dt / steps)
    return compare, noisy_powered


def verdict(name: str, s: dict[str, Any]) -> str:
    if not s.get("stretches"):
        return f"{name}: no usable stretches (always stale, or never enabled)"
    ratio = s["sim_avg_dps"] / s["real_avg_dps"] if s["real_avg_dps"] else float("inf")
    if s["same_way"] < 0.7:
        fit = "TURNS THE WRONG WAY often: the sim's wiring or a motor's direction is wrong"
    elif ratio > 1.5:
        fit = f"sim too fast ({ratio:.1f}x): its motors are stronger than the real ones"
    elif ratio < 0.67:
        fit = f"sim too slow ({ratio:.1f}x): its motors are weaker than the real ones"
    elif s["avg_miss_dps"] > 0.5 * max(s["real_avg_dps"], 1):
        fit = "right on average, but misses stretch by stretch"
    else:
        fit = "close"
    return (f"{name}: real {s['real_avg_dps']} deg/s, sim {s['sim_avg_dps']} deg/s, miss {s['avg_miss_dps']} deg/s, "
            f"same way {s['same_way']:.0%}, only real moved {s['real_only']:.0%}, only sim moved {s['sim_only']:.0%} "
            f"-> {fit}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("traces", nargs="+", type=Path)
    parser.add_argument("--config", type=Path, help="the robot_config.json in use when the traces were taken")
    parser.add_argument("--out", type=Path, help="also save the numbers as JSON")
    args = parser.parse_args()
    if args.config:
        from robot.config_store import ConfigStore
        config = ConfigStore(args.config).load()
    else:
        from robot.hardware.sim_profile import robot_like_config
        config = robot_like_config()

    totals = {m: Compare() for m in MODULE_NAMES}
    report: dict[str, Any] = {}
    for path in args.traces:
        rows = read_trace(path)
        if len(rows) < 2:
            print(f"{path.name}: empty")
            continue
        step_ms = 1000 * (rows[-1].t - rows[0].t) / (len(rows) - 1)
        if step_ms > 10:
            print(f"{path.name}: saved every {step_ms:.0f} ms, which misses burst-mode pulses; with burst mode on, "
                  f"the sim will look wrong. Traces saved every loop (since Dec 2026) don't have this problem.")
        compare, noisy_powered = replay(rows, config)
        drops = dropouts(rows, noisy_powered)
        report[path.name] = {"wheels": {m: c.summary() for m, c in compare.items()}, "dropouts": drops}
        for m in MODULE_NAMES:
            totals[m].pairs += compare[m].pairs
        print(f"\n{path.name} ({rows[-1].t - rows[0].t:.0f} s)")
        for m in MODULE_NAMES:
            d = drops[m]
            print(f"  {m} dropouts: {d['dropouts']} (avg {d['avg_s']} s, longest {d['longest_s']} s, "
                  f"{d['no_reading']:.0%} of the time, {d['per_s_while_noisy_powered']} a second while M6/M8 run)")
    print("\nSteering speed, real against sim (all traces):")
    for m in MODULE_NAMES:
        print("  " + verdict(m, totals[m].summary()))
    if args.out:
        report["all"] = {m: c.summary() for m, c in totals.items()}
        args.out.write_text(json.dumps(report, indent=2))
        print(f"saved to {args.out}")


if __name__ == "__main__":
    main()
