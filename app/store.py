# -*- coding: utf-8 -*-
"""SQLite 持久化：全局配置、账号、token 缓存、运行记录。"""
import base64
import hashlib
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import pytz

from .crypto import decrypt_data, encrypt_data

TZ = pytz.timezone("Asia/Shanghai")

ACCOUNT_CUSTOM_COLUMNS = {
    "custom_hours": "TEXT DEFAULT ''",
    "custom_min_step": "INTEGER DEFAULT 0",
    "custom_max_step": "INTEGER DEFAULT 0",
}

DEFAULT_SETTINGS = {
    "min_step": 18000,
    "max_step": 25000,
    "scale_by_time": True,
    "increment_only": True,
    "schedule_enabled": True,
    "hours": [8, 10, 12, 14, 16, 18, 20],
    "random_minute": True,
    "minute": 0,
    "sleep_gap": 5,
    "concurrent": False,
    "retry": 3,
    "push_mode": "always",
    "pushplus_token": "",
    "pushplus_hour": "",
    "pushplus_max": 30,
    "wecom_key": "",
    "telegram_token": "",
    "telegram_chat_id": "",
}

INT_KEYS = {"min_step", "max_step", "minute", "sleep_gap", "retry", "pushplus_max"}
BOOL_KEYS = {"scale_by_time", "increment_only", "schedule_enabled", "random_minute", "concurrent"}
STR_KEYS = {"push_mode", "pushplus_token", "pushplus_hour", "wecom_key", "telegram_token", "telegram_chat_id"}


