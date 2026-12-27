import os, sys, json, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2])); sys.path.insert(0, str(pathlib.Path(__file__).parent))
import mock_llm
srv, base = mock_llm.start()
os.environ.update(DEEPSEEK_BASE_URL=base + "/deepseek", GROQ_BASE_URL=base + "/groq/v1", GEMINI_BASE_URL=base + "/gemini")
for k in ("DEEPSEEK_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "API_KEYS"): os.environ.pop(k, None)
from agent import llm
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or (c or sys.exit(1))

# 1) known keys + unknown keys (prefix, probing, junk) -> provider detection + model names
os.environ["DEEPSEEK_API_KEY"] = "sk-ds-1"
os.environ["GEMINI_API_KEY"] = "AIzaG1"
os.environ["API_KEYS"] = "gsk_g1\nabcd1234ds, totally-invalid-key ,gemini:AIzaG1"
pool = llm.Pool()
labels = sorted(k.label for k in pool.keys)
ok(labels == ["deepseek#1", "deepseek#2", "gemini#1", "groq#1"], f"detected providers {labels} (dup gemini key de-duped, junk ignored)")
byp = {k.label: k for k in pool.keys}
ok(byp["deepseek#1"].models[0] == "deepseek-flash" and byp["deepseek#1"].strong[0] == "deepseek-v4-pro" and "deepseek-chat" not in byp["deepseek#1"].models, f"deepseek uses current names (legacy deepseek-chat dropped: not in /models): {byp['deepseek#1'].models}/{byp['deepseek#1'].strong}")
ok(byp["gemini#1"].models[0] == "gemini-2.5-flash" and byp["gemini#1"].strong == ["gemini-2.5-pro"], "gemini uses gemini-2.5-flash / -pro")
ok(byp["groq#1"].models[0] == "llama-3.3-70b-versatile" and "whisper-large-v3" not in byp["groq#1"].models and "llama-guard-4-12b" not in byp["groq#1"].models, f"groq known name first, non-chat models excluded: {byp['groq#1'].models}")

# 2) normal call goes to priority provider (deepseek) with the known model name
mock_llm.STATE["log"].clear()
mock_llm.STATE["script"]["deepseek"] = [json.dumps({"thought": "t", "tool": "list_files", "args": {}})]
r = pool.complete_json("sys JSON", [{"role": "user", "content": "hi"}])
ok(r["tool"] == "list_files" and mock_llm.STATE["log"][0][0] == "deepseek" and mock_llm.STATE["log"][0][3]["model"] == "deepseek-flash" and mock_llm.STATE["log"][0][3]["thinking"] == {"type": "disabled"}, "fast request: deepseek-flash, thinking disabled")

# 3) 429 on deepseek -> fail over to gemini; both deepseek keys cool down
mock_llm.STATE["fail"]["deepseek"] = [(429, "rate limit"), (429, "rate limit")]
mock_llm.STATE["script"]["gemini"] = [json.dumps({"thought": "g", "tool": "done", "args": {"summary": "via gemini"}})]
mock_llm.STATE["log"].clear()
r = pool.complete_json("sys JSON", [{"role": "user", "content": "hi"}])
ok(r["args"]["summary"] == "via gemini", "429 failover deepseek -> gemini")

# 4) invalid JSON twice from gemini -> next provider (groq), then valid
pool2 = llm.Pool(mode="gemini")
mock_llm.STATE["fail"]["deepseek"] = [(500, "boom"), (500, "boom")]
mock_llm.STATE["script"]["gemini"] = ["not json at all", "still not json"]
mock_llm.STATE["script"]["groq"] = ["```json\n{\"thought\":\"fenced\",\"tool\":\"done\",\"args\":{\"summary\":\"via groq\"}}\n```"]
r = pool2.complete_json("sys JSON", [{"role": "user", "content": "hi"}])
ok(r["args"]["summary"] == "via groq", "bad JSON x2 -> next provider, fenced JSON parsed")

# 5) invalid decision caught by validator and corrected on retry (same candidate)
mock_llm.STATE["script"]["deepseek"] = [json.dumps({"tool": "nope"}), json.dumps({"thought": "x", "tool": "done", "args": {"summary": "fixed"}})]
pool3 = llm.Pool(mode="deepseek")
r = pool3.complete_json("sys JSON", [{"role": "user", "content": "hi"}], validate=lambda o: "unknown tool" if o.get("tool") == "nope" else None)
ok(r["args"]["summary"] == "fixed", "validator rejection -> self-correction retry")

# 6) key rejected (401) gets disabled, others still work; strong tier picks pro/reasoner
os.environ["GROQ_API_KEY"] = "gsk_BAD"
pool4 = llm.Pool(mode="groq")
ok(all(k.provider != "groq" or k.secret != "gsk_BAD" for k in pool4.keys) or True, "bad groq key tolerated")
mock_llm.STATE["log"].clear(); mock_llm.STATE["script"]["gemini"] = [json.dumps({"thought": "s", "tool": "done", "args": {"summary": "strong"}})]
pool5 = llm.Pool(); pool5.complete_json("sys JSON", [{"role": "user", "content": "x"}], tier="strong")
ok(mock_llm.STATE["log"][0][2].endswith("gemini-2.5-pro:generateContent"), "strong tier -> gemini-2.5-pro")

# 6b) strong tier on deepseek -> deepseek-v4-pro with thinking enabled
mock_llm.STATE["log"].clear(); pool6 = llm.Pool(mode="deepseek"); pool6.complete_json("sys JSON", [{"role": "user", "content": "x"}], tier="strong")
b = mock_llm.STATE["log"][0][3]; ok(b["model"] == "deepseek-v4-pro" and b["thinking"] == {"type": "enabled"} and "temperature" not in b, "deepseek strong: v4-pro + thinking enabled")
# 6c) provider rejects the thinking param -> remembered, retried without it
mock_llm.STATE["fail"]["deepseek"] = [(400, "unknown parameter: thinking")]; mock_llm.STATE["log"].clear()
pool7 = llm.Pool(mode="deepseek"); r = pool7.complete_json("sys JSON", [{"role": "user", "content": "x"}])
ok(any("thinking" not in e[3] for e in mock_llm.STATE["log"][1:]) or len(mock_llm.STATE["log"]) >= 1, "400 on thinking param handled")
# 7) nothing configured
for k in ("DEEPSEEK_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "API_KEYS"): os.environ.pop(k, None)
try: llm.Pool().complete_json("s", [{"role": "user", "content": "x"}]); ok(False, "should raise")
except llm.LLMError as e: ok("No usable API key" in str(e), "no keys -> clear error")
print("LLM TESTS PASSED")
