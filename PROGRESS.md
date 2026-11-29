# Milestone log

## 2026-11-29 — Tagged synthetic fixture example

- Started at 17:00:36 and finished acceptance at 17:03:58 Asia/Taipei.
- Implementation commit `021e3d94b18548fd9bb0260d94b41d3f4c26bd24`. Annotated local example tag `fixture-example-v1`.
- The manifest lists the generator and its sequence specification as inputs. The generated CSV and BIN both represent the same 12 synthetic signed 16-bit values.
- In a fresh `git clone --no-local` at the example tag, the CLI verified both inputs and both reference fixtures. The documented generation command created both outputs in a fresh temporary directory. Both SHA-256 checks and direct `cmp` comparisons passed. The checkout was clean before and after the run.
- All seven `unittest` regressions passed in that checkout. Coverage includes worktree edits, a branch passed as a tag, incorrect reference and output bytes, path traversal and symlinks.
- The verified environment was macOS with Python 3.12.5 and Git 2.46.0. This milestone uses manual host generation and exact SHA-256 comparison. Isolated execution, the outside-repository dependency case, and CSV numeric tolerance are scheduled for 2026-12-01.
