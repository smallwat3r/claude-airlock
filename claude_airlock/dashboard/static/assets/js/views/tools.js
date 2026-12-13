// What a conversation's tools took, as a section of its overview shows
// it: the time of each tool's calls, a row each leading to its events,
// the slowest calls of all, and the programs its sandbox ran.

import { h } from "preact";
import * as fmt from "../format.js";
import { link } from "../router.js";
import { whatQuery } from "../filters.js";
import { firstRows, wrongRow } from "../components/table.js";
import { Box } from "../components/ui.js";
import { programsLive } from "./live.js";
import { FailedCount, ListBox } from "./parts.js";
import { SlowestCalls } from "./turns.js";

/** @import { Column } from "../components/table.js" */
/** @import { Opened } from "./parts.js" */
/** @import { ToolTimed, TraceRead } from "../types" */

// The level of the titles of the section's boxes, within its own of 3
const BOX_LEVEL = 4;

/**
 * The columns of the time each tool took: its calls and how many failed,
 * their time in all and as a share of the longest's, and the time of one
 * of them and of the longest
 * @param {number} longest
 * @returns {Column<ToolTimed>[]}
 */
const toolColumns = (longest) => [
  { id: "tool", label: "tool", link: true, text: true, cell: (one) => one.tool },
  { id: "calls", label: "calls", numeric: true, cell: (one) => fmt.count(one.calls) },
  {
    id: "failed",
    label: "fail",
    numeric: true,
    cell: (one) => h(FailedCount, { value: one.failed }),
  },
  { id: "seconds", label: "time", numeric: true, cell: (one) => fmt.gap(one.seconds) },
  {
    id: "share",
    label: "of the longest",
    sort: (one) => one.seconds,
    cell: (one) =>
      h(
        "span",
        { class: "ranked__track tool-share", "aria-hidden": "true" },
        h("span", {
          class: "ranked__fill",
          style: { width: `${longest > 0 ? ((one.seconds / longest) * 100).toFixed(1) : 0}%` },
        }),
      ),
  },
  {
    id: "each",
    label: "each",
    numeric: true,
    sort: (one) => (one.calls ? one.seconds / one.calls : 0),
    cell: (one) => fmt.gap(one.calls ? one.seconds / one.calls : 0),
  },
  { id: "longest", label: "longest", numeric: true, cell: (one) => fmt.gap(one.longest) },
];

/**
 * What the tools took, see the module: the first so many of each list,
 * then all on a click
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, opened: Opened, first: number }} props
 */
export function ToolsSection({ slug, id, trace, live, opened, first }) {
  const { tally, timed } = trace;
  // Of a session whose programs show as it runs, none so far
  const yet = programsLive(trace.id, live);
  const longest = Math.max(0, ...timed.tools.map((one) => one.seconds));
  return h(
    "div",
    { class: "tools-grid" },
    h(
      Box,
      {
        title: "time by tool",
        listed: timed.tools.length,
        all: timed.counted.tools,
        level: BOX_LEVEL,
        className: "tools-time",
      },
      firstRows(
        {
          caption: "The time each tool's calls took",
          rows: timed.tools,
          rowKey: (one) => one.tool,
          sortBy: "seconds",
          columns: toolColumns(longest),
          rowHref: (one) => link.events(slug, id, whatQuery(one.what)),
          rowClass: (one) => wrongRow(one.failed ? "critical" : null),
          empty: "no tool was called",
          compact: true,
        },
        first,
      ),
    ),
    h(
      Box,
      { title: "slowest calls", level: BOX_LEVEL, empty: "no call took any time" },
      timed.slowest.length ? h(SlowestCalls, { calls: timed.slowest, slug, id }) : null,
    ),
    h(ListBox, {
      title: "programs run",
      items: tally.programs,
      opened,
      all: tally.counted.programs.all,
      empty: yet ? "none yet" : "none recorded (CLAUDE_AIRLOCK_PROC_LOG)",
      first,
      level: BOX_LEVEL,
    }),
  );
}
