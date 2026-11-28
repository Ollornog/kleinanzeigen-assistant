"""The persistent Chrome that holds the Kleinanzeigen login.

A real, headed Chrome with its own profile: real GPU, home IP, long-lived cookies (headless is
detected by the site and leads to IP blocks). It runs minimized in the background and comes to
the front when a person is needed: login, captcha, SMS/device check, errors, and (by default)
briefly while ads are published or changed. Remote debugging listens on 127.0.0.1 only; anything
on this machine that can reach the port can use the session, so keep the port local.
"""
from __future__ import annotations

import asyncio
import contextlib
import shutil
import socket
import subprocess
import time
from typing import Iterator

from .config import Settings

START_URL = "https://www.kleinanzeigen.de/m-meine-anzeigen.html"
LOGIN_URL = "https://www.kleinanzeigen.de/m-einloggen.html"
# keep pages working while the window is minimized or covered
BACKGROUND_FLAGS = ("--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                    "--disable-background-timer-throttling")


def active_window(run=subprocess.run) -> str | None:
    """The window that has the keyboard focus now (X11, xprop), to hand it back later."""
    if not shutil.which("xprop"):
        return None
    try:
        out = run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, text=True, timeout=3).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return None
    win = out[-1] if out else ""
    return win if win.startswith("0x") and int(win, 16) else None


def window_class(win: str, run=subprocess.run) -> str:
    try:
        return run(["xprop", "-id", win, "WM_CLASS"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def focus_back(win: str | None, taken_by: str, run=subprocess.run) -> None:
    """Give the keyboard focus back to `win` (X11, wmctrl), but only if the window that has it now is the
    Kleinanzeigen browser (its class carries `taken_by`, the profile path). Chrome takes the focus whenever
    its window appears or is restored; if the person moved on meanwhile (e.g. the kassist window opened),
    the focus stays where they are."""
    if not win or not shutil.which("wmctrl"):
        return
    now = active_window(run)
    if now is None or now == win or taken_by not in window_class(now, run):
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        run(["wmctrl", "-i", "-a", win], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)


def running(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start(settings: Settings, wait: float = 15, minimized: bool | None = None) -> bool:
    """Start Chrome if it is not running yet. True if it was started now."""
    if running(settings.cdp_port):
        return False
    minimized = minimized if minimized is not None else settings["browser"]["start_minimized"]
    before = active_window() if minimized else None      # background start: hand the focus back
    settings.chrome_profile.mkdir(parents=True, exist_ok=True)
    args = [
        settings["chrome"],
        f"--user-data-dir={settings.chrome_profile}",
        "--remote-debugging-host=127.0.0.1",
        f"--remote-debugging-port={settings.cdp_port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1280,1000",
        *BACKGROUND_FLAGS,
        START_URL,
    ]
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if running(settings.cdp_port):
            if minimized:
                time.sleep(1.5)                     # let the first window appear before minimizing it
                with contextlib.suppress(Exception):
                    hide(settings)
                focus_back(before, str(settings.chrome_profile))
            return True
        time.sleep(0.5)
    raise RuntimeError(f"Chrome did not open port {settings.cdp_port}")


async def _set_window(port: int, state: str, url: str | None = None, activate: bool = True) -> None:
    import nodriver
    from nodriver import Config, cdp

    cfg = Config(browser_executable_path="/usr/bin/true")   # only connecting, never launching
    cfg.host, cfg.port = "127.0.0.1", port
    browser = await nodriver.start(cfg)
    try:
        tab = browser.main_tab or (browser.tabs[0] if browser.tabs else None)
        if tab is None:
            return
        if url:
            await tab.get(url)
        window_id, _ = await tab.send(cdp.browser.get_window_for_target(tab.target_id))
        await tab.send(cdp.browser.set_window_bounds(window_id, cdp.browser.Bounds(
            window_state=cdp.browser.WindowState(state))))
        if state == "normal" and activate:
            await tab.send(cdp.target.activate_target(tab.target_id))
    finally:
        from .portal import disconnect
        await disconnect(browser)


def _run(coro) -> None:
    try:
        asyncio.run(coro)
    except RuntimeError as exc:        # called from inside a running loop: do it on a fresh thread
        if "running event loop" not in str(exc):
            raise
        import threading
        t = threading.Thread(target=asyncio.run, args=(coro,))
        t.start()
        t.join(20)


def ensure(settings: Settings) -> None:
    """Chrome only starts when kassist needs Kleinanzeigen (nothing listed: no browser, no traffic)."""
    if not running(settings.cdp_port):
        start(settings)


def show(settings: Settings, url: str | None = None, focus: bool = True) -> None:
    """Bring the Kleinanzeigen window up (starting Chrome if needed). focus=True when a person is needed
    (login, captcha, "show browser"); focus=False while the bot works: the window is visible, the
    keyboard focus goes straight back to where it was."""
    before = None if focus else active_window()
    if not running(settings.cdp_port):
        start(settings, minimized=False)
    _run(_set_window(settings.cdp_port, "normal", url, activate=focus))
    if not focus:
        time.sleep(0.3)                             # Chrome grabs the focus on restore; take it back
        focus_back(before, str(settings.chrome_profile))


async def _close(port: int) -> None:
    import nodriver
    from nodriver import Config, cdp

    cfg = Config(browser_executable_path="/usr/bin/true")   # only connecting, never launching
    cfg.host, cfg.port = "127.0.0.1", port
    browser = await nodriver.start(cfg)
    tab = browser.main_tab or (browser.tabs[0] if browser.tabs else None)
    if tab is not None:
        with contextlib.suppress(Exception):    # the connection drops while Chrome shuts down
            await tab.send(cdp.browser.close())
    from .portal import disconnect
    with contextlib.suppress(Exception):
        await disconnect(browser)


def close(settings: Settings, wait: float = 10) -> bool:
    """Shut the Kleinanzeigen Chrome down cleanly (profile and login stay; it starts again when
    needed). True if it was running. Callers hold the browser lock so no run is cut off."""
    if not running(settings.cdp_port):
        return False
    _run(_close(settings.cdp_port))
    deadline = time.monotonic() + wait
    while running(settings.cdp_port) and time.monotonic() < deadline:
        time.sleep(0.3)
    return True


def hide(settings: Settings) -> None:
    if running(settings.cdp_port):
        _run(_set_window(settings.cdp_port, "minimized"))


@contextlib.contextmanager
def shown_while(settings: Settings) -> Iterator[None]:
    """Show the window while the bot works on ads (setting browser.show_during_actions)."""
    if not settings["browser"]["show_during_actions"]:
        yield
        return
    with contextlib.suppress(Exception):
        show(settings, focus=False)
    try:
        yield
    finally:
        with contextlib.suppress(Exception):
            hide(settings)
