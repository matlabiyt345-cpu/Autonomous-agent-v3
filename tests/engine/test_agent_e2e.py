"""End-to-end: real agent loop + real tools + real HTTP, with a scripted fake provider (no keys, no internet)."""
import os, sys, json, tempfile, pathlib, subprocess
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests" / "engine"))
import mock_llm
srv, base = mock_llm.start()
work = pathlib.Path(tempfile.mkdtemp()); os.chdir(work)
for k in list(os.environ):
    if k.endswith(("_KEY", "_KEYS", "_TOKEN", "_CHAT_ID", "CLOUDFLARE_URL")): os.environ.pop(k)
os.environ.update(DEEPSEEK_BASE_URL=base + "/deepseek", DEEPSEEK_API_KEY="sk-ds-1", TASK_PROMPT="Fix the bug in calc.add so the tests pass",
                  AGENT_GIT_MODE="pr", LLM_MODE="deepseek")
run = lambda c: subprocess.run(c, shell=True, check=True, capture_output=True)
run("git init -q -b main && git config user.email t@t && git config user.name t")
pathlib.Path("calc.py").write_text("def add(a, b):\n    return a - b\n")
pathlib.Path("tests").mkdir(); pathlib.Path("tests/test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
pathlib.Path("agent_memory.json").write_text('{"version":1,"lessons":["old lesson"],"runs":[]}')
run("git add -A && git commit -q -m init")

S = lambda tool, **a: json.dumps({"thought": f"step {tool}", "tool": tool, "args": a})
mock_llm.STATE["script"]["deepseek"] = [
    S("todo_write", items=[{"text": "find bug", "status": "in_progress"}, {"text": "fix + verify", "status": "pending"}]),
    json.dumps({"thought": "explore", "calls": [{"tool": "grep", "args": {"pattern": "def add"}}, {"tool": "read_file", "args": {"path": "calc.py"}}]}),
    "Sure! Here is my answer (oops not JSON)",                                   # garbage -> auto-retry
    S("edit_file", path="calc.py", old_text="    return a - b", new_text="    return a +"),    # introduces syntax error
    S("edit_file", path="calc.py", old_text="    return a +", new_text="    return a + b"),  # fixes it from lint feedback
    S("done", summary="premature: fixed add"),                                    # -> nudged to verify
    S("verify"),
    S("done", summary="premature again"),                                         # -> nudged to commit (pr mode)
    S("git_branch", name="agent/fix-add"),
    S("git_commit", message="Fix add() to sum its arguments"),
    S("done", summary="Fixed calc.add (a - b -> a + b); pytest passes; committed on agent/fix-add", lesson="Run verify before done"),
]
import agent.main as m
rc = m.main()
ok = lambda c, msg: print(("PASS " if c else "FAIL ") + msg) or (c or sys.exit(1))
ok(rc == 0, "agent finished successfully (exit 0)")
ok(pathlib.Path("calc.py").read_text() == "def add(a, b):\n    return a + b\n", "bug fixed on disk")
ok(subprocess.run("python3 -m pytest -q -p no:cacheprovider", shell=True, capture_output=True).returncode == 0, "pytest passes after agent run")
ok(run("git rev-parse --abbrev-ref HEAD").stdout.decode().strip() == "agent/fix-add" and "Fix add()" in run("git log -1 --format=%s").stdout.decode(), "work committed on agent/fix-add")
mem = json.loads(pathlib.Path("agent_memory.json").read_text())
ok(mem["runs"][-1]["status"] == "success" and "Run verify before done" in mem["lessons"] and "old lesson" in mem["lessons"], "memory updated, old lessons kept")
seen = [b[3] for b in mock_llm.STATE["log"] if b[0] == "deepseek"]
ok(all(x["model"] == "deepseek-flash" for x in seen), f"all {len(seen)} requests used model deepseek-flash")
last = seen[-1]["messages"][-1]["content"]
ok("--- STATE ---" in last and "FILES CHANGED: calc.py" in last and "VERIFIED since last change: yes" in last, "state block (plan/changed/verified) injected each turn")
ok(any("INVALID RESPONSE" in x["messages"][-1]["content"] for x in seen), "garbage reply triggered a self-correction retry")
print("E2E PASSED")
