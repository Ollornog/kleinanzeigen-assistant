from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from kassist import bot, engine
from kassist.config import DEFAULTS, Settings, _merge
from kassist.gui import create_app
from kassist.gui.scheduler import Scheduler
from kassist.state import ItemState, Store

T0 = datetime(2026, 11, 22, 12, 0)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture
def setup(tmp_path, monkeypatch):
    settings = Settings(_merge(DEFAULTS, {"source_dir": str(tmp_path), "data_dir": str(tmp_path / "data")}))
    calls = []
    monkeypatch.setattr(engine, "tick", lambda s, st, **k: calls.append("tick") or ["✅ x: done"])
    monkeypatch.setattr(engine, "poll_inbox", lambda s, st, **k: calls.append("inbox") or [])
    clock = Clock()
    return settings, Scheduler(settings, clock=clock), clock, calls


def test_sync_on_start_then_daily(setup):
    settings, sched, clock, calls = setup
    sched.trigger()
    assert sched.due(clock.now) == "sync"
    sched.run_once("sync")
    assert calls == ["tick", "inbox"] and sched.last_sync == T0 and sched.last_report == ["✅ x: done"]
    store = Store(settings.db_path)
    store.save_item(ItemState("KVM", status="online", ad_id=1))
    store.close()
    clock.now = T0 + timedelta(hours=23, minutes=59)
    sched.last_inbox = clock.now
    assert sched.due(clock.now) is None
    clock.now = T0 + timedelta(hours=24)
    assert sched.due(clock.now) == "sync"                 # daily by default


def test_nothing_listed_nothing_due_no_sync(setup, tmp_path):
    settings, sched, clock, calls = setup
    sched._start_due = True                               # what start() does with on_start
    assert sched.due(clock.now) is None and sched.idle and sched.last_sync == T0
    assert sched.status()["idle"] is True
    clock.now = T0 + timedelta(days=1)
    assert sched.due(clock.now) is None                   # still nothing: no browser, no traffic
    sched.trigger()
    assert sched.due(clock.now) == "sync"                 # the button always syncs


def test_due_offline_action_starts_a_sync(setup, monkeypatch):
    settings, sched, clock, calls = setup
    from kassist import planner
    monkeypatch.setattr(planner, "plan", lambda found, items, today, **k: ["publish Helm"])
    sched._start_due = True
    assert sched.due(clock.now) == "sync" and not sched.idle  # approved new ad: sync even with nothing online


def test_start_sync_with_ads_online(setup):
    settings, sched, clock, calls = setup
    store = Store(settings.db_path)
    store.save_item(ItemState("KVM", status="reserved", ad_id=1))
    store.close()
    sched._start_due = True
    assert sched.due(clock.now) == "sync"


def test_inbox_every_ten_minutes_only_with_active_ads(setup):
    settings, sched, clock, calls = setup
    sched.run_once("sync")
    store = Store(settings.db_path)
    store.save_item(ItemState("KVM", status="online", ad_id=1))
    store.close()
    clock.now = T0 + timedelta(minutes=9)
    assert sched.due(clock.now) is None
    clock.now = T0 + timedelta(minutes=10)
    assert sched.due(clock.now) == "inbox"
    sched.run_once("inbox")
    assert calls[-1] == "inbox" and sched.last_inbox == clock.now
    clock.now += timedelta(minutes=5)
    assert sched.due(clock.now) is None


def test_disabled_auto_only_runs_on_demand(setup):
    settings, sched, clock, calls = setup
    settings.raw["auto"] = {**settings.raw["auto"], "enabled": False}
    clock.now = T0 + timedelta(days=1)
    assert sched.due(clock.now) is None and sched.status()["auto"] is False
    sched.trigger()
    assert sched.due(clock.now) == "sync"


def test_errors_are_kept_and_retry_waits(setup, monkeypatch):
    settings, sched, clock, calls = setup

    def boom(s, st, **k):
        raise RuntimeError("not logged in")
    monkeypatch.setattr(engine, "tick", boom)
    sched.run_once("sync")
    assert "not logged in" in sched.status()["error"] and sched.last_sync == T0
    assert sched.due(T0 + timedelta(minutes=1)) is None


def test_one_run_at_a_time(setup):
    settings, sched, clock, calls = setup
    sched._lock.acquire()
    sched.run_once("sync")
    assert calls == []
    sched._lock.release()


