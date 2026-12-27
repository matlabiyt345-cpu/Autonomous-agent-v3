import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

REPO_ROOT = Path(".").resolve()
IGNORE_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv"}
SENSITIVE_FILENAMES = {".env", "id_rsa", "id_ed25519", "secrets.json", "credentials.json"}
MAX_READ_LINES = 300

ApprovalFn = Optional[Callable[[str], bool]]


def _safe_path(raw_path: str) -> Path:
    if not raw_path or not str(raw_path).strip():
        raise ValueError("Path cannot be empty.")
    target = (REPO_ROOT / raw_path).resolve()
    if target != REPO_ROOT and REPO_ROOT not in target.parents:
        raise ValueError(f"Path escapes repository root: {raw_path}")
    return target


def _is_sensitive(target: Path) -> bool:
    name = target.name.lower()
    rel_parts = target.relative_to(REPO_ROOT).parts if target != REPO_ROOT else ()
    if ".git" in rel_parts:
        return True
    if name in SENSITIVE_FILENAMES or name.startswith(".env."):
        return True
    return False


def _is_workflow_file(target: Path) -> bool:
    rel = target.relative_to(REPO_ROOT).as_posix()
    return rel.startswith(".github/workflows/") and (
        rel.endswith(".yml") or rel.endswith(".yaml")
    )


def list_files(directory: str = ".", max_depth: int = 3) -> Dict[str, Any]:
    try:
        base = _safe_path(directory)
        if not base.exists():
            return {"ok": False, "error": f"Directory not found: {directory}"}

        entries: List[str] = []
        depth_limit = max(1, max_depth)
        done = False
        for dirpath, dirnames, filenames in os.walk(base):
            # prune node_modules/.git etc. instead of walking into them (was very slow)
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORE_DIRS)
            depth = len(Path(dirpath).relative_to(base).parts)
            if depth >= depth_limit:
                dirnames[:] = []
            for name in [f"{d}/" for d in dirnames] + sorted(filenames):
                if depth + 1 > depth_limit and not name.endswith("/"):
                    continue
                rel = (Path(dirpath) / name.rstrip("/")).relative_to(REPO_ROOT).as_posix()
                entries.append(rel + ("/" if name.endswith("/") else ""))
                if len(entries) >= 120:
                    entries.append("... [truncated]")
                    done = True
                    break
            if done:
                break
        return {"ok": True, "files": entries}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def read_file(path: str, start_line: int = 1, end_line: int = 200) -> Dict[str, Any]:
    try:
        target = _safe_path(path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"File not found: {path}"}

        if _is_sensitive(target):
            return {"ok": False, "error": f"Reading sensitive path is blocked: {path}"}

        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        total = len(lines)
        if total == 0:
            return {"ok": True, "path": path, "total_lines": 0, "range": "0-0", "content": ""}

        s = max(1, start_line)
        e = min(total, max(s, end_line), s + MAX_READ_LINES - 1)
        snippet = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
        return {
            "ok": True,
            "path": path,
            "total_lines": total,
            "range": f"{s}-{e}",
            "content": snippet,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def write_file(
    path: str,
    content: str,
    approval_fn: ApprovalFn = None,
) -> Dict[str, Any]:
    try:
        target = _safe_path(path)
        if _is_sensitive(target):
            return {"ok": False, "error": f"Writing sensitive path is blocked: {path}"}

        # Require approval for BOTH creating and overwriting workflow files
        if _is_workflow_file(target):
            action = "Overwrite" if target.exists() else "Create"
            desc = f"{action} workflow file: {target.relative_to(REPO_ROOT).as_posix()}"
            if not approval_fn or not approval_fn(desc):
                return {"ok": False, "error": f"Approval denied for: {desc}"}

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {
            "ok": True,
            "path": target.relative_to(REPO_ROOT).as_posix(),
            "bytes_written": len(content.encode("utf-8")),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def patch_file(
    path: str,
    old_text: str,
    new_text: str,
    approval_fn: ApprovalFn = None,
    verify_cmd: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Exact-match patch. With verify_cmd (argv list) the edit is rolled back if verification fails
    (merged from the former studios.dev_studio.safe_patch, which skipped path-safety checks)."""
    try:
        if not old_text:
            return {"ok": False, "error": "old_text cannot be empty."}

        target = _safe_path(path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"File not found: {path}"}

        if _is_sensitive(target):
            return {"ok": False, "error": f"Patching sensitive path is blocked: {path}"}

        if _is_workflow_file(target):
            desc = f"Patch workflow file: {target.relative_to(REPO_ROOT).as_posix()}"
            if not approval_fn or not approval_fn(desc):
                return {"ok": False, "error": f"Approval denied for: {desc}"}

        original = target.read_text(encoding="utf-8")
        count = original.count(old_text)
        if count == 0:
            return {"ok": False, "error": "old_text not found in file."}
        if count > 1:
            return {
                "ok": False,
                "error": f"old_text matched {count} times; provide more surrounding context.",
            }

        updated = original.replace(old_text, new_text, 1)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(updated, encoding="utf-8")
        tmp.replace(target)

        if verify_cmd:
            res = subprocess.run(verify_cmd, capture_output=True, text=True, timeout=120)
            if res.returncode != 0:
                target.write_text(original, encoding="utf-8")
                tail = (res.stderr or res.stdout)[-400:]
                return {"ok": False, "error": f"Verification failed (rolled back): {tail}"}
        return {"ok": True, "path": path, "patched": True, "verified": bool(verify_cmd)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def delete_path(path: str, approval_fn: ApprovalFn = None) -> Dict[str, Any]:
    try:
        target = _safe_path(path)
        if target == REPO_ROOT:
            return {"ok": False, "error": "Cannot delete repository root."}
        if not target.exists():
            return {"ok": False, "error": f"Path not found: {path}"}
        if _is_sensitive(target):
            return {"ok": False, "error": f"Deleting sensitive path is blocked: {path}"}

        rel = target.relative_to(REPO_ROOT).as_posix()
        if target.is_dir() or _is_workflow_file(target):
            desc = f"Delete {'directory' if target.is_dir() else 'workflow file'}: {rel}"
            if not approval_fn or not approval_fn(desc):
                return {"ok": False, "error": f"Approval denied for: {desc}"}

        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"ok": True, "deleted": rel}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
