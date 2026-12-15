"""PreToolUse guard: keep secrets unread and block risky AWS commands.

Reads the hook payload on stdin. Exit 2 + stderr message = block (shown to Claude).
"""

import json
import re
import sys

SECRET_PATH = re.compile(
    r"(^|[\\/])secrets[\\/]|(^|[\\/])\.env$|service-account[^\\/]*\.json$|calendar-demo-[^\\/]*\.json$",
    re.IGNORECASE,
)
SECRET_IN_CMD = re.compile(r"service-account[^\s\"']*\.json|calendar-demo-[^\s\"']*\.json|secrets[\\/]", re.I)
READERS = re.compile(
    r"\b(cat|type|head|tail|less|more|Get-Content|gc|sed|awk|grep|Select-String|cp|copy)\b", re.I
)
RISKY_AWS = [
    (
        re.compile(r"\baws\b.*--profile", re.I),
        "Use the default profile (vineet_123 via `aws login`); no --profile.",
    ),
    (re.compile(r"\bdelete-table\b", re.I), "Deleting DynamoDB tables is blocked; ask the user."),
    (re.compile(r"\baws\s+iam\b", re.I), "IAM changes are blocked; ask the user."),
]


def block(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(2)


def main() -> None:
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    inp = data.get("tool_input", {}) or {}
    if tool in ("Read", "Edit", "Write"):
        path = str(inp.get("file_path", ""))
        if SECRET_PATH.search(path):
            block(f"Blocked: {path} holds secrets. Do not read or change it with tools.")
    elif tool in ("Bash", "PowerShell"):
        cmd = str(inp.get("command", ""))
        for pattern, msg in RISKY_AWS:
            if pattern.search(cmd):
                block(f"Blocked: {msg}")
        if SECRET_IN_CMD.search(cmd) and READERS.search(cmd):
            block("Blocked: this command would read a secret key file.")


if __name__ == "__main__":
    main()
