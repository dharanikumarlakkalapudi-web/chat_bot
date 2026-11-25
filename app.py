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
try:
    for _k, _v in st.secrets.items():
        if isinstance(_v, str):
            os.environ.setdefault(_k, _v)
except Exception:
    pass  # no secrets file: fall back to .env (loaded by bot.py)

import bot  # noqa: E402
import db  # noqa: E402

CLINIC = "CarePoint Family Clinic"
MAX_USER_MESSAGES = 30   # per visitor session, protects your API quota
MAX_PER_MINUTE = 10      # burst rate limit per visitor session
MAX_ADMIN_ATTEMPTS = 5   # lockout threshold for staff login
MAX_CHARS = 500          # per message

GREETINGS = {
    "1": "Hello! Welcome to CarePoint Family Clinic. How can I help you today?",
    "2": "नमस्ते! CarePoint Family Clinic में आपका स्वागत है। मैं आपकी कैसे मदद कर सकता हूँ?",
    "3": "Namaste! CarePoint Family Clinic mein aapka swagat hai. Main aapki kaise madad kar sakta hoon?",
    "4": "Namaskara! CarePoint Family Clinic ge swagata. Naanu hege help madbahudu?",
    "5": "ನಮಸ್ಕಾರ! CarePoint Family Clinic ಗೆ ಸ್ವಾಗತ. ನಾನು ಹೇಗೆ ಸಹಾಯ ಮಾಡಲಿ?",
}

st.set_page_config(page_title=f"{CLINIC} Assistant", page_icon="🩺", layout="centered")
st.markdown(
    """<style>
    .stAppDeployButton, [data-testid="stAppDeployButton"],
    [data-testid="stToolbar"], [data-testid="stToolbarActions"],
    [data-testid="stDecoration"], #MainMenu, footer,
    [class*="viewerBadge"], [class*="profileContainer"] { display: none !important; }
    </style>""",
    unsafe_allow_html=True,
)

if "session_id" not in st.session_state:
    st.session_state.session_id = uuid.uuid4().hex[:8]
    st.session_state.history = []   # what the model sees
    st.session_state.shown = []     # what the visitor sees (includes greeting)
    st.session_state.user_count = 0
    st.session_state.msg_times = []
    st.session_state.admin_fails = 0

# ---------- sidebar ----------
with st.sidebar:
    st.header("🩺 " + CLINIC)
    lang_key = st.selectbox(
        "Language / भाषा / ಭಾಷೆ",
        options=list(bot.LANGUAGES),
        format_func=lambda k: bot.LANGUAGES[k][0],
        key="lang_key",
    )
    st.caption("📍 42 Indiranagar 100 Feet Road, Bengaluru")
    st.caption("📞 +91 80 4123 4567")
    st.caption("🚑 Emergency? Dial 112 or 108.")
    if st.button("Start new chat"):
        for k in ("session_id", "history", "shown", "user_count"):
            st.session_state.pop(k, None)
        st.rerun()

    admin_pw = os.getenv("ADMIN_PASSWORD")
    if admin_pw:
        with st.expander("Clinic staff"):
            if st.session_state.admin_fails >= MAX_ADMIN_ATTEMPTS:
                st.error("Too many failed attempts. Start a new session to retry.")
            else:
                entered = st.text_input("Password", type="password", key="admin_pw")
                if entered:
                    if hmac.compare_digest(entered, admin_pw):
                        st.session_state.admin_fails = 0
                        rows = db.list_leads()
                        st.dataframe(
                            [dict(zip(["Received", "Name", "Phone", "Time", "Reason", "Doctor"], r))
                             for r in rows],
                            use_container_width=True, hide_index=True,
                        )
                        st.caption(f"{len(rows)} lead(s)")
                    else:
                        st.session_state.admin_fails += 1
                        st.error("Incorrect password.")

# ---------- chat ----------
st.title(f"{CLINIC}")
st.caption("Virtual front desk. I can answer questions and take appointment requests. "
           "I can't give medical advice.")

with st.chat_message("assistant"):
    st.write(GREETINGS[lang_key])
for m in st.session_state.shown:
    with st.chat_message(m["role"]):
        st.write(m["content"])

limit_reached = st.session_state.user_count >= MAX_USER_MESSAGES
if limit_reached:
    st.info("This chat has reached its message limit. Please call +91 80 4123 4567 "
            "or start a new chat from the sidebar.")

prompt = st.chat_input(f"Type your message (max {MAX_CHARS} characters)",
                       disabled=limit_reached, max_chars=MAX_CHARS)
if prompt:
    prompt = prompt.strip()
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
                reply = bot.chat(st.session_state.history, prompt,
                                 st.session_state.session_id, bot.LANGUAGES[lang_key][1])
            except Exception as exc:
                # roll back the entire failed turn (including any mid-loop tool messages)
                del st.session_state.history[prev_len:]
                print(f"[app.py] bot.chat error: {type(exc).__name__}: {exc}", flush=True)
                reply = ("Sorry, I'm having trouble right now. Please try again in a moment "
                         "or call +91 80 4123 4567.")
        st.write(reply)
    st.session_state.shown.append({"role": "assistant", "content": reply})
