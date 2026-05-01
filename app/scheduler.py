"""APScheduler integration."""
from __future__ import annotations

import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import Settings


log = logging.getLogger(__name__)
JOB_ID = "newstrading.run_daily"


def build_trigger(settings: Settings) -> CronTrigger:
    cron = settings.get("schedule_cron", "0 8 * * *") or "0 8 * * *"
    tz = settings.get("schedule_tz", "Asia/Hong_Kong") or "Asia/Hong_Kong"
    return CronTrigger.from_crontab(cron, timezone=tz)


def install_job(scheduler: AsyncIOScheduler, settings: Settings, callback) -> None:
    """(Re-)install the daily job. `callback` is an async callable taking no args."""
    if scheduler.get_job(JOB_ID):
        scheduler.remove_job(JOB_ID)
    if not settings.get_bool("schedule_enabled", default=True):
        log.info("scheduler: disabled by settings")
        return
    trigger = build_trigger(settings)
    scheduler.add_job(callback, trigger=trigger, id=JOB_ID, replace_existing=True)
    log.info("scheduler: job installed (%s)", trigger)
