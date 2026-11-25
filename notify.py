"""Send each new lead to the clinic owner on Telegram (no extra packages).

Setup (5 minutes): message @BotFather -> /newbot -> copy token.
Send your new bot any message, then open
https://api.telegram.org/bot<TOKEN>/getUpdates and copy "chat":{"id":...}.
Put both in .env. If they're missing, notifications are silently skipped.
"""
import os
import urllib.parse
import urllib.request


def send_lead(lead):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return False
    text = (
        "New lead\n"
        f"Name: {lead['name']}\n"
        f"Phone: {lead['phone']}\n"
        f"Time: {lead['preferred_time']}\n"
        f"Doctor: {lead.get('doctor') or '-'}\n"
        f"Reason: {lead['reason']}"
    )
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode()
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage", data=data)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False  # never let a notification failure break the booking
