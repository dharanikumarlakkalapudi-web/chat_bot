"""Send each new lead to the clinic owner on Telegram (no extra packages).

Setup (5 minutes): message @BotFather -> /newbot -> copy token.
Send your new bot any message, then open
https://api.telegram.org/bot<TOKEN>/getUpdates and copy "chat":{"id":...}.
Put both in .env. If they're missing, notifications are silently skipped.
"""
import os
import re

import httpx

_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]{20,}$")
_CHAT_ID_RE = re.compile(r"^-?\d+$")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean(value, max_len=300):
    return _CTRL_RE.sub("", str(value or "")).strip()[:max_len]


def send_lead(lead):
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("[notify.py] skipped: missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID", flush=True)
        return False
    if not _TOKEN_RE.fullmatch(token) or not _CHAT_ID_RE.fullmatch(chat_id):
        print("[notify.py] skipped: invalid TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID format", flush=True)
        return False
    text = (
        "New lead\n"
        f"Name: {_clean(lead.get('name'), 100)}\n"
        f"Phone: {_clean(lead.get('phone'), 20)}\n"
        f"Time: {_clean(lead.get('preferred_time'), 60)}\n"
        f"Doctor: {_clean(lead.get('doctor') or '-', 80)}\n"
        f"Reason: {_clean(lead.get('reason'), 300)}"
    )[:4000]
    try:
        resp = httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text},
            timeout=5.0,
            verify=True,
            follow_redirects=False,
        )
        if resp.status_code != 200:
            print(f"[notify.py] Telegram API error: HTTP {resp.status_code}", flush=True)
            return False
        return True
    except Exception as exc:
        print(f"[notify.py] Telegram send failed: {type(exc).__name__}", flush=True)
        return False  # never let a notification failure break the booking
