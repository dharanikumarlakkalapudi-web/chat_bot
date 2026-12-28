"""CarePoint Clinic web chat (Streamlit).

Run locally:  streamlit run app.py
Deploy:       Streamlit Community Cloud (free); put keys in Secrets.
"""
import hmac
import os
import time
import uuid

import streamlit as st

# Copy Streamlit secrets into environment variables BEFORE importing bot,
# because bot.py reads them at import time.
_ALLOWED_SECRETS = {
    "GROQ_API_KEY",
    "BASE_URL",
    "MODEL_NAME",
    "FALLBACK_MODELS",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "ADMIN_PASSWORD",
}


def _load_secrets_into_env():
    """Copy allowlisted top-level and nested Streamlit secrets into os.environ."""
    try:
        for k, v in st.secrets.items():
            if k in _ALLOWED_SECRETS and isinstance(v, (str, int)) and not isinstance(v, bool):
                val = str(v).strip()
                if val and not (os.environ.get(k) or "").strip():
                    os.environ[k] = val
            elif hasattr(v, "items"):
                for sub_k, sub_v in v.items():
                    if sub_k in _ALLOWED_SECRETS and isinstance(sub_v, (str, int)) and not isinstance(sub_v, bool):
                        val = str(sub_v).strip()
                        if val and not (os.environ.get(sub_k) or "").strip():
                            os.environ[sub_k] = val
    except Exception:
        pass  # no secrets file: fall back to .env (loaded by bot.py)


_load_secrets_into_env()

import bot  # noqa: E402
import db  # noqa: E402

CLINIC = "CarePoint Family Clinic"
MAX_USER_MESSAGES = 30      # per visitor session, protects your API quota
MAX_PER_MINUTE = 10         # burst rate limit per visitor session
MAX_ADMIN_ATTEMPTS = 5      # persistent lockout threshold for staff login
ADMIN_LOCKOUT_SECONDS = 900 # 15-minute lockout across sessions
MAX_CHARS = 500             # per message

GREETINGS = {
    "1": "Hello! Welcome to CarePoint Family Clinic. How can I help you today?",
    "2": "नमस्ते! CarePoint Family Clinic में आपका स्वागत है। मैं आपकी कैसे मदद कर सकता हूँ?",
    "3": "Namaste! CarePoint Family Clinic mein aapka swagat hai. Main aapki kaise madad kar sakta hoon?",
    "4": "Namaskara! CarePoint Family Clinic ge swagata. Naanu hege help madbahudu?",
    "5": "ನಮಸ್ಕಾರ! CarePoint Family Clinic ಗೆ ಸ್ವಾಗತ. ನಾನು ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?",
}

STARTERS = [
    ("Clinic timings", "What are the clinic timings?"),
    ("Consultation fees", "What are the consultation fees?"),
    ("Doctor availability", "Which doctors are available and when?"),
    ("Book an appointment", "I would like to book an appointment."),
]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(value):
    """Neutralize CSV/spreadsheet formula injection in exported lead rows."""
    text = str(value or "")
    stripped = text.lstrip(" \t\r\n")
    if (stripped and stripped[0] in ("=", "+", "-", "@")) or (text and text[0] in ("\t", "\r", "\n")):
        return "'" + text
    return text


