"""What the launcher's tests share: the launcher run as a command against a
throwaway home and project, with a fake docker first on PATH that records
every call and can play a session."""

from __future__ import annotations

import atexit
import contextlib
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

import pytest

from claude_airlock import settings
from claude_airlock.launcher import Launcher
from claude_airlock.sandbox.net import networks

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "bin" / "claude-airlock"
# What claude starts with unless told otherwise: the model and the effort
# of the defaults, after the launcher's word on permissions
CHOSEN = [
    f"--model={settings.Settings().model}",
    f"--effort={settings.Settings().effort}",
]
# Where the launchers the checks start keep what Python compiles of the
# package, one place for all those of a worker: a launcher keeps it in the
# home it is given (see compile_apart of bin/claude-airlock), and every
# check has a home of its own, where all of it would be compiled again
COMPILED = tempfile.mkdtemp(prefix="claude-airlock-compiled-")
atexit.register(shutil.rmtree, COMPILED, ignore_errors=True)
# The launcher as its first line runs it, isolated, and told on the command
# line where to compile to: it reads no PYTHONPYCACHEPREFIX
LAUNCH = (sys.executable, "-I", "-X", f"pycache_prefix={COMPILED}", str(LAUNCHER))
# Where the temporary directories fold case, as on macOS, every check's
# project has files to hide in one, which refuses its launch: the launches
# go ahead there, as the user can have them (see folding.py)
FOLDS_CASE = {"CLAUDE_AIRLOCK_CASE_FOLDING": "1"} if sys.platform == "darwin" else {}
# Under make coverage, what has the Python of a launcher measure it too:
# a check gives it an environment of its own, without the variable
# coverage set for the processes it starts. Empty in any other run.
MEASURED = {
    name: os.environ[name]
    for name in ("COVERAGE_PROCESS_CONFIG", "COVERAGE_PROCESS_START")
    if name in os.environ
}
# The fake docker is then started without site, which would start
# coverage in it too: it measures none of the source, and a launch calls
# it many times, each start of coverage costing several of Python's own.
# It imports the standard library alone.
FAKE_PYTHON = f"{sys.executable} -S" if MEASURED else sys.executable

