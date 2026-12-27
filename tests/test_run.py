import json
import subprocess
from pathlib import Path

import pytest

from agent import run

# --- build_command (1-20) ---
def test_command_starts_with_bin_and_print():
    cmd = run.build_command("do it")
    assert cmd[0] == "claude" and cmd[1] == "-p"


def test_task_is_after_double_dash():
    cmd = run.build_command("do it")
    assert cmd[-2:] == ["--", "do it"]


def test_task_with_leading_dash_is_safe():
    cmd = run.build_command("--dangerously-skip-permissions")
    assert cmd[-1] == "--dangerously-skip-permissions"
    assert cmd[-2] == "--"


def test_output_format_json():
    cmd = run.build_command("x")
    i = cmd.index("--output-format")
    assert cmd[i + 1] == "json"


def test_model_passed_through():
    cmd = run.build_command("x", model="opus")
    assert cmd[cmd.index("--model") + 1] == "opus"


def test_budget_passed_through():
    cmd = run.build_command("x", budget="0.75")
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.75"


def test_default_budget_is_set():
    cmd = run.build_command("x")
    assert cmd[cmd.index("--max-budget-usd") + 1] == run.DEFAULT_BUDGET


def test_permission_mode_is_accept_edits():
    cmd = run.build_command("x")
    assert cmd[cmd.index("--permission-mode") + 1] == "acceptEdits"


def test_never_bypass_permissions():
    assert "bypassPermissions" not in run.build_command("x")
    assert "--dangerously-skip-permissions" not in run.build_command("x")


def test_allowed_tools_present():
    cmd = run.build_command("x")
    assert cmd[cmd.index("--allowedTools") + 1] == run.ALLOWED_TOOLS


def test_disallowed_tools_block_env_reads():
    cmd = run.build_command("x")
    value = cmd[cmd.index("--disallowedTools") + 1]
    assert "Read(./.env)" in value
    assert "Bash(sudo:*)" in value


def test_no_session_persistence_flag():
    assert "--no-session-persistence" in run.build_command("x")


def test_system_prompt_flag_present():
    cmd = run.build_command("x")
    assert cmd[cmd.index("--append-system-prompt") + 1] == run.SYSTEM_PROMPT


def test_custom_claude_bin():
    cmd = run.build_command("x", claude_bin="/opt/claude")
    assert cmd[0] == "/opt/claude"


def test_command_is_list_of_strings():
    assert all(isinstance(part, str) for part in run.build_command("x"))


def test_shell_metacharacters_kept_as_one_arg():
    task = "fix $(rm -rf /) && echo `id`"
    assert run.build_command(task)[-1] == task


def test_task_with_newlines_kept_as_one_arg():
    task = "line one\nline two"
    assert run.build_command(task)[-1] == task


def test_default_model_is_sonnet():
    assert run.DEFAULT_MODEL == "sonnet"


def test_timeout_is_bounded():
    assert 60 <= run.TIMEOUT_SECONDS <= 3600


def test_allowed_tools_exclude_web_fetch():
    assert "WebFetch" not in run.ALLOWED_TOOLS


def test_system_prompt_mentions_tests():
    assert "pytest" in run.SYSTEM_PROMPT


# --- parse_result (21-50) ---
def test_parse_success():
    out = json.dumps({"type": "result", "subtype": "success", "is_error": False,
                      "result": "done", "total_cost_usd": 0.12, "num_turns": 4})
    parsed = run.parse_result(out)
    assert parsed == {"ok": True, "text": "done", "cost": 0.12, "turns": 4}


def test_parse_error_flag():
    out = json.dumps({"is_error": True, "result": "boom", "subtype": "error_max_turns"})
    assert run.parse_result(out)["ok"] is False


def test_parse_subtype_not_success():
    out = json.dumps({"subtype": "error_during_execution", "result": "x"})
    assert run.parse_result(out)["ok"] is False


