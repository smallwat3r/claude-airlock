// The subagents of a conversation, as a section of its overview lists
// them: a row each in the order of their numbers, which opens on what it
// was for, the call that started it, what it answered, when it ran and
// what it did, and leads to all it did in the events.

import { h } from "preact";
import { cx } from "../../dom.js";
import * as fmt from "../../format.js";
import { link } from "../../router.js";
import { followQuery } from "../../filters.js";
import { firstRows, wrongRow } from "../../components/table.js";
import { Facts } from "../../components/ui.js";
import { EventsLink, FailedCount, SaidStart } from "../parts.js";

/** @import { Column } from "../../components/table.js" */
/** @import { TraceAgent, TraceRead } from "../../types" */

/**
 * How long a subagent ran, from its first event to the end of its last,
 * none where it has no time
 * @param {TraceAgent} one
 */
const agentSpan = (one) =>
  fmt.isNumber(one.first) && fmt.isNumber(one.last) ? one.last - one.first : null;

/**
 * The link of a subagent, in its tint, to all it did in the events
 * @param {{ one: TraceAgent, slug: string, id: string }} props
 */
function AgentLink({ one, slug, id }) {
  return h(
    EventsLink,
    {
      slug,
      id,
      q: followQuery(one.link),
      title: "All it did",
      className: cx("agent-link", fmt.agentTint(one.link)),
    },
    one.link,
  );
}

/**
 * All a subagent holds, as its row opens: what it was for, the call that
 * started it, what it answered, when it ran, what it did and what its
 * steps used, and the way to all it did
 * @param {{ one: TraceAgent, slug: string, id: string }} props
 */
function AgentDetail({ one, slug, id }) {
  const span = agentSpan(one);
  const { tokens } = one;
  return h(Facts, {
    rows: [
      ["agent", [h(AgentLink, { one, slug, id }), one.kind ? ` ${one.kind}` : null]],
      one.description ? ["for", one.description] : null,
      [
        "started by",
        one.call
          ? h(
              EventsLink,
              { slug, id, q: followQuery(one.call), title: "The call that started it" },
              `call ${one.call}`,
            )
          : h("span", { class: "text-quiet" }, "no call read of it"),
      ],
      one.answer ? ["answer", h(SaidStart, { said: one.answer, slug, id })] : null,
      ["ran", `${fmt.fullTime(one.first)}${span === null ? "" : `, for ${fmt.gap(span)}`}`],
      [
        "did",
        [
          `${fmt.plural(one.events, "event")}, ${fmt.plural(one.calls, "call")}`,
          one.failed
            ? h("span", { class: "text-critical" }, `, ${fmt.count(one.failed)} failed`)
            : null,
          one.wrong
            ? h("span", { class: "text-critical" }, `, ${fmt.count(one.wrong)} wrong`)
            : null,
        ],
      ],
      tokens.steps
        ? [
            "steps",
            `${fmt.count(tokens.steps)}, ${fmt.tokens(tokens.in)} in, ${fmt.tokens(tokens.out)} out`,
          ]
        : null,
    ],
  });
}

/**
 * The columns of the subagents, each row leading to all its subagent did
 * in the events
 * @type {Column<TraceAgent>[]}
 */
const AGENT_COLUMNS = [
  {
    id: "agent",
    label: "agent",
    data: true,
    link: true,
    sort: (one) => fmt.agentNumber(one.link),
    cell: (one) => h("span", { class: fmt.agentTint(one.link) }, one.link),
  },
  { id: "kind", label: "kind", text: true, cell: (one) => one.kind || fmt.NONE },
  {
    id: "description",
    label: "for",
    text: true,
    cell: (one) =>
      one.description
        ? h("span", { class: "cell-name", title: one.description }, one.description)
        : fmt.NONE,
  },
  { id: "first", label: "started", data: true, cell: (one) => fmt.time(one.first) },
  {
    id: "took",
    label: "took",
    numeric: true,
    sort: agentSpan,
    cell: (one) => fmt.gap(agentSpan(one)),
  },
  { id: "calls", label: "calls", numeric: true, cell: (one) => fmt.count(one.calls) },
  {
    id: "failed",
    label: "fail",
    numeric: true,
    cell: (one) => h(FailedCount, { value: one.failed }),
  },
  {
    id: "out",
    label: "out",
    numeric: true,
    sort: (one) => one.tokens.out,
    cell: (one) => fmt.tokens(one.tokens.out),
  },
];

/**
 * The subagents of a conversation, see the module: the first so many of
 * them, then all on a click
 * @param {{ slug: string, id: string, trace: TraceRead, first: number }} props
 */
export function AgentsSection({ slug, id, trace, first }) {
  return firstRows(
    {
      caption: "Subagents",
      rows: trace.agents,
      rowKey: (one) => one.link,
      sortBy: "agent",
      descending: false,
      columns: AGENT_COLUMNS,
      rowHref: (one) => link.events(slug, id, followQuery(one.link)),
      rowClass: (one) => wrongRow(one.failed ? "critical" : null),
      detail: (one) => h(AgentDetail, { one, slug, id }),
      empty: "no subagent",
      compact: true,
    },
    first,
  );
}
