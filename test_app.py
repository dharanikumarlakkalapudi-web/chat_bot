"""Offline tests for the web UI (no API calls, 0 tokens).  Run: python test_app.py"""
import os
import sys
import tempfile
from types import SimpleNamespace

os.environ.setdefault("GROQ_API_KEY", "test")
from streamlit.testing.v1 import AppTest

import bot
import db
from test_bot import _fake_client


def msgs(at):
    return [(m.name, m.markdown[0].value if m.markdown else "") for m in at.chat_message]


def run():
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        db.DB_PATH = os.path.join(tmp, "ui.db")
        real = bot.client

        app_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
        at = AppTest.from_file(app_path, default_timeout=20).run()
        results.append(("loads_without_error", not at.exception, at.exception))
        results.append(("greeting_shown", "CarePoint" in msgs(at)[0][1], msgs(at)))

        bot.client = _fake_client(["We open at 9 AM."])
        at.chat_input[0].set_value("timings?").run()
        m = msgs(at)
        results.append(("reply_shown", m[-1] == ("assistant", "We open at 9 AM.") and m[-2][0] == "user", m))

        at.selectbox[0].select("2").run()
        results.append(("language_switch_greeting", "नमस्ते" in msgs(at)[0][1], msgs(at)[0]))

        # model returns empty twice-in-a-row-then-text: retry gives real answer
        bot.client = _fake_client(["", "Fees: 500."])
        at.chat_input[0].set_value("fees?").run()
        results.append(("empty_reply_retried", msgs(at)[-1][1] == "Fees: 500.", msgs(at)[-1]))

        # API failure shows friendly message, no crash
        def boom(**kw): raise RuntimeError("down")
        bot.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))
        at.chat_input[0].set_value("hello").run()
        results.append(("api_error_friendly", not at.exception and "trouble" in msgs(at)[-1][1], msgs(at)[-1]))
        results.append(("history_not_dangling", at.session_state.history[-1]["role"] != "user", ""))

        # per-session cap
        at.session_state.user_count = 30
        at.run()
        results.append(("message_cap_disables_input", at.chat_input[0].disabled, ""))

        # starter button submits via single handler & disappears after first message
        bot.client = _fake_client(["Mon-Sat 9 AM to 1:30 PM."])
        at2 = AppTest.from_file(app_path, default_timeout=20).run()
        starter_btn = next(b for b in at2.button if b.label == "Clinic timings")
        starter_btn.click().run()
        m2 = msgs(at2)
        results.append(("starter_submits_and_replies",
                        m2[-1] == ("assistant", "Mon-Sat 9 AM to 1:30 PM.") and m2[-2][0] == "user", m2))
        results.append(("starters_hidden_after_first_msg",
                        not any(b.label == "Clinic timings" for b in at2.button), ""))

        # persistent admin lockout across sessions
        for _ in range(5):
            db.record_admin_failure(max_attempts=5, lockout_seconds=60)
        results.append(("persistent_admin_lockout", db.check_admin_lockout() > 0, ""))
        db.reset_admin_failures()
        results.append(("admin_lockout_reset", db.check_admin_lockout() == 0, ""))

        # PII redaction preserves Indian mobile numbers and redacts cards/Aadhaar/PAN
        redacted = bot.redact_sensitive("Phone +91 98765-43210 card 4111-1111-1111-1111 id 2345 6789 0123 ABCDE1234F")
        results.append(("pii_redaction_safe",
                        "+91 98765-43210" in redacted
                        and "4111-1111-1111-1111" not in redacted
                        and "2345 6789 0123" not in redacted
                        and "ABCDE1234F" not in redacted, redacted))

        bot.client = real

    ok = True
    for name, passed, detail in results:
        print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + ("" if passed else f"\n         {detail}"))
        ok &= bool(passed)
    print(f"\nSummary: {sum(bool(p) for _, p, _ in results)}/{len(results)} UI tests passed.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    run()
