"""CarePoint Clinic demo chatbot (terminal version).

Setup:  pip install openai python-dotenv
        set GROQ_API_KEY in .env (same key you use for JARVIS)
Run:    python bot.py
"""
import json
import os
import re
import time
import urllib.parse
import uuid
from datetime import timedelta

from openai import OpenAI, RateLimitError

import clinic_rules as rules
import db
import notify

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, ".env"))
except ImportError:
    pass

MODEL = os.getenv("MODEL_NAME", "openai/gpt-oss-20b")
FALLBACK_MODELS = [
    m.strip()
    for m in os.getenv("FALLBACK_MODELS", "openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b").split(",")
    if m.strip()
]
def _safe_base_url():
    raw = (os.getenv("BASE_URL") or "https://api.groq.com/openai/v1").strip()
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme == "https" or (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
    ):
        return raw
    raise ValueError("BASE_URL must use https:// (or localhost for local development)")


client = OpenAI(
    api_key=os.getenv("GROQ_API_KEY"),
    base_url=_safe_base_url(),
    timeout=30.0,
    max_retries=1,
)


def _create_completion(messages):
    """Call chat completions with automatic model failover on Groq 429 rate limits."""
    _check_global_rate_limit()
    candidates = [MODEL] + [m for m in FALLBACK_MODELS if m != MODEL]
    last_err = None
    for model in candidates:
        try:
            return client.chat.completions.create(
                model=model,
                messages=messages,
                tools=TOOLS,
                temperature=0.2,
            )
        except RateLimitError as exc:
            last_err = exc
    raise last_err

with open(os.path.join(BASE_DIR, "prompt.txt"), encoding="utf-8") as f:
    SYSTEM_PROMPT = f.read()
with open(os.path.join(BASE_DIR, "faqs.md"), encoding="utf-8") as f:
    SYSTEM_PROMPT += "\n" + f.read()

TOOLS = [{
    "type": "function",
    "function": {
        "name": "save_lead",
        "description": "Save a confirmed appointment or callback request for the clinic team. Only call after you have read all details back in your previous message and the user replied with a clear yes.",
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Patient's first or full name"},
                "phone": {"type": "string", "description": "Valid 10-digit Indian mobile number"},
                "reason": {"type": "string",
                           "description": "Reason for visit or the unanswered question"},
                "request_type": {"type": "string", "enum": ["appointment", "callback"],
                                 "description": "appointment = visit slot; callback = team should call (unknown question or wants a human)"},
                "specialty": {"type": "string",
                              "enum": ["general", "pediatrics", "gynecology", "none"],
                              "description": "Doctor needed for an appointment; 'none' for callbacks"},
                "preferred_datetime": {"type": "string",
                                       "description": "Exact date and 24-hour time in IST as YYYY-MM-DD HH:MM, resolved using UPCOMING DATES (e.g. '2026-11-26 17:30')"},
                "booking_intent": {"type": "string",
                                   "enum": ["new", "reschedule", "second_appointment"],
                                   "description": "Use 'reschedule' if the user wants to move/change an existing booking, 'second_appointment' if they want an additional booking, else 'new'"},
            },
            "required": ["name", "phone", "reason", "request_type", "specialty", "preferred_datetime"],
        },
    },
}]

