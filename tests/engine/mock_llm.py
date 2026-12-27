"""Tiny local server that imitates DeepSeek / Groq (OpenAI-style) and Gemini endpoints for offline tests."""
import json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

VALID = {"deepseek": {"sk-ds-1", "abcd1234ds"}, "groq": {"gsk_g1", "gsk_g2"}, "gemini": {"AIzaG1"}}
MODELS = {
    "deepseek": ["deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash-vision-exp"],
    "groq": ["llama-3.3-70b-versatile", "whisper-large-v3", "qwen/qwen3-32b", "openai/gpt-oss-120b", "llama-guard-4-12b"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.5-flash-lite", "text-embedding-004", "imagen-4.0"],
}
STATE = {"script": {}, "fail": {}, "log": []}   # script[provider] -> list of replies; fail[provider] -> list of (status, body)

def reply_for(provider):
    q = STATE["script"].get(provider) or []
    return q.pop(0) if q else json.dumps({"thought": "default", "tool": "done", "args": {"summary": "mock done"}})

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj, headers=None):
        b = json.dumps(obj).encode() if not isinstance(obj, (bytes, str)) else (obj.encode() if isinstance(obj, str) else obj)
        self.send_response(code); self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)
    def _provider(self):
        return self.path.split("/")[1]
    def _auth(self, p):
        key = self.headers.get("Authorization", "").replace("Bearer ", "") or self.headers.get("x-goog-api-key", "")
        return key in VALID[p], key
    def do_GET(self):
        p = self._provider(); ok, key = self._auth(p)
        if not ok: return self._send(401 if p != "gemini" else 400, {"error": "invalid api key"})
        if p == "gemini":
            return self._send(200, {"models": [{"name": "models/" + m, "supportedGenerationMethods": ["generateContent"] if "embedding" not in m else ["embedContent"]} for m in MODELS[p]]})
        self._send(200, {"data": [{"id": m} for m in MODELS[p]]})
    def do_POST(self):
        p = self._provider(); ok, key = self._auth(p)
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n) or b"{}")
        STATE["log"].append((p, key, self.path, body))
        if not ok: return self._send(401, {"error": {"message": "Incorrect API key provided"}})
        f = STATE["fail"].get(p) or []
        if f:
            status, msg = f.pop(0)
            return self._send(status, {"error": {"message": msg}}, {"retry-after": "1"})
        text = reply_for(p)
        if p == "gemini":
            return self._send(200, {"candidates": [{"content": {"parts": [{"text": text}]}}], "usageMetadata": {"totalTokenCount": 10}})
        self._send(200, {"choices": [{"message": {"content": text}}], "usage": {"total_tokens": 10}})

def start(port=0):
    srv = HTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
