"""Steering page: each module's target and measured angle over time, as graphs.

Angles are drawn mod 360 degrees (0 at the bottom, 360 at the top), so a wheel that turns
past a full circle wraps around the graph instead of running off it. The robot sends both
angles in its telemetry (20 times a second). Shaded stretches mark where the module had no
fresh encoder reading (amber: holding still, red: disabled after too long).
"""

from __future__ import annotations

import time
import tkinter as tk
from collections import deque
from tkinter import ttk
from typing import Any, Callable, Optional

from common.config import MODULE_NAMES
from station import theme
from station.widgets import Card, Segmented

TARGET_COLOR = theme.HIGHLIGHT
ANGLE_COLOR = "#4DABF7"
STALE_COLOR = "#4A3B1E"
FAULT_COLOR = "#4A2326"
WINDOWS = (("5", "5 s"), ("10", "10 s"), ("30", "30 s"))
HISTORY_S = 60.0
REDRAW_MS = 100


def mod360(deg: float) -> float:
    """An angle in degrees folded into 0 to 360."""
    return deg % 360.0


def time_label_step(window_s: float, width_px: float, min_gap_px: float = 45.0) -> int:
    """Seconds between time-axis labels: the smallest of 1, 2, 5, 10 that keeps them readable."""
    for step in (1, 2, 5, 10):
        if width_px * step / window_s >= min_gap_px:
            return step
    return 10


def split_on_wrap(points: list[tuple[float, float]]) -> list[list[tuple[float, float]]]:
    """Split (time, angle 0-360) points into runs that can be drawn as lines.

    A step of more than 180 degrees between neighbours is the angle wrapping past 0/360,
    not a real move: drawing it would put a false vertical line across the whole graph.
    """
    runs: list[list[tuple[float, float]]] = []
    for point in points:
        if runs and abs(point[1] - runs[-1][-1][1]) <= 180.0:
            runs[-1].append(point)
        else:
            runs.append([point])
    return runs


class Sample:
    __slots__ = ("t", "angle", "target", "stale", "fault", "steer")

    def __init__(self, t: float, angle: Optional[float], target: Optional[float],
                 stale: bool, fault: bool, steer: float) -> None:
        self.t, self.angle, self.target = t, angle, target
        self.stale, self.fault, self.steer = stale, fault, steer


