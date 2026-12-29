"""Multi-provider LLM router for DeepSeek / OpenRouter / NVIDIA / Gemini / Groq / OpenAI.

* Known model names are used as-is (override with DEEPSEEK_MODEL / GEMINI_MODEL / GROQ_MODEL,
  comma separated, and *_STRONG_MODEL for the "strong" tier).
* Keys whose provider/model you don't know: put them in API_KEYS (one per line or comma separated,
  optionally "provider:key" or "https://base.url|key"). The provider is detected from the key prefix or
  by probing the three providers' /models endpoints, and the best chat model is discovered from
  the provider's own model list.
* Several keys per provider are rotated; 429/5xx/timeouts/bad JSON fail over to the next key/provider.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

PROVIDERS: Dict[str, Dict[str, Any]] = {
    "deepseek": dict(kind="openai", base="https://api.deepseek.com", base_env="DEEPSEEK_BASE_URL",
                     env="DEEPSEEK_API_KEY", model_env="DEEPSEEK_MODEL", strong_env="DEEPSEEK_STRONG_MODEL",
                     models=["deepseek-flash", "deepseek-chat"], strong=["deepseek-v4-pro", "deepseek-reasoner"], max_chars=400_000, max_out=8192),
    "openrouter": dict(kind="openai", base="https://openrouter.ai/api/v1", base_env="OPENROUTER_BASE_URL",
                       env="OPENROUTER_API_KEY", model_env="OPENROUTER_MODEL", strong_env="OPENROUTER_STRONG_MODEL",
                       models=["deepseek/deepseek-chat:free", "meta-llama/llama-3.3-70b-instruct:free", "qwen/qwen-2.5-coder-32b-instruct:free"],
                       strong=["deepseek/deepseek-r1:free", "deepseek/deepseek-chat"], max_chars=200_000, max_out=8192),
    "nvidia": dict(kind="openai", base="https://integrate.api.nvidia.com/v1", base_env="NVIDIA_BASE_URL",
                   env="NVIDIA_API_KEY", model_env="NVIDIA_MODEL", strong_env="NVIDIA_STRONG_MODEL",
                   models=["deepseek-ai/deepseek-v3.1", "meta/llama-3.3-70b-instruct", "qwen/qwen2.5-coder-32b-instruct"],
                   strong=["deepseek-ai/deepseek-r1", "deepseek-ai/deepseek-v3.1"], max_chars=200_000, max_out=8192),
    "gemini": dict(kind="gemini", base="https://generativelanguage.googleapis.com/v1beta", base_env="GEMINI_BASE_URL",
                   env="GEMINI_API_KEY", model_env="GEMINI_MODEL", strong_env="GEMINI_STRONG_MODEL",
                   models=["gemini-2.5-flash"], strong=["gemini-2.5-pro"], max_chars=1_500_000, max_out=8192),
    "groq": dict(kind="openai", base="https://api.groq.com/openai/v1", base_env="GROQ_BASE_URL",
                 env="GROQ_API_KEY", model_env="GROQ_MODEL", strong_env="GROQ_STRONG_MODEL",
                 models=["llama-3.3-70b-versatile"], strong=[], max_chars=34_000, max_out=6000),
    "openai": dict(kind="openai", base="https://api.openai.com/v1", base_env="OPENAI_BASE_URL",
                   env="OPENAI_API_KEY", model_env="OPENAI_MODEL", strong_env="OPENAI_STRONG_MODEL",
                   models=["gpt-4o-mini"], strong=["gpt-4o"], max_chars=250_000, max_out=8192),
}
PRIORITY_FAST = ["deepseek", "openrouter", "nvidia", "gemini", "groq", "openai"]
PRIORITY_STRONG = ["gemini", "deepseek", "openrouter", "nvidia", "openai", "groq"]

NOT_CHAT = re.compile(
    r"embed|whisper|tts|audio|speech|imagen|veo|image|guard|moderation|rerank|transcri|dall|aqa|"
    r"live|robotics|computer-use|learnlm|compound|safeguard|orpheus|playai|banana|lyria", re.I)
GROQ_PREF = ["gpt-oss-120b", "kimi-k2", "llama-3.3-70b", "qwen3-32b", "qwen", "llama-4-maverick",
             "llama-4-scout", "llama-3.1-70b", "gpt-oss-20b", "llama-3.1-8b"]
UNSTABLE = re.compile(r"preview|exp|-\d{2}-\d{2}|-\d{3,}$", re.I)


def log(msg: str) -> None:
    print(f"[llm] {msg}", file=sys.stderr, flush=True)


class LLMError(RuntimeError):
    pass


def split_keys(value: str) -> List[str]:
    return [k.strip() for k in re.split(r"[,\s;]+", value or "") if k.strip()]


def _num(s: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    return float(m.group(1)) if m else 0.0


def chat_models(names: List[str]) -> List[str]:
    return [n for n in names if not NOT_CHAT.search(n)]


def rank_models(provider: str, names: List[str], tier: str = "fast") -> List[str]:
    """Best-first ordering of chat models from a provider's own list."""
    names = chat_models(names)
    if provider == "gemini":
        names = [n for n in names if n.startswith("gemini") and "gemma" not in n]

        def score(n: str):
            tier_rank = 3 if "pro" in n else 2 if ("flash" in n and "lite" not in n) else 1
            if tier == "fast":  # prefer flash for speed, newest version first
                tier_rank = {2: 3, 3: 2, 1: 1}[tier_rank]
            return (tier_rank, _num(n.split("gemini-")[-1]), not UNSTABLE.search(n))
        return sorted(names, key=score, reverse=True)
    if provider == "groq":
        def score(n: str):
            for i, p in enumerate(GROQ_PREF):
                if p in n:
                    return (len(GROQ_PREF) - i, 0)
            m = re.search(r"(\d+)b", n)
            return (0, int(m.group(1)) if m else 0)
        return sorted(names, key=score, reverse=True)
    if provider == "deepseek":
        if tier == "strong":
            return sorted(names, key=lambda n: ("vision" in n, "pro" not in n, "reasoner" not in n, n))
        return sorted(names, key=lambda n: ("vision" in n, "reasoner" in n, "pro" in n, n != "deepseek-flash", n))
    if provider == "openrouter":
        def score(n: str):
            nl = n.lower()
            is_free = 1 if nl.endswith(":free") else 0
            coder = 3 if ("deepseek" in nl or "qwen" in nl or "coder" in nl) else (2 if "llama-3.3" in nl or "gemini" in nl else 1)
            if tier == "strong":
                coder = 4 if ("r1" in nl or "reason" in nl or "pro" in nl) else coder
            return (is_free, coder, not UNSTABLE.search(nl))
        return sorted(names, key=score, reverse=True)
    if provider == "nvidia":
        def score(n: str):
            nl = n.lower()
            pref = 3 if "deepseek" in nl else (2 if "qwen" in nl or "llama-3.3" in nl or "coder" in nl else 1)
            if tier == "strong":
                pref = 4 if "r1" in nl or "reason" in nl else pref
            return (pref, not UNSTABLE.search(nl))
        return sorted(names, key=score, reverse=True)
    return names