# Records its arguments (and in FAKE_GROUPS, when given, which process group
# and session each call is in), fails the "does it exist" queries so
# everything gets created (but says the containers named in FAKE_RUNNING are
# up, and has the networks of FAKE_NETWORKS, see networks_env, and gives
# every container the addresses of FAKE_IP and the id of FAKE_ID), refuses
# to make a network with what FAKE_NETWORK_REFUSED says, keeps what a build
# was given, says it is the docker of FAKE_VERSION, answers docker info with
# FAKE_INFO (fails it with FAKE_INFO_FAILS), and runs FAKE_SESSION (a shell
# snippet) in place of the container
FAKE_DOCKER = f"""#!{FAKE_PYTHON}
import fcntl, json, os, sys, time
args = sys.argv[1:]
# What a few calls alone use, and long to import: copies (cp, build) and
# a session played (run). The many other calls of a launch start sooner
# without them
if args[:1] in (["cp"], ["build"]):
    import shutil
elif args[:1] == ["run"]:
    import subprocess
# The parts of a capture that are not the main one have a file of their
# own, given by these: one not given has the header alone, as tcpdump
# writes it as it starts. The latest part is the directory of a ring of
# files, given by FAKE_CAPTURE_LATEST, its file never there as such. Those
# FAKE_CAPTURE_UNCOPIED names cannot be copied out.
OTHER_PARTS = {{
    "/dns.pcap": "FAKE_CAPTURE_DNS",
    "/direct.pcap": "FAKE_CAPTURE_DIRECT",
    "/flows.pcap": "FAKE_CAPTURE_FLOWS",
    "/uploads.pcap": "FAKE_CAPTURE_UPLOADS",
    "/elsewhere.pcap": "FAKE_CAPTURE_ELSEWHERE",
    "/answers.pcap": "FAKE_CAPTURE_ANSWERS",
    "/downloads.pcap": "FAKE_CAPTURE_DOWNLOADS",
}}
PART_FILES = {{
    "tcp": "/capture.pcap",
    "latest": "/latest/ring.pcap",
    **{{file[1:].removesuffix(".pcap"): file for file in OTHER_PARTS}},
}}
PCAP_HEADER = bytes.fromhex("d4c3b2a102000400000000000000000000000400" "14010000")
uncopied = os.environ.get("FAKE_CAPTURE_UNCOPIED", "").split()
# A tcpdump that ended, as part:status, the status "empty" for a file of
# its status with nothing in it
capture_died, _, died_status = os.environ.get("FAKE_CAPTURE_DIED", "").partition(":")
died_status = "" if died_status == "empty" else died_status
# The launcher runs several at once: a line is written and the log read
# under its lock, never half of one
with open(os.environ["FAKE_LOG"], "a") as log:
    fcntl.flock(log, fcntl.LOCK_EX)
    log.write(json.dumps(args) + "\\n")
# Given FAKE_GROUPS, a line there for each call too: its arguments, and the
# process group and the session it is in
if "FAKE_GROUPS" in os.environ:
    with open(os.environ["FAKE_GROUPS"], "a") as groups:
        fcntl.flock(groups, fcntl.LOCK_EX)
        groups.write(json.dumps([args, os.getpgrp(), os.getsid(0)]) + "\\n")
# What is run in a container is read the same as whichever user runs it
if args[:1] == ["exec"] and args[1:2] and args[1].startswith("--user="):
    del args[1]
networks = json.loads(os.environ.get("FAKE_NETWORKS", "{{}}"))
if args[:1] == ["network"] and networks:
    with open(os.environ["FAKE_LOG"]) as log:
        fcntl.flock(log, fcntl.LOCK_SH)
        before = [json.loads(line) for line in log]
    # What was done before this call, the last of its kind so far: those
    # that are there once made are, those removed are not
    before = before[: len(before) - before[::-1].index(sys.argv[1:]) - 1]
    there = {{name for name, network in networks.items() if not network["made"]}}
    for call in before:
        if call[:2] == ["network", "create"] and call[-1] in networks:
            there.add(call[-1])
        elif call[:2] == ["network", "rm"]:
            there.discard(call[-1])
    networks = {{name: networks[name] for name in networks if name in there}}
if args[:2] == ["network", "ls"]:
    for name, network in networks.items():
        print(name + "\\t" + network.get("label", ""))
    sys.exit(0)
if args[:2] == ["network", "inspect"] and args[-1] in networks:
    network = networks[args[-1]]
    print(network.get("label" if "Labels" in args[2] else "on", ""))
    sys.exit(0)
if args[:2] == ["network", "create"]:
    refused = os.environ.get("FAKE_NETWORK_REFUSED", "")
    if args[-1] in networks:
        refused = "Error response from daemon: network with name " + args[-1]
        refused += " already exists"
    if refused:
        print(refused, file=sys.stderr)
        sys.exit(1)
if args[1:2] == ["inspect"] and "IPAddress" in args[2] and "FAKE_IP" in os.environ:
    print(os.environ["FAKE_IP"])
    sys.exit(0)
# The id of a container, of every one asked about
if args[:3] == ["container", "inspect", "--format={{{{.Id}}}}"] and "FAKE_ID" in os.environ:
    print(os.environ["FAKE_ID"])
    sys.exit(0)
up = os.environ.get("FAKE_RUNNING", "").split()
if args[1:2] == ["inspect"] and "Running" in args[2]:
    if args[3].endswith(".capture") or args[3] in up:
        print("true")
        sys.exit(0)
# A container that is still there once it was removed
left = os.environ.get("FAKE_LEFT", "")
if left:
    with open(os.environ["FAKE_LOG"]) as log:
        fcntl.flock(log, fcntl.LOCK_SH)
        left = left if ["rm", "--force", left] in map(json.loads, log) else ""
if args[:2] == ["container", "inspect"] and args[2:] == [left]:
    sys.exit(0)
# How a container is: running, but for a sidecar of a kind (capture, procs)
# that FAKE_SIDECAR_ENDED says ended, as what docker says of it, or that
# docker does not answer of, null
if args[:3] == ["container", "inspect", "--format={{{{json .State}}}}"]:
    ended = json.loads(os.environ.get("FAKE_SIDECAR_ENDED", "{{}}"))
    kind = args[3].rpartition(".")[2]
    if kind in ended and ended[kind] is None:
        sys.exit(1)
    state = {{"Status": "running", "Running": True, "OOMKilled": False}}
    state.update({{"ExitCode": 0, "Error": "", "FinishedAt": "0001-01-01T00:00:00Z"}})
    state.update(ended.get(kind) or {{}})
    print(json.dumps(state))
    sys.exit(0)
if args[1:2] == ["inspect"]:
    sys.exit(1)
if args[:2] == ["ps", "--all"] and args[2].startswith("--filter=name="):
    # Whether a container is still there, FAKE_DOWN is a daemon that
    # does not say
    if "FAKE_DOWN" in os.environ:
        sys.exit(1)
    print(left)
    sys.exit(0)
if args[:3] == ["ps", "--all", "--quiet"] and args[3].startswith("--filter=label="):
    # The containers of a label: those run with it, by their names
    wanted = "--label=" + args[3].removeprefix("--filter=label=")
    with open(os.environ["FAKE_LOG"]) as log:
        fcntl.flock(log, fcntl.LOCK_SH)
        runs = [call for call in map(json.loads, log) if call[0] == "run"]
    for call in runs:
        if wanted in call:
            print(next(arg[7:] for arg in call if arg.startswith("--name=")))
    sys.exit(0)
if args[0] == "ps":
    print(os.environ.get("FAKE_PS", ""))
def removing(images, reference):
    # What an rmi of a tag or an id does to the images, never by force,
    # and what docker says when it refuses, empty when it does not. An
    # image FAKE_RUNNING_IMAGES names by its id or a tag is one a container
    # uses: it keeps its last tag, and is not removed
    used = set(os.environ.get("FAKE_RUNNING_IMAGES", "").split())
    image = next(
        (each for each in images if reference in (each["id"], *each["tags"])), None
    )
    if image is None:
        return "Error response from daemon: No such image: " + reference
    if reference in image["tags"] and len(image["tags"]) > 1:
        image["tags"].remove(reference)
        return ""
    if len(image["tags"]) > 1:
        return (
            "Error response from daemon: conflict: unable to delete "
            + image["id"][7:19] + " (must be forced) - image is referenced in"
            + " multiple repositories"
        )
    if used & {{image["id"], *image["tags"]}}:
        return (
            "Error response from daemon: conflict: unable to remove repository"
            + " reference " + reference + " (must force) - container"
            + " 0123456789ab is using its referenced image " + image["id"][7:19]
        )
    images.remove(image)
    return ""
# The images: those of FAKE_IMAGES (a JSON list of each one's id, tags and
# labels) as the builds and the rmi calls before this one left them, under
# the FAKE_RUNNING_IMAGES of this one. A build gives its tag to a new
# image, with the labels it was given, and takes the tag off any other
if args[0] in ("images", "rmi"):
    with open(os.environ["FAKE_LOG"]) as log:
        fcntl.flock(log, fcntl.LOCK_SH)
        before = [json.loads(line) for line in log]
    before = before[: len(before) - before[::-1].index(args) - 1]
    images = json.loads(os.environ.get("FAKE_IMAGES", "[]"))
    for number, call in enumerate(before, 1):
        if call[0] == "rmi":
            removing(images, call[1])
        elif call[0] == "build":
            tag = next(arg[6:] for arg in call if arg.startswith("--tag="))
            for image in images:
                image["tags"] = [kept for kept in image["tags"] if kept != tag]
            # A daemon that keeps nothing of an image the tag moved off
            if "FAKE_BUILD_DROPS" in os.environ:
                images[:] = [image for image in images if image["tags"]]
            labels = [arg[8:] for arg in call if arg.startswith("--label=")]
            images.append({{
                "id": "sha256:" + ("%012x" % number) * 5 + "0000",
                "tags": [tag],
                "labels": dict(label.split("=", 1) for label in labels),
            }})
if args[0] == "images" and "FAKE_IMAGES_FAIL" in os.environ:
    sys.exit(1)
if args[0] == "images":
    # In the format asked for, one line for each tag, an image without one
    # as <none>:<none>, of the label and the repository or tag asked for.
    # One without a tag only with --all or --filter=dangling=true, as the
    # docker CLI lists them since 29, and only those with the filter
    form = "".join(arg[9:] for arg in args if arg.startswith("--format="))
    wanted = [arg[15:] for arg in args if arg.startswith("--filter=label=")]
    named = [arg for arg in args[1:] if not arg.startswith("-")]
    dangling = "--filter=dangling=true" in args
    for image in images:
        if any(label not in image["labels"] for label in wanted):
            continue
        untagged = not image["tags"]
        if dangling and not untagged:
            continue
        if untagged and not (dangling or "--all" in args):
            continue
        for reference in image["tags"] or ["<none>:<none>"]:
            repository, _, tag = reference.rpartition(":")
            if named and named[0] not in (reference, repository):
                continue
            shown = image["id"] if "--no-trunc" in args else image["id"][7:19]
            said = form.replace("{{{{.ID}}}}", shown).replace("{{{{.Tag}}}}", tag)
            print(said.replace("{{{{.Repository}}}}", repository))
if args[0] == "rmi":
    refused = removing(images, args[1])
    if refused:
        print(refused, file=sys.stderr)
        sys.exit(1)
# What is followed (docker events, docker logs --follow) and read again
# from a time, which fails with FAKE_FOLLOW_FAILS, a daemon that is gone
again = any(arg.startswith(("--since=", "--until=")) for arg in args)
if args[0] == "events" and again and "FAKE_FOLLOW_FAILS" in os.environ:
    sys.exit(1)
if args[0] == "events" and not again:
    # The events of FAKE_EVENTS, each its time, what happened and to which
    # container, as docker gives them: of the container a filter names, or
    # of one whose name starts with it (FuzzyMatch of docker's filters), of
    # the event a filter names, in the format asked for
    filters = [arg.split("=", 2)[1:] for arg in args if arg.startswith("--filter=")]
    form = "".join(arg[9:] for arg in args if arg.startswith("--format="))
    for event in os.environ.get("FAKE_EVENTS", "").splitlines():
        when, action, name = (event.split(" ", 2) + ["", ""])[:3]
        about = {{"container": name.startswith, "event": action.__eq__}}
        if not all(about[key](value) for key, value in filters):
            continue
        said = form
        for field, value in (
            ("{{{{.TimeNano}}}}", when),
            ("{{{{.Action}}}}", action),
            ("{{{{.Actor.Attributes.name}}}}", name),
        ):
            said = said.replace(field, value)
        print(said)
if args[0] == "info":
    if "FAKE_INFO_FAILS" in os.environ:
        sys.exit(1)
    print(os.environ.get("FAKE_INFO", ""))
if args[0] == "version":
    print(os.environ.get("FAKE_VERSION", ""))
if args[0] == "cp" and ".procs:" in args[1]:
    if "FAKE_PROCESSES" not in os.environ:
        sys.exit(1)
    shutil.copy(os.environ["FAKE_PROCESSES"], args[-1])
elif args[0] == "cp" and args[1].endswith(".status"):
    status_of = ":" + PART_FILES.get(capture_died, "-") + ".status"
    if not args[1].endswith(status_of):
        sys.exit(1)
    open(args[-1], "w").write(died_status + "\\n" if died_status else "")
elif args[0] == "cp" and "FAKE_CAPTURE" in os.environ:
    where = [part for part, file in PART_FILES.items() if args[1].endswith(file)]
    if args[1].endswith(":/latest"):
        where = ["latest"]
    if not where or where[0] in uncopied:
        sys.exit(1)
    if where == ["latest"]:
        ring = os.environ.get("FAKE_CAPTURE_LATEST")
        if ring:
            shutil.copytree(ring, args[-1])
        else:
            os.mkdir(args[-1])
            open(os.path.join(args[-1], "ring.pcap0"), "wb").write(PCAP_HEADER)
    elif where == ["tcp"]:
        shutil.copy(os.environ["FAKE_CAPTURE"], args[-1])
    elif os.environ.get(OTHER_PARTS[PART_FILES[where[0]]]):
        shutil.copy(os.environ[OTHER_PARTS[PART_FILES[where[0]]]], args[-1])
    else:
        open(args[-1], "wb").write(PCAP_HEADER)
if args[0] == "logs" and "FAKE_PROXY_LOG" in os.environ:
    # The proxy's log: FAKE_PROXY_LOG, then FAKE_PROXY_LOG_AGAIN, logged
    # once the first follow of it ended. Each line has docker's time of it,
    # a second after the one before, and is given from --since on
    with open(os.environ["FAKE_LOG"]) as log:
        fcntl.flock(log, fcntl.LOCK_SH)
        calls = [json.loads(line) for line in log]
    follows = [c for c in calls if c[:2] == ["logs", "--follow"] and c[-1] == args[-1]]
    again = "--until" in " ".join(args) or len(follows) > 1
    if again and "FAKE_FOLLOW_FAILS" in os.environ:
        sys.exit(1)
    logged = [(0, os.environ["FAKE_PROXY_LOG"])]
    if again and "FAKE_PROXY_LOG_AGAIN" in os.environ:
        logged.append((100, os.environ["FAKE_PROXY_LOG_AGAIN"]))
    since = [arg[8:].partition(".") for arg in args if arg.startswith("--since=")]
    since = [int(whole) * 10**9 + int(part or 0) for whole, _, part in since]
    for first, source in logged:
        for at, line in enumerate(open(source).read().splitlines(True), first):
            if since and (1_800_000_000 + at) * 10**9 + 1 < since[0]:
                continue
            if "--timestamps" in args:
                stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(1.8e9 + at))
                line = stamp + ".000000001Z " + line
            sys.stdout.write(line)
if args[0] == "exec" and "cat " in args[-1] and "FAKE_ACCESS_LOG" in os.environ:
    with open(os.environ["FAKE_ACCESS_LOG"]) as access_log:
        sys.stdout.write(access_log.read())
reading = args[0] == "exec" and args[2:4] == ["sh", "-c"] and "for wanted" in args[4]
if reading and "FAKE_CAPTURE" not in os.environ:
    sys.exit(1)
if reading:
    # Each part from where it was read to, as the sidecar's script gives
    # them: how many bytes, then those bytes. After the most it is to
    # give in all, which no check comes near
    for wanted in args[7:]:
        file, _, start = wanted.rpartition(":")
        source = os.environ.get(OTHER_PARTS.get(file, "FAKE_CAPTURE"))
        # The ring of the latest part has no file of that name
        source = None if file == PART_FILES["latest"] else source
        held = b""
        if source is not None:
            with open(source, "rb") as captured:
                held = captured.read()[int(start) :]
        sys.stdout.buffer.write(str(len(held)).encode() + b"\\n" + held)
        sys.stdout.buffer.flush()
if args[0] == "exec" and "head -c 16" in " ".join(args[2:5]) and capture_died:
    print(PART_FILES[capture_died] + ".status:" + died_status)
if args[0] == "exec" and "wc -c" in args[4] and "FAKE_ACCESS_LOG" in os.environ:
    with open(os.environ["FAKE_ACCESS_LOG"], "rb") as access_log:
        logged = access_log.read()
    start = int(args[7]) if len(args) > 7 else len(logged)
    start = 0 if len(logged) < start else start
    sys.stdout.buffer.write(str(start).encode() + b"\\n" + logged[start:])
if args[0] == "build":
    shutil.copytree(args[-1], os.environ["FAKE_OUT"], dirs_exist_ok=True)
if args[0] == "run" and "--detach" not in args and "FAKE_SESSION" in os.environ:
    sys.exit(subprocess.run(os.environ["FAKE_SESSION"], shell=True).returncode)
"""


