#!/usr/bin/env python3
"""Verify the public inputs and fixtures declared in a local Git tag."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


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
            if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
                raise CheckError(f"each {key} entry requires path and sha256")
            path = public_path(entry["path"])
            digest = entry["sha256"]
            if not isinstance(digest, str) or not SHA256.fullmatch(digest):
                raise CheckError(f"invalid SHA-256 for {path!r}")
            if path.lower() in seen:
                raise CheckError(f"duplicate manifest path: {path!r}")
            seen.add(path.lower())
            result.append(FileRecord(path, digest))
        return tuple(result)

    return Manifest(tuple(command), records("inputs"), records("fixtures"))


class TagSnapshot:
    def __init__(self, repo, tag):
        self.repo = repo
        ref = f"refs/tags/{tag}"
        self.git("check-ref-format", ref)
        self.commit = self.git(
            "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"
        ).decode("ascii").strip()

    def argv(self, *args):
        return ("git", "--no-replace-objects", "--literal-pathspecs", *args)

    def git(self, *args):
        result = subprocess.run(self.argv(*args), cwd=self.repo, capture_output=True)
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
            self.argv("cat-file", "blob", oid), cwd=self.repo, stdout=subprocess.PIPE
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


def verify_outputs(output_dir, fixtures):
    root_fd = os.open(output_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for record in fixtures:
            with output_file(root_fd, record.path) as stream:
                check_hash(stream, record, "output")
    finally:
        os.close(root_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."), help="local Git repository")
    parser.add_argument("--tag", required=True, help="exact local Git tag name")
    parser.add_argument("--manifest", default=MANIFEST_NAME, help="path in the tagged tree")
    parser.add_argument("--output-dir", type=Path, help="candidate output directory to compare")
    args = parser.parse_args()

    try:
        manifest_path = public_path(args.manifest)
        snapshot = TagSnapshot(args.repo, args.tag)
        with snapshot.file(manifest_path) as stream:
            manifest = parse_manifest(stream.read(), manifest_path)
        for record in (*manifest.inputs, *manifest.fixtures):
            with snapshot.file(record.path) as stream:
                check_hash(stream, record, "tagged")
        if args.output_dir is not None:
            verify_outputs(args.output_dir, manifest.fixtures)
    except (CheckError, OSError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1

    print(
        f"PASS: {args.tag} ({snapshot.commit}) verified "
        f"{len(manifest.inputs)} input(s) and {len(manifest.fixtures)} tagged fixture(s)."
    )
    if args.output_dir is not None:
        print(f"PASS: {len(manifest.fixtures)} candidate output(s) matched by SHA-256.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
