# shellcheck shell=bash
# Helpers for the scripts in this directory, which run inside a session.
# run.sh puts this file in front of each of them. check expects its command
# to succeed, check_fails expects the sandbox to stop it.

ok() { echo "ok   $1"; }
fail() { echo "FAIL $1"; }
check() { # description, command...
  local description="$1"
  shift
  if "$@" >/dev/null 2>&1; then ok "${description}"; else fail "${description}"; fi
}
login_checksum() { # the store on stdin, as run.sh's host_login_checksum
  python3 -c 'import hashlib, json, sys
login = json.load(sys.stdin).get("claudeAiOauth")
said = json.dumps(login, sort_keys=True, separators=(",", ":"))
print(hashlib.sha256(said.encode()).hexdigest())' 2>/dev/null || true
}
check_fails() { # description, command...
  local description="$1"
  shift
  if "$@" >/dev/null 2>&1; then fail "${description}"; else ok "${description}"; fi
}
# Whether a proxy refuses a request itself, with a 403: a request it let
# through is answered by what is behind it, with something else
denied() { # curl arguments...
  [ "$(curl -sS -m 15 -o /dev/null -w '%{http_code}' "$@" 2>/dev/null)" = 403 ]
}
# Whether the egress proxy lets a request through to what is behind it,
# whatever that answers: the proxy made the tunnel, and an answer came
# through it. Not by curl -f, which fails on an answer of 400 or more:
# GitHub's API gives a 403 of its own past 60 requests an hour from one
# address, and a CI runner shares its address with others
through() { # URL
  local codes
  codes="$(curl -sS -m 15 -o /dev/null -w '%{http_connect} %{http_code}' "$1" 2>/dev/null)"
  [[ "${codes}" =~ ^200\ [1-5][0-9][0-9]$ ]]
}

# The containers of the Docker API, straight to the socket proxy as a
# session can go, and one that is not there: should the proxy let a
# request for it through, nothing happens to a container, the daemon
# answers with a 404
SOCKET_API="http://${DOCKER_HOST#tcp://}/containers"
NO_CONTAINER=claude-smoke-no-such-container
# What the socket proxy refuses in either mode: what writes to a container
# or hands out its files, whatever the method it comes by, and a version of
# the API padded out, which the daemon reads as 1.47
check_socket_denials() {
  local none="${SOCKET_API}/${NO_CONTAINER}"
  check "a version of the API padded out is denied" \
    denied "${SOCKET_API%/containers}/v1.$(printf '%0950d' 0)47/containers/${NO_CONTAINER}/logs"
  check "a write is denied" denied -X POST "${none}/stop"
  check "the input of a container is out of reach" \
    denied "${none}/attach/ws?stream=1&stdin=1"
  check "the files of a container are out of reach" \
    denied "${none}/archive?path=/etc"
  check "so is the whole of one" denied "${none}/export"
  check "so is what changed in it" denied "${none}/changes"
}