def test_parse_empty_output():
    parsed = run.parse_result("")
    assert parsed["ok"] is False and parsed["text"] == ""


def test_parse_none_output():
    assert run.parse_result(None)["ok"] is False


def test_parse_non_json_output():
    parsed = run.parse_result("plain text failure")
    assert parsed["ok"] is False
    assert "plain text failure" in parsed["text"]


def test_parse_non_json_truncated_tail():
    parsed = run.parse_result("x" * 5000)
    assert len(parsed["text"]) == 1500


def test_parse_list_picks_last_result():
    out = json.dumps([
        {"type": "system"},
        {"type": "result", "subtype": "success", "result": "first", "num_turns": 1},
        {"type": "result", "subtype": "success", "result": "last", "num_turns": 9},
    ])
    parsed = run.parse_result(out)
    assert parsed["text"] == "last" and parsed["turns"] == 9


def test_parse_list_without_result_fails():
    out = json.dumps([{"type": "system"}])
    assert run.parse_result(out)["ok"] is False


def test_parse_json_string_is_not_dict():
    assert run.parse_result('"hello"')["ok"] is False


def test_parse_json_number_is_not_dict():
    assert run.parse_result("42")["ok"] is False


def test_parse_missing_cost_defaults_zero():
    parsed = run.parse_result(json.dumps({"subtype": "success", "result": "x"}))
    assert parsed["cost"] == 0.0


def test_parse_uses_legacy_cost_key():
    parsed = run.parse_result(json.dumps({"subtype": "success", "cost_usd": 0.5}))
    assert parsed["cost"] == 0.5


def test_parse_bad_cost_value_defaults_zero():
    parsed = run.parse_result(json.dumps({"subtype": "success", "total_cost_usd": "abc"}))
    assert parsed["cost"] == 0.0


def test_parse_bad_turns_value_defaults_zero():
    parsed = run.parse_result(json.dumps({"subtype": "success", "num_turns": None}))
    assert parsed["turns"] == 0


def test_parse_result_text_truncated():
    parsed = run.parse_result(json.dumps({"subtype": "success", "result": "r" * 3000}))
    assert len(parsed["text"]) == 1500


def test_parse_empty_dict_is_failure():
    assert run.parse_result("{}")["ok"] is False


def test_parse_missing_result_text_is_empty_string():
    parsed = run.parse_result(json.dumps({"subtype": "success"}))
    assert parsed["text"] == "" and parsed["ok"] is True


def test_parse_whitespace_wrapped_json():
    parsed = run.parse_result("  \n" + json.dumps({"subtype": "success", "result": "ok"}) + "\n ")
    assert parsed["ok"] is True


def test_parse_list_of_non_dicts_fails():
    assert run.parse_result(json.dumps([1, 2, 3]))["ok"] is False


def test_parse_is_error_with_success_subtype_fails():
    assert run.parse_result(json.dumps({"subtype": "success", "is_error": True}))["ok"] is False


def test_to_float_none():
    assert run._to_float(None) == 0.0


def test_to_float_string_number():
    assert run._to_float("1.5") == 1.5


def test_to_int_bad_value():
    assert run._to_int("many") == 0


def test_to_int_float_value():
    assert run._to_int(3.9) == 3


def test_parse_negative_cost_kept():
    assert run._to_float(-1) == -1.0


def test_parse_returns_expected_keys():
    assert set(run.parse_result("")) == {"ok", "text", "cost", "turns"}


def test_parse_large_turns():
    assert run.parse_result(json.dumps({"subtype": "success", "num_turns": 500}))["turns"] == 500


def test_parse_unicode_result():
    parsed = run.parse_result(json.dumps({"subtype": "success", "result": "नमस्ते 🚀"}))
    assert parsed["text"] == "नमस्ते 🚀"


# --- main() flow with a fake process (51-80) ---
class FakeProc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


