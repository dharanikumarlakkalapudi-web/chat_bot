"""Business rules enforced in code (not in the prompt).

Per client, you only edit this file + faqs.md + prompt.txt.
"""
import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))  # India has no DST
MAX_DAYS_AHEAD = 60
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def now_ist():
    """Current naive datetime in IST (works even if the server runs in UTC)."""
    return datetime.now(IST).replace(tzinfo=None)


def _spans(*items):
    return [(a * 60 + b, c * 60 + d) for a, b, c, d in items]


CLINIC = {d: _spans((9, 0, 13, 30), (16, 30, 20, 30)) for d in range(6)}
CLINIC[6] = _spans((9, 30, 13, 0))  # Sunday

SPECIALTIES = {
    "general": ("General Physician", CLINIC),
    "pediatrics": ("Pediatrician", {d: _spans((10, 0, 13, 0), (17, 0, 20, 0)) for d in range(6)}),
    "gynecology": ("Gynecologist", {d: _spans((17, 0, 20, 0)) for d in (1, 3, 5)}),
    "none": ("The clinic", CLINIC),
}


def _fmt(mins):
    h, m = divmod(mins, 60)
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def describe_hours(schedule):
    groups = {}
    for day in sorted(schedule):
        text = " and ".join(f"{_fmt(a)} - {_fmt(b)}" for a, b in schedule[day])
        groups.setdefault(text, []).append(DAY_NAMES[day])
    return "; ".join(f"{', '.join(days)}: {text}" for text, days in groups.items())


def parse_slot(value):
    value = str(value).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            pass
    return None


def check_slot(dt, specialty, now=None):
    """Return None if the slot is valid, else a message the model can relay."""
    now = now or now_ist()
    label, schedule = SPECIALTIES.get(specialty, SPECIALTIES["none"])
    if dt <= now:
        return "that date/time has already passed"
    if dt > now + timedelta(days=MAX_DAYS_AHEAD):
        return f"bookings are only taken up to {MAX_DAYS_AHEAD} days ahead"
    minutes = dt.hour * 60 + dt.minute
    if any(a <= minutes < b for a, b in schedule.get(dt.weekday(), [])):
        return None
    return f"{label} is not available then. Available: {describe_hours(schedule)}"


_AFFIRM = {
    "yes", "y", "yeah", "yep", "yup", "ok", "okay", "correct", "confirm",
    "confirmed", "right", "sure", "book", "save", "done", "haan", "han", "ha",
    "haa", "ji", "sahi", "sari", "houdu", "हाँ", "हां", "जी", "सही", "ठीक",
    "ಹೌದು", "ಸರಿ",
}
_NEGATE = {
    "no", "not", "nope", "wrong", "change", "nahi", "nahin", "illa", "beda",
    "नहीं", "ಇಲ್ಲ", "ಬೇಡ",
}
_TOKEN = re.compile(r"[\w\u0900-\u097F\u0C80-\u0CFF']+")


def is_affirmative(text):
    tokens = [t.lower() for t in _TOKEN.findall(text or "")]
    if not tokens or len(tokens) > 10:
        return False
    return any(t in _AFFIRM for t in tokens) and not any(t in _NEGATE for t in tokens)


def readback_ok(last_assistant, phone):
    """True only if the bot's previous message actually showed this phone number."""
    return bool(last_assistant) and phone in re.sub(r"\D", "", last_assistant)


_RESCHEDULE_RE = re.compile(
    r"\b("
    r"reschedul\w*|re-schedul\w*|resehdul\w*|resedul\w*|"
    r"postpon\w*|prepon\w*|shift\w*|rebook\w*|"
    r"(?:change|move|update)\s+(?:my\s+|the\s+)?(?:appointment|booking|slot|time|date)|"
    r"instead\s+of|badal\w*"
    r")\b",
    re.IGNORECASE,
)

_SECOND_APPT_RE = re.compile(
    r"\b("
    r"(?:second|2nd|another|additional|extra|separate|one\s+more)\s+(?:appointment|booking|slot|visit)|"
    r"second\s+one|both\s+appointments|keep\s+both|new\s+one\s+as\s+well|"
    r"ek\s+aur|doosra|dusra"
    r")\b",
    re.IGNORECASE,
)


def is_reschedule_intent(text):
    return bool(_RESCHEDULE_RE.search(text or ""))


def is_second_appointment_intent(text):
    return bool(_SECOND_APPT_RE.search(text or ""))
