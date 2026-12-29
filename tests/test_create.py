"""Create (image and video) end to end, against a fake sd-server: sets, requests, progress, cancel, gallery."""

import base64
import json
import os
import shutil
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

from quantizer import gpu, system  # noqa: E402
from quantizer.create import sets, work  # noqa: E402

system.SETTINGS_DIR = Path(HOME)
system.SETTINGS_FILE = system.SETTINGS_DIR / "settings.json"
system.LOG_FILE = system.SETTINGS_DIR / "quantizer.log"

PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()


def put_files(root: Path, s: dict, key: str = "files") -> None:
    """Make the files of a built-in set, with their real sizes (sparse, so no disk is used)."""
    for f in s[key]:
        p = root / sets.file_id(f)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("wb") as h:
            h.truncate(f["size"])


class RangeServer:
    """A local web server that answers Range requests, as GitHub's release downloads do."""

    def __init__(self, data: bytes) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        blob = data

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range", "")
                a, _, b = rng.removeprefix("bytes=").partition("-")
                start = int(a) if a else 0
                end = min(int(b) if b else len(blob) - 1, len(blob) - 1)
                body = blob[start:end + 1]
                self.send_response(206 if rng else 200)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(blob)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/ffmpeg.zip"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def ffmpeg_zip(program: bytes) -> tuple[bytes, dict]:
    """A zip shaped like Gyan's FFmpeg build, and the SOURCE that names its ffmpeg."""
    import io
    import zipfile
    import zlib
    buf = io.BytesIO()
    member = "ffmpeg-test_build/bin/ffmpeg.exe"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ffmpeg-test_build/README.txt", "test\n")
        z.writestr(member, program)
        z.writestr("ffmpeg-test_build/bin/ffprobe.exe", b"probe" * 1000)
    data = buf.getvalue()
    info = zipfile.ZipFile(io.BytesIO(data)).getinfo(member)
    return data, {"member": member, "size": len(program), "packed": info.compress_size,
                  "crc": zlib.crc32(program), "page": "https://example.invalid/"}


class FFmpegDownload(unittest.TestCase):
    def test_reads_only_the_member_and_checks_it(self):
        from quantizer.create import ffmpeg
        program = b"#!/bin/sh\necho ffmpeg\n" + os.urandom(200_000)
        data, src = ffmpeg_zip(program)
        server = RangeServer(data)
        tmp = Path(tempfile.mkdtemp())
        try:
            src["url"] = server.url
            seen = []
            out = ffmpeg.download(tmp / "ffmpeg", on_bytes=seen.append, source=src)
            self.assertEqual(out.read_bytes(), program)
            self.assertEqual(seen[-1], src["packed"])          # only the compressed member was downloaded
            self.assertLess(src["packed"], len(data))
            bad = dict(src, crc=src["crc"] ^ 1)
            with self.assertRaises(ffmpeg.FFmpegError):
                ffmpeg.download(tmp / "other", source=bad)
            self.assertFalse((tmp / "other").exists())
            self.assertFalse((tmp / "other.part").exists())
        finally:
            server.close()
            shutil.rmtree(tmp, ignore_errors=True)


