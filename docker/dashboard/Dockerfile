# The dashboard of every claude-airlock session of the machine, as its
# container runs it (see claude_airlock/dashboard/host/sidecar.py, which
# builds it from a context of its own: this file, requirements.txt next to
# it and the claude_airlock package). Nothing of the sandbox image is in it.
#
# The base is pinned by digest and the packages by their hashes, both
# refreshed by docker/update-pins.py.
FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# Debian's docker CLI, for docker ps alone: the socket proxy it is pointed
# at lets nothing else through (docker/dashboard-socket-proxy.cfg)
RUN apt-get update \
    && apt-get install -y --no-install-recommends docker-cli \
    && rm -rf /var/lib/apt/lists/*

# Every file by its hash, and none built from source: a build would run
# the package's own code here
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: \
        --root-user-action=ignore --disable-pip-version-check \
        --requirement /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# The package is found through site-packages, for python -I to run it
# with nothing of its environment on its path
RUN python -c "import pathlib, site; pathlib.Path(site.getsitepackages()[0], 'claude-airlock.pth').write_text('/opt/claude-airlock\n')"
COPY claude_airlock /opt/claude-airlock/claude_airlock
# Compiled here, the container's root filesystem being read-only
RUN python -m compileall -q /opt/claude-airlock

# Run as the user docker run names (the launcher's), never as root
USER 65534:65534
WORKDIR /
ENV DOCKER_CLI_HINTS=false
# The port it listens on, PORT of sidecar.py, published on the host's
# loopback alone
EXPOSE 29480
ENTRYPOINT ["python", "-I", "-m", "claude_airlock.dashboard"]
