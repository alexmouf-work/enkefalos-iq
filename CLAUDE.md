# Quantizer: house rules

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
- **Engine:** llama.cpp tools, run as child processes. The app reads their output for progress.
- **Tests:** run only the tests that touch what changed.
