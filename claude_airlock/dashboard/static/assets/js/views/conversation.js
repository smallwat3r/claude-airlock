// A conversation as --trace tells of it: its figures, what was flagged,
// and its events, with what they come to by subject (the network, the
// tools and programs, the commands the sandbox ran, the files and pages,
// the health of the sandbox). Shown on its own page and on the page of
// the run it belongs to.

import { h } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, isAbort, isMissing, MOST_NAMES, MOST_TEXTS } from "../api.js";
import { cx, keep, kept } from "../dom.js";
import { Follow } from "../follow.js";
import * as fmt from "../format.js";
import { useAnswer, useTitle } from "../hooks.js";
import { keepTab, link } from "../router.js";
import * as store from "../store.js";
import { HealthBoard, RankedBars } from "../components/chart.js";
import { followQuery, kindOf, Lines, outcomeOf, Timeline } from "../components/events.js";
import { pagedTable, shownOf } from "../components/paged.js";
import { RecordShelves } from "../components/records.js";
import { FilterInput, parseQuery, Presets, useFilter } from "../components/search.js";
import { dataTable, firstRows, wrongRow } from "../components/table.js";
import { showInPanel, Tabs } from "../components/tabs.js";
import { Sparkline, TrafficSaid } from "../components/traffic.js";
import {
  Command as ShellCommand,
  CopyButton,
  Empty,
  ErrorState,
  Facts,
  Loading,
  PageHeader,
  Panel,
  said,
  Stats,
  Status,
  Tag,
} from "../components/ui.js";
import { NotFound } from "./locked.js";
import {
  Failed,
  FailedCount,
  healthMissing,
  placeGravity,
  SaidStart,
  samplesSaid,
  traceCommand,
  useLiveHealth,
  useProjectName,
} from "./parts.js";
import { ChangesTable, linesSaid } from "./changes.js";
import { PLANTED_QUERY, ToldTab, toldCard } from "./told.js";
import { TimelineTab } from "./timeline.js";
import { TroublesBox } from "./troubles.js";
import { SlowestCalls, TurnsTab, turnsCard } from "./turns.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Query } from "../api.js" */
/** @import { Column, Gravity } from "../components/table.js" */
/** @import { RankedItem } from "../components/chart.js" */
/** @import { TabItem } from "../components/tabs.js" */
/** @import { Stat, Tone } from "../components/ui.js" */
/** @import { Command, CommandCounts, CommandFlag, CommandsPage, ConversationBrief, Destination, EventAnswer, Figures, ListedFigures, NamedCount, NetworkTally, OutsideCount, ProjectRef, RanUnder, RecordShelf, Run, RunRef, ToolTimed, Trace, TraceAgent, TraceAnswer, TraceFlagged, TraceRead } from "../types" */

// The most of each list the files tab shows, wide enough for whole paths
const MOST_FILES = 40;
const TYPING_MS = 220;
// The commands asked for at once
const COMMANDS_PAGE = 100;
// The key of the query of the commands, and the choices its presets
// write, each with how many it finds as the trace counts them
const COMMAND_KEYS = ["is"];
/** @type {readonly { label: string, query: string, count: (counts: CommandCounts) => number }[]} */
const COMMAND_PRESETS = [
  { label: "all", query: "", count: (counts) => counts.all },
  { label: "git", query: "is:git", count: (counts) => counts.git },
  { label: "remote", query: "is:remote", count: (counts) => counts.remote },
  { label: "flagged", query: "is:flagged", count: (counts) => counts.flagged },
  { label: "failed", query: "is:failed", count: (counts) => counts.failed },
];
// The tone each kind of flag of a command is said in
/** @type {Record<CommandFlag["flag"], Gravity>} */
const FLAG_TONES = { out: "warning", rewrite: "critical", trust: "serious" };
// The tones of the flags, the gravest first
/** @type {readonly Gravity[]} */
const GRAVEST_FIRST = ["critical", "serious", "warning"];
// The most places a command's cell names, the others counted after them
const MOST_PLACES_NAMED = 2;

// What a session's capture holds shows once it is over, as its launcher
// copies it out of its sidecar and notes it: none of it while it runs,
// but for what a filtered session asks the egress proxy (see
// filteredRun). The programs it starts show as it runs (see programsLive)
const ONCE_OVER = "once the session is over";
const IN_SIDECARS =
  "its launcher copies it out of the session's sidecars as it ends, claude-airlock --trace --follow shows it as it happens";

/**
 * Whether a trace was made, rather than said why it could not be
 * @param {Trace} trace
 * @returns {trace is TraceRead}
 */
const isRead = (trace) => !trace.why;

/**
 * The running session a conversation is the own conversation of, as the
 * stream last said it
 * @param {string} id
 */
