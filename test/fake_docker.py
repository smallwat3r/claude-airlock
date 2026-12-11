"""A docker for the checks, put first on PATH by the harness with the
Python to run it on (see FAKE_DOCKER of harness.py). It writes down
every call in FAKE_LOG, and answers what the launcher asks as a check
sets it up to, by the FAKE_ variables of its environment, each said where
it is read. Asked what nothing sets it up for, it says nothing and does
it: a container is run, removed, stopped. But an inspect, which fails,
and so everything is made.

What it knows of the launcher is given by the harness in FAKE_KNOWN,
taken from the package: the scripts the launcher runs in its containers,
each held whole against what an exec runs, the label of each kind of
sidecar with the end of the names it gives them, and the label of a
session's container.

The standard library alone, and what a few calls use imported by those:
a launch calls it many times."""

from __future__ import annotations

import fcntl
import json
import os
import sys
from collections.abc import Callable

KNOWN = json.loads(os.environ["FAKE_KNOWN"])
# By what each does: "read" (the parts of a capture, from where each was
# read to), "status" (how its tcpdumps ended), "since" (the proxy's log
# past a place) and "end" (the end of the proxy's log)
SCRIPTS: dict[str, str] = KNOWN["scripts"]
# The label of each kind of sidecar, and the end of the names it has
SIDECARS: dict[str, str] = KNOWN["sidecars"]
# What a session's container is run with, see running_sessions
SESSION_FILTER = "--filter=label=" + KNOWN["session_label"]

# The parts of a capture that are not the main one have a file of their
# own, given by these: one not given has the header alone, as tcpdump
# writes it as it starts. The latest part is the directory of a ring of
# files, given by FAKE_CAPTURE_LATEST, its file never there as such. Those
# FAKE_CAPTURE_UNCOPIED names cannot be copied out.
OTHER_PARTS = {
    "/dns.pcap": "FAKE_CAPTURE_DNS",
    "/direct.pcap": "FAKE_CAPTURE_DIRECT",
    "/flows.pcap": "FAKE_CAPTURE_FLOWS",
    "/uploads.pcap": "FAKE_CAPTURE_UPLOADS",
    "/elsewhere.pcap": "FAKE_CAPTURE_ELSEWHERE",
    "/answers.pcap": "FAKE_CAPTURE_ANSWERS",
    "/downloads.pcap": "FAKE_CAPTURE_DOWNLOADS",
}
PART_FILES = {
    "tcp": "/capture.pcap",
    "latest": "/latest/ring.pcap",
    **{file[1:].removesuffix(".pcap"): file for file in OTHER_PARTS},
}
PCAP_HEADER = bytes.fromhex("d4c3b2a10200040000000000000000000000040014010000")


# Where the builds that failed are written down, see failed_builds
FAILED_BUILDS = os.environ["FAKE_LOG"] + ".failed"


def write_down(args: list[str]) -> None:
    """Write the call down in FAKE_LOG, and given FAKE_GROUPS there too,
    with the process group and the session it is in. The launcher runs
    several at once: a line is written and the log read under its lock,
    never half of one."""
    with open(os.environ["FAKE_LOG"], "a") as log:
        fcntl.flock(log, fcntl.LOCK_EX)
        log.write(json.dumps(args) + "\n")
    if "FAKE_GROUPS" in os.environ:
        with open(os.environ["FAKE_GROUPS"], "a") as groups:
            fcntl.flock(groups, fcntl.LOCK_EX)
            groups.write(json.dumps([args, os.getpgrp(), os.getsid(0)]) + "\n")


def calls() -> list[list[str]]:
    """The calls written down so far, this one among them."""
    with open(os.environ["FAKE_LOG"]) as log:
        fcntl.flock(log, fcntl.LOCK_SH)
        return [json.loads(line) for line in log]


def before(args: list[str]) -> list[list[str]]:
    """The calls written down before this one, the last of its kind."""
    made = calls()
    return made[: len(made) - made[::-1].index(args) - 1]


def put(said: str) -> None:
    """Print what docker says, on a line of its own."""
    sys.stdout.write(said + "\n")


# What the docker CLI (29) says of a daemon it cannot reach
UNREACHABLE = (
    "failed to connect to the docker API at unix:///var/run/docker.sock; check"
    " if the path is correct and if the daemon is running: dial unix"
    " /var/run/docker.sock: connect: no such file or directory"
)


