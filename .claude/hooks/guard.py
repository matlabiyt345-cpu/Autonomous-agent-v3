#!/usr/bin/env python3
"""Claude Code PreToolUse guard.

Exit 0 allows the tool call. Exit 2 blocks it, and stderr is shown to Claude.
Malformed input is blocked (fail closed).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Optional, Tuple

SECRET_NAMES = (
    r"(ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|DEEPSEEK_API_KEY|API_KEYS|GH_PAT|GEMINI_API_KEY|GROQ_API_KEY"
    r"|TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID|GITHUB_TOKEN|CLOUDFLARE_URL)"
)

BASH_RULES = [
    (re.compile(r"(^|[;&|(]\s*)(sudo|su)(\s|$)"), "sudo/su is not allowed"),
    (re.compile(r"(^|[;&|(]\s*)(env|printenv)(\s|$)"), "printing the environment is not allowed"),
    (re.compile(r"\bexport\s+-p\b"), "printing exported variables is not allowed"),
    (re.compile(r"/proc/[^\s/]*/environ"), "reading process environments is not allowed"),
    (re.compile(r"\bos\.environ\b|\bos\.getenv\b|\bprocess\.env\b|\bENVIRON\b"), "reading environment variables from code is not allowed"),
    (re.compile(r"\$\{?" + SECRET_NAMES), "secret variables must not be used in commands"),
    (re.compile(r"\b" + SECRET_NAMES + r"\b"), "secret names must not appear in commands"),
    (re.compile(r"(^|[\s;&|/'\"])\.env([.\s'\"]|$)"), "reading .env files is not allowed"),
    (re.compile(r"\b(mkfs|shutdown|reboot|poweroff|halt)\b"), "system power and format commands are not allowed"),
    (re.compile(r"\bdd\s+if="), "raw disk writes are not allowed"),
    (re.compile(r":\(\)\s*\{\s*:\|:&\s*\};:"), "fork bombs are not allowed"),
    (re.compile(r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(sh|bash|zsh)\b"), "piping downloads into a shell is not allowed"),
    (re.compile(r"\bgit\s+push\b.*\s(--force|-f)\b"), "force pushes are not allowed"),
    (re.compile(r"\bchmod\s+-R\s+777\s+/"), "recursive chmod on root is not allowed"),
]

PROTECTED_BASH_HINT = re.compile(r"\.github/workflows|\.claude/(hooks|settings)")
WRITE_HINT = re.compile(r">|\btee\b|\bsed\s+-i|\bperl\s+-i|\bmv\b|\bcp\b|\brm\b|\bcat\s*<<")
RM_PROTECTED = {"/", "~", "*", ".", "..", "$HOME", "~/", "/*"}
SENSITIVE_NAMES = {"id_rsa", "id_ed25519", "credentials.json", "secrets.json"}
WRITE_TOOLS = ("Write", "Edit", "MultiEdit")


def _is_sensitive_name(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered == ".env"
        or lowered.startswith(".env.")
        or lowered in SENSITIVE_NAMES
        or lowered.endswith((".pem", ".key"))
    )


def _rm_violation(segment: str) -> Optional[str]:
    try:
        tokens = shlex.split(segment)
    except ValueError:
        return "command could not be parsed safely"
    if not tokens or tokens[0] != "rm":
        return None
    args = tokens[1:]
    recursive = any(
        arg == "--recursive"
        or (arg.startswith("-") and not arg.startswith("--") and ("r" in arg or "R" in arg))
        for arg in args
    )
    if not recursive:
        return None
    for arg in args:
        if arg.startswith("-"):
            continue
        if arg in RM_PROTECTED or arg.startswith(("/", "~", "$")):
            return "recursive delete of an absolute, home or wildcard path is not allowed"
    return None


def check_bash(command: str) -> Tuple[int, str]:
    if not command.strip():
        return 2, "empty command"
    for pattern, message in BASH_RULES:
        if pattern.search(command):
            return 2, message
    if PROTECTED_BASH_HINT.search(command) and WRITE_HINT.search(command):
        return 2, "changing workflow or guard files through Bash is not allowed"
    for segment in re.split(r"[;&|\n]", command):
        violation = _rm_violation(segment)
        if violation:
            return 2, violation
    return 0, ""


def check_path(raw_path: str, project: Path) -> Tuple[int, str]:
    if not raw_path.strip():
        return 2, "empty file path"
    root = project.resolve()
    candidate = Path(raw_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve()
        rel = resolved.relative_to(root)
    except (OSError, ValueError):
        return 2, "writes outside the project are not allowed"

    parts = rel.parts
    if not parts:
        return 2, "the project root itself cannot be written"
    if parts[0] == ".git":
        return 2, "the .git directory is protected"
    if parts[:2] == (".github", "workflows"):
        return 2, "workflow files can only be changed by a person"
    if parts[:2] == (".claude", "hooks") or rel.as_posix() == ".claude/settings.json":
        return 2, "the agent guard files are protected"
    if _is_sensitive_name(resolved.name):
        return 2, "secret or environment files are protected"
    return 0, ""


def decide(payload: Any, project: Path) -> Tuple[int, str]:
    if not isinstance(payload, dict):
        return 2, "malformed hook input"
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return 2, "malformed tool input"

    if tool == "Bash":
        return check_bash(str(tool_input.get("command", "")))
    if tool in WRITE_TOOLS:
        raw = tool_input.get("file_path")
        if not isinstance(raw, str):
            return 2, "missing file_path"
        return check_path(raw, project)
    if tool == "Read":
        raw = tool_input.get("file_path")
        if isinstance(raw, str) and _is_sensitive_name(Path(raw).name):
            return 2, "secret or environment files are protected"
    return 0, ""


def main(stdin: Any = None) -> int:
    raw = (stdin or sys.stdin).read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        print("Blocked by guard: malformed hook input", file=sys.stderr)
        return 2

    project_env = os.environ.get("CLAUDE_PROJECT_DIR")
    project_dir = project_env or (payload.get("cwd") if isinstance(payload, dict) else None) or os.getcwd()
    code, message = decide(payload, Path(project_dir))
    if code:
        print(f"Blocked by guard: {message}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
