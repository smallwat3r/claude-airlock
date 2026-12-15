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
import { PartPending, useTracePart } from "../parts.js";
import { useHealth } from "./live.js";

/** @import { TraceRead } from "../../types" */

/**
 * The timeline of a conversation, see the module. live: whether its
 * session runs, tail: whether its trace is read again as it writes it.
 * The chart is drawn again only as what it is given changes, not as the
 * stream says more of the session's run.
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, tail: boolean }} props
 */
export function TimelineSection({ slug, id, trace, live, tail }) {
  const reading = useTracePart(api.timeline, slug, id, trace);
  const health = useHealth(trace, tail);
  const { answer } = reading;
  const chart = useMemo(
    () =>
      answer &&
      h(Timeline, {
        answer,
        agents: trace.agents,
        health,
        written: trace.figures.last,
        live,
        tail,
        slug,
        id,
      }),
    [answer, trace, health, live, tail, slug, id],
  );
  if (!answer) return h(PartPending, { reading, label: "reading the timeline" });
  if (!answer.calls.length && !answer.turns.length && !answer.net.length)
    return h(Empty, {
      text: "nothing happened yet",
      hint: "the calls, steps and connections show as they come",
    });
  return chart;
}