def group_telling(told: Path, followed: str, answer: str = "") -> str:
    """A docker that writes down in told the process group and the session
    it is in when it follows something (its command, as "logs"), then
    waits to be ended. Asked anything else, it prints answer. Written
    aside, then moved in place: in_a_session_of_its_own reads it as soon
    as it is there."""
    return f"""#!{sys.executable}
import os, sys, time
told = {str(told)!r}
if sys.argv[1] == {followed!r}:
    aside = f"{{told}}.{{os.getpid()}}"
    with open(aside, "w") as written:
        written.write(f"{{os.getpgrp()}} {{os.getsid(0)}}\\n")
    os.replace(aside, told)
    time.sleep(30)
sys.stdout.write({answer!r})
"""


def in_a_session_of_its_own(told: Path) -> bool:
    """Whether what group_telling wrote down in told is a session and a
    process group other than this one's, once it has."""
    deadline = time.monotonic() + 10
    while not told.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    group, session = map(int, told.read_text().split())
    return group != os.getpgrp() and session != os.getsid(0)


def prompts_at(*times: float) -> list[dict]:
    """Transcript entries for a prompt at each of the given times, enough
    for a transcript to span them."""
    return [
        {
            "type": "user",
            "timestamp": datetime.fromtimestamp(when, UTC).isoformat(),
            "message": {"content": "hello"},
        }
        for when in times
    ]