def test_sync_button_and_status_route(setup):
    settings, sched, clock, calls = setup
    c = TestClient(create_app(settings, scheduler=sched))
    r = c.post("/sync", headers={"referer": "http://127.0.0.1:8765/inbox"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/inbox" and calls == ["tick", "inbox"]
    s = c.get("/status").json()
    assert s["last_sync"] == "12:00" and s["next_sync"] == "23.11. 12:00" and s["running"] is None
    page = c.get("/", headers={"accept-language": "de"}).text
    assert "Jetzt synchronisieren" in page and "zuletzt 12:00" in page and "Browser anzeigen" in page


def test_bot_errors_needing_a_person_bring_the_browser_up(setup, monkeypatch, no_real_browser_or_notifications):
    settings, *_ = setup
    shown = no_real_browser_or_notifications
    monkeypatch.setattr(bot, "run", lambda s, c, ads=None: bot.BotResult(False, "[ERROR] Captcha detected, please solve"))
    engine.run_bot(settings, "publish", "new")
    assert shown[0] == ("ensure", None)                                  # Chrome started on demand
    assert shown[1] == ("show", None) and shown[-1] == ("show", None)   # shown during the run, kept up after
    shown.clear()
    monkeypatch.setattr(bot, "run", lambda s, c, ads=None: bot.BotResult(False, "[ERROR] network down"))
    engine.run_bot(settings, "publish", "new")
    assert shown == [("ensure", None), ("show", None), ("hide", None)]   # plain error: back to minimized
    shown.clear()
    settings.raw["browser"] = {**settings.raw["browser"], "show_during_actions": False}
    monkeypatch.setattr(bot, "run", lambda s, c, ads=None: bot.BotResult(True, "ok"))
    engine.run_bot(settings, "update", "1")
    assert shown == [("ensure", None)]


def test_jobs_queue_run_in_order_and_report(setup):
    settings, sched, clock, calls = setup
    done = []
    sched.on_done = done.append
    sched._thread = object()                               # as if the background loop runs: submit only queues
    a = sched.submit("Helm", "prices", "prices", lambda st: ("success", "median 90 €"))
    b = sched.submit("KVM", "run", "run", lambda st: (_ for _ in ()).throw(RuntimeError("boom")))
    assert not a.done and sched.busy("Helm") == {"prices"} and sched.busy("KVM") == {"run"}
    assert [j["key"] for j in sched.status()["queue"]] == ["Helm", "KVM"] and sched.status()["done_seq"] == 0
    sched._run_job(sched._jobs.popleft())
    sched._run_job(sched._jobs.popleft())
    assert (a.flash_kind, a.message) == ("success", "median 90 €")
    assert b.flash_kind == "destructive" and "boom" in b.message and b.message.startswith("❌ run:")
    assert [j.key for j in done] == ["Helm", "KVM"] and sched.status()["done_seq"] == 2
    assert sched.busy("Helm") == set() and sched.status()["job"] is None


def test_jobs_go_before_the_scheduled_sync(setup, monkeypatch):
    settings, sched, clock, calls = setup
    order = []
    monkeypatch.setattr(sched, "due", lambda now: (order.append("due"), sched._stop.set(), None)[2])
    sched._jobs.append(__import__("kassist.gui.scheduler", fromlist=["Job"]).Job(
        "Helm", "prices", "prices", lambda st: (order.append("job"), ("success", "ok"))[1]))
    sched._wake.set()
    sched._loop()
    assert order == ["job", "due"]


def test_without_the_loop_a_job_runs_right_away(setup):
    settings, sched, clock, calls = setup
    job = sched.submit("Helm", "prices", "prices", lambda st: ("success", "done"))
    assert job.done and job.message == "done" and sched.status()["done_seq"] == 1


def test_status_shows_sync_progress_while_running(setup):
    import time as _t
    settings, sched, clock, calls = setup
    assert sched.status()["progress"] is None
    sched.running = "sync"
    sched._report({"done": 1, "total": 9, "next": "KVM Switch", "pause_until": _t.mktime((2026, 11, 29, 4, 11, 20, 0, 0, -1))})
    assert sched.status()["progress"] == {"done": 1, "total": 9, "next": "KVM Switch", "pause_until": "04:11:20"}
    sched.running = None
    assert sched.status()["progress"] is None                                    # nothing runs: no progress


def test_run_once_hands_tick_a_progress_reporter_and_clears_it(setup, monkeypatch):
    settings, sched, clock, calls = setup
    def tick(s, st, progress=None, **k):
        progress({"done": 0, "total": 1, "current": "x"})
        assert sched.status()["progress"] == {"done": 0, "total": 1, "current": "x"}
        return ["✅ x: done"]
    monkeypatch.setattr(engine, "tick", tick)
    sched.run_once("sync")
    assert sched.progress is None and sched.last_report == ["✅ x: done"]


def test_a_run_cut_by_the_limits_gets_a_follow_up_run_soon(setup, monkeypatch):
    settings, sched, clock, calls = setup
    lefts = [2, 0]
    def tick(s, st, progress=None, **k):
        calls.append("tick")
        progress({"phase": "done", "left": lefts.pop(0)})
        return []
    monkeypatch.setattr(engine, "tick", tick)
    settings.raw["auto"]["enabled"] = False                       # also when the automatic sync is off
    sched.run_once("sync")
    assert sched.followup_at == T0 + timedelta(minutes=20) and sched.next_sync() == T0 + timedelta(minutes=20)
    clock.now = T0 + timedelta(minutes=19)
    assert sched.due(clock.now) is None
    clock.now = T0 + timedelta(minutes=20)
    assert sched.due(clock.now) == "sync"
    sched.run_once("sync")
    assert sched.followup_at is None and sched.next_sync() is None   # nothing left: no follow-up
