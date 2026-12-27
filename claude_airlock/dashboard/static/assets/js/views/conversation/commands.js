// The programs a conversation's sandbox started, as its commands tab
// draws them as a tree over time (see components/flame.js), a click on
// one choosing it and what it started (tree:N), and lists them a page at
// a time under how many times each program ran, a click on one choosing
// its commands, filtered by a query (is:git is:flagged program:node
// tree:N and words of the command line or its directory): each with its command
// line, why the call it ran under was made and how that ended, the
// directory it started in, the program that started it, where it
// connected, and of git and gh what calls for a look. A row opens on all
// it holds, the output of its call among it. A command of another
// session of the project, which the trace holds too, is tagged with its
// container, as the lines of a trace are.

import { h } from "preact";
import { useRef, useState } from "preact/hooks";
import { api, MOST_NAMES, MOST_TEXTS } from "../../api.js";
import { cx } from "../../dom.js";
import * as fmt from "../../format.js";
import { link } from "../../router.js";
import { followQuery } from "../../filters.js";
import { eventAt, Lines, outcomeOf, useWholeEvent } from "../../components/events.js";
import { containerTag, ProcessTree } from "../../components/flame.js";
import { listCount, pagedTable } from "../../components/paged.js";
import {
  FilterInput,
  parseQuery,
  Presets,
  toggledQuery,
  useFilter,
} from "../../components/search.js";
import { wrongRow } from "../../components/table.js";
import { Empty, ErrorState, Facts, Loading, Tag } from "../../components/ui.js";
import { programsLive } from "./live.js";
import { destinationName, DestinationNotes } from "./net.js";
import {
  CutShort,
  EventsLink,
  eventsTitle,
  ListBox,
  PartPending,
  shellQuoted,
  useTracePart,
} from "../parts.js";

/** @import { Query } from "../../api.js" */
/** @import { Filter } from "../../components/search.js" */
/** @import { Column, Gravity } from "../../components/table.js" */
/** @import { Opened } from "../parts.js" */
/** @import { Command, CommandCounts, CommandFlag, CommandsPage, Destination, RanUnder, TraceRead } from "../../types" */

const TYPING_MS = 220;
// The keys of the query of the commands, and the choices its presets
// write, each with how many it finds as the trace counts them
const PROGRAM_KEY = "program";
const TREE_KEY = "tree";
const COMMAND_KEYS = ["is", PROGRAM_KEY, TREE_KEY];
/** @type {readonly { label: string, query: string, count: (counts: CommandCounts) => number }[]} */
const COMMAND_PRESETS = [
  { label: "all", query: "", count: (counts) => counts.all },
  { label: "git", query: "is:git", count: (counts) => counts.git },
  { label: "remote", query: "is:remote", count: (counts) => counts.remote },
  { label: "flagged", query: "is:flagged", count: (counts) => counts.flagged },
  { label: "failed", query: "is:failed", count: (counts) => counts.failed },
];
// The tone each kind of flag of a command is said in
/** @type {Readonly<Record<CommandFlag["flag"], Gravity>>} */
const FLAG_TONES = Object.freeze({ out: "warning", rewrite: "critical", trust: "serious" });
// The tones of the flags, the gravest first
/** @type {readonly Gravity[]} */
const GRAVEST_FIRST = ["critical", "serious", "warning"];
// The most places a command's cell names, the others counted after them
const MOST_PLACES_NAMED = 2;
// The programs named at first above the commands, the rest on a click
const FIRST_PROGRAMS = 6;

/**
 * What the API is asked for a query of the commands, see CommandQuery of
 * queries.py
 * @param {string} text
 * @returns {Query}
 */
export function commandsAsked(text) {
  const { terms, against, free } = parseQuery(text, COMMAND_KEYS);
  return {
    is: (terms.is ?? []).slice(0, MOST_NAMES),
    not_is: (against.is ?? []).slice(0, MOST_NAMES),
    program: (terms[PROGRAM_KEY] ?? []).slice(0, MOST_NAMES),
    not_program: (against[PROGRAM_KEY] ?? []).slice(0, MOST_NAMES),
    tree: (terms[TREE_KEY] ?? []).slice(0, MOST_NAMES),
    not_tree: (against[TREE_KEY] ?? []).slice(0, MOST_NAMES),
    q: free.slice(0, MOST_TEXTS),
  };
}

