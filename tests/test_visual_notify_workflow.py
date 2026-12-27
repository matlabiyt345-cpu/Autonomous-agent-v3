import io
import subprocess
import urllib.error
from pathlib import Path

import pytest

from agent import notify, visual

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "agent_runner.yml"


# ---------- visual.py (1-25) ----------
@pytest.mark.parametrize("duration,count,expected", [
    (10.0, 3, [2.0, 5.0, 8.0]),
    (10.0, 1, [2.0]),
    (10.0, 2, [2.0, 5.0]),
    (10.0, 9, [2.0, 5.0, 8.0]),
    (10.0, 0, [2.0]),
    (-5.0, 3, None),
])
def test_timestamps(duration, count, expected):
    got = visual.timestamps(duration, count)
    if expected is None:
        assert len(got) == 3 and all(t > 0 for t in got)
    else:
        assert got == expected


def test_timestamps_never_empty():
    assert len(visual.timestamps(0.0, 3)) == 3


def test_timestamps_count_non_int():
    assert len(visual.timestamps(4.0, 2)) == 2


def test_ffmpeg_command_shape():
    cmd = visual.ffmpeg_command(Path("a.mp4"), 1.5, Path("o.jpg"))
    assert cmd[0] == "ffmpeg" and "-frames:v" in cmd and cmd[-1] == "o.jpg"


def test_ffmpeg_command_timestamp_present():
    cmd = visual.ffmpeg_command(Path("a.mp4"), 2.25, Path("o.jpg"))
    assert cmd[cmd.index("-ss") + 1] == "2.25"


def test_ffmpeg_command_input_present():
    cmd = visual.ffmpeg_command(Path("a.mp4"), 1.0, Path("o.jpg"))
    assert cmd[cmd.index("-i") + 1] == "a.mp4"


def test_ffmpeg_command_is_list_not_shell():
    assert all(isinstance(p, str) for p in visual.ffmpeg_command(Path("a b.mp4"), 1, Path("o.jpg")))


def test_extract_image_returns_same_file(tmp_path):
    img = tmp_path / "pic.png"
    img.write_bytes(b"x")
    assert visual.extract_frames(str(img)) == [img]


def test_extract_jpeg_returns_same_file(tmp_path):
    img = tmp_path / "pic.JPEG"
    img.write_bytes(b"x")
    assert visual.extract_frames(str(img)) == [img]


def test_extract_missing_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        visual.extract_frames(str(tmp_path / "nope.mp4"))


def test_extract_directory_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        visual.extract_frames(str(tmp_path))


def test_probe_duration_fallback_when_ffprobe_missing(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise FileNotFoundError("ffprobe")
    monkeypatch.setattr(subprocess, "run", boom)
    assert visual.probe_duration(tmp_path / "v.mp4") == visual.DEFAULT_DURATION


def test_probe_duration_parses_output(monkeypatch, tmp_path):
    class P:
        returncode = 0
        stdout = "12.5\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: P())
    assert visual.probe_duration(tmp_path / "v.mp4") == 12.5


def test_probe_duration_bad_output_fallback(monkeypatch, tmp_path):
    class P:
        returncode = 0
        stdout = "N/A\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: P())
    assert visual.probe_duration(tmp_path / "v.mp4") == visual.DEFAULT_DURATION


def test_probe_duration_nonzero_exit_fallback(monkeypatch, tmp_path):
    class P:
        returncode = 1
        stdout = ""
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: P())
    assert visual.probe_duration(tmp_path / "v.mp4") == visual.DEFAULT_DURATION


def test_probe_duration_timeout_fallback(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="ffprobe", timeout=1)
    monkeypatch.setattr(subprocess, "run", boom)
    assert visual.probe_duration(tmp_path / "v.mp4") == visual.DEFAULT_DURATION


