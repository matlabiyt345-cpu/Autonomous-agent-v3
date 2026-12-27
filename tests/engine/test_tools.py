import os, sys, tempfile, pathlib, subprocess, json
ROOT = pathlib.Path(__file__).resolve().parents[2]
work = pathlib.Path(tempfile.mkdtemp()); os.chdir(work); sys.path.insert(0, str(ROOT))
for k in list(os.environ):
    if k.endswith(("_KEY", "_KEYS", "_TOKEN")): os.environ.pop(k)
subprocess.run("git init -q -b main && git config user.email t@t && git config user.name t", shell=True, check=True)
import shutil; shutil.copytree(ROOT / ".claude" / "skills", work / ".claude" / "skills") if (ROOT / ".claude" / "skills").exists() else None
from agent.state import State
from agent.tools import REGISTRY
st = State(approval=lambda d: False)
call = lambda n, **a: REGISTRY[n].fn(st, **a)
def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: sys.exit(1)

# write + lint
(work / "app.py").write_text("def add(a, b):\n    return a - b\n\n\ndef main():\n    if True:\n        print(add(1, 2))\n")
r = call("read_file", path="app.py", offset=5, limit=2)
ok(r["ok"] and r["total_lines"] == 7 and "main" in r["content"] and "offset=7" in r["content"], "read_file range + pagination hint")
r = call("edit_file", path="app.py", old_text="return a - b", new_text="return a + b")
ok(r["ok"] and "+    return a + b" in r["diff"] and st.dirty_since_verify, "edit_file exact + diff + dirty flag")
# multi-line replacement of an indented single line keeps indentation
r = call("edit_file", path="app.py", old_text="print(add(1, 2))", new_text="print(add(1, 2))\nprint('done')")
ok(r["ok"] and "        print('done')" in (work / "app.py").read_text(), "multi-line new_text inherits indentation")
# real indentation drift: model wrote the block with column-0 base indent
r = call("edit_file", path="app.py", old_text="if True:\n    print(add(1, 2))\n    print('done')", new_text="if True:\n    print(add(1, 2))")
txt = (work / "app.py").read_text()
ok(r["ok"] and "whitespace" in r.get("note", "") and "    if True:\n        print(add(1, 2))\n" in txt and "done" not in txt, "whitespace-tolerant match re-indents to the file")
# ambiguous
(work / "dup.txt").write_text("x = 1\nx = 1\n")
r = call("edit_file", path="dup.txt", old_text="x = 1", new_text="x = 2")
ok(not r["ok"] and "2 places" in r["error"], "ambiguous match rejected with line numbers")
r = call("edit_file", path="dup.txt", old_text="x = 1", new_text="x = 2", replace_all=True)
ok(r["ok"] and (work / "dup.txt").read_text() == "x = 2\nx = 2\n", "replace_all")
# not found -> hint
r = call("edit_file", path="app.py", old_text="def ad(a, b):", new_text="def ad(a):")
ok(not r["ok"] and "Closest lines" in r["error"], "not-found error carries closest-line hint")
# atomic multi-edit: second fails -> nothing written
before = (work / "app.py").read_text()
r = call("edit_file", path="app.py", edits=[{"old_text": "def main", "new_text": "def run"}, {"old_text": "NOPE", "new_text": "x"}])
ok(not r["ok"] and (work / "app.py").read_text() == before, "multi-edit is atomic")
# syntax error feedback
r = call("edit_file", path="app.py", old_text="return a + b", new_text="return a +")
ok(r["ok"] and "SYNTAX ERROR" in r.get("lint", ""), "syntax error reported immediately after edit")
call("edit_file", path="app.py", old_text="return a +", new_text="return a + b")
# verify_cmd rollback
snap = (work / "app.py").read_text()
r = call("edit_file", path="app.py", old_text="return a + b", new_text="return 0", verify_cmd=["python3", "-c", "import sys; sys.exit(3)"])
ok(not r["ok"] and (work / "app.py").read_text() == snap, "verify_cmd failure rolls back")
# path safety & sensitive
ok(not call("read_file", path="../../etc/passwd")["ok"], "path traversal blocked")
(work / ".env").write_text("SECRET=1")
ok(not call("read_file", path=".env")["ok"] and not call("write_file", path=".env", content="x")["ok"], ".env read/write blocked")
# workflow edit needs approval (denied)
(work / ".github/workflows").mkdir(parents=True); (work / ".github/workflows/a.yml").write_text("name: a\n")
ok(not call("edit_file", path=".github/workflows/a.yml", old_text="a", new_text="b")["ok"], "workflow edit requires approval")
# grep/glob
(work / "sub").mkdir(); (work / "sub/util.py").write_text("def helper():\n    return 42\n")
(work / "node_modules/x").mkdir(parents=True); (work / "node_modules/x/bad.py").write_text("def helper(): pass\n")
r = call("grep", pattern=r"def\s+helper", path=".", glob="*.py")
ok(r["ok"] and any("sub/util.py:1" in x for x in r["results"]) and not any("node_modules" in x for x in r["results"]), "grep finds match, ignores node_modules")
r = call("grep", pattern="helper", path="sub", files_only=True); ok(r["results"] == ["sub/util.py"], "grep files_only")
r = call("glob", pattern="**/*.py"); ok("sub/util.py" in r["files"] and "app.py" in r["files"] and not any("node_modules" in f for f in r["files"]), "glob **/*.py")
r = call("glob", pattern="dup*.txt"); ok(r["files"] == ["dup.txt"], "glob bare pattern is recursive")
# SSRF guard
ok(not call("web_fetch", url="http://169.254.169.254/latest/meta-data")["ok"], "SSRF: metadata IP blocked")
ok("blocked" in call("web_fetch", url="http://127.0.0.1:8080/")["error"], "SSRF: loopback blocked")
ok(not call("web_fetch", url="file:///etc/passwd")["ok"], "non-http scheme blocked")
# todo + git
r = call("todo_write", items=[{"text": "a", "status": "in_progress"}, {"text": "b", "status": "weird"}]); ok(r["ok"] and st.todos[1]["status"] == "pending", "todo_write normalises status")
ok(call("git_branch", name="agent/test")["ok"], "git_branch")
r = call("git_commit", message="test commit")
tracked = subprocess.run(["git", "ls-files"], capture_output=True, text=True).stdout.split()
ok(r["ok"] and ".env" not in tracked and "app.py" in tracked and r.get("unstaged_sensitive") == [".env"], "git_commit stages code, drops .env")
ok(not call("git_push", branch="main")["ok"], "push to main needs approval (denied)")
ok(not call("git_pr", title="t")["ok"], "git_pr without token fails cleanly")
# verify detection
r = call("verify"); ok(r["ok"] and st.verified_ok and not st.dirty_since_verify, "verify passes on valid python")
(work / "broken.py").write_text("def x(:\n")
r = call("verify"); ok(not r["ok"] and r["results"][0]["check"] == "python syntax", "verify catches syntax error")
(work / "broken.py").unlink()
(work / ".agent.json").write_text(json.dumps({"verify": ["true", "test -f app.py"]}))
r = call("verify"); ok(r["ok"] and len(r["results"]) == 2, ".agent.json overrides verify commands")
# terminal
r = call("terminal", cmd="echo hello > t.txt"); ok(r["ok"] and st.dirty_since_verify, "terminal mutation marks dirty")
ok(not call("terminal", cmd="printenv")["ok"], "terminal blocks env dump")
# batch protocol validation
from agent.main import validate_decision
ok(validate_decision({"calls": [{"tool": "grep", "args": {}}]}) is None, "read-only batch accepted")
ok("not read-only" in validate_decision({"calls": [{"tool": "terminal", "args": {}}]}), "mutating tool rejected in batch")
ok(validate_decision({"tool": "bogus"}).startswith("unknown tool"), "unknown tool rejected")
# skills
if (work / ".claude" / "skills").exists():
    r = call("list_skills"); names = [s["name"] for s in r["skills"]]
    ok(len(names) >= 5, f"skills discovered: {names}")
    r = call("use_skill", name=names[0]); ok(r["ok"] and "/mnt/skills" not in r["instructions"], f"use_skill({names[0]}) loads and rewrites sandbox paths")
print("TOOL TESTS PASSED")