/**
 * The word of a query that chooses a program and what it started, by the
 * place of its event
 * @param {number} i
 */
export const treeWord = (i) => `${TREE_KEY}:${i}`;

/**
 * The program whose tree a query chooses, by the place of its event:
 * none where it chooses none, or more than one
 * @param {string} text
 * @returns {number | null}
 */
export function treePicked(text) {
  const asked = parseQuery(text, COMMAND_KEYS).terms[TREE_KEY] ?? [];
  const only = asked.length === 1 ? Number(asked[0]) : NaN;
  return Number.isInteger(only) && only >= 0 ? only : null;
}

/**
 * The word of a query that chooses the commands of a program: its name
 * in quotes where it holds what would end it or make a list of it. None
 * for a name the query does not read back whole: the words have no way
 * to write a quote within quotes, and a program's name is the session's.
 * @param {string} name
 * @returns {string | null}
 */
export function programWord(name) {
  const word = /[\s,]/.test(name) ? `${PROGRAM_KEY}:"${name}"` : `${PROGRAM_KEY}:${name}`;
  const read = parseQuery(word, COMMAND_KEYS).terms[PROGRAM_KEY] ?? [];
  return read.length === 1 && read[0] === name.toLowerCase() ? word : null;
}

/**
 * How many times each program ran, the most first, a click on one
 * choosing its commands in the filter, and again letting go of them
 * @param {{ trace: TraceRead, filter: Filter, opened: Opened }} props
 */
function ProgramsRun({ trace, filter, opened }) {
  const { programs, counted } = trace.tally;
  const asked = parseQuery(filter.text, COMMAND_KEYS).terms[PROGRAM_KEY] ?? [];
  const picked =
    asked.length === 1
      ? (programs.find((one) => one.name.toLowerCase() === asked[0])?.name ?? null)
      : null;
  return h(ListBox, {
    title: "programs run",
    items: programs,
    opened,
    all: counted.programs.all,
    empty: "none recorded",
    first: FIRST_PROGRAMS,
    columns: true,
    picking: {
      picked,
      title: (name) => `The commands of ${name}, or all of them again`,
      can: (name) => programWord(name) !== null,
      onPick: (name) => {
        const word = programWord(name);
        if (word) filter.set(toggledQuery(word, filter.typed.value, [PROGRAM_KEY]));
      },
    },
  });
}

/**
 * A command line as a shell takes it: an argument quoted where it holds
 * what the shell reads
 * @param {readonly string[]} argv
 */
const commandLine = (argv) => argv.map(shellQuoted).join(" ");

/**
 * A command's line as its cells show it: its program alone where it has
 * no arguments read
 * @param {Command} one
 */
const lineOf = (one) => (one.argv.length ? commandLine(one.argv) : one.exe || "?");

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
  const q = followQuery(call.follow);
  return h(
    "a",
    {
      class: cx("link", call.failed && "outcome--failed"),
      href: link.events(slug, id, q),
      "data-follow": call.follow,
      title: `${eventsTitle(`The ${call.tool} call it ran under`, q)} (f)`,
    },
    outcomeOf(call),
  );
}

/**
 * The output of the call a command ran under, as the events show that
 * call's result: read from its event as the row opens, never kept twice.
 * Of the call, shared by every program it started. stale: what reads the
 * commands again, for one of a trace made again since.
 * @param {{ call: RanUnder, slug: string, id: string, made: number | null, stale: () => void }} props
 */