def webm_with_sound(path: Path) -> bool:
    """A real one-second WebM (VP9 and Opus), made with this machine's FFmpeg, if it has one."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return False
    import subprocess
    r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc=size=96x64:rate=8:duration=1", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                        "-c:v", "libvpx-vp9", "-c:a", "libopus", "-f", "webm", str(path)], capture_output=True)
    return r.returncode == 0 and path.is_file()


class Convert(unittest.TestCase):
    def test_webm_to_mp4_with_h264_and_aac(self):
        from quantizer.create import convert
        tmp = Path(tempfile.mkdtemp())
        try:
            src = tmp / "clip.webm"
            if not webm_with_sound(src):
                self.skipTest("no FFmpeg with VP9 and Opus here")
            out = convert.to_mp4(src, shutil.which("ffmpeg"))
            self.assertEqual(out, tmp / "clip.mp4")
            import subprocess
            info = subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-i", str(out)], capture_output=True,
                                  text=True).stderr
            self.assertIn("Video: h264", info)
            self.assertIn("Audio: aac", info)
            self.assertIn("yuv420p", info)
            self.assertFalse((tmp / "clip.mp4.part").exists())
            bad = tmp / "bad.webm"
            bad.write_bytes(b"not a video")
            with self.assertRaises(convert.ConvertError):
                convert.to_mp4(bad, shutil.which("ffmpeg"))
            self.assertFalse((tmp / "bad.mp4").exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Sets(unittest.TestCase):
    def test_presets_resolve_to_sd_server_ids(self):
        fast = sets.get("qwen-image-fast")
        r = sets.resolve(fast)
        self.assertEqual(r["recipe"], "qwen-image-21")
        self.assertEqual(r["slots"]["diffusion_model"], "diffusion_models/omni_v0.2/qwen-image-2.1-omni-v0.2-Q6_K.gguf")
        self.assertEqual(r["slots"]["llm"], "text_encoders/Qwen-Image-2.1-Turbo-Uncensored-AD-Q4_K.gguf")
        self.assertEqual(r["slots"]["vae"], "vae/vae/qwen_image_2.1_vae_bf16.safetensors")
        self.assertEqual(r["loras"], [{"path": "loras/omni_v0.2/chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors",
                                       "multiplier": 1.0}])
        self.assertEqual(sets.resolve(sets.get("qwen-image-best"))["loras"], [])
        wan = sets.resolve(sets.get("wan-rapid-i2v"))
        self.assertEqual(wan["recipe"], "wan21-i2v")
        self.assertEqual(set(wan["slots"]), {"diffusion_model", "t5xxl", "clip_vision", "vae"})

    def test_status_counts_what_is_left(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            s = sets.get("qwen-image-best")
            st = sets.status(s, root)
            self.assertFalse(st["ready"])
            self.assertEqual(st["left"], sum(f["size"] for f in s["files"]))
            put_files(root, s)
            self.assertTrue(sets.status(s, root)["ready"])
            # a file of the wrong size (a cut-off copy) is not counted as here
            with (root / sets.file_id(s["files"][2])).open("wb") as h:
                h.truncate(10)
            st = sets.status(s, root)
            self.assertFalse(st["ready"])
            self.assertEqual(st["left"], s["files"][2]["size"])

    def test_custom_sets_keep_paths_inside_the_folder(self):
        ok = sets.clean_custom({"name": "My SDXL", "kind": "image", "recipe": "sdxl-checkpoint",
                                "slots": {"model": "checkpoints/a.safetensors", "vae": "../../etc/passwd",
                                          "llm": "C:/x.gguf", "bogus": "vae/x"},
                                "loras": [{"path": "loras/a.safetensors", "multiplier": 9}, {"path": "/abs"}],
                                "defaults": {"steps": "30", "cfg": "6.5", "width": "x"}})
        self.assertEqual(ok["id"], "custom-my-sdxl")
        self.assertEqual(ok["slots"], {"model": "checkpoints/a.safetensors"})
        self.assertEqual(ok["loras"], [{"path": "loras/a.safetensors", "multiplier": 4.0}])
        self.assertEqual(ok["defaults"], {"steps": 30, "cfg": 6.5})
        with self.assertRaises(ValueError):
            sets.clean_custom({"name": "x", "kind": "image", "recipe": "r", "slots": {"vae": "../x"}})
        with self.assertRaises(ValueError):
            sets.clean_custom({"name": "x", "kind": "sound", "recipe": "r", "slots": {"vae": "vae/x"}})


class Driver(unittest.TestCase):
    def test_cuda_build_without_the_nvidia_driver(self):
        from unittest import mock
        from quantizer.create import engine
        with tempfile.TemporaryDirectory() as d:
            cuda, cpu = Path(d, "cuda"), Path(d, "cpu")
            exe = f"sd-server{engine.EXE}"
            for f in (cuda / exe, cuda / "cudart64_12.dll", cpu / exe):
                f.parent.mkdir(exist_ok=True)
                f.write_bytes(b"")
            with mock.patch.object(engine, "nvidia_driver", return_value=False):
                self.assertTrue(engine.missing_driver(cuda / exe))
                self.assertFalse(engine.missing_driver(cpu / exe))
                self.assertEqual(engine.stop_reason(cuda / exe, 3221225781, []), engine.NO_NVIDIA)
                self.assertEqual(engine.stop_reason(cpu / exe, -1073741515, []), engine.NO_DLL)
                with self.assertRaisesRegex(engine.EngineError, "NVIDIA"):
                    engine.Engine().ensure({"sd_bin": str(cuda)}, d)
            with mock.patch.object(engine, "nvidia_driver", return_value=True):
                self.assertFalse(engine.missing_driver(cuda / exe))
                self.assertEqual(engine.stop_reason(cuda / exe, 3221225781, []), engine.NO_DLL)
            self.assertIn("exit code 1", engine.stop_reason(cpu / exe, 1, []))


class Editing(unittest.TestCase):
    def test_edit_request_adds_the_reference_and_the_vision_projector(self):
        fast = sets.get("qwen-image-fast")
        self.assertTrue(sets.can_edit(fast))
        self.assertFalse(sets.can_edit(sets.get("wan-rapid-i2v")))
        self.assertNotIn("llm_vision", sets.resolve(fast)["slots"])
        self.assertEqual(sets.resolve(fast, edit=True)["slots"]["llm_vision"],
                         "text_encoders/mmproj-Qwen-Image-2.1-Turbo-Uncensored-F16.gguf")
        ep, body, keep = work.build_request(fast, {"prompt": "make it night", "ref_image": PNG})
        self.assertEqual(ep, "/sdcpp/v1/img_gen")
        self.assertEqual(body["ref_images"], [PNG])
        self.assertIn("llm_vision", body["model"]["models"])
        self.assertTrue(keep["edited"])
        ep, body, keep = work.build_request(fast, {"prompt": "a fox"})
        self.assertNotIn("ref_images", body)
        self.assertNotIn("llm_vision", body["model"]["models"])
        with self.assertRaises(work.GenerateError):
            work.build_request(fast, {"prompt": "x", "ref_image": "data:image/gif;base64,R0lG"})

    def test_status_counts_the_editing_file_apart(self):
        fast = sets.get("qwen-image-fast")
        with tempfile.TemporaryDirectory() as d:
            put_files(Path(d), fast)
            st = sets.status(fast, Path(d))
            self.assertTrue(st["ready"])
            self.assertTrue(st["can_edit"])
            self.assertFalse(st["edit_ready"])
            self.assertEqual(st["edit_left"], 1159029984)
            put_files(Path(d), fast, "edit_files")
            st = sets.status(fast, Path(d))
            self.assertTrue(st["edit_ready"])
            self.assertEqual(st["edit_left"], 0)


class ReadBytes(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux") or sys.platform == "win32", "needs /proc or Windows")
    def test_counts_what_a_process_reads(self):
        import subprocess
        from quantizer.create import engine
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "data.bin")
            f.write_bytes(b"x" * (4 << 20))
            p = subprocess.Popen([sys.executable, "-c", "import sys, time; open(sys.argv[1], 'rb').read(); time.sleep(5)",
                                  str(f)])
            try:
                end, n = time.time() + 5, None
                while time.time() < end:
                    n = engine.process_read_bytes(p)
                    if n and n >= 4 << 20:
                        break
                    time.sleep(0.1)
                self.assertGreaterEqual(n or 0, 4 << 20)
            finally:
                p.kill()
                p.wait()


class Requests(unittest.TestCase):
    def test_image_request(self):
        ep, body, keep = work.build_request(sets.get("qwen-image-fast"),
                                            {"prompt": "a cat", "width": 1000, "height": 770, "seed": 42})
        self.assertEqual(ep, "/sdcpp/v1/img_gen")
        self.assertEqual((body["width"], body["height"]), (992, 768))   # multiples of 32
        self.assertEqual(body["seed"], 42)
        self.assertEqual(body["sample_params"]["sample_steps"], 12)
        self.assertEqual(body["sample_params"]["guidance"]["txt_cfg"], 1.0)
        self.assertEqual(body["model"]["recipe"], "qwen-image-21")
        # sd-server names LoRAs by their path inside loras/
        self.assertEqual(body["lora"], [{"path": "omni_v0.2/chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors",
                                         "multiplier": 1.0}])
        self.assertEqual(keep["seed"], 42)

    def test_random_seed_is_kept(self):
        _, body, keep = work.build_request(sets.get("qwen-image-fast"), {"prompt": "a cat", "seed": -1})
        self.assertGreaterEqual(body["seed"], 0)
        self.assertEqual(body["seed"], keep["seed"])

    def test_video_needs_a_start_image(self):
        s = sets.get("wan-rapid-i2v")
        with self.assertRaises(work.GenerateError):
            work.build_request(s, {"prompt": "she turns"})
        ep, body, keep = work.build_request(s, {"prompt": "she turns", "init_image": PNG, "width": 840, "height": 470})
        self.assertEqual(ep, "/sdcpp/v1/vid_gen")
        self.assertEqual((body["width"], body["height"]), (832, 464))   # multiples of 16
        self.assertEqual((body["video_frames"], body["fps"], body["output_format"]), (49, 16, "webm"))
        self.assertEqual(body["init_image"], PNG)
        with self.assertRaises(work.GenerateError):
            work.build_request(s, {"prompt": "x", "init_image": "data:text/html;base64,PGI+"})

    def test_empty_prompt(self):
        with self.assertRaises(work.GenerateError):
            work.build_request(sets.get("qwen-image-fast"), {"prompt": "  "})

    def test_gallery_names_are_safe(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(work.media_path(Path(d), "../settings.json"))
            self.assertIsNone(work.media_path(Path(d), "a.exe"))
            self.assertFalse(work.delete(Path(d), "../../x.png"))


@unittest.skipIf(sys.platform == "win32", "the fake sd-server needs a POSIX shell")
class CreateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="eiq-create-"))
        cls.models = cls.tmp / "image-video-models"
        cls.out = cls.tmp / "out"
        bin_dir = fakes.fake_sd_bin(cls.tmp / "sdbin")
        system.save_settings({"sd_bin": str(bin_dir), "create_dir": str(cls.models), "create_out": str(cls.out),
                              "model": "", "create_mp4": "0"})   # tests that convert turn it on
        cls.llama_bin = fakes.fake_bin(cls.tmp / "llama")
        cls.chat_model = cls.tmp / "chat" / "fake-chat.gguf"
        cls.chat_model.parent.mkdir(parents=True)
        cls.chat_model.write_bytes(b"GGUF")
        for sid in ("qwen-image-fast", "wan-rapid-i2v"):
            put_files(cls.models, sets.get(sid))
        from quantizer.server import serve
        cls.httpd, cls.port = serve(18960)
        cls.app = cls.httpd.RequestHandlerClass.state.create
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.app.stop()
        cls.httpd.RequestHandlerClass.state.infer.shutdown()
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def post(cls, path, body):
        req = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}", data=json.dumps(body).encode(),
                                     headers={"X-Quantizer": "1", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            return dict(json.load(e), status=e.code)

    @classmethod
    def get(cls, path, raw=False, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}", headers=headers or {})
        with urllib.request.urlopen(req, timeout=60) as r:
            return (r.status, dict(r.headers), r.read()) if raw else json.load(r)

    def wait(self, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            g = self.get("/api/create/progress")["gen"]
            if g["state"] not in ("starting", "running"):
                return g
            time.sleep(0.1)
        self.fail("the generation did not end")

    def requests(self):
        f = system.SETTINGS_DIR / "create" / "engine" / "output" / "requests.jsonl"
        return [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []

    def test_1_state(self):
        st = self.get("/api/create/state")
        self.assertTrue(st["engine"]["found"].endswith("sd-server"))
        by = {s["id"]: s for s in st["sets"]}
        self.assertTrue(by["qwen-image-fast"]["ready"])
        self.assertTrue(by["wan-rapid-i2v"]["ready"])
        self.assertEqual(st["model_dir"], str(self.models))

    def test_2_image_then_gallery(self):
        r = self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "a red fox", "seed": 7})
        self.assertIn(r["state"], ("starting", "running"))
        g = self.wait()
        self.assertEqual(g["state"], "done", g)
        item = g["result"]
        self.assertTrue(item["file"].endswith(".png"))
        self.assertEqual((item["seed"], item["prompt"], item["kind"]), (7, "a red fox", "image"))
        sent = self.requests()[-1]
        self.assertEqual(sent["path"], "/sdcpp/v1/img_gen")
        self.assertEqual(sent["body"]["model"]["models"]["llm"],
                         "text_encoders/Qwen-Image-2.1-Turbo-Uncensored-AD-Q4_K.gguf")
        status, headers, data = self.get(f"/api/create/media/{item['file']}", raw=True)
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertTrue(data.startswith(b"\x89PNG"))
        items = self.get("/api/create/gallery")["items"]
        self.assertEqual(items[0]["file"], item["file"])
        self.assertTrue((self.out / item["file"]).is_file())
        self.assertTrue((self.out / (Path(item["file"]).stem + ".json")).is_file())

    def test_3_video_from_an_image_with_ranges(self):
        r = self.post("/api/create/generate", {"set": "wan-rapid-i2v", "prompt": "she waves"})
        self.assertIn("start image", r["error"])
        self.post("/api/create/generate", {"set": "wan-rapid-i2v", "prompt": "she waves", "init_image": PNG,
                                           "frames": 33})
        g = self.wait()
        self.assertEqual(g["state"], "done", g)
        item = g["result"]
        self.assertTrue(item["file"].endswith(".webm"))
        self.assertEqual((item["frames"], item["fps"]), (33, 16))
        status, headers, data = self.get(f"/api/create/media/{item['file']}", raw=True, headers={"Range": "bytes=0-3"})
        self.assertEqual(status, 206)
        self.assertEqual(data, b"\x1aE\xdf\xa3")
        self.assertTrue(headers["Content-Range"].startswith("bytes 0-3/"))

    def test_4_cancel(self):
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "slow cat"})
        end = time.time() + 10
        while self.get("/api/create/progress")["gen"]["progress"].get("stage") != "sampling" and time.time() < end:
            time.sleep(0.05)
        g = self.get("/api/create/progress")["gen"]
        self.assertIn("preview", g)      # the latest step's picture comes with the progress
        self.post("/api/create/cancel", {})
        self.assertEqual(self.wait()["state"], "cancelled")

    def test_5_failure_and_crash(self):
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "fail please"})
        g = self.wait()
        self.assertEqual(g["state"], "failed")
        self.assertIn("out of memory", g["error"])
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "crash please"})
        g = self.wait()
        self.assertEqual(g["state"], "failed")
        self.assertIn("sd-server stopped", g["error"])
        # the next generation starts a new server
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "a calm lake"})
        self.assertEqual(self.wait()["state"], "done")

    def test_6_chat_model_takes_the_card(self):
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "slow owl"})
        end = time.time() + 10
        while self.get("/api/create/progress")["gen"]["state"] != "running" and time.time() < end:
            time.sleep(0.05)
        gpu.claim("infer")     # what Infer does before it loads a model
        g = self.wait()
        self.assertEqual(g["state"], "cancelled")
        self.assertIn("chat model", g["error"])
        self.assertFalse(self.app.engine.running())

    def test_7_custom_set_and_catalog(self):
        cat = self.get("/api/create/catalog")
        ids = {f["id"] for f in cat["files"]}
        self.assertIn("diffusion_models/omni_v0.2/qwen-image-2.1-omni-v0.2-Q6_K.gguf", ids)
        self.assertIn("qwen-image-21", {r["id"] for r in cat["recipes"]})
        s = self.post("/api/create/sets", {"name": "Mine", "kind": "image", "recipe": "qwen-image-21",
                                           "slots": {"diffusion_model": "diffusion_models/omni_v0.2/qwen-image-2.1-omni-v0.2-Q6_K.gguf",
                                                     "llm": "text_encoders/Qwen-Image-2.1-Turbo-Uncensored-AD-Q4_K.gguf"},
                                           "defaults": {"steps": 3}})
        self.assertEqual(s["id"], "custom-mine")
        st = {x["id"]: x for x in self.get("/api/create/state")["sets"]}
        self.assertTrue(st["custom-mine"]["ready"])
        self.post("/api/create/generate", {"set": "custom-mine", "prompt": "a boat"})
        self.assertEqual(self.wait()["state"], "done")
        self.assertEqual(self.requests()[-1]["body"]["sample_params"]["sample_steps"], 3)
        self.post("/api/create/sets/delete", {"id": "custom-mine"})
        self.assertNotIn("custom-mine", {x["id"] for x in self.get("/api/create/state")["sets"]})

    def test_8_delete_from_gallery(self):
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "to delete"})
        item = self.wait()["result"]
        self.assertEqual(self.post("/api/create/delete", {"file": item["file"]}), {"ok": True})
        self.assertFalse((self.out / item["file"]).exists())
        self.assertNotIn(item["file"], [i["file"] for i in self.get("/api/create/gallery")["items"]])

    def test_9_missing_files_block_generation(self):
        st = {x["id"]: x for x in self.get("/api/create/state")["sets"]}
        self.assertTrue(st["qwen-image-best"]["ready"])   # shares the Fast set's files
        r = self.post("/api/create/generate", {"set": "nope", "prompt": "x"})
        self.assertEqual(r["status"], 400)

    def test_10_edit_an_image_and_generate_while_another_set_downloads(self):
        st = {x["id"]: x for x in self.get("/api/create/state")["sets"]}
        self.assertFalse(st["qwen-image-fast"]["edit_ready"])
        r = self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "make it night", "ref_image": PNG})
        self.assertEqual(r["status"], 400)
        self.assertIn("1.2 GB", r["error"])
        put_files(self.models, sets.get("qwen-image-fast"), "edit_files")
        self.assertTrue({x["id"]: x for x in self.get("/api/create/state")["sets"]}["qwen-image-fast"]["edit_ready"])
        fetcher = self.app.fetch
        fetcher.state, fetcher.set_id = "downloading", "wan-rapid-i2v"   # a download of another set is running
        try:
            r = self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "make it night",
                                                   "ref_image": PNG})
            self.assertNotIn("status", r, r)
            g = self.wait()
        finally:
            fetcher.state, fetcher.set_id = "idle", None
        self.assertEqual(g["state"], "done", g)
        self.assertTrue(g["result"]["edited"])
        sent = self.requests()[-1]["body"]
        self.assertEqual(sent["ref_images"], [PNG])
        self.assertEqual(sent["model"]["models"]["llm_vision"],
                         "text_encoders/mmproj-Qwen-Image-2.1-Turbo-Uncensored-F16.gguf")

    def test_11_honest_loading_and_stop(self):
        from quantizer.create import work as w
        # loading: the engine reports a stage with no counts; the app measures the bytes the engine reads
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "load the model"})
        seen = None
        end = time.time() + 10
        while time.time() < end:
            g = self.get("/api/create/progress")["gen"]
            if g["progress"].get("stage") == "preparing" and g["io"] and g["io"]["read"] > 0:
                seen = g
                break
            time.sleep(0.1)
        self.assertIsNotNone(seen, "no bytes read seen while loading")
        files = sets.get("qwen-image-fast")["files"]
        self.assertEqual(seen["io"]["total"], sum(f["size"] for f in files))
        self.assertGreater(seen["stage_elapsed"], 0)
        self.assertEqual(self.wait()["state"], "done")

        # a job that never reaches a cancellation point: Stop ends the engine after the grace time
        old, w.STOP_GRACE = w.STOP_GRACE, 1
        try:
            self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "stuck loading"})
            end = time.time() + 10
            while self.get("/api/create/progress")["gen"]["progress"].get("stage") != "preparing" and time.time() < end:
                time.sleep(0.05)
            t0 = time.time()
            self.post("/api/create/cancel", {})
            self.assertTrue(self.get("/api/create/progress")["gen"]["stopping"])
            g = self.wait(timeout=10)
            self.assertEqual(g["state"], "cancelled")
            self.assertTrue(g["unloaded"])
            self.assertLess(time.time() - t0, 6)
            self.assertFalse(self.app.engine.running())
        finally:
            w.STOP_GRACE = old
        # the next generation starts the engine again
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "a calm lake"})
        self.assertEqual(self.wait()["state"], "done")

    def test_12_stop_while_the_engine_starts(self):
        self.app.engine.stop()
        flag = self.models / "slow-start"
        flag.write_text("")
        try:
            self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "a calm lake"})
            end = time.time() + 10
            while self.get("/api/create/progress")["gen"]["progress"].get("stage") != "starting" and time.time() < end:
                time.sleep(0.05)
            time.sleep(0.5)
            t0 = time.time()
            self.post("/api/create/cancel", {})
            g = self.wait(timeout=10)
            self.assertEqual(g["state"], "cancelled", g)
            self.assertLess(time.time() - t0, 6)
        finally:
            flag.unlink()
        self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "a calm lake"})
        self.assertEqual(self.wait()["state"], "done")

    def wait_improve(self, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            imp = self.get("/api/create/progress")["improve"]
            if imp["state"] not in ("loading", "writing"):
                return imp
            time.sleep(0.1)
        self.fail("Improve prompt did not end")

    def test_13_improve_prompt(self):
        r = self.post("/api/create/improve", {"mode": "image", "prompt": "a fox"})
        self.assertEqual(r["status"], 400)
        self.assertIn("Choose a chat model in Infer", r["error"])
        system.save_settings({"llama_bin": str(self.llama_bin), "model": str(self.chat_model)})
        try:
            self.assertEqual(self.post("/api/create/improve", {"mode": "image", "prompt": " "})["status"], 400)
            self.assertEqual(self.post("/api/create/improve", {"mode": "poem", "prompt": "x"})["status"], 400)
            # the image engine is running: loading the chat model stops it (one model on the card)
            self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "a calm lake"})
            self.assertEqual(self.wait()["state"], "done")
            self.assertTrue(self.app.engine.running())
            r = self.post("/api/create/improve", {"mode": "image", "prompt": "a red fox in snow"})
            self.assertNotIn("status", r, r)
            imp = self.wait_improve()
            self.assertEqual(imp["state"], "done", imp)
            self.assertIn("a red fox in snow", imp["result"])     # the fake model echoes the user's text
            self.assertEqual(imp["original"], "a red fox in snow")
            self.assertEqual(imp["model"], "fake-chat.gguf")
            self.assertFalse(self.app.engine.running())
            # each mode sends its own instructions
            for mode, words in (("image", "Qwen-Image, a text-to-image model"), ("edit", "image editing"),
                                ("video", "image-to-video")):
                self.post("/api/create/improve", {"mode": mode, "prompt": "show prompt"})
                imp = self.wait_improve()
                self.assertIn(words, imp["result"], mode)
            # Stop while it writes: the prompt stays as it was
            os.environ["FAKE_DELAY"] = "0.05"
            self.httpd.RequestHandlerClass.state.infer.runtime.stop()   # restart the fake with the delay
            try:
                self.post("/api/create/improve", {"mode": "image", "prompt": "long story"})
                end = time.time() + 15
                while self.get("/api/create/progress")["improve"]["state"] != "writing" and time.time() < end:
                    time.sleep(0.05)
                time.sleep(0.3)
                self.post("/api/create/improve/cancel", {})
                imp = self.wait_improve()
                self.assertEqual(imp["state"], "cancelled")
                self.assertEqual(imp["result"], "")
            finally:
                os.environ.pop("FAKE_DELAY", None)
                self.httpd.RequestHandlerClass.state.infer.runtime.stop()
            # no generation while it writes, and no writing while a generation runs
            self.post("/api/create/generate", {"set": "qwen-image-fast", "prompt": "slow heron"})
            r = self.post("/api/create/improve", {"mode": "image", "prompt": "x"})
            self.assertEqual(r["status"], 400)
            self.assertIn("Wait for the image", r["error"])
            self.post("/api/create/cancel", {})
            self.wait()
        finally:
            self.httpd.RequestHandlerClass.state.infer.runtime.stop()
            system.save_settings({"model": ""})

    def test_15_video_with_sound(self):
        from unittest import mock
        from quantizer.create import ffmpeg
        s = sets.get("ltx23-sound")
        program = b"#!/bin/sh\necho ffmpeg\n" + b"x" * 50_000
        data, src = ffmpeg_zip(program)
        server = RangeServer(data)
        src["url"] = server.url
        own = ffmpeg.own_path()
        try:
            with mock.patch.object(ffmpeg.shutil, "which", return_value=None), mock.patch.dict(ffmpeg.SOURCE, src):
                st = {x["id"]: x for x in self.get("/api/create/state")["sets"]}["ltx23-sound"]
                self.assertTrue(st["has_sound"])
                self.assertFalse(st["ffmpeg"])
                self.assertEqual(st["defaults"]["frame_step"], 8)
                put_files(self.models, s)
                st = {x["id"]: x for x in self.get("/api/create/state")["sets"]}["ltx23-sound"]
                self.assertFalse(st["ready"])                  # FFmpeg is one of the set's downloads
                self.assertEqual(st["left"], src["packed"])
                # sound needs FFmpeg; with Sound off the video is silent and needs no audio VAE
                r = self.post("/api/create/generate", {"set": "ltx23-sound", "prompt": "rain on a roof",
                                                       "frames": 9, "fps": 24})
                self.assertEqual(r["status"], 400)
                self.assertIn("needs FFmpeg", r["error"])
                r = self.post("/api/create/generate", {"set": "ltx23-sound", "prompt": "rain on a roof",
                                                       "frames": 9, "fps": 24, "sound": False, "width": 700})
                self.assertNotIn("status", r, r)
                g = self.wait()
                self.assertEqual(g["state"], "done", g)
                sent = self.requests()[-1]["body"]
                self.assertNotIn("audio_vae", sent["model"]["models"])
                self.assertEqual(sent["model"]["recipe"], "ltx23-distilled")
                self.assertEqual(sent["width"], 672)            # LTX sizes are multiples of 32
                self.assertFalse(g["result"]["sound"])
                # the download gets FFmpeg only (the model files are here)
                self.post("/api/create/download", {"set": "ltx23-sound"})
                end = time.time() + 20
                while self.get("/api/create/progress")["download"]["state"] == "downloading" and time.time() < end:
                    time.sleep(0.1)
                d = self.get("/api/create/progress")["download"]
                self.assertEqual(d["state"], "done", d)
                self.assertEqual(own.read_bytes(), program)
                st = {x["id"]: x for x in self.get("/api/create/state")["sets"]}["ltx23-sound"]
                self.assertTrue(st["ready"] and st["ffmpeg"])
                # with sound: the engine restarts with SD_FFMPEG_PATH, the audio VAE is sent, and the file has sound
                r = self.post("/api/create/generate", {"set": "ltx23-sound", "prompt": "rain on a roof",
                                                       "frames": 9, "fps": 24})
                self.assertNotIn("status", r, r)
                g = self.wait()
                self.assertEqual(g["state"], "done", g)
                sent = self.requests()[-1]["body"]
                self.assertEqual(sent["model"]["models"]["audio_vae"],
                                 "vae/vae/ltx-2.3-22b-distilled_audio_vae.safetensors")
                self.assertTrue(g["result"]["sound"])
                self.assertIn(b"+OPUS", (self.out / g["result"]["file"]).read_bytes())
                self.assertEqual(self.app.engine.ffmpeg, str(own))
        finally:
            server.close()
            own.unlink(missing_ok=True)
            self.httpd.RequestHandlerClass.state.create.engine.stop()

    def test_16_videos_become_mp4(self):
        from unittest import mock
        from quantizer.create import ffmpeg
        put_files(self.models, sets.get("wan-rapid-i2v"))
        system.save_settings({"create_mp4": "1"})
        try:
            # 1. FFmpeg is missing: the app downloads it first (here a script that writes a stand-in MP4)
            program = b'#!/bin/sh\nfor a; do last="$a"; done\nprintf FAKEMP4 > "$last"\n'
            data, src = ffmpeg_zip(program)
            server = RangeServer(data)
            src["url"] = server.url
            own = ffmpeg.own_path()
            try:
                with mock.patch.object(ffmpeg.shutil, "which", return_value=None), \
                        mock.patch.dict(ffmpeg.SOURCE, src):
                    self.post("/api/create/generate", {"set": "wan-rapid-i2v", "prompt": "a fox runs",
                                                       "init_image": PNG, "frames": 5})
                    g = self.wait()
            finally:
                server.close()
            self.assertEqual(g["state"], "done", g)
            self.assertTrue(g["result"]["file"].endswith(".mp4"), g["result"])
            self.assertEqual((self.out / g["result"]["file"]).read_bytes(), b"FAKEMP4")
            self.assertFalse((self.out / g["result"]["file"].replace(".mp4", ".webm")).exists())
            saved = json.loads((self.out / g["result"]["file"].replace(".mp4", ".json")).read_text())
            self.assertEqual(saved["file"], g["result"]["file"])
            self.assertIn(g["result"]["file"], [i["file"] for i in self.get("/api/create/gallery")["items"]])
            # 2. FFmpeg fails (the stand-in now exits 1): the WebM stays, with a note
            own.write_bytes(b"#!/bin/sh\necho 'Invalid data found when processing input' >&2\nexit 1\n")
            own.chmod(0o755)
            with mock.patch.dict(ffmpeg.SOURCE, {"size": own.stat().st_size}):
                self.post("/api/create/generate", {"set": "wan-rapid-i2v", "prompt": "a fox runs",
                                                   "init_image": PNG, "frames": 5})
                g = self.wait()
            self.assertEqual(g["state"], "done", g)
            self.assertTrue(g["result"]["file"].endswith(".webm"))
            self.assertIn("Kept as WebM (FFmpeg failed: Invalid data", g["result"]["note"])
            own.unlink()
            # 3. a real conversion with this machine's FFmpeg (the fake engine sends a real WebM for "real video")
            if shutil.which("ffmpeg"):
                self.post("/api/create/generate", {"set": "wan-rapid-i2v", "prompt": "real video of a fox",
                                                   "init_image": PNG, "frames": 5})
                g = self.wait()
                self.assertEqual(g["state"], "done", g)
                self.assertTrue(g["result"]["file"].endswith(".mp4"), g["result"])
                self.assertNotIn("note", g["result"])
                head = (self.out / g["result"]["file"]).read_bytes()[:64]
                self.assertIn(b"ftyp", head)
        finally:
            ffmpeg.own_path().unlink(missing_ok=True)
            system.save_settings({"create_mp4": "0"})

    def test_14_prompt_cleaning(self):
        from quantizer.create import improve
        self.assertEqual(improve.clean('<think>x</think>Prompt: "A fox at dawn."'), "A fox at dawn.")
        self.assertEqual(improve.clean("**Improved prompt:** A fox."), "A fox.")
        self.assertEqual(improve.clean("“A fox.”"), "A fox.")
        self.assertEqual(improve.clean('A sign that reads "Open".'), 'A sign that reads "Open".')


if __name__ == "__main__":
    unittest.main()
