"""An Edge WebView2 page inside a Tk frame."""

from __future__ import annotations

import importlib.util
import logging
import os
import platform
import sys
import tkinter as tk
import webbrowser
from collections import deque
from pathlib import Path
from typing import Any, Callable, Optional

from station import APP_NAME, theme

log = logging.getLogger(__name__)

PROFILE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME / "webview"
_RUNTIME_FOLDERS = {"AMD64": "win-x64", "ARM64": "win-arm64", "x86": "win-x86"}


def _library_dir() -> Path:
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "webview2"
    spec = importlib.util.find_spec("webview")
    if spec is None or not spec.submodule_search_locations:
        raise ImportError("pywebview is not installed")
    return Path(spec.submodule_search_locations[0]) / "lib"


class WebPane(tk.Frame):
    """Shows ``folder``/index.html. ``on_failure`` runs if the browser engine cannot start."""

    # Not .local: browsers wait on a network lookup for those names.
    HOST = "wiring.example"
    POLL_MS = 20

    def __init__(self, parent: tk.Misc, folder: Path, on_space: Callable[[], None],
                 on_failure: Callable[[str], None]) -> None:
        super().__init__(parent, bg=theme.PAPER)
        self._folder = folder
        self._on_space = on_space
        self._on_failure = on_failure
        self._view: Any = None
        # .NET events arrive while Tk is dispatching a message, so they are queued and handled from after().
        self._events: deque[Callable[[], None]] = deque()
        self._poll_job: Optional[str] = None
        self.bind("<Configure>", lambda _event: self._fit())

    def start(self) -> None:
        if self._view is not None:
            return
        try:
            self._create()
        except Exception as exc:
            log.exception("Could not start the web view")
            self.close()
            self._on_failure(str(exc))
            return
        self._poll()

    def reload(self) -> None:
        if self._view is not None and self._view.CoreWebView2 is not None:
            self._view.CoreWebView2.Reload()

    def close(self) -> None:
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        if self._view is not None:
            self._view.Dispose()
            self._view = None

    def _create(self) -> None:
        import ctypes
        from ctypes import wintypes

        import clr
        library = _library_dir()
        clr.AddReference("System.Drawing")
        clr.AddReference("System.Windows.Forms")
        clr.AddReference(str(library / "Microsoft.Web.WebView2.Core.dll"))
        clr.AddReference(str(library / "Microsoft.Web.WebView2.WinForms.dll"))
        from Microsoft.Web.WebView2.Core import CoreWebView2Environment
        from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2
        from System.Drawing import ColorTranslator

        runtime = _RUNTIME_FOLDERS[platform.machine()]
        CoreWebView2Environment.SetLoaderDllFolderPath(str(library / "runtimes" / runtime / "native"))
        properties = CoreWebView2CreationProperties()
        properties.UserDataFolder = str(PROFILE_DIR)
        view = WebView2()
        self._view = view
        view.CreationProperties = properties
        view.DefaultBackgroundColor = ColorTranslator.FromHtml(theme.PAPER)
        view.CoreWebView2InitializationCompleted += self._initialized
        view.CreateControl()
        set_parent = ctypes.windll.user32.SetParent
        set_parent.argtypes = (wintypes.HWND, wintypes.HWND)
        set_parent.restype = wintypes.HWND
        set_parent(view.Handle.ToInt64(), self.winfo_id())
        self._fit()
        view.EnsureCoreWebView2Async(None)

    def _fit(self) -> None:
        if self._view is not None:
            self._view.SetBounds(0, 0, max(1, self.winfo_width()), max(1, self.winfo_height()))

    def _initialized(self, _sender: Any, args: Any) -> None:
        if not args.IsSuccess:
            message = str(args.InitializationException.Message)
            self._events.append(lambda: self._failed(message))
            return
        from Microsoft.Web.WebView2.Core import CoreWebView2HostResourceAccessKind
        core = self._view.CoreWebView2
        core.Settings.AreDevToolsEnabled = False
        core.Settings.AreDefaultContextMenusEnabled = False
        core.Settings.IsStatusBarEnabled = False
        core.WebMessageReceived += self._message
        core.NewWindowRequested += self._open_link
        core.SetVirtualHostNameToFolderMapping(self.HOST, str(self._folder), CoreWebView2HostResourceAccessKind.Deny)
        core.Navigate(f"https://{self.HOST}/index.html")

    def _failed(self, message: str) -> None:
        log.error("The web view did not start: %s", message)
        self.close()
        self._on_failure(message)

    def _message(self, _sender: Any, args: Any) -> None:
        if args.TryGetWebMessageAsString() == "space":
            self._events.append(self._on_space)

    def _open_link(self, _sender: Any, args: Any) -> None:
        args.Handled = True
        url = str(args.Uri)
        if url.startswith("https://"):
            self._events.append(lambda: webbrowser.open(url))

    def _poll(self) -> None:
        self._poll_job = self.after(self.POLL_MS, self._poll)
        while self._events:
            self._events.popleft()()
