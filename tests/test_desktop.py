"""The desktop parts: where files are, the helper, the converter set-up, the second-copy wake-up, the llama.cpp fetch."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))
os.environ.setdefault("QUANTIZER_HOME", tempfile.mkdtemp(prefix="eiq-test-"))

from quantizer import bundle, convsetup, desktop, launch, tools  # noqa: E402
from quantizer.server import serve  # noqa: E402

import fetch_llama  # noqa: E402


class BundleTest(unittest.TestCase):
    def test_from_source(self):
        self.assertFalse(bundle.FROZEN)
        self.assertEqual(bundle.ROOT, ROOT)
        self.assertEqual(bundle.python(), sys.executable)

    def test_converter_python_order(self):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / "env"
            with mock.patch.object(bundle, "CONVERTER_ENV", env):
                self.assertEqual(bundle.converter_python({}), sys.executable)
                self.assertEqual(bundle.converter_python({"converter_python": "/x/python"}), "/x/python")
                made = bundle.env_python(env)
                made.parent.mkdir(parents=True)
                made.write_text("")
                self.assertEqual(bundle.converter_python({}), str(made))
                with mock.patch.object(bundle, "FROZEN", True):
                    made.unlink()
                    self.assertIsNone(bundle.converter_python({}))

    def test_no_python_means_converter_missing(self):
        self.assertEqual(tools.converter_problem(None), "python")
        with mock.patch.object(bundle, "FROZEN", True), mock.patch.object(bundle, "CONVERTER_ENV", Path("/nonexistent")):
            with self.assertRaises(FileNotFoundError):
                tools.converter_python({})

    def test_install_folder_llama_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            inst = Path(d)
            b, s = inst / "llama.cpp" / "bin", inst / "llama.cpp" / "src"
            b.mkdir(parents=True)
            s.mkdir(parents=True)
            for p in tools.PROGRAMS:
                (b / f"{p}{tools.EXE}").write_text("")
            (s / "convert_hf_to_gguf.py").write_text("")
            with mock.patch.object(bundle, "INSTALL", inst):
                self.assertEqual(tools.find_bin({}), b)
                self.assertEqual(tools.find_src({}), s)


class HelperTest(unittest.TestCase):
    def test_runs_code_with_arguments(self):
        out = subprocess.run([sys.executable, str(ROOT / "packaging" / "helper_entry.py"), "-c",
                              "import sys; print(sys.argv)", "one", "two"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "['-c', 'one', 'two']")

    def test_refuses_other_use(self):
        out = subprocess.run([sys.executable, str(ROOT / "packaging" / "helper_entry.py"), "script.py"],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 2)


class ConverterSetupTest(unittest.TestCase):
    def test_finds_this_python(self):
        found = convsetup.find_python()
        self.assertTrue(found and Path(found).is_file())

    def test_requirements_file(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d)
            self.assertIsNone(convsetup.requirements(src))
            (src / "requirements.txt").write_text("")
            self.assertEqual(convsetup.requirements(src), src / "requirements.txt")
            (src / "requirements").mkdir()
            (src / "requirements" / "requirements-convert_hf_to_gguf.txt").write_text("")
            self.assertEqual(convsetup.requirements(src).name, "requirements-convert_hf_to_gguf.txt")

    def test_fails_plainly_without_source(self):
        s = convsetup.Setup()
        with mock.patch.object(tools, "find_src", return_value=None):
            s.start({})
            for _ in range(50):
                if s.snapshot()["state"] != "running":
                    break
                time.sleep(0.05)
        snap = s.snapshot()
        self.assertEqual(snap["state"], "failed")
        self.assertIn("converter was not found", snap["error"])

    def test_fails_plainly_without_python(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "requirements.txt").write_text("")
            s = convsetup.Setup()
            with mock.patch.object(tools, "find_src", return_value=Path(d)), \
                    mock.patch.object(convsetup, "find_python", return_value=None):
                s.start({})
                for _ in range(50):
                    if s.snapshot()["state"] != "running":
                        break
                    time.sleep(0.05)
            self.assertIn("python.org", s.snapshot()["error"])


class SecondCopyTest(unittest.TestCase):
    def test_wake_and_show(self):
        httpd, port = serve(8960)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        shown = threading.Event()
        try:
            with tempfile.TemporaryDirectory() as d:
                run = Path(d) / "desktop.json"
                with mock.patch.object(desktop, "RUN_FILE", run):
                    self.assertFalse(desktop.wake_running())  # no run file
                    run.write_text(json.dumps({"pid": 1, "port": port}))
                    with mock.patch.object(bundle, "on_show", shown.set):
                        self.assertTrue(desktop.wake_running())
                    self.assertTrue(shown.is_set())
                    run.write_text(json.dumps({"pid": 1, "port": 1}))  # a stale file: nothing answers
                    self.assertFalse(desktop.wake_running(timeout=0.5))
        finally:
            launch.stop(httpd, say=lambda *_: None)
            httpd.shutdown()
            httpd.server_close()

    def test_converter_state_route(self):
        httpd, port = serve(8970)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/converter", timeout=5) as r:
                self.assertEqual(json.loads(r.read())["state"], "idle")
        finally:
            launch.stop(httpd, say=lambda *_: None)
            httpd.shutdown()
            httpd.server_close()


class FetchLlamaTest(unittest.TestCase):
    def test_picks_newest_cuda_12_with_runtime(self):
        names = ["llama-b7000-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip",
                 "llama-b7000-bin-win-cuda-12.8-x64.zip",  # no runtime of its own
                 "llama-b7000-bin-win-cuda-13.1-x64.zip", "cudart-llama-bin-win-cuda-13.1-x64.zip",
                 "llama-b7000-bin-win-cpu-x64.zip"]
        build, runtime = fetch_llama.pick_assets([{"name": n} for n in names])
        self.assertEqual(build["name"], "llama-b7000-bin-win-cuda-12.4-x64.zip")
        self.assertEqual(runtime["name"], "cudart-llama-bin-win-cuda-12.4-x64.zip")

    def test_no_cuda_build_is_an_error(self):
        with self.assertRaises(SystemExit):
            fetch_llama.pick_assets([{"name": "llama-b1-bin-win-cpu-x64.zip"}])


class FetchSdTest(unittest.TestCase):
    NAMES = ["sd-master-b76a6c3-bin-win-cuda12-x64.zip", "cudart-sd-bin-win-cu12-x64.zip",
             "sd-master-b76a6c3-bin-win-cpu-x64.zip", "sd-master-b76a6c3-bin-win-vulkan-x64.zip"]

    def test_picks_the_cuda_build_with_its_runtime_or_the_cpu_build(self):
        import fetch_sd
        assets = [{"name": n} for n in self.NAMES]
        self.assertEqual([a["name"] for a in fetch_sd.pick_assets(assets)], self.NAMES[:2])
        self.assertEqual([a["name"] for a in fetch_sd.pick_assets(assets, "cpu")], [self.NAMES[2]])
        with self.assertRaises(SystemExit):
            fetch_sd.pick_assets(assets[:1])


if __name__ == "__main__":
    unittest.main()


class TitleBarApi(unittest.TestCase):
    """The page's title bar reaches the window only through these methods."""

    def test_delegates_to_the_window(self):
        from unittest import mock
        from quantizer import desktop
        win = mock.Mock()
        closes = []
        api = desktop.WindowApi(win, lambda: closes.append(1))
        with mock.patch.object(desktop.winframe, "toggle_maximize", return_value=True) as tm, \
             mock.patch.object(desktop.winframe, "begin") as begin, \
             mock.patch.object(desktop.winframe, "set_zoom") as zoom:
            api.minimize()
            self.assertTrue(api.toggle_maximize())
            api.begin("se")
            api.set_zoom(1.25)
            api.close()
        win.minimize.assert_called_once()
        tm.assert_called_once_with(win)
        begin.assert_called_once_with(win, "se")
        zoom.assert_called_once_with(win, 1.25)
        self.assertEqual(closes, [1])

    def test_only_its_methods_are_public(self):
        from quantizer import desktop
        public = sorted(n for n in dir(desktop.WindowApi) if not n.startswith("_"))
        self.assertEqual(public, ["begin", "close", "is_maximized", "minimize", "set_zoom", "toggle_maximize"])

    def test_unknown_edge_does_nothing(self):
        from unittest import mock
        from quantizer import winframe
        win = mock.Mock()
        with mock.patch.object(winframe, "_on_ui") as ui:
            winframe.begin(win, "middle")
        ui.assert_not_called()


