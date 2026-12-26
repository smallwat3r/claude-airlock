#!/usr/bin/env bash
# End-to-end check of the launcher against a real Docker daemon. Run it on the
# host (not inside the sandbox) after changing the launcher, the Dockerfile
# parts or the sidecar configuration:
#
#   test/smoke/run.sh
#
# It runs the unit tests, replaces the sidecars so that the sessions start
# them anew from this checkout, then starts real sessions in a throwaway
# project and checks the sandbox from the inside: open, filtered and, when
# the docker feature is built, with the socket proxy in either mode. The
# first session builds the image if it is missing, which takes a while.
# Last, the dashboard: its image built, held up by --dashboard and asked
# at the address it prints.
#
# The files next to this one:
#   inside/   the scripts that run inside a session, one per kind of session.
#             inside/lib.sh has their helpers.
#   checks/   the Python checks of what a session left on the host, such as
#             its capture and its records.

set -euo pipefail

SMOKE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${SMOKE}/../.." && pwd)"
LAUNCHER="${ROOT}/bin/claude-airlock"
SIDECARS=(claude-egress-proxy claude-airlock-ps-proxy claude-airlock-proxy)
STATE="${XDG_STATE_HOME:-${HOME}/.local/state}/claude-airlock"
FAILED=0
# Set by prepare: the throwaway project, the name of its session container,
# the launcher's stderr of the last session, and the files planted on the host
PROJECT=""
CONTAINER=""
SESSION_ERR=""
OTHER_PROJECT="${HOME}/.claude/projects/-claude-smoke-another-project"
HOST_SESSION="${HOME}/.claude/sessions/smoke-host-session"
HOST_PLUGIN="${HOME}/.claude/plugins/smoke-host-plugin"

section() {
  echo
  echo "$1"
}
ok() { echo "ok   $1"; }
fail() {
  echo "FAIL $1"
  FAILED=1
}
# A failing check prints the end of what its command wrote, to say why
check() { # description, command...
  local description="$1" said
  shift
  if said="$("$@" 2>&1)"; then
    ok "${description}"
  else
    fail "${description}"
    tail -n 5 <<<"${said}" | cut -c 1-400 | sed 's/^/     /'
  fi
}
# Run one of the Python checks, which can import the launcher's package
python_check() { # name, arguments...
  local name="$1"
  shift
  PYTHONPATH="${ROOT}" python3 "${SMOKE}/checks/${name}.py" "$@"
}

# Run scripts of inside/ with bash in a sandbox session started in the
# throwaway project. The first argument names the scripts, separated by
# spaces. The other arguments are VAR=value settings for the launcher. They
# come on top of the defaults the checks assume, so a setting exported in the
# shell or kept in the config file does not skew the checks. Without the
# dashboard, which each would build and start behind it, on your own
# daemon, with nothing looking at what came of it: see dashboard below.
# The scripts report with "ok" and "FAIL" lines. The launcher's stderr is
# kept in ${SESSION_ERR} for the checks made from outside.
session() { # "script..." [VAR=value]...
  local name script output
  script="$(cat "${SMOKE}/inside/lib.sh")"
  for name in $1; do
    script+=$'\n'"$(cat "${SMOKE}/inside/${name}.sh")"
  done
  shift
  output="$(cd "${PROJECT}" && env CLAUDE_AIRLOCK_NET_FILTER=0 \
    CLAUDE_AIRLOCK_NET_LOG=0 CLAUDE_AIRLOCK_PROC_LOG=0 \
    CLAUDE_AIRLOCK_SSH_AGENT=0 CLAUDE_AIRLOCK_SHARED_HISTORY=0 \
    CLAUDE_AIRLOCK_DOCKER_SOCKET=0 CLAUDE_AIRLOCK_RW_CONFIG=0 \
    CLAUDE_AIRLOCK_CACHE=1 CLAUDE_AIRLOCK_DASHBOARD=0 \
    "$@" "${LAUNCHER}" --shell -c "${script}" 2>"${SESSION_ERR}" </dev/null)" || {
    fail "session exited with an error, see below"
    cat "${SESSION_ERR}" >&2
  }
  printf '%s\n' "${output}"
  if grep -q '^FAIL' <<<"${output}"; then FAILED=1; fi
}

