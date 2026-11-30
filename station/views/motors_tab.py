"""Motors page: run any motors by hand at an exact duty cycle, like Phoenix Tuner's control tab.

Tick a motor's "On" box and set its duty (-1 to 1). While this page is open and the robot is
enabled, the robot runs every ticked motor at exactly that duty (no power band, no soft start)
and keeps every other motor off; the sticks are ignored. Leaving the page, disabling, or losing
the robot turns them all off and unticks them.

Each module card also shows the wheel's steering angle and how fast it is turning, so the effect
of each motor (and each duty) can be read straight off.
"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional

from common.config import MODULE_NAMES, MOTOR_IDS, motor_band, motor_channel
from station import theme
from station.widgets import Card, NumberRow


def wrap_deg(deg: float) -> float:
    """An angle difference folded into -180 to 180 degrees."""
    return (deg + 180.0) % 360.0 - 180.0


class MotorRow(ttk.Frame):
    """One motor: an On box, its duty, and what its config says about it."""

    def __init__(self, parent: tk.Misc, motor_id: str, on_change: Callable[[], None]) -> None:
        super().__init__(parent, style="Plain.TFrame")
        self.motor_id = motor_id
        self.columnconfigure(1, weight=1)
        self.on = tk.BooleanVar(value=False)
        ttk.Checkbutton(self, text="On", variable=self.on, command=on_change).grid(row=0, column=0, padx=(0, 8))
        self.duty = NumberRow(self, motor_id, -1.0, 1.0, 0.0, resolution=0.01, unit="duty",
                              on_change=lambda _v: on_change(), label_width=5)
        self.duty.grid(row=0, column=1, sticky="ew")
        tk.Button(self, text="0", command=lambda: (self.duty.set(0.0), on_change()), width=2, relief="flat",
                  bg=theme.FIELD, fg=theme.INK, activebackground=theme.FAINT, activeforeground=theme.INK,
                  font=theme.FONT_SMALL).grid(row=0, column=2, padx=(4, 0))
        self.info = tk.Label(self, text="", bg=theme.SHEET, fg=theme.MUTED, font=theme.FONT_SMALL, anchor="w")
        self.info.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(0, 6))

    @property
    def value(self) -> float:
        return self.duty.get() if self.on.get() else 0.0

    def reset(self) -> None:
        self.on.set(False)
        self.duty.set(0.0, notify=False)


class MotorsTab(ttk.Frame):
    """Manual control of every motor, one duty each."""

    def __init__(self, parent: tk.Misc, toggle_enable: Callable[[], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(parent, padding=16)
        self._clock = clock
        self._enabled = False
        self._rows: dict[str, MotorRow] = {}
        self._module_rows: dict[str, list[MotorRow]] = {name: [] for name in MODULE_NAMES}
        self._readouts: dict[str, tk.Label] = {}
        self._last_angle: dict[str, tuple[float, float]] = {}
        self._rate: dict[str, float] = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self._enable_button = ttk.Button(bar, text="Enable", style="Enable.TButton", command=toggle_enable)
        self._enable_button.pack(side="left")
        ttk.Button(bar, text="Stop all", command=self.stop_all).pack(side="left", padx=(8, 0))
        self._status = tk.Label(bar, text="", bg=theme.PAPER, fg=theme.MUTED, font=theme.FONT, anchor="w")
        self._status.pack(side="left", padx=(16, 0))
        tk.Label(bar, text="Ticked motors run at exactly their duty while enabled; sticks are ignored on this page.",
                 bg=theme.PAPER, fg=theme.MUTED, font=theme.FONT_SMALL).pack(side="right")

        grid = ttk.Frame(self)
        grid.grid(row=1, column=0, sticky="nsew")
        self._grid = grid
        self._cards: dict[str, Card] = {}
        for index, name in enumerate(MODULE_NAMES):
            row, col = divmod(index, 2)
            grid.columnconfigure(col, weight=1, uniform="col")
            card = Card(grid, name, padding=10)
            card.grid(row=row, column=col, sticky="nsew", padx=(0 if col == 0 else 6, 6 if col == 0 else 0),
                      pady=(0 if row == 0 else 6, 6 if row == 0 else 0))
            readout = tk.Label(card, text="steering: no data yet", bg=theme.SHEET, fg=theme.MUTED,
                               font=theme.FONT_MONO, anchor="w")
            readout.grid(row=1, column=0, sticky="ew", pady=(0, 8))
            self._readouts[name] = readout
            self._cards[name] = card
        self._place_rows(None)
        self.set_enabled(False)

    # -------------------------------------------------------------- config

    def load(self, config: dict[str, Any]) -> None:
        """Group the motors under the modules the config gives them, with their channel and power bands."""
        self._place_rows(config)

    def _place_rows(self, config: Optional[dict[str, Any]]) -> None:
        """(Re)build the motor rows inside the module cards, keeping each motor's On box and duty."""
        kept = {m: (row.on.get(), row.duty.get()) for m, row in self._rows.items()}
        for row in self._rows.values():
            row.destroy()
        homes: dict[str, tuple[str, str]] = {}
        if config is not None:
            for name, module in config["modules"].items():
                homes[module["motor_a"]] = (name, "A")
                homes[module["motor_b"]] = (name, "B")
        for rows in self._module_rows.values():
            rows.clear()
        for index, motor_id in enumerate(MOTOR_IDS):
            module, side = homes.get(motor_id, (MODULE_NAMES[index // 2], "AB"[index % 2]))
            row = MotorRow(self._cards[module], motor_id, self._changed)
            on, duty = kept.get(motor_id, (False, 0.0))
            row.on.set(on)
            row.duty.set(duty, notify=False)
            self._module_rows[module].append(row)
            row.grid(row=1 + len(self._module_rows[module]), column=0, sticky="ew")
            if config is not None:
                hb, ch = motor_channel(config, motor_id)
                fwd, rev = motor_band(config, motor_id, "forward"), motor_band(config, motor_id, "reverse")
                row.info.configure(text=f"motor {side} of {module}  ·  {hb}.{ch}  ·  driving uses forward "
                                        f"{fwd[0]:.2f}–{fwd[1]:.2f}, reverse {rev[0]:.2f}–{rev[1]:.2f}")
            self._rows[motor_id] = row

    # ---------------------------------------------------------------- state

    def duties(self) -> dict[str, float]:
        """The duty for every motor (0 for any not ticked)."""
        return {motor_id: row.value for motor_id, row in self._rows.items()}

    def stop_all(self) -> None:
        for row in self._rows.values():
            row.reset()
        self._changed()

    def set_enabled(self, enabled: bool) -> None:
        self._enable_button.configure(text="Disable" if enabled else "Enable",
                                      style="Disable.TButton" if enabled else "Enable.TButton")
        self._changed(enabled)

    def _changed(self, enabled: Optional[bool] = None) -> None:
        if enabled is not None:
            self._enabled = enabled
        running = {m: d for m, d in self.duties().items() if d}
        if not self._enabled:
            text, color = "Disabled: enable to run the ticked motors", theme.MUTED
        elif running:
            text = "Running " + ", ".join(f"{m} {d:+.2f}" for m, d in running.items())
            color = theme.WARN
        else:
            text, color = "Enabled: all motors off", theme.OK
        self._status.configure(text=text, fg=color)

    # ------------------------------------------------------------ telemetry

    def add_telemetry(self, msg: dict[str, Any]) -> None:
        now = self._clock()
        modules = msg.get("modules") or {}
        for name, readout in self._readouts.items():
            data = modules.get(name)
            angle = data.get("angle") if isinstance(data, dict) else None
            if angle is None:
                readout.configure(text="steering: no reading", fg=theme.MUTED)
                self._last_angle.pop(name, None)
                continue
            last = self._last_angle.get(name)
            if last is not None and now > last[0]:
                rate = wrap_deg(angle - last[1]) / (now - last[0])
                self._rate[name] = 0.5 * self._rate.get(name, rate) + 0.5 * rate
            self._last_angle[name] = (now, angle)
            stale = " (no fresh reading)" if data.get("stale") or data.get("fault") else ""
            readout.configure(text=f"steering {angle % 360.0:6.1f}°   turning {self._rate.get(name, 0.0):+7.1f}°/s"
                                   + stale, fg=theme.WARN if stale else theme.INK)

    def rate(self, name: str) -> float:
        return self._rate.get(name, 0.0)
