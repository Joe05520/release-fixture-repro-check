"""Run explicitly trusted fixture generators using an offline Docker container."""

from contextlib import contextmanager
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import uuid


class RunnerError(Exception):
    """The offline runner could not establish a reproduction result."""


class OutputError(Exception):
    """The offline command or its output failed verification."""


IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
SANDBOX_USER = 65534
TIMEOUT = 60


class Docker:
    def __init__(self, context, config):
        executable = shutil.which("docker")
        if executable is None:
            raise RunnerError("Docker CLI is unavailable")
        if not context or context.startswith("-"):
            raise RunnerError("invalid Docker context name")
        self.argv = [executable]
        endpoint = self.call(
            "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", context,
            use_host_env=True,
        ).stdout.decode().strip()
        if not endpoint.startswith("unix:///") or not os.path.isabs(endpoint[7:]):
            raise RunnerError("the Docker context must use a local Unix socket")
        self.argv += ["--config", config, "--host", endpoint]

    def call(self, *args, use_host_env=False, check=True, **kwargs):
        if "stdout" not in kwargs:
            kwargs["stdout"] = subprocess.PIPE
        try:
            result = subprocess.run(
                [*self.argv, *args], stderr=subprocess.PIPE, timeout=TIMEOUT,
                env=None if use_host_env else {"PATH": os.defpath},
                **kwargs,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RunnerError(f"Docker {args[0]} unavailable or timed out: {error}") from error
        if check and result.returncode:
            raise RunnerError(f"Docker {args[0]} failed: {self.detail(result)}")
        return result

    @staticmethod
    def detail(result):
        return result.stderr[-4000:].decode(errors="replace").strip() or f"exit {result.returncode}"

    def inspect(self, kind, identifier):
        try:
            return json.loads(self.call(kind, "inspect", identifier).stdout)[0]
        except (ValueError, IndexError, TypeError) as error:
            raise RunnerError(f"could not inspect Docker {kind}") from error

    @contextmanager
    def container(self, options, image, command):
        name = f"fixture-repro-{uuid.uuid4().hex}"
        try:
            self.call("create", "--pull=never", "--name", name, "--no-healthcheck",
                      *options, image, *command)
            yield name
        finally:
            removed = self.call("container", "rm", "--force", "--volumes", name, check=False)
            if removed.returncode and b"No such container" not in removed.stderr:
                raise RunnerError(f"Docker container cleanup failed: {self.detail(removed)}")


def copy_inputs(docker, staging, open_source, sources):
    with tempfile.TemporaryFile() as payload:
        with tarfile.open(fileobj=payload, mode="w") as archive:
            for path in sources:
                with open_source(path) as stream:
                    # Git blob streams are not seekable. Spool one source to learn
                    # its size before generating the tar header.
                    with tempfile.TemporaryFile() as blob:
                        shutil.copyfileobj(stream, blob)
                        member = tarfile.TarInfo(path)
                        member.size = blob.tell()
                        blob.seek(0)
                        archive.addfile(member, blob)
        payload.seek(0)
        docker.call("cp", "-", f"{staging}:/snapshot", stdin=payload)

    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as archive:
        work = tarfile.TarInfo("work")
        work.type = tarfile.DIRTYPE
        work.mode = 0o700
        work.uid = work.gid = SANDBOX_USER
        archive.addfile(work)
    docker.call("cp", "-a", "-", f"{staging}:/output", input=payload.getvalue())


def get_volumes(mounts):
    volumes = {
        mount["Destination"]: mount["Name"]
        for mount in mounts
        if mount.get("Type") == "volume" and mount.get("Driver") == "local"
        and re.fullmatch(r"[0-9a-f]{64}", mount.get("Name", ""))
    }
    if len(mounts) != 2 or set(volumes) != {"/snapshot", "/output"}:
        raise RunnerError("could not verify the two temporary Docker volumes")
    return volumes


def verify_isolation(docker, name, image, volumes):
    container = docker.inspect("container", name)
    host = container["HostConfig"]
    mounts = {
        mount["Destination"]: (mount.get("Name"), mount.get("RW"))
        for mount in container["Mounts"]
    }
    if (
        get_volumes(container["Mounts"]) != volumes
        or mounts != {"/snapshot": (volumes["/snapshot"], False),
                      "/output": (volumes["/output"], True)}
        or host["NetworkMode"] != "none"
        or host["IpcMode"] != "none"
        or not host["ReadonlyRootfs"]
        or host["Privileged"]
        or "ALL" not in (host["CapDrop"] or [])
        or "no-new-privileges" not in (host["SecurityOpt"] or [])
        or container["Config"]["User"] != f"{SANDBOX_USER}:{SANDBOX_USER}"
        or container["Image"] != image
    ):
        raise RunnerError("Docker did not apply the required isolation settings")


def run_generator(docker, image, volumes, command):
    options = [
        "--network=none", "--ipc=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--user", f"{SANDBOX_USER}:{SANDBOX_USER}",
        "--pids-limit=64", "--memory=256m", "--ulimit", "fsize=16777216:16777216",
        "--log-driver=none", "--workdir", "/snapshot", "--entrypoint", "/usr/bin/env",
        "--mount", f"type=volume,src={volumes['/snapshot']},dst=/snapshot,readonly,volume-nocopy",
        "--mount", f"type=volume,src={volumes['/output']},dst=/output,volume-nocopy",
    ]
    argv = ("-i", "PATH=/usr/local/bin:/usr/bin:/bin", "HOME=/nonexistent",
            "LC_ALL=C.UTF-8", "TZ=UTC", "PYTHONDONTWRITEBYTECODE=1", *command)
    with docker.container(options, image, argv) as runner:
        verify_isolation(docker, runner, image, volumes)
        result = docker.call("start", "--attach", runner, stdout=subprocess.DEVNULL, check=False)
        state = docker.inspect("container", runner)["State"]
        if state["Status"] != "exited" or state["Error"] or state["OOMKilled"]:
            raise RunnerError(f"isolated generator did not finish: {docker.detail(result)}")
        if state["ExitCode"] in (126, 127):
            raise RunnerError(f"image could not launch the generator: {docker.detail(result)}")
        if state["ExitCode"]:
            raise OutputError(f"isolated generator failed ({state['ExitCode']}): {docker.detail(result)}")
        if result.returncode:
            raise RunnerError(f"Docker could not attach to the generator: {docker.detail(result)}")


def checked_output_members(archive, outputs):
    allowed_files = {f"work/{path}": path for path in outputs}
    allowed_dirs = {"work"}
    for path in allowed_files:
        parts = path.split("/")
        allowed_dirs.update("/".join(parts[:end]) for end in range(2, len(parts)))
    members = {}
    seen = set()
    for member in archive:
        name = member.name
        if name in seen:
            raise OutputError(f"duplicate isolated output path: {name!r}")
        seen.add(name)
        if member.isdir() and name in allowed_dirs:
            continue
        if (
            name not in allowed_files
            or member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE)
            or member.issparse()
        ):
            raise OutputError(f"unexpected or non-regular isolated output: {name!r}")
        members[allowed_files[name]] = member
    missing = set(outputs) - members.keys()
    if missing:
        raise OutputError(f"missing isolated output: {', '.join(sorted(missing))}")
    return members