preflight() {
  echo "Preflight"
  if [ -n "${CLAUDE_AIRLOCK_SANDBOX:-}" ]; then
    echo "This runs on the host, not inside the sandbox." >&2
    exit 1
  fi
  check "python3 is 3.13 or later" \
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 13))'
  check "docker daemon is reachable" docker info
  [ "${FAILED}" = 0 ] || exit 1
}

unit_tests() {
  # SMOKE_UNIT_TESTS=0 where they run apart, as in CI
  [ "${SMOKE_UNIT_TESTS:-1}" = 1 ] || return 0
  section "Unit tests"
  if (cd "${ROOT}" && make --no-print-directory test 2>&1 | tail -3); then
    ok "launcher tests pass"
  else
    fail "launcher tests"
  fi
}

# Remove the sidecars so the sessions below start them from this checkout.
# Asks first when sessions are running, because they lose their sidecars.
replace_sidecars() {
  local running answer name
  section "Sidecars"
  running="$(docker ps --format '{{.Names}}' | grep '^claude-' |
    grep -vxF -f <(printf '%s\n' "${SIDECARS[@]}") || true)"
  if [ -n "${running}" ]; then
    echo "Sessions still running:"
    echo "  ${running//$'\n'/$'\n'  }"
    echo "Replacing the sidecars cuts the network of the filtered ones and the"
    echo "docker access of those using the socket proxy."
    # No answer (not a terminal) counts as no
    read -r -p "Continue? [y/N] " answer || answer=""
    [ "${answer}" = "y" ] || exit 1
  fi
  for name in "${SIDECARS[@]}"; do
    if docker rm -f "${name}" >/dev/null 2>&1; then
      ok "removed ${name}, the launcher recreates it when needed"
    fi
  done
}

# Remove what prepare and the sessions left: the project, its cache volume
# and its history and records, and the files planted on the host
# shellcheck disable=SC2317,SC2329 # called by the trap
cleanup() {
  local volume
  for volume in $(docker volume ls -q --filter "name=claude-cache-$(basename "${PROJECT}")"); do
    docker volume rm "${volume}" >/dev/null 2>&1 || true
  done
  rm -rf "${PROJECT}" "${SESSION_ERR}" "${OTHER_PROJECT}"
  rm -f "${HOST_SESSION}" "${HOST_PLUGIN}"
  rm -rf "${STATE}/history/$(basename "${PROJECT}")-"*
  rm -rf "${STATE}/records/$(basename "${PROJECT}")-"*
}

# Make the throwaway project, and plant on the host what the sessions must
# or must not see
prepare() {
  PROJECT="$(mktemp -d "${TMPDIR:-/tmp}/claude-smoke-XXXXXX")"
  CONTAINER="claude-$(basename "${PROJECT}")"
  SESSION_ERR="$(mktemp)"
  trap cleanup EXIT
  git -C "${PROJECT}" init -q
  echo "SECRET=1" >"${PROJECT}/.env"
  echo "EXAMPLE=1" >"${PROJECT}/.env.example"
  # One below the top: the directories above it are held where they are
  mkdir -p "${PROJECT}/apps/api"
  echo "SECRET=1" >"${PROJECT}/apps/api/.env"
  # The transcripts of another project, which a session must not see
  mkdir -p "${OTHER_PROJECT}"
  echo '{"type":"user"}' >"${OTHER_PROJECT}/session.jsonl"
  # A session of the host's own claude, which a session must not see, and a
  # plugin of the host, which it must
  mkdir -p "$(dirname "${HOST_SESSION}")" "$(dirname "${HOST_PLUGIN}")"
  touch "${HOST_SESSION}" "${HOST_PLUGIN}"
  # The checksum of the host's login, for inside/defaults.sh to compare with
  host_login_checksum >"${PROJECT}/.smoke-login"
}

