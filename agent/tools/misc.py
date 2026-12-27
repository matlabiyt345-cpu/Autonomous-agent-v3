from __future__ import annotations

import re
from typing import Any, Dict, List

from . import files as F
from .registry import tool
from .terminal import run_command

MUTATING = re.compile(r"(>|\bsed\s+-i|\b(mv|cp|rm|touch|tee|patch|chmod|truncate)\b|\bgit\s+(checkout|apply|restore|reset|merge|rebase|stash|pull)\b)")


@tool("terminal", "Run a shell command in the repo root (secrets are stripped from the environment). "
      "Use for installs, builds, tests, running scripts.",
      {"cmd": ("str", True, ""), "timeout": ("int", False, "seconds, default 60, max 900 (installs/renders)")})
def terminal(st, cmd: str, timeout: int = 60) -> Dict[str, Any]:
    res = run_command(cmd, timeout=timeout)
    if MUTATING.search(cmd):
        st.dirty_since_verify, st.verified_ok = True, False
    return res


@tool("todo_write", "Maintain your plan. Replace the whole list; exactly one item should be in_progress. Use for any task with 3+ steps.",
      {"items": ("list", True, "[{\"text\":\"step\",\"status\":\"pending|in_progress|done\"}]")})
def todo_write(st, items: List[Dict[str, str]]) -> Dict[str, Any]:
    clean = []
    for it in items[:20]:
        if not isinstance(it, dict) or not str(it.get("text", "")).strip():
            return {"ok": False, "error": "each item needs non-empty 'text'"}
        status = str(it.get("status", "pending")).lower()
        clean.append({"text": str(it["text"])[:200], "status": status if status in ("pending", "in_progress", "done") else "pending"})
    st.todos = clean
    return {"ok": True, "count": len(clean)}


@tool("notify", "Send a short progress message to the user's Telegram.", {"message": ("str", True, "")})
def notify(st, message: str) -> Dict[str, Any]:
    if st.notify:
        st.notify(message[:3500])
    return {"ok": True}


@tool("send_file", "Send a file (video/image/doc) to the user's Telegram (<=50MB) or return a link.",
      {"path": ("str", True, ""), "caption": ("str", False, "")})
def send_file(st, path: str, caption: str = "") -> Dict[str, Any]:
    from .telegram_notify import send_media_or_link
    target = F._safe_path(path)
    if not target.exists():
        return {"ok": False, "error": f"File not found: {path}"}
    return {"ok": bool(send_media_or_link(str(target), caption or target.name))}


@tool("visual_check", "Inspect frames of an image/video with Gemini vision for visual bugs.",
      {"media_path": ("str", True, ""), "prompt": ("str", False, ""), "frame_count": ("int", False, "default 3")})
def visual_check(st, media_path: str, prompt: str = "", frame_count: int = 3) -> Dict[str, Any]:
    from .visual_check import verify_visual
    kw: Dict[str, Any] = {"frame_count": max(1, min(frame_count, 6))}
    if prompt:
        kw["prompt"] = prompt
    return verify_visual(str(F._safe_path(media_path)), **kw)