function CallOutput({ call, slug, id, made, stale }) {
  const read = useWholeEvent((signal) => eventAt(slug, id, call.i, made, signal), {
    key: `${slug} ${id} ${call.i} ${made}`,
    stale,
  });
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
      EventsLink,
      { slug, id, q: followQuery(call.follow), title: "The call it ran under" },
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
 * @param {{ one: Command, slug: string, id: string, made: number | null, stale: () => void }} props
 */
function CommandDetail({ one, slug, id, made, stale }) {
  const git = one.git;
  const call = one.call;
  return h(Facts, {
    rows: [
      ["command", h("pre", { class: "command-line" }, lineOf(one))],
      one.container ? ["container", one.container] : null,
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
      call?.done ? ["output", h(CallOutput, { call, slug, id, made, stale })] : null,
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
      const line = lineOf(one);
      const tag = containerTag(one);
      const title = one.exe && one.exe !== one.argv[0] ? `${one.exe}\n${line}` : line;
      return h(
        "span",
        { class: "cell-name", title: `${tag}${title}` },
        tag ? h("span", { class: "text-quiet" }, tag) : null,
        line,
      );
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
    className: "cell-reached",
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

/**
 * The programs as a tree over time, read apart from the trace and again
 * as it is, a click on one choosing it and what it started in the filter
 * of the list, and again letting go of it
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, tail: boolean, filter: Filter }} props
 */
function ProcessesChart({ slug, id, trace, live, tail, filter }) {
  const reading = useTracePart(api.processes, slug, id, trace);
  const { answer } = reading;
  if (!answer) return h(PartPending, { reading, label: "reading the process tree" });
  if (!answer.programs.length) return null;
  return h(ProcessTree, {
    answer,
    picked: treePicked(filter.text),
    onPick: (i) => filter.set(toggledQuery(treeWord(i), filter.typed.value, [TREE_KEY])),
    live,
    tail,
    slug,
    id,
  });
}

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
 * The programs the sandbox started, see the module. tail: whether its
 * trace is read again as the session writes it, see ProcessTree.
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, tail: boolean, opened: Opened }} props
 */
export function CommandsTab({ slug, id, trace, live, tail, opened }) {
  const filter = useFilter("", { delay: TYPING_MS, kept: false });
  const [said, setSaid] = useState(/** @type {{ answer: CommandsPage } | null} */ (null));
  const reloads = useReadsSince(trace.made);
  // How many times the output of a call opened was of a trace made again
  // since, for the commands to be read again with the trace as it is
  const [stales, setStales] = useState(0);
  const stale = () => setStales((count) => count + 1);
  const { commands } = trace;
  if (!commands.all)
    return programsLive(trace.id, live)
      ? h(Empty, { text: "no command yet", hint: "they show as its trace is read again" })
      : h(Empty, {
          text: "no command recorded",
          hint: "the programs a session starts are recorded with CLAUDE_AIRLOCK_PROC_LOG=1",
        });
  return [
    h(ProcessesChart, { slug, id, trace, live, tail, filter }),
    h(ProgramsRun, { trace, filter, opened }),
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
        placeholder: "is:git is:flagged is:failed program:node -is:git words",
        label:
          "Filter the commands: is:git, remote, flagged, failed, out, rewrite, trust or reached, program: and the name of a program, tree: and the number a click on the tree writes for a program and all it started, a minus for the opposite, and words of the command line or its directory",
      }),
      h(
        "div",
        { class: "toolbar__end" },
        h(
          "span",
          { class: "log-status", role: "status" },
          said ? listCount(said.answer.total, said.answer.all, "command") : null,
        ),
      ),
    ),
    pagedTable({
      read: (asked, signal) => api.commands(slug, id, asked, signal),
      ask: commandsAsked(filter.text),
      rowsOf: (page) => page.commands,
      rowKey: (one) => String(one.i),
      reloads: reloads + stales,
      caption: "The programs the sandbox started",
      sortBy: "when",
      columns: commandColumns(slug, id),
      rowClass: (one) => wrongRow(gravestFlag(one)),
      detail: (one) => h(CommandDetail, { one, slug, id, made: said?.answer.made ?? null, stale }),
      empty: "no command matches",
      compact: true,
      onAnswer: (page) => setSaid({ answer: page }),
    }),
    h(CutShort, { listed: commands.kept, more: commands.all - commands.kept }),
  ];
}
