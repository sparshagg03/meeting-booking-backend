"""Stop: run the unit tests; if red, send Claude back once with the failures."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / ".venv" / "Scripts" / "python.exe"


def main() -> None:
    data = json.load(sys.stdin)
    if data.get("stop_hook_active") or not PY.exists():
        return  # already continued once because of this hook: don't loop
    r = subprocess.run(
        [str(PY), "-m", "pytest", "tests", "-q", "-x", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=170,
        check=False,
    )
    if r.returncode not in (0, 5):  # 5 = no tests collected
        print(json.dumps({"decision": "block", "reason": "Unit tests are failing:\n" + r.stdout[-3000:]}))


if __name__ == "__main__":
    main()
