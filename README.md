# Release Fixture Reproduction Check

Check a Git tag's declared inputs and reference fixtures, then compare
regenerated files against the tag by SHA-256. The CLI uses Python 3.11+ and
Git on macOS or Linux. It reads the manifest and reference bytes from Git
objects and accepts an optional directory of candidate outputs.

## Try the synthetic example

From a clone of this repository, check out the example tag and generate the
candidate files in a fresh temporary directory. The generation command below
is the fixed command in the tagged manifest.

```sh
git switch --detach fixture-example-v1
output_dir=$(mktemp -d)
python3 example/generate.py --output-dir "$output_dir"
python3 fixture_repro.py --tag fixture-example-v1 --output-dir "$output_dir"
```

The generator computes 12 signed integer samples using the included sequence
specification. The CSV stores the zero-based index and sample value in UTF-8
with LF line endings. The BIN stores the same values as little-endian signed
16-bit integers. Both formats use the Python standard library.

## Manifest and status

`fixture-manifest.json` records the schema version, an argv with one
`{output_dir}` argument, and SHA-256 values for the source files and expected
fixtures. The sample's command is intended to run from the root of the tagged
checkout. The CLI verifies only the input and fixture paths declared in the
manifest. Use `--repo` to select a different local repository or
`--manifest` to select a different manifest path relative to the tagged tree.

With `--output-dir`, a pass confirms that each declared candidate fixture
matches its tagged reference byte for byte by SHA-256. Omit the option to
verify the tag alone. The verifier treats the command as manifest data. The
example command above runs in your regular checkout environment. Run
`python3 -m unittest discover -s tests -v` for the regression checks.
