import logging
import os
import secrets
import sqlite3
from datetime import timedelta
from threading import Lock

from flask import Flask, abort, g, jsonify, render_template_string, request, session
from google import genai
from google.genai import types


app = Flask(__name__)
_secret_key = os.getenv("FLASK_SECRET_KEY")
if not _secret_key:
    raise RuntimeError(
        "FLASK_SECRET_KEY is required. Generate one with "
        "python -c 'import secrets; print(secrets.token_hex(32))'"
    )
app.secret_key = _secret_key
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    # Defaults to local HTTP development; set COOKIE_SECURE=true behind HTTPS.
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "false").lower() in {"1", "true", "yes"},
    PERMANENT_SESSION_LIFETIME=timedelta(days=int(os.getenv("SESSION_DAYS", "14"))),
    MAX_CONTENT_LENGTH=64 * 1024,
)

DB_PATH = os.getenv("DATABASE_PATH", "absolute_zero.db")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
MODEL_TIMEOUT_MS = int(os.getenv("MODEL_TIMEOUT_MS", "30000"))
MAX_HISTORY_MESSAGES = max(2, int(os.getenv("MAX_HISTORY_MESSAGES", "40")))
MAX_MESSAGE_LENGTH = int(os.getenv("MAX_MESSAGE_LENGTH", "12000"))
MAX_OUTPUT_TOKENS = int(os.getenv("MAX_OUTPUT_TOKENS", "2048"))
SYSTEM_INSTRUCTION = os.getenv(
    "AI_SYSTEM_INSTRUCTION",
    "You are Randy-X, a helpful, clear, and capable AI assistant. Be honest about uncertainty and do not claim to have taken actions you cannot perform.",
)

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("randyx")
_client = None
_client_lock = Lock()


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with app.app_context():
        db = get_db()
        db.execute(
            """CREATE TABLE IF NOT EXISTS archive (
                id INTEGER PRIMARY KEY,
                owner TEXT NOT NULL,
                role TEXT NOT NULL,
                msg TEXT NOT NULL
            )"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS idx_archive_owner_id ON archive(owner, id)")
        db.commit()


def get_genai_client():
    global _client
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = genai.Client(
                    api_key=GEMINI_API_KEY,
                    http_options=types.HttpOptions(timeout=MODEL_TIMEOUT_MS),
                )
    return _client


def get_session_owner():
    if "owner" not in session:
        session["owner"] = secrets.token_urlsafe(24)
        session.permanent = True
    return session["owner"]


def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


@app.route("/ask", methods=["POST"])
def ask():
    data = _json_body()
    if data is None:
        return jsonify(error="Send a JSON request."), 400
    user_msg = data.get("message")
    if not isinstance(user_msg, str) or not user_msg.strip():
        return jsonify(error="Message cannot be empty."), 400
    user_msg = user_msg.strip()
    if len(user_msg) > MAX_MESSAGE_LENGTH:
        return jsonify(error=f"Message is too long (maximum {MAX_MESSAGE_LENGTH} characters)."), 413

    owner = get_session_owner()
    db = get_db()
    rows = db.execute(
        "SELECT role, msg FROM archive WHERE owner = ? ORDER BY id DESC LIMIT ?",
        (owner, MAX_HISTORY_MESSAGES),
    ).fetchall()
    history = [
        types.Content(
            role="user" if row["role"] == "user" else "model",
            parts=[types.Part.from_text(text=row["msg"])],
        )
        for row in reversed(rows)
    ]
    history.append(types.Content(role="user", parts=[types.Part.from_text(text=user_msg)]))

    try:
        response = get_genai_client().models.generate_content(
            model=GEMINI_MODEL,
            contents=history,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                max_output_tokens=MAX_OUTPUT_TOKENS,
            ),
        )
        answer = response.text
        if not answer:
            logger.warning("Gemini returned an empty response")
            return jsonify(error="The AI returned an empty response. Please try again."), 502
    except (TimeoutError, ConnectionError):
        logger.warning("Gemini request timed out or lost its connection", exc_info=True)
        return jsonify(error="The AI service timed out. Please try again."), 504
    except RuntimeError as exc:
        logger.error("AI configuration error: %s", exc)
        return jsonify(error="The AI service is not configured. Please check GEMINI_API_KEY."), 503
    except Exception:
        logger.exception("Gemini request failed")
        return jsonify(error="The AI service is temporarily unavailable. Please try again shortly."), 503

    db.execute("INSERT INTO archive (owner, role, msg) VALUES (?, 'user', ?)", (owner, user_msg))
    db.execute("INSERT INTO archive (owner, role, msg) VALUES (?, 'ai', ?)", (owner, answer))
    db.commit()
    return jsonify(answer=answer)


@app.route("/")
def index():
    get_session_owner()
    return render_template_string(TITANIUM_UI)


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify(error="Request is too large."), 413


TITANIUM_UI = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Randy-X | Absolute Zero</title>
    <style>
        body { background: #000; color: #0f0; font-family: Consolas, monospace; margin: 0; }
        header { padding: 16px 20px; border-bottom: 1px solid #030; font-weight: bold; }
        #chat { height: 72vh; overflow-y: auto; padding: 20px; border-bottom: 1px solid #030; white-space: pre-wrap; }
        .ai { color: #0f0; margin: 10px 0; }
        .user { color: #fff; text-align: right; margin: 10px 0; opacity: .8; }
        #status { min-height: 1.2em; color: #a0a; padding: 0 12px; }
        input { background: #000; border: 1px solid #050; color: #0f0; padding: 10px; box-sizing: border-box; }
        .btn { background: #0f0; color: #000; border: none; padding: 10px; cursor: pointer; font-weight: bold; }
        .btn:disabled { opacity: .5; cursor: wait; }
    </style>
</head>
<body>
    <header>RANDY-X</header>
    <div id="chat" aria-live="polite"></div>
    <div id="status" role="status"></div>
    <div style="display:flex;padding:10px;gap:10px">
        <input type="text" id="msg" style="flex:1" placeholder="Enter Command..." onkeydown="if(event.key==='Enter')send()">
        <button class="btn" id="send-button" style="width:100px" onclick="send()">RUN</button>
    </div>
    <script>
        async function send() {
            const input = document.getElementById('msg');
            const text = input.value.trim();
            if (!text) return;
            append(text, 'user'); input.value = '';
            const button = document.getElementById('send-button');
            button.disabled = true;
            document.getElementById('status').textContent = 'Randy-X is thinking…';
            try {
                const response = await fetch('/ask', {
                    method: 'POST', headers: {'Content-Type':'application/json'},
                    body: JSON.stringify({message:text})
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Request failed.');
                append(data.answer, 'ai');
                document.getElementById('status').textContent = '';
            } catch (error) {
                document.getElementById('status').textContent = error.message || 'Could not reach the server.';
            } finally { button.disabled = false; }
        }
        function append(text, role) {
            const div = document.createElement('div');
            div.className = role;
            div.innerText = (role === 'ai' ? 'RANDY-X > ' : 'YOU > ') + text;
            const chat = document.getElementById('chat');
            chat.appendChild(div); chat.scrollTop = chat.scrollHeight;
        }
    </script>
</body>
</html>
"""


init_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=False)