class Result:
    def __init__(self, process: subprocess.CompletedProcess, calls: list[list[str]]):
        self.status = process.returncode
        self.stdout = process.stdout
        self.stderr = process.stderr
        self.calls = calls

    def _session(self) -> list[str]:
        sessions = [c for c in self.calls if c[0] == "run" and "--detach" not in c]
        assert len(sessions) == 1, f"expected one session, got {self.calls}"
        return sessions[0][1:]

    @property
    def flags(self) -> list[str]:
        """The docker run options of the session, up to the image."""
        session = self._session()
        return session[: self._image_index(session)]

    @property
    def image(self) -> str:
        session = self._session()
        return session[self._image_index(session)]

    @property
    def command(self) -> list[str]:
        """What follows the image: the arguments for claude."""
        session = self._session()
        return session[self._image_index(session) + 1 :]

    @staticmethod
    def _image_index(session: list[str]) -> int:
        return next(i for i, arg in enumerate(session) if not arg.startswith("-"))

    def sidecar(self, name: str) -> list[str] | None:
        """The docker run call that started a sidecar, if any."""
        for call in self.calls:
            if call[0] == "run" and f"--name={name}" in call:
                return call
        return None


def mounted_copy(sidecar: list[str], target: str) -> Path:
    """The file of the host a proxy was given to read at target: a copy
    kept with the launcher's records, see shared_proxy.py."""
    suffix = f":{target}:ro,z"
    [mount] = [arg for arg in sidecar if arg.endswith(suffix)]
    return Path(mount.removeprefix("--volume=").removesuffix(suffix))


