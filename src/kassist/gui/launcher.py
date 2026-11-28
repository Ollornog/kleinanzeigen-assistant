"""Start kassist: local server, background sync and tray icon; the app window is only a view.

`kassist gui`               start (or reuse the running one) and open the window
`kassist gui --background`  start with the tray icon only (used at login)
`kassist panel`             serve only, no window, no tray (headless, e.g. a Pi without desktop)

Closing the window leaves kassist running in the tray and closes the Kleinanzeigen browser once no run
uses it (setting browser.close_with_window); "Quit" in the tray (or the menu) ends both.
Linux Mint / Raspberry Pi OS: the window is Chrome or Chromium with --app and its own profile.
Elsewhere the default browser opens the page.
"""
from __future__ import annotations

import json
import locale
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

import uvicorn

from .. import browser, engine
from ..config import Settings
from . import desktop, i18n
from .app import create_app
from .scheduler import Scheduler

log = logging.getLogger("kassist")
BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge")
install_desktop_entry = desktop.install_desktop_entry


def _wait_port(host: str, port: int, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex((host, port)) == 0:
                return
        time.sleep(0.2)
    raise RuntimeError(f"GUI server did not start on {host}:{port}")


def already_running(url: str) -> bool:
    """Is a kassist answering there (not some other program on the port)?"""
    try:
        with urllib.request.urlopen(url + "ping", timeout=2) as resp:
            return json.loads(resp.read()).get("app") == "kassist"
    except (OSError, ValueError):
        return False


def window_profile(settings: Settings) -> Path:
    return settings.data_dir / "gui-window"


def window_open(profile: Path, proc: Path = Path("/proc")) -> bool:
    """Is a Chrome with the app window's own profile running? (Linux: read /proc/*/cmdline.) Chrome
    rewrites its command line into one space-separated field, so split on NUL and on spaces."""
    arg = f"--user-data-dir={profile}".encode()
    for cmdline in proc.glob("[0-9]*/cmdline"):
        try:
            if arg in re.split(rb"[\0 ]", cmdline.read_bytes()):
                return True
        except OSError:
            continue
    return False


def close_browser(settings: Settings) -> None:
    """Close the Kleinanzeigen Chrome once no run uses it (waits for a running sync or bot run)."""
    try:
        with engine.browser_lock(settings, wait=900):
            if browser.close(settings):
                log.info("app window closed: Kleinanzeigen browser closed")
    except Exception as exc:  # noqa: BLE001 - closing is a courtesy, never a crash
        log.warning("could not close the Kleinanzeigen browser: %s", exc)


def watch_window(settings: Settings, stop: threading.Event, on_closed: Callable[[], None],
                 interval: float = 3, is_open: Callable[[], bool] | None = None) -> None:
    """When the app window goes away (it was seen open, now it is not), call on_closed once."""
    is_open = is_open or (lambda: window_open(window_profile(settings)))
    seen = False
    while not stop.wait(interval):
        now = is_open()
        if seen and not now:
            on_closed()
        seen = now


WINDOW_CLASS = "kassist"   # WM_CLASS of the app window (Chrome --class), to find it again


def focus_window(run: Callable = subprocess.run) -> bool:
    """Bring the open app window to the front (X11 via wmctrl). False if that is not possible here.
    Matched by its exact window class: `wmctrl -x -a kassist` would also hit the Kleinanzeigen browser,
    whose class carries the profile path …/kassist/chrome-profile."""
    if not shutil.which("wmctrl"):
        return False
    try:
        listing = run(["wmctrl", "-lx"], capture_output=True, text=True, timeout=5).stdout
        win = next((m.group(1) for m in re.finditer(rf"^(0x[0-9a-f]+)\s+-?\d+\s+\S+\.{WINDOW_CLASS}\s", listing, re.M)),
                   None)
        if win is None:
            return False
        return run(["wmctrl", "-i", "-a", win], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def raise_when_shown(focus: Callable[[], bool] = focus_window, wait: float = 8, step: float = 0.3,
                     sleep: Callable[[float], None] = time.sleep) -> bool:
    """A window started by the background server is not the person's click to the window manager: Cinnamon
    maps it without focus behind the others (it looks minimized). Wait until it exists, then raise it."""
    for _ in range(int(wait / step)):
        if focus():
            return True
        sleep(step)
    return False


def window_opener(settings: Settings, url: str, is_open: Callable[[], bool] | None = None,
                  focus: Callable[[], bool] = focus_window, popen: Callable = subprocess.Popen,
                  raise_new: Callable[[], object] | None = None) -> Callable[[], None]:
    """Show the app window: an open one comes to the front (tray click twice = still one window);
    only if there is none, or it cannot be raised here, a new one opens."""
    is_open = is_open or (lambda: window_open(window_profile(settings)))

    def open_window() -> None:
        exe = next((b for b in BROWSERS if shutil.which(b)), None)
        if not exe:
            webbrowser.open(url)
            return
        if is_open() and focus():
            return
        profile = window_profile(settings)
        profile.mkdir(parents=True, exist_ok=True)
        popen([exe, f"--app={url}", f"--user-data-dir={profile}", f"--class={WINDOW_CLASS}", "--no-first-run",
               "--no-default-browser-check", "--window-size=1280,900"],
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        threading.Thread(target=raise_new or (lambda: raise_when_shown(focus)), daemon=True).start()
    return open_window


def tray_labels() -> dict[str, str]:
    lang_env = os.environ.get("LANG") or (locale.getlocale()[0] or "")
    t = i18n.TABLES[i18n.pick(lang_env.replace("_", "-"))]
    return {k: t[f"tray.{k}"] for k in ("title", "open", "sync", "browser", "quit", "running", "next")}


def run(settings: Settings, window: bool = True, background: bool = False, tray: bool = True) -> None:
    cfg = settings["panel"]
    host, port = cfg["host"], int(cfg["port"])
    url = f"http://{host}:{port}/"
    open_window = window_opener(settings, url)
    if already_running(url):                    # second start: just show the running one
        if window and not background:
            open_window()
        return
    scheduler = Scheduler(settings)
    if settings["auto"].get("enabled", True):
        scheduler.start()
    server = uvicorn.Server(uvicorn.Config(create_app(settings, scheduler=scheduler), host=host, port=port,
                                           log_level="warning"))
    app = server.config.app
    app.state.open_window = open_window
    app.state.quit = lambda: setattr(server, "should_exit", True)
    tray_proc: list = []

    def after_start() -> None:
        _wait_port(host, port)
        if tray:
            proc = desktop.start_tray(url, tray_labels())
            if proc:
                tray_proc.append(proc)
        if window and not background:
            open_window()
    threading.Thread(target=after_start, daemon=True).start()
    stop_watch = threading.Event()
    if settings["browser"].get("close_with_window", True) and Path("/proc").is_dir():
        threading.Thread(target=watch_window, args=(settings, stop_watch, lambda: close_browser(settings)),
                         daemon=True).start()
    try:
        server.run()                            # until "Quit" (tray or menu) or Ctrl+C
    finally:
        stop_watch.set()
        scheduler.stop()
        for proc in tray_proc:
            proc.terminate()
        if settings["browser"].get("close_with_window", True):
            close_browser(settings)             # quitting kassist also closes its Kleinanzeigen browser