# The checksum of the login of the host's claude, nothing without one: a
# file, on macOS an item of the Keychain. Of the account's login alone,
# the one part of the store the launcher carries (see login.py), each
# side keeps the rest of its own. As login_checksum of inside/lib.sh has it.
host_login_checksum() {
  local kept
  if kept="$(security find-generic-password -a "${USER:-$(id -un)}" \
    -s "Claude Code-credentials" -w 2>/dev/null)" && [ -n "${kept}" ]; then
    printf '%s' "${kept}" | login_of_store
  else
    { login_of_store <"${HOME}/.claude/.credentials.json"; } 2>/dev/null || true
  fi
}

# The checksum of the account's login of the store on stdin
login_of_store() {
  python3 -c 'import hashlib, json, sys
login = json.load(sys.stdin).get("claudeAiOauth")
said = json.dumps(login, sort_keys=True, separators=(",", ":"))
print(hashlib.sha256(said.encode()).hexdigest())' 2>/dev/null || true
}

defaults() {
  section "Session with the defaults"
  session defaults
  check "the session wrote into the project" [ -f "${PROJECT}/written-by-session" ]
  check "the network of the session is gone with it" \
    bash -c "! docker network inspect '${CONTAINER}.net'"
  check "a planted git hook is reported" \
    grep -q "changed files that can run commands on the host" "${SESSION_ERR}"
  rm -f "${PROJECT}/.git/hooks/pre-commit"
  # The .env files it was kept from were there all along, hidden as they
  # are: none is said to have changed
  check "a planted .env.local is reported, and no .env it was kept from" \
    bash -c "grep -A 4 'these files that direnv' '${SESSION_ERR}' |
      awk '/^  .*\\/\\.env\\.local\$/ { made = 1 } /^  .*\\/\\.env\$/ { kept = 1 }
        END { exit !(made && !kept) }'"
  rm -f "${PROJECT}/.env.local"
  check "what a session leaves in ~/.claude stays with the sandbox" \
    [ -f "${STATE}/home/smoke-probe" ]
  check "and is not in that of the host" bash -c "! ls '${HOME}/.claude/smoke-probe'"
  check "nor is what it leaves in ~/.local/state/claude" \
    bash -c "! ls '${HOME}/.local/state/claude/smoke-probe'"
  rm -f "${STATE}/home/smoke-probe"
  check "the history of the session is kept apart, per project" \
    bash -c "ls '${STATE}/history/$(basename "${PROJECT}")-'*/file-history/smoke-probe"
  check "and not with the history of every project" \
    bash -c "! ls '${HOME}/.claude/file-history/smoke-probe'"
}

# With two small images of its own, none of the launcher's
images() {
  section "Images"
  check "an image a rebuild left untagged is found by its label, and removed" \
    python_check images
}