class Store:
    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.key = self._load_key()
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(os.path.join(data_dir, "mimotion.db"), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self._init_tables()
            self._migrate_tables()
            self._init_settings()
            self._backfill_history()

    # ---------- 加密 ----------
    def _load_key(self) -> bytes:
        path = os.path.join(self.data_dir, "secret.key")
        if os.path.exists(path):
            with open(path, "rb") as f:
                key = f.read()
            if len(key) == 16:
                return key
        key = os.urandom(16)
        with open(path, "wb") as f:
            f.write(key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return key

    def encrypt(self, text: str) -> str:
        if text is None:
            text = ""
        return base64.b64encode(encrypt_data(text.encode("utf-8"), self.key, None)).decode("ascii")

    def decrypt(self, blob: str) -> str:
        if not blob:
            return ""
        return decrypt_data(base64.b64decode(blob.encode("ascii")), self.key, None).decode("utf-8")

    # ---------- 初始化 ----------
    def _init_tables(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                password_enc TEXT NOT NULL,
                remark TEXT DEFAULT '',
                enabled INTEGER DEFAULT 1,
                last_status TEXT DEFAULT '',
                last_step INTEGER,
                last_message TEXT DEFAULT '',
                last_run_at TEXT DEFAULT '',
                created_at TEXT DEFAULT '',
                updated_at TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS tokens (
                account_id INTEGER PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trigger TEXT DEFAULT 'manual',
                status TEXT DEFAULT 'running',
                started_at TEXT DEFAULT '',
                finished_at TEXT DEFAULT '',
                summary TEXT DEFAULT '',
                log TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS step_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER,
                day TEXT,
                step INTEGER,
                created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_step_history_account_day ON step_history(account_id, day);
            """
        )
        self.conn.commit()

    def _migrate_tables(self):
        """对已存在的库补齐账号自定义配置列。"""
        cols = {row["name"] for row in self.conn.execute("PRAGMA table_info(accounts)").fetchall()}
        for name, ddl in ACCOUNT_CUSTOM_COLUMNS.items():
            if name not in cols:
                self.conn.execute(f"ALTER TABLE accounts ADD COLUMN {name} {ddl}")
        self.conn.commit()

    def _backfill_history(self):
        """首次升级时用账号当天最后一次结果补一个趋势点，避免图表空白。"""
        count = self.conn.execute("SELECT COUNT(*) AS c FROM step_history").fetchone()["c"]
        if count:
            return
        today = datetime.now(TZ).strftime("%Y-%m-%d")
        rows = self.conn.execute(
            "SELECT id, last_step FROM accounts WHERE last_step IS NOT NULL AND last_run_at LIKE ?",
            (today + "%",),
        ).fetchall()
        for row in rows:
            self.conn.execute(
                "INSERT INTO step_history(account_id, day, step, created_at) VALUES(?,?,?,?)",
                (row["id"], today, row["last_step"], datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")),
            )
        self.conn.commit()

    def _init_settings(self):
        row = self.conn.execute("SELECT value FROM settings WHERE key='config'").fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES('config', ?)",
                (json.dumps(DEFAULT_SETTINGS, ensure_ascii=False),),
            )
        default_password = os.environ.get("APP_PASSWORD") or "mimotion"
        row = self.conn.execute("SELECT value FROM settings WHERE key='web_password_hash'").fetchone()
        if row is None:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES('web_password_hash', ?)",
                (self.hash_password(default_password),),
            )
        self.conn.commit()

    # ---------- 配置 ----------
    @staticmethod
    def hash_password(password: str) -> str:
        return hashlib.sha256(("mimotion::" + password).encode("utf-8")).hexdigest()

    def get_settings(self) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT value FROM settings WHERE key='config'").fetchone()
        conf = dict(DEFAULT_SETTINGS)
        if row:
            try:
                conf.update(json.loads(row["value"]))
            except Exception:
                pass
        return self._normalize(conf)

    def _normalize(self, conf: dict) -> dict:
        out = dict(DEFAULT_SETTINGS)
        for k in INT_KEYS:
            try:
                out[k] = int(conf.get(k, DEFAULT_SETTINGS[k]))
            except (TypeError, ValueError):
                out[k] = DEFAULT_SETTINGS[k]
        for k in BOOL_KEYS:
            v = conf.get(k, DEFAULT_SETTINGS[k])
            out[k] = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        for k in STR_KEYS:
            out[k] = str(conf.get(k, DEFAULT_SETTINGS[k]) or "")
        hours = conf.get("hours", DEFAULT_SETTINGS["hours"])
        if isinstance(hours, str):
            hours = [h for h in hours.replace("，", ",").split(",") if h.strip()]
        try:
            out["hours"] = sorted({int(h) for h in hours if 0 <= int(h) <= 23})
        except (TypeError, ValueError):
            out["hours"] = list(DEFAULT_SETTINGS["hours"])
        out["min_step"] = max(0, min(out["min_step"], 100000))
        out["max_step"] = max(out["min_step"], min(out["max_step"], 100000))
        out["sleep_gap"] = max(0, min(out["sleep_gap"], 600))
        out["retry"] = max(1, min(out["retry"], 10))
        out["pushplus_max"] = max(1, min(out["pushplus_max"], 200))
        if out["push_mode"] not in ("always", "failure", "off"):
            out["push_mode"] = "always"
        return out

    def save_settings(self, conf: dict) -> dict:
        clean = self._normalize({**self.get_settings(), **conf})
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES('config', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(clean, ensure_ascii=False),),
            )
            self.conn.commit()
        return clean

    def set_web_password(self, password: str):
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES('web_password_hash', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (self.hash_password(password),),
            )
            self.conn.commit()

    def get_web_password_hash(self) -> str:
        with self.lock:
            row = self.conn.execute("SELECT value FROM settings WHERE key='web_password_hash'").fetchone()
        return row["value"] if row else ""

    def get_last_slot(self) -> str:
        with self.lock:
            row = self.conn.execute("SELECT value FROM settings WHERE key='last_slot'").fetchone()
        return row["value"] if row else ""

    def set_last_slot(self, slot: str):
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key, value) VALUES('last_slot', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (slot,),
            )
            self.conn.commit()

    # ---------- 账号 ----------
    def list_accounts(self) -> list:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["password"] = ""
            item["has_password"] = bool(r["password_enc"])
            item["enabled"] = bool(r["enabled"])
            item.pop("password_enc", None)
            result.append(item)
        return result

    def get_account(self, account_id: int, with_password: bool = False):
        with self.lock:
            row = self.conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        if with_password:
            item["password"] = self.decrypt(item["password_enc"])
        item.pop("password_enc", None)
        return item

    @staticmethod
    def normalize_hours(value) -> str:
        """把小时列表/字符串规范成 "8,12,20"；非法输入返回空字符串。"""
        if value is None:
            return ""
        if isinstance(value, str):
            items = value.replace("，", ",").split(",")
        elif isinstance(value, (list, tuple, set)):
            items = list(value)
        else:
            return ""
        hours = set()
        for item in items:
            text = str(item).strip()
            if not text:
                continue
            try:
                hour = int(text)
            except (TypeError, ValueError):
                continue
            if 0 <= hour <= 23:
                hours.add(hour)
        if not hours:
            return ""
        return ",".join(str(h) for h in sorted(hours))

    def add_account(
        self,
        username: str,
        password: str,
        remark: str = "",
        enabled: bool = True,
        custom_hours: str = "",
        custom_min_step: int = 0,
        custom_max_step: int = 0,
    ) -> int:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO accounts(username, password_enc, remark, enabled, created_at, updated_at, "
                "custom_hours, custom_min_step, custom_max_step) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    username.strip(), self.encrypt(password), remark.strip(), 1 if enabled else 0, now, now,
                    self.normalize_hours(custom_hours), int(custom_min_step or 0), int(custom_max_step or 0),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def update_account(
        self,
        account_id: int,
        username=None,
        password=None,
        remark=None,
        enabled=None,
        custom_hours=None,
        custom_min_step=None,
        custom_max_step=None,
    ):
        old = self.get_account(account_id)
        fields, values = [], []
        if username is not None:
            fields.append("username=?")
            values.append(username.strip())
        if password:
            fields.append("password_enc=?")
            values.append(self.encrypt(password))
        if remark is not None:
            fields.append("remark=?")
            values.append(remark.strip())
        if enabled is not None:
            fields.append("enabled=?")
            values.append(1 if enabled else 0)
        if custom_hours is not None:
            fields.append("custom_hours=?")
            values.append(self.normalize_hours(custom_hours))
        if custom_min_step is not None:
            fields.append("custom_min_step=?")
            values.append(int(custom_min_step or 0))
        if custom_max_step is not None:
            fields.append("custom_max_step=?")
            values.append(int(custom_max_step or 0))
        if fields:
            fields.append("updated_at=?")
            values.append(time.strftime("%Y-%m-%d %H:%M:%S"))
            values.append(account_id)
            with self.lock:
                self.conn.execute(f"UPDATE accounts SET {','.join(fields)} WHERE id=?", values)
                self.conn.commit()
        if password or (username is not None and old and username.strip() != old["username"]):
            self.clear_tokens(account_id)

    def delete_account(self, account_id: int):
        with self.lock:
            self.conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
            self.conn.execute("DELETE FROM tokens WHERE account_id=?", (account_id,))
            self.conn.commit()

    def update_account_result(self, account_id: int, ok: bool, step, message: str):
        with self.lock:
            self.conn.execute(
                "UPDATE accounts SET last_status=?, last_step=?, last_message=?, last_run_at=? WHERE id=?",
                ("success" if ok else "failed", step, (message or "")[:500],
                 time.strftime("%Y-%m-%d %H:%M:%S"), account_id),
            )
            self.conn.commit()

    # ---------- 步数历史 ----------
    def add_history(self, account_id: int, step: int):
        now = datetime.now(TZ)
        with self.lock:
            self.conn.execute(
                "INSERT INTO step_history(account_id, day, step, created_at) VALUES(?,?,?,?)",
                (account_id, now.strftime("%Y-%m-%d"), int(step), now.strftime("%Y-%m-%d %H:%M:%S")),
            )
            self.conn.commit()

    def history_series(self, days: int = 14) -> dict:
        days = max(1, min(int(days or 14), 90))
        today = datetime.now(TZ).date()
        day_list = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days - 1, -1, -1)]
        start = day_list[0]
        with self.lock:
            rows = self.conn.execute(
                "SELECT h.account_id, h.day, MAX(h.step) AS step FROM step_history h "
                "WHERE h.day >= ? AND h.day <= ? GROUP BY h.account_id, h.day",
                (start, day_list[-1]),
            ).fetchall()
            names = {
                r["id"]: r["username"]
                for r in self.conn.execute("SELECT id, username FROM accounts").fetchall()
            }
        by_account = {}
        for r in rows:
            by_account.setdefault(int(r["account_id"]), {})[r["day"]] = r["step"]
        series = []
        for account_id in sorted(by_account):
            values = [by_account[account_id].get(day) for day in day_list]
            series.append(
                {
                    "account_id": account_id,
                    "username": names.get(account_id, f"账号{account_id}"),
                    "values": values,
                }
            )
        return {"days": day_list, "series": series}

    def intraday_series(self) -> dict:
        today = datetime.now(TZ).strftime("%Y-%m-%d")
        with self.lock:
            rows = self.conn.execute(
                "SELECT account_id, created_at, step FROM step_history WHERE day=? ORDER BY account_id, created_at",
                (today,),
            ).fetchall()
            names = {
                r["id"]: r["username"]
                for r in self.conn.execute("SELECT id, username FROM accounts").fetchall()
            }
        bucket = {}
        for r in rows:
            moment = str(r["created_at"] or "")[11:16]
            if not moment:
                continue
            bucket.setdefault(int(r["account_id"]), []).append({"time": moment, "step": int(r["step"])})
        return {
            "day": today,
            "series": [
                {
                    "account_id": account_id,
                    "username": names.get(account_id, f"账号{account_id}"),
                    "points": bucket[account_id],
                }
                for account_id in sorted(bucket)
            ],
        }

    # ---------- token ----------
    def get_tokens(self, account_id: int) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT data FROM tokens WHERE account_id=?", (account_id,)).fetchone()
        if not row:
            return {}
        try:
            return json.loads(self.decrypt(row["data"]))
        except Exception:
            return {}

    def save_tokens(self, account_id: int, tokens: dict):
        with self.lock:
            self.conn.execute(
                "INSERT INTO tokens(account_id, data, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(account_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (account_id, self.encrypt(json.dumps(tokens, ensure_ascii=False)),
                 time.strftime("%Y-%m-%d %H:%M:%S")),
            )
            self.conn.commit()

    def clear_tokens(self, account_id: int = None):
        with self.lock:
            if account_id is None:
                self.conn.execute("DELETE FROM tokens")
            else:
                self.conn.execute("DELETE FROM tokens WHERE account_id=?", (account_id,))
            self.conn.commit()

    # ---------- 运行记录 ----------
    def create_run(self, trigger: str) -> int:
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO runs(trigger, status, started_at) VALUES(?,?,?)",
                (trigger, "running", time.strftime("%Y-%m-%d %H:%M:%S")),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, status: str, summary: str, log_text: str):
        with self.lock:
            self.conn.execute(
                "UPDATE runs SET status=?, summary=?, finished_at=?, log=? WHERE id=?",
                (status, summary, time.strftime("%Y-%m-%d %H:%M:%S"), log_text[-200000:], run_id),
            )
            self.conn.commit()

    def list_runs(self, limit: int = 30) -> list:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, trigger, status, started_at, finished_at, summary FROM runs "
                "ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_run(self, run_id: int):
        with self.lock:
            row = self.conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def clear_runs(self):
        with self.lock:
            self.conn.execute("DELETE FROM runs")
            self.conn.commit()
