# -*- coding: utf-8 -*-
"""执行引擎：登录态复用、刷步、失败重试、实时日志。"""
import random
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytz

from . import push, zepp

TZ = pytz.timezone("Asia/Shanghai")
RETRY_DELAYS = [5, 15, 30]


def now_bj() -> datetime:
    return datetime.now(TZ)


def fmt_now(dt: datetime = None) -> str:
    return (dt or now_bj()).strftime("%Y-%m-%d %H:%M:%S")


def normalize_user(user: str):
    """邮箱原样使用；手机号自动补 +86。返回 (账号, 是否手机号)。"""
    u = (user or "").strip()
    if u.startswith("+86") or "@" in u:
        return u, u.startswith("+86")
    return "+86" + u, True


def desensitize(user: str) -> str:
    if len(user) <= 8:
        n = max(len(user) // 3, 1)
        return f"{user[:n]}***{user[-n:]}"
    return f"{user[:3]}****{user[-4:]}"


def step_range(settings: dict, min_step=None, max_step=None):
    """按当前时间线性放大步数范围（22 点达到最大值）。

    min_step / max_step 为空或 0 时使用全局设置；两者保证 max >= min。
    时间系数最小按 1 分钟计算，避免 00:00 时系数为 0 而回退成完整区间。
    """
    base_lo = int(min_step or 0) or int(settings.get("min_step") or 0)
    base_hi = int(max_step or 0) or int(settings.get("max_step") or 0)
    if base_hi < base_lo:
        base_hi = base_lo
    if not settings.get("scale_by_time", True):
        return base_lo, base_hi
    now = now_bj()
    rate = min(max(now.hour * 60 + now.minute, 1) / (22 * 60), 1.0)
    lo = int(rate * base_lo)
    hi = int(rate * base_hi)
    if hi <= 0:
        return 0, 0
    return max(lo, 1), max(hi, lo)


def account_hours(account: dict, settings: dict) -> set:
    """账号自定义小时优先，未配置时用全局小时。"""
    raw = str(account.get("custom_hours") or "").strip()
    if raw:
        parsed = set()
        for item in raw.replace("，", ",").split(","):
            item = item.strip()
            if item.isdigit() and 0 <= int(item) <= 23:
                parsed.add(int(item))
        if parsed:
            return parsed
    return set(settings.get("hours") or [])


def pick_step(account: dict, lo: int, hi: int, settings: dict):
    """选取目标步数；开启同日递增时保证大于当天最后一次成功的步数。"""
    last_at = str(account.get("last_run_at") or "")
    last_step = account.get("last_step")
    if settings.get("increment_only", True) and last_step and last_at.startswith(now_bj().strftime("%Y-%m-%d")):
        base = int(last_step) + 1
        if base > lo:
            lo = base
            hi = max(hi, lo)
            return random.randint(lo, hi), f"同日已记录 {last_step} 步，本次从 {lo} 起递增"
    return random.randint(lo, hi), ""


class Runner:
    def __init__(self, store):
        self.store = store
        self._lock = threading.Lock()
        self._thread = None
        self._lines = []
        self._state = {
            "running": False,
            "run_id": None,
            "trigger": "",
            "started_at": "",
            "finished_at": "",
            "summary": "",
            "total": 0,
            "done": 0,
            "success": 0,
        }

    # ---------- 对外状态 ----------
    def status(self, tail: int = 300) -> dict:
        with self._lock:
            state = dict(self._state)
            state["log"] = self._lines[-tail:]
        return state

    def start(self, trigger: str = "manual"):
        with self._lock:
            if self._state["running"]:
                return False, "已有任务正在执行，请稍后"
            run_id = self.store.create_run(trigger)
            self._lines = []
            self._state.update(
                running=True, run_id=run_id, trigger=trigger, started_at=fmt_now(),
                finished_at="", summary="", total=0, done=0, success=0,
            )
            self._thread = threading.Thread(target=self._execute, args=(run_id, trigger), daemon=True)
            self._thread.start()
        return True, "任务已开始"

    # ---------- 账号测试 ----------
    def test_account(self, account_id: int):
        with self._lock:
            if self._state["running"]:
                return False, "任务执行中，请稍后再试"
        account = self.store.get_account(account_id, with_password=True)
        if not account:
            return False, "账号不存在"
        tokens = self.store.get_tokens(account_id)
        logs = []

        def log(msg):
            logs.append(msg)

        try:
            self._ensure_app_token(account, tokens, log)
            self.store.save_tokens(account_id, tokens)
            return True, "登录与 Token 校验成功\n" + "\n".join(logs)
        except Exception as e:
            return False, f"{e}\n" + "\n".join(logs)

    # ---------- 内部 ----------
    def _logger(self):
        full = []

        def log(msg: str):
            line = f"[{fmt_now()}] {msg}"
            with self._lock:
                self._lines.append(line)
                if len(self._lines) > 2000:
                    self._lines = self._lines[-2000:]
            full.append(line)

        return log, full

    def _execute(self, run_id: int, trigger: str):
        log, full = self._logger()
        settings = self.store.get_settings()
        accounts = [a for a in self.store.list_accounts() if a.get("enabled")]
        results = []
        summary = ""
        try:
            log(f"===== 开始执行（{trigger}）=====")
            if trigger == "schedule":
                hour = now_bj().hour
                accounts = [a for a in accounts if hour in account_hours(a, settings)]
                log(f"当前小时：{hour:02d}:00，参与账号数量：{len(accounts)}")
            log(f"账号数量：{len(accounts)}，重试次数：{settings['retry']}")
            if not accounts:
                if trigger == "schedule":
                    summary = "当前小时没有需要执行的账号，跳过执行"
                else:
                    summary = "没有启用中的账号，跳过执行"
                log(summary)
            else:
                with self._lock:
                    self._state["total"] = len(accounts)
                if settings.get("concurrent"):
                    log("已启用并发执行")
                    with ThreadPoolExecutor(max_workers=min(4, len(accounts))) as pool:
                        futures = [
                            pool.submit(self._run_one, idx, len(accounts), acc, settings, log)
                            for idx, acc in enumerate(accounts, start=1)
                        ]
                        results = [f.result() for f in futures]
                else:
                    for idx, acc in enumerate(accounts, start=1):
                        results.append(self._run_one(idx, len(accounts), acc, settings, log))
                        if idx < len(accounts) and settings.get("sleep_gap"):
                            time.sleep(float(settings["sleep_gap"]))
                ok_count = sum(1 for r in results if r["success"])
                summary = f"执行账号总数{len(results)}，成功：{ok_count}，失败：{len(results) - ok_count}"
                log(summary)

                title = f"{fmt_now()} 刷步数通知"
                push.push_all(settings, results, summary, title, log)
        except Exception:
            summary = "执行过程发生异常"
            log(f"执行异常：{traceback.format_exc()}")
        finally:
            if summary.startswith("没有") or summary.startswith("当前小时"):
                status = "skipped"
            elif "失败：0" in summary:
                status = "success"
            else:
                status = "failed"
            self.store.finish_run(run_id, status, summary, "\n".join(full))
            with self._lock:
                self._state.update(
                    running=False, finished_at=fmt_now(), summary=summary,
                    done=self._state["total"], success=sum(1 for r in results if r["success"]),
                )

    def _run_one(self, idx: int, total: int, acc: dict, settings: dict, log) -> dict:
        user = acc["username"]
        prefix = f"[{idx}/{total}] 账号 {desensitize(user)}"
        lo, hi = step_range(settings, acc.get("custom_min_step"), acc.get("custom_max_step"))
        log(f"{prefix} 开始，本次步数范围：{lo}~{hi}")
        try:
            ok, step, message = self._process_account(acc, lo, hi, lambda m: log(f"{prefix} {m}"))
        except Exception as e:
            ok, step, message = False, None, f"{type(e).__name__}: {e}"
            log(f"{prefix} 执行异常：{message}")
        self.store.update_account_result(acc["id"], ok, step, message)
        if ok and step:
            self.store.add_history(acc["id"], step)
        with self._lock:
            self._state["done"] += 1
            if ok:
                self._state["success"] += 1
        log(f"{prefix} {'成功' if ok else '失败'}：{message}")
        return {"user": user, "success": ok, "step": step, "msg": message}

    def _process_account(self, acc: dict, lo: int, hi: int, log):
        settings = self.store.get_settings()
        retry = int(settings.get("retry", 3))
        stored = self.store.get_account(acc["id"], with_password=True)
        step, note = pick_step(stored, lo, hi, settings)
        if note:
            log(note)
        last_msg = ""
        for attempt in range(1, retry + 1):
            tokens = self.store.get_tokens(acc["id"])
            try:
                log(f"第 {attempt}/{retry} 次尝试，目标步数 {step}")
                app_token, user_id, tokens = self._ensure_app_token(stored, tokens, log)
                ok, msg = zepp.post_fake_brand_data(str(step), app_token, user_id)
                self.store.save_tokens(acc["id"], tokens)
                if ok:
                    log(f"修改步数（{step}）成功")
                    return True, step, f"修改步数（{step}）{msg}"
                last_msg = str(msg)
                log(f"修改步数失败：{msg}")
            except Exception as e:
                last_msg = f"{type(e).__name__}: {e}"
                log(f"执行异常：{last_msg}")
                log(traceback.format_exc(limit=3))
            if attempt < retry:
                delay = RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)]
                log(f"{delay} 秒后重试")
                time.sleep(delay)
        return False, step, last_msg or "未知失败"

    def _ensure_app_token(self, account: dict, tokens: dict, log):
        user, is_phone = normalize_user(account["username"])
        device_id = tokens.get("device_id") or str(uuid.uuid4())
        tokens["device_id"] = device_id

        if tokens.get("app_token"):
            ok, msg = zepp.check_app_token(tokens["app_token"])
            if ok:
                log("使用缓存 app_token")
                return tokens["app_token"], tokens.get("user_id"), tokens
            log(f"app_token 已失效（{msg}），尝试刷新")

        if tokens.get("login_token"):
            app_token, msg = zepp.grant_app_token(tokens["login_token"])
            if app_token:
                tokens.update(app_token=app_token, app_token_time=zepp.get_time())
                log("使用 login_token 换取 app_token 成功")
                return app_token, tokens.get("user_id"), tokens
            log(f"login_token 失效（{msg}），尝试重新登录")

        if tokens.get("access_token"):
            login_token, app_token, user_id, msg = zepp.grant_login_tokens(
                tokens["access_token"], device_id, is_phone
            )
            if login_token:
                tokens.update(login_token=login_token, login_token_time=zepp.get_time())
                if user_id:
                    tokens["user_id"] = user_id
                if not app_token:
                    app_token, msg = zepp.grant_app_token(login_token)
                if app_token:
                    tokens.update(app_token=app_token, app_token_time=zepp.get_time())
                    log("使用 access_token 重新登录成功")
                    return app_token, tokens.get("user_id"), tokens
            else:
                log(f"access_token 失效（{msg}），改用账号密码登录")

        access_token, msg = zepp.login_access_token(user, account.get("password", ""))
        if not access_token:
            raise RuntimeError(f"账号密码登录失败：{msg}")
        login_token, app_token, user_id, msg = zepp.grant_login_tokens(access_token, device_id, is_phone)
        if not login_token:
            raise RuntimeError(f"客户端登录失败：{msg}")
        if not app_token:
            app_token, msg = zepp.grant_app_token(login_token)
        if not app_token:
            raise RuntimeError(f"获取 app_token 失败：{msg}")
        tokens.update(
            access_token=access_token,
            login_token=login_token,
            app_token=app_token,
            user_id=user_id,
            app_token_time=zepp.get_time(),
            login_token_time=zepp.get_time(),
        )
        log("使用账号密码登录成功")
        return app_token, user_id, tokens