def extract_json(text: str) -> Dict[str, Any]:
    """Tolerant JSON-object extraction (fences, prose around it, raw newlines in strings)."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.I)
    dec = json.JSONDecoder(strict=False)
    first: Optional[Dict[str, Any]] = None
    for m in re.finditer(r"\{", cleaned):
        try:
            obj, _ = dec.raw_decode(cleaned[m.start():])
        except json.JSONDecodeError:
            try:
                obj, _ = dec.raw_decode(re.sub(r",\s*([}\]])", r"\1", cleaned[m.start():]))
            except json.JSONDecodeError:
                continue
        if isinstance(obj, dict):
            if "tool" in obj or "calls" in obj:
                return obj
            first = first or obj
    if first is not None:
        return first
    raise ValueError(f"No JSON object found in model output: {cleaned[:160]!r}")


def normalize_messages(history: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Strict user/assistant alternation starting with user (merging same-role neighbours)."""
    out: List[Dict[str, str]] = []
    for m in history:
        role = "assistant" if m.get("role") == "assistant" else "user"
        text = str(m.get("content", ""))
        if not out:
            if role == "assistant":
                continue
            out.append({"role": role, "content": text})
        elif out[-1]["role"] == role:
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": role, "content": text})
    return out


@dataclass
class Key:
    provider: str
    secret: str
    label: str
    base: str
    kind: str
    available: Optional[List[str]] = None       # None = unknown (list endpoint unreachable)
    models: List[str] = field(default_factory=list)
    strong: List[str] = field(default_factory=list)
    cooldown_until: float = 0.0
    model_cooldown: Dict[str, float] = field(default_factory=dict)
    disabled: bool = False
    max_chars: int = 10 ** 9
    no_json_mode: set = field(default_factory=set)
    no_thinking_param: bool = False
    calls: int = 0
    fails: int = 0
    tokens: int = 0


