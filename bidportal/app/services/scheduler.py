"""Daily morning job: scan SAM.gov, then write the briefing.

* ``python main.py serve`` starts a BackgroundScheduler inside the web server
  (unless SCHEDULER_ENABLED=false or --no-scheduler).
* ``python main.py schedule`` runs a BlockingScheduler on its own, for a
  machine that should scan without the dashboard running.
* Prefer cron / Windows Task Scheduler? Point them at ``python main.py daily``.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import Settings, get_settings
from app.services.daily_brief import generate_brief
from app.services.scanner import run_scan

log = logging.getLogger("bidportal.scheduler")
_lock = threading.Lock()


def daily_job(mode: Optional[str] = None, settings: Optional[Settings] = None) -> dict:
    """Scan then brief. Live mode when a SAM key exists, otherwise mock mode."""
    settings = settings or get_settings()
    mode = mode or ("live" if settings.has_sam_key else "mock")
    if not _lock.acquire(blocking=False):
        log.warning("daily job already running; skipped")
        return {"skipped": True}
    try:
        scan = run_scan(mode=mode, settings=settings)
        brief = generate_brief(settings=settings)
        log.info("daily job done: %s new, brief %s", scan.new, brief.md_path)
        return {"mode": mode, "new": scan.new, "errors": scan.errors, "brief": str(brief.md_path)}
    finally:
        _lock.release()


def _trigger(settings: Settings) -> CronTrigger:
    hour, minute = (int(x) for x in settings.schedule_time.split(":"))
    return CronTrigger(hour=hour, minute=minute, timezone=settings.timezone)


def start_background(settings: Optional[Settings] = None) -> BackgroundScheduler:
    settings = settings or get_settings()
    scheduler = BackgroundScheduler(timezone=settings.timezone)
    scheduler.add_job(daily_job, _trigger(settings), id="daily", replace_existing=True,
                      misfire_grace_time=3 * 3600, coalesce=True, max_instances=1)
    scheduler.start()
    log.info("scheduler started; next run %s", next_run(scheduler))
    return scheduler


def next_run(scheduler) -> Optional[datetime]:
    job = scheduler.get_job("daily")
    return getattr(job, "next_run_time", None) if job else None


def run_blocking(settings: Optional[Settings] = None) -> None:
    settings = settings or get_settings()
    scheduler = BlockingScheduler(timezone=settings.timezone)
    scheduler.add_job(daily_job, _trigger(settings), id="daily", replace_existing=True,
                      misfire_grace_time=3 * 3600, coalesce=True, max_instances=1)
    print(f"Daily scan scheduled for {settings.schedule_time} {settings.timezone}. Press Ctrl+C to stop.")
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        pass
