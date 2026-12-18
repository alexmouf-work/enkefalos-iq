"""Infer end to end, against a fake llama-server: streaming, tools, approvals, memory, compaction, stop, MCP."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests import fakes

HOME = tempfile.mkdtemp(prefix="eiq-home-")
os.environ["QUANTIZER_HOME"] = HOME

from quantizer import system, workspace as ws  # noqa: E402
from quantizer.infer import mcp as mcpmod, web  # noqa: E402

system.SETTINGS_DIR = Path(HOME)
system.SETTINGS_FILE = system.SETTINGS_DIR / "settings.json"
system.LOG_FILE = system.SETTINGS_DIR / "quantizer.log"


@unittest.skipIf(sys.platform == "win32", "the fake llama-server needs a POSIX shell")
class InferTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="eiq-"))
        bin_dir = fakes.fake_bin(cls.tmp / "bin")
        model = cls.tmp / "models" / "fake-model.gguf"
        model.parent.mkdir()
        model.write_bytes(b"GGUF")
        cls.model = str(model)
        system.save_settings({"llama_bin": str(bin_dir), "model": cls.model, "web_on": "0", "chats_on": "1"})
        cls.repo = cls.tmp / "repo"
        cls.repo.mkdir()
        (cls.repo / "README.md").write_text("# Demo\n")
        if shutil.which("git"):
            for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first"]):
                subprocess.run(["git", "-C", str(cls.repo), *args], check=True, capture_output=True)
        from quantizer.server import serve
        cls.httpd, cls.port = serve(18900)
        cls.app = cls.httpd.RequestHandlerClass.state.infer
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.repo_id = cls.post("/api/repos/add", {"path": str(cls.repo)})["repo"]["id"]

    @classmethod
    def tearDownClass(cls):
        cls.app.shutdown()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    # ---- helpers ----------------------------------------------------------------------------------

    @classmethod
    def post(cls, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}", data=json.dumps(body).encode(),
                                     headers={"X-Quantizer": "1", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)

    @classmethod
    def get(cls, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}{path}", timeout=60) as r:
            return json.load(r)

    def chat(self, repos=()):
        return self.post("/api/chats", {"model": self.model, "repos": list(repos)})["chat"]["id"]

    def events(self, cid, on_event=None, after=0):
        out = []
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/chats/{cid}/stream?after={after}", timeout=120) as r:
            for line in r:
                e = json.loads(line)
                if e["t"] == "ping":
                    continue
                out.append(e)
                if on_event:
                    on_event(e)
                if e["t"] in ("end", "idle"):
                    break
        return out

    def send(self, cid, text, on_event=None):
        self.post(f"/api/chats/{cid}/send", {"text": text})
        return self.events(cid, on_event)

    # ---- tests ------------------------------------------------------------------------------------

    def test_reply_streams_token_by_token_with_code(self):
        cid = self.chat()
        evs = self.send(cid, "write some code")
        deltas = [e for e in evs if e["t"] == "delta"]
        self.assertGreater(len(deltas), 20, "the reply comes in many small pieces")
        text = "".join(e.get("content", "") for e in deltas)
        self.assertIn("```python\ndef add(a, b):", text)
        final = [e for e in evs if e["t"] == "final"][-1]["message"]
        self.assertEqual(final["content"], text)
        self.assertEqual(final["meta"]["state"], "done")
        self.assertTrue(any(e["t"] == "title" for e in evs))
        self.assertEqual(self.get(f"/api/chats/{cid}")["chat"]["title"], "Test chat title")

    def test_thinking_comes_apart_from_the_answer(self):
        cid = self.chat()
        evs = self.send(cid, "think hard")
        final = [e for e in evs if e["t"] == "final"][-1]["message"]
        self.assertIn("carefully", final["reasoning"])
        self.assertEqual(final["content"], "The answer is 42.")

    def test_model_works_in_the_workspace_by_itself(self):
        cid = self.chat([self.repo_id])
        evs = self.send(cid, "do it in the workspace")
        tools = [e["message"] for e in evs if e["t"] == "tool" and e["message"]["meta"]["state"] != "running"]
        self.assertEqual([t["name"] for t in tools], ["list_files", "write_file", "run_command", "edit_file"])
        self.assertTrue(all(t["meta"]["state"] == "done" for t in tools), [t["content"] for t in tools])
        self.assertFalse(any(t["meta"]["state"] == "waiting" for t in tools), "inside the workspace nothing asks")
        self.assertIn("README.md", tools[0]["content"])
        self.assertIn("hello from the model", tools[2]["content"])
        self.assertTrue(any(e["t"] == "output" for e in evs), "command output streams")
        self.assertEqual((self.repo / "hello.py").read_text(), "print('hello, edited')\n")
        self.assertIn("+print('hello, edited')", tools[3]["meta"]["diff"])
        v = self.get(f"/api/chats/{cid}")
        self.assertEqual(v["messages"][-1]["content"], "Done. I wrote `hello.py`, ran it, and edited it.")
        if shutil.which("git"):
            changes = self.get(f"/api/repos/{self.repo_id}/changes")["changes"]
            self.assertIn("hello.py", [c["path"] for c in changes])

    def test_outside_the_workspace_asks_first(self):
        target = self.tmp / "outside" / "note.txt"
        cid = self.chat([self.repo_id])

        def deny(e):
            if e["t"] == "tool" and e["message"]["meta"]["state"] == "waiting":
                self.assertEqual(e["message"]["meta"]["grant"], "outside")
                self.assertIn("+x", e["message"]["meta"]["detail"])
                self.post(f"/api/chats/{cid}/approve", {"call_id": e["message"]["tool_call_id"], "decision": "deny",
                                                        "note": "not there"})
        self.send(cid, f"write outside {target}", deny)
        self.assertFalse(target.exists())
        tool = [m for m in self.get(f"/api/chats/{cid}")["messages"] if m["role"] == "tool"][-1]
        self.assertEqual(tool["meta"]["state"], "denied")
        self.assertIn("not there", tool["content"])

        def always(e):
            if e["t"] == "tool" and e["message"]["meta"]["state"] == "waiting":
                self.post(f"/api/chats/{cid}/approve", {"call_id": e["message"]["tool_call_id"], "decision": "always"})
        self.send(cid, f"write outside {target}", always)
        self.assertEqual(target.read_text(), "x\n")
        self.assertIn("outside", self.get(f"/api/chats/{cid}")["chat"]["grants"])
        target.unlink()
        evs = self.send(cid, f"write outside {target}")
        self.assertFalse(any(e["t"] == "tool" and e["message"]["meta"]["state"] == "waiting" for e in evs))
        self.assertTrue(target.exists(), "the grant holds for the rest of the chat")

    def test_memory_and_plan_tools(self):
        cid = self.chat()
        self.send(cid, "please remember this")
        mems = self.get("/api/memory")["memories"]
        self.assertIn("The user likes tests.", [m["text"] for m in mems])
        cid2 = self.chat()
        self.send(cid2, "make a plan")
        plan = [m for m in self.get(f"/api/chats/{cid2}")["messages"] if m["name"] == "update_plan"][0]
        self.assertEqual(plan["meta"]["steps"][1], {"text": "Write", "status": "doing"})

    def test_search_finds_earlier_chats(self):
        cid = self.chat()
        self.send(cid, "zebra crossings are striped")
        hits = self.get("/api/search?q=zebra")["results"]
        self.assertIn(cid, [h["chat_id"] for h in hits])

    def test_stop_keeps_what_was_written(self):
        cid = self.chat()
        stopped = []

        def stop(e):
            if e["t"] == "delta" and not stopped:
                stopped.append(1)
                self.post(f"/api/chats/{cid}/stop", {})
        self.send(cid, "say something long", stop)
        msg = [m for m in self.get(f"/api/chats/{cid}")["messages"] if m["role"] == "assistant"][-1]
        self.assertEqual(msg["meta"]["state"], "stopped")
        self.assertTrue(msg["content"].startswith("word0"))
        self.assertLess(len(msg["content"].split()), 4000)

    def test_pause_edit_the_thought_and_continue(self):
        cid = self.chat()
        paused = []

        def pause(e):
            if e["t"] == "delta" and e.get("reasoning") and not paused:
                paused.append(1)
                self.post(f"/api/chats/{cid}/stop", {"pause": True})
        self.send(cid, "ponder this", pause)
        msg = [m for m in self.get(f"/api/chats/{cid}")["messages"] if m["role"] == "assistant"][-1]
        self.assertEqual(msg["meta"]["state"], "paused")
        self.assertTrue(msg["reasoning"].startswith("idea0"))
        self.assertEqual(msg["content"], "")

        self.post(f"/api/chats/{cid}/think", {"message_id": msg["id"], "reasoning": "My own idea instead."})
        evs = self.events(cid)
        final = [e for e in evs if e["t"] == "final"][-1]["message"]
        self.assertEqual(final["id"], msg["id"], "the same reply goes on")
        self.assertEqual(final["reasoning"], "My own idea instead. then more.")
        self.assertEqual(final["content"], "From the thought: My own idea instead.")
        self.assertTrue(final["meta"]["edited"])
        replies = [m for m in self.get(f"/api/chats/{cid}")["messages"] if m["role"] == "assistant"]
        self.assertEqual(len(replies), 1)

    def test_only_the_latest_thought_can_be_edited(self):
        cid = self.chat()
        self.send(cid, "think hard")
        first = [m for m in self.get(f"/api/chats/{cid}")["messages"] if m["role"] == "assistant"][-1]
        self.send(cid, "hello again")
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post(f"/api/chats/{cid}/think", {"message_id": first["id"], "reasoning": "x"})
        self.assertEqual(e.exception.code, 400)

    def test_system_prompt_and_tools_switch(self):
        try:
            self.post("/api/settings", {"system_prompt": "You are Ada. Answer in one line.", "tools_on": "0"})
            view = self.post("/api/infer/prompt", {})
            self.assertTrue(view["system"].startswith("You are Ada."))
            self.assertEqual(view["tools"], [])
            self.assertNotIn("## Workspaces", view["system"])
            cid = self.chat()
            evs = self.send(cid, "show prompt")
            text = [e for e in evs if e["t"] == "final"][-1]["message"]["content"]
            self.assertIn("SYSTEM[You are Ada. Answer in one line.", text)
            self.assertIn("TOOLS[0]", text)
            # the Settings window shows what Save would give, before it is saved
            draft = self.post("/api/infer/prompt", {"settings": {"system_prompt": "", "tools_on": "1"}})
            self.assertTrue(draft["system"].startswith(draft["default"]))
            self.assertIn("write_file", draft["tools"])
        finally:
            self.post("/api/settings", {"system_prompt": "", "tools_on": "1"})
        view = self.post("/api/infer/prompt", {})
        self.assertTrue(view["system"].startswith(view["default"]))
        self.assertIn("## Workspaces", view["system"])

    def test_compaction_when_the_context_fills(self):
        cid = self.chat()
        for i in range(4):
            self.send(cid, f"message {i}: " + "lorem ipsum dolor " * 300)
        system.save_settings({"ctx_size": "4096"})  # a small context: the next reply must compact
        try:
            evs = self.send(cid, "and now a short one")
        finally:
            system.save_settings({"ctx_size": ""})
        self.assertTrue(any(e["t"] == "compacted" for e in evs), [e for e in evs if e["t"] in ("error", "status")])
        msgs = self.get(f"/api/chats/{cid}")["messages"]
        summary = [m for m in msgs if m["role"] == "summary"][-1]
        self.assertIn("SUMMARY", summary["content"])
        self.assertEqual(msgs[-1]["content"], "You said: and now a short one", "the request stays word for word")
        self.assertEqual(summary["meta"]["covered"], 8)

    def test_manual_compaction_and_retry(self):
        cid = self.chat()
        self.send(cid, "first")
        self.post(f"/api/chats/{cid}/compact", {})
        self.events(cid)
        roles = [m["role"] for m in self.get(f"/api/chats/{cid}")["messages"]]
        self.assertEqual(roles[-1], "summary")
        self.send(cid, "second")
        self.post(f"/api/chats/{cid}/retry", {})
        self.events(cid)
        msgs = self.get(f"/api/chats/{cid}")["messages"]
        self.assertEqual([m["role"] for m in msgs][-2:], ["user", "assistant"])
        self.assertEqual(msgs[-1]["content"], "You said: second")

    def test_edit_replaces_the_rest(self):
        cid = self.chat()
        self.send(cid, "one")
        self.send(cid, "two")
        first = [m for m in self.get(f"/api/chats/{cid}")["messages"] if m["role"] == "user"][0]
        self.post(f"/api/chats/{cid}/edit", {"message_id": first["id"], "text": "uno"})
        self.events(cid)
        msgs = self.get(f"/api/chats/{cid}")["messages"]
        self.assertEqual([(m["role"], m["content"]) for m in msgs],
                         [("user", "uno"), ("assistant", "You said: uno")])

    def test_one_turn_at_a_time_per_chat(self):
        cid = self.chat()
        self.post(f"/api/chats/{cid}/send", {"text": "say something long"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post(f"/api/chats/{cid}/send", {"text": "again"})
        self.assertEqual(cm.exception.code, 409)
        self.post(f"/api/chats/{cid}/stop", {})
        self.events(cid)


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="eiq-ws-"))
        (self.root / "a.py").write_text("x = 1\ny = 2\nx = 1\n", newline="")  # the same bytes on Windows

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_paths_stay_inside(self):
        with self.assertRaises(ws.WorkspaceError):
            ws.resolve(self.root, "../escape.txt")
        with self.assertRaises(ws.WorkspaceError):
            ws.resolve(self.root, ".git/config", for_write=True)

    def test_edit_needs_a_unique_match(self):
        with self.assertRaises(ws.WorkspaceError):
            ws.plan_edit(self.root, "a.py", "x = 1", "x = 3")
        ch = ws.plan_edit(self.root, "a.py", "x = 1", "x = 3", replace_all=True)
        self.assertEqual(ch.new, "x = 3\ny = 2\nx = 3\n")
        self.assertEqual((ch.added, ch.removed), (2, 2))
        ws.apply(self.root, ch)
        self.assertEqual((self.root / "a.py").read_text(), ch.new)

    def test_edit_refuses_a_file_that_changed(self):
        ch = ws.plan_edit(self.root, "a.py", "y = 2", "y = 5")
        (self.root / "a.py").write_text("changed\n")
        with self.assertRaises(ws.WorkspaceError):
            ws.apply(self.root, ch)

    def test_read_and_search(self):
        out = ws.read_file(self.root, "a.py", 2, 2)
        self.assertIn("    2  y = 2", out)
        self.assertIn("more after line 2", out)
        self.assertIn("a.py:2: y = 2", ws.search_files(self.root, r"y\s="))

    @unittest.skipIf(sys.platform == "win32", "bash command")
    def test_command_output_and_timeout(self):
        seen = []
        out = ws.run_command(self.root, "echo hi; echo err >&2; exit 3", on_output=seen.append)
        self.assertIn("hi", out)
        self.assertIn("err", out)
        self.assertIn("[exit code 3]", out)
        self.assertTrue(seen)
        t0 = time.monotonic()
        out = ws.run_command(self.root, "sleep 30", timeout=5)
        self.assertIn("timed out", out)
        self.assertLess(time.monotonic() - t0, 15)

    def test_clone_address_checks(self):
        for bad in ("-u evil", "file:///etc", "ext::sh -c x", "C:\\repo"):
            with self.assertRaises(ws.WorkspaceError):
                ws.check_url(bad)
        self.assertEqual(ws.name_from_url("https://github.com/a/b-c.git"), "b-c")
        self.assertEqual(ws.name_from_url("git@github.com:a/d.git"), "d")


class WebTest(unittest.TestCase):
    def test_html_becomes_text(self):
        title, text = web.html_to_text("<html><head><title>T</title><script>x()</script></head><body><h1>Big</h1>"
                                       "<p>Para <a href='/x'>link</a></p><pre>a\n  b</pre></body></html>", "https://e.org/")
        self.assertEqual(title, "T")
        self.assertIn("# Big", text)
        self.assertIn("[link](https://e.org/x)", text)
        self.assertIn("a\n  b", text)
        self.assertNotIn("x()", text)

    def test_local_addresses_are_refused(self):
        for url in ("http://127.0.0.1:8765/api/state", "http://localhost/", "ftp://example.org/", "http://10.0.0.1/"):
            with self.assertRaises(web.WebError):
                web.fetch(url)


class MCPTest(unittest.TestCase):
    def test_stdio_server_lists_and_calls_tools(self):
        tmp = Path(tempfile.mkdtemp(prefix="eiq-mcp-"))
        script = fakes.mcp_server(tmp)
        m = mcpmod.MCP()
        m.sync(json.dumps({"mcpServers": {"echo": {"command": sys.executable, "args": [str(script)]}}}))
        try:
            self.assertEqual(m.status(), [{"name": "echo", "tools": ["echo"], "error": ""}])
            defs = m.definitions()
            self.assertEqual(defs[0][0], "mcp__echo__echo")
            self.assertEqual(m.call("echo", "echo", {"text": "hi"}), "echo: hi")
        finally:
            m.stop_all()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_bad_config_is_reported(self):
        with self.assertRaises(mcpmod.MCPError):
            mcpmod.parse_config("{not json")
        with self.assertRaises(mcpmod.MCPError):
            mcpmod.parse_config('{"x": {"args": []}}')


if __name__ == "__main__":
    unittest.main()