def _headers(key: Key) -> Dict[str, str]:
    if key.kind == "gemini":
        return {"x-goog-api-key": key.secret, "Content-Type": "application/json"}
    hdr = {"Authorization": f"Bearer {key.secret}", "Content-Type": "application/json"}
    if key.provider == "openrouter" or "openrouter.ai" in key.base:
        hdr["HTTP-Referer"] = "https://github.com/matlabiyt345-cpu/Autonomous-agent-v3"
        hdr["X-Title"] = "Personal Operator Agent"
    return hdr


def list_models(kind: str, base: str, secret: str, timeout: int = 15) -> Optional[List[str]]:
    """Model ids for a key. [] never; None = key rejected; raises on network trouble."""
    probe = Key("?", secret, "?", base, kind)
    if kind == "gemini":
        r = requests.get(f"{base}/models", params={"pageSize": 200}, headers=_headers(probe), timeout=timeout)
    else:
        r = requests.get(f"{base}/models", headers=_headers(probe), timeout=timeout)
    if r.status_code in (400, 401, 403):
        return None
    if not r.ok:
        raise LLMError(f"HTTP {r.status_code}")
    data = r.json()
    if kind == "gemini":
        return [m["name"].split("/", 1)[-1] for m in data.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]
    return [m["id"] for m in data.get("data", []) if isinstance(m, dict) and "id" in m]


def _base(provider: str) -> str:
    p = PROVIDERS[provider]
    return (os.environ.get(p["base_env"], "") or p["base"]).rstrip("/")


