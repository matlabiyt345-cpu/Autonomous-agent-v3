"""v3 additions: DeepSeek through Claude Code, engine selection, widened secret protection."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
import guard  # noqa: E402
from agent import entry, run  # noqa: E402
from agent.security import redact  # noqa: E402

DS = "sk-" + "a1b2c3d4e5f60718" * 2


def test_anthropic_key_wins_and_keeps_budget_cap():
    p = run.resolve_provider({"ANTHROPIC_API_KEY": "sk-ant-xxxxxxxxxx", "DEEPSEEK_API_KEY": DS})
    assert p["name"] == "anthropic" and p["budget"] is True and "ANTHROPIC_BASE_URL" not in p["env"]


def test_deepseek_uses_documented_anthropic_endpoint_and_models():
    p = run.resolve_provider({"DEEPSEEK_API_KEY": DS + ", sk-second"})
    assert p["name"] == "deepseek" and p["model"] == "deepseek-flash" and p["budget"] is False
    env = p["env"]
    assert env["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert env["ANTHROPIC_AUTH_TOKEN"] == DS                       # first key only
    assert env["ANTHROPIC_MODEL"] == "deepseek-flash" and env["CLAUDE_CODE_SUBAGENT_MODEL"] == "deepseek-flash"


def test_deepseek_strong_mode_selects_v4_pro_and_override_wins():
    assert run.resolve_provider({"DEEPSEEK_API_KEY": DS, "LLM_MODE": "strong"})["model"] == "deepseek-v4-pro"
    assert run.resolve_provider({"DEEPSEEK_API_KEY": DS, "CLAUDE_MODEL": "opus"})["model"] == "deepseek-v4-pro"
    assert run.resolve_provider({"DEEPSEEK_API_KEY": DS, "DEEPSEEK_CC_MODEL": "my-model"})["model"] == "my-model"


def test_no_provider_returns_none():
    assert run.resolve_provider({"GEMINI_API_KEY": "AIzaxxxxxxxx"}) is None


def test_budget_flag_omitted_when_none():
    cmd = run.build_command("t", model="deepseek-flash", budget=None)
    assert "--max-budget-usd" not in cmd and cmd[-1] == "t"
    assert "--max-budget-usd" in run.build_command("t", budget="1.50")


def test_claude_code_only_sees_provider_env(tmp_path, monkeypatch):
    seen = {}

    class Done:
        returncode, stdout, stderr = 0, json.dumps({"result": "ok", "subtype": "success", "num_turns": 2}), ""

    monkeypatch.setattr(run.subprocess, "run", lambda cmd, **kw: seen.update(env=kw["env"], cmd=cmd) or Done())
    monkeypatch.setattr(run, "send_message", lambda *a, **k: True)
    env = {"TASK_PROMPT": "x", "DEEPSEEK_API_KEY": DS, "GEMINI_API_KEY": "AIza" + "z" * 30, "GITHUB_TOKEN": "ghp_" + "q" * 30,
           "PATH": "/usr/bin", "MEMORY_FILE": str(tmp_path / "memory.md")}
    assert run.main(env=env, cwd=tmp_path) == 0
    assert seen["env"]["ANTHROPIC_AUTH_TOKEN"] == DS
    assert "GEMINI_API_KEY" not in seen["env"] and "GITHUB_TOKEN" not in seen["env"] and "DEEPSEEK_API_KEY" not in seen["env"]
    assert "--max-budget-usd" not in seen["cmd"]


def test_engine_selection():
    assert entry.choose_engines({"DEEPSEEK_API_KEY": DS}) == ["claude-code", "builtin"]
    assert entry.choose_engines({"ANTHROPIC_API_KEY": "sk-ant-xxxxxxxx"}) == ["claude-code"]
    assert entry.choose_engines({"GEMINI_API_KEY": "AIza1", "GROQ_API_KEY": "gsk_1"}) == ["builtin"]
    assert entry.choose_engines({"API_KEYS": "abc"}) == ["builtin"]
    assert entry.choose_engines({"DEEPSEEK_API_KEY": DS, "ENGINE": "builtin"}) == ["builtin"]
    assert entry.choose_engines({"GEMINI_API_KEY": "AIza1", "ENGINE": "claude-code"}) == ["claude-code"]
    assert entry.choose_engines({}) == ["builtin"]


def test_entry_falls_back_to_builtin_when_claude_code_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(entry, "choose_engines", lambda env=None: ["claude-code", "builtin"])
    monkeypatch.setattr(entry, "send_message", lambda *a, **k: True)
    monkeypatch.setattr(run, "main", lambda *a, **k: calls.append("claude-code") or 1)
    from agent import main as builtin
    monkeypatch.setattr(builtin, "main", lambda *a, **k: calls.append("builtin") or 0)
    assert entry.main() == 0 and calls == ["claude-code", "builtin"]


def test_entry_stops_after_first_success(monkeypatch):
    calls = []
    monkeypatch.setattr(entry, "choose_engines", lambda env=None: ["claude-code", "builtin"])
    monkeypatch.setattr(run, "main", lambda *a, **k: calls.append("claude-code") or 0)
    assert entry.main() == 0 and calls == ["claude-code"]


def test_redact_masks_deepseek_key_in_all_forms(monkeypatch):
    env = {"DEEPSEEK_API_KEY": DS, "API_KEYS": "k_first_value_1,k_second_value_2"}
    out = redact(f"auth {DS} and k_second_value_2 and sk-{'Z' * 24}", env)
    assert DS not in out and "k_second_value_2" not in out and "sk-ZZZZ" not in out


def test_guard_blocks_new_secret_names_and_env_reads_from_code():
    for cmd in ("echo $DEEPSEEK_API_KEY", "echo ${ANTHROPIC_AUTH_TOKEN}", "cat x | grep API_KEYS",
                'python3 -c "import os; print(os.environ)"', "node -e 'console.log(process.env)'"):
        assert guard.check_bash(cmd)[0] == 2, cmd
    for cmd in ("python -m pytest -q", "ls -la", "git status", "npm test"):
        assert guard.check_bash(cmd)[0] == 0, cmd


def test_skills_are_discoverable_for_both_engines():
    skills = ROOT / ".claude" / "skills"
    names = []
    for sk in skills.glob("*/SKILL.md"):
        text = sk.read_text(encoding="utf-8")
        m = re.match(r"^---\s*\nname:\s*(\S+)", text)
        assert m and m.group(1) == sk.parent.name, sk
        names.append(m.group(1))
    assert len(names) >= 25 and {"docx", "xlsx", "debugging", "web-research"} <= set(names)
