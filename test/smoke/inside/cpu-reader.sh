# shellcheck shell=bash
# Under gVisor registered to tell the launcher what runs, the launcher runs
# a reader of the CPU each process used in the session (see
# claude_airlock/recording/proc/cpu_inside.py), once it finds the session's
# container: as much as a few seconds after the session starts.

reader_runs() {
  local _
  for _ in $(seq 20); do
    # Not by its whole text, which this grep would hold too
    if grep -lE 'exec\(sys[.]stdin[.]read' /proc/[0-9]*/cmdline >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
  done
  return 1
}
check "the launcher's reader of the CPU used runs in the session" reader_runs
