# Executive Meeting Booking — backend PoC

> **How it all works** (request flow, DynamoDB design, concepts, security, deploying to AWS):
> see [`docs/README.md`](docs/README.md).

A user enters a meeting topic, then:
1. A local LLM (Ollama) semantically picks the relevant executives from DynamoDB. The user never sees themselves in the list.
2. The user picks an executive.
3. They pick a free date, then a free time, both from that executive's Google Calendar.
4. The booking is created on the executive's Google Calendar.

Frontend contract: [API.md](API.md).

## Architecture
```
frontend ──HTTP──> FastAPI (local) ──> DynamoDB  MeetingBooking-Executives / -Bookings (ap-south-1)
                        │        └──> Google Calendar API (service account; calendars shared with it)
                        └──> Ollama: nomic-embed-text (recall) + qwen2.5:7b (judge), phi3:mini fallback
```
How topic matching works:
1. Remove the caller from the candidates.
2. Embedding similarity picks up to 8 candidates.
3. The LLM judges relevance and writes a one-line reason for each, choosing only from the ids it was given.
4. If the LLM fails, use the embedding ranking alone. If nothing matches, return all executives with the fixed "No Executives…" message.

How booking works:
1. Validate the time: working hours, weekday, at least 60 min notice.
2. Re-check free/busy.
3. Write the booking to DynamoDB with a conditional put, so the same slot can't be booked twice.
4. Create the Google event. If that fails, roll the DynamoDB row back.

## Setup (Windows)
```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
aws login                      # default profile = IAM user vineet_123, temporary credentials
ollama pull nomic-embed-text; ollama pull qwen2.5:7b
copy .env.example .env         # then set GOOGLE_SA_KEY_PATH, COGNITO_* (or DEV_AUTH=true for local tests)
.venv\Scripts\python -m scripts.create_tables
.venv\Scripts\python -m scripts.seed_executives   # edit seed/executives.json first
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```
To run on the LAN for the frontend teammate, add `--host 0.0.0.0` and add their origin to `ALLOWED_ORIGINS`.

**Google Calendar.** Each executive's calendar must be shared with the service account's email, with
"Make changes to events". Public calendars alone are not enough: they can be read, but nobody can
create events on them. To use real executives' calendars later, use Workspace domain-wide delegation;
attendees and invitations can then be added.

## Test
```powershell
.venv\Scripts\python -m pytest tests -q          # no network: moto + fakes
.venv\Scripts\ruff check .
.venv\Scripts\python -m scripts.eval_matcher      # matching quality against live Ollama
```

## Known PoC limits
- The double-booking guard is an exact-start-time conditional write plus a free/busy re-check. Two
  *overlapping* bookings with different start times that arrive at the same instant could both
  succeed. Fixing that needs a per-executive lock item (a DynamoDB transaction).
- There are no attendee invites (service account without delegation), so the user's email goes in the event description.
- The executive list is scanned and cached for 60 s, which is fine for dozens of executives.
- The server runs locally because Ollama is local.