# A launcher that is gone, by a process id past those the system gives
GONE = Launcher(2**22 + 1, "1")


def made_for(
    session: str,
    filtered: bool = False,
    socket: settings.SocketAccess = settings.SocketAccess.OFF,
    launcher: Launcher = GONE,
) -> tuple[str, str]:
    """The name and the label of the network a launcher made for a
    session, one that is gone unless told."""
    made = networks.SessionNetwork(session, filtered, socket, launcher)
    return made.name, made.label


def networks_env(
    *listed: tuple[str, str, str], made: Sequence[str] = ()
) -> dict[str, str]:
    """What has the fake docker list networks, each by its name, its label
    (empty for none) and the containers on it, until it is removed. Those
    made are there once the launcher has made them, the others from the
    start: docker refuses to make one of those again."""
    fake = {
        name: {"label": label, "on": on, "made": name in made}
        for name, label, on in listed
    }
    return {"FAKE_NETWORKS": json.dumps(fake)}


# What only Linux has, and what Docker Desktop on macOS does not do
reads_proc = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
mounts_host_sockets = pytest.mark.skipif(
    sys.platform == "darwin", reason="no socket of the host mounts there"
)
# gVisor runs on Linux only, and its sink connects to a Unix socket of
# SOCK_SEQPACKET, which macOS does not have
gvisor_socket = pytest.mark.skipif(
    sys.platform != "linux", reason="no SOCK_SEQPACKET Unix socket"
)


