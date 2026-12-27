"""Secret redaction for anything that leaves the runner (Telegram, logs, memory)."""
from __future__ import annotations

import os
import re
from typing import Mapping, Optional

SECRET_ENV_NAMES = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "DEEPSEEK_API_KEY",
    "API_KEYS",
    "GH_PAT",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GITHUB_TOKEN",
    "CLOUDFLARE_URL",
)

# Token shapes that may appear even when the value is not in the environment.
TOKEN_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),  # DeepSeek / OpenAI-style keys
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\b\d{6,}:[A-Za-z0-9_\-]{20,}\b"),  # Telegram bot token
    re.compile(r"(?i)\b(key|token|api_key)=[^&\s'\"]{6,}"),
]


def redact(text: Optional[str], env: Optional[Mapping[str, str]] = None) -> str:
    """Return text with every known secret value and token-shaped string masked."""
    if not text:
        return ""
    source = os.environ if env is None else env
    out = str(text)
    for name in SECRET_ENV_NAMES:
        for value in re.split(r"[\s,;]+", (source.get(name) or "").strip()):   # API_KEYS holds several
            if len(value) >= 6:
                out = out.replace(value, "[REDACTED]")
    for pattern in TOKEN_PATTERNS:
        out = pattern.sub("[REDACTED]", out)
    return out
