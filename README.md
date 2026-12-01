# Release Fixture Reproduction Check

Verify the declared inputs and reference fixtures in a local Git tag. You can
also compare an existing output directory or run a trusted generator offline
in Docker. The CLI requires Python 3.11+ and Git on macOS or Linux.

## Run the synthetic example offline

From the current project checkout, use a local Docker Engine with a Linux
image you trust. For this example, the Docker Official Image
`docker.io/library/python:3.12-slim-bookworm` supplies the Python runtime.
Provision the image separately and obtain its full local ID before invoking
the verifier. Set `docker_context` to the Unix-socket context serving the
image, for example `colima-fp1` or `default`.

```sh
docker_context=default
image_id=$(docker --context "$docker_context" image inspect \
  docker.io/library/python:3.12-slim-bookworm --format '{{.Id}}')
python3 fixture_repro.py --tag fixture-example-v1 --offline \
  --trust-commit 021e3d94b18548fd9bb0260d94b41d3f4c26bd24 \
  --image "$image_id" --docker-context "$docker_context"
```

Review the exact tagged sources and generator before approving a commit for
execution. The runner verifies the tag's declared hashes and transfers only
the manifest and declared input blobs from Git. The container receives those
files in a read-only volume and writes fixtures into a separate temporary
volume. It uses a read-only root filesystem, a non-root user, a cleared
environment, and a network namespace with only loopback. The generator runs
from `/snapshot` with `{output_dir}` replaced by `/output/work`. Both
volumes are temporary and use Docker's local volume driver.

The generator computes 12 signed integers from its bundled sequence
specification. The CSV stores the index and sample value in UTF-8 with LF
line endings. The BIN stores the same values as little-endian signed 16-bit
integers. Both use the Python standard library.

## Compare existing outputs

```sh
python3 fixture_repro.py --tag fixture-example-v1 --output-dir /path/to/candidates
```

Omit `--output-dir` and `--offline` to verify just the tagged files.
Use `--repo` to select a local Git repository or `--manifest` to select a
different manifest path in the tagged tree.

The version 1 manifest declares a fixed argument vector with exactly one
`{output_dir}` argument and the SHA-256 of every input and reference. Each
fixture may also specify a comparison. The default `{"type":"sha256"}`
compares the candidate hash. `{"type":"bytes"}` compares the bytes directly.
For CSV, list the columns with explicit absolute and relative tolerance.

```json
{"type":"csv","columns":{"sample":{"atol":0.01,"rtol":0.001}}}
```

CSV comparison uses finite Python floating-point values and `math.isclose`.
It requires matching headers, row order and row widths, and compares every
undeclared column as exact text. The tag's reference still needs to match its
declared SHA-256.

Exit status `0` indicates a match or a valid tag, `1` indicates a verification
failure, and `2` indicates an unavailable or unverified runner or invalid CLI
usage. The runner expects a trusted local Linux Docker Engine and a trusted
image with no declared volumes and with `/usr/bin/env`. It allows 60 seconds per
Docker command and caps generated regular files at 16 MiB each.

Run the regression suite with `python3 -m unittest discover -s tests -v`.
Set `FIXTURE_TEST_IMAGE` to a trusted local image ID and
`FIXTURE_TEST_CONTEXT` to its Docker context to include the Docker integration
tests.