def test_extract_frames_raises_when_none_extracted(monkeypatch, tmp_path):
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"x")

    class Fail:
        returncode = 1
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Fail())
    monkeypatch.setattr(visual, "probe_duration", lambda p: 5.0)
    with pytest.raises(RuntimeError):
        visual.extract_frames(str(vid), out_dir=str(tmp_path / "frames"))


def test_extract_frames_success_path(monkeypatch, tmp_path):
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"x")
    out_dir = tmp_path / "frames"

    class Ok:
        returncode = 0

    def fake_run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"jpg")
        return Ok()

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(visual, "probe_duration", lambda p: 10.0)
    frames = visual.extract_frames(str(vid), out_dir=str(out_dir), count=3)
    assert len(frames) == 3 and all(f.exists() for f in frames)


def test_extract_frames_clears_old_output(monkeypatch, tmp_path):
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"x")
    out_dir = tmp_path / "frames"
    out_dir.mkdir()
    stale = out_dir / "stale.jpg"
    stale.write_bytes(b"old")

    class Ok:
        returncode = 0
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: (Path(cmd[-1]).write_bytes(b"j"), Ok())[1])
    monkeypatch.setattr(visual, "probe_duration", lambda p: 10.0)
    visual.extract_frames(str(vid), out_dir=str(out_dir), count=1)
    assert not stale.exists()


def test_main_prints_frames(monkeypatch, tmp_path, capsys):
    img = tmp_path / "p.png"
    img.write_bytes(b"x")
    assert visual.main([str(img)]) == 0
    assert str(img) in capsys.readouterr().out


def test_main_returns_one_on_error(tmp_path, capsys):
    assert visual.main([str(tmp_path / "missing.mp4")]) == 1
    assert "visual check failed" in capsys.readouterr().err


# ---------- notify.py (26-45) ----------
class FakeResp:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_send_without_config_returns_false():
    assert notify.send_message("hi", env={}) is False


def test_send_without_chat_id_returns_false():
    assert notify.send_message("hi", env={"TELEGRAM_BOT_TOKEN": "123456:abcdef"}) is False


def test_send_success(monkeypatch):
    sent = {}

    def fake_open(req, timeout):
        sent["url"] = req.full_url
        sent["data"] = req.data.decode()
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    assert notify.send_message("hello", env=env) is True
    assert "/bot123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ/sendMessage" in sent["url"]
    assert "chat_id=42" in sent["data"]


def test_send_redacts_secret_before_sending(monkeypatch):
    sent = {}

    def fake_open(req, timeout):
        sent["data"] = req.data.decode()
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42",
           "ANTHROPIC_API_KEY": "sk-ant-secret-987654"}
    notify.send_message("key is sk-ant-secret-987654", env=env)
    assert "sk-ant-secret-987654" not in sent["data"]


def test_send_truncates_long_message(monkeypatch):
    sent = {}

    def fake_open(req, timeout):
        sent["data"] = req.data.decode()
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    notify.send_message("a" * 9000, env=env)
    assert len(sent["data"]) < 4300


def test_send_empty_text_gets_placeholder(monkeypatch):
    sent = {}

    def fake_open(req, timeout):
        sent["data"] = req.data.decode()
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    notify.send_message("   ", env=env)
    assert "empty+message" in sent["data"] or "empty%20message" in sent["data"]


def test_send_http_error_returns_false(monkeypatch, capsys):
    def fake_open(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    assert notify.send_message("x", env=env) is False


def test_send_error_log_does_not_contain_token(monkeypatch, capsys):
    token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ"

    def fake_open(req, timeout):
        raise OSError(f"connection failed for {req.full_url}")

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    notify.send_message("x", env={"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": "42"})
    err = capsys.readouterr().err
    assert token not in err
    assert "OSError" in err


def test_send_non_2xx_returns_false(monkeypatch):
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda req, timeout: FakeResp(500))
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    assert notify.send_message("x", env=env) is False