function runningOf(id) {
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
function filteredRun(id, live) {
  const run = live ? runningOf(id) : null;
  return run?.started?.net_filter ? run : null;
}

/**
 * Whether the launcher records that of a session, as its start says
 * @param {Run | null} run
 * @param {string} what connections, processes...
 */
const records = (run, what) => (run?.started?.recorded ?? []).includes(what);

/**
 * Whether a conversation's trace has the programs its session starts as
 * the session runs: those its process watcher says aloud, or gVisor tells
 * the host, whose record has them all once it is over
 * @param {string} id
 * @param {boolean} live
 */
const programsLive = (id, live) => live && records(runningOf(id), "processes");

/**
 * What is said of the capture of a filtered session that runs, after
 * what its trace has so far: nothing for one not captured
 * @param {Run} run
 */
function captureLater(run) {
  return records(run, "connections") ? `, what its capture holds shows ${ONCE_OVER}` : "";
}

/**
 * Of a list given cut, how many it lists of how many there are
 * @param {number} listed
 * @param {number | undefined} all
 */
function listedCount(listed, all) {
  return all !== undefined && all > listed
    ? `${fmt.count(listed)} of ${fmt.count(all)}`
    : fmt.count(listed);
}

/**
 * What a list given cut leaves out, said under it, none of one given whole
 * @param {{ all: number | undefined, listed: readonly unknown[], one?: string }} props
 */
function Unlisted({ all, listed, one }) {
  const left = (all ?? 0) - listed.length;
  if (left <= 0) return null;
  return h(
    "p",
    { class: "unlisted" },
    one ? `${fmt.plural(left, one)} not listed` : `${fmt.count(left)} not listed`,
  );
}

/**
 * What was flagged in a conversation, each kind on a line that leads to
 * its events, found by what the line of each says (see the flags of
 * outcomes.py, and REMOVED and PUT_IN of session_trace.py)
 * @param {{ flagged: TraceFlagged, slug: string, id: string }} props
 */
function FlaggedBox({ flagged, slug, id }) {
  /** @type {[number, string, string, string][]} */
  const all = [
    [
      flagged.injection,
      "read that looks like planted instructions",
      "reads that look like planted instructions",
      PLANTED_QUERY,
    ],
    [
      flagged.outside_sandbox,
      "call acted outside the sandbox, through Anthropic",
      "calls acted outside the sandbox, through Anthropic",
      '"outside sandbox"',
    ],
    [
      flagged.secrets,
      "call of Claude's file tools on a file of secrets",
      "calls of Claude's file tools on files of secrets",
      '"secrets file"',
    ],
    [
      flagged.removed,
      "entry taken out of the transcript after the launcher copied it",
      "entries taken out of the transcript after the launcher copied it",
      '"removed from the transcript"',
    ],
    [
      flagged.put_in,
      "entry put in the transcript after the launcher copied it",
      "entries put in the transcript after the launcher copied it",
      '"put in the transcript later"',
    ],
  ];
  const said = all.filter(([number]) => number > 0);
  if (!said.length) return null;
  return h(
    "div",
    { class: "alert alert--serious", role: "note" },
    h("p", { class: "alert__title" }, h("span", { "aria-hidden": "true" }, "! "), "flagged"),
    h(
      "ul",
      { class: "alert__list" },
      said.map(([number, one, many, query]) =>
        h(
          "li",
          null,
          h(
            "a",
            { class: "link", href: link.conversation(slug, id, query, "events") },
            `${fmt.count(number)} ${number === 1 ? one : many}`,
          ),
        ),
      ),
    ),
  );
}

/**
 * The figures of a trace, each leading to what makes it up: the turns,
 * the calls that failed or what the tools took, the events that went
 * wrong or all of them, the timeline
 * @param {{ slug: string, id: string, trace: TraceRead, embedded: boolean }} props
 */
function FigureStats({ slug, id, trace, embedded }) {
  const { figures, tally } = trace;
  /**
   * @param {string | undefined} q
   * @param {string} tab
   */
  const to = (q, tab) => link.conversation(slug, id, q, tab);
  const turns = to(undefined, "turns");
  const span =
    fmt.isNumber(figures.first) && fmt.isNumber(figures.last) ? figures.last - figures.first : null;
  const outside = Object.values(figures.from_outside).reduce((sum, number) => sum + number, 0);
  return h(Stats, {
    label: "What the conversation came to",
    items: [
      {
        label: "prompts",
        value: fmt.count(figures.prompts),
        detail: outside ? `${fmt.count(outside)} from outside` : null,
        href: turns,
        title: "Its turns",
      },
      ...spentItems(figures, {
        calls: figures.failed
          ? [to("is:call is:wrong", "events"), "The calls that failed, in the events"]
          : [to(undefined, "tools"), "What its tools took"],
        tokens: [turns, "What each turn's steps read, over its turns"],
        cost: [turns, "What each turn cost"],
      }),
      {
        label: "events",
        value: fmt.count(trace.events),
        detail: tally.wrong ? `${fmt.count(tally.wrong)} wrong` : null,
        tone: tally.wrong ? "serious" : null,
        href: tally.wrong ? to("is:wrong", "events") : to(undefined, "events"),
        title: tally.wrong ? "The events that went wrong" : "Its events",
      },
      embedded
        ? null
        : {
            label: "span",
            value: fmt.duration(span),
            detail: fmt.isNumber(figures.first) ? `from ${fmt.when(figures.first)}` : null,
            href: to(undefined, "timeline"),
            title: "Its timeline",
          },
    ],
  });
}

/**
 * What the tokens of a conversation are said with under their sum: those
 * written, and the share of those read that came from the cache
 * @param {Figures["tokens"]} tokens
 */
export function tokensDetail(tokens) {
  const out = `${fmt.tokens(tokens.out)} out`;
  return tokens.in > 0 ? `${out}, ${fmt.percent((tokens.cached / tokens.in) * 100)} cached` : out;
}

/**
 * What a conversation's calls and steps came to, as its figures say,
 * those of its trace or those a list has, each leading where leads says
 * with what its link says, none where it says nothing
 * @param {Pick<Figures, "calls" | "failed" | "refused" | "tokens" | "cost">} figures
 * @param {Partial<Record<"calls" | "tokens" | "cost", [string, string]>>} [leads]
 * @returns {Stat[]}
 */
function spentItems(figures, leads = {}) {
  const tokens = figures.tokens;
  /** @param {"calls" | "tokens" | "cost"} which */
  const lead = (which) => {
    const to = leads[which];
    return to ? { href: to[0], title: to[1] } : {};
  };
  return [
    {
      ...lead("calls"),
      label: "calls",
      value: fmt.count(figures.calls),
      detail:
        figures.failed || figures.refused
          ? `${fmt.count(figures.failed)} failed, ${fmt.count(figures.refused)} refused`
          : null,
      tone: /** @type {Tone | null} */ (figures.failed ? "warning" : null),
    },
    {
      ...lead("tokens"),
      label: "tokens",
      value: fmt.tokens(tokens.out + tokens.in),
      detail: tokensDetail(tokens),
    },
    {
      ...lead("cost"),
      label: "cost",
      value: fmt.cost(figures.cost),
      detail: fmt.isNumber(tokens.steps) ? fmt.plural(tokens.steps, "step") : null,
    },
  ];
}

/** @param {Destination} one */
const destinationName = (one) => one.name || one.address || "?";

/** @param {{ one: Destination }} props */
function DestinationNotes({ one }) {
  return h(
    "span",
    { class: "tags" },
    one.denied ? h(Tag, { tone: "critical" }, `${fmt.count(one.denied)} denied`) : null,
    one.refused ? h(Tag, { tone: "critical" }, `${fmt.count(one.refused)} refused`) : null,
    one.unanswered ? h(Tag, { tone: "critical" }, `${fmt.count(one.unanswered)} no answer`) : null,
    one.flagged ? h(Tag, { tone: "serious" }, "flagged") : null,
    one.new ? h(Tag, { tone: "warning" }, "new") : null,
    one.inbound ? h(Tag, null, "inbound") : null,
  );
}

/**
 * All a destination holds, as its row opens: its name and address whole,
 * and when it was first and last reached
 * @param {{ one: Destination }} props
 */
function DestinationDetail({ one }) {
  const notes =
    one.denied || one.refused || one.unanswered || one.flagged || one.new || one.inbound;
  return h(Facts, {
    rows: [
      ["name", one.name || fmt.NONE],
      ["address", one.address || "none, a request to the egress proxy"],
      ["by", `${one.protocol}${one.port === null ? "" : `, port ${one.port}`}`],
      ["seen", `${fmt.fullTime(one.first)} to ${fmt.fullTime(one.last)}`],
      ["traffic", `${fmt.bytes(one.bytes_out)} sent, ${fmt.bytes(one.bytes_in)} received`],
      one.traffic ? ["over time", h(TrafficSaid, { traffic: one.traffic })] : null,
      notes ? ["notes", h(DestinationNotes, { one })] : null,
    ],
  });
}

// The file a host is allowed in, of the checkout the launcher runs from,
// and what makes the egress proxy read it again
const ALLOWLIST = "docker/allowed-domains.txt";
const RELOAD = "claude-airlock --net-reload";

/**
 * Of the requests the egress proxy denied, the hosts adding to its
 * allowlist would let through, with a button that copies them a line
 * each, and how many it would not
 * @param {{ network: NetworkTally }} props
 */
export function AllowHint({ network }) {
  const { allowable, unlistable } = network;
  if (!allowable.length && !unlistable) return null;
  const other = unlistable
    ? `${fmt.plural(unlistable, "request")} denied that it would not let through: to another port, or to an address`
    : null;
  return h(
    "div",
    { class: "alert alert--serious allow", role: "note" },
    h(
      "p",
      { class: "alert__title" },
      h("span", { "aria-hidden": "true" }, "! "),
      allowable.length
        ? `denied by the egress proxy, ${fmt.plural(allowable.length, "host")} its allowlist would let through`
        : "denied by the egress proxy",
    ),
    allowable.length
      ? [
          h(
            "div",
            { class: "allow__hosts" },
            h("pre", { class: "allow__list" }, allowable.join("\n")),
            h(CopyButton, {
              text: `${allowable.join("\n")}\n`,
              label: "Copy the hosts, a line each",
            }),
          ),
          h(
            "p",
            { class: "allow__how" },
            "add those you trust to ",
            h("code", null, ALLOWLIST),
            " of the claude-airlock checkout, a leading dot for the names under one too, then",
          ),
          h(ShellCommand, { text: RELOAD }),
        ]
      : null,
    other ? h("p", { class: "allow__how" }, other) : null,
  );
}

/** @param {{ trace: TraceRead, live: boolean }} props */
function NetworkTab({ trace, live }) {
  const { network, dns } = trace.tally;
  const filtered = filteredRun(trace.id, live);
  if (!network.connections && !dns.lookups) {
    if (filtered) {
      return h(Empty, {
        text: "no request through the egress proxy yet",
        hint: `they show as its trace is read again${captureLater(filtered)}`,
      });
    }
    return live
      ? h(Empty, { text: `the connections show ${ONCE_OVER}`, hint: IN_SIDECARS })
      : h(Empty, {
          text: "no connection recorded",
          hint: "connections are recorded with CLAUDE_AIRLOCK_NET_LOG=1",
        });
  }
  // Of what it opened, those not made: refused, or never answered
  const failed = network.refused + network.unanswered;
  const failedSaid =
    [
      network.refused ? `${fmt.count(network.refused)} refused` : null,
      network.unanswered ? `${fmt.count(network.unanswered)} no answer` : null,
    ]
      .filter(Boolean)
      .join(", ") || "refused or no answer";
  return [
    filtered
      ? h(
          "p",
          { class: "text-quiet" },
          `its requests through the egress proxy so far${captureLater(filtered)}`,
        )
      : null,
    h(Stats, {
      items: [
        {
          label: "connections",
          value: fmt.count(network.connections),
          detail: `to ${fmt.count(network.destinations)}`,
        },
        {
          label: "denied",
          value: fmt.count(network.denied),
          tone: network.denied ? "critical" : null,
        },
        {
          label: "failed",
          value: fmt.count(failed),
          detail: failedSaid,
          tone: failed ? "critical" : null,
        },
        {
          label: "new hosts",
          value: fmt.count(network.new),
          detail: "not seen before",
          tone: network.new ? "warning" : null,
        },
        {
          label: "sent",
          value: fmt.bytes(network.bytes_out),
          detail: `${fmt.bytes(network.bytes_in)} recv`,
        },
        {
          label: "dns",
          value: fmt.count(dns.lookups),
          detail: dns.failed
            ? `${fmt.count(dns.failed)} failed of ${fmt.count(dns.names)} names`
            : `${fmt.count(dns.names)} names`,
          tone: dns.failed ? "warning" : null,
        },
      ],
    }),
    h(AllowHint, { network }),
    dataTable({
      caption: "Where the session connected",
      rows: network.listed,
      sortBy: "traffic",
      rowKey: (one) => `${one.protocol} ${one.name} ${one.address} ${one.port}`,
      columns: [
        {
          id: "name",
          label: "destination",
          text: true,
          data: true,
          className: "cell-title",
          sort: (one) => destinationName(one).toLowerCase(),
          cell: (one) =>
            h(
              "span",
              { class: "cell-name", title: [one.name, one.address].filter(Boolean).join(" ") },
              destinationName(one),
              one.name && one.address
                ? h("span", { class: "text-quiet" }, ` ${one.address}`)
                : null,
            ),
        },
        { id: "port", label: "port", numeric: true, cell: (one) => one.port ?? fmt.NONE },
        { id: "protocol", label: "proto", text: true, data: true, cell: (one) => one.protocol },
        { id: "count", label: "conns", numeric: true, cell: (one) => fmt.count(one.count) },
        {
          id: "traffic",
          label: "sent",
          numeric: true,
          sort: (one) => one.bytes_out,
          cell: (one) => fmt.bytes(one.bytes_out),
        },
        {
          id: "in",
          label: "recv",
          numeric: true,
          sort: (one) => one.bytes_in,
          cell: (one) => fmt.bytes(one.bytes_in),
        },
        // Of a trace read before its traffic was drawn, none
        ...(network.listed.some((one) => one.traffic)
          ? [
              {
                id: "over",
                label: "over time",
                sortable: false,
                className: "col-spark",
                cell: (/** @type {Destination} */ one) => h(Sparkline, { traffic: one.traffic }),
              },
            ]
          : []),
        {
          id: "state",
          label: "notes",
          sortable: false,
          cell: (one) => h(DestinationNotes, { one }),
        },
        {
          id: "last",
          label: "last",
          data: true,
          sort: (one) => one.last,
          cell: (one) => fmt.time(one.last),
        },
      ],
      rowClass: (one) => wrongRow(placeGravity(one)),
      detail: (one) => h(DestinationDetail, { one }),
      empty: "no connection",
      compact: true,
    }),
    h(Unlisted, { all: network.destinations, listed: network.listed, one: "destination" }),
  ];
}

/**
 * The titles of the boxes whose whole list the reader opened: kept as
 * the tabs are drawn again, read as a box is made
 * @typedef {Set<string>} Opened
 */

/**
 * A box of a list, the largest first. all: how many there are, of a list
 * the API gives cut. wrong: how an item went wrong, where it did.
 * level: that of its title's heading, 3 unless within a box of level 3.
 * @param {{ title: string, items: readonly (NamedCount & Pick<RankedItem, "wrong">)[], opened: Opened, all?: number, tone?: Tone, empty: string, most?: number, level?: 3 | 4 }} props
 */
function ListBox({ title, items, opened, all, tone, empty, most = 12, level = 3 }) {
  return h(
    "section",
    { class: "box" },
    h(
      `h${level}`,
      { class: "box__title" },
      title,
      items.length ? h("span", { class: "box__count" }, listedCount(items.length, all)) : null,
    ),
    items.length
      ? h(RankedBars, {
          items: items.map((item) => ({ name: item.name, value: item.count, wrong: item.wrong })),
          label: title,
          tone,
          most,
          all,
          open: opened.has(title),
          onOpen: (open) => (open ? opened.add(title) : opened.delete(title)),
        })
      : h("p", { class: "text-quiet" }, empty),
  );
}

/**
 * Names and their counts, the most first
 * @param {Record<string, number>} counts
 * @returns {NamedCount[]}
 */
const ranked = (counts) =>
  Object.entries(counts)
    .map(([name, count]) => ({ name, count }))
    .sort((left, right) => right.count - left.count);

/**
 * Names and their counts, those outside the project marked as a row
 * written outside it is
 * @param {readonly OutsideCount[]} items
 */
const outsideMarked = (items) =>
  items.map(({ name, count, outside }) => ({
    name,
    count,
    wrong: outside ? { gravity: /** @type {const} */ ("warning"), tag: "outside" } : undefined,
  }));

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
 * What the tools took: the time of each tool's calls, a row each leading
 * to its events, the slowest calls of all, and the programs run. level:
 * that of the titles of its boxes.
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, opened: Opened, level: 3 | 4 }} props
 */
