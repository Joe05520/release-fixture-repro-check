import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]
TAG = "sample"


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

    def run_cli(self, tag=TAG, *args):
        return subprocess.run(
            [sys.executable, PROJECT / "fixture_repro.py", "--repo", self.repo,
             "--tag", tag, *args],
            cwd=self.root,
            capture_output=True,
            text=True,
        )

    def generate(self):
        output = self.root / "output"
        subprocess.run(
            [sys.executable, "example/generate.py", "--output-dir", output],
            cwd=self.repo,
            check=True,
        )
        return output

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


if __name__ == "__main__":
    unittest.main()