def test_send_uses_post(monkeypatch):
    seen = {}

    def fake_open(req, timeout):
        seen["method"] = req.get_method()
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    notify.send_message("x", env=env)
    assert seen["method"] == "POST"


def test_send_timeout_set(monkeypatch):
    seen = {}

    def fake_open(req, timeout):
        seen["timeout"] = timeout
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    notify.send_message("x", env=env)
    assert seen["timeout"] == 20


def test_send_whitespace_token_treated_as_missing():
    assert notify.send_message("x", env={"TELEGRAM_BOT_TOKEN": "   ", "TELEGRAM_CHAT_ID": "1"}) is False


def test_send_unicode_message(monkeypatch):
    sent = {}

    def fake_open(req, timeout):
        sent["data"] = req.data.decode()
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    notify.send_message("नमस्ते", env=env)
    assert "%E0%A4%A8" in sent["data"]


def test_send_message_limit_constant():
    assert notify.MAX_CHARS == 4000


def test_notify_module_exposes_send_message():
    assert callable(notify.send_message)


def test_send_message_returns_bool(monkeypatch):
    monkeypatch.setattr(notify.urllib.request, "urlopen", lambda req, timeout: FakeResp(200))
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": "42"}
    assert isinstance(notify.send_message("x", env=env), bool)


def test_send_chat_id_stripped(monkeypatch):
    sent = {}

    def fake_open(req, timeout):
        sent["data"] = req.data.decode()
        return FakeResp(200)

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake_open)
    env = {"TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ", "TELEGRAM_CHAT_ID": " 42 "}
    notify.send_message("x", env=env)
    assert "chat_id=42&" in sent["data"]


# ---------- workflow and repository checks (46-100) ----------
def workflow_text():
    return WORKFLOW.read_text(encoding="utf-8")


def test_workflow_file_exists():
    assert WORKFLOW.exists()


def test_workflow_has_workflow_dispatch():
    assert "workflow_dispatch:" in workflow_text()


def test_workflow_has_repository_dispatch_telegram():
    text = workflow_text()
    assert "repository_dispatch:" in text and "telegram_command" in text


def test_workflow_uses_anthropic_secret():
    assert "secrets.ANTHROPIC_API_KEY" in workflow_text()


def test_workflow_passes_gemini_secret_to_builtin_engine():
    assert "secrets.GEMINI_API_KEY" in workflow_text()

def test_workflow_passes_groq_deepseek_and_unknown_keys():
    text = workflow_text()
    for name in ("GROQ_API_KEY", "DEEPSEEK_API_KEY", "API_KEYS"):
        assert f"secrets.{name}" in text

def test_workflow_pins_claude_cli_version():
    assert "@anthropic-ai/claude-code@2.1.19" in workflow_text()


def test_workflow_does_not_gate_agent_on_repo_tests():
    # a failing test suite must not stop the agent from running (it may be asked to fix it);
    # tests run in the separate tests.yml workflow instead
    assert "python -m pytest -q" not in workflow_text()
    assert "python -m pytest -q" in (ROOT / ".github" / "workflows" / "tests.yml").read_text()

def test_workflow_runs_agent_entry():
    assert "python -m agent.entry" in workflow_text()

def test_workflow_concurrency_group_set():
    assert "concurrency:" in workflow_text()


def test_workflow_cancel_in_progress_false():
    assert "cancel-in-progress: false" in workflow_text()


def test_workflow_timeout_set():
    assert "timeout-minutes: 45" in workflow_text()

def test_workflow_permissions_contents_write():
    assert "contents: write" in workflow_text()


def test_workflow_memory_commit_skips_ci():
    assert "[skip ci]" in workflow_text()


def test_workflow_commits_both_memory_files_on_base_branch():
    text = workflow_text()
    assert "memory.md" in text and "agent_memory.json" in text
    assert 'git checkout -f "${GITHUB_REF_NAME}"' in text   # never push an agent PR branch to main

def test_workflow_uploads_patch_artifact():
    assert "upload-artifact@v4" in workflow_text()


