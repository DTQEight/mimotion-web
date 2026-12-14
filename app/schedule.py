# -*- coding: utf-8 -*-
"""定时调度：每天在指定小时执行，分钟可随机，避免固定时间被风控。"""
import random
import threading
from datetime import datetime, timedelta

import pytz
from apscheduler.schedulers.background import BackgroundScheduler

TZ = pytz.timezone("Asia/Shanghai")


class ScheduleManager:
    def __init__(self, store, runner):
        self.store = store
        self.runner = runner
        self.scheduler = BackgroundScheduler(timezone=TZ)
        self.job_id = "daily_step_run"
        self.next_run = None
        self.pending_slot = ""
        self.last_slot = self._load_last_slot()
        self._lock = threading.Lock()

    def _load_last_slot(self) -> str:
        """已执行的小时槽位（YYYY-MM-DD HH），用于避免同一小时重复执行。"""
        slot = self.store.get_last_slot()
        if not slot:
            runs = self.store.list_runs(1)
            if runs and runs[0].get("started_at"):
                slot = runs[0]["started_at"][:13]
        return slot

    def start(self):
        self.scheduler.start()
        self.sync()

    def shutdown(self):
        try:
            self.scheduler.shutdown(wait=False)
        except Exception:
            pass

    def sync(self):
        """按最新配置重算下一次执行时间。"""
        with self._lock:
            settings = self.store.get_settings()
            try:
                self.scheduler.remove_job(self.job_id)
            except Exception:
                pass
            self.next_run = None
            if not settings.get("schedule_enabled"):
                return None
            hours = self._collect_hours(settings)
            if not hours:
                return None
            nxt = self._calc_next(hours, settings, self.last_slot)
            if nxt is None:
                return None
            self.next_run = nxt
            self.pending_slot = nxt.strftime("%Y-%m-%d %H")
            self.scheduler.add_job(
                self._fire,
                "date",
                run_date=nxt,
                id=self.job_id,
                replace_existing=True,
                misfire_grace_time=600,
            )
            return nxt

    def _collect_hours(self, settings) -> list:
        """全局小时 ∪ 所有启用账号的自定义小时。"""
        hours = set(settings.get("hours") or [])
        for acc in self.store.list_accounts():
            if not acc.get("enabled"):
                continue
            raw = str(acc.get("custom_hours") or "")
            for item in raw.replace("，", ",").split(","):
                item = item.strip()
                if item.isdigit() and 0 <= int(item) <= 23:
                    hours.add(int(item))
        return sorted(hours)

    def _calc_next(self, hours, settings, exclude_slot=""):
        now = datetime.now(TZ)
        for day_offset in (0, 1):
            base = now + timedelta(days=day_offset)
            candidates = []
            for h in hours:
                minute = random.randint(0, 59) if settings.get("random_minute") else int(settings.get("minute", 0))
                cand = base.replace(hour=int(h), minute=minute, second=0, microsecond=0)
                if cand <= now + timedelta(seconds=30):
                    continue
                if exclude_slot and cand.strftime("%Y-%m-%d %H") == exclude_slot:
                    continue
                candidates.append(cand)
            if candidates:
                return min(candidates)
        return None

    def _fire(self):
        self.last_slot = self.pending_slot or datetime.now(TZ).strftime("%Y-%m-%d %H")
        self.store.set_last_slot(self.last_slot)
        ok, msg = self.runner.start("schedule")
        print(f"[schedule] {msg}")
        self.sync()

    def next_run_str(self):
        return self.next_run.strftime("%Y-%m-%d %H:%M:%S") if self.next_run else ""
