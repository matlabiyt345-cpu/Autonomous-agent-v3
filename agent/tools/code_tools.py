"""Claude-Code-style file tools: read (ranges), edit (exact + whitespace-tolerant), grep, glob, write."""
from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import files as F
from .registry import tool

MAX_LINE_CHARS = 400
GREP_IGNORE = F.IGNORE_DIRS | {"dist", "build", ".next", ".cache", "outputs"}


# ---------------------------------------------------------------- helpers
def _rel(p: Path) -> str:
    return p.relative_to(F.REPO_ROOT).as_posix()


def quick_lint(path: Path) -> str:
    """Instant syntax feedback after an edit (like IDE diagnostics). '' == fine / unchecked."""
    try:
        suf = path.suffix.lower()
        if suf == ".py":
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        elif suf == ".json":
            json.loads(path.read_text(encoding="utf-8"))
        elif suf in (".js", ".mjs", ".cjs") and shutil.which("node"):
            r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                return "SYNTAX ERROR: " + (r.stderr.strip().splitlines() or ["node --check failed"])[-1][:300]
        elif suf in (".sh", ".bash") and shutil.which("bash"):
            r = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                return "SYNTAX ERROR: " + r.stderr.strip()[:300]
        elif suf in (".yml", ".yaml"):
            try:
                import yaml  # type: ignore
                list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
            except ImportError:
                pass
    except SyntaxError as exc:
        return f"SYNTAX ERROR: {exc.msg} (line {exc.lineno})"
    except Exception as exc:  # json / yaml errors
        return f"SYNTAX ERROR: {str(exc)[:300]}"
    return ""


