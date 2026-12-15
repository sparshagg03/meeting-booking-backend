---
name: run-backend
description: Start the meeting-booking FastAPI backend locally and smoke-test it. Use when asked to run, start, restart or check the backend/API, or before manual end-to-end testing.
---
Run from the repo root, in this order. Stop and report at the first failure.

1. AWS session: `aws sts get-caller-identity`. Expect `arn:aws:iam::228107396572:user/vineet_123`.
   If it fails with an expired/token error, ask the user to run `! aws login` (interactive; you can't).
2. Ollama: `ollama list` must include `nomic-embed-text` and `qwen2.5:7b` (fallback `phi3:mini`).
   If one is missing, `ollama pull <model>` in the background (slow network: it resumes on retry).
3. Start the server in the background (run_in_background):
   `.venv\Scripts\python -m uvicorn app.main:app --port 8000`
   Wait for "Application startup complete" in its output file.
4. Smoke test: `curl -s localhost:8000/health`. Expect `"status":"ok"`, aws ok, all ollama flags true.
   If DEV_AUTH is on (see the startup warning), also:
   `curl -s -X POST localhost:8000/executives/search -H "X-Dev-Email: tester@example.com" -H "Content-Type: application/json" -d "{\"topic\":\"cloud cost overruns\"}"`
5. Report the URL (http://localhost:8000, docs at /docs) and the task id, so it can be stopped later.
Never read .env or the key file to debug; ask the user instead.