@pytest.fixture
def captured(monkeypatch):
    sent = []
    monkeypatch.setattr(run, "send_message", lambda text, env=None: sent.append(text) or True)
    return sent


def base_env(**extra):
    env = {"TASK_PROMPT": "make a site", "ANTHROPIC_API_KEY": "sk-ant-test-value-12345"}
    env.update(extra)
    return env


def test_main_requires_task(tmp_path, captured):
    assert run.main(env={"ANTHROPIC_API_KEY": "x"}, cwd=tmp_path) == 1


def test_main_requires_api_key(tmp_path, captured):
    assert run.main(env={"TASK_PROMPT": "x"}, cwd=tmp_path) == 1
    assert any("ANTHROPIC_API_KEY" in m for m in captured)


def test_main_success_path(monkeypatch, tmp_path, captured):
    out = json.dumps({"subtype": "success", "result": "all good", "num_turns": 3, "total_cost_usd": 0.1})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out))
    code = run.main(env=base_env(MEMORY_FILE=str(tmp_path / "memory.md")), cwd=tmp_path)
    assert code == 0
    assert "Agent success" in captured[-1]


def test_main_failure_exit_code(monkeypatch, tmp_path, captured):
    out = json.dumps({"subtype": "error", "is_error": True, "result": "bad"})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out, returncode=1))
    assert run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path) == 1


def test_main_timeout_handled(monkeypatch, tmp_path, captured):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=1)
    monkeypatch.setattr(subprocess, "run", boom)
    assert run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path) == 1
    assert "Timed out" in captured[-1]


def test_main_oserror_handled(monkeypatch, tmp_path, captured):
    def boom(*a, **k):
        raise FileNotFoundError("claude missing")
    monkeypatch.setattr(subprocess, "run", boom)
    assert run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path) == 1
    assert "Could not start" in captured[-1]


def test_main_does_not_leak_api_key_in_output(monkeypatch, tmp_path, captured):
    key = "sk-ant-test-value-12345"
    out = json.dumps({"subtype": "error", "is_error": True, "result": f"auth failed for {key}"})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out, returncode=1))
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert all(key not in message for message in captured)


def test_main_writes_memory_run(monkeypatch, tmp_path, captured):
    out = json.dumps({"subtype": "success", "result": "ok"})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out))
    mem = tmp_path / "memory.md"
    run.main(env=base_env(MEMORY_FILE=str(mem)), cwd=tmp_path)
    assert "make a site" in mem.read_text(encoding="utf-8")


def test_main_passes_only_whitelisted_env(monkeypatch, tmp_path, captured):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs["env"])
        return FakeProc(stdout=json.dumps({"subtype": "success", "result": "x"}))

    monkeypatch.setattr(subprocess, "run", fake_run)
    env = base_env(MEMORY_FILE=str(tmp_path / "m.md"), TELEGRAM_BOT_TOKEN="123456:secret-telegram-token")
    run.main(env=env, cwd=tmp_path)
    assert "TELEGRAM_BOT_TOKEN" not in seen
    assert seen["ANTHROPIC_API_KEY"] == "sk-ant-test-value-12345"
    assert seen["DISABLE_AUTOUPDATER"] == "1"


def test_main_uses_cwd_for_subprocess(monkeypatch, tmp_path, captured):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cwd"] = kwargs["cwd"]
        return FakeProc(stdout=json.dumps({"subtype": "success", "result": "x"}))

    monkeypatch.setattr(subprocess, "run", fake_run)
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert seen["cwd"] == str(tmp_path)


def test_main_custom_model_and_budget(monkeypatch, tmp_path, captured):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return FakeProc(stdout=json.dumps({"subtype": "success", "result": "x"}))

    monkeypatch.setattr(subprocess, "run", fake_run)
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md"), CLAUDE_MODEL="haiku", MAX_BUDGET_USD="0.30"), cwd=tmp_path)
    assert seen["cmd"][seen["cmd"].index("--model") + 1] == "haiku"
    assert seen["cmd"][seen["cmd"].index("--max-budget-usd") + 1] == "0.30"


