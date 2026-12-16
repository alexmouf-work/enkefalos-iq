"""Entry point of eiq-python.exe: runs `-c CODE ARGS...` like `python -c`, with the app's own packages.

The installed app has no separate Python. The file dialog (without a window) and Hugging Face downloads run their
code through this helper, so their output can be read like any child program's.
"""

import sys


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] != "-c":
        print("usage: eiq-python -c CODE [ARGS...]", file=sys.stderr)
        return 2
    code = sys.argv[2]
    sys.argv = ["-c", *sys.argv[3:]]
    exec(compile(code, "<string>", "exec"), {"__name__": "__main__"})
    return 0


raise SystemExit(main())