egress_filter() {
  section "Session with the egress filter"
  session egress-filter CLAUDE_AIRLOCK_NET_FILTER=1
  check "the network of the filtered session is gone with it" \
    bash -c "! docker network inspect '${CONTAINER}.net'"
  check "--net-log lists the blocked domain" \
    bash -c "'${LAUNCHER}' --net-log | grep -q example.com"
  # Read through the proxy that --net-reload started, as its user
  check "the proxy log survives a proxy restart" \
    bash -c "'${LAUNCHER}' --net-reload && '${LAUNCHER}' --net-log | grep -q example.com"
  check "the proxy runs read-only, within a memory limit and without swap" \
    bash -c "docker inspect claude-egress-proxy --format \
      '{{.HostConfig.ReadonlyRootfs}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' |
      awk '{ exit !(\$1 == \"true\" && \$2 > 0 && \$2 == \$3) }'"
  check "the proxy has no capability but those it gives up root with" \
    bash -c "docker inspect --format '{{.HostConfig.CapDrop}} {{.HostConfig.CapAdd}}' \
      claude-egress-proxy | grep -Eqi '^\[(CAP_)?ALL\] \[(CAP_)?SETGID (CAP_)?SETUID\]$'"
  check "the proxy is on a network of its own" \
    docker network inspect claude-egress-proxy.net
  # The proxy handles the signal a moment after the command returns
  check "the proxy log rotates on request" \
    bash -c "docker exec claude-egress-proxy squid -k rotate && sleep 2 &&
      docker exec claude-egress-proxy test -f /var/log/squid/access.log.0"
  check "--net-log also reads the rotated log" \
    bash -c "'${LAUNCHER}' --net-log | grep -q example.com"
  # The proxy --net-reload started is still up, no session ended since
  check "the proxy asks about a host through what the launcher keeps" \
    python_check asked_hosts claude-egress-proxy
}

# The capture and the record of processes. Under a runtime where a watcher
# sidecar cannot see into the session, such as gVisor, no watcher is started:
# the runtime tells the launcher what runs, where it is registered to (see
# claude_airlock/recording/proc/gvisor.py), and otherwise the launcher records
# memory and CPU use alone, from outside (see claude_airlock/sandbox/runtime.py).
capture_and_processes() {
  local captured="${STATE}/captures/${CONTAINER}.capture-"
  local watched="${STATE}/processes/${CONTAINER}.procs-"
  local recorder inside=watcher
  section "Session with the network capture and the record of processes"
  recorder="$(python_check processes_recorded_by)"
  if [ "${recorder}" != watcher ]; then inside=no-watcher; fi
  # Where the runtime tells the launcher what runs, the launcher reads the
  # CPU each process used inside the session, and a process is told of
  # until the last of its threads ends
  if [ "${recorder}" = runtime ]; then inside+=" cpu-reader first-thread"; fi
  rm -f "${captured}"* "${watched}"*
  session "${inside} capture" CLAUDE_AIRLOCK_NET_LOG=1 CLAUDE_AIRLOCK_PROC_LOG=1
  # The session joins the capture once every tcpdump of it writes the
  # header of its file, which tcpdump does as it starts to capture
  check "the capture was capturing before the session joined it" \
    bash -c "! grep -q 'it was not capturing after' '${SESSION_ERR}'"
  # Without a capture, which the launcher reports, there is nothing to read
  if ! grep -q "network capture" "${SESSION_ERR}"; then
    check "the capture names what the session reached, by UDP too" \
      python_check capture "${captured}"
    check "the capture sidecar is gone" \
      bash -c "! docker inspect '${CONTAINER}.capture'"
    if [ "${recorder}" = none ]; then
      check "memory and CPU use were recorded from outside the session" \
        python_check health "${watched}"
      check "the launcher said what the runtime does not provide" \
        grep -q "processes are not recorded" "${SESSION_ERR}"
    else
      check "the connection of curl is tied to curl, as the ${recorder} told" \
        python_check processes "${watched}" "${captured}"
    fi
    check "the watcher sidecar is gone" \
      bash -c "! docker inspect '${CONTAINER}.procs'"
  fi
  session filtered-capture CLAUDE_AIRLOCK_NET_FILTER=1 CLAUDE_AIRLOCK_NET_LOG=1
  check "the filtered session was captured too" \
    bash -c "[ \"\$(ls '${captured}'*.pcap | wc -l)\" -eq 2 ]"
}

# The launcher starts the socket proxy of the session's mode anew, as
# replace_sidecars removed it, and waits until it takes connections, by
# what its image has to try one with, before the session starts: or says
# that it did not within its time. That it waits at all is for the unit
# tests, here it is that what it tries works in the image
check_proxy_waited_for() {
  check "the proxy took connections within the time it is given" \
    bash -c "! grep -q 'is slow to start' '${SESSION_ERR}'"
}