def refuse(said: str) -> int:
    """Say what docker says when it refuses: the status it ends with."""
    sys.stderr.write(said + "\n")
    return 1


def network(args: list[str]) -> int | None:
    """The networks of FAKE_NETWORKS (see networks_env of harness.py) as
    the calls before this one left them: those not yet made are there
    once made, those removed are not. Listed, a label or what is on one
    given, and none made of a name that is there, nor any when
    FAKE_NETWORK_REFUSED says why. None for what is asked of no network
    there, an inspect of one that is not."""
    networks = json.loads(os.environ.get("FAKE_NETWORKS", "{}"))
    if networks:
        there = {name for name, each in networks.items() if not each["made"]}
        for call in before(args):
            if call[:2] == ["network", "create"] and call[-1] in networks:
                there.add(call[-1])
            elif call[:2] == ["network", "rm"]:
                there.discard(call[-1])
        networks = {name: networks[name] for name in networks if name in there}
    if args[1] == "ls":
        for name, each in networks.items():
            put(name + "\t" + each.get("label", ""))
        return 0
    if args[1] == "inspect" and args[-1] in networks:
        put(networks[args[-1]].get("label" if "Labels" in args[2] else "on", ""))
        return 0
    if args[1] == "create":
        refused = os.environ.get("FAKE_NETWORK_REFUSED", "")
        if args[-1] in networks:
            refused = f"Error response from daemon: network with name {args[-1]}"
            refused += " already exists"
        return refuse(refused) if refused else 0
    return None if args[1] == "inspect" else 0


def left_container() -> str:
    """FAKE_LEFT, a container that is still there once it was removed,
    empty before that."""
    left = os.environ.get("FAKE_LEFT", "")
    return left if left and ["rm", "--force", left] in calls() else ""


def inspect(args: list[str]) -> int:
    """What docker says of a container: the addresses of FAKE_IP, the id
    of FAKE_ID, running for a capture sidecar and the names in
    FAKE_RUNNING, there for FAKE_LEFT once removed, and how it is, see
    container_state. The volumes FAKE_VOLUMES names are there. Anything
    else is not there."""
    asked = args[2] if len(args) > 2 else ""
    if args[0] == "volume":
        return 0 if asked in os.environ.get("FAKE_VOLUMES", "").split() else 1
    if "IPAddress" in asked and "FAKE_IP" in os.environ:
        put(os.environ["FAKE_IP"])
        return 0
    container = args[:2] == ["container", "inspect"]
    if container and asked == "--format={{.Id}}" and "FAKE_ID" in os.environ:
        put(os.environ["FAKE_ID"])
        return 0
    if container and "Config.Labels" in asked:
        return label_of(args[3], asked.split('"')[1])
    if "Running" in asked:
        running = os.environ.get("FAKE_RUNNING", "").split()
        if args[3].endswith(".capture") or args[3] in running:
            put("true")
            return 0
    if container and args[2:] == [left_container()]:
        return 0
    if container and asked == "--format={{json .State}}":
        return container_state(args[3])
    return 1


def label_of(name: str, label: str) -> int:
    """A label of a container as FAKE_LABELS has it (a JSON object of
    each container's labels by its name), empty for none it has, and
    none of a container it does not name: that is not there."""
    labels = json.loads(os.environ.get("FAKE_LABELS", "{}"))
    if name not in labels:
        return 1
    put(labels[name].get(label, ""))
    return 0


def container_state(name: str) -> int:
    """How a container is: running, but for a sidecar of a kind (capture,
    procs) that FAKE_SIDECAR_ENDED says ended, as what docker says of it,
    or that docker does not answer of, null."""
    ended = json.loads(os.environ.get("FAKE_SIDECAR_ENDED", "{}"))
    kind = name.rpartition(".")[2]
    if kind in ended and ended[kind] is None:
        return 1
    state = {"Status": "running", "Running": True, "OOMKilled": False}
    state.update({"ExitCode": 0, "Error": "", "FinishedAt": "0001-01-01T00:00:00Z"})
    state.update(ended.get(kind) or {})
    put(json.dumps(state))
    return 0


def listed(variable: str) -> list[tuple[str, str]]:
    """The containers a variable lists, a line each: its name, and for a
    sidecar the value of its label after a tab."""
    lines = os.environ.get(variable, "").splitlines()
    return [
        (name, label) for name, _, label in (line.partition("\t") for line in lines)
    ]