def _run_in_place(
    command: list[str], environment: dict[str, str], cwd: Path | None
) -> NoReturn:
    """Become the command, in the child of a fork. What fails is said and
    the child ends: it is a copy of the worker that forked it, which would
    otherwise go on running the checks there, at the terminal of one."""
    try:
        if cwd:
            os.chdir(cwd)
        os.execve(command[0], command, environment)
    except OSError as problem:
        with contextlib.suppress(OSError):
            os.write(2, f"cannot run {command[0]}: {problem}\n".encode())
    finally:
        os._exit(127)


class Terminal:
    """A command run at a terminal of its own, typed to and read from
    until it is closed, as contextlib.closing does. All it reads has to
    come within the patience."""

    def __init__(
        self,
        command: list[str],
        environment: dict[str, str],
        patience: float,
        cwd: Path | None = None,
    ):
        self.seen = b""
        self._deadline = time.monotonic() + patience
        self._child, self._terminal = pty.fork()
        if self._child == 0:
            _run_in_place(command, environment, cwd)

    def close(self) -> None:
        """End the command and give up its terminal."""
        with contextlib.suppress(OSError):
            os.kill(self._child, signal.SIGKILL)
        # Closed before the wait: on macOS a process does not end while
        # what it wrote to its terminal is yet to be read
        os.close(self._terminal)
        os.waitpid(self._child, 0)

    @property
    def text(self) -> str:
        """What was written in all, its line breaks as in a file."""
        return self.seen.decode(errors="replace").replace("\r\n", "\n")

    def type(self, text: str) -> None:
        os.write(self._terminal, text.encode())

    def read_until(self, wanted: str | tuple[str, ...], start: int = 0) -> int:
        """Read until something is written after a place, the first of
        several when it can be one or the other. The place after it, or
        what AssertionError says was written instead."""
        either = (wanted,) if isinstance(wanted, str) else wanted
        while True:
            found = [
                (at, at + len(one))
                for one in either
                if (at := self.seen.find(one.encode(), start)) >= 0
            ]
            if found:
                return min(found)[1]
            if not self._read():
                raise AssertionError(f"never wrote {wanted!r}: {self.seen!r}")

    def read_to_the_end(self) -> None:
        """Read until the command leaves its terminal."""
        while self._read():
            pass

    def read_for(self, seconds: float) -> None:
        """Read what comes for so long, as a terminal does while its user
        waits to type: a command that writes is never held in a write
        for want of a reader when a key comes. A terminal of Linux holds
        some 12 kB unread, and a Ctrl-C typed then has the kernel drop
        what is on its way and wake no writer, which then waits for
        good. Not past the patience, nor once the command has left."""
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > 0:
            if not self._read(left):
                return

    def _read(self, within: float = 0.2) -> bool:
        """Read what is there within a moment. Not when the command has
        left or the patience is over."""
        if time.monotonic() > self._deadline:
            return False
        if select.select([self._terminal], [], [], within)[0]:
            # A terminal its command has left fails the read on Linux
            # and reads as empty on macOS
            try:
                chunk = os.read(self._terminal, 65536)
            except OSError:
                return False
            if not chunk:
                return False
            self.seen += chunk
        return True


