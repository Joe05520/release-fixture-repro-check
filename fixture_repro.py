#!/usr/bin/env python3
"""Verify the public inputs and fixtures declared in a local Git tag."""

import argparse
import csv
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import io
from itertools import zip_longest
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from offline_runner import OutputError, RunnerError, offline_outputs


MANIFEST_NAME = "fixture-manifest.json"
OUTPUT_TOKEN = "{output_dir}"
PATH_COMPONENT = re.compile(r"[A-Za-z0-9_.-]+")
SHA256 = re.compile(r"[0-9a-f]{64}")


class CheckError(Exception):
    """The tag, manifest, or checked files failed verification."""


@dataclass(frozen=True)
class FileRecord:
    path: str
    sha256: str
    comparison: str = "sha256"
    columns: tuple[tuple[str, float, float], ...] = ()


@dataclass(frozen=True)
class Manifest:
    command: tuple[str, ...]
    inputs: tuple[FileRecord, ...]
    fixtures: tuple[FileRecord, ...]


def public_path(value):
    if not isinstance(value, str):
        raise CheckError("manifest paths must be strings")
    for part in value.split("/"):
        if (
            not PATH_COMPONENT.fullmatch(part)
            or part.endswith(".")
            or part.lower() == ".git"
        ):
            raise CheckError(f"invalid public path: {value!r}")
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CheckError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def parse_comparison(value):
    if not isinstance(value, dict):
        raise CheckError("fixture comparison must be an object")
    method = value.get("type")
    if method in ("sha256", "bytes") and set(value) == {"type"}:
        return method, ()
    if method != "csv" or set(value) != {"type", "columns"}:
        raise CheckError("fixture comparison requires type sha256, bytes, or csv")
    columns = value["columns"]
    if not isinstance(columns, dict) or not columns:
        raise CheckError("CSV comparison requires numeric column tolerances")
    tolerances = []
    for name, limits in columns.items():
        if not name or not isinstance(limits, dict) or set(limits) != {"atol", "rtol"}:
            raise CheckError(f"CSV column {name!r} requires atol and rtol")
        absolute, relative = limits["atol"], limits["rtol"]
        if not valid_tolerance(absolute) or not valid_tolerance(relative):
            raise CheckError(f"invalid CSV tolerances for {name!r}")
        tolerances.append((name, float(absolute), float(relative)))
    return method, tuple(tolerances)