def test_workflow_has_no_secret_echo():
    text = workflow_text()
    assert "echo ${{ secrets" not in text


def test_workflow_mode_and_engine_choices():
    text = workflow_text()
    for name in ("auto", "deepseek", "gemini", "groq", "fast", "strong", "claude-code", "builtin", "pr", "none"):
        assert f"{name}" in text and f"options: [" in text

def test_workflow_does_not_bypass_permissions():
    assert "bypassPermissions" not in workflow_text()
    assert "dangerously-skip-permissions" not in workflow_text()


def test_workflow_installs_ffmpeg_step():
    assert "ffmpeg" in workflow_text()


def test_workflow_node_setup():
    assert "setup-node@v4" in workflow_text()


def test_workflow_python_311():
    assert 'python-version: "3.11"' in workflow_text()


def test_workflow_full_history_for_git_tools():
    assert "fetch-depth: 0" in workflow_text()

def test_workflow_max_budget_set():
    assert "MAX_BUDGET_USD" in workflow_text()


def test_workflow_patch_step_always_runs():
    assert workflow_text().count("if: always()") >= 2


def test_repo_has_claude_md():
    assert (ROOT / "CLAUDE.md").exists()


def test_repo_has_memory_md():
    assert (ROOT / "memory.md").exists()


def test_repo_has_settings_json_valid():
    import json
    data = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "PreToolUse" in data["hooks"]


def test_settings_deny_env_reads():
    import json
    data = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "Read(./.env)" in data["permissions"]["deny"]


def test_settings_hook_matcher_covers_bash_and_writes():
    import json
    matcher = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"][0]["matcher"]
    for name in ("Bash", "Write", "Edit", "MultiEdit"):
        assert name in matcher


def test_settings_hook_uses_project_dir():
    text = (ROOT / ".claude" / "settings.json").read_text(encoding="utf-8")
    assert "$CLAUDE_PROJECT_DIR" in text


def test_guard_script_exists():
    assert (ROOT / ".claude" / "hooks" / "guard.py").exists()


def test_memory_md_has_sections():
    text = (ROOT / "memory.md").read_text(encoding="utf-8")
    assert "## Lessons" in text and "## Run log" in text


def test_claude_md_mentions_memory():
    assert "memory.md" in (ROOT / "CLAUDE.md").read_text(encoding="utf-8")


def test_gitignore_excludes_env():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines and ".env.*" in lines


def test_gitignore_excludes_pycache():
    assert "__pycache__/" in (ROOT / ".gitignore").read_text(encoding="utf-8")


def test_requirements_has_no_gemini_or_groq():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "google" not in text and "groq" not in text


def test_requirements_dev_has_pytest():
    assert "pytest" in (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")


def test_gemini_api_only_used_by_builtin_modules():
    allowed = {"llm.py", "visual_check.py"}
    for path in (ROOT / "agent").rglob("*.py"):
        if "generativelanguage" in path.read_text(encoding="utf-8"):
            assert path.name in allowed, path

def test_groq_api_only_used_by_llm_router():
    for path in (ROOT / "agent").rglob("*.py"):
        if "api.groq.com" in path.read_text(encoding="utf-8"):
            assert path.name == "llm.py", path

def test_no_key_in_url_pattern_in_package():
    for path in (ROOT / "agent").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "?key=" not in text, path.name


def test_package_init_exists():
    assert (ROOT / "agent" / "__init__.py").exists()


def test_all_python_modules_compile():
    import py_compile
    for path in list((ROOT / "agent").glob("*.py")) + list((ROOT / ".claude" / "hooks").glob("*.py")):
        py_compile.compile(str(path), doraise=True)


def test_readme_exists():
    assert (ROOT / "README.md").exists()


def test_skills_directory_has_skill_md():
    skills = list((ROOT / ".claude" / "skills").glob("*/SKILL.md"))
    assert len(skills) >= 3
