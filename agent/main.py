"""Autonomous coding agent (Claude-Code-style loop) for GitHub Actions.

Env: TASK_PROMPT (required), LLM_MODE (auto|deepseek|gemini|groq|fast|strong), AGENT_GIT_MODE (pr|none),
     AGENT_MAX_STEPS, AGENT_TIME_BUDGET_MIN, plus provider keys (see agent/llm.py).
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import re
import sys
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent import context as C
from agent.llm import LLMError, Pool
from agent.state import State
from agent.tools import REGISTRY, validate_call
from agent.tools import files as F
from agent.tools.telegram_notify import request_approval, send_media_or_link, send_message

MEMORY_FILE = Path("agent_memory.json")
MAX_STEPS = int(os.environ.get("AGENT_MAX_STEPS", "60") or 60)
MAX_CONSEC_FAIL = 6
MAX_BATCH = 6


# ------------------------------------------------------------------ memory
def load_memory() -> Dict[str, Any]:
    try:
        data = json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("lessons", [])
            data.setdefault("runs", [])
            data.setdefault("version", 1)
            return data
    except Exception:
        pass
    return {"version": 1, "lessons": [], "runs": []}


def save_memory(memory: Dict[str, Any]) -> None:
    memory["lessons"] = memory.get("lessons", [])[-25:]
    memory["runs"] = memory.get("runs", [])[-15:]
    tmp = MEMORY_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(memory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(MEMORY_FILE)


def record_run(memory: Dict[str, Any], task: str, status: str, summary: str, lesson: str = "") -> None:
    memory.setdefault("runs", []).append({"timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                          "task": task[:160], "status": status, "summary": summary[:280]})
    clean = lesson.strip()[:220]
    if clean and clean not in memory.setdefault("lessons", []):
        memory["lessons"].append(clean)


# ------------------------------------------------------------------ decisions
def validate_decision(obj: Dict[str, Any]) -> Optional[str]:
    if "calls" in obj:
        calls = obj["calls"]
        if not isinstance(calls, list) or not 1 <= len(calls) <= MAX_BATCH:
            return f"'calls' must be a list of 1-{MAX_BATCH} items"
        for c in calls:
            if not isinstance(c, dict) or c.get("tool") not in REGISTRY:
                return f"unknown tool in calls: {c.get('tool') if isinstance(c, dict) else c!r}"
            if not REGISTRY[c["tool"]].read_only:
                return f"'{c['tool']}' is not read-only and cannot be batched; call it alone"
        return None
    tool = obj.get("tool")
    if not isinstance(tool, str) or (tool not in REGISTRY and tool not in ("done", "fail")):
        return f"unknown tool {tool!r}. Valid: {', '.join(sorted(REGISTRY))}, done, fail"
    if tool in ("done", "fail") and not isinstance(obj.get("args") or {}, dict):
        return "'args' must be an object"
    return None


def run_one(st: State, name: str, args: Any) -> Dict[str, Any]:
    clean, err = validate_call(name, args)
    if err:
        return {"ok": False, "error": err}
    try:
        return REGISTRY[name].fn(st, **clean)
    except TypeError as exc:
        return {"ok": False, "error": f"bad arguments for {name}: {exc}"}
    except Exception as exc:  # tools should not raise, but never crash the loop
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def sig(name: str, args: Any) -> str:
    return hashlib.md5((name + json.dumps(args, sort_keys=True, default=str)).encode()).hexdigest()[:10]


def write_step_summary(status: str, summary: str, st: State, pool: Pool) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"## Agent {status}\n\n{summary}\n\n**Files changed:** {', '.join(sorted(st.changed)) or 'none'}\n\n"
                     f"**LLM usage:** {pool.usage_report()}\n")
    except OSError:
        pass


# ------------------------------------------------------------------ main loop
def main() -> int:
    task = os.environ.get("TASK_PROMPT", "").strip()
    if not task:
        print("ERROR: TASK_PROMPT is empty.", file=sys.stderr)
        return 1
    mode = os.environ.get("LLM_MODE", "auto").strip().lower()
    git_mode = os.environ.get("AGENT_GIT_MODE", "pr").strip().lower()
    git_mode = git_mode if git_mode in ("pr", "none") else "pr"
    deadline = time.time() + float(os.environ.get("AGENT_TIME_BUDGET_MIN", "40") or 40) * 60

    memory = load_memory()
    pool = Pool(mode=mode)
    st = State(task=task, approval=request_approval, notify=send_message)
    print(f"Providers: {pool.providers_present() or 'NONE'} | mode={mode} | git={git_mode}")
    if not pool.keys:
        msg = "No usable API key. Set DEEPSEEK_API_KEY / GEMINI_API_KEY / GROQ_API_KEY (or API_KEYS)."
        print("ERROR: " + msg, file=sys.stderr)
        send_message("Agent failed: " + msg)
        return 1

    system = C.system_prompt(git_mode)
    first = C.first_message(task, memory.get("lessons", []), C.repo_instructions(F.REPO_ROOT))
    send_message(f"Agent started ({', '.join(pool.providers_present())})\nTask: {task[:300]}")

    history: List[Dict[str, Any]] = []
    recent_sigs: deque = deque(maxlen=6)
    consec_fail = 0
    llm_fail = 0
    hint = ""
    nudges = {"verify": False, "git": False}
    status, summary, lesson = "failed", "Step limit reached without completion.", ""
    output_path = ""

    for step in range(1, MAX_STEPS + 1):
        st.step = step
        if time.time() > deadline:
            summary = "Time budget exhausted."
            break
        alive = [k for k in pool.keys if not k.disabled]
        budget = max(12000, min(int(os.environ.get("CONTEXT_CHARS", "56000")),
                                (max((k.max_chars for k in alive), default=60000)) - len(system) - 5000))
        msgs = C.build_messages(first, history, st, budget, hint)
        hint = ""
        tier = "strong" if consec_fail >= 2 else "fast"
        t0 = time.time()
        try:
            decision = pool.complete_json(system, msgs, tier=tier, validate=validate_decision)
            llm_fail = 0
        except LLMError as exc:
            llm_fail += 1
            print(f"[step {step}] LLM failure ({llm_fail}/2): {exc}", file=sys.stderr)
            if llm_fail >= 2:
                summary = f"LLM providers unavailable: {str(exc)[:200]}"
                break
            continue

        raw = json.dumps(decision, ensure_ascii=False)
        thought = str(decision.get("thought", "")).strip()[:200]
        history.append({"role": "assistant", "kind": "assistant", "content": raw, "compact": C.compact_assistant(raw)})

        # ---- terminal decisions
        if decision.get("tool") == "fail":
            summary = str((decision.get("args") or {}).get("reason", "unspecified blocker"))[:500]
            print(f"[step {step}] FAIL: {summary}")
            break
        if decision.get("tool") == "done":
            args = decision.get("args") or {}
            if st.dirty_since_verify and not nudges["verify"]:
                nudges["verify"] = True
                res = {"ok": False, "error": "Files changed since the last passing verify. Run `verify` (and the task-specific "
                       "run/test) now, fix any failure, then call done again."}
            elif (git_mode == "pr" and any(not p.startswith(("outputs/", "agent_memory")) for p in st.changed)
                  and not st.extra.get("committed") and not nudges["git"]):
                nudges["git"] = True
                res = {"ok": False, "error": "Git mode is pr and source files changed but nothing was committed. "
                       "git_branch -> git_commit -> git_push -> git_pr, or call done again if a PR is clearly not wanted."}
            else:
                status = "success"
                summary = str(args.get("summary", "Task completed."))[:1500]
                lesson = str(args.get("lesson", ""))
                output_path = str(args.get("output_path", "") or "")
                print(f"[step {step}] DONE: {summary[:200]}")
                break
            history.append({"role": "user", "kind": "result", "content": C.fmt_result("done", res)})
            continue

        # ---- tool execution (single or read-only batch)
        calls = decision.get("calls") or [{"tool": decision["tool"], "args": decision.get("args")}]
        names = ",".join(c["tool"] for c in calls)
        print(f"[step {step}/{MAX_STEPS}] ({time.time() - t0:.1f}s llm, {tier}) {names} :: {thought}")
        if len(calls) == 1:
            results = [run_one(st, calls[0]["tool"], calls[0].get("args"))]
        else:
            with cf.ThreadPoolExecutor(max_workers=len(calls)) as ex:
                results = list(ex.map(lambda c: run_one(st, c["tool"], c.get("args")), calls))

        ok_all = all(r.get("ok", False) for r in results)
        if calls[0]["tool"] == "git_commit" and results[0].get("ok"):
            st.extra["committed"] = True
        parts = [C.fmt_result(c["tool"], r, 7000 if len(calls) == 1 else 3500) for c, r in zip(calls, results)]
        history.append({"role": "user", "kind": "result", "content": "\n\n".join(parts)})
        for c, r in zip(calls, results):
            if not r.get("ok", False):
                print(f"   ! {c['tool']} failed: {str(r.get('error') or r.get('results') or r)[:200]}")

        # ---- failure / loop tracking
        consec_fail = 0 if ok_all else consec_fail + 1
        s = sig(names, [c.get("args") for c in calls])
        recent_sigs.append((s, ok_all))
        same = sum(1 for x in list(recent_sigs)[-5:] if x[0] == s)
        if same >= 5:
            summary = "Stuck in a loop repeating the same action."
            break
        if same >= 3:
            hint = "You repeated the same action 3 times. Change approach now (re-read the file, grep elsewhere, different command)."
        if consec_fail >= MAX_CONSEC_FAIL:
            summary = f"Too many consecutive tool failures ({consec_fail})."
            break

    # ---------------------------------------------------------------- wrap up
    record_run(memory, task, status, summary, lesson or ("" if status == "success" else f"Failed: {summary[:150]}"))
    save_memory(memory)
    write_step_summary(status, summary, st, pool)
    print(f"\nLLM usage: {pool.usage_report()}")
    if status == "success":
        out = ""
        if output_path:
            try:
                target = F._safe_path(output_path)
                out = str(target) if target.exists() else ""
            except ValueError:
                out = ""
        if out:
            send_media_or_link(out, f"Done:\n{summary[:900]}")
        else:
            send_message(f"Done:\n{summary[:3500]}")
        return 0
    send_message(f"Agent failed:\n{summary[:3500]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
