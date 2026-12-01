import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
TAG = "sample"
DOCKER_IMAGE = os.environ.get("FIXTURE_TEST_IMAGE", "")
DOCKER_CONTEXT = os.environ.get("FIXTURE_TEST_CONTEXT", "default")


class VerificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        for directory in ("example", "fixtures"):
            shutil.copytree(PROJECT / directory, self.repo / directory)
        self.manifest = self.repo / "fixture-manifest.json"
        shutil.copyfile(PROJECT / self.manifest.name, self.manifest)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Fixture test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "tag.gpgsign", "false")
        self.commit_tag()

    def git(self, *args):
        subprocess.run(
            ["git", *args], cwd=self.repo, check=True, capture_output=True
        )

    def commit_tag(self, tag=TAG):
        self.git("add", ".")
        self.git("commit", "-m", f"Prepare {tag}")
        self.git("tag", "-a", tag, "-m", tag)

    def run_cli(self, tag=TAG, *args, env=None):
        return subprocess.run(
            [sys.executable, PROJECT / "fixture_repro.py", "--repo", self.repo,
             "--tag", tag, *args],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
        )

    def generate(self):
        output = self.root / "output"
        self.generate_into(output)
        return output

    def generate_into(self, output):
        subprocess.run(
            [sys.executable, "example/generate.py", "--output-dir", output],
            cwd=self.repo,
            check=True,
        )

    def rewrite_manifest(self, update):
        document = json.loads(self.manifest.read_text(encoding="utf-8"))
        update(document)
        self.manifest.write_text(json.dumps(document), encoding="utf-8")

    def append_generator(self, tag, code, comparisons=False):
        generator = self.repo / "example/generate.py"
        with generator.open("a", encoding="utf-8") as stream:
            stream.write("\n" + code + "\n")
        digest = hashlib.sha256(generator.read_bytes()).hexdigest()
        if comparisons:
            self.set_csv_comparison()
        self.rewrite_manifest(lambda doc: doc["inputs"][0].update(sha256=digest))
        self.commit_tag(tag)

    def set_csv_comparison(self):
        def update(doc):
            doc["fixtures"][0]["comparison"] = {
                "type": "csv", "columns": {"sample": {"atol": 0.01, "rtol": 0.001}},
            }
            doc["fixtures"][1]["comparison"] = {"type": "bytes"}

        self.rewrite_manifest(update)

    def run_offline(self, tag, image=DOCKER_IMAGE, commit=None, context=DOCKER_CONTEXT):
        if commit is None:
            commit = subprocess.check_output(
                ["git", "rev-parse", f"{tag}^{{commit}}"], cwd=self.repo, text=True,
            ).strip()
        return self.run_cli(
            tag, "--offline", "--trust-commit", commit, "--image", image,
            "--docker-context", context,
            env={**os.environ, "FIXTURE_TEST_HOST_SECRET": "synthetic-host-only-value"},
        )

    def test_verifies_generated_outputs_using_tagged_reference(self):
        output = self.generate()
        self.manifest.write_text("edited worktree manifest", encoding="utf-8")
        (self.repo / "fixtures/samples.bin").write_bytes(b"edited worktree fixture")
        result = self.run_cli(TAG, "--output-dir", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 candidate output(s) matched", result.stdout)

    def test_branch_is_not_accepted_as_tag(self):
        result = self.run_cli("main")
        self.assertEqual(result.returncode, 1)
        self.assertIn("git rev-parse failed", result.stderr)

    def test_mismatched_generated_csv_fails(self):
        output = self.generate()
        with (output / "fixtures/samples.csv").open("ab") as stream:
            stream.write(b"12,1\n")
        result = self.run_cli(TAG, "--output-dir", output)
        self.assertEqual(result.returncode, 1)
        self.assertIn("output SHA-256 mismatch for 'fixtures/samples.csv'", result.stderr)

    def test_mismatched_tagged_fixture_fails(self):
        (self.repo / "fixtures/samples.bin").write_bytes(b"tagged mismatch")
        self.commit_tag("wrong-hash")
        result = self.run_cli("wrong-hash")
        self.assertEqual(result.returncode, 1)
        self.assertIn("tagged SHA-256 mismatch for 'fixtures/samples.bin'", result.stderr)

    def test_manifest_path_traversal_fails(self):
        document = json.loads(self.manifest.read_text(encoding="utf-8"))
        document["inputs"][0]["path"] = "../outside.py"
        self.manifest.write_text(json.dumps(document), encoding="utf-8")
        self.commit_tag("outside-path")
        result = self.run_cli("outside-path")
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid public path: '../outside.py'", result.stderr)

    def test_tagged_symlink_fails(self):
        target = self.repo / "example/generate.py"
        target.unlink()
        target.symlink_to("sequence.json")
        self.commit_tag("tag-symlink")
        result = self.run_cli("tag-symlink")
        self.assertEqual(result.returncode, 1)
        self.assertIn("tag path is not a regular file: 'example/generate.py'", result.stderr)

    def test_candidate_symlinks_fail(self):
        output = self.generate()
        fixtures = output / "fixtures"
        elsewhere = self.root / "elsewhere"
        fixtures.rename(elsewhere)
        fixtures.symlink_to(elsewhere, target_is_directory=True)
        result = self.run_cli(TAG, "--output-dir", output)
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot read output 'fixtures/samples.csv'", result.stderr)

        fixtures.unlink()
        fixtures.mkdir()
        (fixtures / "samples.csv").symlink_to(elsewhere / "samples.csv")
        result = self.run_cli(TAG, "--output-dir", output)
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot read output 'fixtures/samples.csv'", result.stderr)


    def test_declared_csv_tolerance_and_exact_fields(self):
        self.set_csv_comparison()
        self.commit_tag("comparisons")
        output = self.generate()
        fixture = output / "fixtures/samples.csv"
        original = fixture.read_text(encoding="utf-8")
        first, *remaining = original.splitlines()
        index, value = remaining[0].split(",")
        within_tolerance = f"{index},{float(value) + 0.005}"
        cases = {
            within_tolerance: (0, "CSV tolerances, bytes"),
            f"{index},{float(value) + 1}": (0, "CSV tolerances, bytes"),
            f"{index},{float(value) + 100}": (1, "row 2, column 'sample' differs"),
            f"{index},NaN": (1, "row 2, column 'sample' differs"),
            f"{int(index) + 1},{value}": (1, "row 2, column 'index' differs"),
            f"{index},{value},extra": (1, "column count differs"),
        }
        for replacement, (code, message) in cases.items():
            with self.subTest(replacement=replacement):
                fixture.write_text("\n".join([first, replacement, *remaining[1:]]) + "\n")
                result = self.run_cli("comparisons", "--output-dir", output)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(message, result.stdout + result.stderr)
        fixture.write_text(original)
        (output / "fixtures/samples.bin").write_bytes(b"incorrect")
        result = self.run_cli("comparisons", "--output-dir", output)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("output byte mismatch", result.stderr)

    def test_offline_requires_the_exact_trusted_commit(self):
        result = self.run_offline(TAG, image="sha256:" + "1" * 64, commit="0" * 40)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("tag does not resolve to the explicitly trusted commit", result.stderr)

    @unittest.skipUnless(DOCKER_IMAGE, "set FIXTURE_TEST_IMAGE for the Docker integration tests")
    def test_offline_regeneration_uses_only_verified_public_inputs(self):
        self.append_generator("isolated", """
import os
assert os.getuid() != 0
assert "FIXTURE_TEST_HOST_SECRET" not in os.environ
assert {item.name for item in Path("/sys/class/net").iterdir()} == {"lo"}
assert not Path("/snapshot/.git").exists()
assert not Path("/snapshot/fixtures/samples.csv").exists()
assert not Path("/snapshot/untracked-token").exists()
assert not os.access("/snapshot", os.W_OK)
assert not os.access("/output", os.W_OK)
result = Path("/output/work/fixtures/samples.csv")
lines = result.read_text().splitlines()
index, value = lines[1].split(",")
lines[1] = f"{index},{float(value) + 0.005}"
result.write_text("\\n".join(lines) + "\\n")
""", comparisons=True)
        (self.repo / "untracked-token").write_text("synthetic untracked", encoding="utf-8")
        (self.repo / "example/generate.py").write_text("raise SystemExit(90)", encoding="utf-8")
        result = self.run_offline("isolated")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 isolated output(s) matched by CSV tolerances, bytes", result.stdout)

    @unittest.skipUnless(DOCKER_IMAGE, "set FIXTURE_TEST_IMAGE for the Docker integration tests")
    def test_offline_external_private_dependency_fails(self):
        (self.root / "private-marker.txt").write_text("test data only", encoding="utf-8")
        self.append_generator("private", """
assert Path("../private-marker.txt").read_text() == "test data only"
""")
        # The same synthetic command succeeds when the sibling file is available.
        self.generate_into(self.root / "host-comparison")
        result = self.run_offline("private")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("isolated generator failed", result.stderr)
        self.assertIn("FileNotFoundError", result.stderr)
        self.assertIn("private-marker.txt", result.stderr)

    @unittest.skipUnless(DOCKER_IMAGE, "set FIXTURE_TEST_IMAGE for the Docker integration tests")
    def test_offline_successful_command_with_different_output_fails(self):
        self.append_generator("mismatch", """
result = Path("/output/work/fixtures/samples.csv")
lines = result.read_text().splitlines()
index, value = lines[1].split(",")
lines[1] = f"{index},{float(value) + 100}"
result.write_text("\\n".join(lines) + "\\n")
""", comparisons=True)
        result = self.run_offline("mismatch")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("row 2, column 'sample' differs", result.stderr)

    @unittest.skipUnless(DOCKER_IMAGE, "set FIXTURE_TEST_IMAGE for the Docker integration tests")
    def test_offline_unexpected_outputs_and_symlinks_fail(self):
        cases = {
            "extra": 'Path("/output/work/extra").write_text("extra")',
            "link": (
                'item = Path("/output/work/fixtures/samples.csv")\n'
                'item.unlink()\nitem.symlink_to("/snapshot/example/sequence.json")'
            ),
        }
        for tag, code in cases.items():
            with self.subTest(tag=tag):
                (self.repo / "example/generate.py").write_bytes(
                    (PROJECT / "example/generate.py").read_bytes()
                )
                self.append_generator(tag, code)
                result = self.run_offline(tag)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("unexpected or non-regular isolated output", result.stderr)

    @unittest.skipUnless(DOCKER_IMAGE, "set FIXTURE_TEST_IMAGE for the Docker integration tests")
    def test_offline_image_unavailable_is_indeterminate(self):
        result = self.run_offline(TAG, image="sha256:" + "1" * 64)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("INDETERMINATE: Docker image failed", result.stderr)


if __name__ == "__main__":
    unittest.main()