def shown(form: str, name: str, label: str, value: str) -> str:
    """A line of a listing in the format asked for, of a container by its
    name, and its label and the value of that, if any."""
    head, found, rest = form.partition('{{.Label "')
    if found:
        asked, _, rest = rest.partition('"}}')
        form = head + (value if asked == label else "") + rest
    return form.replace("{{.Names}}", name)


def ps(args: list[str]) -> int:
    """The containers: of a name, FAKE_LEFT once removed, and FAKE_DOWN a
    daemon that does not say. Of the label of a session, those run with
    it. Else those of FAKE_PS, that are running, and with --all those of
    FAKE_PS_STOPPED too. Of the label of a kind of sidecar alone those of
    that kind, in the format asked for. The sessions that run, see
    running_sessions."""
    if SESSION_FILTER in args and "--filter=status=running" in args:
        return running_sessions()
    if args[:2] == ["ps", "--all"] and args[2].startswith("--filter=name="):
        if "FAKE_DOWN" in os.environ:
            return 1
        put(left_container())
        return 0
    if args[:3] == ["ps", "--all", "--quiet"] and args[3].startswith("--filter=label="):
        wanted = "--label=" + args[3].removeprefix("--filter=label=")
        for call in calls():
            if call[0] == "run" and wanted in call:
                put(next(arg[7:] for arg in call if arg.startswith("--name=")))
        return 0
    containers = listed("FAKE_PS")
    if "--all" in args:
        containers += listed("FAKE_PS_STOPPED")
    labels = [arg[15:] for arg in args if arg.startswith("--filter=label=")]
    form = next((arg[9:] for arg in args if arg.startswith("--format=")), "{{.Names}}")
    for name, value in containers:
        label = sidecar_label(name) if value else ""
        if all(each == label for each in labels):
            put(shown(form, name, label, value))
    return 0


def running_sessions() -> int:
    """The names of the sessions' containers that run, FAKE_SESSIONS, or
    a daemon that does not say with FAKE_SESSIONS_FAIL."""
    if "FAKE_SESSIONS_FAIL" in os.environ:
        return refuse(UNREACHABLE)
    for name in os.environ.get("FAKE_SESSIONS", "").split():
        put(name)
    return 0


def sidecar_label(name: str) -> str:
    """The label of the kind of sidecar a container's name says it is,
    empty for none."""
    return next((label for label, end in SIDECARS.items() if name.endswith(end)), "")


def removing(images: list[dict], reference: str) -> str:
    """What an rmi of a tag or an id does to the images, never by force,
    and what docker says when it refuses, empty when it does not. An
    image FAKE_RUNNING_IMAGES names by its id or a tag is one a container
    uses: it keeps its last tag, and is not removed."""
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
            + image["id"][7:19]
            + " (must be forced) - image is referenced in multiple repositories"
        )
    if used & {image["id"], *image["tags"]}:
        return (
            "Error response from daemon: conflict: unable to remove repository"
            f" reference {reference} (must force) - container 0123456789ab is using"
            f" its referenced image {image['id'][7:19]}"
        )
    images.remove(image)
    return ""


def built(images: list[dict], number: int, call: list[str]) -> None:
    """What a build gives the images: its tag to a new one, with the
    labels it was given, taken off any other. A daemon that keeps nothing
    of an image the tag moved off with FAKE_BUILD_DROPS."""
    tag = next(arg[6:] for arg in call if arg.startswith("--tag="))
    for image in images:
        image["tags"] = [kept for kept in image["tags"] if kept != tag]
    if "FAKE_BUILD_DROPS" in os.environ:
        images[:] = [image for image in images if image["tags"]]
    labels = [arg[8:] for arg in call if arg.startswith("--label=")]
    images.append(
        {
            "id": "sha256:" + f"{number:012x}" * 5 + "0000",
            "tags": [tag],
            "labels": dict(label.split("=", 1) for label in labels),
        }
    )


def images_now(args: list[str]) -> list[dict]:
    """The images: those of FAKE_IMAGES (a JSON list of each one's id,
    tags and labels) as the builds and the rmi calls before this one left
    them, under the FAKE_RUNNING_IMAGES of this one."""
    images = json.loads(os.environ.get("FAKE_IMAGES", "[]"))
    failed = failed_builds()
    for number, call in enumerate(before(args), 1):
        if call[0] == "rmi":
            removing(images, call[1])
        elif call[0] == "build" and number not in failed:
            built(images, number, call)
    return images


