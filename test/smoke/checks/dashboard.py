"""Checks the dashboard that --dashboard holds up, asked over HTTP at the
address it printed and through docker: the page is given to anyone on
the loopback and the API to the key alone, nothing is answered under
another name, the code of the address lets one browser in, once, its
port is published on the loopback alone, it is confined as it is started
to be, what it is kept from of the state directory is covered where it
looks, the socket a launcher shows a terminal at is one it reaches, and
its proxy lets it list the containers and nothing else.

Usage: dashboard.py ADDRESS"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
from urllib.parse import urlsplit

from records import require

from claude_airlock.dashboard.access import read_token
from claude_airlock.dashboard.host.sidecar import (
    DASHBOARD,
    DASHBOARD_DOCKER,
    TOKEN_FILE,
)
from claude_airlock.recording.unix_socket import PrivateSocket
from claude_airlock.settings import detect_host

address = urlsplit(sys.argv[1])
port = address.port
host = detect_host(os.environ)
kept = os.path.join(host.state.dashboard_dir, TOKEN_FILE)
token = read_token(kept)


def asked(path: str, **headers: str) -> http.client.HTTPResponse:
    """What the dashboard answers a GET of a path, read to its end."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        sent = {"Host": f"127.0.0.1:{port}", **headers}
        connection.request("GET", path, headers=sent)
        response = connection.getresponse()
        response.read()
        return response
    finally:
        connection.close()


def docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=False
    )


def inside(*command: str) -> subprocess.CompletedProcess[str]:
    """A command run in the dashboard's container, as its user."""
    return docker("exec", DASHBOARD, *command)


require(asked("/").status == 200, "the page is not given")
require(asked("/api/v1/meta").status == 401, "the API answers without the key")
with_key = asked("/api/v1/meta", Authorization=f"Bearer {token}")
require(with_key.status == 200, f"the API answers the key with {with_key.status}")
elsewhere = asked("/", Host="evil.example")
require(elsewhere.status == 421, f"another name is answered {elsewhere.status}")

way_in = f"/?{address.query}"
entered = asked(way_in)
require(
    entered.status == 303
    and entered.headers["Location"] == "/"
    and token in (entered.headers["Set-Cookie"] or ""),
    f"the code of the address let nobody in: {entered.status} {entered.headers}",
)
again = asked(way_in)
require(
    again.headers["Location"] == "/#/locked" and "Set-Cookie" not in again.headers,
    f"the code of the address let in twice: {again.status} {again.headers}",
)

published = docker("port", DASHBOARD).stdout.splitlines()
require(
    published and all(" -> 127.0.0.1:" in line for line in published),
    f"its port is not published on the loopback alone: {published}",
)

started = json.loads(
    docker("inspect", "--format={{json .HostConfig}}", DASHBOARD).stdout
)
dropped = [name.removeprefix("CAP_") for name in started["CapDrop"] or []]
core = [limit for limit in started["Ulimits"] or [] if limit["Name"] == "core"]
require(
    started["ReadonlyRootfs"]
    and 0 < started["Memory"] == started["MemorySwap"]
    and dropped == ["ALL"]
    and not started["CapAdd"]
    and core == [{"Name": "core", "Hard": 0, "Soft": 0}],
    f"it is not confined as it is started to be: {started}",
)

require(inside("test", "-r", kept).returncode == 0, "it does not read its key")
for covered in host.state.covered():
    seen = inside("ls", "-A", covered)
    require(
        seen.returncode == 0 and not seen.stdout.strip(),
        f"{covered} is not covered where the dashboard looks: {seen}",
    )

# Read-only as the state directory is there. On Linux alone: Docker
# Desktop's machine reaches no socket of the host
if sys.platform == "linux":
    CONNECTS = "import socket, sys; socket.socket(socket.AF_UNIX).connect(sys.argv[1])"
    for directory in (host.state.terminals_dir, host.state.starters_dir):
        listening = PrivateSocket(directory, None, socket.SOCK_STREAM, 1)
        reached = inside("python3", "-c", CONNECTS, listening.path)
        listening.close()
        require(
            reached.returncode == 0,
            f"it does not reach where a launcher listens in {directory}: {reached}",
        )

# It has a proxy where the host has a Docker socket to give it
if docker("inspect", "--format={{.Id}}", DASHBOARD_DOCKER).returncode == 0:
    listed = inside("docker", "ps", "--format={{.Names}}")
    require(
        listed.returncode == 0 and DASHBOARD in listed.stdout.split(),
        f"it does not list the containers through its proxy: {listed}",
    )
    for refused in (("inspect", DASHBOARD), ("logs", DASHBOARD_DOCKER), ("images",)):
        answer = inside("docker", *refused)
        require(answer.returncode != 0, f"its proxy let docker {refused[0]} through")
