---
name: seed-data
description: Create the DynamoDB tables and (re)seed executives with embeddings for the meeting-booking backend. Use after changing seed/executives.json, an executive profile, or the embedding model.
---
1. `.venv\Scripts\python -m scripts.create_tables` (idempotent; never deletes).
2. Make sure Ollama is running with `nomic-embed-text` (`ollama list`).
3. `.venv\Scripts\python -m scripts.seed_executives` — upserts every executive in seed/executives.json,
   computes profile embeddings, and checks that the service account can read each calendarId.
   A "calendar_not_accessible" line means the calendar isn't shared with the service account
   ("Make changes to events"): tell the user which one; don't try to fix sharing yourself.
4. If the server is running, its executive cache expires within 60 s; no restart needed.
5. Optionally run `.venv\Scripts\python -m scripts.eval_matcher` to confirm matching quality.
