# PyInstaller build of the desktop app: pyinstaller packaging/enkefalos-iq.spec  (run from the repository root)
# Output: dist/Enkefalos IQ/ with "Enkefalos IQ" (the window) and "eiq-python" (the helper), sharing one folder.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICON = os.path.join(SPECPATH, "enkefalos-iq.ico")
DATAS = [(os.path.join(ROOT, "web"), "web"), (os.path.join(ROOT, "calibration"), "calibration"),
         (os.path.join(ROOT, "converter"), "converter")]
HUB = collect_submodules("huggingface_hub")
# heavy packages that huggingface_hub can use but the app never needs (the converter has its own environment)
HEAVY = ["torch", "tensorflow", "jax", "transformers", "tokenizers", "safetensors", "numpy", "pandas", "pyarrow",
         "PIL", "matplotlib", "scipy", "fastai", "gradio", "IPython", "pytest"]

app = Analysis([os.path.join(SPECPATH, "desktop_entry.py")], pathex=[ROOT], datas=DATAS,
               hiddenimports=HUB + ["webview"], excludes=HEAVY + ["tkinter"])
helper = Analysis([os.path.join(SPECPATH, "helper_entry.py")], pathex=[ROOT], hiddenimports=HUB + ["tkinter.filedialog"],
                  excludes=HEAVY + ["webview"])

app_pyz = PYZ(app.pure)
helper_pyz = PYZ(helper.pure)

app_exe = EXE(app_pyz, app.scripts, [], exclude_binaries=True, name="Enkefalos IQ", icon=ICON,
              console=False, upx=False)
helper_exe = EXE(helper_pyz, helper.scripts, [], exclude_binaries=True, name="eiq-python", icon=ICON,
                 console=True, upx=False)

coll = COLLECT(app_exe, helper_exe, app.binaries, app.datas, helper.binaries, helper.datas,
               name="Enkefalos IQ", upx=False)
