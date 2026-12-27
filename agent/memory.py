"""Read and update memory.md, the plain-Markdown memory shared across runs.

Layout:
  # Agent Memory          (preamble, kept as-is)
  ## Lessons              (bullets, newest last, max 25)
  ## Run log              (bullets, newest last, max 15)
  ## Anything else        (unknown sections are preserved verbatim)
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

LESSONS = "Lessons"
RUNS = "Run log"
MAX_LESSONS = 25
MAX_RUNS = 15
MAX_LESSON_CHARS = 220
MAX_TASK_CHARS = 120
MAX_SUMMARY_CHARS = 200

DEFAULT_PREAMBLE = [
    "# Agent Memory",
    "",
    "Lessons learned and a short run log. The agent reads this at the start of every run.",
]


def _one_line(value: str, limit: int) -> str:
    return " ".join(str(value).split())[:limit]


def _items(lines: List[str]) -> List[str]:
    return [line[2:].strip() for line in lines if line.startswith("- ") and line[2:].strip()]


def _split(text: str) -> Tuple[List[str], Dict[str, List[str]]]:
    preamble: List[str] = []
    sections: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
        elif current is None:
            preamble.append(line)
        else:
            sections[current].append(line)
    return preamble, sections


def _load(path: Path) -> Tuple[List[str], Dict[str, List[str]]]:
    if not path.exists():
        return list(DEFAULT_PREAMBLE), {}
    preamble, sections = _split(path.read_text(encoding="utf-8"))
    if not any(line.strip() for line in preamble):
        preamble = list(DEFAULT_PREAMBLE)
    return preamble, sections


def _save(path: Path, preamble: List[str], sections: Dict[str, List[str]]) -> None:
    parts = ["\n".join(preamble).rstrip() + "\n"]
    for name, lines in sections.items():
        body = list(lines)
        while body and not body[0].strip():
            body.pop(0)
        while body and not body[-1].strip():
            body.pop()
        parts.append(f"\n## {name}\n")
        if body:
            parts.append("\n".join(body) + "\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(parts), encoding="utf-8")


def load_lessons(path: Path) -> List[str]:
    if not path.exists():
        return []
    _, sections = _load(path)
    return _items(sections.get(LESSONS, []))


def add_lesson(path: Path, lesson: str) -> None:
    text = _one_line(lesson, MAX_LESSON_CHARS)
    if not text:
        return
    preamble, sections = _load(path)
    items = _items(sections.get(LESSONS, []))
    if text not in items:
        items.append(text)
    sections[LESSONS] = [f"- {item}" for item in items[-MAX_LESSONS:]]
    _save(path, preamble, sections)


def add_run(
    path: Path,
    task: str,
    status: str,
    summary: str,
    timestamp: Optional[str] = None,
) -> None:
    now = timestamp or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = (
        f"- {now} | {_one_line(status, 20)} | "
        f"{_one_line(task, MAX_TASK_CHARS)} | {_one_line(summary, MAX_SUMMARY_CHARS)}"
    )
    preamble, sections = _load(path)
    items = _items(sections.get(RUNS, []))
    items.append(entry[2:])
    sections[RUNS] = [f"- {item}" for item in items[-MAX_RUNS:]]
    _save(path, preamble, sections)