st.set_page_config(
    page_title=f"{CLINIC} Assistant",
    page_icon="🩺",
    layout="centered",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """<style>
    .stAppDeployButton, [data-testid="stAppDeployButton"],
    [data-testid="stToolbar"], [data-testid="stToolbarActions"],
    [data-testid="stDecoration"], #MainMenu, footer,
    [class*="viewerBadge"], [class*="profileContainer"] { display: none !important; }

    .block-container {
        max-width: 880px;
        padding-top: 2.5rem;
        padding-left: 1.5rem;
        padding-right: 1.5rem;
        font-variant-numeric: tabular-nums;
    }
    @media (max-width: 640px) {
        .block-container {
            padding-top: 1.5rem;
            padding-left: 1rem;
            padding-right: 1rem;
        }
    }

    .clinic-title {
        font-size: 1.75rem;
        font-weight: 600;
        line-height: 1.25;
        color: #0F172A;
        margin: 0 0 0.35rem 0;
    }
    .clinic-caption {
        font-size: 0.9375rem;
        line-height: 1.47;
        color: #334155;
        margin: 0 0 1rem 0;
    }

    .clinic-contact-band {
        background-color: #F0FDFA;
        border-radius: 12px;
        padding: 0.875rem 1rem;
        margin: 0.5rem 0 0.75rem 0;
        color: #0F172A;
        font-size: 0.9375rem;
        line-height: 1.5;
        display: flex;
        flex-wrap: wrap;
        gap: 0.5rem 1.5rem;
        align-items: center;
    }
    .clinic-contact-item {
        display: inline-flex;
        align-items: center;
        gap: 0.45rem;
    }
    .clinic-contact-band a {
        color: #0F766E;
        font-weight: 600;
        text-decoration: none;
    }
    .clinic-contact-band a:hover,
    .clinic-contact-band a:focus-visible {
        text-decoration: underline;
    }

    .clinic-emergency {
        min-height: 44px;
        border: 1px solid #CBD5E1;
        border-radius: 10px;
        padding: 0.6rem 1rem;
        margin: 0 0 1rem 0;
        background-color: #FFFFFF;
        color: #0F172A;
        font-size: 0.9375rem;
        line-height: 1.45;
        display: flex;
        align-items: center;
    }
    .clinic-emergency strong {
        color: #0F172A;
        font-weight: 600;
    }
    .clinic-emergency a {
        color: #0F766E;
        font-weight: 600;
        text-decoration: none;
    }
    .clinic-emergency a:hover,
    .clinic-emergency a:focus-visible {
        text-decoration: underline;
    }

    .starter-label {
        font-size: 0.875rem;
        font-weight: 500;
        color: #334155;
        margin: 0 0 0.5rem 0;
    }

    div[data-testid="stButton"] > button {
        min-height: 44px;
        border-radius: 8px;
        font-size: 0.9375rem;
    }
    div[data-testid="stButton"] > button:focus-visible {
        outline: 2px solid #0F766E;
        outline-offset: 2px;
    }
    </style>""",
    unsafe_allow_html=True,
)

if "session_id" not in st.session_state:
    st.session_state.session_id = uuid.uuid4().hex[:8]
    st.session_state.history = []   # what the model sees
    st.session_state.shown = []     # what the visitor sees (includes greeting)
    st.session_state.user_count = 0
    st.session_state.pending_prompt = None
if "msg_times" not in st.session_state:
    st.session_state.msg_times = []
if "admin_authed" not in st.session_state:
    st.session_state.admin_authed = False