function ToolsTab({ slug, id, trace, live, opened, level }) {
  const { tally, timed } = trace;
  // Of a session whose programs show as it runs, none so far
  const yet = programsLive(trace.id, live);
  const longest = Math.max(0, ...timed.tools.map((one) => one.seconds));
  return h(
    "div",
    { class: "tools-grid" },
    h(
      "section",
      { class: "box tools-time" },
      h(
        `h${level}`,
        { class: "box__title" },
        "time by tool",
        timed.tools.length
          ? h("span", { class: "box__count" }, listedCount(timed.tools.length, timed.counted.tools))
          : null,
      ),
      firstRows(
        {
          caption: "The time each tool's calls took",
          rows: timed.tools,
          rowKey: (one) => one.tool,
          sortBy: "seconds",
          columns: toolColumns(longest),
          rowHref: (one) => link.conversation(slug, id, `what:${one.what}`, "events"),
          rowClass: (one) => wrongRow(one.failed ? "critical" : null),
          empty: "no tool was called",
          compact: true,
        },
        FIRST_ROWS,
      ),
    ),
    h(
      "section",
      { class: "box" },
      h(`h${level}`, { class: "box__title" }, "slowest calls"),
      timed.slowest.length
        ? h(SlowestCalls, { calls: timed.slowest, slug, id })
        : h("p", { class: "text-quiet" }, "no call took any time"),
    ),
    h(ListBox, {
      title: "programs run",
      items: tally.programs,
      opened,
      all: tally.counted.programs.all,
      empty: yet ? "none yet" : "none recorded (CLAUDE_AIRLOCK_PROC_LOG)",
      most: FIRST_ROWS,
      level,
    }),
  );
}

/**
 * What the sandbox reached past the work it was given: the files of
 * secrets its processes opened, the sockets it waited on, and its uses of
 * the doors out of it
 * @param {{ trace: TraceRead, live: boolean, opened: Opened }} props
 */
function AccessTab({ trace, live, opened }) {
  const { tally } = trace;
  const { counted, doors } = tally;
  const yet = programsLive(trace.id, live);
  return h(
    "div",
    { class: "boxes" },
    h(ListBox, {
      title: "files of secrets opened",
      items: tally.secrets,
      opened,
      all: counted.secrets.all,
      tone: "critical",
      empty: yet ? "none yet" : "none",
    }),
    h(ListBox, {
      title: "listening",
      items: tally.listening,
      opened,
      all: counted.listening.all,
      empty: yet ? "nothing yet" : "nothing listened",
    }),
    h(ListBox, {
      title: "doors out of the sandbox",
      items: Object.entries(doors.uses).map(([name, count]) => ({ name, count })),
      opened,
      tone: "warning",
      empty: doors.denied
        ? `${fmt.count(doors.denied)} denied`
        : "no use of the SSH agent or the Docker socket",
    }),
  );
}

/**
 * What the API is asked for a query of the commands, see CommandQuery of
 * queries.py
 * @param {string} text
 * @returns {Query}
 */
function commandsAsked(text) {
  const { terms, against, free } = parseQuery(text, COMMAND_KEYS);
  return {
    is: (terms.is ?? []).slice(0, MOST_NAMES),
    not_is: (against.is ?? []).slice(0, MOST_NAMES),
    q: free.slice(0, MOST_TEXTS),
  };
}

/**
 * A command line as a shell takes it: an argument quoted where it holds
 * what the shell reads
 * @param {readonly string[]} argv
 */
const commandLine = (argv) =>
  argv
    .map((arg) => (/^[\w@%+=:,./-]+$/.test(arg) ? arg : `'${arg.replace(/'/g, "'\\''")}'`))
    .join(" ");

/**
 * The tone of the gravest flag of a command, none for one without
 * @param {Command} one
 * @returns {Gravity | null}
 */
function gravestFlag(one) {
  const tones = (one.git?.flags ?? []).map(({ flag }) => FLAG_TONES[flag]);
  if (!tones.length) return null;
  return GRAVEST_FIRST.find((each) => tones.includes(each)) ?? "serious";
}

/**
 * How many flags a command has, in the tone of the gravest: which and
 * why are for its row opened (see CommandDetail)
 * @param {{ one: Command }} props
 */
function CommandFlags({ one }) {
  const flags = one.git?.flags ?? [];
  const tone = gravestFlag(one);
  if (!tone) return null;
  return h(
    Tag,
    { tone, title: flags.map(({ flag }) => flag).join(", ") },
    fmt.plural(flags.length, "flag"),
  );
}

/**
 * What a git or gh command does, as its command line says: its operation,
 * gh's group and action, or its program alone where it names none
 * @param {NonNullable<Command["git"]>} git
 */
const gitDoes = (git) => (git.tool === "gh" ? `gh ${git.op}`.trim() : git.op || git.tool);

/**
 * What a command is of git or gh: what it does, a mark where it reaches a
 * remote, and its flags. Nothing of another program.
 * @param {{ one: Command }} props
 */
function GitCell({ one }) {
  const git = one.git;
  if (!git) return null;
  const does = gitDoes(git);
  const remote = git.remote || "its remote";
  return h(
    "span",
    { class: "cell-line" },
    h(
      "span",
      { class: "cell-name", title: git.reaches ? `${does}, reaches ${remote}` : does },
      does,
    ),
    git.reaches ? h(Tag, { title: `reaches ${remote}` }, "remote") : null,
    h(CommandFlags, { one }),
  );
}

/**
 * Where a command and what it started connected: the first few named,
 * how many others after them, all those listed in its title
 * @param {{ one: Command }} props
 */