class SteeringTab(ttk.Frame):
    """Four graphs, one per module: target (yellow) and measured angle (blue), mod 360."""

    def __init__(self, parent: tk.Misc, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(parent, padding=16)
        self._clock = clock
        self._history: dict[str, deque[Sample]] = {name: deque() for name in MODULE_NAMES}
        self._window_s = 10.0
        self._paused_at: Optional[float] = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ttk.Label(bar, text="TIME WINDOW", style="Muted.TLabel").pack(side="left", padx=(0, 8))
        self._window_switch = Segmented(bar, WINDOWS, "10", self._set_window)
        self._window_switch.pack(side="left")
        self._pause_button = ttk.Button(bar, text="Pause", command=self.toggle_pause)
        self._pause_button.pack(side="left", padx=(16, 6))
        ttk.Button(bar, text="Clear", command=self.clear).pack(side="left")
        legend = tk.Frame(bar, bg=theme.PAPER)
        legend.pack(side="right")
        for color, text in ((TARGET_COLOR, "target"), (ANGLE_COLOR, "measured"),
                            (theme.WARN, "no fresh reading"), (theme.ERROR, "module disabled")):
            tk.Frame(legend, width=14, height=4, bg=color).pack(side="left", padx=(12, 4))
            tk.Label(legend, text=text, bg=theme.PAPER, fg=theme.MUTED, font=theme.FONT_SMALL).pack(side="left")

        grid = ttk.Frame(self)
        grid.grid(row=1, column=0, sticky="nsew")
        self._canvases: dict[str, tk.Canvas] = {}
        self._readouts: dict[str, tk.Label] = {}
        for index, name in enumerate(MODULE_NAMES):
            row, col = divmod(index, 2)
            grid.columnconfigure(col, weight=1, uniform="col")
            grid.rowconfigure(row, weight=1, uniform="row")
            card = Card(grid, name, padding=10)
            card.grid(row=row, column=col, sticky="nsew", padx=(0 if col == 0 else 6, 6 if col == 0 else 0),
                      pady=(0 if row == 0 else 6, 6 if row == 0 else 0))
            card.rowconfigure(2, weight=1)
            readout = tk.Label(card, text="no data yet", bg=theme.SHEET, fg=theme.MUTED, font=theme.FONT_MONO,
                               anchor="w")
            readout.grid(row=1, column=0, sticky="ew")
            canvas = tk.Canvas(card, bg=theme.FIELD, highlightthickness=0, height=150)
            canvas.grid(row=2, column=0, sticky="nsew", pady=(6, 0))
            canvas.bind("<Configure>", lambda _e: self.redraw())
            self._canvases[name] = canvas
            self._readouts[name] = readout
        self.after(REDRAW_MS, self._tick)

    # ----------------------------------------------------------------- data

    def add_telemetry(self, msg: dict[str, Any]) -> None:
        now = self._clock()
        modules = msg.get("modules") or {}
        for name, history in self._history.items():
            data = modules.get(name)
            if not isinstance(data, dict):
                continue
            history.append(Sample(now, data.get("angle"), data.get("target"), bool(data.get("stale")),
                                  bool(data.get("fault")), float(data.get("steer") or 0.0)))
            while history and history[0].t < now - HISTORY_S:
                history.popleft()

    def samples(self, name: str) -> list[Sample]:
        return list(self._history[name])

    def clear(self) -> None:
        for history in self._history.values():
            history.clear()
        self.redraw()

    def toggle_pause(self) -> None:
        self._paused_at = None if self._paused_at is not None else self._clock()
        self._pause_button.configure(text="Resume" if self._paused_at is not None else "Pause")
        self.redraw()

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    @property
    def window_s(self) -> float:
        return self._window_s

    def _set_window(self, key: str) -> None:
        self._window_s = float(key)
        self._window_switch.set(key)    # move the yellow highlight to the chosen window
        self.redraw()

    # -------------------------------------------------------------- drawing

    def _tick(self) -> None:
        if self.winfo_ismapped() and not self.paused:
            self.redraw()
        self.after(REDRAW_MS, self._tick)

    def redraw(self) -> None:
        end = self._paused_at if self._paused_at is not None else self._clock()
        start = end - self._window_s
        for name, canvas in self._canvases.items():
            self._draw(name, canvas, start, end)

    def _draw(self, name: str, canvas: tk.Canvas, start: float, end: float) -> None:
        canvas.delete("all")
        w, h = max(canvas.winfo_width(), 50), max(canvas.winfo_height(), 50)
        left, right, top, bottom = 34, w - 6, 6, h - 16

        def x(t: float) -> float:
            return left + (t - start) / (end - start) * (right - left)

        def y(deg: float) -> float:
            return bottom - deg / 360.0 * (bottom - top)

        samples = [s for s in self._history[name] if start <= s.t <= end]
        # Shading first, so the lines sit on top.
        for i, s in enumerate(samples):
            if s.stale or s.fault:
                t1 = samples[i + 1].t if i + 1 < len(samples) else s.t + 0.05
                canvas.create_rectangle(x(s.t), top, x(t1), bottom, width=0,
                                        fill=FAULT_COLOR if s.fault else STALE_COLOR)
        for deg in (0, 90, 180, 270, 360):
            canvas.create_line(left, y(deg), right, y(deg), fill=theme.RULE, dash=(2, 3) if deg % 180 else ())
            canvas.create_text(left - 4, y(deg), text=str(deg), anchor="e", fill=theme.MUTED, font=theme.FONT_SMALL)
        step = time_label_step(self._window_s, right - left)
        for seconds in range(0, int(self._window_s) + 1, step):
            t = end - seconds
            canvas.create_text(x(t), bottom + 2, text=f"-{seconds}s" if seconds else "now",
                               anchor="n" if 0 < seconds < self._window_s else "ne" if not seconds else "nw",
                               fill=theme.MUTED, font=theme.FONT_SMALL)
            if seconds:
                canvas.create_line(x(t), top, x(t), bottom, fill=theme.FAINT)

        for attr, color, width in (("target", TARGET_COLOR, 2), ("angle", ANGLE_COLOR, 2)):
            points = [(x(s.t), mod360(getattr(s, attr))) for s in samples if getattr(s, attr) is not None]
            for run in split_on_wrap(points):
                coords = [c for px, deg in run for c in (px, y(deg))]
                if len(coords) >= 4:
                    canvas.create_line(*coords, fill=color, width=width)
                elif coords:
                    canvas.create_oval(coords[0] - 1.5, coords[1] - 1.5, coords[0] + 1.5, coords[1] + 1.5,
                                       fill=color, outline="")

        latest = samples[-1] if samples else None
        readout = self._readouts[name]
        if latest is None or latest.angle is None:
            readout.configure(text="no data yet", fg=theme.MUTED)
            return
        text = f"measured {mod360(latest.angle):5.1f}°"
        if latest.target is not None:
            error = (latest.target - latest.angle + 180.0) % 360.0 - 180.0
            text += f"  target {mod360(latest.target):5.1f}°  error {error:+6.1f}°"
        text += f"  steer {latest.steer:+.2f}"
        state = " DISABLED" if latest.fault else " NO READING" if latest.stale else ""
        readout.configure(text=text + state,
                          fg=theme.ERROR if latest.fault else theme.WARN if latest.stale else theme.INK)
