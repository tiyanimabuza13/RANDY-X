# Randy-X

Randy-X is a Flask-based AI chat application using Google's supported `google-genai` Python SDK. The model, credentials, access policy, database location, and request limits are configurable through environment variables.

## Setup

1. Install Python 3.10 or newer.
2. Install dependencies:

   ```bash
   python -m venv .venv
   source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
   pip install -r requirements.txt
   ```

3. Set the required persistent Flask secret and Gemini API key. Create a secret once and keep it stable between restarts/deployments:

   ```bash
   python -c 'import secrets; print(secrets.token_hex(32))'
   export FLASK_SECRET_KEY='paste-the-generated-value-here'
   export GEMINI_API_KEY='your-Google-AI-Studio-key'
   ```

   On Windows PowerShell, use `$env:FLASK_SECRET_KEY="..."` and `$env:GEMINI_API_KEY="..."`. Never commit real secrets.

4. Configure private access before creating accounts:

   ```bash
   export ACCESS_MODE=allowlist
   export ALLOWED_USERS='your_username'
   ```

   `ACCESS_MODE` defaults to `closed`, which denies both login and registration until you deliberately configure access. In `allowlist` mode only comma-separated names in `ALLOWED_USERS` can sign in or register. `open` permits public registration and should only be used intentionally. Existing database accounts are also subject to the selected access mode.

5. Select a model ID currently available to your Google AI Studio project, then start the app:

   ```bash
   export GEMINI_MODEL='gemini-2.5-flash'
   # For local HTTP only, set COOKIE_SECURE=false. Keep it true behind HTTPS.
   export COOKIE_SECURE=false
   python app_Version2.py
   ```

   In a production deployment, use HTTPS, keep `COOKIE_SECURE=true`, and use a process manager/WSGI server rather than Flask's development server.

## Configuration

| Variable | Purpose | Default |
| --- | --- | --- |
| `FLASK_SECRET_KEY` | Persistent signing key for Flask sessions; required | — |
| `GEMINI_API_KEY` | Gemini API credential; required for chat requests | — |
| `GEMINI_MODEL` | Model ID supported by your Gemini API project | `gemini-2.5-flash` |
| `ACCESS_MODE` | `closed`, `allowlist`, or `open` account policy | `closed` |
| `ALLOWED_USERS` | Comma-separated usernames allowed in allowlist mode | empty |
| `DATABASE_PATH` | SQLite database file | `absolute_zero.db` |
| `COOKIE_SECURE` | Require HTTPS for session cookies | `true` |
| `MODEL_TIMEOUT_MS` | Provider request timeout in milliseconds | `30000` |
| `MAX_HISTORY_MESSAGES` | Recent messages sent as chat context; archive remains stored | `40` |
| `MAX_MESSAGE_LENGTH` | Maximum user prompt length | `12000` |
| `MAX_OUTPUT_TOKENS` | Maximum generated response tokens | `2048` |
| `SESSION_DAYS` | Session lifetime | `14` |

The chat archive is retained in SQLite, while each request sends only the configured most recent messages to the model to bound latency and context usage. Gemini failures are logged server-side and returned as safe, user-friendly errors. The model is configurable because supported model IDs and availability can change; verify the ID in Google's current Gemini API documentation before deployment.