@contextmanager
def offline_outputs(context, image, open_source, sources, command, outputs):
    if not IMAGE_ID.fullmatch(image):
        raise RunnerError("provide the full ID of a trusted local Docker image")
    with tempfile.TemporaryDirectory() as config, tempfile.TemporaryFile() as payload:
        docker = Docker(context, config)
        details = docker.inspect("image", image)
        if details.get("Id") != image or details.get("Os") != "linux" or details["Config"].get("Volumes"):
            raise RunnerError("the local image must match the full ID and declare no extra volumes")
        # Docker transfers only the verified archive and the result volume.
        # This staging container owns both anonymous volumes and is never started.
        staging_options = [
            "--network=none",
            "--mount", "type=volume,dst=/snapshot,volume-nocopy",
            "--mount", "type=volume,dst=/output,volume-nocopy",
            "--entrypoint", "/bin/false",
        ]
        with docker.container(staging_options, image, ()) as staging:
            volumes = get_volumes(docker.inspect("container", staging)["Mounts"])
            copy_inputs(docker, staging, open_source, sources)
            run_generator(docker, image, volumes, command)
            docker.call("cp", f"{staging}:/output/work", "-", stdout=payload)
        payload.seek(0)
        try:
            with tarfile.open(fileobj=payload, mode="r:") as archive:
                members = checked_output_members(archive, outputs)
                yield lambda path: archive.extractfile(members[path])
        except tarfile.TarError as error:
            raise RunnerError(f"could not read Docker output archive: {error}") from error
