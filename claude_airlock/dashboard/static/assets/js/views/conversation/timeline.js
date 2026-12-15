// The timeline of a conversation as its section of the overview shows it
// (see components/timeline.js): read apart from the trace, and again as it is
// (see Dashboard.section of api.py), with the subagents and the health
// the trace says. Of a session that runs, followed, it runs on to now,
// with the health the stream says of it since.

import { h } from "preact";
import { useMemo } from "preact/hooks";
import { api } from "../../api.js";
import { Timeline } from "../../components/timeline.js";
import { Empty } from "../../components/ui.js";
import { PartPending, useLiveHealth, useTracePart } from "../parts.js";
import { healthOn, runningOf } from "./live.js";

/** @import { TraceRead } from "../../types" */

/**
 * The timeline of a conversation, see the module. live: whether its
 * session runs and its trace is read again as the session writes it.
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean }} props
 */
export function TimelineSection({ slug, id, trace, live }) {
  const reading = useTracePart(api.timeline, slug, id, trace);
  const run = live ? runningOf(id) : null;
  const streamed = useLiveHealth(run);
  const traced = trace.tally.health.points;
  const health = useMemo(() => healthOn(traced, streamed), [traced, streamed]);
  const { answer } = reading;
  if (!answer) return h(PartPending, { reading, label: "reading the timeline" });
  if (!answer.calls.length && !answer.turns.length && !answer.net.length)
    return h(Empty, {
      text: "nothing happened yet",
      hint: "the calls, steps and connections show as they come",
    });
  return h(Timeline, {
    answer,
    agents: trace.agents,
    health,
    written: trace.figures.last,
    live: run !== null,
    slug,
    id,
  });
}
