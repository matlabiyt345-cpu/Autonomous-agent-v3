"""Telegram progress messages.

The bot token lives in the request URL, so errors are logged by exception
type only. Never print str(exc) here: it can contain the full URL.
"""
from __future__ import annotations

import os
import sys
import urllib.parse
import urllib.request
from typing import Mapping, Optional

from agent.security import redact

MAX_CHARS = 4000


def send_message(text: str, env: Optional[Mapping[str, str]] = None) -> bool:
    source = os.environ if env is None else env
    token = (source.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (source.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        return False

    body = redact(text, source).strip()[:MAX_CHARS] or "(empty message)"
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": body}).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return 200 <= response.status < 300
    except Exception as exc:  # noqa: BLE001 - we only report the type, never the URL
        print(f"Telegram send failed ({type(exc).__name__})", file=sys.stderr)
        return False
