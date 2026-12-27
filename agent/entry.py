"""Entry point: choose the engine, with automatic fallback.

ENGINE=auto (default)
  * ANTHROPIC_API_KEY or DEEPSEEK_API_KEY present -> real Claude Code CLI (agent/run.py; DeepSeek via its Anthropic-compatible API),
    and if that run fails and other keys exist -> the built-in multi-provider engine (agent/main.py) takes over.
  * otherwise (Gemini / Groq / API_KEYS only)     -> built-in engine.
ENGINE=claude-code | builtin forces one engine.
"""
from __future__ import annotations

import os
import re
import sys
from typing import List, Mapping, Optional

from agent.notify import send_message


def _has(env: Mapping[str, str], name: str) -> bool:
    return bool(re.sub(r"[\s,;]+", "", env.get(name) or ""))


def choose_engines(env: Optional[Mapping[str, str]] = None) -> List[str]:
    env = os.environ if env is None else env
    forced = (env.get("ENGINE") or "auto").strip().lower()
    if forced in ("builtin", "claude-code"):
        return [forced]
    claude_ok = _has(env, "ANTHROPIC_API_KEY") or _has(env, "DEEPSEEK_API_KEY")
    builtin_ok = any(_has(env, n) for n in ("DEEPSEEK_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "API_KEYS"))
    if claude_ok:
        return ["claude-code", "builtin"] if builtin_ok else ["claude-code"]
    return ["builtin"]


def main() -> int:
    engines = choose_engines()
    print(f"Engines: {' -> '.join(engines)}")
    rc = 1
    for i, engine in enumerate(engines):
        if engine == "claude-code":
            from agent import run
            rc = run.main()
        else:
            from agent import main as builtin
            rc = builtin.main()
        if rc == 0:
            return 0
        if i + 1 < len(engines):
            send_message(f"{engine} engine failed; falling back to {engines[i + 1]} engine.")
            print(f"--- {engine} failed (exit {rc}); falling back to {engines[i + 1]} ---", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
