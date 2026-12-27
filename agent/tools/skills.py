"""Skills: folders with SKILL.md (agentskills format). Listed in the prompt, loaded on demand."""
from __future__ import annotations

import io
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Dict, List

import requests

from . import files as F
from .registry import tool

MAX_SKILL_CHARS = 30000
OK_LICENSES = re.compile(r"Apache License|MIT License|BSD|ISC License|Unlicense|CC0", re.I)


def skills_dir() -> Path:
    new = F.REPO_ROOT / ".claude" / "skills"
    return new if new.is_dir() else F.REPO_ROOT / "skills"


def _rel_skill_dir(folder: Path) -> str:
    return folder.relative_to(F.REPO_ROOT).as_posix()


def _frontmatter(text: str) -> Dict[str, str]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    out: Dict[str, str] = {}
    if m:
        key = None
        for line in m.group(1).splitlines():
            kv = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
            if kv:
                key = kv.group(1)
                out[key] = kv.group(2).strip().strip(">|").strip().strip("\"'")
            elif key and line.strip():
                out[key] = (out[key] + " " + line.strip()).strip()
    return out


def discover() -> List[Dict[str, str]]:
    found = []
    d = skills_dir()
    if d.is_dir():
        for sk in sorted(d.glob("*/SKILL.md")):
            fm = _frontmatter(sk.read_text(encoding="utf-8", errors="replace"))
            found.append({"name": fm.get("name") or sk.parent.name, "dir": sk.parent.name,
                          "description": (fm.get("description") or "")[:300]})
    return found


def skills_prompt() -> str:
    items = discover()
    if not items:
        return "(no skills installed)"
    return "\n".join(f"- {s['name']}: {s['description'][:170]}" for s in items)


@tool("list_skills", "List installed skills (specialised how-to guides with scripts).", read_only=True)
def list_skills(st) -> Dict[str, Any]:
    return {"ok": True, "skills": discover()}


@tool("use_skill", "Load a skill's SKILL.md instructions (and list its bundled files). Do this BEFORE doing that kind of task.",
      {"name": ("str", True, "skill name from the list")}, read_only=True)
def use_skill(st, name: str) -> Dict[str, Any]:
    d = skills_dir()
    match = next((s for s in discover() if s["name"] == name or s["dir"] == name), None)
    if not match:
        return {"ok": False, "error": f"unknown skill '{name}'. Available: {', '.join(s['name'] for s in discover())}"}
    folder = d / match["dir"]
    text = (folder / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    # skills written for other sandboxes reference /mnt/skills/...; point them at this repo
    text = re.sub(r"/mnt/skills/(?:public|examples|user|private)/", _rel_skill_dir(d) + "/", text)
    files = sorted(p.relative_to(F.REPO_ROOT).as_posix() for p in folder.rglob("*")
                   if p.is_file() and p.name != "SKILL.md" and "__pycache__" not in p.parts)[:60]
    return {"ok": True, "skill_dir": f"{_rel_skill_dir(folder)}", "instructions": text[:MAX_SKILL_CHARS]
            + ("\n...[truncated; read_file {}/SKILL.md for the rest]".format(_rel_skill_dir(folder)) if len(text) > MAX_SKILL_CHARS else ""),
            "bundled_files": files}


@tool("install_skill", "Install a skill folder from a public GitHub repo (only Apache/MIT/BSD-licensed ones).",
      {"repo": ("str", True, "owner/name, e.g. anthropics/skills"), "path": ("str", True, "folder, e.g. skills/skill-creator"),
       "ref": ("str", False, "branch, default main")})
def install_skill(st, repo: str, path: str, ref: str = "main") -> Dict[str, Any]:
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or ".." in path or path.startswith("/"):
        return {"ok": False, "error": "invalid repo/path"}
    try:
        r = requests.get(f"https://codeload.github.com/{repo}/zip/refs/heads/{ref}", timeout=90)
        if not r.ok:
            return {"ok": False, "error": f"download failed: HTTP {r.status_code}"}
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        root = zf.namelist()[0].split("/")[0]
        prefix = f"{root}/{path.strip('/')}/"
        members = [m for m in zf.namelist() if m.startswith(prefix) and not m.endswith("/")]
        if f"{prefix}SKILL.md" not in members:
            return {"ok": False, "error": f"no SKILL.md under {path}"}
        lic = next((m for m in members if Path(m).name.upper().startswith("LICENSE")), None)
        if not lic or not OK_LICENSES.search(zf.read(lic).decode("utf-8", "replace")[:3000]):
            return {"ok": False, "error": "skill has no permissive LICENSE file (Apache/MIT/BSD); not installing"}
        if sum(zf.getinfo(m).file_size for m in members) > 15_000_000:
            return {"ok": False, "error": "skill larger than 15MB"}
        dest = skills_dir() / Path(path.strip("/")).name
        if dest.exists():
            shutil.rmtree(dest)
        for m in members:
            out = dest / m[len(prefix):]
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(m))
        st.mark_changed(_rel_skill_dir(dest))
        return {"ok": True, "installed": _rel_skill_dir(dest), "files": len(members)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
