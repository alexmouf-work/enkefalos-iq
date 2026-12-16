# Enkefalos IQ: house rules

The app is Enkefalos IQ (Inference Quantizer). The repository is `enkefalos-iq` (renamed from `quantizer`); the Python
package keeps the name `quantizer`.

- **Branches:** `main` holds the first commit only. All work goes to `development`. Merge to `main` only when the
  principal says so.
- **Commits:** as the principal (git `user.name` alexmouf-work). No AI names, co-author lines or session links in
  commits or files.
- **Look:** LEMMA's style rules (lemma `design/style-rules/general.md`). Greyscale accent, green progress bars,
  Inter, 3 px borders, tessellated button for the one next step, light and dark themes, 4.5:1 text contrast, no
  emojis. Copy: LEMMA's `copy/STYLE.md` (short names, sentence case, status in three words or fewer).
- **Production standard:** build as if for release. No demo or test markers in the interface. `--demo` is a
  hidden flag for development only. Security headers stay on; errors show a plain message and go to the log.
- **Icons:** LEMMA's own (`src/ui/icons.ts`): the moon swaps light and dark, three dots open Settings.
- **Logo:** the layered brain tile (`web/logo-*.png`), from the principal.
- **Infer:** works like Claude for Desktop in what matters to the user, with our own code. Edits and commands run
  without asking inside a workspace and ask outside it. Tests use `tests/fake_llama_server.py`.
- **Engine:** llama.cpp tools, run as child processes. The app reads their output for progress.
- **Tests:** run only the tests that touch what changed.
- **Desktop app:** installed with `packaging/installer.iss` (Inno Setup 6.7, follows Windows light or dark, the app's
  colours). `quantizer/desktop.py` opens the window; `quantizer/bundle.py` knows where files are when installed. Code
  that runs as a child Python goes through `bundle.python()`, never `sys.executable`. The Windows build and its checks
  run in `.github/workflows/windows-app.yml`.
- **Website:** `site/` only, served by Vercel at iq.enkefalos.co.uk. Logo, name, one download button. Nothing else.