def failed_builds() -> set[int]:
    """Where the builds that failed are among the calls, from one."""
    try:
        with open(FAILED_BUILDS) as failed:
            return {int(line) for line in failed}
    except FileNotFoundError:
        return set()


def image_list(args: list[str]) -> int:
    """The images in the format asked for, one line for each tag, an
    image without one as <none>:<none>, of the label and the repository or
    tag asked for. One without a tag only with --all or
    --filter=dangling=true, as the docker CLI lists them since 29, and
    only those with the filter. When each was made as its "created" says,
    in the way docker writes it, else by its place among them: one built
    later was made later. A daemon that fails it with FAKE_IMAGES_FAIL."""
    if "FAKE_IMAGES_FAIL" in os.environ:
        return refuse(UNREACHABLE)
    images = images_now(args)
    form = "".join(arg[9:] for arg in args if arg.startswith("--format="))
    wanted = [arg[15:] for arg in args if arg.startswith("--filter=label=")]
    named = [arg for arg in args[1:] if not arg.startswith("-")]
    dangling = "--filter=dangling=true" in args
    for place, image in enumerate(images):
        untagged = not image["tags"]
        created = image.get("created") or f"2026-01-01 00:00:{place:02d} +0000 UTC"
        if any(label not in image["labels"] for label in wanted):
            continue
        if dangling and not untagged:
            continue
        if untagged and not (dangling or "--all" in args):
            continue
        for reference in image["tags"] or ["<none>:<none>"]:
            repository, _, tag = reference.rpartition(":")
            if named and named[0] not in (reference, repository):
                continue
            id_shown = image["id"] if "--no-trunc" in args else image["id"][7:19]
            said = form.replace("{{.ID}}", id_shown).replace("{{.Tag}}", tag)
            said = said.replace("{{.CreatedAt}}", created)
            put(said.replace("{{.Repository}}", repository))
    return 0


def image_remove(args: list[str]) -> int:
    """An rmi, see removing."""
    refused = removing(images_now(args), args[1])
    return refuse(refused) if refused else 0


def events(args: list[str]) -> int:
    """The events of FAKE_EVENTS, a line each of its time, what happened
    and to which container, as docker gives them: of the container a
    filter names, or of one whose name starts with it (FuzzyMatch of
    docker's filters), of the event a filter names, in the format asked
    for. Read again from a time they are none, and fail with
    FAKE_FOLLOW_FAILS, a daemon that is gone."""
    if any(arg.startswith(("--since=", "--until=")) for arg in args):
        return 1 if "FAKE_FOLLOW_FAILS" in os.environ else 0
    filters = [arg.split("=", 2)[1:] for arg in args if arg.startswith("--filter=")]
    form = "".join(arg[9:] for arg in args if arg.startswith("--format="))
    for event in os.environ.get("FAKE_EVENTS", "").splitlines():
        when, action, name = (event.split(" ", 2) + ["", ""])[:3]
        about: dict[str, Callable[[str], bool]] = {
            "container": name.startswith,
            "event": action.__eq__,
        }
        if not all(about[key](value) for key, value in filters):
            continue
        said = form.replace("{{.TimeNano}}", when).replace("{{.Action}}", action)
        put(said.replace("{{.Actor.Attributes.name}}", name))
    return 0


def info(args: list[str]) -> int:
    """FAKE_INFO, or a daemon that fails it with FAKE_INFO_FAILS."""
    if "FAKE_INFO_FAILS" in os.environ:
        return refuse(UNREACHABLE)
    put(os.environ.get("FAKE_INFO", ""))
    return 0


def version(args: list[str]) -> int:
    """The docker of FAKE_VERSION."""
    put(os.environ.get("FAKE_VERSION", ""))
    return 0