# ---------- sidebar (secondary info & staff access) ----------
with st.sidebar:
    st.subheader(CLINIC)
    st.caption("Mon–Sat: 9:00 AM–1:30 PM & 4:30 PM–8:30 PM")
    st.caption("Sun: 9:30 AM–1:00 PM (General Physician only)")
    st.divider()
    st.caption("Dr. Ananya Rao — General Physician (₹500)")
    st.caption("Dr. Karthik Menon — Pediatrician (₹600)")
    st.caption("Dr. Priya Sharma — Gynecologist (₹700)")

    admin_pw = (os.getenv("ADMIN_PASSWORD") or "").strip()
    if admin_pw:
        st.divider()
        with st.expander("Clinic staff"):
            lock_secs = db.check_admin_lockout()
            if st.session_state.admin_authed:
                rows = db.list_leads()
                if rows:
                    st.dataframe(
                        [
                            dict(
                                zip(
                                    ["Received", "Name", "Phone", "Time", "Reason", "Doctor"],
                                    [_safe_cell(c) for c in r],
                                )
                            )
                            for r in rows
                        ],
                        use_container_width=True,
                        hide_index=True,
                    )
                    st.caption(f"{len(rows)} lead(s)")
                else:
                    st.info("No appointment requests yet.")
                tg_ok = bool((os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()
                             and (os.getenv("TELEGRAM_CHAT_ID") or "").strip())
                st.caption("Telegram alerts: Connected" if tg_ok
                           else "Telegram alerts: Not configured (add TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID in Secrets)")
                if st.button("Log out", key="admin_logout"):
                    st.session_state.admin_authed = False
                    st.rerun()
            elif lock_secs > 0:
                mins = max(1, (lock_secs + 59) // 60)
                st.error(f"Too many failed attempts. Try again in {mins} minute(s).")
            else:
                with st.form("staff_login_form", clear_on_submit=True):
                    entered = st.text_input("Password", type="password")
                    submitted = st.form_submit_button("Sign in")
                if submitted and entered:
                    if hmac.compare_digest(entered, admin_pw):
                        db.reset_admin_failures()
                        st.session_state.admin_authed = True
                        st.rerun()
                    else:
                        fails, remaining = db.record_admin_failure(
                            MAX_ADMIN_ATTEMPTS, ADMIN_LOCKOUT_SECONDS
                        )
                        if remaining > 0:
                            mins = max(1, (remaining + 59) // 60)
                            st.error(f"Too many failed attempts. Try again in {mins} minute(s).")
                        else:
                            st.error("Incorrect password.")

# ---------- reception header (always visible, including mobile) ----------
st.markdown(f'<h1 class="clinic-title">{CLINIC}</h1>', unsafe_allow_html=True)
st.markdown(
    '<p class="clinic-caption">'
    "Virtual front desk. I can answer questions and take appointment requests. "
    "I can't give medical advice."
    "</p>",
    unsafe_allow_html=True,
)

ctrl_lang, ctrl_reset = st.columns([3, 1.3], vertical_alignment="bottom")
with ctrl_lang:
    lang_key = st.selectbox(
        "Language / भाषा / ಭಾಷೆ",
        options=list(bot.LANGUAGES),
        format_func=lambda k: bot.LANGUAGES[k][0],
        key="lang_key",
    )
with ctrl_reset:
    if st.button("Start new chat", use_container_width=True):
        for k in ("session_id", "history", "shown", "user_count", "pending_prompt"):
            st.session_state.pop(k, None)
        st.rerun()

st.markdown(
    """<div class="clinic-contact-band">
      <span class="clinic-contact-item">
        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24"
             fill="none" stroke="#0F766E" stroke-width="1.75" stroke-linecap="round"
             stroke-linejoin="round" aria-hidden="true">
          <path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/>
          <circle cx="12" cy="10" r="3"/>
        </svg>
        <span>42 Indiranagar 100 Feet Road, Bengaluru (near Metro Pillar 65)</span>
      </span>
      <span class="clinic-contact-item">
        <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24"
             fill="none" stroke="#0F766E" stroke-width="1.75" stroke-linecap="round"
             stroke-linejoin="round" aria-hidden="true">
          <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z"/>
        </svg>
        <a href="tel:+918041234567">+91 80 4123 4567</a>
      </span>
    </div>
    <div class="clinic-emergency">
      <span><strong>Emergency?</strong>&nbsp;Dial <a href="tel:112">112</a> or <a href="tel:108">108</a>.</span>
    </div>""",
    unsafe_allow_html=True,
)

# ---------- starter actions (arrival state only) ----------
limit_reached = st.session_state.user_count >= MAX_USER_MESSAGES
if not st.session_state.shown and not st.session_state.get("pending_prompt") and not limit_reached:
    st.markdown('<p class="starter-label">Common questions</p>', unsafe_allow_html=True)
    row1_a, row1_b = st.columns(2)
    row2_a, row2_b = st.columns(2)
    slots = [row1_a, row1_b, row2_a, row2_b]
    for idx, (label, starter_text) in enumerate(STARTERS):
        with slots[idx]:
            if st.button(label, key=f"starter_{idx}", use_container_width=True):
                st.session_state.pending_prompt = starter_text
                st.rerun()

# ---------- chat thread ----------
with st.chat_message("assistant"):
    st.write(GREETINGS[lang_key])
for m in st.session_state.shown:
    with st.chat_message(m["role"]):
        st.write(m["content"])

if limit_reached:
    st.info("This chat has reached its message limit. Please call +91 80 4123 4567 "
            "or start a new chat above.")

typed_prompt = st.chat_input(
    "Type your clinic question",
    disabled=limit_reached,
    max_chars=MAX_CHARS,
)
prompt = typed_prompt or st.session_state.pop("pending_prompt", None)

if prompt:
    prompt = prompt.strip()
    if not prompt:
        st.stop()
    now_ts = time.monotonic()
    st.session_state.msg_times = [t for t in st.session_state.msg_times if now_ts - t < 60]
    if len(st.session_state.msg_times) >= MAX_PER_MINUTE:
        st.warning("Please wait a few seconds before sending another message.")
        st.stop()
    st.session_state.msg_times.append(now_ts)
    st.session_state.shown.append({"role": "user", "content": prompt})
    st.session_state.user_count += 1
    with st.chat_message("user"):
        st.write(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Typing..."):
            prev_len = len(st.session_state.history)
            try:
                reply = bot.chat(
                    st.session_state.history,
                    prompt,
                    st.session_state.session_id,
                    bot.LANGUAGES[lang_key][1],
                )
            except Exception as exc:
                # roll back the entire failed turn (including any mid-loop tool messages)
                del st.session_state.history[prev_len:]
                print(f"[app.py] bot.chat error: {type(exc).__name__}", flush=True)
                reply = ("Sorry, I'm having trouble right now. Please try again in a moment "
                         "or call +91 80 4123 4567.")
        st.write(reply)
    st.session_state.shown.append({"role": "assistant", "content": reply})
