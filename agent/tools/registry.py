"""Tool registry: one place that defines name, args schema, docs, and read-only-ness.
The system prompt's tool list and argument validation are both generated from it (no drift)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

REGISTRY: Dict[str, "Tool"] = {}
TYPES = {"str": str, "int": int, "bool": bool, "list": list}


@dataclass
class Tool:
    name: str
    doc: str
    params: Dict[str, Tuple[str, bool, str]]    # name -> (type, required, description)
    fn: Callable[..., Dict[str, Any]]
    read_only: bool = False


def tool(name: str, doc: str, params: Optional[Dict[str, Tuple[str, bool, str]]] = None, read_only: bool = False):
    def deco(fn):
        REGISTRY[name] = Tool(name, doc, params or {}, fn, read_only)
        return fn
    return deco


def _coerce(value: Any, typ: str) -> Any:
    if typ == "int":
        return int(value)
    if typ == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "y")
        return bool(value)
    if typ == "list":
        if isinstance(value, str):
            import json
            value = json.loads(value)
        if not isinstance(value, list):
            raise ValueError("must be a JSON array")
        return value
    return value if isinstance(value, str) else str(value)


def validate_call(name: str, args: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Return (clean_args, error)."""
    t = REGISTRY.get(name)
    if t is None:
        return None, f"unknown tool '{name}'. Valid tools: {', '.join(sorted(REGISTRY))}, done"
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return None, f"'args' for {name} must be a JSON object"
    clean: Dict[str, Any] = {}
    for pname, (typ, required, _d) in t.params.items():
        if pname in args and args[pname] is not None:
            try:
                clean[pname] = _coerce(args[pname], typ)
            except Exception:
                return None, f"{name}.{pname} must be {typ}"
        elif required:
            return None, f"{name} is missing required arg '{pname}'"
    return clean, None


def describe_tools() -> str:
    lines: List[str] = []
    for t in REGISTRY.values():
        sig = ", ".join(f"{p}{'' if req else '?'}:{typ}" for p, (typ, req, _d) in t.params.items())
        extra = "; ".join(f"{p}={d}" for p, (_t, _r, d) in t.params.items() if d)
        ro = " [read-only, may be batched]" if t.read_only else ""
        lines.append(f"- {t.name}({sig}){ro}: {t.doc}" + (f" ({extra})" if extra else ""))
    return "\n".join(lines)