function PlacesReached({ one }) {
  const names = one.reached.map(destinationName);
  if (!names.length) return h("span", { class: "text-quiet" }, fmt.NONE);
  const others = names.length - MOST_PLACES_NAMED + one.more_reached;
  const title =
    names.join(", ") + (one.more_reached ? `, and ${fmt.count(one.more_reached)} more` : "");
  return h(
    "span",
    { class: "cell-line", title },
    h("span", { class: "cell-name" }, names.slice(0, MOST_PLACES_NAMED).join(", ")),
    others > 0
      ? h(
          "span",
          { class: "cell-more" },
          `+${fmt.count(others)}`,
          h("span", { class: "visually-hidden" }, " more"),
        )
      : null,
  );
}

/**
 * Where a destination is, as one line: its name or address, its port and
 * by what
 * @param {Destination} one
 */
const placeLine = (one) =>
  `${destinationName(one)}${one.port === null ? "" : `:${one.port}`} ${one.protocol}`;

/**
 * The outcome of the call a command ran under, a link to that call in the
 * events, which f follows from its row: none for a command that ran under
 * no call
 * @param {{ one: Command, slug: string, id: string }} props
 */
function CommandOutcome({ one, slug, id }) {
  const call = one.call;
  if (!call) return h("span", { class: "text-quiet" }, fmt.NONE);
  return h(
    "a",
    {
      class: cx("link", call.failed && "outcome--failed"),
      href: link.conversation(slug, id, followQuery(call.follow), "events"),
      "data-follow": call.follow,
      title: `The ${call.tool} call it ran under, in the events (f)`,
    },
    outcomeOf(call),
  );
}

/**
 * The output of the call a command ran under, as the events show that
 * call's result: read from its event as the row opens, never kept twice.
 * Of the call, shared by every program it started.
 * @param {{ call: RanUnder, slug: string, id: string, made: number | null }} props
 */
function CallOutput({ call, slug, id, made }) {
  const [read, setRead] = useState(
    /** @type {{ answer: EventAnswer | null, problem: unknown }} */ ({
      answer: null,
      problem: null,
    }),
  );
  useEffect(() => {
    const controller = new AbortController();
    api.event(slug, id, call.i, made, controller.signal).then(
      (answer) => setRead({ answer, problem: null }),
      (problem) => {
        if (!isAbort(problem)) setRead({ answer: null, problem });
      },
    );
    return () => controller.abort();
  }, [slug, id, call.i, made]);
  if (read.problem) return h(ErrorState, { problem: read.problem });
  if (!read.answer) return h(Loading, { label: "reading its output" });
  const { lines, alerts, wrong, more_lines: more, who } = read.answer.event;
  return h(
    "div",
    { class: "call-output" },
    h(Lines, { lines, alerts, wrong, words: [], who }),
    more ? h("p", { class: "ev__more" }, `+${fmt.plural(more, "line")}`) : null,
  );
}

/**
 * Whether a command ended in a way that calls for a look: an exit code
 * other than 0, or a signal
 * @param {Command} one
 */
const endedBadly = (one) => Boolean(one.exit) && one.code !== 0;

/**
 * How long a command's process ran, and how it ended where that went
 * wrong, in red
 * @param {{ one: Command }} props
 */
function CommandRan({ one }) {
  if (!fmt.isNumber(one.ran)) return h("span", { class: "text-quiet" }, fmt.NONE);
  return [
    fmt.gap(one.ran),
    endedBadly(one) ? h("span", { class: "text-critical" }, ` ${one.exit}`) : null,
  ];
}

/**
 * What is said of the call a command ran under, as its row opens: how it
 * ended, how long it took, that its output is the call's, and a link to
 * it in the events
 * @param {{ call: RanUnder | null, slug: string, id: string }} props
 */
function RanUnderSaid({ call, slug, id }) {
  if (!call) {
    return h(
      "span",
      { class: "text-quiet" },
      "no call: it ran while none ran, a hook or what claude started itself",
    );
  }
  const shared =
    call.programs > 1
      ? `, its output shared by the ${fmt.count(call.programs)} programs it ran`
      : "";
  return [
    h(
      "a",
      { class: "link", href: link.conversation(slug, id, followQuery(call.follow), "events") },
      `the ${call.tool} call`,
    ),
    h("span", { class: "text-quiet" }, `, ${outcomeOf(call)}${shared}`),
  ];
}

/**
 * All a command holds, as its row opens: its whole command line, its
 * program where the line names another, where it started and from what,
 * the call it ran under with why it was made, how that ended and its
 * output, each flag with all of why, and every place it reached
 * @param {{ one: Command, slug: string, id: string, made: number | null }} props
 */
function CommandDetail({ one, slug, id, made }) {
  const line = one.argv.length ? commandLine(one.argv) : one.exe || "?";
  const git = one.git;
  const call = one.call;
  return h(Facts, {
    rows: [
      ["command", h("pre", { class: "command-line" }, line)],
      ["ran under", h(RanUnderSaid, { call, slug, id })],
      call?.why ? ["why", h("span", { class: "why" }, call.why)] : null,
      call && fmt.isNumber(call.seconds) ? ["took", fmt.gap(call.seconds)] : null,
      fmt.isNumber(one.ran)
        ? [
            "ran",
            [
              fmt.gap(one.ran),
              one.exit
                ? h("span", { class: endedBadly(one) ? "text-critical" : null }, `, ${one.exit}`)
                : null,
            ],
          ]
        : null,
      call?.done ? ["output", h(CallOutput, { call, slug, id, made })] : null,
      one.exe && one.exe !== one.argv[0] ? ["program", one.exe] : null,
      ["started", fmt.fullTime(one.t)],
      ["dir", one.cwd || fmt.NONE],
      [
        "from",
        one.parent
          ? [one.parent, h("span", { class: "text-quiet" }, ` pid ${one.ppid}`)]
          : one.ppid
            ? `pid ${one.ppid}`
            : fmt.NONE,
      ],
      ["pid", String(one.pid)],
      git
        ? [
            "git",
            [
              gitDoes(git),
              h(
                "span",
                { class: "text-quiet" },
                git.reaches ? ", reaches a remote" : ", works where it is",
              ),
            ],
          ]
        : null,
      git?.remote ? ["remote", git.remote] : null,
      git?.repo && git.repo !== one.cwd ? ["repository", git.repo] : null,
      git?.flags.length
        ? [
            "flags",
            h(
              "ul",
              { class: "facts__list" },
              git.flags.map(({ flag, why }) =>
                h("li", null, h(Tag, { tone: FLAG_TONES[flag] }, flag), " ", why),
              ),
            ),
          ]
        : null,
      one.reached.length
        ? [
            "reached",
            h(
              "ul",
              { class: "facts__list" },
              one.reached.map((place) =>
                h(
                  "li",
                  null,
                  placeLine(place),
                  h("span", { class: "text-quiet" }, `, ${fmt.bytes(place.bytes_out)} sent`),
                  " ",
                  h(DestinationNotes, { one: place }),
                ),
              ),
              one.more_reached
                ? h("li", { class: "text-quiet" }, `and ${fmt.count(one.more_reached)} more`)
                : null,
            ),
          ]
        : null,
      one.reached.length
        ? ["sent", `${fmt.bytes(one.bytes_out)}, ${fmt.bytes(one.bytes_in)} received`]
        : null,
    ],
  });
}

/**
 * The columns of the commands: why the call each ran under was made, as
 * Claude said it, then its outcome, a link to the call in the events of
 * the conversation
 * @param {string} slug
 * @param {string} id
 * @returns {Column<Command>[]}
 */
const commandColumns = (slug, id) => [
  ...COMMAND_COLUMNS.slice(0, 2),
  {
    id: "why",
    label: "why",
    sortable: false,
    className: "cell-why",
    cell: (one) => {
      const why = one.call?.why;
      if (!why) return h("span", { class: "text-quiet" }, fmt.NONE);
      return h("span", { class: "cell-name why", title: why }, why);
    },
  },
  {
    id: "outcome",
    label: "outcome",
    data: true,
    sortable: false,
    cell: (one) => h(CommandOutcome, { one, slug, id }),
  },
  {
    id: "took",
    label: "took",
    numeric: true,
    sortable: false,
    cell: (one) => (fmt.isNumber(one.call?.seconds) ? fmt.gap(one.call.seconds) : fmt.NONE),
  },
  ...COMMAND_COLUMNS.slice(2),
];

/** @type {Column<Command>[]} */
const COMMAND_COLUMNS = [
  { id: "when", label: "when", data: true, cell: (one) => fmt.time(one.t) },
  {
    id: "command",
    label: "command",
    text: true,
    data: true,
    className: "cell-title",
    cell: (one) => {
      const line = one.argv.length ? commandLine(one.argv) : one.exe || "?";
      const title = one.exe && one.exe !== one.argv[0] ? `${one.exe}\n${line}` : line;
      return h("span", { class: "cell-name", title }, line);
    },
  },
  {
    id: "flags",
    label: "git",
    data: true,
    sortable: false,
    cell: (one) => h(GitCell, { one }),
  },
  {
    id: "cwd",
    label: "dir",
    text: true,
    data: true,
    className: "cell-path",
    cell: (one) => h("span", { class: "cell-name", title: one.cwd }, one.cwd || fmt.NONE),
  },
  {
    id: "parent",
    label: "from",
    data: true,
    sortable: false,
    cell: (one) => h("span", { class: "text-quiet" }, one.parent || fmt.NONE),
  },
  {
    id: "reached",
    label: "reached",
    data: true,
    sortable: false,
    cell: (one) => h(PlacesReached, { one }),
  },
  {
    id: "sent",
    label: "sent",
    numeric: true,
    cell: (one) => (one.reached.length ? fmt.bytes(one.bytes_out) : fmt.NONE),
  },
  {
    id: "ran",
    label: "ran",
    numeric: true,
    cell: (one) => h(CommandRan, { one }),
  },
];

