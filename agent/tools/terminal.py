import os
import re
import signal
import subprocess
from typing import Any, Dict, List

TIMEOUT_SECONDS = 60
MAX_TIMEOUT_SECONDS = 900  # npm install / video renders need more than 60s
MAX_LOG_LINES = 80

SECRET_NAME_RE = re.compile(r"(API_KEYS?|_KEY|_TOKEN|_SECRET|_PAT|PASSWORD|CLOUDFLARE_URL|TELEGRAM_CHAT_ID)$", re.I)


def _secret_names() -> List[str]:
    return [k for k in os.environ if SECRET_NAME_RE.search(k)]


# kept for backwards compatibility with older imports
SECRET_ENV_KEYS = tuple(_secret_names())

BLOCKED_PATTERNS: List[re.Pattern] = [
    # command-position only, so "--env-file", "venv", "NODE_ENV=" are not false positives
    re.compile(r"(^|[;&|(]\s*)(env|printenv)(\s|$)", re.IGNORECASE),
    re.compile(r"\bexport\s+-p\b", re.IGNORECASE),
    re.compile(r"\becho\s+[\"']?\$", re.IGNORECASE),
    re.compile(r"\bprintf\b.*\$", re.IGNORECASE),
    re.compile(r"(^|[\s/])\.env(\b|\.)", re.IGNORECASE),
    re.compile(r"/proc/[^/\s]+/environ", re.IGNORECASE),
    re.compile(r"os\.environ", re.IGNORECASE),
    re.compile(r"\b[A-Z0-9_]*(API_KEYS?|_TOKEN|_SECRET|_PAT)\b|\b(TELEGRAM_CHAT_ID|CLOUDFLARE_URL)\b"),
    # Block rm -rf /, rm -r -f /, rm --recursive --force /, and variants targeting root
    re.compile(r"\brm\b[^;&|\n]*\s+(-[a-zA-Z]*r[a-zA-Z]*|--recursive)\b[^;&|\n]*\s+/(\s|$|\*|;|&|\|)", re.IGNORECASE),
    re.compile(r"\b(mkfs|shutdown|reboot|poweroff)\b", re.IGNORECASE),
    re.compile(r":\(\)\s*\{\s*:\|:&\s*\}\s*;:"),
]


def _decode(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return str(val)


def _truncate_last_lines(text: str, max_lines: int = MAX_LOG_LINES) -> str:
    if not text:
        return ""
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text
    omitted = len(lines) - max_lines
    return f"... [{omitted} earlier lines omitted] ...\n" + "\n".join(lines[-max_lines:])


def _mask_secrets(text: str) -> str:
    masked = text or ""
    for key in _secret_names():
        for val in re.split(r"[\s,;]+", os.environ.get(key, "")):
            if len(val) >= 6:
                masked = masked.replace(val, "[REDACTED]")
    return masked


def is_command_blocked(cmd: str) -> str:
    for pattern in BLOCKED_PATTERNS:
        if pattern.search(cmd):
            return f"Blocked by security guardrail (matched: {pattern.pattern})"
    return ""


def run_command(cmd: str, timeout: int = TIMEOUT_SECONDS) -> Dict[str, Any]:
    cmd = (cmd or "").strip()
    timeout = max(5, min(int(timeout or TIMEOUT_SECONDS), MAX_TIMEOUT_SECONDS))
    if not cmd:
        return {"ok": False, "error": "Empty command."}

    block_reason = is_command_blocked(cmd)
    if block_reason:
        return {"ok": False, "returncode": -1, "error": block_reason}

    secret = set(_secret_names())
    safe_env = {k: v for k, v in os.environ.items() if k not in secret}

    proc = None
    try:
        proc = subprocess.Popen(
            cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=safe_env,
            start_new_session=True,
        )
        stdout_raw, stderr_raw = proc.communicate(timeout=timeout)
        stdout = _truncate_last_lines(_mask_secrets(stdout_raw))
        stderr = _truncate_last_lines(_mask_secrets(stderr_raw))
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }
    except subprocess.TimeoutExpired as exc:
        if proc is not None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
            stdout_raw, stderr_raw = proc.communicate()
        else:
            stdout_raw, stderr_raw = exc.stdout, exc.stderr
        return {
            "ok": False,
            "returncode": -124,
            "error": f"Command timed out after {timeout}s.",
            "stdout": _truncate_last_lines(_mask_secrets(_decode(stdout_raw))),
            "stderr": _truncate_last_lines(_mask_secrets(_decode(stderr_raw))),
        }
    except Exception as exc:
        return {"ok": False, "returncode": -1, "error": _mask_secrets(str(exc))}