def copy(args: list[str]) -> int:
    """What is copied out of a sidecar: the record of FAKE_PROCESSES, the
    status of a tcpdump that ended, as FAKE_CAPTURE_DIED says (part:status,
    the status "empty" for a file of it with nothing in it), a part of the
    capture of FAKE_CAPTURE, see capture_copy."""
    import shutil

    source, target = args[1], args[-1]
    died, _, status = os.environ.get("FAKE_CAPTURE_DIED", "").partition(":")
    if ".procs:" in source:
        if "FAKE_PROCESSES" not in os.environ:
            return 1
        shutil.copy(os.environ["FAKE_PROCESSES"], target)
        return 0
    if source.endswith(".status"):
        if not source.endswith(":" + PART_FILES.get(died, "-") + ".status"):
            return 1
        with open(target, "w") as written:
            written.write(status + "\n" if status not in ("", "empty") else "")
        return 0
    return capture_copy(source, target) if "FAKE_CAPTURE" in os.environ else 0


def capture_copy(source: str, target: str) -> int:
    """A part of the capture copied out, see OTHER_PARTS: the latest the
    ring of FAKE_CAPTURE_LATEST, or one of the header alone, and the main
    one FAKE_CAPTURE. Not one FAKE_CAPTURE_UNCOPIED names."""
    import shutil

    where = [part for part, file in PART_FILES.items() if source.endswith(file)]
    if source.endswith(":/latest"):
        where = ["latest"]
    if not where or where[0] in os.environ.get("FAKE_CAPTURE_UNCOPIED", "").split():
        return 1
    if where == ["latest"]:
        ring = os.environ.get("FAKE_CAPTURE_LATEST")
        if ring:
            shutil.copytree(ring, target)
            return 0
        os.mkdir(target)
        target = os.path.join(target, "ring.pcap0")
        given = ""
    else:
        given = (
            "FAKE_CAPTURE" if where == ["tcp"] else OTHER_PARTS[PART_FILES[where[0]]]
        )
    if os.environ.get(given):
        shutil.copy(os.environ[given], target)
    else:
        with open(target, "wb") as written:
            written.write(PCAP_HEADER)
    return 0


def logs(args: list[str]) -> int:
    """The proxy's log: FAKE_PROXY_LOG, then FAKE_PROXY_LOG_AGAIN, logged
    once the first follow of it ended. Each line has docker's time of
    it, a second after the one before, and is given from --since on.
    Read again, it fails with FAKE_FOLLOW_FAILS."""
    if "FAKE_PROXY_LOG" not in os.environ:
        return 0
    import time

    follows = [
        c for c in calls() if c[:2] == ["logs", "--follow"] and c[-1] == args[-1]
    ]
    again = "--until" in " ".join(args) or len(follows) > 1
    if again and "FAKE_FOLLOW_FAILS" in os.environ:
        return 1
    logged = [(0, os.environ["FAKE_PROXY_LOG"])]
    if again and "FAKE_PROXY_LOG_AGAIN" in os.environ:
        logged.append((100, os.environ["FAKE_PROXY_LOG_AGAIN"]))
    since = [arg[8:].partition(".") for arg in args if arg.startswith("--since=")]
    from_ns = [int(whole) * 10**9 + int(part or 0) for whole, _, part in since]
    for first, source in logged:
        with open(source) as log:
            lines = log.read().splitlines(True)
        for at, line in enumerate(lines, first):
            if from_ns and (1_800_000_000 + at) * 10**9 + 1 < from_ns[0]:
                continue
            if "--timestamps" in args:
                stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(1.8e9 + at))
                line = stamp + ".000000001Z " + line
            sys.stdout.write(line)
    return 0


def capture_read(given: list[str]) -> int:
    """Each part of the capture of FAKE_CAPTURE from where it was read to,
    as the sidecar's script gives them: how many bytes, then those bytes.
    After the most it is to give in all, which no check comes near."""
    if "FAKE_CAPTURE" not in os.environ:
        return 1
    for wanted in given[1:]:
        file, _, start = wanted.rpartition(":")
        source = os.environ.get(OTHER_PARTS.get(file, "FAKE_CAPTURE"))
        # The ring of the latest part has no file of that name
        held = b""
        if source is not None and file != PART_FILES["latest"]:
            with open(source, "rb") as captured:
                held = captured.read()[int(start) :]
        sys.stdout.buffer.write(str(len(held)).encode() + b"\n" + held)
        sys.stdout.buffer.flush()
    return 0


def capture_status(given: list[str]) -> int:
    """How the tcpdump of a part ended, as FAKE_CAPTURE_DIED says, see
    copy."""
    died, _, status = os.environ.get("FAKE_CAPTURE_DIED", "").partition(":")
    if died:
        put(PART_FILES[died] + ".status:" + ("" if status == "empty" else status))
    return 0


