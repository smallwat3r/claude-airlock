// The timeline of a conversation as its section of the overview shows it
// (see components/timeline.js): read apart from the trace, and again as it is
// (see Dashboard.section of api.py), with the subagents and the health
// the trace says.

import { h } from "preact";
import { api } from "../../api.js";
import { Timeline } from "../../components/timeline.js";
import { Empty } from "../../components/ui.js";
import { PartPending, useTracePart } from "../parts.js";

/** @import { TraceRead } from "../../types" */

/**
 * The timeline of a conversation, see the module
 * @param {{ slug: string, id: string, trace: TraceRead }} props
 */
export function TimelineSection({ slug, id, trace }) {
  const reading = useTracePart(api.timeline, slug, id, trace);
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
    health: trace.tally.health.points,
    written: trace.figures.last,
    slug,
    id,
  });
}