/**
 * How many times a trace was read again since a tab was drawn, for what
 * the tab read of it to be read again with it
 * @param {number} made
 */
function useReadsSince(made) {
  const seen = useRef({ made, count: 0 });
  if (seen.current.made !== made) seen.current = { made, count: seen.current.count + 1 };
  return seen.current.count;
}

/**
 * The programs the sandbox started, a page at a time: each with its
 * command line, the directory it started in, the program that started
 * it, where it connected, and of git and gh what calls for a look
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean }} props
 */
function CommandsTab({ slug, id, trace, live }) {
  const filter = useFilter("", { delay: TYPING_MS, kept: false });
  const [said, setSaid] = useState(
    /** @type {{ answer: CommandsPage, shown: number } | null} */ (null),
  );
  const reloads = useReadsSince(trace.made);
  const { commands } = trace;
  if (!commands.all)
    return programsLive(trace.id, live)
      ? h(Empty, { text: "no command yet", hint: "they show as its trace is read again" })
      : h(Empty, {
          text: "no command recorded",
          hint: "the programs a session starts are recorded with CLAUDE_AIRLOCK_PROC_LOG=1",
        });
  return [
    h(
      "div",
      { class: "toolbar" },
      h(Presets, {
        items: COMMAND_PRESETS.map(({ count, ...preset }) => ({
          ...preset,
          count: count(commands),
        })),
        filter,
        known: COMMAND_KEYS,
        label: "Show commands",
      }),
      h(FilterInput, {
        filter,
        placeholder: "is:git is:flagged is:failed is:reached -is:git words",
        label:
          "Filter the commands: is:git, flagged, out, rewrite, trust or reached, a minus for the opposite, and words of the command line or its directory",
      }),
      h(
        "div",
        { class: "toolbar__end" },
        h(
          "span",
          { class: "log-status", role: "status" },
          said ? shownOf(said.shown, said.answer.total, said.answer.all, "command") : null,
        ),
      ),
    ),
    pagedTable({
      read: (asked, signal) => api.commands(slug, id, asked, signal),
      ask: commandsAsked(filter.text),
      rowsOf: (page) => page.commands,
      rowKey: (one) => String(one.i),
      page: COMMANDS_PAGE,
      reloads,
      caption: "The programs the sandbox started",
      sortBy: "when",
      descending: false,
      columns: commandColumns(slug, id),
      rowClass: (one) => wrongRow(gravestFlag(one)),
      detail: (one) => h(CommandDetail, { one, slug, id, made: said?.answer.made ?? null }),
      empty: "no command matches",
      compact: true,
      onAnswer: (page, shown) => setSaid({ answer: page, shown }),
    }),
    commands.kept < commands.all
      ? h(
          "p",
          { class: "unlisted" },
          `the first ${fmt.count(commands.kept)} are listed, ${fmt.count(commands.all - commands.kept)} after them are not`,
        )
      : null,
  ];
}

/**
 * The files the conversation changed, each opening on the calls that did
 * and what they changed, then those written outside the project, the
 * files it read and the searches it made, those outside the project
 * first, and the pages it fetched
 * @param {{ slug: string, id: string, trace: TraceRead, opened: Opened }} props
 */
function FilesTab({ slug, id, trace, opened }) {
  const { figures } = trace;
  const { counted } = figures;
  const outside = figures.written_outside;
  return [
    h(ChangesTable, { slug, id, trace }),
    h(
      "div",
      { class: "boxes boxes--wide files-boxes" },
      h(
        "section",
        { class: "box" },
        h(
          "h3",
          { class: "box__title" },
          "written outside the project",
          outside.length
            ? h(
                "span",
                { class: "box__count" },
                listedCount(outside.length, counted.written_outside.all),
              )
            : null,
        ),
        outside.length
          ? h(
              "ul",
              { class: "plain" },
              outside.map((name) => h("li", null, name)),
            )
          : h("p", { class: "text-quiet" }, "nothing"),
        h(Unlisted, { all: counted.written_outside.all, listed: outside }),
      ),
      h(ListBox, {
        title: "files read",
        items: outsideMarked(figures.read),
        opened,
        all: counted.read.all,
        empty: "no file was read with Read",
        most: MOST_FILES,
      }),
      h(ListBox, {
        title: "searched, with Grep and Glob",
        items: outsideMarked(figures.searched),
        opened,
        all: counted.searched.all,
        empty: "no search",
        most: MOST_FILES,
      }),
      h(ListBox, {
        title: "pages fetched, by host",
        items: figures.pages,
        opened,
        all: counted.pages.all,
        empty: "no page was fetched",
        most: MOST_FILES,
      }),
    ),
  ];
}

/**
 * The health of a running session, as the stream says it, drawn no more
 * often than the page of the session draws it
 * @param {{ id: string }} props
 */
function LiveHealth({ id }) {
  const run = runningOf(id);
  const points = useLiveHealth(run);
  if (!run)
    return h(Empty, {
      text: `the health shows ${ONCE_OVER}`,
      hint: "the page of its session draws it as it runs",
    });
  return [
    h(
      "p",
      { class: "text-quiet" },
      `${samplesSaid(points.length)}, the whole of its health shows ${ONCE_OVER}`,
    ),
    h(HealthBoard, { points, empty: healthMissing(run) }),
  ];
}

/** @param {{ trace: TraceRead, live: boolean }} props */
function HealthTab({ trace, live }) {
  const health = trace.tally.health;
  if (!health.samples) {
    return live
      ? h(LiveHealth, { id: trace.id })
      : h(Empty, {
          text: "no health recorded",
          hint: "memory, CPU and processes are recorded with CLAUDE_AIRLOCK_PROC_LOG=1",
        });
  }
  const drawn =
    health.points.length < health.samples ? `, ${fmt.count(health.points.length)} drawn` : "";
  return [
    health.out_of_memory
      ? h(
          "div",
          { class: "alert alert--critical", role: "note" },
          h(
            "p",
            { class: "alert__title" },
            h("span", { "aria-hidden": "true" }, "! "),
            `${fmt.plural(health.out_of_memory, "process", "processes")} ended for want of memory`,
          ),
        )
      : null,
    h("p", { class: "text-quiet" }, `${fmt.plural(health.samples, "sample")}${drawn}`),
    h(HealthBoard, { points: health.points }),
  ];
}

/**
 * The runs a conversation was written in, each a link to its page
 * @param {{ runs: readonly RunRef[] }} props
 */
function WrittenIn({ runs }) {
  if (!runs.length) return h("span", { class: "text-quiet" }, "no session of airlock noted it");
  return h(
    "ul",
    { class: "facts__list" },
    runs.map((run) =>
      h(
        "li",
        { key: run.id },
        h(Status, { name: run.status, live: false, short: true }),
        " ",
        h("a", { class: "link", href: link.run(run.id) }, run.container),
        h("span", { class: "text-quiet" }, ` ${fmt.when(run.start)}`),
      ),
    ),
  );
}

/**
 * Where a conversation was written and is kept, and the commands that
 * show its trace in a terminal, followed while live
 * @param {{ trace: TraceRead, project: ProjectRef, records: readonly RecordShelf[], runs: readonly RunRef[], slug: string, live: boolean }} props
 */
function RecordTab({ trace, project, records, runs, slug, live }) {
  const { tally } = trace;
  const who = Object.entries(tally.who)
    .map(([name, number]) => `${name} ${fmt.count(number)}`)
    .join("  ");
  return [
    h(Facts, {
      rows: [
        ["conversation", trace.id],
        ["trace read", fmt.fullTime(trace.made)],
        tally.first
          ? ["events", `${fmt.fullTime(tally.first)} to ${fmt.fullTime(tally.last)}`]
          : null,
        ["by whom", who || fmt.NONE],
        ["written in", h(WrittenIn, { runs })],
        [
          live ? "followed in a terminal" : "in a terminal",
          h(ShellCommand, { text: traceCommand(project.path, trace.id, live ? " --follow" : "") }),
        ],
        [
          "as JSON Lines",
          h(ShellCommand, { text: traceCommand(project.path, trace.id, " --json") }),
        ],
      ],
    }),
    h("p", { class: "ev__label" }, "where it is kept, on the host"),
    h(RecordShelves, { shelves: records, slug }),
    h("p", { class: "ev__label" }, "header, as --trace writes it"),
    h(
      "pre",
      { class: "code-block", tabIndex: 0, role: "region", "aria-label": "The header of the trace" },
      trace.header.join("\n"),
    ),
  ];
}

/**
 * How long a subagent ran, from its first event to the end of its last,
 * none where it has no time
 * @param {TraceAgent} one
 */
const agentSpan = (one) =>
  fmt.isNumber(one.first) && fmt.isNumber(one.last) ? one.last - one.first : null;