class LauncherTest:
    """A check that runs the launcher, in a home and a project of its own."""

    @pytest.fixture(autouse=True)
    def sandbox(
        self, monkeypatch: pytest.MonkeyPatch, cleanup: contextlib.ExitStack
    ) -> None:
        # For what a check undoes when it is over, see conftest.py
        self.cleanup = cleanup
        # Not pytest's tmp_path: that is named after the check, and the
        # words of a name are found in what the launcher says of a path,
        # and it is too long for the path of a socket. In /tmp, not the
        # temporary directory of macOS, whose path is too long for one
        # too. Resolved, on macOS /tmp sits behind a symlink.
        temp = cleanup.enter_context(tempfile.TemporaryDirectory(dir="/tmp"))
        self.work = Path(temp).resolve()
        self.home = self.work / "home"
        self.project = self.home / "proj"
        # Where the launcher keeps its own records
        self.state = self.home / ".local" / "state" / "claude-airlock"
        # The same as the launcher finds it, for the checks that call the
        # package directly
        self.host = settings.Host(
            str(self.home),
            str(self.project),
            str(self.home / ".config"),
            str(self.home / ".local" / "state"),
        )
        # The ~/.claude of the sandboxed sessions
        self.base = self.state / "home"
        # Where Claude Code keeps the transcripts of the project
        name = re.sub(r"[^A-Za-z0-9]", "-", str(self.project))
        self.transcripts = self.home / ".claude" / "projects" / name
        for directory in (
            self.home / ".claude" / "hooks",
            self.home / ".claude" / "skills",
            self.home / ".claude" / "agents",
            self.project / ".git" / "hooks",
            self.home / "ref",
            self.work / "bin",
            self.work / "out",
        ):
            directory.mkdir(parents=True)
        (self.home / ".claude" / "settings.json").write_text("{}\n")
        (self.home / ".claude" / "CLAUDE.md").write_text("# Rules\n")
        (self.project / ".git" / "config").write_text("[core]\n\tbare = false\n")
        for name in (".env", ".env.example", ".netrc", "key.pem"):
            (self.project / name).touch()
        fake = self.work / "bin" / "docker"
        fake.write_text(FAKE_DOCKER)
        fake.chmod(0o755)
        # The checks that call the package directly reach the fake too, never
        # the docker of the machine the tests run on
        self._path = os.environ["PATH"]
        for name, value in self.fake_docker_env().items():
            monkeypatch.setenv(name, value)

    def fake_docker_env(self) -> dict[str, str]:
        return {
            **MEASURED,
            "PATH": f"{self.work / 'bin'}{os.pathsep}{self._path}",
            "FAKE_LOG": str(self.work / "log"),
            "FAKE_OUT": str(self.work / "out"),
        }

    def calls(self) -> list[list[str]]:
        log = self.work / "log"
        if not log.exists():
            return []
        # Under the lock the fake writes it with, see FAKE_DOCKER
        with open(log) as calls:
            fcntl.flock(calls, fcntl.LOCK_SH)
            return [json.loads(line) for line in calls.read().splitlines()]

    def launch(
        self, *args: str, cwd: str | Path | None = None, session: str = "", **env: str
    ):
        """Run the launcher. Keyword arguments are its environment. Without
        the network capture and the record of processes unless asked for,
        which are on by default and would give every session here its
        sidecars, and without line mode, which would run claude with the
        arguments of a chat in place of those it was given."""
        environment = {
            **self.fake_docker_env(),
            "HOME": str(self.home),
            "CLAUDE_AIRLOCK_NET_LOG": "0",
            "CLAUDE_AIRLOCK_PROC_LOG": "0",
            "CLAUDE_AIRLOCK_LINE_MODE": "0",
            **FOLDS_CASE,
            **env,
        }
        if session:
            environment["FAKE_SESSION"] = session
        process = subprocess.run(
            [*LAUNCH, *args],
            cwd=cwd or self.project,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        return Result(process, self.calls())

    def write_transcript(self, session: str, entries: list[dict]) -> Path:
        """Leave a transcript the way Claude Code does, a line per entry."""
        self.transcripts.mkdir(parents=True, exist_ok=True)
        file = self.transcripts / f"{session}.jsonl"
        file.write_text("\n".join(map(json.dumps, entries)) + "\n")
        return file

    def write_config(self, *lines: str) -> None:
        directory = self.home / ".config" / "claude-airlock"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "config").write_text("\n".join(lines) + "\n")

    def assert_refused(self, result: Result, message: str) -> None:
        assert result.status != 0
        assert message in result.stderr
        assert [c for c in result.calls if c[0] == "run"] == []
