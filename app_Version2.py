import logging
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock

from flask import Flask, abort, g, jsonify, render_template_string, request, session
from google import genai
from google.genai import types
from werkzeug.security import check_password_hash, generate_password_hash


# --- CONFIGURATION ---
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
    # Local HTTP development needs a non-secure cookie. Set COOKIE_SECURE=true
    # when serving the app over HTTPS.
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
ACCESS_MODE = os.getenv("ACCESS_MODE", "open").strip().lower()
ALLOWED_USERS = {name.strip() for name in os.getenv("ALLOWED_USERS", "").split(",") if name.strip()}
SYSTEM_INSTRUCTION = os.getenv(
    "AI_SYSTEM_INSTRUCTION",
    "You are Randy-X, a helpful, clear, and capable AI assistant. Be honest about uncertainty and do not claim to have taken actions you cannot perform.",
)
MAX_ATTEMPTS = 5
LOCKOUT_DURATION_MINUTES = 30

if ACCESS_MODE not in {"closed", "allowlist", "open"}:
    raise RuntimeError("ACCESS_MODE must be one of: closed, allowlist, open")
if ACCESS_MODE == "allowlist" and not ALLOWED_USERS:
    logging.warning("ACCESS_MODE is allowlist but ALLOWED_USERS is empty; nobody can sign in or register.")

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("randyx")
_client = None
_client_lock = Lock()


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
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
            """CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                pwd TEXT NOT NULL,
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                lockout_until TEXT
            )"""
        )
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


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None
    return data


def _access_allowed(name):
    if ACCESS_MODE == "closed":
        return False
    if ACCESS_MODE == "allowlist":
        return name in ALLOWED_USERS
    return True


# --- AUTHENTICATION ---
@app.route("/login", methods=["POST"])
def login():
    data = _json_body()
    if data is None:
        return jsonify(error="Send a JSON request."), 400
    name = data.get("name", "")
    pwd = data.get("password", "")
    if not isinstance(name, str) or not isinstance(pwd, str) or not name.strip() or not pwd:
        return jsonify(error="Username and password are required."), 400
    name = name.strip()
    if not _access_allowed(name):
        return jsonify(error="Access is not enabled for this account."), 403

    db = get_db()
    user = db.execute("SELECT * FROM users WHERE name = ?", (name,)).fetchone()
    if not user:
        return jsonify(error="Invalid credentials."), 401

    now = datetime.now(timezone.utc)
    if user["lockout_until"]:
        lockout_time = datetime.fromisoformat(user["lockout_until"])
        if now < lockout_time:
            wait_min = max(1, int((lockout_time - now).total_seconds() / 60))
            return jsonify(error=f"Account locked. Try again in {wait_min} minutes."), 403

    if check_password_hash(user["pwd"], pwd):
        db.execute(
            "UPDATE users SET failed_attempts = 0, lockout_until = NULL WHERE name = ?",
            (name,),
        )
        db.commit()
        session.clear()
        session.permanent = True
        session["user_id"] = name
        return jsonify(success=True)

    new_attempts = user["failed_attempts"] + 1
    lockout_until = None
    if new_attempts >= MAX_ATTEMPTS:
        lockout_until = (now + timedelta(minutes=LOCKOUT_DURATION_MINUTES)).isoformat()
        message = f"Too many attempts. Locked for {LOCKOUT_DURATION_MINUTES} minutes."
    else:
        message = f"Invalid credentials. {MAX_ATTEMPTS - new_attempts} attempts left."
    db.execute(
        "UPDATE users SET failed_attempts = ?, lockout_until = ? WHERE name = ?",
        (new_attempts, lockout_until, name),
    )
    db.commit()
    return jsonify(error=message), 401


@app.route("/register", methods=["POST"])
def register():
    data = _json_body()
    if data is None:
        return jsonify(error="Send a JSON request."), 400
    name = data.get("name", "")
    pwd = data.get("password", "")
    if not isinstance(name, str) or not isinstance(pwd, str):
        return jsonify(error="Username and password must be text."), 400
    name = name.strip()
    if not name or len(name) > 80 or len(pwd) < 12:
        return jsonify(error="Username is required (80 characters maximum) and password must be at least 12 characters."), 400
    if not _access_allowed(name):
        return jsonify(error="Registration is closed or this username is not approved."), 403

    db = get_db()
    try:
        db.execute("INSERT INTO users (name, pwd) VALUES (?, ?)", (name, generate_password_hash(pwd)))
        db.commit()
        return jsonify(success="Identity saved. You can now sign in.")
    except sqlite3.IntegrityError:
        return jsonify(error="Identity already exists."), 400


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify(success=True)