class Pool:
    def __init__(self, mode: str = "auto") -> None:
        self.mode = (mode or "auto").strip().lower()
        self.keys: List[Key] = []
        self._rr: Dict[str, int] = {}
        self._lock = threading.Lock()
        self.session = requests.Session()
        self._build()

    # ---------- construction ----------
    def _build(self) -> None:
        raw: List[Tuple[Optional[str], Optional[str], str]] = []   # (provider|None, custom_base|None, secret)
        for prov, p in PROVIDERS.items():
            for s in split_keys(os.environ.get(p["env"], "")):
                raw.append((prov, None, s))
        for item in re.split(r"[\n,;]+", os.environ.get("API_KEYS", "")):
            item = item.strip()
            if not item:
                continue
            m = re.match(r"^(gemini|groq|deepseek|openrouter|nvidia|openai)\s*[:=]\s*(\S+)$", item, re.I)
            if m:
                raw.append((m.group(1).lower(), None, m.group(2)))
            elif "|" in item and item.lower().startswith("http"):
                b, s = item.split("|", 1)
                raw.append(("custom", b.strip().rstrip("/"), s.strip()))
            else:
                raw.append((None, None, item))
        seen = set()
        raw = [r for r in raw if not (r[2] in seen or seen.add(r[2]))]
        if not raw:
            return
        with cf.ThreadPoolExecutor(max_workers=min(8, len(raw))) as ex:
            for key in ex.map(self._init_key, raw):
                if key:
                    self.keys.append(key)
        counts: Dict[str, int] = {}
        for k in self.keys:
            counts[k.provider] = counts.get(k.provider, 0) + 1
            k.label = f"{k.provider}#{counts[k.provider]}"
        for k in self.keys:
            log(f"key {k.label}: fast={k.models[:2]} strong={k.strong[:1]} "
                f"({'validated' if k.available is not None else 'model list unreachable'})")

    def _init_key(self, item: Tuple[Optional[str], Optional[str], str]) -> Optional[Key]:
        prov, custom_base, secret = item
        models: Optional[List[str]] = None
        try:
            if prov is None:                                    # unknown key -> detect provider
                order = ["groq", "gemini", "deepseek"]
                if secret.startswith("AIza"):
                    order = ["gemini", "groq", "deepseek"]
                elif secret.startswith("sk-or-"):
                    order = ["openrouter"]
                elif secret.startswith("nvapi-"):
                    order = ["nvidia"]
                elif secret.startswith("gsk_"):
                    order = ["groq", "deepseek", "gemini"]
                elif secret.startswith("sk-"):
                    order = ["deepseek", "groq", "gemini"]
                for cand in order:
                    p = PROVIDERS[cand]
                    try:
                        got = list_models(p["kind"], _base(cand), secret)
                    except Exception:
                        continue
                    if got is not None:
                        prov, models = cand, got
                        break
                if prov is None:
                    log("a key in API_KEYS matched none of deepseek/gemini/groq -> ignored")
                    return None
            elif prov == "custom":
                models = list_models("openai", custom_base or "", secret)
            else:
                try:
                    models = list_models(PROVIDERS[prov]["kind"], _base(prov), secret)
                    if models is None:                           # HTTP 400/401/403: the key itself is bad
                        log(f"{prov} key rejected by the provider -> ignored")
                        return None
                except Exception:
                    models = None                                # list endpoint unreachable: trust known names
        except Exception as exc:
            log(f"model listing failed for a {prov or 'unknown'} key: {exc}")
        if prov == "custom":
            key = Key("custom", secret, "custom", custom_base or "", "openai", available=models)
            ranked = rank_models("custom", models or [])
            key.models = ranked[:2]
            key.strong = ranked[:1]
            return key if key.models else None
        p = PROVIDERS[prov]
        key = Key(prov, secret, prov, _base(prov), p["kind"], available=models)
        fast_names = split_keys(os.environ.get(p["model_env"], "")) or list(p["models"])
        strong_names = split_keys(os.environ.get(p["strong_env"], "")) or list(p["strong"])
        if models is not None:
            have = set(models)
            fast = [m for m in fast_names if m in have]
            strong = [m for m in strong_names if m in have]
            for extra in rank_models(prov, models, "fast")[:2]:       # discovery fills the gaps
                if len(fast) < 2 and extra not in fast and extra not in strong:
                    fast.append(extra)
            if not strong:
                strong = [m for m in rank_models(prov, models, "strong")[:1] if m not in fast] or []
        else:
            fast, strong = fast_names, strong_names
        key.models, key.strong = fast, strong
        key.max_chars = p["max_chars"]
        if not key.models and not key.strong:
            log(f"{prov}: no usable chat model for this key -> ignored")
            return None
        return key

    # ---------- selection ----------
    def providers_present(self) -> List[str]:
        return sorted({k.provider for k in self.keys if not k.disabled})

    def _order(self, tier: str) -> List[str]:
        base = list(PRIORITY_STRONG if tier == "strong" else PRIORITY_FAST)
        if self.mode in PROVIDERS:
            base = [self.mode] + [p for p in base if p != self.mode]
        elif self.mode == "fast":
            base = ["groq", "gemini", "deepseek"]
        elif self.mode == "strong":
            base = list(PRIORITY_STRONG)
        elif self.mode in ("router", "all"):
            base = list(PRIORITY_STRONG if tier == "strong" else PRIORITY_FAST)
        return base + [p for p in {k.provider for k in self.keys} if p not in base]

    def candidates(self, tier: str, prompt_chars: int) -> List[Tuple[Key, str]]:
        now = time.time()
        out: List[Tuple[Key, str]] = []
        for prov in self._order(tier):
            ks = [k for k in self.keys if k.provider == prov and not k.disabled]
            if not ks:
                continue
            with self._lock:
                start = self._rr.get(prov, 0)
                self._rr[prov] = start + 1
            ks = ks[start % len(ks):] + ks[:start % len(ks)]
            for k in ks:
                if k.cooldown_until > now or prompt_chars > k.max_chars:
                    continue
                names = (k.strong if tier == "strong" and k.strong else k.models) or k.strong
                for m in names[:2]:
                    if k.model_cooldown.get(m, 0.0) <= now:
                        out.append((k, m))
        return out

    # ---------- calling ----------
    def _call(self, key: Key, model: str, system: str, msgs: List[Dict[str, str]]) -> str:
        p = PROVIDERS.get(key.provider, {})
        max_out = p.get("max_out", 4096)
        key.calls += 1
        if key.kind == "gemini":
            gen: Dict[str, Any] = {"temperature": 0.1, "maxOutputTokens": max_out,
                                   "responseMimeType": "application/json"}
            if "flash" in model:
                gen["thinkingConfig"] = {"thinkingBudget": 0}
            payload = {"system_instruction": {"parts": [{"text": system}]},
                       "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                                     "parts": [{"text": m["content"]}]} for m in msgs],
                       "generationConfig": gen}
            r = self.session.post(f"{key.base}/models/{model}:generateContent", headers=_headers(key),
                                  json=payload, timeout=(10, 150))
        else:
            reasoner = "reasoner" in model or model.startswith(("o1", "o3"))
            payload = {"model": model, "messages": [{"role": "system", "content": system}] + msgs,
                       "max_tokens": max_out}
            if key.provider == "deepseek" and not reasoner and not key.no_thinking_param:
                # V4 models: fast tier = non-thinking (quick JSON steps), strong tier = thinking mode
                if model in key.strong:
                    payload["thinking"] = {"type": "enabled"}
                    payload["reasoning_effort"] = "high"
                else:
                    payload["thinking"] = {"type": "disabled"}
            thinking_on = payload.get("thinking", {}).get("type") == "enabled"
            if not reasoner:
                if not thinking_on:
                    payload["temperature"] = 0.1
                if model not in key.no_json_mode:
                    payload["response_format"] = {"type": "json_object"}
            r = self.session.post(f"{key.base}/chat/completions", headers=_headers(key),
                                  json=payload, timeout=(10, 150))
        if not r.ok:
            raise _HTTP(r.status_code, r.text[:400], r.headers.get("retry-after"))
        data = r.json()
        try:
            if key.kind == "gemini":
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(x.get("text", "") for x in parts if not x.get("thought"))
                key.tokens += int(data.get("usageMetadata", {}).get("totalTokenCount", 0))
            else:
                text = data["choices"][0]["message"]["content"] or ""
                key.tokens += int(data.get("usage", {}).get("total_tokens", 0))
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"empty/blocked response: {str(data)[:200]}")
        if not text.strip():
            raise LLMError("empty response")
        return text

    def _penalize(self, key: Key, model: str, err: Exception) -> str:
        key.fails += 1
        if isinstance(err, _HTTP):
            s, body = err.status, err.body.lower()
            if s in (401, 403) or "api key not valid" in body or "invalid api key" in body or "api_key_invalid" in body:
                key.disabled = True
                return "auth"
            if s == 400 and ("thinking" in body or "reasoning_effort" in body):
                key.no_thinking_param = True
                return "thinking-param"
            if (
                (s == 400 and "response_format" in body)
                or (s == 400 and "json" in body and "mode" in body)
                or (s == 400 and ("failed to validate json" in body or "json_validate_failed" in body))
            ):
                key.no_json_mode.add(model)
                key.model_cooldown[model] = time.time() + 1.0
                return "json-mode"
            if s == 404 or (s == 400 and "model" in body and ("not found" in body or "does not exist" in body or "decommission" in body)):
                for lst in (key.models, key.strong):
                    if model in lst:
                        lst.remove(model)
                return "model"
            if s == 413 or "too large" in body or "context length" in body or "reduce your message" in body:
                key.max_chars = int(key.max_chars * 0.6) if key.max_chars < 10 ** 9 else 60_000
                return "size"
            if s == 429:
                if "per day" in body or "daily" in body or "perday" in body:
                    key.cooldown_until = time.time() + 3600
                    return "daily-quota"
                wait = 20.0
                try:
                    wait = float(err.retry_after) if err.retry_after else wait
                except ValueError:
                    pass
                m = re.search(r"retry in ([\d.]+)s", body)
                wait = float(m.group(1)) + 1 if m else wait
                key.model_cooldown[model] = time.time() + min(max(wait, 5.0), 90.0)
                return "rate"
            # Per-model cooldown on 5xx (e.g. gemini-3.8-flash HTTP 503) so sibling models run immediately
            key.model_cooldown[model] = time.time() + (30.0 if s in (502, 503, 504) else 10.0)
            return "server"
        key.cooldown_until = time.time() + 3
        return "net"

    def complete_json(self, system: str, history: List[Dict[str, str]], tier: str = "fast",
                      validate: Optional[Callable[[Dict[str, Any]], Optional[str]]] = None,
                      max_wait: float = 120.0) -> Dict[str, Any]:
        if not self.keys:
            raise LLMError("No usable API key. Set DEEPSEEK_API_KEY / OPENROUTER_API_KEY / NVIDIA_API_KEY / GEMINI_API_KEY / GROQ_API_KEY / OPENAI_API_KEY "
                           "(or API_KEYS for keys of unknown provider).")
        msgs = normalize_messages(history)
        chars = len(system) + sum(len(m["content"]) for m in msgs)
        deadline = time.time() + max_wait
        errors: List[str] = []
        attempts = 0
        while attempts < 10 and time.time() < deadline:
            cands = self.candidates(tier, chars)
            if not cands:
                alive = [k for k in self.keys if not k.disabled]
                if not alive:
                    break
                waits = []
                for k in alive:
                    if chars > k.max_chars:
                        continue
                    if k.cooldown_until > time.time():
                        waits.append(k.cooldown_until)
                    else:
                        names = (k.strong if tier == "strong" and k.strong else k.models) or k.strong
                        m_waits = [k.model_cooldown.get(m, 0.0) for m in names[:2] if k.model_cooldown.get(m, 0.0) > time.time()]
                        if m_waits:
                            waits.append(min(m_waits))
                soonest = min(waits, default=0)
                if soonest <= time.time() and all(chars > k.max_chars for k in alive):
                    # prompt too large for every key: let the biggest-context key try anyway
                    biggest = max(alive, key=lambda k: k.max_chars)
                    biggest.max_chars = chars + 1
                    continue
                time.sleep(min(max(soonest - time.time(), 1.0), 20.0))
                continue
            key, model = cands[0]
            attempts += 1
            local = list(msgs)
            for retry in range(2):
                try:
                    text = self._call(key, model, system, local)
                    obj = extract_json(text)
                    problem = validate(obj) if validate else None
                    if problem:
                        raise ValueError(problem)
                    return obj
                except ValueError as exc:                     # bad JSON / invalid decision
                    errors.append(f"{key.label}/{model}: {exc}")
                    local = local + [{"role": "assistant", "content": "(invalid)"},
                                     {"role": "user", "content": f"INVALID RESPONSE: {exc}. Reply with ONE valid JSON "
                                                                 "object only, following the protocol."}]
                    local = normalize_messages(local)
                    continue
                except Exception as exc:
                    kind = self._penalize(key, model, exc)
                    errors.append(f"{key.label}/{model}: {kind}: {str(exc)[:120]}")
                    break
            else:
                key.cooldown_until = max(key.cooldown_until, time.time() + 2)
        raise LLMError("All providers failed: " + " | ".join(errors[-6:]))

    def usage_report(self) -> str:
        return ", ".join(f"{k.label}: {k.calls} calls/{k.fails} fails/{k.tokens} tok" for k in self.keys) or "no keys"


class _HTTP(Exception):
    def __init__(self, status: int, body: str, retry_after: Optional[str] = None):
        super().__init__(f"HTTP {status}: {body[:160]}")
        self.status, self.body, self.retry_after = status, body, retry_after
