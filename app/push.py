# -*- coding: utf-8 -*-
"""执行结果推送：pushplus / 企业微信机器人 / Telegram，全部带超时与长度截断。"""
import json

import requests

PUSH_TIMEOUT = 10
WECOM_LIMIT = 3800
TELEGRAM_LIMIT = 3500
PUSHPLUS_LIMIT = 20000


def _mask(user: str) -> str:
    if len(user) <= 8:
        n = max(len(user) // 3, 1)
        return f"{user[:n]}***{user[-n:]}"
    return f"{user[:3]}****{user[-4:]}"


def _short(text: str, limit: int = 300) -> str:
    """异常/接口返回只保留首行，避免推送超长。"""
    text = (text or "").strip().splitlines()
    first = text[0] if text else ""
    return first[:limit]


def build_summary(results, summary: str, max_accounts: int = 30):
    lines = [summary.strip()]
    if len(results) >= max_accounts:
        lines.append(f"- 账号数量 {len(results)} 超过 {max_accounts}，仅推送概要")
        return lines
    for r in results:
        user = _mask(r["user"])
        if r["success"]:
            lines.append(f"- 账号 {user} 刷步成功，接口返回：{_short(r['msg'])}")
        else:
            lines.append(f"- 账号 {user} 刷步失败，原因：{_short(r['msg'])}")
    return lines


def _chunks(lines, limit):
    buf, size = [], 0
    for line in lines:
        if size + len(line) + 1 > limit and buf:
            yield "\n".join(buf)
            buf, size = [], 0
        buf.append(line)
        size += len(line) + 1
    if buf:
        yield "\n".join(buf)


def push_wecom(key: str, title: str, lines, log=print):
    url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={key}"
    for idx, chunk in enumerate(_chunks(lines, WECOM_LIMIT)):
        content = f"# {title}\n{chunk}" if idx == 0 else chunk
        try:
            resp = requests.post(
                url,
                json={"msgtype": "markdown_v2", "markdown_v2": {"content": content[:WECOM_LIMIT]}},
                timeout=PUSH_TIMEOUT,
            )
            data = resp.json()
            if resp.status_code == 200 and data.get("errcode") == 0:
                log(f"企业微信推送完毕：{data.get('errmsg')}")
            else:
                log(f"企业微信推送失败：{data.get('errmsg', resp.status_code)}")
        except Exception as e:
            log(f"企业微信推送异常：{e}")


def push_pushplus(token: str, title: str, lines, log=print):
    url = "https://www.pushplus.plus/send"
    content = "<div>" + "</div><div>".join(lines) + "</div>"
    payload = {
        "token": token,
        "title": title,
        "content": content[:PUSHPLUS_LIMIT],
        "template": "html",
        "channel": "wechat",
    }
    try:
        resp = requests.post(url, data=payload, timeout=PUSH_TIMEOUT)
        data = resp.json()
        if resp.status_code == 200 and data.get("code") == 200:
            log("pushplus 推送完毕")
        else:
            log(f"pushplus 推送失败：{data}")
    except Exception as e:
        log(f"pushplus 推送异常：{e}")


def push_telegram(bot_token: str, chat_id: str, lines, log=print):
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for chunk in _chunks(lines, TELEGRAM_LIMIT):
        try:
            resp = requests.post(
                url,
                json={"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True},
                timeout=PUSH_TIMEOUT,
            )
            data = resp.json()
            if resp.status_code == 200 and data.get("ok"):
                log("telegram 推送完毕")
            else:
                log(f"telegram 推送失败：{data}")
        except Exception as e:
            log(f"telegram 推送异常：{e}")


def push_all(settings: dict, results, summary: str, title: str, log=print):
    """按配置依次推送，任何渠道失败都不影响其它渠道。"""
    mode = settings.get("push_mode", "always")
    failed = [r for r in results if not r["success"]]
    if mode == "off":
        log("推送已关闭，跳过")
        return
    if mode == "failure" and not failed:
        log("推送模式为仅失败时推送，本次全部成功，跳过")
        return

    limit_hour = str(settings.get("pushplus_hour") or "").strip()
    if limit_hour.isdigit():
        import pytz
        from datetime import datetime

        current_hour = datetime.now(pytz.timezone("Asia/Shanghai")).hour
        if current_hour != int(limit_hour):
            log(f"推送限定在 {limit_hour} 点，当前 {current_hour} 点，跳过推送")
            return

    lines = build_summary(results, summary, int(settings.get("pushplus_max") or 30))
    sent = False
    if settings.get("pushplus_token"):
        push_pushplus(settings["pushplus_token"], title, lines, log)
        sent = True
    if settings.get("wecom_key"):
        push_wecom(settings["wecom_key"], title, lines, log)
        sent = True
    if settings.get("telegram_token") and settings.get("telegram_chat_id"):
        push_telegram(settings["telegram_token"], settings["telegram_chat_id"], lines, log)
        sent = True
    if not sent:
        log("未配置任何推送渠道，跳过推送")


def test_push(settings: dict, log=print):
    title = "mimotion-web 推送测试"
    lines = [f"这是一条测试消息，渠道配置正常。{json.dumps({'mode': settings.get('push_mode')}, ensure_ascii=False)}"]
    push_all({**settings, "push_mode": "always"}, [{"user": "test", "success": True, "msg": "ok"}],
             "测试推送", title, log)
