# Milestone log

## 2026-11-29 — Tagged synthetic fixture example

- Started at 17:00:36 and finished acceptance at 17:03:58 Asia/Taipei.
- Implementation commit `021e3d94b18548fd9bb0260d94b41d3f4c26bd24`. Annotated local example tag `fixture-example-v1`.
- The manifest lists the generator and its sequence specification as inputs. The generated CSV and BIN both represent the same 12 synthetic signed 16-bit values.
- In a fresh `git clone --no-local` at the example tag, the CLI verified both inputs and both reference fixtures. The documented generation command created both outputs in a fresh temporary directory. Both SHA-256 checks and direct `cmp` comparisons passed. The checkout was clean before and after the run.
- All seven `unittest` regressions passed in that checkout. Coverage includes worktree edits, a branch passed as a tag, incorrect reference and output bytes, path traversal and symlinks.
- The verified environment was macOS with Python 3.12.5 and Git 2.46.0. This milestone uses manual host generation and exact SHA-256 comparison. Isolated execution, the outside-repository dependency case, and CSV numeric tolerance are scheduled for 2026-12-01.

## 2026-12-01 — Offline Docker runner and fixture comparisons

- Started at 17:00:38 and finished acceptance at 17:08:15 Asia/Taipei.
- Implementation commit `fa7275a`. The runner requires an explicitly trusted tag commit and a full ID for a trusted local Linux image. It verifies container settings before starting the generator.
- Docker mounts two new local volumes. The read-only snapshot contains the verified manifest and declared input blobs. Results are read from the temporary output volume, with undeclared files and links rejected. The container has a read-only root filesystem, runs as a non-root user with a cleared environment, and uses Docker's none network.
- A fresh `git clone --no-local` verified `fixture-example-v1` and reproduced both fixtures by SHA-256. All 14 tests passed in the same clone, including five Docker integration tests. An in-tolerance CSV with a byte-identical BIN passed. A generator depending on a synthetic private sibling path failed with a missing file. A generator producing values outside its declared tolerance failed comparison. An unavailable image produced `INDETERMINATE`. The clone stayed clean and all test containers and volumes were removed.
- Host verification used macOS, Python 3.12.5, Git 2.46.0, and Docker Engine 29.5.2 through Colima context `colima-fp1`. The existing official Ubuntu image lacked Python. The Docker Official Image `docker.io/library/python:3.12-slim-bookworm` was provisioned before testing. Its verified arm64 local ID was `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`. The offline runner uses `--pull=never`.
- The runner expects a trusted local Linux Docker Engine and a trusted image with no declared volumes. It launches executables by name from the image's PATH. CSV comparison uses finite floating-point values with per-column absolute and relative tolerances. Each generated regular file has a 16 MiB limit and each Docker command has a 60-second timeout.
- Documentation, license, release examples and final verification are scheduled for 2026-12-03 before public GitHub publication.

## 2026-12-03 — v0.1.0 release acceptance

- Started at 17:00:39 and completed the clean-clone acceptance at 17:03:13 Asia/Taipei. Release documentation and the MIT license are in commit `c22200c`.
- A fresh `git clone --no-local` verified two declared inputs and two reference fixtures at `fixture-example-v1`. The candidate CSV and BIN both matched by SHA-256 and direct binary comparison. The offline runner independently regenerated the same fixtures and both matched by SHA-256.
- All 14 regressions passed, including five Docker integration tests. Public inputs reproduced an in-tolerance CSV and byte-identical BIN. The synthetic sibling-file dependency failed inside the container and the out-of-tolerance CSV failed comparison. The runner also rejected unexpected outputs and symlinks and reported a missing local image as indeterminate.
- Verified on macOS with Python 3.12.5, Git 2.46.0, Docker Engine 29.5.2, and the same local arm64 Python image as the December 1 milestone. The checkout stayed clean and no test containers or volumes remained.
- Docker and the preinstalled image are required for an offline result. The documented runner and CSV limits apply to v0.1.0. The generator, fixtures, and negative examples are synthetic and included under the MIT license.
