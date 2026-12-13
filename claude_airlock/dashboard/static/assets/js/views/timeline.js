// The timeline of a conversation as its tab shows it (see
// components/timeline.js): read apart from the trace, and again as it is
// (see Dashboard.timeline of api.py), with the subagents and the health
// the trace says.

import { h } from "preact";
import { api } from "../api.js";
import { useAnswer } from "../hooks.js";
import { Timeline } from "../components/timeline.js";
import { Empty, Loading } from "../components/ui.js";
import { Failed } from "./parts.js";

/** @import { TraceRead } from "../types" */

/**
 * The timeline of a conversation, see the module
 * @param {{ slug: string, id: string, trace: TraceRead }} props
 */
export function TimelineTab({ slug, id, trace }) {
  const reading = useAnswer((signal) => api.timeline(slug, id, signal), [slug, id, trace.made]);
  const { answer, problem, reload } = reading;
  if (!answer) {
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading the timeline" });
  }
  if (!answer.calls.length && !answer.turns.length && !answer.net.length)
    return h(Empty, {
      text: "nothing happened yet",
      hint: "the calls, steps and connections show as they come",
    });
  return h(Timeline, {
    answer,
    agents: trace.agents,
    health: trace.tally.health.points,
    slug,
    id,
  });
}
