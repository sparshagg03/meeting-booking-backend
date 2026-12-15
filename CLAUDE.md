# meeting-booking-backend: rules for Claude Code

## What this is
Local FastAPI backend (Python 3.12) for an executive meeting-booking PoC. Frontend is a teammate's;
the contract is API.md (keep it in sync with app/schemas.py and the routers).
- DynamoDB tables `MeetingBooking-Executives`, `MeetingBooking-Bookings` (ap-south-1, account 228107396572).
- Google Calendar via a service account (calendars shared with it, "Make changes to events").
- Ollama local: `nomic-embed-text` (embeddings), `qwen2.5:7b` (chat), `phi3:mini` (fallback).

## Rules
- AWS: default profile only (IAM user vineet_123 via `aws login`, temporary creds). Never `--profile`,
  never access keys. If calls fail with expired/token errors, stop and ask the user to run `aws login`.
- Never read, print, copy or commit secrets: `.env`, `secrets/`, the service-account JSON
  (path is in .env as GOOGLE_SA_KEY_PATH). A PreToolUse hook enforces this.
- Self-exclusion: the caller (token email) is removed before matching and can never book themselves
  (`app/deps.py: visible_executives, bookable_executive, is_self`). Every new executive-facing route uses these.
- Identity only from the verified Cognito ID token (`app/auth.py`). Never from body/query.
  `DEV_AUTH=true` (X-Dev-Email) is for local testing only.
- Topic matching is semantic (embeddings + LLM rerank, `app/matcher.py`); the LLM may only pick ids it
  was given. No-match message text is fixed: `NO_MATCH_MESSAGE` in app/schemas.py.
- Bookings: re-check free/busy, conditional put, then Google insert, roll back the row if Google fails.
- Errors: raise `ApiError(status, code, detail)` -> `{"error","detail"}`.
- Tests never hit the network (mock Google/Ollama; moto for DynamoDB).

## Commands (Windows)
- Run: `.venv\Scripts\python -m uvicorn app.main:app --reload --port 8000` (or the run-backend skill)
- Tests/lint: `.venv\Scripts\python -m pytest tests -q` and `.venv\Scripts\ruff check .`
- Tables/seed: `.venv\Scripts\python -m scripts.create_tables`, `.venv\Scripts\python -m scripts.seed_executives`
- Matcher quality: `.venv\Scripts\python -m scripts.eval_matcher`
Hooks (.claude/settings.json): ruff on every .py edit, secret/AWS guard, tests on Stop.
