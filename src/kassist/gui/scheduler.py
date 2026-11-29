"""Background sync while kassist runs: on start, then every `sync_minutes` (due actions + messages),
messages every `inbox_minutes` while ads are online. One run at a time; manual "sync now" joins in.
With nothing online and nothing due (no approved new ad, no expiry) the scheduled sync is skipped:
no browser, no traffic to Kleinanzeigen. The button always syncs.

Item actions that work in the Kleinanzeigen browser (publish, price check, reserve, delete …) are jobs:
queued, run one after the other in the same thread as the sync, so the page answers at once and the
person sees in the sidebar what runs."""
from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from .. import engine, planner
from ..config import Settings
from ..state import Store

ACTIVE = ("online", "reserved")


@dataclass
class Job:
    """One item action for the background: `work(store)` returns (flash kind, message)."""
    key: str
    kind: str                                    # run | prices | reserve | activate | withdraw | sold | archive | trash
    label: str
    work: Callable[[Store], tuple[str, str]] = field(repr=False)
    id: int = 0
    done: bool = False
    flash_kind: str = "info"
    message: str = ""

    def view(self) -> dict[str, Any]:
        return {"id": self.id, "key": self.key, "kind": self.kind, "label": self.label}


class Scheduler:
    def __init__(self, settings: Settings, clock: Callable[[], datetime] = datetime.now) -> None:
        self.settings = settings
        self.clock = clock
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._force = False
        self._thread: threading.Thread | None = None
        self.running: str | None = None          # "sync" | "inbox" while working
        self.progress: dict[str, Any] | None = None   # where a sync stands (engine.tick reports it)
        self.followup_at: datetime | None = None   # a run left actions over (limits): the rest soon, not tomorrow
        self.last_sync: datetime | None = None
        self.last_inbox: datetime | None = None
        self.last_report: list[str] = []
        self.last_error: str | None = None
        self.idle = False                        # last scheduled sync skipped: nothing to do
        self.started = clock()
        self._start_due = False
        self._jobs: deque[Job] = deque()
        self._ids = itertools.count(1)
        self.job: Job | None = None              # the job running now
        self.done_seq = 0                        # counts finished jobs: an open page reloads when it changes
        self.on_done: Callable[[Job], None] | None = None

    # --- control ---------------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is None:
            if self.settings["auto"].get("on_start", True):
                self._start_due = True
            self._thread = threading.Thread(target=self._loop, name="kassist-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def submit(self, key: str, kind: str, label: str, work: Callable[[Store], tuple[str, str]]) -> Job:
        """Queue an item action. Without the background loop (`kassist panel`, tests) it runs right here."""
        job = Job(key, kind, label, work, id=next(self._ids))
        if self._thread is None:
            self._run_job(job)
            return job
        self._jobs.append(job)
        self._wake.set()
        return job

    def busy(self, key: str) -> set[str]:
        """Kinds of the jobs queued or running for one item (their buttons spin)."""
        jobs = list(self._jobs) + ([self.job] if self.job else [])
        return {j.kind for j in jobs if j.key == key}

    def _run_job(self, job: Job) -> None:
        with self._lock:                         # waits for a running sync, then holds the browser
            self.running, self.job = "job", job
            store = Store(self.settings.db_path)
            try:
                job.flash_kind, job.message = job.work(store)
            except Exception as exc:  # noqa: BLE001 - shown to the person, the loop goes on
                job.flash_kind, job.message = "destructive", f"❌ {job.label}: {exc}"[:600]
            finally:
                store.close()
                job.done = True
                self.running, self.job = None, None
                self.done_seq += 1
        if self.on_done:
            self.on_done(job)

    def trigger(self) -> None:
        """Sync now (from the button)."""
        self._force = True
        self._wake.set()

    # --- state -------------------------------------------------------------------------------------
    def _cfg(self) -> dict[str, Any]:
        return self.settings["auto"]

    def next_sync(self) -> datetime | None:
        regular = None
        if self._cfg().get("enabled", True):
            regular = (self.last_sync or self.started) + timedelta(minutes=int(self._cfg()["sync_minutes"]))
        if self.followup_at is not None:
            return min(self.followup_at, regular) if regular else self.followup_at
        return regular

    def next_inbox(self, active: bool) -> datetime | None:
        if not self._cfg().get("enabled", True) or not active:
            return None
        base = max(t for t in (self.last_inbox, self.last_sync, self.started) if t is not None)
        return base + timedelta(minutes=int(self._cfg()["inbox_minutes"]))

    def has_work(self) -> bool:
        """Anything online, or an action due offline (approved new ad, republish, …)?"""
        if self.has_active_ads():
            return True
        store = Store(self.settings.db_path)
        try:
            items = {i.key: i for i in store.items()}
        finally:
            store.close()
        found = list(engine.listings(self.settings).values())
        return bool(planner.plan(found, items, self.clock().date()))

    def has_active_ads(self) -> bool:
        store = Store(self.settings.db_path)
        try:
            return any(i.status in ACTIVE for i in store.items())
        finally:
            store.close()

    def status(self) -> dict[str, Any]:
        today = self.clock().date()
        fmt = lambda d: (d.strftime("%H:%M") if d.date() == today else d.strftime("%d.%m. %H:%M")) if d else None  # noqa: E731
        return {"running": self.running, "last_sync": fmt(self.last_sync), "last_inbox": fmt(self.last_inbox),
                "next_sync": fmt(self.next_sync()), "error": self.last_error, "idle": self.idle,
                "report": self.last_report[-5:], "auto": bool(self._cfg().get("enabled", True)),
                "job": self.job.view() if self.job else None, "queue": [j.view() for j in self._jobs],
                "done_seq": self.done_seq, "progress": self._progress_view()}

    def _progress_view(self) -> dict[str, Any] | None:
        p = self.progress
        if not p or not self.running:
            return None
        out = dict(p)
        if "pause_until" in out:
            out["pause_until"] = datetime.fromtimestamp(out["pause_until"]).strftime("%H:%M:%S")
        return out

    def _report(self, progress: dict[str, Any]) -> None:
        self.progress = progress

    # --- work --------------------------------------------------------------------------------------
    def due(self, now: datetime) -> str | None:
        """What to run now: "sync", "inbox" or None."""
        if self._force:
            return "sync"
        if self.followup_at is not None and now >= self.followup_at:
            return "sync"                         # the rest of a run cut by the limits (also with auto sync off)
        if not self._cfg().get("enabled", True):
            return None
        nxt = self.next_sync()
        if self._start_due or (nxt is not None and now >= nxt):
            self._start_due = False
            try:
                work = self.has_work()
            except Exception:  # noqa: BLE001 - when unsure (folder not readable), sync
                work = True
            self.idle = not work
            if work:
                return "sync"
            self.last_sync = now                  # skipped: check again after a full interval
            return None
        inbox = self.next_inbox(self.has_active_ads())
        if inbox is not None and now >= inbox:
            return "inbox"
        return None

    def run_once(self, kind: str) -> None:
        if not self._lock.acquire(blocking=False):
            return
        self.running = kind
        store = Store(self.settings.db_path)
        try:
            if kind == "sync":
                self._force = False
                self.followup_at = None
                self.progress = None
                report = engine.tick(self.settings, store, progress=self._report)
                left = int((self.progress or {}).get("left") or 0)
                if left:
                    minutes = int(self.settings["limits"].get("followup_minutes", 20))
                    self.followup_at = self.clock() + timedelta(minutes=minutes)
                try:
                    engine.poll_inbox(self.settings, store)
                    self.last_inbox = self.clock()
                except Exception as exc:  # noqa: BLE001 - messages failing must not hide the run report
                    report.append(f"❌ inbox: {exc}")
                self.last_report = report
                self.last_sync = self.clock()
            else:
                engine.poll_inbox(self.settings, store)
                self.last_inbox = self.clock()
            self.last_error = next((line for line in self.last_report if line.startswith("❌")), None) \
                if kind == "sync" else None
        except Exception as exc:  # noqa: BLE001 - keep the loop alive, show the error
            self.last_error = str(exc)[:300]
            if kind == "sync":
                self.last_sync = self.clock()    # wait a full interval before retrying
            else:
                self.last_inbox = self.clock()
        finally:
            store.close()
            self.running = None
            self.progress = None
            self._lock.release()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._jobs:                       # the person's actions first
                self._run_job(self._jobs.popleft())
                continue
            kind = self.due(self.clock())
            if kind:
                self.run_once(kind)
            self._wake.wait(30)
            self._wake.clear()
