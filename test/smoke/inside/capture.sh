# shellcheck shell=bash
# A session with the network capture. run.sh then looks for these three
# connections in the capture (checks/capture.py), and for the program that
# fails in the record of processes, as gone and how (checks/processes.py).

# First, for the session to go on after it: a watcher notes a process gone
# at its look after it ended, and the end of the session ends the watcher,
# which shares its processes, before that look.
check "a program that fails ends all the same" \
  bash -c '! bash -c "sleep 1.2; exit 3" smoke-exits'
check "egress is still open" curl -fsS -m 15 -o /dev/null https://example.com
check "a connection that is not HTTP works" bash -c "exec 3<>/dev/tcp/1.1.1.1/53"
check "a datagram goes out" bash -c "echo probe >/dev/udp/1.1.1.1/9999"
check "holds no capabilities" grep -q "^CapEff:.0000000000000000$" /proc/self/status