def valid_tolerance(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def parse_manifest(blob, manifest_path):
    try:
        document = json.loads(blob.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError) as error:
        raise CheckError(f"invalid manifest JSON: {error}") from error
    if not isinstance(document, dict) or set(document) != {
        "version", "command", "inputs", "fixtures"
    }:
        raise CheckError("manifest requires version, command, inputs, and fixtures")
    if type(document["version"]) is not int or document["version"] != 1:
        raise CheckError("manifest version must be 1")
    command = document["command"]
    if (
        not isinstance(command, list)
        or not command
        or any(
            not isinstance(arg, str) or not arg or "\0" in arg
            for arg in command
        )
        or command[0] == OUTPUT_TOKEN
        or command.count(OUTPUT_TOKEN) != 1
    ):
        raise CheckError(f"command requires an argv with one {OUTPUT_TOKEN} argument")

    seen = {manifest_path.lower()}

    def records(key):
        entries = document[key]
        if not isinstance(entries, list) or not entries:
            raise CheckError(f"{key} must be a nonempty array")
        result = []
        for entry in entries:
            fields = {"path", "sha256"}
            allowed = (fields, fields | {"comparison"}) if key == "fixtures" else (fields,)
            if not isinstance(entry, dict) or set(entry) not in allowed:
                raise CheckError(f"invalid fields in {key} entry")
            path = public_path(entry["path"])
            digest = entry["sha256"]
            if not isinstance(digest, str) or not SHA256.fullmatch(digest):
                raise CheckError(f"invalid SHA-256 for {path!r}")
            if path.lower() in seen:
                raise CheckError(f"duplicate manifest path: {path!r}")
            seen.add(path.lower())
            comparison, columns = parse_comparison(
                entry.get("comparison", {"type": "sha256"})
            )
            result.append(FileRecord(path, digest, comparison, columns))
        return tuple(result)

    return Manifest(tuple(command), records("inputs"), records("fixtures"))


class TagSnapshot:
    def __init__(self, repo, tag):
        self.repo = repo
        self.env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
        ref = f"refs/tags/{tag}"
        self.git("check-ref-format", ref)
        self.commit = self.git(
            "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"
        ).decode("ascii").strip()

    def argv(self, *args):
        return ("git", "--no-replace-objects", "--literal-pathspecs", *args)

    def git(self, *args):
        result = subprocess.run(
            self.argv(*args), cwd=self.repo, env=self.env, capture_output=True
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise CheckError(f"git {args[0]} failed: {detail or 'invalid reference'}")
        return result.stdout

    @contextmanager
    def file(self, path):
        listing = self.git("ls-tree", "-z", "--full-tree", self.commit, "--", path)
        header, separator, name = listing.partition(b"\t")
        if not separator or name != path.encode("ascii") + b"\0":
            raise CheckError(f"tag does not contain {path!r}")
        mode, kind, oid = header.decode("ascii").split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise CheckError(f"tag path is not a regular file: {path!r}")
        with subprocess.Popen(
            self.argv("cat-file", "blob", oid), cwd=self.repo, env=self.env,
            stdout=subprocess.PIPE,
        ) as process:
            with process.stdout as stream:
                yield stream
            if process.wait():
                raise CheckError(f"could not read tagged file: {path!r}")


@contextmanager
def output_file(root_fd, path):
    directory_fd = os.dup(root_fd)
    directory_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    try:
        parts = path.split("/")
        for part in parts[:-1]:
            next_fd = os.open(part, directory_flags, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(
            parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd
        )
        try:
            if not stat.S_ISREG(os.fstat(file_fd).st_mode):
                raise CheckError(f"output is not a regular file: {path!r}")
            with os.fdopen(file_fd, "rb", closefd=False) as stream:
                yield stream
        finally:
            os.close(file_fd)
    except OSError as error:
        raise CheckError(f"cannot read output {path!r}: {error.strerror}") from error
    finally:
        os.close(directory_fd)


def check_hash(stream, record, source):
    actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != record.sha256:
        raise CheckError(
            f"{source} SHA-256 mismatch for {record.path!r}: "
            f"expected {record.sha256}, got {actual}"
        )


def compare_csv(reference, candidate, record):
    tagged = csv.reader(io.TextIOWrapper(reference, encoding="utf-8", newline=""), strict=True)
    output = csv.reader(io.TextIOWrapper(candidate, encoding="utf-8", newline=""), strict=True)
    try:
        header = next(tagged, [])
        if not header or any(not name for name in header) or len(set(header)) != len(header):
            raise CheckError("reference CSV needs unique nonempty column names")
        if header != next(output, []):
            raise CheckError("column headers differ")
        tolerances = {name: (atol, rtol) for name, atol, rtol in record.columns}
        if tolerances.keys() - set(header):
            raise CheckError("declared numeric column missing from header")
        for index, (expected, actual) in enumerate(zip_longest(tagged, output), start=2):
            if expected is None or actual is None:
                raise CheckError(f"row count differs at row {index}")
            if len(expected) != len(header) or len(actual) != len(header):
                raise CheckError(f"column count differs from the header at row {index}")
            for name, left, right in zip(header, expected, actual):
                if name in tolerances:
                    atol, rtol = tolerances[name]
                    first, second = float(left), float(right)
                    matches = (
                        math.isfinite(first) and math.isfinite(second)
                        and math.isclose(first, second, abs_tol=atol, rel_tol=rtol)
                    )
                else:
                    matches = left == right
                if not matches:
                    raise CheckError(f"row {index}, column {name!r} differs")
    except (CheckError, csv.Error, ValueError) as error:
        raise CheckError(f"output CSV comparison failed for {record.path!r}: {error}") from error


def compare_output(snapshot, candidate, record):
    if record.comparison == "sha256":
        check_hash(candidate, record, "output")
        return
    with snapshot.file(record.path) as reference:
        if record.comparison == "csv":
            compare_csv(reference, candidate, record)
            return
        while True:
            expected = reference.read(65536)
            if candidate.read(65536) != expected:
                raise CheckError(f"output byte mismatch for {record.path!r}")
            if not expected:
                return


def verify_outputs(snapshot, output_dir, fixtures):
    root_fd = os.open(output_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for record in fixtures:
            with output_file(root_fd, record.path) as stream:
                compare_output(snapshot, stream, record)
    finally:
        os.close(root_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."), help="local Git repository")
    parser.add_argument("--tag", required=True, help="exact local Git tag name")
    parser.add_argument("--manifest", default=MANIFEST_NAME, help="path in the tagged tree")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--output-dir", type=Path, help="candidate output directory to compare")
    modes.add_argument("--offline", action="store_true", help="run the trusted snapshot in Docker")
    parser.add_argument("--trust-commit", help="full Git commit ID explicitly approved for execution")
    parser.add_argument("--image", help="trusted, preinstalled Docker image ID (sha256:...)")
    parser.add_argument("--docker-context", default="default", help="local Docker Unix-socket context")
    args = parser.parse_args()
    if args.offline and (not args.trust_commit or not args.image):
        parser.error("--offline requires --trust-commit and --image")
    if not args.offline and (args.trust_commit or args.image or args.docker_context != "default"):
        parser.error("Docker and trust options require --offline")

    try:
        manifest_path = public_path(args.manifest)
        snapshot = TagSnapshot(args.repo, args.tag)
        with snapshot.file(manifest_path) as stream:
            manifest = parse_manifest(stream.read(), manifest_path)
        for record in (*manifest.inputs, *manifest.fixtures):
            with snapshot.file(record.path) as stream:
                check_hash(stream, record, "tagged")
        if args.offline:
            if args.trust_commit != snapshot.commit:
                raise RunnerError("tag does not resolve to the explicitly trusted commit")
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", manifest.command[0]):
                raise CheckError("offline command executable must be a name on the container PATH")
            sources = (manifest_path, *(record.path for record in manifest.inputs))
            outputs = tuple(record.path for record in manifest.fixtures)
            command = tuple("/output/work" if arg == OUTPUT_TOKEN else arg for arg in manifest.command)
            with offline_outputs(args.docker_context, args.image, snapshot.file, sources,
                                 command, outputs) as open_output:
                for record in manifest.fixtures:
                    with open_output(record.path) as stream:
                        compare_output(snapshot, stream, record)
        elif args.output_dir is not None:
            verify_outputs(snapshot, args.output_dir, manifest.fixtures)
    except RunnerError as error:
        print(f"INDETERMINATE: {error}", file=sys.stderr)
        return 2
    except (CheckError, OSError, OutputError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1

    print(
        f"PASS: {args.tag} ({snapshot.commit}) verified "
        f"{len(manifest.inputs)} input(s) and {len(manifest.fixtures)} tagged fixture(s)."
    )
    if args.offline or args.output_dir is not None:
        methods = ", ".join(sorted({
            {"bytes": "bytes", "sha256": "SHA-256", "csv": "CSV tolerances"}[record.comparison]
            for record in manifest.fixtures
        }))
        kind = "isolated" if args.offline else "candidate"
        print(f"PASS: {len(manifest.fixtures)} {kind} output(s) matched by {methods}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