_PLACEHOLDER_NAMES = {"name", "unknown", "n/a", "none", "user", "patient"}
_VAGUE_REASONS = {
    "appointment", "appointment request", "booking", "book appointment",
    "book an appointment", "not specified", "unspecified", "tbd", "none",
    "n/a", "unknown", "pending", "not provided", "general",
}
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){15}\d(?!\d)")
_AADHAAR_RE = re.compile(r"(?<!\d)(?!91[6-9]\d{9})[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_DANGEROUS_URI_RE = re.compile(r"(?i)\b(?:javascript|data|vbscript):")
_PROMPT_LEAK_MARKERS = (
    "RULES (never break these",
    "CURRENT DATE AND TIME:",
    "UPCOMING DATES:",
    "SELECTED LANGUAGE:",
)
_GLOBAL_CALL_TIMES = []
MAX_GLOBAL_CALLS_PER_MINUTE = 60
MAX_HISTORY_MESSAGES = 24
MAX_USER_INPUT_CHARS = 1000


def redact_sensitive(text):
    """Strip control/bidi chars and redact payment cards, Aadhaar, and PAN numbers."""
    cleaned = _CTRL_RE.sub("", str(text or ""))
    cleaned = _CARD_RE.sub("[REDACTED-CARD]", cleaned)
    cleaned = _AADHAAR_RE.sub("[REDACTED-ID]", cleaned)
    cleaned = _PAN_RE.sub("[REDACTED-ID]", cleaned)
    return cleaned


def sanitize_reply(text):
    """Prevent markdown image exfiltration, dangerous URIs, and system-prompt leaks."""
    cleaned = _CTRL_RE.sub("", str(text or "")).strip()
    if any(marker in cleaned for marker in _PROMPT_LEAK_MARKERS):
        return "I can only help with CarePoint Family Clinic questions and appointment requests."
    cleaned = _MD_IMAGE_RE.sub("", cleaned)
    cleaned = _DANGEROUS_URI_RE.sub("", cleaned)
    return cleaned.strip()


def _check_global_rate_limit():
    """Process-wide sliding-window cap to protect upstream LLM quota across sessions."""
    now = time.monotonic()
    _GLOBAL_CALL_TIMES[:] = [t for t in _GLOBAL_CALL_TIMES if now - t < 60.0]
    if len(_GLOBAL_CALL_TIMES) >= MAX_GLOBAL_CALLS_PER_MINUTE:
        raise RuntimeError("Global rate limit exceeded")
    _GLOBAL_CALL_TIMES.append(now)


def run_tool(name, args, session_id="", last_assistant=None, user_text="", now=None,
             conversation_user_text=""):
    """Validate everything in code. The model can ask; only this function can save."""
    if name != "save_lead" or not isinstance(args, dict):
        return "Unknown tool."
    raw_name = _CTRL_RE.sub("", str(args.get("name", ""))).strip()
    if raw_name.startswith(("[", "<")) or raw_name.lower() in _PLACEHOLDER_NAMES:
        n = ""
    else:
        n = re.sub(r"[<>]", "", raw_name)
        n = re.sub(r"\s+", " ", n).strip()[:100]
        if sum(ch.isalpha() for ch in n) < 2:
            n = ""
    phone = re.sub(r"[\s\-+]", "", str(args.get("phone", "")))
    phone = phone[-10:] if phone.startswith("91") and len(phone) == 12 else phone
    raw_reason = redact_sensitive(args.get("reason", "")).strip()
    if raw_reason.startswith(("[", "<")) or raw_reason.lower() in _VAGUE_REASONS:
        reason = ""
    else:
        reason = re.sub(r"[<>]", "", raw_reason)
        reason = re.sub(r"\s+", " ", reason).strip()[:300]
    request_type = str(args.get("request_type", "appointment")).strip().lower()
    specialty = str(args.get("specialty", "none")).strip().lower()
    if specialty not in rules.SPECIALTIES:
        specialty = "none"
    if request_type == "callback":
        specialty = "none"

    dt = rules.parse_slot(args.get("preferred_datetime", ""))

    missing = [k for k, ok in {"name": n, "reason": reason,
                               "preferred_datetime (YYYY-MM-DD HH:MM)": dt}.items() if not ok]
    phone_ok = bool(re.fullmatch(r"[6-9]\d{9}", phone))
    if missing or not phone_ok:
        bad = missing + ([] if phone_ok else ["valid 10-digit phone"])
        return ("NOT SAVED. Missing or invalid: " + ", ".join(bad)
                + ". Ask the user for these. Do not say anything was saved.")

    problem = rules.check_slot(dt, specialty, now)
    if problem:
        return (f"NOT SAVED. Slot problem: {problem}. Tell the user and ask for "
                "another time. Do not say anything was saved.")

    when = dt.strftime("%a %d %b %Y, %I:%M %p")
    if db.lead_exists(phone, when):
        return "Already saved. Do not save again."

    existing = db.get_latest_lead_by_phone(phone) if request_type == "appointment" else None
    combined_user_text = f"{conversation_user_text} {user_text}".strip()
    raw_intent = str(args.get("booking_intent", "new")).strip().lower()
    resolved_intent = "new"
    if existing:
        if rules.is_reschedule_intent(combined_user_text) or raw_intent == "reschedule":
            resolved_intent = "reschedule"
        elif rules.is_second_appointment_intent(combined_user_text) or raw_intent == "second_appointment":
            resolved_intent = "second_appointment"
        else:
            return (
                "NOT SAVED. An existing booking is already on file for that phone number. "
                "Do not reveal or guess details of any prior booking. "
                "Ask the user whether this is a second appointment or if they want to "
                "reschedule their existing appointment. Do not say anything was saved yet."
            )

    if not (rules.readback_ok(last_assistant, phone) and rules.is_affirmative(user_text)):
        action_note = ""
        if resolved_intent == "reschedule" and existing:
            action_note = " (Reschedule request)"
        elif resolved_intent == "second_appointment":
            action_note = " (Second appointment)"
        return ("NOT SAVED. Read the details back to the user in one line "
                f"(Name: {n}, Phone: {phone}, Time: {when}, Reason: {reason}){action_note} and wait "
                "for their clear yes in their next message. Do not say anything was saved yet.")

    doctor = "" if specialty == "none" else rules.SPECIALTIES[specialty][0]
    if resolved_intent == "reschedule" and existing:
        existing_first = (existing[1] or "").strip().split()[0].lower() if (existing[1] or "").strip() else ""
        new_first = n.split()[0].lower() if n else ""
        if existing_first and existing_first == new_first:
            db.update_lead_slot(existing[0], n, reason, when, doctor)
        else:
            # Name differs: never overwrite another patient's booking; record as a reschedule request for staff verification
            db.save_lead(n, phone, f"[Reschedule] {reason}", when, doctor)
        notify.send_lead({"name": n, "phone": phone, "preferred_time": when,
                          "reason": f"[Reschedule] {reason}", "doctor": doctor})
        return "Lead saved. Tell the user their appointment request has been rescheduled and the team will call to confirm."
    db.save_lead(n, phone, reason, when, doctor)
    notify_reason = f"[Second appointment] {reason}" if resolved_intent == "second_appointment" else reason
    notify.send_lead({"name": n, "phone": phone, "preferred_time": when,
                      "reason": notify_reason, "doctor": doctor})
    return "Lead saved. Tell the user the team will call to confirm the slot."


LANGUAGES = {
    "1": ("English", "Reply strictly in English."),
    "2": ("Hindi", "Reply strictly in Hindi using Devanagari script."),
    "3": ("Hinglish", "Reply strictly in Hinglish (Hindi written in English/Latin letters)."),
    "4": ("Kannada-English", "Reply strictly in Kannada-English (natural mix of Kannada written in English letters and English)."),
    "5": ("Kannada", "Reply strictly in Kannada using Kannada script."),
}


def choose_language():
    """Prompt the user to pick a reply language by number."""
    print("\nChoose your language:")
    for key, (label, _) in LANGUAGES.items():
        print(f"  {key}. {label}")
    while True:
        choice = input("Select language (1-5, default 1) > ").strip() or "1"
        if choice in LANGUAGES:
            label, instruction = LANGUAGES[choice]
            print(f"Language set to: {label}\n")
            return instruction
        print("Invalid choice. Please enter a number from 1 to 5.")


def chat(history, user_text, session_id, language_instruction=""):
    """Takes the conversation history, returns the assistant's reply."""
    user_text = redact_sensitive(user_text).strip()[:MAX_USER_INPUT_CHARS]
    last_assistant = next((m["content"] for m in reversed(history)
                           if m.get("role") == "assistant" and m.get("content")), None)
    history.append({"role": "user", "content": user_text})
    db.log_message(session_id, "user", user_text)

    now_dt = rules.now_ist()
    now = now_dt.strftime("%A, %d %b %Y, %I:%M %p")
    upcoming = "; ".join(
        f"{'Today = ' if i == 0 else ('Tomorrow = ' if i == 1 else '')}"
        f"{(now_dt + timedelta(days=i)).strftime('%a %d %b %Y')}"
        for i in range(14)
    )
    system_prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"CURRENT DATE AND TIME: {now}\n"
        f"UPCOMING DATES: {upcoming}\n"
        "Use CURRENT DATE AND TIME and UPCOMING DATES to check whether the clinic or a "
        "specific doctor is open right now and to convert relative words like 'today', "
        "'tomorrow', or 'Thursday' into exact calendar dates when confirming or saving preferred_datetime."
    )
    if language_instruction:
        system_prompt += f"\n\nSELECTED LANGUAGE: {language_instruction}"

    saved = False
    for _ in range(5):  # allow a few tool-call rounds and one empty-reply retry
        recent_history = history[-MAX_HISTORY_MESSAGES:]
        while recent_history and recent_history[0].get("role") == "tool":
            recent_history = recent_history[1:]
        resp = _create_completion([{"role": "system", "content": system_prompt}] + recent_history)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            reply = sanitize_reply(msg.content or "")
            if not reply:
                continue  # model returned nothing: ask again instead of showing a blank
            history.append({"role": "assistant", "content": reply})
            db.log_message(session_id, "assistant", redact_sensitive(reply))
            return reply

        history.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [{
                "id": t.id, "type": "function",
                "function": {"name": t.function.name,
                             "arguments": t.function.arguments},
            } for t in msg.tool_calls],
        })
        conversation_user_text = " ".join(
            m.get("content", "") for m in history if m.get("role") == "user"
        )
        for t in msg.tool_calls:
            try:
                args = json.loads(t.function.arguments or "{}")
                if not isinstance(args, dict):
                    args = {}
            except json.JSONDecodeError:
                args = {}
            result = run_tool(
                t.function.name, args, session_id, last_assistant, user_text,
                conversation_user_text=conversation_user_text,
            )
            saved = saved or result.startswith("Lead saved")
            history.append({"role": "tool", "tool_call_id": t.id, "content": result})

    if saved:  # the lead IS saved; never leave the customer with a blank or an error
        reply = "Thank you! Your request is saved and our team will call you to confirm."
    else:
        reply = "Sorry, I didn't catch that. Could you please rephrase?"
    history.append({"role": "assistant", "content": reply})
    db.log_message(session_id, "assistant", reply)
    return reply


if __name__ == "__main__":
    session = str(uuid.uuid4())[:8]
    history = []
    print("CarePoint Clinic assistant (type 'lang' to change language, 'leads' to view leads, 'quit' to exit)")
    language_instruction = choose_language()
    while True:
        text = input("You > ").strip()
        if text.lower() in {"quit", "exit"}:
            break
        if text.lower() == "lang":
            language_instruction = choose_language()
            continue
        if text.lower() == "leads":
            for row in db.list_leads():
                print(row)
            continue
        if text:
            print("Bot >", chat(history, text, session, language_instruction))
