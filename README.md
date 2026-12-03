# Release Fixture Reproduction Check

Check whether a release tag contains the inputs and reference fixtures it
declares. Compare outputs you already have, or regenerate them from the tagged
inputs using a trusted local Docker image. The CLI requires Python 3.11+ and Git
on macOS or Linux and uses the Python standard library.

## Try the release example

```sh
git clone --branch v0.1.0 https://github.com/Joe05520/release-fixture-repro-check.git
cd release-fixture-repro-check
python3 fixture_repro.py --tag v0.1.0
```

This command checks the SHA-256 of two input files and two reference fixtures
from the tag. The bundled generator computes 12 signed integers from
`example/sequence.json`. The CSV stores the index and sample value in UTF-8
with LF line endings. The BIN stores the same values as little-endian signed
16-bit integers. The generator, sequence specification, fixtures, and test data
were created for this project. They are included under the [MIT License](LICENSE).

### Compare existing outputs

To try this mode with outputs generated from the checked-out example, run
the bundled generator on your machine and compare its results to the release tag.

```sh
candidate_dir=$(mktemp -d)
python3 example/generate.py --output-dir "$candidate_dir"
python3 fixture_repro.py --tag v0.1.0 --output-dir "$candidate_dir"
```

### Run the synthetic example offline

From the current project checkout, use a local Docker Engine with a Linux
image you trust. For this example, the Docker Official Image
`docker.io/library/python:3.12-slim-bookworm` supplies the Python runtime.
Provision it separately if needed. The verifier uses the full local image ID
and disables image pulls. Set `docker_context` to the Unix-socket context
serving your image. The release was tested with `colima-fp1` on macOS.

`fixture-example-v1` is the original synthetic example tag. Review its
manifest, generator, and input at the exact commit before approving it for
execution. The clone above includes the example tag and the release tag.

```sh
docker_context=default
git show fixture-example-v1:fixture-manifest.json
git show fixture-example-v1:example/generate.py
git show fixture-example-v1:example/sequence.json
image_id=$(docker --context "$docker_context" image inspect \
  docker.io/library/python:3.12-slim-bookworm --format '{{.Id}}')
python3 fixture_repro.py --tag fixture-example-v1 --offline \
  --trust-commit 021e3d94b18548fd9bb0260d94b41d3f4c26bd24 \
  --image "$image_id" --docker-context "$docker_context"
```

The expected result is two isolated outputs matched by SHA-256. To reproduce
another tag, review the same files at that tag and supply its full, reviewed
commit ID in `--trust-commit`. The runner verifies the tag's declared hashes
and transfers only the manifest and declared input blobs from Git. The container receives those
files in a read-only volume and writes fixtures into a separate temporary
volume. It uses a read-only root filesystem, a non-root user, a cleared
environment, and a network namespace with only loopback. The generator runs
from `/snapshot` with `{output_dir}` replaced by `/output/work`. Both
volumes are temporary and use Docker's local volume driver.

## Define a fixture manifest

Omit `--output-dir` and `--offline` to verify just the tagged files.
Use `--repo` to select a local Git repository or `--manifest` to select a
different manifest path in the tagged tree.

Use [fixture-manifest.json](fixture-manifest.json) as a starting point. The
version 1 manifest declares a fixed argument vector with exactly one
`{output_dir}` argument and the SHA-256 of every input and reference. Commit
the manifest and all listed files before tagging. Use relative paths with
ASCII letters, digits, underscores, periods, hyphens, and slash separators.
List every file needed by the generator and write only the declared fixtures
under the supplied output directory. Each fixture may specify a comparison.
The default `{"type":"sha256"}` compares the candidate hash.
`{"type":"bytes"}` compares the bytes directly.
For CSV, list the columns with explicit absolute and relative tolerance.

```json
{"type":"csv","columns":{"sample":{"atol":0.01,"rtol":0.001}}}
```

CSV comparison uses finite Python floating-point values and `math.isclose`.
It requires matching headers, row order and row widths, and compares every
undeclared column as exact text. The tag's reference still needs to match its
declared SHA-256.

## Results and runner requirements

| Exit status | Meaning |
| --- | --- |
| `0` | Tagged files verified and, when requested, outputs matched. |
| `1` | Verification failed. The diagnostic identifies the failing check. |
| `2` | Runner unavailable or unverified (`INDETERMINATE`), or invalid CLI usage. |

Run only generators you own and have reviewed. The runner relies on a trusted
local Linux Docker Engine and image. The image requires `/usr/bin/env`, a
generator executable on its PATH, and no declared volumes. Dependencies must
already be in the image or included as tagged inputs. The runner allows 60
seconds per Docker command, 256 MiB of container memory, 64 container processes,
and 16 MiB per generated regular file.

## Re-run the regression examples

From the clone, use the image ID and context from the offline example.

```sh
FIXTURE_TEST_IMAGE="$image_id" FIXTURE_TEST_CONTEXT="$docker_context" \
  python3 -m unittest discover -s tests -v
```

The integration tests build local tags in disposable repositories and check
these synthetic cases.

| Case | Expected verifier result |
| --- | --- |
| Public inputs regenerate an in-tolerance CSV and a byte-identical BIN | Pass |
| A generator reads a synthetic private file outside the checkout | Fail in the isolated generator |
| A generator completes with a CSV value outside the declared tolerance | Fail at the offending row and column |
| The required image is missing | Indeterminate |

The suite also verifies that unexpected files and symlinks are rejected.
Without `FIXTURE_TEST_IMAGE`, the Docker integration tests are skipped.
See [PROGRESS.md](PROGRESS.md) for the environments and acceptance results.
