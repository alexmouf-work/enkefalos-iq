"""A stand-in for llama-server: the same endpoints, with scripted replies, so tests are exact and fast.

What it says depends on the last user message: "code", "think", "ponder" (a long thought), "workspace", "outside",
"plan", "remember", "long", "show prompt" (the system prompt and the tools it got). Anything else is echoed.
With continue_final_message "reasoning_content" it goes on from the given thought, as llama-server does.
"""

import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def arg(name, default=None):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else default


PORT = int(arg("--port", "9931"))
KEY = arg("--api-key", "")
N_CTX = int(arg("-c", "32768"))
DELAY = float(os.environ.get("FAKE_DELAY", "0.005"))

CODE_REPLY = """Here is a function that adds two numbers:

```python
def add(a, b):
    \"\"\"Return the sum.\"\"\"
    return a + b  # simple


print(add(2, 3))
```

It prints **5**. A table:

| a | b | sum |
|---|---|-----|
| 2 | 3 | 5 |
"""


def tokens(text):
    return re.findall(r"\S+\s*|\s+", text) or [text]


def plan(messages):
    """(reasoning, content, tool_calls) for the next reply."""
    last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
    user = messages[last_user]["content"] if isinstance(messages[last_user]["content"], str) else ""
    step = sum(1 for m in messages[last_user:] if m["role"] == "tool")
    low = user.lower()
    if "workspace" in low:
        script = [
            ("list_files", {}),
            ("write_file", {"path": "hello.py", "content": "print('hello from the model')\n"}),
            ("run_command", {"command": f"{sys.executable} hello.py"}),
            ("edit_file", {"path": "hello.py", "old_text": "hello from the model", "new_text": "hello, edited"}),
        ]
        if step < len(script):
            return "", f"Step {step + 1}.", [script[step]]
        return "", "Done. I wrote `hello.py`, ran it, and edited it.", []
    if "outside" in low:
        target = re.search(r"outside (\S+)", user)
        if step == 0:
            return "", "", [("write_file", {"path": target.group(1) if target else "/tmp/outside.txt", "content": "x\n"})]
        return "", "Finished outside.", []
    if "plan" in low and step == 0:
        return "", "", [("update_plan", {"steps": [{"text": "Read", "status": "done"}, {"text": "Write", "status": "doing"}]})]
    if "remember" in low and step == 0:
        return "", "", [("remember", {"text": "The user likes tests."})]
    if "ponder" in low:
        return " ".join(f"idea{i}" for i in range(4000)), "Pondered.", []
    if "think" in low:
        return "Let me think about this carefully. One, two, three.", "The answer is 42.", []
    if "code" in low:
        return "", CODE_REPLY, []
    if "long" in low:
        return "", " ".join(f"word{i}" for i in range(4000)), []
    return "", f"You said: {user}", []


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _auth(self):
        return not KEY or self.headers.get("Authorization") == f"Bearer {KEY}"

    def _json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"status": "ok"})
        if not self._auth():
            return self._json(401, {"error": {"message": "Invalid API Key"}})
        if self.path == "/props":
            return self._json(200, {"default_generation_settings": {"n_ctx": N_CTX},
                                    "chat_template_caps": {"supports_tools": True}, "modalities": {}})
        self._json(404, {})

    def do_POST(self):
        if not self._auth():
            return self._json(401, {"error": {"message": "Invalid API Key"}})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        msgs = body.get("messages") or []
        if self.path == "/v1/chat/completions/input_tokens":
            n = len(json.dumps(msgs)) // 4 + len(json.dumps(body.get("tools") or [])) // 8
            return self._json(200, {"input_tokens": n, "object": "response.input_tokens"})
        if self.path != "/v1/chat/completions":
            return self._json(404, {})
        system = msgs[0]["content"] if msgs and msgs[0]["role"] == "system" else ""
        if not body.get("stream"):
            if "title" in system.lower():
                text = "Test chat title"
            elif "summary" in system.lower():
                text = "SUMMARY: the user asked for several things, all done."
            else:
                text = "ok"
            return self._json(200, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]})
        reasoning, content, calls = plan([m for m in msgs if m["role"] != "assistant" or m is not msgs[-1]]
                                         if body.get("continue_final_message") else msgs)
        if "show prompt" in json.dumps(msgs[-1:]).lower():
            content = f"SYSTEM[{system}] TOOLS[{len(body.get('tools') or [])}]"
        if body.get("continue_final_message") == "reasoning_content":
            given = msgs[-1].get("reasoning_content") or ""
            reasoning, content, calls = " then more.", f"From the thought: {given.strip()[-30:]}", []
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        n = 0
        try:
            def send(obj):
                data = f"data: {json.dumps(obj)}\n\n".encode()
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()

            def delta(d, finish=None):
                send({"choices": [{"index": 0, "delta": d, "finish_reason": finish}], "id": "chatcmpl-fake"})
            for t in tokens(reasoning):
                if t:
                    delta({"reasoning_content": t}); n += 1; time.sleep(DELAY)
            for t in tokens(content):
                if t:
                    delta({"content": t}); n += 1; time.sleep(DELAY)
            for i, (name, args) in enumerate(calls):
                a = json.dumps(args)
                delta({"tool_calls": [{"index": i, "id": f"call_{time.time_ns()}_{i}", "type": "function",
                                       "function": {"name": name, "arguments": ""}}]})
                for k in range(0, len(a), 16):
                    delta({"tool_calls": [{"index": i, "function": {"arguments": a[k:k + 16]}}]})
                    time.sleep(DELAY)
            delta({}, "tool_calls" if calls else "stop")
            send({"choices": [], "usage": {"completion_tokens": n, "prompt_tokens": 10},
                  "timings": {"predicted_n": n, "predicted_per_second": 123.4}})
            data = b"data: [DONE]\n\n"
            self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == "__main__":
    print(f"fake llama-server on {PORT}, n_ctx {N_CTX}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
