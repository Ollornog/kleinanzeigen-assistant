import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from kassist import engine
from kassist.config import DEFAULTS, Settings, _merge
from kassist.gui import create_app, desktop, launcher
from kassist.gui.scheduler import Scheduler

DE = {"accept-language": "de"}


@pytest.fixture
def client(tmp_path):
    settings = Settings(_merge(DEFAULTS, {"source_dir": str(tmp_path), "data_dir": str(tmp_path / "data")}))
    app = create_app(settings, scheduler=Scheduler(settings))
    return TestClient(app), app, settings


def test_ping_window_and_quit_routes(client):
    c, app, _ = client
    assert c.get("/ping").json()["app"] == "kassist"
    assert c.post("/window").status_code == 409 and c.post("/quit").status_code == 409   # `kassist panel`
    opened, stopped = [], []
    app.state.open_window = lambda: opened.append(1)
    app.state.quit = lambda: stopped.append(1)
    assert c.post("/window").json() == {"ok": True} and opened == [1]
    r = c.post("/quit", headers={"accept": "text/html", **DE})
    assert stopped == [1] and "kassist ist beendet" in r.text
    assert 'action="/quit"' in c.get("/", headers=DE).text and "kassist beenden" in c.get("/", headers=DE).text
    end = c.get("/", headers=DE).text.split('class="ka-navend"', 1)[1].split("</div>", 1)[0]
    assert 'action="/browser/show"' in end and 'action="/quit"' in end              # together at the bottom of the nav
    css = c.get("/static/app.css").text
    assert ".ka-navend { margin-top: auto;" in css and css.count("margin-top: auto") == 1   # one push down, not two


def test_quit_refused_from_a_foreign_page(client):
    c, app, _ = client
    stopped = []
    app.state.quit = lambda: stopped.append(1)
    assert c.post("/quit", headers={"origin": "https://evil.example"}).status_code == 403 and stopped == []


def test_autostart_switch_writes_and_removes_the_entry(client):
    c, _, settings = client
    base = {"source_dir": settings["source_dir"], "seller.key": ["alex"], "seller.name": ["Alex"],
            "seller.zipcode": ["10115"], "seller.city": ["Berlin"], "block.key": ["legal"], "block.text": ["x"],
            "d.seller": "alex", "d.texts": ["legal"], "d.type": "NEGOTIABLE", "l.max_publish": "3",
            "l.max_actions": "8", "l.pause_min": "45", "l.pause_max": "150", "llm.command": "cat"}
    c.post("/settings", data=dict(base, **{"a.login_start": "on"}))
    entry = desktop.autostart_path().read_text()
    assert " gui --background" in entry and "X-GNOME-Autostart-Delay=" in entry
    assert 'name="a.login_start" checked' in c.get("/settings").text
    c.post("/settings", data=base)
    assert not desktop.autostart_path().exists()


def test_menu_entry_opens_the_window(tmp_path):
    text = desktop.install_desktop_entry().read_text()
    assert "Exec=" in text and text.split("Exec=")[1].split("\n")[0].endswith(" gui")


def test_tray_labels_in_both_languages(monkeypatch):
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert launcher.tray_labels()["quit"] == "Beenden"
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert launcher.tray_labels()["open"] == "Open"


def test_second_start_only_recognises_kassist(tmp_path):
    answers = {"/ping": {"app": "kassist"}}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(answers.get(self.path, {"app": "other"})).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/"
    try:
        assert launcher.already_running(url)
        answers["/ping"] = {"app": "something-else"}
        assert not launcher.already_running(url)
    finally:
        srv.shutdown()
    assert not launcher.already_running(url)                          # nothing listening


def test_second_start_opens_a_window_on_the_running_one(monkeypatch, tmp_path):
    settings = Settings(_merge(DEFAULTS, {"source_dir": str(tmp_path), "data_dir": str(tmp_path / "data")}))
    monkeypatch.setattr(launcher, "already_running", lambda url: True)
    opened = []
    monkeypatch.setattr(launcher, "window_opener", lambda s, url: lambda: opened.append(url))
    monkeypatch.setattr(launcher, "Scheduler", lambda s: pytest.fail("a second server was started"))
    launcher.run(settings, window=True)
    launcher.run(settings, window=True, background=True)              # autostart while running: nothing
    assert opened == ["http://127.0.0.1:8765/"]