def test_main_blank_model_falls_back(monkeypatch, tmp_path, captured):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return FakeProc(stdout=json.dumps({"subtype": "success", "result": "x"}))

    monkeypatch.setattr(subprocess, "run", fake_run)
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md"), CLAUDE_MODEL="   "), cwd=tmp_path)
    assert seen["cmd"][seen["cmd"].index("--model") + 1] == run.DEFAULT_MODEL


def test_main_task_whitespace_trimmed(monkeypatch, tmp_path, captured):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return FakeProc(stdout=json.dumps({"subtype": "success", "result": "x"}))

    monkeypatch.setattr(subprocess, "run", fake_run)
    run.main(env=base_env(TASK_PROMPT="   build it   ", MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert seen["cmd"][-1] == "build it"


def test_main_start_message_sent(monkeypatch, tmp_path, captured):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=json.dumps({"subtype": "success"})))
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert captured[0].startswith("Agent started")


def test_main_empty_output_is_failure(monkeypatch, tmp_path, captured):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout="", returncode=0))
    assert run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path) == 1


def test_main_exit_zero_but_error_json_is_failure(monkeypatch, tmp_path, captured):
    out = json.dumps({"subtype": "success", "is_error": True})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out, returncode=0))
    assert run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path) == 1


def test_main_nonzero_exit_with_ok_json_is_failure(monkeypatch, tmp_path, captured):
    out = json.dumps({"subtype": "success", "result": "x"})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out, returncode=2))
    assert run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path) == 1


def test_main_stderr_used_when_no_json(monkeypatch, tmp_path, captured):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout="", stderr="crash here", returncode=1))
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert "crash here" in captured[-1]


def test_main_final_message_contains_cost(monkeypatch, tmp_path, captured):
    out = json.dumps({"subtype": "success", "result": "ok", "total_cost_usd": 0.42, "num_turns": 2})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out))
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert "Cost: $0.42" in captured[-1]


def test_main_memory_default_path(monkeypatch, tmp_path, captured):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=json.dumps({"subtype": "success"})))
    monkeypatch.chdir(tmp_path)
    run.main(env=base_env(), cwd=tmp_path)
    assert (tmp_path / "memory.md").exists()


def test_main_detail_redacted_before_memory(monkeypatch, tmp_path, captured):
    out = json.dumps({"subtype": "success", "result": "token is sk-ant-test-value-12345"})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=out))
    mem = tmp_path / "memory.md"
    run.main(env=base_env(MEMORY_FILE=str(mem)), cwd=tmp_path)
    assert "sk-ant-test-value-12345" not in mem.read_text(encoding="utf-8")


def test_main_returns_int(monkeypatch, tmp_path, captured):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=json.dumps({"subtype": "success"})))
    assert isinstance(run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path), int)


def test_main_timeout_setting_passed(monkeypatch, tmp_path, captured):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["timeout"] = kwargs["timeout"]
        return FakeProc(stdout=json.dumps({"subtype": "success"}))

    monkeypatch.setattr(subprocess, "run", fake_run)
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert seen["timeout"] == run.TIMEOUT_SECONDS


def test_main_capture_output_used(monkeypatch, tmp_path, captured):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen.update(kwargs)
        return FakeProc(stdout=json.dumps({"subtype": "success"}))

    monkeypatch.setattr(subprocess, "run", fake_run)
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert seen["capture_output"] is True and seen["text"] is True


def test_main_summary_printed(monkeypatch, tmp_path, capsys, captured):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: FakeProc(stdout=json.dumps({"subtype": "success", "result": "printed-result"})))
    run.main(env=base_env(MEMORY_FILE=str(tmp_path / "m.md")), cwd=tmp_path)
    assert "printed-result" in capsys.readouterr().out
