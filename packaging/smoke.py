"""Check a built or installed app: python packaging/smoke.py APP_FOLDER [--model tiny.gguf] [--expect-llama]

Starts the app with no window (--headless) on a spare port and a fresh settings folder, then checks:
- the pages and the state answer;
- the helper (eiq-python) runs code with the app's packages;
- with --expect-llama: llama.cpp's programs and converter are found in the app folder, and llama-server runs;
- with --model: the model loads in llama-server and the app reports it ready.
Exit code 0 when all pass.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

EXE = ".exe" if sys.platform == "win32" else ""


def call(base: str, path: str, body: dict | None = None, timeout: float = 10) -> dict | str:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method="POST" if data else "GET",
                                 headers={"X-Quantizer": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"FAIL {path}: HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:2000]}") from None
    return json.loads(text) if r.headers.get_content_type() == "application/json" else text


def call_error(base: str, path: str) -> str:
    """The error text of a request that should fail."""
    try:
        call(base, path, timeout=60)
    except SystemExit as e:
        return str(e)
    return "no error"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("app", type=Path)
    ap.add_argument("--model")
    ap.add_argument("--expect-llama", action="store_true")
    ap.add_argument("--expect-sd", action="store_true")
    ap.add_argument("--sd-cpu", type=Path, help="a CPU build of stable-diffusion.cpp, for a computer with no NVIDIA driver")
    ap.add_argument("--port", type=int, default=8931)
    a = ap.parse_args()
    exe = a.app / f"Enkefalos IQ{EXE}"
    helper = a.app / f"eiq-python{EXE}"
    home = tempfile.mkdtemp(prefix="eiq-smoke-")
    env = {**os.environ, "QUANTIZER_HOME": home}
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""), flush=True)
        if not ok:
            failures.append(name)

    out = subprocess.run([str(helper), "-c", "import sys, huggingface_hub; print(huggingface_hub.__version__, sys.argv[1:])",
                          "a", "b"], capture_output=True, text=True, timeout=120, env=env)
    check("helper runs code with the app's packages", out.returncode == 0 and "['a', 'b']" in out.stdout,
          (out.stdout + out.stderr).strip()[-300:])

    proc = subprocess.Popen([str(exe), "--headless", "--port", str(a.port)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{a.port}"
    try:
        state = None
        for _ in range(60):
            try:
                state = call(base, "/api/state")
                break
            except OSError:
                time.sleep(0.5)
        check("app answers", isinstance(state, dict))
        if not isinstance(state, dict):
            return 1
        home_page = call(base, "/")
        check("home page", isinstance(home_page, str) and "INFER" in home_page and "QUANTIZE" in home_page)
        check("chat page", "chat.js" in str(call(base, "/chat")))
        check("quantize page", "Quantize" in str(call(base, "/quantize")))
        check("create page", "create.js" in str(call(base, "/create")))
        check("logo", len(urllib.request.urlopen(base + "/logo-256.png", timeout=10).read()) > 10_000)
        check("fast converter shipped", any(a.app.rglob("converter/fast_convert.py")))
        check("version label font", urllib.request.urlopen(base + "/fonts/Spectral-Regular.woff2", timeout=10).status == 200)
        upd = call(base, "/api/update")
        check("updater answers", isinstance(upd, dict) and upd.get("current") == state.get("version", upd.get("current")),
              json.dumps(upd)[:300])
        if sys.platform == "win32":
            check("updater is on in the installed app", upd.get("enabled") is True, json.dumps(upd)[:300])
        tools = state["tools"]
        check("runs as the installed app", tools.get("installed") is True)
        infer = call(base, "/api/infer/state")
        if a.expect_llama:
            check("llama.cpp programs found in the app folder", bool(tools["bin"]) and
                  Path(tools["bin"]).resolve().is_relative_to(a.app.resolve()), str(tools["bin"]))
            check("converter found in the app folder", bool(tools["src"]), str(tools["src"]))
            check("llama-server found", infer.get("server_found") is True)
            v = subprocess.run([str(Path(tools["bin"]) / f"llama-server{EXE}"), "--version"], capture_output=True,
                               text=True, timeout=60)
            check("llama-server runs", v.returncode == 0, (v.stdout + v.stderr).strip().splitlines()[-1:])
        if a.expect_sd:
            cs = call(base, "/api/create/state")
            found = (cs.get("engine") or {}).get("found") if isinstance(cs, dict) else None
            check("sd-server found in the app folder", bool(found) and
                  Path(found).resolve().is_relative_to(a.app.resolve()), str(found))
            nvcuda = Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvcuda.dll").is_file()
            print("NVIDIA driver on this computer:", nvcuda, flush=True)
            if sys.platform == "win32" and not nvcuda:
                check("the page says when the NVIDIA driver is missing", cs["engine"].get("no_nvidia") is True)
                err = call_error(base, "/api/create/catalog")
                check("the engine explains the missing NVIDIA driver", "NVIDIA" in err, err[:300])
                check("--sd-cpu given for a computer with no NVIDIA driver", bool(a.sd_cpu))
                if a.sd_cpu:
                    call(base, "/api/settings", {"sd_bin": str((a.sd_cpu / "stable-diffusion.cpp" / "bin").resolve())})
            cat = call(base, "/api/create/catalog", timeout=180)
            recipes = {r.get("id") for r in cat.get("recipes", [])} if isinstance(cat, dict) else set()
            check("sd-server runs and lists the recipes the built-in sets use",
                  {"qwen-image-21", "wan21-i2v"} <= recipes, json.dumps(cat)[:400])
            call(base, "/api/create/engine/stop", {})
            if a.sd_cpu:
                call(base, "/api/settings", {"sd_bin": ""})
        if a.model:
            call(base, "/api/infer/load", {"model": str(Path(a.model).resolve())})
            rt = {}
            for _ in range(240):
                rt = call(base, "/api/infer/state")["runtime"]
                if rt["state"] in ("ready", "failed", "error"):
                    break
                time.sleep(0.5)
            check("model loads in llama-server", rt.get("state") == "ready", json.dumps(rt)[:400])
            call(base, "/api/infer/unload", {})
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        if failures:
            print("---- app output ----")
            print((proc.stdout.read() if proc.stdout else "")[-4000:])
            log = Path(home) / "quantizer.log"
            if log.exists():
                print("---- app log ----")
                print(log.read_text(encoding="utf-8", errors="replace")[-6000:])
    print(f"{len(failures)} failed" if failures else "all passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