def test_portal_starts_chrome_on_demand(tmp_path, no_real_browser_or_notifications):
    settings = Settings(_merge(DEFAULTS, {"source_dir": str(tmp_path), "data_dir": str(tmp_path / "data")}))
    engine._portal(settings, require_login=False)
    assert no_real_browser_or_notifications == [("ensure", None)]


def test_tray_helper_needs_nothing_from_kassist():
    import ast
    tree = ast.parse((desktop.HERE.parent / "tray.py").read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
        {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    levels = {n.level for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(m and m.startswith("kassist") for m in mods) and levels == {0}   # runs with the system Python


def test_window_watch_closes_browser_once_when_the_app_window_goes(tmp_path):
    import threading
    profile = tmp_path / "gui-window"
    proc = tmp_path / "proc"
    (proc / "123").mkdir(parents=True)
    # as Chrome really shows it: the arguments rewritten into one space-separated field
    (proc / "123" / "cmdline").write_bytes(b"/opt/google/chrome/chrome --app=x --user-data-dir=" + bytes(profile)
                                           + b" --no-first-run\0")
    (proc / "124").mkdir()
    (proc / "124" / "cmdline").write_bytes(b"chrome\0--user-data-dir=" + bytes(profile) + b"\0")   # NUL-separated
    assert launcher.window_open(profile, proc)
    (proc / "124" / "cmdline").write_bytes(b"bash\0")
    (proc / "77").mkdir()
    (proc / "77" / "cmdline").write_bytes(b"chrome\0--user-data-dir=" + bytes(profile) + b"-other\0")
    assert launcher.window_open(profile, proc)
    (proc / "123" / "cmdline").write_bytes(b"bash\0")
    assert not launcher.window_open(profile, proc)

    states = iter([False, True, True, False, False, True, False])
    stop, closed = threading.Event(), []

    def is_open():
        try:
            return next(states)
        except StopIteration:
            stop.set()
            return False
    launcher.watch_window(None, stop, lambda: closed.append(1), interval=0, is_open=is_open)
    assert len(closed) == 2                     # open→closed twice; never closed before it was seen open


def test_tray_click_raises_the_open_window_instead_of_a_second_one(tmp_path, monkeypatch):
    from kassist.config import DEFAULTS, Settings, _merge
    settings = Settings(_merge(DEFAULTS, {"data_dir": str(tmp_path)}))
    monkeypatch.setattr(launcher.shutil, "which", lambda name: "/usr/bin/" + name)
    started, raised, state = [], [], {"open": False, "focus": True}
    opener = launcher.window_opener(settings, "http://127.0.0.1:8765/", is_open=lambda: state["open"],
                                    focus=lambda: raised.append(1) or state["focus"],
                                    popen=lambda args, **kw: started.append(args), raise_new=lambda: None)
    opener()                                            # nothing open: start the window
    assert len(started) == 1 and "--class=kassist" in started[0] and raised == []
    state["open"] = True
    opener()                                            # open: raise it, no second window
    assert len(started) == 1 and raised == [1]
    state["focus"] = False
    opener()                                            # open but cannot be raised (no wmctrl): new window
    assert len(started) == 2
    # exact window matching: test_focus_window_matches_the_exact_kassist_class_not_the_browser_profile


def test_focus_window_matches_the_exact_kassist_class_not_the_browser_profile(monkeypatch):
    monkeypatch.setattr(launcher.shutil, "which", lambda name: "/usr/bin/" + name)
    listing = ("0x0a200003  0 google-chrome (/x/kassist/chrome-profile).Google-chrome  host Meine Anzeigen\n"
               "0x06200003  0 127.0.0.1.kassist     host Melli · kassist\n")
    calls = []

    def run(args, **kw):
        calls.append(args)
        return type("R", (), {"stdout": listing if args == ["wmctrl", "-lx"] else "", "returncode": 0})()
    assert launcher.focus_window(run)
    assert calls[-1] == ["wmctrl", "-i", "-a", "0x06200003"]
    listing = listing.splitlines()[0] + "\n"                                 # only the browser is open
    calls.clear()
    assert not launcher.focus_window(run) and calls == [["wmctrl", "-lx"]]


def test_new_window_is_raised_once_it_exists():
    tries = iter([False, False, True])
    slept = []
    assert launcher.raise_when_shown(focus=lambda: next(tries), sleep=slept.append)
    assert len(slept) == 2                                     # raised as soon as the window was there
    assert not launcher.raise_when_shown(focus=lambda: False, wait=1, step=0.5, sleep=lambda s: None)
