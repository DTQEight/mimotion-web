# -*- coding: utf-8 -*-
"""mimotion-web：NAS 自托管刷步服务（Web 管理端）。"""
import hmac
import json
import os
from contextlib import asynccontextmanager
from hashlib import sha256
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .runner import Runner
from .schedule import ScheduleManager
from .store import Store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(os.path.dirname(BASE_DIR), "data")
COOKIE_NAME = "mm_session"

store = Store(DATA_DIR)
runner = Runner(store)
schedule = ScheduleManager(store, runner)


def _session_token() -> str:
    return hmac.new(store.key, store.get_web_password_hash().encode("utf-8"), sha256).hexdigest()


def _set_session(response: Response, secure: bool = False):
    response.set_cookie(
        COOKIE_NAME, _session_token(), max_age=30 * 86400, httponly=True, samesite="lax", secure=secure
    )


def _is_authed(request: Request) -> bool:
    token = request.cookies.get(COOKIE_NAME)
    return bool(token) and hmac.compare_digest(token, _session_token())


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return proto == "https" or request.url.scheme == "https"


def require_auth(request: Request):
    if not _is_authed(request):
        raise HTTPException(status_code=401, detail="未登录或登录已失效")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlparse

            if urlparse(origin).netloc != request.headers.get("host"):
                raise HTTPException(status_code=403, detail="跨站请求被拒绝")


@asynccontextmanager
async def lifespan(app: FastAPI):
    schedule.start()
    yield
    schedule.shutdown()


app = FastAPI(title="mimotion-web", lifespan=lifespan)


@app.middleware("http")
async def force_https(request: Request, call_next):
    """通过 Cloudflare 隧道用 http 访问时强制跳转 https。"""
    visitor = request.headers.get("cf-visitor")
    if visitor:
        try:
            scheme = json.loads(visitor).get("scheme", "")
        except Exception:
            scheme = ""
        if scheme == "http":
            return RedirectResponse(str(request.url.replace(scheme="https")), status_code=308)
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


api = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")


class LoginIn(BaseModel):
    password: str


class AccountIn(BaseModel):
    username: str
    password: str = ""
    remark: str = ""
    enabled: bool = True
    custom_hours: str = ""
    custom_min_step: int = 0
    custom_max_step: int = 0


class AccountUpdate(BaseModel):
    username: Optional[str] = None
    password: Optional[str] = None
    remark: Optional[str] = None
    enabled: Optional[bool] = None
    custom_hours: Optional[str] = None
    custom_min_step: Optional[int] = None
    custom_max_step: Optional[int] = None


# ---------- 无需登录 ----------
@app.get("/")
def index():
    return FileResponse(os.path.join(BASE_DIR, "static", "index.html"))


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/session")
def session(request: Request):
    return {"authed": _is_authed(request)}


@app.post("/api/login")
def login(payload: LoginIn, request: Request, response: Response):
    if not payload.password or not hmac.compare_digest(
        store.hash_password(payload.password), store.get_web_password_hash()
    ):
        raise HTTPException(status_code=401, detail="密码错误")
    _set_session(response, _is_https(request))
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


# ---------- 需要登录 ----------
@api.get("/state")
def get_state():
    return {
        "settings": store.get_settings(),
        "accounts": store.list_accounts(),
        "status": runner.status(tail=50),
        "next_run": schedule.next_run_str(),
        "runs": store.list_runs(10),
    }


@api.get("/status")
def get_status(tail: int = 300):
    return {"status": runner.status(tail=max(0, min(tail, 2000))), "next_run": schedule.next_run_str()}


@api.put("/settings")
def save_settings(payload: dict, request: Request, response: Response):
    payload = dict(payload or {})
    new_password = str(payload.pop("web_password", "") or "").strip()
    settings = store.save_settings(payload)
    schedule.sync()
    if new_password:
        store.set_web_password(new_password)
        _set_session(response, _is_https(request))
    return {
        "settings": settings,
        "next_run": schedule.next_run_str(),
        "password_changed": bool(new_password),
    }


@api.get("/accounts")
def list_accounts():
    return {"accounts": store.list_accounts()}


@api.post("/accounts")
def create_account(payload: AccountIn):
    if not payload.username.strip():
        raise HTTPException(status_code=400, detail="账号不能为空")
    if not payload.password:
        raise HTTPException(status_code=400, detail="密码不能为空")
    account_id = store.add_account(
        payload.username,
        payload.password,
        payload.remark,
        payload.enabled,
        custom_hours=payload.custom_hours,
        custom_min_step=payload.custom_min_step,
        custom_max_step=payload.custom_max_step,
    )
    schedule.sync()
    return {"id": account_id}


@api.put("/accounts/{account_id}")
def update_account(account_id: int, payload: AccountUpdate):
    if not store.get_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    if payload.username is not None and not payload.username.strip():
        raise HTTPException(status_code=400, detail="账号不能为空")
    store.update_account(
        account_id,
        username=payload.username,
        password=payload.password,
        remark=payload.remark,
        enabled=payload.enabled,
        custom_hours=payload.custom_hours,
        custom_min_step=payload.custom_min_step,
        custom_max_step=payload.custom_max_step,
    )
    schedule.sync()
    return {"ok": True}


@api.delete("/accounts/{account_id}")
def delete_account(account_id: int):
    if not store.get_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    store.delete_account(account_id)
    schedule.sync()
    return {"ok": True}


@api.post("/accounts/{account_id}/test")
def test_account(account_id: int):
    ok, message = runner.test_account(account_id)
    return {"ok": ok, "message": message}


@api.post("/accounts/{account_id}/tokens/clear")
def clear_account_tokens(account_id: int):
    store.clear_tokens(account_id)
    return {"ok": True}


@api.post("/tokens/clear")
def clear_all_tokens():
    store.clear_tokens()
    return {"ok": True}


@api.post("/run")
def run_now():
    ok, message = runner.start("manual")
    if not ok:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message}


@api.get("/runs")
def list_runs(limit: int = 30):
    return {"runs": store.list_runs(max(1, min(limit, 200)))}


@api.get("/stats")
def get_stats(days: int = 14):
    return store.history_series(max(1, min(days, 90)))


@api.get("/stats/today")
def get_stats_today():
    return store.intraday_series()


@api.get("/runs/{run_id}")
def get_run(run_id: int):
    run = store.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="记录不存在")
    return run


@api.delete("/runs")
def clear_runs():
    store.clear_runs()
    return {"ok": True}


@api.post("/push/test")
def push_test():
    from .push import test_push

    lines = []
    test_push(store.get_settings(), log=lambda m: lines.append(m))
    return {"ok": True, "message": "\n".join(lines) or "推送已发送"}


app.include_router(api)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
