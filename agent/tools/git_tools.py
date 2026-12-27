"""Git + GitHub PR tools. Run in-process so GITHUB_TOKEN never enters the agent's shell."""
from __future__ import annotations

import os
import re
import subprocess
from typing import Any, Dict, List, Optional

import requests

from . import files as F
from .registry import tool

SENSITIVE_RE = re.compile(r"(^|/)(\.env(\..*)?|id_rsa|id_ed25519|secrets\.json|credentials\.json)$")


def _git(args: List[str], timeout: int = 120) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true"}
    return subprocess.run(["git", *args], cwd=F.REPO_ROOT, capture_output=True, text=True, timeout=timeout, env=env)


def _out(r: subprocess.CompletedProcess, limit: int = 6000) -> str:
    return ((r.stdout or "") + (r.stderr or "")).strip()[-limit:]


def _default_branch() -> str:
    r = _git(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    if r.returncode == 0 and "/" in r.stdout:
        return r.stdout.strip().split("/", 1)[1]
    return os.environ.get("GITHUB_BASE_REF") or os.environ.get("DEFAULT_BRANCH") or "main"


def _current_branch() -> str:
    return _git(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()


@tool("git_status", "Show branch and changed files.", read_only=True)
def git_status(st) -> Dict[str, Any]:
    r = _git(["status", "--short", "--branch"])
    return {"ok": r.returncode == 0, "output": _out(r)}


@tool("git_diff", "Show unstaged (or staged) diff, optionally for one path.",
      {"path": ("str", False, ""), "staged": ("bool", False, ""), "max_chars": ("int", False, "default 8000")}, read_only=True)
def git_diff(st, path: str = "", staged: bool = False, max_chars: int = 8000) -> Dict[str, Any]:
    args = ["diff", "--no-color", "-U2"] + (["--staged"] if staged else []) + (["--", path] if path else [])
    r = _git(args)
    text = r.stdout
    return {"ok": r.returncode == 0, "diff": text[:max_chars] + ("\n...[truncated]" if len(text) > max_chars else "") or "(no changes)"}


@tool("git_log", "Recent commits.", {"n": ("int", False, "default 10")}, read_only=True)
def git_log(st, n: int = 10) -> Dict[str, Any]:
    r = _git(["log", f"-{max(1, min(n, 50))}", "--oneline", "--decorate"])
    return {"ok": r.returncode == 0, "output": _out(r)}


@tool("git_branch", "Create and switch to a new branch (work on agent/<name>, never directly on main).",
      {"name": ("str", True, "e.g. agent/fix-login")})
def git_branch(st, name: str) -> Dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", name) or ".." in name:
        return {"ok": False, "error": "invalid branch name"}
    r = _git(["checkout", "-B", name])
    return {"ok": r.returncode == 0, "output": _out(r), "branch": name}


@tool("git_commit", "Stage and commit. Without `paths`, stages all changes except secrets and agent_memory.json.",
      {"message": ("str", True, "imperative, <=72 chars first line"), "paths": ("list", False, "files to stage")})
def git_commit(st, message: str, paths: Optional[List[str]] = None) -> Dict[str, Any]:
    if not _git(["config", "user.name"]).stdout.strip():
        _git(["config", "user.name", "github-actions[bot]"])
        _git(["config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"])
    if paths:
        for p in paths:
            F._safe_path(p)
        r = _git(["add", "--", *paths])
    else:
        r = _git(["add", "-A", "--", ".", ":(exclude)agent_memory.json", ":(exclude)node_modules", ":(exclude)__pycache__",
                  ":(exclude).venv", ":(exclude)venv", ":(exclude)*.pyc"])
    if r.returncode != 0:
        return {"ok": False, "error": _out(r)}
    staged = _git(["diff", "--cached", "--name-only"]).stdout.split()
    bad = [f for f in staged if SENSITIVE_RE.search(f)]
    if bad:
        _git(["reset", "-q", "--", *bad])
        staged = [f for f in staged if f not in bad]
    if not staged:
        return {"ok": False, "error": "nothing to commit"}
    r = _git(["commit", "-m", message[:2000]])
    res = {"ok": r.returncode == 0, "output": _out(r, 1500), "files": staged[:40]}
    if bad:
        res["unstaged_sensitive"] = bad
    return res


@tool("git_push", "Push the current branch to origin (pushing the default branch needs human approval).",
      {"branch": ("str", False, "default: current")})
def git_push(st, branch: str = "") -> Dict[str, Any]:
    branch = branch or _current_branch()
    if branch in (_default_branch(), "main", "master"):
        if not st.approval or not st.approval(f"Push directly to default branch '{branch}'"):
            return {"ok": False, "error": f"Approval denied: push to '{branch}'. Use git_branch + git_pr instead."}
    r = _git(["push", "--force-with-lease", "-u", "origin", f"HEAD:refs/heads/{branch}"], timeout=180)
    return {"ok": r.returncode == 0, "output": _out(r, 1500)}


@tool("git_pr", "Open a GitHub pull request for the current (pushed) branch.",
      {"title": ("str", True, ""), "body": ("str", False, "markdown"), "base": ("str", False, "default: repo default branch"),
       "draft": ("bool", False, "")})
def git_pr(st, title: str, body: str = "", base: str = "", draft: bool = False) -> Dict[str, Any]:
    token, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "")
    if not token or not repo:
        return {"ok": False, "error": "GITHUB_TOKEN/GITHUB_REPOSITORY not available (run inside GitHub Actions)."}
    head = _current_branch()
    base = base or _default_branch()
    if head == base:
        return {"ok": False, "error": "current branch equals base; create a branch first (git_branch)."}
    r = requests.post(f"https://api.github.com/repos/{repo}/pulls", timeout=30,
                      headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                      json={"title": title[:250], "body": body[:60000], "head": head, "base": base, "draft": draft})
    if r.status_code == 201:
        return {"ok": True, "url": r.json().get("html_url")}
    if r.status_code == 422 and "already exists" in r.text:
        return {"ok": True, "note": "PR already exists for this branch"}
    return {"ok": False, "error": f"GitHub {r.status_code}: {r.text[:300]} (Actions needs 'pull-requests: write' and the repo "
                                  "setting 'Allow GitHub Actions to create pull requests')"}
