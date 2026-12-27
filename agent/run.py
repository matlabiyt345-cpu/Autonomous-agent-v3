"""Run one autonomous task with Claude Code in headless mode and report it.

Environment:
  TASK_PROMPT          required, the task for the agent
  ANTHROPIC_API_KEY    Claude models (passed only to the Claude Code process), OR
  DEEPSEEK_API_KEY     DeepSeek models through DeepSeek's Anthropic-compatible endpoint
                       (https://api.deepseek.com/anthropic) - used when no ANTHROPIC_API_KEY is set
  CLAUDE_MODEL         sonnet|opus|haiku (Claude) - for DeepSeek: opus/strong -> deepseek-v4-pro, else deepseek-flash
  DEEPSEEK_CC_MODEL    optional exact DeepSeek model name override
  CLAUDE_MODEL         optional, default "sonnet"
  MAX_BUDGET_USD       optional, default "2.00" (hard spend cap per run)
  TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID   optional, progress messages
  CLAUDE_BIN           optional, path to the claude executable
  MEMORY_FILE          optional, default "memory.md"
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from agent import memory
from agent.notify import send_message
from agent.security import redact

ALLOWED_TOOLS = "Read,Write,Edit,MultiEdit,Glob,Grep,LS,Bash"
DISALLOWED_TOOLS = "Read(./.env),Read(./.env.*),Bash(sudo:*)"
SYSTEM_PROMPT = (
    "You are an autonomous agent running in CI. No human can answer questions during this run. "
    "Make reasonable decisions, keep changes minimal, run `python -m pytest -q` before finishing, "
    "and follow CLAUDE.md and memory.md."
)
DEFAULT_MODEL = "sonnet"
DEFAULT_BUDGET = "2.00"
TIMEOUT_SECONDS = 1500


def resolve_timeout_seconds(source: Mapping[str, str]) -> int:
    """Resolve agent execution timeout from env while keeping 1500s default for existing callers."""
    raw = (source.get("AGENT_TIMEOUT_SECONDS") or source.get("OPERATOR_TIMEOUT") or "").strip()
    if not raw:
        return TIMEOUT_SECONDS
    try:
        val = int(float(raw))
    except ValueError:
        return TIMEOUT_SECONDS
    return max(60, min(val, 21300))  # 1m min, 5h55m max (fits 360m GitHub Actions runner)
ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "USER", "TMPDIR")
DEEPSEEK_ANTHROPIC_URL = "https://api.deepseek.com/anthropic"
DEEPSEEK_FAST, DEEPSEEK_STRONG = "deepseek-flash", "deepseek-v4-pro"


def _first_key(value: Optional[str]) -> str:
    parts = [p for p in re.split(r"[,\s;]+", value or "") if p]
    return parts[0] if parts else ""


def resolve_provider(source: Mapping[str, str]) -> Optional[Dict[str, Any]]:
    """Pick the credentials Claude Code will use: Anthropic key first, else DeepSeek's Anthropic-compatible API."""
    wanted = (source.get("CLAUDE_MODEL") or source.get("LLM_MODE") or "").strip().lower()
    anthropic = (source.get("ANTHROPIC_API_KEY") or "").strip()
    if anthropic:
        model = {"strong": "opus", "fast": "haiku"}.get(wanted, wanted if wanted in ("sonnet", "opus", "haiku") else DEFAULT_MODEL)
        return {"name": "anthropic", "model": model, "budget": True, "env": {"ANTHROPIC_API_KEY": anthropic}}
    deepseek = _first_key(source.get("DEEPSEEK_API_KEY"))
    if deepseek:
        model = (source.get("DEEPSEEK_CC_MODEL") or "").strip() or (
            DEEPSEEK_STRONG if wanted in ("opus", "strong") else DEEPSEEK_FAST)
        return {"name": "deepseek", "model": model, "budget": False, "env": {
            "ANTHROPIC_BASE_URL": DEEPSEEK_ANTHROPIC_URL, "ANTHROPIC_AUTH_TOKEN": deepseek,
            "ANTHROPIC_MODEL": model, "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model, "ANTHROPIC_DEFAULT_HAIKU_MODEL": DEEPSEEK_FAST,
            "CLAUDE_CODE_SUBAGENT_MODEL": DEEPSEEK_FAST,
            "CLAUDE_CODE_EFFORT_LEVEL": (source.get("CLAUDE_CODE_EFFORT_LEVEL") or "high"),
        }}
    return None


