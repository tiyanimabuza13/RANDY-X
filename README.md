# Randy-X

Randy-X is a small Flask-based AI chat app powered by Google's `google-genai` SDK. This local-testing version has no login or registration: opening the app creates a private anonymous chat session in the browser, and chat history is stored in SQLite.

## Run locally

Requires Python 3.10+ and a Gemini API key from [Google AI Studio](https://aistudio.google.com/app/apikey).

```bash
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
export FLASK_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export GEMINI_API_KEY="your-Google-AI-Studio-key"
export COOKIE_SECURE=false
python app_Version2.py
```

On Windows PowerShell, set the variables like this instead:

```powershell
$env:FLASK_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:GEMINI_API_KEY = "your-Google-AI-Studio-key"
$env:COOKIE_SECURE = "false"
python app_Version2.py
```

Then open http://127.0.0.1:5000. `FLASK_SECRET_KEY` and `GEMINI_API_KEY` are required. The Gemini key is used when sending chat messages. The Flask development server binds to localhost by default.

## Configuration

| Variable | Purpose | Default |
| --- | --- | --- |
| `FLASK_SECRET_KEY` | Persistent signing key for anonymous Flask sessions; required | — |
| `GEMINI_API_KEY` | Gemini API credential; required for chat requests | — |
| `GEMINI_MODEL` | Model ID supported by your Gemini API project | `gemini-2.5-flash` |
| `DATABASE_PATH` | SQLite database file | `absolute_zero.db` |
| `COOKIE_SECURE` | Require HTTPS for session cookies; keep false for local HTTP | `false` |
| `MODEL_TIMEOUT_MS` | Provider request timeout in milliseconds | `30000` |
| `MAX_HISTORY_MESSAGES` | Recent messages sent as chat context | `40` |
| `MAX_MESSAGE_LENGTH` | Maximum user prompt length | `12000` |
| `MAX_OUTPUT_TOKENS` | Maximum generated response tokens | `2048` |
| `SESSION_DAYS` | Anonymous session lifetime | `14` |

This version intentionally has no account authentication. Do not expose it to the public internet as-is: anyone who can reach the app can use it, and requests may incur charges against your Gemini API key. For deployment, restore authentication, serve behind HTTPS, set `COOKIE_SECURE=true`, and use a production WSGI server.