socket_proxy() {
  section "Session with the socket proxy"
  session socket-proxy CLAUDE_AIRLOCK_DOCKER_SOCKET=1
  check_proxy_waited_for
  # The session leaves this file when the docker feature is in the image
  if [ -f "${PROJECT}/.smoke-docker-used" ]; then
    check "the calls through the socket proxy were noted, the denied one too" \
      python_check door_uses "${PROJECT}" docker
  fi
  section "Session with the socket proxy in full"
  session socket-proxy-full CLAUDE_AIRLOCK_DOCKER_SOCKET=full
  check_proxy_waited_for
  if [ -f "${PROJECT}/.smoke-docker-full-used" ]; then
    check "the calls through the full socket proxy were noted" \
      python_check door_uses "${PROJECT}" docker
  fi
}

ssh_agent() {
  [ -S "${SSH_AUTH_SOCK:-}" ] || return 0
  section "Session with the SSH agent"
  session ssh-agent CLAUDE_AIRLOCK_SSH_AGENT=1
  # On macOS the session uses the agent of Docker's machine, which the
  # launcher cannot note
  if [ "$(uname)" != Darwin ]; then
    check "the use of the agent was noted" \
      python_check door_uses "${PROJECT}" ssh-agent
  fi
}

# The dashboard, held up by --dashboard behind this: its image built from
# this checkout, which takes a minute or two the first time, its container
# and its proxy started, and what answers at the address it prints. Then
# Ctrl-C, which removes them, unless a session of yours holds the
# dashboard up meanwhile.
dashboard() {
  local said address="" launcher waited=0
  section "The dashboard"
  said="$(mktemp)"
  "${LAUNCHER}" --dashboard 2>"${said}" </dev/null &
  launcher=$!
  while [ -z "${address}" ] && [ "${waited}" -lt 900 ] &&
    kill -0 "${launcher}" 2>/dev/null; do
    sleep 1
    waited=$((waited + 1))
    address="$(grep -o 'http://airlock\.localhost:[0-9]*/?code=[A-Za-z0-9_-]*' "${said}" || true)"
  done
  if [ -z "${address}" ]; then
    fail "--dashboard printed no address, see below"
    cat "${said}" >&2
    kill "${launcher}" 2>/dev/null || true
    rm -f "${said}"
    return
  fi
  ok "--dashboard built the image, started the dashboard and printed its address"
  check "it answers the key alone, on the loopback alone, confined, its proxy lists and no more" \
    python_check dashboard "${address}"
  kill -INT "${launcher}" 2>/dev/null || true
  if wait "${launcher}"; then
    ok "Ctrl-C ends --dashboard"
  else
    fail "--dashboard ended with an error on Ctrl-C, see below"
    cat "${said}" >&2
  fi
  rm -f "${said}"
  # --url prints an address only while a launcher holds the dashboard up
  if "${LAUNCHER}" --dashboard --url >/dev/null 2>&1; then
    ok "a session of yours holds the dashboard up, it stays"
  else
    check "its containers and its networks are gone with it" \
      bash -c "! { docker ps --all --format '{{.Names}}' &&
        docker network ls --format '{{.Name}}'; } | grep '^claude-airlock-dashboard'"
  fi
}

summary() {
  echo
  if [ "${FAILED}" = 0 ]; then
    echo "All checks passed. Not covered here, try once by hand: an interactive"
    echo "claude-airlock session from your editor, and Ctrl-C during a piped run"
    echo "(claude-airlock -p ... < file)."
  else
    echo "Some checks failed."
  fi
}

main() {
  preflight
  unit_tests
  replace_sidecars
  prepare
  defaults
  images
  egress_filter
  capture_and_processes
  socket_proxy
  ssh_agent
  dashboard
  summary
  exit "${FAILED}"
}

main
