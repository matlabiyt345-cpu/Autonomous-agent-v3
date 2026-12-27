from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set


@dataclass
class State:
    task: str = ""
    todos: List[Dict[str, str]] = field(default_factory=list)
    changed: Set[str] = field(default_factory=set)
    dirty_since_verify: bool = False
    verified_ok: bool = False
    verify_nudged: bool = False
    step: int = 0
    approval: Optional[Callable[[str], bool]] = None
    notify: Optional[Callable[[str], Any]] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def mark_changed(self, rel_path: str) -> None:
        self.changed.add(rel_path)
        self.dirty_since_verify = True
        self.verified_ok = False
