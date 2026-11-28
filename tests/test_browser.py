"""Focus handling of the Kleinanzeigen window: no X server, no Chrome (fake xprop/wmctrl calls)."""
import subprocess

from kassist import browser

REAL_SHOW, REAL_HIDE = browser.show, browser.hide        # conftest replaces them per test; here they run for real


class Done:
    def __init__(self, out: str = ""):
        self.stdout, self.returncode = out, 0


def test_active_window_and_focus_back_only_from_the_browser(monkeypatch):
    monkeypatch.setattr(browser.shutil, "which", lambda name: "/usr/bin/" + name)
    state = {"active": "0x0a200003"}
    classes = {"0x0a200003": 'WM_CLASS(STRING) = "google-chrome (/x/kassist/chrome-profile)", "Google-chrome"',
               "0x06200003": 'WM_CLASS(STRING) = "127.0.0.1", "kassist"'}
    calls = []

    def run(args, **kw):
        calls.append(args)
        if args[:2] == ["xprop", "-root"]:
            return Done(f"_NET_ACTIVE_WINDOW(WINDOW): window id # {state['active']}\n")
        if args[:2] == ["xprop", "-id"]:
            return Done(classes.get(args[2], ""))
        return Done()
    assert browser.active_window(run) == "0x0a200003"
    assert browser.active_window(lambda *a, **k: Done("_NET_ACTIVE_WINDOW(WINDOW): window id # 0x0")) is None
    browser.focus_back("0x01", "/x/kassist/chrome-profile", run)           # the browser has it: hand back
    assert calls[-1] == ["wmctrl", "-i", "-a", "0x01"]
    calls.clear()
    state["active"] = "0x06200003"                                           # the person moved to kassist
    browser.focus_back("0x01", "/x/kassist/chrome-profile", run)
    assert ["wmctrl", "-i", "-a", "0x01"] not in calls                       # focus stays where they are
    calls.clear()
    browser.focus_back(None, "/x/kassist/chrome-profile", run)               # nothing to hand back
    assert calls == []
    monkeypatch.setattr(browser.shutil, "which", lambda name: None)
    assert browser.active_window(run) is None                                # no X11 tools: quietly nothing


def test_show_while_working_hands_the_focus_back(monkeypatch):
    from kassist.config import DEFAULTS, Settings, _merge
    settings = Settings(_merge(DEFAULTS, {}))
    events = []
    monkeypatch.setattr(browser, "running", lambda port: True)
    monkeypatch.setattr(browser, "active_window", lambda: "0xabc")
    monkeypatch.setattr(browser, "focus_back", lambda win, taken_by: events.append(("back", win)))
    async def fake_set_window(port, state, url=None, activate=True):
        events.append(("window", activate) if state == "normal" else ("minimize", None))
    monkeypatch.setattr(browser, "_set_window", fake_set_window)
    monkeypatch.setattr(browser, "_run", lambda coro: __import__("asyncio").run(coro))
    monkeypatch.setattr(browser.time, "sleep", lambda s: None)
    monkeypatch.setattr(browser, "show", REAL_SHOW)
    monkeypatch.setattr(browser, "hide", REAL_HIDE)        # window calls go to fake_set_window, never to Chrome
    with browser.shown_while(settings):
        pass
    assert events[0] == ("window", False) and ("back", "0xabc") in events      # shown without activation, focus back
    events.clear()
    browser.show(settings)                                 # a person is needed: real focus, nothing handed back
    assert events == [("window", True)]


def test_set_window_activates_only_when_asked(monkeypatch):
    import asyncio

    import nodriver

    from kassist import portal
    sent = []

    class Tab:
        target_id = "t1"

        async def send(self, command):
            sent.append(command.__name__)                  # cdp commands are generators named like the command
            return (7, None) if command.__name__ == "get_window_for_target" else None

        async def get(self, url):
            sent.append("get")

    class FakeBrowser:
        main_tab, tabs = Tab(), []

    async def fake_start(cfg):
        return FakeBrowser()

    async def fake_disconnect(b):
        pass
    monkeypatch.setattr(nodriver, "start", fake_start)
    monkeypatch.setattr(portal, "disconnect", fake_disconnect)
    asyncio.run(browser._set_window(9, "normal", activate=False))
    assert "set_window_bounds" in sent and "activate_target" not in sent
    sent.clear()
    asyncio.run(browser._set_window(9, "normal"))
    assert sent[-1] == "activate_target"
