// What a conversation's page knows of the session it is written in while
// that runs, as the stream last said it: the running session it is the
// own conversation of, whether its network is filtered, and what the
// launcher records of it, which says what its trace has as it runs.

import { useMemo, useRef } from "preact/hooks";
import { useComputed } from "@preact/signals";
import * as store from "../../store.js";
import { NO_POINTS, useChartPoints } from "../parts.js";

/** @import { HealthPoint, Run, TraceRead } from "../../types" */

// What a session's capture holds shows once it is over, as its launcher
// copies it out of its sidecar and notes it: none of it while it runs,
// but for what a filtered session asks the egress proxy (see
// filteredRun). The programs it starts show as it runs (see programsLive)
export const ONCE_OVER = "once the session is over";

/**
 * The running session a conversation is the own conversation of, as the
 * stream last said it: the first that names it. A session names the
 * first transcript written in its time, which next to another session is
 * not always one it wrote
 * @param {string} id
 */
export function runningOf(id) {
  return (
    store.runs.value?.runs.find((run) => run.status === "running" && run.conversation?.id === id) ??
    null
  );
}

/**
 * The running session that names a conversation for its own while no
 * other session of its project runs, none next to one: which of them
 * wrote it is not known while they run (see runningOf), and what the
 * stream says of one is not drawn as the conversation's
 * @param {string} id
 */
export function loneRunOf(id) {
  const run = runningOf(id);
  const beside = (store.runs.value?.runs ?? []).some(
    (other) =>
      other !== run && other.status === "running" && other.project.slug === run?.project.slug,
  );
  return beside ? null : run;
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
 * The health of a session as its trace has it, then the points the
 * stream said of it since, of one that runs: the trace is not read again
 * for those (see useTrace of conversation.js)
 * @param {readonly HealthPoint[]} traced
 * @param {readonly HealthPoint[]} streamed
 * @returns {readonly HealthPoint[]}
 */
export function healthOn(traced, streamed) {
  const last = traced.at(-1)?.t ?? -Infinity;
  const since = streamed.filter((point) => point.t > last);
  return since.length ? [...traced, ...since] : traced;
}

/**
 * The health of a conversation's session, see healthOn: as its trace has
 * it, then of one that runs as the stream says it since, while the page
 * follows it (follow). Not followed, what the stream said stays, for the
 * page to hold still. Drawn again as the stream says a newer sample, not
 * as it says anything else of the session. Nothing of the stream while
 * another session of its project runs (see loneRunOf), whatever its
 * trace said of sessions at once when it was last read.
 * @param {TraceRead} trace
 * @param {boolean} follow
 */
export function useHealth(trace, follow) {
  // What the stream said, the same points until it says a newer one
  const said = useRef(NO_POINTS);
  const latest = useComputed(() => {
    const points = loneRunOf(trace.id)?.live?.health ?? NO_POINTS;
    if (points.at(-1)?.t !== said.current.at(-1)?.t) said.current = points;
    return said.current;
  });
  // Read while followed alone, for nothing the stream says to draw the
  // page again otherwise
  const held = useRef(NO_POINTS);
  if (follow) held.current = latest.value;
  const streamed = useChartPoints(held.current);
  const traced = trace.tally.health.points;
  return useMemo(() => healthOn(traced, streamed), [traced, streamed]);
}

/**
 * How many samples of a session's health there are, see useHealth: those
 * its trace counts, of which it draws fewer once there are many, then
 * those the stream said since
 * @param {TraceRead["tally"]["health"]} health
 * @param {readonly HealthPoint[]} points
 */
export const samplesOf = (health, points) => health.samples + points.length - health.points.length;

/**
 * What is said of the capture of a filtered session that runs, after
 * what its trace has so far: nothing for one not captured
 * @param {Run} run
 */
export function captureLater(run) {
  return records(run, "connections") ? `, what its capture holds shows ${ONCE_OVER}` : "";
}