/**
 * The number of a subagent, which its link says (a3), for the subagents
 * to sort by it and not as text
 * @param {TraceAgent} one
 */
const agentNumber = (one) => Number(one.link.slice(1)) || 0;

/**
 * The link of a subagent, in its tint, to all it did in the events
 * @param {{ one: TraceAgent, slug: string, id: string }} props
 */
function AgentLink({ one, slug, id }) {
  return h(
    "a",
    {
      class: cx("link", "agent-link", fmt.agentTint(one.link)),
      href: link.conversation(slug, id, followQuery(one.link), "events"),
      title: `All it did, in the events: ${followQuery(one.link)}`,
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
              "a",
              {
                class: "link",
                href: link.conversation(slug, id, followQuery(one.call), "events"),
                title: `The call that started it, in the events: ${followQuery(one.call)}`,
              },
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
    sort: agentNumber,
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
 * The subagents of a conversation, a row each in the order of their
 * numbers, which opens on all it holds and leads to all it did in the
 * events
 * @param {{ slug: string, id: string, trace: TraceRead }} props
 */
function AgentsTab({ slug, id, trace }) {
  return firstRows(
    {
      caption: "Subagents",
      rows: trace.agents,
      rowKey: (one) => one.link,
      sortBy: "agent",
      descending: false,
      columns: AGENT_COLUMNS,
      rowHref: (one) => link.conversation(slug, id, followQuery(one.link), "events"),
      rowClass: (one) => wrongRow(one.failed ? "critical" : null),
      detail: (one) => h(AgentDetail, { one, slug, id }),
      empty: "no subagent",
      compact: true,
    },
    FIRST_ROWS,
  );
}

/**
 * What the card of a tab says of its panel, and in what tone
 * @typedef {{ count?: number | null, detail: string, tone?: Tone | null }} Card
 */

/**
 * The card of the access tab: the gravest of what it lists, files of
 * secrets opened first, then the doors denied and used, then the sockets
 * waited on
 * @param {TraceRead["tally"]} tally
 * @returns {Card}
 */
function accessCard(tally) {
  const secrets = tally.counted.secrets.count;
  const { uses, denied } = tally.doors;
  const used = Object.values(uses).reduce((sum, number) => sum + number, 0);
  const listening = tally.counted.listening.all;
  if (secrets) return { detail: `${fmt.plural(secrets, "secret")} opened`, tone: "critical" };
  if (denied)
    return {
      detail: `${fmt.count(denied)} door ${denied === 1 ? "use" : "uses"} denied`,
      tone: "critical",
    };
  if (used) {
    const doors = ranked(uses)
      .map(({ name, count }) => `${name} ${fmt.count(count)}`)
      .join(", ");
    return { detail: doors, tone: "warning" };
  }
  if (listening) return { detail: `listened on ${fmt.count(listening)}` };
  return { detail: "nothing past its work" };
}

// The tabs of a conversation, in their order, in three groups: what
// happened (its overview, its events and the commands it ran), what
// Claude was told and what it touched, and the sandbox it ran in and
// where it is kept. Its overview first, open at first.
const TABS = /** @type {const} */ ([
  { id: "overview", label: "overview" },
  { id: "events", label: "events" },
  { id: "commands", label: "commands" },
  { id: "context", label: "context", opensGroup: true },
  { id: "files", label: "files" },
  { id: "network", label: "net" },
  { id: "access", label: "access" },
  { id: "health", label: "health", opensGroup: true },
  { id: "record", label: "record" },
]);

// The parts of its overview, one above another, each in a box that
// folds: what went wrong, where its time went, its turns, its subagents
// and what its tools took
const SECTIONS = /** @type {const} */ ([
  { id: "wrong", label: "went wrong" },
  { id: "timeline", label: "timeline" },
  { id: "turns", label: "turns" },
  { id: "agents", label: "agents" },
  { id: "tools", label: "tools" },
]);

/** @typedef {(typeof TABS)[number]["id"]} TabId */
/** @typedef {(typeof SECTIONS)[number]["id"]} SectionId */
/** @typedef {TabId | SectionId} PartId */

/**
 * The sections a conversation has: what went wrong, its turns and its
 * subagents where it has any
 * @param {{ wrong: boolean, turns: boolean, agents: boolean }} has
 */
const sectionsOf = (has) =>
  SECTIONS.filter((one) =>
    one.id === "wrong" || one.id === "turns" || one.id === "agents" ? has[one.id] : true,
  );

// Where the sections the reader folded are kept, by their ids, as the
// theme is: on every conversation's page after
const FOLDED_KEY = "airlock-folded-sections";
// The rows a section's table shows at first, and the programs run its
// tools box lists
const FIRST_ROWS = 5;

// How long a section a link goes to is held at the top as what is above
// it is read, and what the reader does that lets it go
const HOLD_MS = 4000;
const READER_MOVES = /** @type {const} */ (["wheel", "touchstart", "keydown", "pointerdown"]);

/** The sections the reader folded */
const foldedSections = () => new Set((kept(FOLDED_KEY) ?? "").split(",").filter(Boolean));

/**
 * Keep a section folded, or open, on the pages after
 * @param {string} id
 * @param {boolean} folded
 */
function keepFolded(id, folded) {
  const now = foldedSections();
  if (folded) now.add(id);
  else now.delete(id);
  keep(FOLDED_KEY, now.size ? [...now].join(",") : null);
}

/**
 * A section as it is shown: its title, what its card says and its body
 * @typedef {{ id: SectionId, label: string, render: () => ComponentChildren } & Card} SectionItem
 */

/**
 * What the title of a section says after its name, as the card of a tab
 * does: how many it holds and a line of what, in its tone
 * @param {{ card: Card }} props
 */
function CardSaid({ card }) {
  return [
    fmt.isNumber(card.count) ? fmt.count(card.count) : null,
    card.detail
      ? h(
          "span",
          { class: cx("panel__detail", card.tone && `panel__detail--${card.tone}`) },
          card.detail,
        )
      : null,
  ];
}

/**
 * The sections of a conversation's overview, one above another, each a
 * box under a title that says what it holds and folds it, as the reader
 * last left it. A link that names one (tab=turns) goes to it, open.
 * @param {{ items: readonly SectionItem[], tab: string }} props
 */
function Sections({ items, tab }) {
  const [folded] = useState(foldedSections);
  useEffect(() => {
    const box = items.some((one) => one.id === tab) && document.getElementById(sectionId(tab));
    if (!box) return undefined;
    showInPanel(box);
    // What is above it is read after it: brought back to the top each
    // time that changes how high they are, until the reader moves or a
    // few seconds pass
    const held = new ResizeObserver(() => showInPanel(box));
    if (box.parentElement) held.observe(box.parentElement);
    const stop = () => {
      held.disconnect();
      clearTimeout(timer);
      for (const kind of READER_MOVES) window.removeEventListener(kind, stop);
    };
    const timer = setTimeout(stop, HOLD_MS);
    for (const kind of READER_MOVES) window.addEventListener(kind, stop, { passive: true });
    return stop;
  }, []);
  return h(
    "div",
    { class: "sections" },
    items.map((one) =>
      h(
        Panel,
        {
          key: one.id,
          id: sectionId(one.id),
          title: one.label,
          count: h(CardSaid, { card: one }),
          folded: folded.has(one.id) && one.id !== tab,
          onFold: (open) => keepFolded(one.id, !open),
          level: 3,
          className: cx("section", `section--${one.id}`),
        },
        one.render(),
      ),
    ),
  );
}

/**
 * The id of a section's box on the page, which a link goes to
 * @param {string} id
 */
const sectionId = (id) => `conversation-${id}`;

/**
 * The tab a conversation's page opens on: the one its link names, the
 * overview for a section of it, and the events for a query of them
 * @param {string} tab
 * @param {string} q
 * @returns {string}
 */
export function tabOpened(tab, q) {
  if (SECTIONS.some((one) => one.id === tab)) return "overview";
  if (!tab && q) return "events";
  return tab;
}

/**
 * What the card of the overview says: how many turns and subagents
 * @param {number} turns
 * @param {number} agents
 * @returns {Card}
 */
const overviewCard = (turns, agents) => ({
  detail: [fmt.plural(turns, "turn"), agents ? fmt.plural(agents, "subagent") : null]
    .filter(Boolean)
    .join(", "),
});

// What a tab says while the trace is read, of what is not known before
const READING_CARD = { detail: "reading" };
// What a panel says meanwhile
const READING_TRACE = "reading the trace, a long conversation takes a few seconds";

/**
 * The cards of the tabs while the trace is read, by the id of each: what
 * the figures the dashboard already made say, of those it has, that each
 * is being read of the others. As tabCards says it once the trace is read.
 * @param {ConversationBrief} brief
 * @returns {Record<PartId, Card>}
 */
export function briefCards({ figures, mix }) {
  const counted = mix?.counted;
  const topTools = (mix?.by_tool ?? [])
    .slice(0, 2)
    .map(({ name, count }) => `${name} ${fmt.count(count)}`)
    .join(", ");
  /** @type {Card} */
  let files = READING_CARD;
  if (counted?.written_outside) {
    files = {
      count: counted.written,
      detail: `${fmt.count(counted.written_outside)} outside the project`,
      tone: "warning",
    };
  } else if (counted) {
    files = {
      count: counted.written,
      detail: counted.read
        ? `${fmt.plural(counted.read, "file")} read`
        : counted.pages
          ? `${fmt.plural(counted.pages, "page")} fetched`
          : "none written",
    };
  }
  return {
    overview: figures ? overviewCard(figures.prompts, figures.agents) : READING_CARD,
    events: READING_CARD,
    wrong: figures?.failed
      ? { detail: `${fmt.plural(figures.failed, "call")} failed`, tone: "critical" }
      : READING_CARD,
    timeline: READING_CARD,
    turns: figures ? { detail: fmt.plural(figures.prompts, "prompt") } : READING_CARD,
    agents: figures?.agents ? { count: figures.agents, ...READING_CARD } : READING_CARD,
    context: READING_CARD,
    commands: READING_CARD,
    files,
    network: READING_CARD,
    tools: counted ? { count: counted.calls, detail: topTools || "no call" } : READING_CARD,
    access: READING_CARD,
    health: READING_CARD,
    record: READING_CARD,
  };
}

/**
 * The figures of a conversation as the dashboard made them before its
 * trace was read, its events to come
 * @param {{ figures: ListedFigures }} props
 */
function BriefStats({ figures }) {
  return h(Stats, {
    label: "What the conversation came to",
    items: [
      { label: "prompts", value: fmt.count(figures.prompts) },
      ...spentItems(figures),
      { label: "events", value: fmt.NONE, detail: "reading" },
    ],
  });
}

/**
 * A conversation while its trace is read: what the dashboard knew of it
 * already, its figures and its tabs, each saying what is known of it, and
 * in the panel of each that the trace is being read
 * @param {{ brief: ConversationBrief, embedded: boolean, tab: string, q: string, onSelect: (id: string) => void }} props
 */
function TraceReading({ brief, embedded, tab, q, onSelect }) {
  const { figures } = brief;
  const cards = briefCards(brief);
  // Of a conversation whose figures are not made, each section it may have
  const sections = sectionsOf({
    wrong: figures ? figures.failed + figures.refused > 0 : false,
    turns: figures ? figures.prompts > 0 : true,
    agents: figures ? figures.agents > 0 : true,
  }).map((one) => ({
    ...one,
    ...cards[one.id],
    render: () => h(Loading, { label: "reading the trace" }),
  }));
  const items = TABS.map((one) => ({
    ...one,
    ...cards[one.id],
    render:
      one.id === "overview"
        ? () => h(Sections, { items: sections, tab })
        : () => h(Loading, { label: READING_TRACE }),
  }));
  return [
    embedded ? null : h("h2", { class: "visually-hidden" }, "what it did"),
    figures ? h(BriefStats, { figures }) : null,
    h(Tabs, { items, label: "What the conversation did", initial: tabOpened(tab, q), onSelect }),
  ];
}

/**
 * The card of the timeline: its slowest call, which a long turn's time
 * is most often in
 * @param {TraceRead} trace
 * @returns {Card}
 */
export function timelineCard(trace) {
  const slowest = trace.timed.slowest[0];
  if (!slowest) return { detail: trace.figures.calls ? "no call timed" : "no call" };
  return {
    detail: `slowest ${slowest.tool} ${fmt.gap(slowest.seconds)}`,
    tone: slowest.failed ? "serious" : null,
  };
}

/**
 * The cards of the tabs and sections, by the id of each
 * @param {TraceRead} trace
 * @param {boolean} live
 * @returns {Record<PartId, Card>}
 */
function tabCards(trace, live) {
  const { tally, figures, commands, agents } = trace;
  const agentsFailed = agents.reduce((sum, one) => sum + one.failed, 0);
  /** @type {Record<string, number>} */
  const kinds = {};
  for (const { kind } of agents) kinds[kind || "agent"] = (kinds[kind || "agent"] ?? 0) + 1;
  const topKinds = ranked(kinds)
    .slice(0, 2)
    .map(({ name, count }) => `${name} ${fmt.count(count)}`)
    .join(", ");
  const { network, health } = tally;
  const failedNet = network.refused + network.unanswered;
  const topTools = ranked(figures.by_tool)
    .slice(0, 2)
    .map(({ name, count }) => `${name} ${fmt.count(count)}`)
    .join(", ");
  const written = figures.counted.written.all;
  const outside = figures.counted.written_outside.all;
  const pages = figures.counted.pages.count;
  const fetched = pages ? `${fmt.plural(pages, "page")} fetched` : null;
  const reads = figures.counted.read.all;
  const read = reads ? `${fmt.plural(reads, "file")} read` : null;
  const peak = Math.max(0, ...health.points.map((point) => point.memory).filter(fmt.isNumber));
  const once = live ? "once over" : "none recorded";
  // Of a live session, no count until it is over: not one of nothing
  const unknown = live ? { count: null } : {};
  return {
    overview: overviewCard(trace.turns.all, agents.length),
    events: tally.wrong
      ? { detail: `${fmt.count(tally.wrong)} wrong`, tone: "serious" }
      : { detail: fmt.plural(figures.prompts, "prompt") },
    timeline: timelineCard(trace),
    turns: turnsCard(trace.turns),
    network: network.connections
      ? {
          detail: [
            fmt.plural(network.destinations, "destination"),
            failedNet ? `${fmt.count(failedNet)} failed` : null,
            network.denied ? `${fmt.count(network.denied)} denied` : null,
          ]
            .filter(Boolean)
            .join(", "),
          tone: failedNet || network.denied ? "critical" : null,
        }
      : { ...unknown, detail: filteredRun(trace.id, live) ? "live" : once },
    tools: { detail: topTools || "no call" },
    wrong: { detail: fmt.plural(tally.wrong, "event"), tone: "critical" },
    access: accessCard(tally),
    context: toldCard(trace.told),
    agents: agentsFailed
      ? { detail: `${fmt.plural(agentsFailed, "call")} failed`, tone: "serious" }
      : { detail: topKinds || "none" },
    commands: commands.flagged
      ? { count: commands.all, detail: `${fmt.count(commands.flagged)} flagged`, tone: "serious" }
      : commands.all
        ? { count: commands.all, detail: `${fmt.count(commands.git)} of git or gh` }
        : programsLive(trace.id, live)
          ? { count: 0, detail: "live" }
          : { detail: "none recorded" },
    files: outside
      ? { count: written, detail: `${fmt.count(outside)} outside the project`, tone: "warning" }
      : {
          count: written,
          detail: trace.changes.changes
            ? `${linesSaid(trace.changes)} lines`
            : (read ?? fetched ?? "none written"),
        },
    health: health.samples
      ? health.out_of_memory
        ? { detail: "out of memory", tone: "critical" }
        : { detail: `peak ${fmt.memory(peak)}` }
      : { ...unknown, detail: live && runningOf(trace.id) ? "live" : once },
    record: { detail: "where it is kept" },
  };
}

/**
 * What a live conversation says over its tabs: when its trace was read,
 * or that reading it again failed, a button that reads it again, and a
 * box that does as its session writes. tagged: whether it says live,
 * where the head of the page does not.
 * @param {{ trace: TraceRead, problem: unknown, tagged: boolean, following: boolean, onFollow: (on: boolean) => void, onRefresh: () => void }} props
 */
function LiveBar({ trace, problem, tagged, following, onFollow, onRefresh }) {
  const run = runningOf(trace.id);
  const filtered = run?.started?.net_filter ?? false;
  /** @type {string[]} */
  const asItRuns = [
    ...(filtered ? ["requests through the egress proxy"] : []),
    ...(records(run, "processes") ? ["programs"] : []),
    "health",
  ];
  const later = filtered ? "the rest" : "its connections";
  const shown = run
    ? `the sandbox's ${fmt.listed(asItRuns)} ${asItRuns.length > 1 ? "show" : "shows"} as it runs, ${later} ${ONCE_OVER}`
    : `the sandbox's connections, programs and health show ${ONCE_OVER}`;
  return h(
    "div",
    { class: "live-bar", role: "group", "aria-label": "Reading the trace again" },
    tagged ? h(Tag, { tone: "good" }, "live") : null,
    h(
      "span",
      { class: "live-bar__said" },
      problem
        ? h("span", { class: "text-critical" }, `could not read it again: ${said(problem)}`)
        : `read ${fmt.time(trace.made)}, ${shown}`,
    ),
    h(
      "span",
      { class: "live-bar__end" },
      h("button", { class: "btn btn--sm", type: "button", onClick: onRefresh }, "refresh"),
      h(
        "label",
        { class: "check", title: "Read it again as the session writes it" },
        h("input", {
          type: "checkbox",
          class: "check__box",
          checked: following,
          onChange: (/** @type {Event} */ event) =>
            onFollow(/** @type {HTMLInputElement} */ (event.currentTarget).checked),
        }),
        "follow",
      ),
    ),
  );
}

/**
 * The trace of a conversation, read at once, on a click and, of a live
 * one while it is followed, again as its session writes it (see Follow):
 * as the stream tells of more of its transcripts, or of the sandbox of
 * the running session it is the own conversation of, but its health,
 * which its tab follows from the stream. What was read last is kept
 * while it is read again, and when that fails.
 * @param {string} slug
 * @param {string} id
 */
function useTrace(slug, id) {
  const reading = useAnswer((signal) => api.trace(slug, id, signal), [slug, id]);
  // What is known of it before its trace is read, asked for alongside
  const known = useAnswer((signal) => api.brief(slug, id, signal), [slug, id]);
  const [following, setFollowing] = useState(true);
  const live = reading.answer?.live ?? false;
  const { reload } = reading;
  const [follow] = useState(() => new Follow(reload));
  // Each reading, whoever asked for it, as it starts and ends
  useEffect(() => {
    if (reading.reading) follow.started();
    else if (reading.problem) follow.failed();
    else if (reading.answer) follow.answered(reading.answer.behind, reading.answer.newer_in);
  }, [reading.reading, reading.answer, reading.problem]);
  useEffect(() => follow.follow(live && following), [live, following]);
  useEffect(() => () => follow.stop(), []);
  useEffect(() => {
    if (!live) return undefined;
    return store.onActivity((item) => {
      if (item.project !== slug) return;
      const ours =
        item.conversation === id || (item.run !== null && item.run === runningOf(id)?.id);
      if (ours && kindOf(item.event) !== "health") follow.told();
    });
  }, [live, slug, id]);
  // The stream open again after it dropped or the page was out of sight:
  // what it did not tell meanwhile
  const connection = store.connection.value;
  const connected = useRef(connection);
  useEffect(() => {
    if (connection === "live" && connected.current !== "live") follow.told();
    connected.current = connection;
  }, [connection]);
  return { ...reading, brief: known.answer, following, setFollowing };
}

/**
 * A trace's figures, then its tabs, each a card that says what it holds.
 * Embedded in the page of its run, which says how long it ran. q: the
 * query of its events, from the page's link. Read again, what it shows
 * changes in place: the tab open, the lists opened in it, the events
 * where the reader is in them and the focus stay.
 * @param {{ slug: string, id: string, trace: TraceRead, project: ProjectRef, live: boolean, records: readonly RecordShelf[], runs: readonly RunRef[], problem: unknown, following: boolean, onFollow: (on: boolean) => void, onRefresh: () => void, embedded: boolean, q: string, tab: string }} props
 */
function TraceShown({
  slug,
  id,
  trace,
  project,
  live,
  records,
  runs,
  problem,
  following,
  onFollow,
  onRefresh,
  embedded,
  q,
  tab,
}) {
  const opened = useRef(/** @type {Opened} */ (new Set())).current;
  // The same log while the trace is not read again, not drawn anew as
  // the stream says more of the session. Followed, it is brought up to
  // each trace as it is read
  const tail = live && following;
  const timeline = useMemo(
    () => h(Timeline, { slug, id, trace, live, tail, q }),
    [slug, id, trace, live, tail, q],
  );
  const cards = tabCards(trace, live);
  /** @type {Record<SectionId, { count?: number, render: () => ComponentChildren }>} */
  const bodies = {
    wrong: { render: () => h(TroublesBox, { slug, id, trace, first: FIRST_ROWS }) },
    timeline: { render: () => h(TimelineTab, { slug, id, trace }) },
    turns: { render: () => h(TurnsTab, { slug, id, trace, first: FIRST_ROWS }) },
    agents: { count: trace.agents.length, render: () => h(AgentsTab, { slug, id, trace }) },
    tools: {
      count: trace.figures.calls,
      render: () => h(ToolsTab, { slug, id, trace, live, opened, level: 4 }),
    },
  };
  const sections = sectionsOf({
    wrong: trace.tally.wrong > 0,
    turns: trace.turns.all > 0,
    agents: trace.agents.length > 0,
  }).map((one) => ({ ...one, ...bodies[one.id], ...cards[one.id] }));
  /** @type {Record<TabId, Omit<TabItem, "id" | "label">>} */
  const panels = {
    overview: { keep: true, render: () => h(Sections, { items: sections, tab }) },
    events: { count: trace.events, keep: true, render: () => timeline },
    commands: { keep: true, render: () => h(CommandsTab, { slug, id, trace, live }) },
    context: { render: () => h(ToldTab, { slug, id, told: trace.told }) },
    files: { render: () => h(FilesTab, { slug, id, trace, opened }) },
    network: {
      count: trace.tally.network.connections,
      render: () => h(NetworkTab, { trace, live }),
    },
    access: { render: () => h(AccessTab, { trace, live, opened }) },
    health: { count: trace.tally.health.samples, render: () => h(HealthTab, { trace, live }) },
    record: { render: () => h(RecordTab, { trace, project, records, runs, slug, live }) },
  };
  const items = TABS.map((one) => ({ ...one, ...panels[one.id], ...cards[one.id] }));

  return [
    // Alone on its page, the tabs' boxes come under a heading of their
    // own, as they do under the panel of the session's page
    embedded ? null : h("h2", { class: "visually-hidden" }, "what it did"),
    h(FlaggedBox, { flagged: trace.flagged, slug, id }),
    h(FigureStats, { slug, id, trace, embedded }),
    live ? h(LiveBar, { trace, problem, tagged: embedded, following, onFollow, onRefresh }) : null,
    // The tab chosen is kept in the page's link, which opens on it again
    h(Tabs, {
      items,
      label: "What the conversation did",
      initial: tabOpened(tab, q),
      onSelect: keepTab,
    }),
  ];
}

/**
 * The body of a conversation as a reading of its trace has it
 * @param {{ slug: string, id: string, trace: ReturnType<typeof useTrace>, embedded: boolean, q: string, tab: string }} props
 */
function ConversationBody({ slug, id, trace: reading, embedded, q, tab }) {
  const { answer, problem, reload, following, setFollowing, brief } = reading;
  // The tab chosen while the trace was read, for its page to open on: the
  // link keeps it, but the page is not drawn again as it does
  const [chosen, setChosen] = useState(tab);
  useEffect(() => setChosen(tab), [tab]);
  /** @param {string} one */
  const choose = (one) => {
    keepTab(one);
    setChosen(one);
  };
  /** @type {ComponentChildren} */
  let shown;
  if (!answer) {
    shown = isMissing(problem)
      ? h(Empty, { text: "no such conversation", hint: "its transcript may have been removed" })
      : problem
        ? h(Failed, { problem, retry: reload })
        : brief
          ? h(TraceReading, { brief, embedded, tab: chosen, q, onSelect: choose })
          : h(Loading, { label: READING_TRACE });
  } else if (!isRead(answer.trace)) {
    shown = h(Empty, { text: "the trace could not be read", hint: answer.trace.why });
  } else {
    shown = h(TraceShown, {
      slug,
      id,
      trace: answer.trace,
      live: answer.live,
      project: answer.project,
      records: answer.records,
      runs: answer.runs,
      problem,
      following,
      onFollow: setFollowing,
      onRefresh: reload,
      embedded,
      q,
      tab: chosen,
    });
  }
  return h("div", { class: "conversation" }, shown);
}

/**
 * A conversation in the page of its run
 * @param {{ slug: string, id: string, q: string, tab: string }} props
 */
export function ConversationPanel({ slug, id, q, tab }) {
  return h(ConversationBody, { slug, id, trace: useTrace(slug, id), embedded: true, q, tab });
}

/**
 * The head of a conversation's page, as its trace says it once read, as
 * what was known of it before meanwhile. name: the name of its project.
 * @param {{ name: string, slug: string, id: string, answer: TraceAnswer | null, brief: ConversationBrief | null }} props
 */
function ConversationHeader({ name, slug, id, answer, brief }) {
  const trace = answer?.trace;
  const title = trace?.title || brief?.conversation.title || `conversation ${fmt.shortId(id)}`;
  const last = trace && isRead(trace) ? trace.figures.last : (brief?.conversation.last ?? null);
  const live = answer ? answer.live : (brief?.live ?? false);
  useTitle(title);
  return h(PageHeader, {
    crumbs: [
      ["airlock", link.overview()],
      ["projects", link.projects()],
      [name, link.project(slug)],
      [fmt.shortId(id), null],
    ],
    title,
    status: live ? h(Tag, { tone: "good" }, "live") : null,
    meta:
      answer || brief
        ? h(
            "span",
            { class: "head__items" },
            h("span", { class: "head__path" }, id),
            last ? h("span", null, "written ", fmt.when(last)) : null,
          )
        : h("span", { class: "head__path" }, id),
  });
}

/** @param {{ project: string, conversation: string, q: string, tab: string }} props */
export function Conversation({ project: slug, conversation: id, q, tab }) {
  const trace = useTrace(slug, id);
  const name = useProjectName(slug);
  if (!trace.answer && isMissing(trace.problem)) {
    return h(NotFound, {
      what: "conversation",
      hint: "its transcript may have been removed, or be of another state directory",
      back: [name, link.project(slug)],
    });
  }
  // Its head over its body, whose tabs are a box as high as the window
  // where their panel scrolls within (see .conversation-page of app.css)
  return h(
    "div",
    { class: "conversation-page" },
    h(ConversationHeader, { name, slug, id, answer: trace.answer, brief: trace.brief }),
    h(ConversationBody, { slug, id, trace, embedded: false, q, tab }),
  );
}
