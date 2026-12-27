"""verify: auto-detect and run the project's checks (syntax/tests/lint). Override with .agent.json {"verify": [...]}."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from . import files as F
from .registry import tool


def _has_py_files(root: Path) -> bool:
    for _d, dirs, fns in os.walk(root):
        dirs[:] = [d for d in dirs if d not in F.IGNORE_DIRS]
        if any(f.endswith(".py") for f in fns):
            return True
    return False


NOTES: List[str] = []


def detect_checks(root: Path) -> List[Tuple[str, str]]:
    NOTES.clear()
    cfg = root / ".agent.json"
    if cfg.exists():
        try:
            cmds = json.loads(cfg.read_text()).get("verify", [])
            if cmds:
                return [(c, c) for c in cmds]
        except Exception:
            pass
    checks: List[Tuple[str, str]] = []
    py = sys.executable or "python3"
    if _has_py_files(root):
        checks.append(("python syntax", f'{py} -m compileall -q -x "(node_modules|\\.git|venv|\\.venv|outputs)" .'))
        has_tests = (root / "tests").is_dir() or any(root.glob("test_*.py")) or (root / "pytest.ini").exists()
        if has_tests and subprocess.run([py, "-c", "import pytest"], capture_output=True).returncode == 0:
            checks.append(("pytest", f"{py} -m pytest -x -q -p no:cacheprovider"))
        elif has_tests:
            NOTES.append("tests exist but pytest is not installed - run `pip install pytest` (terminal) then verify again")
        elif (root / "tests_smoke.py").exists():
            checks.append(("smoke test", f"{py} tests_smoke.py"))
    pkg = root / "package.json"
    if pkg.exists():
        try:
            scripts = json.loads(pkg.read_text()).get("scripts", {})
        except Exception:
            scripts = {}
        for name in ("typecheck", "lint", "test"):
            cmd = scripts.get(name)
            if cmd and "no test specified" not in cmd:
                checks.append((f"npm {name}", f"npm run {name} --silent"))
    return checks


@tool("verify", "Run the project's checks (syntax, tests, lint) and report pass/fail. Call after edits, before done.",
      {"timeout": ("int", False, "seconds per check, default 300")})
def verify(st, timeout: int = 300) -> Dict[str, Any]:
    from .terminal import _mask_secrets, _secret_names
    checks = detect_checks(F.REPO_ROOT)
    if not checks:
        st.dirty_since_verify, st.verified_ok = False, True
        return {"ok": True, "note": "no checks detected (add .agent.json {\"verify\": [\"cmd\"]} to define them)"}
    secret = set(_secret_names())
    env = {k: v for k, v in os.environ.items() if k not in secret}
    results, all_ok = [], True
    for name, cmd in checks:
        try:
            r = subprocess.run(cmd, shell=True, cwd=F.REPO_ROOT, capture_output=True, text=True,
                               timeout=max(10, min(timeout, 900)), env=env)
            ok = r.returncode == 0
            tail = _mask_secrets((r.stdout + "\n" + r.stderr).strip())[-1500:]
        except subprocess.TimeoutExpired:
            ok, tail = False, f"timed out after {timeout}s"
        all_ok &= ok
        results.append({"check": name, "ok": ok, **({} if ok else {"output": tail})})
    st.verified_ok = all_ok
    if all_ok:
        st.dirty_since_verify = False
    out: Dict[str, Any] = {"ok": all_ok, "results": results}
    if NOTES:
        out["warnings"] = list(NOTES)
    return out
