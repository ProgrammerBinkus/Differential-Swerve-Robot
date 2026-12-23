"""Wiring page: the pin-by-pin wiring diagram (station/assets/wiring.html)."""

from __future__ import annotations

import json
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

from station import theme
from station.settings import DATA_DIR
from station.webpane import WebPane
from station.wiring import load_names, names_from_config, render_page, write_text


class WiringTab(ttk.Frame):
    def __init__(self, parent: tk.Misc, on_space: Callable[[], None], data_dir: Path = DATA_DIR) -> None:
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._names_path = data_dir / "wiring_names.json"
        self.page_path = data_dir / "wiring" / "index.html"
        self.names = load_names(self._names_path)
        self.pane = WebPane(self, self.page_path.parent, on_space, self._show_fallback)
        self.pane.grid(row=0, column=0, sticky="nsew")
        self._shown = False

    def show(self) -> None:
        if not self._shown:
            self._shown = True
            write_text(self.page_path, render_page(self.names))
            self.pane.start()

    def load(self, config: dict[str, Any]) -> None:
        names = names_from_config(config)
        if names == self.names:
            return
        self.names = names
        write_text(self._names_path, json.dumps(names, indent=2))
        if self._shown:
            write_text(self.page_path, render_page(names))
            self.pane.reload()

    def close(self) -> None:
        self.pane.close()

    def _show_fallback(self, reason: str) -> None:
        self.pane.grid_remove()
        box = ttk.Frame(self)
        box.grid(row=0, column=0)
        tk.Label(box, text=f"The diagram can't be shown inside the app: {reason}", bg=theme.PAPER, fg=theme.WARN,
                 font=theme.FONT, wraplength=700).pack(pady=(0, 12))
        ttk.Button(box, text="Open the wiring diagram in your browser",
                   command=lambda: webbrowser.open(self.page_path.as_uri())).pack()