def _diff(before: str, after: str, name: str, max_lines: int = 40) -> str:
    d = list(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{name}", f"b/{name}", lineterm="", n=2))
    if len(d) > max_lines:
        d = d[:max_lines] + [f"... [{len(d) - max_lines} more diff lines]"]
    return "\n".join(d)


def _read_text(target: Path) -> str:
    return target.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")


def _find_fuzzy(lines: List[str], old_lines: List[str]) -> List[int]:
    """Start indices where old_lines match ignoring leading/trailing whitespace of each line."""
    want = [l.strip() for l in old_lines]
    while want and not want[0]:
        want.pop(0)
    while want and not want[-1]:
        want.pop()
    if not want:
        return []
    hits = []
    for i in range(len(lines) - len(want) + 1):
        if all(lines[i + j].strip() == want[j] for j in range(len(want))):
            hits.append(i)
    return hits


def _hint(content: str, old_text: str) -> str:
    first = next((l.strip() for l in old_text.splitlines() if l.strip()), "")
    lines = content.splitlines()
    stripped = [l.strip() for l in lines]
    close = difflib.get_close_matches(first, stripped, n=3, cutoff=0.6)
    if not close:
        return "No similar lines found; re-read the file (read_file) and copy the exact text."
    out = []
    for c in close:
        n = stripped.index(c) + 1
        out.append(f"line {n}: {lines[n - 1][:160]}")
    return "Closest lines: " + " | ".join(out)


def apply_edit(content: str, old: str, new: str, replace_all: bool = False) -> Tuple[Optional[str], str]:
    """Return (new_content, note) or (None, error)."""
    if old == new:
        return None, "old_text and new_text are identical"
    n = content.count(old) if old else 0
    if n == 1:
        pos = content.index(old)
        line_start = content.rfind("\n", 0, pos) + 1
        prefix = content[line_start:pos]
        # single indented line replaced by several lines: carry the indentation onto the new lines
        if prefix and not prefix.strip() and "\n" not in old.strip("\n") and "\n" in new:
            first, *rest = new.split("\n")
            new = "\n".join([first] + [(prefix + l) if l.strip() and not l[:1].isspace() else l for l in rest])
        return content.replace(old, new, 1), ""
    if n > 1 and replace_all:
        return content.replace(old, new), ""
    if n > 1:
        lines_at = [content[:m.start()].count("\n") + 1 for m in re.finditer(re.escape(old), content)][:8]
        return None, f"old_text matches {n} places (lines {lines_at}); add surrounding context or set replace_all=true"
    # exact match failed: whitespace-tolerant line-window match
    lines = content.split("\n")
    old_lines = old.split("\n")
    hits = _find_fuzzy(lines, old_lines)
    if len(hits) == 1:
        i = hits[0]
        core = [l for l in old_lines]
        while core and not core[0].strip():
            core.pop(0)
        while core and not core[-1].strip():
            core.pop()
        k = len(core)
        file_indent = re.match(r"\s*", lines[i]).group(0)
        old_indent = re.match(r"\s*", core[0]).group(0)
        new_lines = new.split("\n")
        while new_lines and not new_lines[0].strip():
            new_lines.pop(0)
        while new_lines and not new_lines[-1].strip():
            new_lines.pop()
        fixed = []
        for l in new_lines:
            if l.startswith(old_indent):
                fixed.append(file_indent + l[len(old_indent):])
            else:
                fixed.append(l)
        lines[i:i + k] = fixed
        return "\n".join(lines), "matched ignoring whitespace/indentation differences"
    if len(hits) > 1:
        return None, f"old_text (whitespace-insensitive) matches {len(hits)} places; add more context"
    return None, "old_text not found. " + _hint(content, old)


# ---------------------------------------------------------------- tools
@tool("read_file", "Read a text file with line numbers.",
      {"path": ("str", True, "repo-relative path"), "offset": ("int", False, "first line, default 1"),
       "limit": ("int", False, "max lines, default 400, max 2000")}, read_only=True)
def read_file(st, path: str, offset: int = 1, limit: int = 400) -> Dict[str, Any]:
    try:
        target = F._safe_path(path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"File not found: {path}"}
        if F._is_sensitive(target):
            return {"ok": False, "error": f"Reading sensitive path is blocked: {path}"}
        if target.stat().st_size > 8_000_000:
            return {"ok": False, "error": "File larger than 8MB; use grep or terminal (head/sed)."}
        raw = target.read_bytes()
        if b"\x00" in raw[:4096]:
            return {"ok": False, "error": "Binary file; use terminal to inspect (file/xxd/strings)."}
        lines = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").split("\n")
        if lines and lines[-1] == "":
            lines.pop()
        total = len(lines)
        offset = max(1, offset)
        limit = max(1, min(limit, 2000))
        chunk = lines[offset - 1: offset - 1 + limit]
        body = "\n".join(f"{offset + i:>5}\t{l[:MAX_LINE_CHARS]}{'…' if len(l) > MAX_LINE_CHARS else ''}"
                         for i, l in enumerate(chunk))
        end = offset - 1 + len(chunk)
        more = f"\n[showing {offset}-{end} of {total}; read_file offset={end + 1} for more]" if end < total else ""
        return {"ok": True, "path": _rel(target), "total_lines": total, "content": body + more}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@tool("write_file", "Create or fully overwrite a file (prefer edit_file for changes to existing files).",
      {"path": ("str", True, ""), "content": ("str", True, "full file content")})
def write_file(st, path: str, content: str) -> Dict[str, Any]:
    res = F.write_file(path, content, approval_fn=st.approval)
    if res.get("ok"):
        st.mark_changed(res["path"])
        lint = quick_lint(F._safe_path(path))
        if lint:
            res["lint"] = lint
    return res


@tool("edit_file", "Exact-text replace in an existing file (auto-tolerates indentation drift). "
      "Use `edits` for several atomic replacements in one file.",
      {"path": ("str", True, ""), "old_text": ("str", False, "text to find; must be unique unless replace_all"),
       "new_text": ("str", False, "replacement"), "replace_all": ("bool", False, ""),
       "edits": ("list", False, "[{\"old_text\":..,\"new_text\":..,\"replace_all\":false}, ...] instead of old_text/new_text"),
       "verify_cmd": ("list", False, "argv list run after the edit; edit is rolled back if it fails")})
def edit_file(st, path: str, old_text: str = "", new_text: str = "", replace_all: bool = False,
              edits: Optional[List[Dict[str, Any]]] = None, verify_cmd: Optional[List[str]] = None) -> Dict[str, Any]:
    try:
        target = F._safe_path(path)
        if F._is_sensitive(target):
            return {"ok": False, "error": f"Editing sensitive path is blocked: {path}"}
        if not target.exists():
            if old_text == "" and not edits:
                return write_file(st, path, new_text)
            return {"ok": False, "error": f"File not found: {path}"}
        if F._is_workflow_file(target):
            desc = f"Edit workflow file: {_rel(target)}"
            if not st.approval or not st.approval(desc):
                return {"ok": False, "error": f"Approval denied for: {desc}"}
        original = _read_text(target)
        todo = edits if edits else [{"old_text": old_text, "new_text": new_text, "replace_all": replace_all}]
        if not edits and not old_text:
            return {"ok": False, "error": "old_text is required (use write_file to overwrite a whole file)"}
        content, notes = original, []
        for i, e in enumerate(todo, 1):
            if not isinstance(e, dict) or "old_text" not in e or "new_text" not in e:
                return {"ok": False, "error": f"edits[{i}] needs old_text and new_text"}
            new_content, note = apply_edit(content, str(e["old_text"]), str(e["new_text"]), bool(e.get("replace_all")))
            if new_content is None:
                return {"ok": False, "error": f"edit {i}/{len(todo)} failed: {note}", "nothing_written": True}
            content = new_content
            if note:
                notes.append(note)
        tmp = target.with_suffix(target.suffix + ".agent_tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(target)
        lint = quick_lint(target)
        if verify_cmd:
            r = subprocess.run(verify_cmd, capture_output=True, text=True, timeout=180, cwd=F.REPO_ROOT)
            if r.returncode != 0:
                target.write_text(original, encoding="utf-8")
                return {"ok": False, "error": "verify_cmd failed; edit rolled back: " + (r.stderr or r.stdout)[-500:]}
        st.mark_changed(_rel(target))
        res: Dict[str, Any] = {"ok": True, "path": _rel(target), "edits_applied": len(todo),
                               "diff": _diff(original, content, _rel(target))}
        if notes:
            res["note"] = "; ".join(sorted(set(notes)))
        if lint:
            res["lint"] = lint + "  <-- fix this now"
        return res
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# alias kept for old prompts/memory ("patch_file")
@tool("patch_file", "Alias of edit_file for a single replacement.",
      {"path": ("str", True, ""), "old_text": ("str", True, ""), "new_text": ("str", True, ""),
       "verify_cmd": ("list", False, "")})
def patch_file(st, path: str, old_text: str, new_text: str, verify_cmd: Optional[List[str]] = None) -> Dict[str, Any]:
    return edit_file(st, path, old_text=old_text, new_text=new_text, verify_cmd=verify_cmd)


@tool("delete_path", "Delete a file or directory (directories need approval).", {"path": ("str", True, "")})
def delete_path(st, path: str) -> Dict[str, Any]:
    res = F.delete_path(path, approval_fn=st.approval)
    if res.get("ok"):
        st.mark_changed(res["deleted"])
    return res


@tool("list_files", "List files/dirs (skips .git, node_modules).",
      {"directory": ("str", False, "default ."), "max_depth": ("int", False, "default 2")}, read_only=True)
def list_files(st, directory: str = ".", max_depth: int = 2) -> Dict[str, Any]:
    return F.list_files(directory, max_depth)


def _glob_to_re(pat: str) -> "re.Pattern[str]":
    out, i = "", 0
    while i < len(pat):
        c = pat[i]
        if pat[i:i + 3] == "**/":
            out += "(?:.*/)?"
            i += 3
            continue
        if pat[i:i + 2] == "**":
            out += ".*"
            i += 2
            continue
        out += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


def _walk_files(base: Path):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in GREP_IGNORE]
        for fn in filenames:
            yield Path(dirpath) / fn


@tool("glob", "Find files by glob pattern, newest first (e.g. '**/*.py', 'src/**/test_*.js').",
      {"pattern": ("str", True, ""), "path": ("str", False, "base dir, default .")}, read_only=True)
def glob_tool(st, pattern: str, path: str = ".") -> Dict[str, Any]:
    try:
        base = F._safe_path(path)
        rx = _glob_to_re(pattern if ("/" in pattern or "**" in pattern) else "**/" + pattern)
        hits = [p for p in _walk_files(base) if rx.match(p.relative_to(base).as_posix())]
        hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        files = [_rel(p) for p in hits[:200]]
        return {"ok": True, "count": len(hits), "files": files}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@tool("grep", "Regex search in files (ripgrep if present). Returns path:line:text.",
      {"pattern": ("str", True, "regex"), "path": ("str", False, "dir or file, default ."),
       "glob": ("str", False, "file filter, e.g. *.py"), "ignore_case": ("bool", False, ""),
       "context": ("int", False, "lines of context, default 0"), "files_only": ("bool", False, "list matching files only"),
       "max_results": ("int", False, "default 80")}, read_only=True)
def grep(st, pattern: str, path: str = ".", glob: Optional[str] = None, ignore_case: bool = False,
         context: int = 0, files_only: bool = False, max_results: int = 80) -> Dict[str, Any]:
    try:
        base = F._safe_path(path)
        max_results = max(1, min(max_results, 300))
        context = max(0, min(context, 5))
        rg = shutil.which("rg")
        if rg:
            cmd = [rg, "--no-heading", "-n", "--max-columns", "300", "--max-filesize", "1M"]
            cmd += ["-i"] if ignore_case else []
            cmd += ["-l"] if files_only else (["-C", str(context)] if context else [])
            for d in GREP_IGNORE:
                cmd += ["-g", f"!{d}/"]
            if glob:
                cmd += ["-g", glob]
            cmd += ["-e", pattern, "--", str(base)]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, cwd=F.REPO_ROOT)
            if r.returncode == 2 and not r.stdout:
                return {"ok": False, "error": r.stderr.strip()[:300]}
            out = [l.replace(str(F.REPO_ROOT) + "/", "") for l in r.stdout.splitlines()]
        else:
            rx = re.compile(pattern, re.I if ignore_case else 0)
            gx = _glob_to_re(glob if glob and "/" in glob else "**/" + (glob or "*")) if glob else None
            files = [base] if base.is_file() else _walk_files(base)
            out = []
            for p in files:
                rel = _rel(p)
                if gx and not gx.match(rel):
                    continue
                try:
                    if p.stat().st_size > 1_000_000:
                        continue
                    data = p.read_bytes()
                    if b"\x00" in data[:2048]:
                        continue
                    lines = data.decode("utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                hit_idx = [i for i, l in enumerate(lines) if rx.search(l)]
                if files_only:
                    if hit_idx:
                        out.append(rel)
                    continue
                shown = set()
                for i in hit_idx:
                    for j in range(max(0, i - context), min(len(lines), i + context + 1)):
                        if j not in shown:
                            shown.add(j)
                            out.append(f"{rel}:{j + 1}:{lines[j][:300]}")
                if len(out) > max_results * 3:
                    break
        truncated = len(out) > max_results
        return {"ok": True, "matches": len(out), "results": out[:max_results] if out else [],
                **({"note": f"truncated to {max_results}; narrow the pattern/path"} if truncated else {})}
    except re.error as exc:
        return {"ok": False, "error": f"bad regex: {exc}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
