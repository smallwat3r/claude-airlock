// What a conversation's page knows of the session it is written in while
// that runs, as the stream last said it: the running session it is the
// own conversation of, whether its network is filtered, and what the
// launcher records of it, which says what its trace has as it runs.

import * as store from "../../store.js";

/** @import { Run } from "../../types" */

// What a session's capture holds shows once it is over, as its launcher
// copies it out of its sidecar and notes it: none of it while it runs,
// but for what a filtered session asks the egress proxy (see
// filteredRun). The programs it starts show as it runs (see programsLive)
export const ONCE_OVER = "once the session is over";

/**
 * The running session a conversation is the own conversation of, as the
 * stream last said it
 * @param {string} id
 */
export function runningOf(id) {
  return (
    store.runs.value?.runs.find((run) => run.status === "running" && run.conversation?.id === id) ??
    null
  );
}

/**
 * The running session of a conversation whose network is filtered: the
 * dashboard reads the egress proxy's log, so what the session asks the
 * proxy is in its trace as it runs, its capture only once it is over
 * @param {string} id
 * @param {boolean} live
 */
export function filteredRun(id, live) {
  const run = live ? runningOf(id) : null;
  return run?.started?.net_filter ? run : null;
}

/**
 * Whether the launcher records that of a session, as its start says
 * @param {Run | null} run
 * @param {string} what connections, processes...
 */
export const records = (run, what) => (run?.started?.recorded ?? []).includes(what);

/**
 * Whether a conversation's trace has the programs its session starts as
 * the session runs: those its process watcher says aloud, or gVisor tells
 * the host, whose record has them all once it is over
 * @param {string} id
 * @param {boolean} live
 */
export const programsLive = (id, live) => live && records(runningOf(id), "processes");

/**
 * What is said of the capture of a filtered session that runs, after
 * what its trace has so far: nothing for one not captured
 * @param {Run} run
 */
export function captureLater(run) {
  return records(run, "connections") ? `, what its capture holds shows ${ONCE_OVER}` : "";
}