class WindowSize(unittest.TestCase):
    def test_fits_small_screens(self):
        from quantizer import winframe
        self.assertEqual(winframe.fit_size((1280, 860), (820, 560), (1024, 720)), ((942, 662), (820, 560)))
        self.assertEqual(winframe.fit_size((1280, 860), (820, 560), (800, 560)), ((736, 515), (736, 515)))
        self.assertEqual(winframe.fit_size((1280, 860), (820, 560), (2560, 1400)), ((1280, 860), (820, 560)))
        self.assertEqual(winframe.fit_size((1280, 860), (820, 560), None), ((1280, 860), (820, 560)))

    def test_centred_in_the_work_area(self):
        from quantizer import winframe
        self.assertEqual(winframe.centred((942, 662), (0, 0, 1024, 720)), (41, 29))
        self.assertEqual(winframe.centred((800, 600), (48, 0, 1872, 1040)), (584, 220))   # taskbar on the left
        self.assertEqual(winframe.centred((800, 600), None), (None, None))


class EdgeResize(unittest.TestCase):
    def test_edges(self):
        from quantizer.winframe import new_rect
        r = (100, 100, 900, 700)
        self.assertEqual(new_rect(r, "se", 50, 30, (400, 300)), (100, 100, 950, 730))
        self.assertEqual(new_rect(r, "nw", -20, -10, (400, 300)), (80, 90, 900, 700))
        self.assertEqual(new_rect(r, "e", -600, 0, (400, 300)), (100, 100, 500, 700))     # not below the smallest size
        self.assertEqual(new_rect(r, "n", 0, 500, (400, 300)), (100, 400, 900, 700))
        self.assertEqual(new_rect(r, "s", 0, 0, (400, 300)), r)