def build_command(
    task: str,
    model: str = DEFAULT_MODEL,
    budget: Optional[str] = DEFAULT_BUDGET,
    claude_bin: str = "claude",
) -> List[str]:
    """Argument list for `claude -p`. No shell is involved, so the task is never interpreted.
    budget=None omits --max-budget-usd (cost tracking is meaningless for non-Claude models; the timeout caps the run)."""
    return [
        claude_bin, "-p",
        "--output-format", "json",
        "--model", model,
        *(["--max-budget-usd", str(budget)] if budget else []),
        "--permission-mode", "acceptEdits",
        "--allowedTools", ALLOWED_TOOLS,
        "--disallowedTools", DISALLOWED_TOOLS,
        "--append-system-prompt", SYSTEM_PROMPT,
        "--no-session-persistence",
        "--", task,
    ]


def _to_float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def parse_result(stdout: str) -> Dict[str, Any]:
    """Interpret `claude --output-format json` output. Never raises."""
    text = (stdout or "").strip()
    if not text:
        return {"ok": False, "text": "", "cost": 0.0, "turns": 0}
    try:
        data: Any = json.loads(text)
    except json.JSONDecodeError:
        return {"ok": False, "text": text[-1500:], "cost": 0.0, "turns": 0}

    if isinstance(data, list):
        results = [item for item in data if isinstance(item, dict) and item.get("type") == "result"]
        data = results[-1] if results else {}
    if not isinstance(data, dict):
        data = {}

    is_error = bool(data.get("is_error")) or str(data.get("subtype", "success")) != "success"
    cost = data.get("total_cost_usd", data.get("cost_usd", 0))
    return {
        "ok": bool(data) and not is_error,
        "text": str(data.get("result") or "")[:1500],
        "cost": _to_float(cost),
        "turns": _to_int(data.get("num_turns")),
    }


def main(
    env: Optional[Mapping[str, str]] = None,
    cwd: Optional[Path] = None,
) -> int:
    source: Dict[str, str] = dict(os.environ if env is None else env)
    task = (source.get("TASK_PROMPT") or "").strip()
    if not task:
        print("TASK_PROMPT is empty.", file=sys.stderr)
        return 1

    provider = resolve_provider(source)
    if provider is None:
        send_message("Agent not started: set the ANTHROPIC_API_KEY or DEEPSEEK_API_KEY secret.", source)
        print("ANTHROPIC_API_KEY / DEEPSEEK_API_KEY is missing.", file=sys.stderr)
        return 1

    model = provider["model"]
    budget = ((source.get("MAX_BUDGET_USD") or "").strip() or DEFAULT_BUDGET) if provider["budget"] else None
    claude_bin = (source.get("CLAUDE_BIN") or "claude").strip()
    memory_path = Path(source.get("MEMORY_FILE") or "memory.md")
    workdir = cwd or Path.cwd()
    timeout_seconds = resolve_timeout_seconds(source)

    run_env = {key: source[key] for key in ENV_KEEP if key in source}
    run_env.update(provider["env"])
    run_env["DISABLE_AUTOUPDATER"] = "1"

    send_message(f"Agent started ({provider['name']}: {model})\nTask: {task[:300]}", source)

    turns = 0
    cost = 0.0
    try:
        proc = subprocess.run(
            build_command(task, model, budget, claude_bin),
            cwd=str(workdir),
            env=run_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        parsed = parse_result(proc.stdout)
        turns, cost = parsed["turns"], parsed["cost"]
        ok = proc.returncode == 0 and parsed["ok"]
        detail = parsed["text"] or (proc.stderr or "").strip()[-800:] or "No details returned."
    except subprocess.TimeoutExpired:
        ok = False
        detail = f"Timed out after {timeout_seconds} seconds."
    except OSError as exc:
        ok = False
        detail = f"Could not start Claude Code ({type(exc).__name__})."

    detail = redact(detail, source)
    status = "success" if ok else "failed"
    memory.add_run(memory_path, task, status, detail)
    send_message(
        f"Agent {status}\n{detail[:3000]}\nTurns: {turns} | Cost: ${cost:.2f}",
        source,
    )
    print(detail)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