# --- CHAT ---
@app.route("/ask", methods=["POST"])
def ask():
    if "user_id" not in session:
        abort(401)
    data = _json_body()
    if data is None:
        return jsonify(error="Send a JSON request."), 400
    user_msg = data.get("message")
    if not isinstance(user_msg, str) or not user_msg.strip():
        return jsonify(error="Message cannot be empty."), 400
    user_msg = user_msg.strip()
    if len(user_msg) > MAX_MESSAGE_LENGTH:
        return jsonify(error=f"Message is too long (maximum {MAX_MESSAGE_LENGTH} characters)."), 413

    db = get_db()
    rows = db.execute(
        "SELECT role, msg FROM archive WHERE owner = ? ORDER BY id DESC LIMIT ?",
        (session["user_id"], MAX_HISTORY_MESSAGES),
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
            logger.warning("Gemini returned an empty response for user %s", session["user_id"])
            return jsonify(error="The AI returned an empty response. Please try again."), 502
    except (TimeoutError, ConnectionError):
        logger.warning("Gemini request timed out or lost its connection", exc_info=True)
        return jsonify(error="The AI service timed out. Please try again."), 504
    except RuntimeError as exc:
        logger.error("AI configuration error: %s", exc)
        return jsonify(error="The AI service is not configured. Please contact the administrator."), 503
    except Exception:
        logger.exception("Gemini request failed")
        return jsonify(error="The AI service is temporarily unavailable. Please try again shortly."), 503

    db.execute(
        "INSERT INTO archive (owner, role, msg) VALUES (?, 'user', ?)",
        (session["user_id"], user_msg),
    )
    db.execute(
        "INSERT INTO archive (owner, role, msg) VALUES (?, 'ai', ?)",
        (session["user_id"], answer),
    )
    db.commit()
    return jsonify(answer=answer)


@app.route("/")
def index():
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
        .gate { position: fixed; inset: 0; background: #000; display: flex; align-items: center; justify-content: center; z-index: 100; }
        .card { border: 1px solid #0f0; padding: 30px; background: #050505; width: min(300px, calc(100vw - 80px)); }
        input { width: 100%; background: #000; border: 1px solid #050; color: #0f0; padding: 10px; margin: 10px 0; box-sizing: border-box; }
        .btn { background: #0f0; color: #000; border: none; padding: 10px; width: 100%; cursor: pointer; font-weight: bold; }
        .btn:disabled { opacity: .5; cursor: wait; }
        #chat { height: 78vh; overflow-y: auto; padding: 20px; border-bottom: 1px solid #030; white-space: pre-wrap; }
        .ai { color: #0f0; margin: 10px 0; }
        .user { color: #fff; text-align: right; margin: 10px 0; opacity: .8; }
        #status { min-height: 1.2em; color: #a0a; padding: 0 12px; }
    </style>
</head>
<body>
    <div id="login-gate" class="gate">
        <div class="card">
            <h2 style="text-align:center">SECURE LINK</h2>
            <input type="text" id="u" placeholder="USER_ID" autocomplete="username">
            <input type="password" id="p" placeholder="PASS_KEY" autocomplete="current-password">
            <button class="btn" id="login-button" onclick="auth('login')">INITIALIZE</button>
            <button id="register-button" onclick="auth('register')" style="background:none;border:none;color:#0a0;width:100%;margin-top:10px;cursor:pointer">New Identity</button>
        </div>
    </div>
    <div id="chat" aria-live="polite"></div>
    <div id="status" role="status"></div>
    <div style="display:flex;padding:10px;gap:10px">
        <input type="text" id="msg" style="flex:1" placeholder="Enter Command..." onkeydown="if(event.key==='Enter')send()">
        <button class="btn" id="send-button" style="width:100px" onclick="send()">RUN</button>
    </div>
    <script>
        const byId = id => document.getElementById(id);
        async function auth(mode) {
            const button = byId(mode === 'login' ? 'login-button' : 'register-button');
            button.disabled = true;
            try {
                const response = await fetch('/' + mode, {
                    method: 'POST', headers: {'Content-Type':'application/json'},
                    body: JSON.stringify({name:byId('u').value, password:byId('p').value})
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Request failed.');
                if (mode === 'register') alert(data.success || 'Identity saved.');
                else byId('login-gate').style.display = 'none';
            } catch (error) { alert(error.message || 'Could not reach the server.'); }
            finally { button.disabled = false; }
        }
        async function send() {
            const input = byId('msg');
            const text = input.value.trim();
            if (!text) return;
            append(text, 'user'); input.value = '';
            byId('send-button').disabled = true;
            byId('status').textContent = 'Randy-X is thinking…';
            try {
                const response = await fetch('/ask', {
                    method: 'POST', headers: {'Content-Type':'application/json'},
                    body: JSON.stringify({message:text})
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Request failed.');
                append(data.answer, 'ai');
                byId('status').textContent = '';
            } catch (error) {
                byId('status').textContent = error.message || 'Could not reach the server.';
            } finally { byId('send-button').disabled = false; }
        }
        function append(text, role) {
            const div = document.createElement('div');
            div.className = role;
            div.innerText = (role === 'ai' ? 'RANDY-X > ' : 'YOU > ') + text;
            const chat = byId('chat'); chat.appendChild(div); chat.scrollTop = chat.scrollHeight;
        }
    </script>
</body>
</html>
"""


# Create or validate schema during startup so WSGI servers also have the tables.
init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
