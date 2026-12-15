"""PostToolUse: ruff format + ruff check --fix on an edited .py file. Never blocks."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUFF = ROOT / ".venv" / "Scripts" / "ruff.exe"


def main() -> None:
    data = json.load(sys.stdin)
    inp = data.get("tool_input", {}) or {}
    path = inp.get("file_path") or (data.get("tool_response") or {}).get("filePath") or ""
    if not path.endswith(".py") or not Path(path).exists() or not RUFF.exists():
        return
    subprocess.run([str(RUFF), "format", "-q", path], cwd=ROOT, check=False)
    r = subprocess.run(
        [str(RUFF), "check", "--fix", "-q", path], cwd=ROOT, capture_output=True, text=True, check=False
    )
    if r.returncode != 0 and r.stdout.strip():
        # Feed remaining lint problems back to Claude without blocking.
        out = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": r.stdout[-2000:]}}
        print(json.dumps(out))


if __name__ == "__main__":
    main()