def log_since(given: list[str]) -> int:
    """The proxy's log of FAKE_ACCESS_LOG past the place given, as the
    script gives it: the place, on a line, then what is past it. From its
    end without one, and from its start when it is shorter than the
    place."""
    if "FAKE_ACCESS_LOG" not in os.environ:
        return 0
    with open(os.environ["FAKE_ACCESS_LOG"], "rb") as access_log:
        logged = access_log.read()
    start = int(given[1]) if len(given) > 1 else len(logged)
    start = 0 if len(logged) < start else start
    sys.stdout.buffer.write(str(start).encode() + b"\n" + logged[start:])
    return 0


def end_of_log(given: list[str]) -> int:
    """The end of the proxy's log, all of FAKE_ACCESS_LOG."""
    if "FAKE_ACCESS_LOG" in os.environ:
        with open(os.environ["FAKE_ACCESS_LOG"]) as access_log:
            sys.stdout.write(access_log.read())
    return 0


# What an exec of each of the launcher's scripts gives, by what it does,
# from what the script is given after its name
RUNS: dict[str, Callable[[list[str]], int]] = {
    "read": capture_read,
    "status": capture_status,
    "since": log_since,
    "end": end_of_log,
}


def run_in(args: list[str]) -> int:
    """What is run in a container: one of the launcher's scripts, by its
    whole text (see SCRIPTS), as RUNS has it. Anything else does nothing."""
    if args[2:4] != ["sh", "-c"] or len(args) < 5:
        return 0
    done = next((RUNS[kind] for kind, text in SCRIPTS.items() if text == args[4]), None)
    return done(args[6:]) if done else 0


def build(args: list[str]) -> int:
    """What a build was given, kept in FAKE_OUT, unless it fails with
    FAKE_BUILD_FAILS: then it built nothing, see failed_builds."""
    if "FAKE_BUILD_FAILS" in os.environ:
        with open(FAILED_BUILDS, "a") as failed:
            failed.write(f"{len(before(args)) + 1}\n")
        return refuse("failed to solve: process did not complete successfully")
    import shutil

    shutil.copytree(args[-1], os.environ["FAKE_OUT"], dirs_exist_ok=True)
    return 0


def detached(args: list[str]) -> int:
    """A container run detached does nothing, unless FAKE_DETACHED says
    otherwise of its name, in JSON: what docker writes on its error
    output as it runs it ("says", as of an image it fetches first), and
    the status it ends with ("status")."""
    names = [arg.removeprefix("--name=") for arg in args if arg.startswith("--name=")]
    told = json.loads(os.environ.get("FAKE_DETACHED", "{}"))
    of_it = told.get(names[0], {}) if names else {}
    sys.stderr.write(of_it.get("says", ""))
    return of_it.get("status", 0)


def run(args: list[str]) -> int:
    """The session: FAKE_SESSION, a shell snippet run in place of the
    container, with its status. A container run detached does nothing,
    but what detached says."""
    if "--detach" in args:
        return detached(args)
    if "FAKE_SESSION" not in os.environ:
        return 0
    import subprocess

    return subprocess.run(
        os.environ["FAKE_SESSION"], shell=True, check=False
    ).returncode


ANSWERS: dict[str, Callable[[list[str]], int]] = {
    "ps": ps,
    "images": image_list,
    "rmi": image_remove,
    "events": events,
    "info": info,
    "version": version,
    "cp": copy,
    "logs": logs,
    "exec": run_in,
    "build": build,
    "run": run,
}


def hang() -> None:
    """A call the daemon does not answer, the one FAKE_HANGS names by its
    first two words: it does not end before the launcher ends it. Not for
    ever, should nothing end it."""
    import time

    time.sleep(60)


def main(args: list[str]) -> int:
    """Write a call down, then answer it: the status to end with."""
    write_down(args)
    if " ".join(args[:2]) == os.environ.get("FAKE_HANGS"):
        hang()
    # What is run in a container is read the same as whichever user runs it
    if args[:1] == ["exec"] and args[1:2] and args[1].startswith("--user="):
        del args[1]
    if args[0] == "network":
        said = network(args)
        if said is not None:
            return said
    if args[1:2] == ["inspect"]:
        return inspect(args)
    answer = ANSWERS.get(args[0])
    return answer(args) if answer else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
