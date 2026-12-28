// What several pages say of a run the same way: its name, its length, how
// its sandbox was started, the latest of its health, the commands that
// reach it from a terminal, what a filter of runs asks the API for, what
// a row of a run or of a conversation opens on, with links to the
// sections and tabs of its conversation, the start of what Claude or a
// subagent said, and what a page says when it cannot be read. And of a
// conversation's page: the parts of its trace read apart, the links into
// its events, and its lists, in boxes or cut short.

import { h } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { useComputed } from "@preact/signals";
import { api, Locked, MOST_NAMES, MOST_TEXTS } from "../api.js";
import { now, serverNow } from "../clock.js";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { useAnswer, useThrottled } from "../hooks.js";
import { goLocked, link } from "../router.js";
import * as store from "../store.js";
import { RankedBars } from "../components/chart.js";
import { EVENT_QUERY, nearQuery } from "../filters.js";
import { Lines } from "../components/events.js";
import { oneOf } from "../components/filter.js";
import { parseQuery, STATUS_ALSO, statusWord } from "../components/search.js";
import { Box, ErrorState, Facts, Loading, Status, Tag, TRACE_ALONE } from "../components/ui.js";
import { sectionsOf, TABS } from "./conversation/outline.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Picking, RankedItem } from "../components/chart.js" */
/** @import { Syntax } from "../components/filter.js" */
/** @import { Column, Gravity } from "../components/table.js" */
/** @import { Tone } from "../components/ui.js" */
/** @import { Query } from "../api.js" */
/** @import { Reading } from "../hooks.js" */
/** @import { ConversationRef, HealthPoint, ListedFigures, NamedCount, OutsideCount, Run, Said, Started, TraceEvent, TraceRead } from "../types" */

/**
 * A run as several pages name it: its conversation, or when it started
 * @param {Pick<Run, "conversation" | "start">} run
 */
export function runName(run) {
  return run.conversation?.title || run.conversation?.latest || `session of ${fmt.when(run.start)}`;
}

/**
 * @param {Pick<Run, "status" | "start" | "over">} run
 * @param {number} at
 */
function runLength(run, at) {
  const end = run.status === "running" ? at : run.over;
  return fmt.isNumber(end) ? end - run.start : null;
}

/**
 * A conversation as the lists name it: its title, its latest prompt, or
 * its id
 * @param {Pick<ConversationRef, "id" | "title" | "latest">} conversation
 */
export function conversationName(conversation) {
  return conversation.title || conversation.latest || fmt.shortId(conversation.id);
}

// How often the charts of a running run are drawn again, at the most
const CHARTS_EVERY = 5000;
/** @type {readonly HealthPoint[]} */
export const NO_POINTS = Object.freeze([]);

/**
 * Samples of a run's health as its charts are given them, no more often
 * than CHARTS_EVERY
 * @param {readonly HealthPoint[]} points
 */
export const useChartPoints = (points) => useThrottled(points, CHARTS_EVERY);

/**
 * The health of a run as the stream says it while it runs, see
 * useChartPoints: none for a run that does not run, or none at all
 * @param {Pick<Run, "status" | "live"> | null} run
 */
export function useLiveHealth(run) {
  return useChartPoints(run?.status === "running" ? (run.live?.health ?? NO_POINTS) : NO_POINTS);
}

/**
 * A time that says how long ago it was, kept current by the clock
 * @param {{ epoch: number | null | undefined }} props
 */
export function Ago({ epoch }) {
  return h(
    "time",
    { class: "ago", dateTime: fmt.isoTime(epoch), title: fmt.fullTime(epoch) },
    fmt.ago(epoch, now.value),
  );
}

/**
 * A run's length, running on with the clock while it runs
 * @param {{ run: Pick<Run, "status" | "start" | "over"> }} props
 */
export function Length({ run }) {
  const at = run.status === "running" ? now.value : serverNow();
  return h("span", { class: "length" }, fmt.duration(runLength(run, at)));
}

/**
 * How a run reached the network, in a word a query can ask for
 * @param {Pick<Run, "started">} run
 */
export function netOf(run) {
  const started = run.started;
  if (!started) return "unknown";
  return started.net_filter ? "filtered" : "open";
}

/** @param {{ started: Started | null }} props */
export function NetworkTag({ started }) {
  if (!started) return h(Tag, { title: "How it was started is not recorded" }, "net ?");
  if (!started.net_filter)
    return h(Tag, { tone: "warning", title: "The sandbox reaches any host" }, "net open");
  return h(
    Tag,
    { tone: "good", title: "Egress goes through the allow list" },
    started.net_ask ? "net filtered+ask" : "net filtered",
  );
}

/**
 * What is open to the session that is closed by default: each is a door
 * out of the sandbox, worth seeing at a glance
 * @param {Started | null} started
 */
export function openTags(started) {
  return (started?.open ?? []).map((name) =>
    h(Tag, { tone: "warning", title: "Open to this session, closed by default" }, name),
  );
}

/**
 * How many samples of a running run's health a page draws, in words: the
 * feed keeps the latest of them alone, from when the dashboard began to
 * follow the run, whichever page is open and since whenever
 * @param {number} samples
 */
export const samplesSaid = (samples) => `the latest ${fmt.plural(samples, "sample")}`;

/**
 * The latest point of a run's health, as the live feed saw it
 * @param {Pick<Run, "live">} run
 */
export function latestHealth(run) {
  return run.live?.health.at(-1) ?? null;
}

/**
 * What a run's health says before its first sample, or without any
 * @param {Pick<Run, "started">} run
 */
export function healthMissing(run) {
  const recorded = (run.started?.recorded ?? []).some(
    (what) => what === "processes" || what === "memory and CPU use",
  );
  return recorded ? "waiting for the first sample" : "not recorded (CLAUDE_AIRLOCK_PROC_LOG)";
}

/**
 * A path from the project where it is in it, whole where it is not. root:
 * where the project is.
 * @param {string} path
 * @param {string} root
 */
export function pathIn(path, root) {
  const top = root.replace(/\/+$/, "");
  return root && path.startsWith(`${top}/`) ? path.slice(top.length + 1) : path;
}

/**
 * A text as a POSIX shell reads it whole, for the commands to copy
 * @param {string} text
 */
export function shellQuoted(text) {
  return /^[A-Za-z0-9_./:@%+=,-]+$/.test(text) ? text : `'${text.replace(/'/g, "'\\''")}'`;
}

/**
 * The command that reaches a conversation's trace from a terminal, in the
 * directory of its project, with the options given after it. The path
 * and the id are each as a shell reads them whole: the id is the name a
 * session gave a transcript, which a shell must run nothing of.
 * @param {string} path
 * @param {string} id
 * @param {string} [options] Each after a space, " --json"
 */
export function traceCommand(path, id, options = "") {
  const named = shellQuoted(fmt.shortId(id));
  return `cd ${shellQuoted(path)} && claude-airlock --trace ${named}${options}`;
}

/**
 * What a link into a conversation's events says it leads to: what they
 * are, then the filter that finds them, as the filter box shows it
 * @param {string | undefined} what "The call", none to say the filter alone
 * @param {string} [q]
 */
export function eventsTitle(what, q) {
  const lead = what ? `${what}, in the events` : "In the events";
  return q ? `${lead}: ${q}` : lead;
}

/**
 * A link to a conversation's events, those a filter finds where one is
 * given, its title saying what they are and the filter (see eventsTitle)
 * @param {{ slug: string, id: string, q?: string, title?: string, className?: string | null, children?: ComponentChildren }} props
 */
export function EventsLink({ slug, id, q, title, className, children }) {
  return h(
    "a",
    { class: cx("link", className), href: link.events(slug, id, q), title: eventsTitle(title, q) },
    children,
  );
}

/**
 * What Claude or a subagent said, in short: its first lines, how many
 * are left out, its last, and the way to all of it, its event among
 * those around it
 * @param {{ said: Said, slug: string, id: string }} props
 */
export function SaidStart({ said, slug, id }) {
  return h(
    "div",
    { class: "said" },
    h(
      "div",
      { class: "said__lines" },
      said.lines.map((line, at) => h("p", { key: at }, line)),
      said.more ? h("p", { class: "said__gap" }, `${fmt.plural(said.more, "line")} more`) : null,
      said.last === null ? null : h("p", null, said.last),
    ),
    h(
      EventsLink,
      {
        slug,
        id,
        q: nearQuery(said.i),
        title: "All of it, among those around it",
        className: "said__all",
      },
      "open in events",
    ),
  );
}

/**
 * What a page shows when it cannot be read: the locked page when the key
 * is missing, the problem in place otherwise
 * @param {{ problem: unknown, retry?: () => void }} props
 */
export function Failed({ problem, retry }) {
  const locked = problem instanceof Locked;
  useEffect(() => {
    if (locked) goLocked();
  }, [locked]);
  if (locked) return null;
  return h(ErrorState, { problem, retry });
}

/**
 * A part of a conversation's trace the API gives apart, such as its turns
 * or what went wrong in it: read at once, and again each time the trace
 * is, which made says
 * @template T
 * @param {(slug: string, id: string, signal: AbortSignal) => Promise<T>} read
 * @param {string} slug
 * @param {string} id
 * @param {Pick<TraceRead, "made">} trace
 * @returns {Reading<T>}
 */
export function useTracePart(read, slug, id, trace) {
  return useAnswer((signal) => read(slug, id, signal), [slug, id, trace.made]);
}

/**
 * What a part of a page shows before it was first read: that it is
 * being read, or what went wrong with a button that reads it again
 * @param {{ reading: Pick<Reading<unknown>, "problem" | "reload">, label: string }} props
 */
export function PartPending({ reading, label }) {
  const { problem, reload } = reading;
  return problem ? h(Failed, { problem, retry: reload }) : h(Loading, { label });
}

/**
 * What a list given cut leaves out, said under it, none of one given
 * whole. one: what it lists, as one of them is called.
 * @param {{ all: number | undefined, listed: readonly unknown[], one?: string }} props
 */
export function Unlisted({ all, listed, one }) {
  const left = (all ?? 0) - listed.length;
  if (left <= 0) return null;
  return h(
    "p",
    { class: "unlisted" },
    one ? `${fmt.plural(left, one)} not listed` : `${fmt.count(left)} not listed`,
  );
}

/**
 * What a list the API gives by its first few says under it: how many it
 * lists, and how many came after them, none of a list given whole. what:
 * what it lists, "calls", where the list does not say.
 * @param {{ listed: number, more: number, what?: string }} props
 */
export function CutShort({ listed, more, what }) {
  if (!(more > 0)) return null;
  const which = what ? `${fmt.count(listed)} ${what}` : fmt.count(listed);
  return h("p", { class: "unlisted" }, `the first ${which}, ${fmt.count(more)} more not listed`);
}

/**
 * The titles of the boxes of lists whose whole list the reader opened:
 * kept as the tabs are drawn again, read as a box is made
 * @typedef {Set<string>} Opened
 */

// The items a box of a list shows at first, the rest on a click
const FIRST_LISTED = 12;

/**
 * A box of a list, the largest first, its first few shown and the rest
 * on a click, as the reader last left it (see Opened). all: how many
 * there are, of a list the API gives cut. wrong: how an item went wrong,
 * where it did. level: that of its title's heading, 3 unless within a
 * box of level 3. picking and columns: see RankedBars.
 * @param {{ title: string, items: readonly (NamedCount & Pick<RankedItem, "wrong">)[], opened: Opened, all?: number, tone?: Tone, empty: string, first?: number, level?: 3 | 4, picking?: Picking, columns?: boolean }} props
 */
export function ListBox({
  title,
  items,
  opened,
  all,
  tone,
  empty,
  first = FIRST_LISTED,
  level = 3,
  picking,
  columns,
}) {
  return h(
    Box,
    { title, listed: items.length, all, level, empty },
    items.length
      ? h(RankedBars, {
          items: items.map((item) => ({ name: item.name, value: item.count, wrong: item.wrong })),
          label: title,
          tone,
          most: first,
          all,
          open: opened.has(title),
          onOpen: (open) => (open ? opened.add(title) : opened.delete(title)),
          picking,
          columns,
        })
      : null,
  );
}

/**
 * Names and their counts, the most first, as the dashboard gave them or
 * as the page counted them, in a Map
 * @param {Readonly<Record<string, number>> | ReadonlyMap<string, number>} counts
 * @returns {NamedCount[]}
 */
export const ranked = (counts) =>
  Array.from(counts instanceof Map ? counts : Object.entries(counts), ([name, count]) => ({
    name,
    count,
  })).sort((left, right) => right.count - left.count);

/**
 * Names and their counts, those outside the project marked as a row
 * written outside it is
 * @param {readonly OutsideCount[]} items
 */
export const outsideMarked = (items) =>
  items.map(({ name, count, outside }) => ({
    name,
    count,
    wrong: outside ? { gravity: /** @type {const} */ ("warning"), tag: "outside" } : undefined,
  }));

/**
 * The name of a project, by its slug: as the store knows it, or once the
 * list of projects said it, the slug meanwhile
 * @param {string} slug
 */
export function useProjectName(slug) {
  const name = store.names.value.get(slug);
  useEffect(() => {
    if (name !== undefined) return undefined;
    const controller = new AbortController();
    api.projects(controller.signal).then(
      (answer) => store.nameProjects(answer.projects),
      () => {},
    );
    return () => controller.abort();
  }, [slug, name === undefined]);
  return name ?? slug;
}

/**
 * A count a page raises each time a run it lists starts or ends, for its
 * lists to be read again: none until the stream said what runs a first
 * time. What runs is taken from the stream as one text, the page drawn
 * again as it changes alone, not as each payload of the stream comes.
 * @param {(run: Run) => boolean} [test] Whether a run is of the page, all by default
 */
export function useRunReloads(test = () => true) {
  const running = useComputed(() => {
    const payload = store.runs.value;
    if (!payload) return null;
    return payload.runs
      .filter((run) => run.status === "running" && test(run))
      .map((run) => run.id)
      .join(",");
  }).value;
  const [reloads, setReloads] = useState(0);
  const was = useRef(running);
  useEffect(() => {
    if (was.current !== null && running !== was.current) setReloads((count) => count + 1);
    was.current = running;
  }, [running]);
  return reloads;
}

// The keys a filter of runs knows
/** @type {Syntax} */
export const RUN_SYNTAX = {
  status: oneOf(["running", "ended", "cut-short", "unknown"], STATUS_ALSO),
  net: oneOf(["open", "filtered", "unknown"]),
  project: { says: "a name" },
  reached: { says: "a host, as pypi.org" },
  since: {
    values: ["1h", "1d", "1w", "today"],
    says: "30m, 2h, 3d, 1w, today or a day, as 2026-12-01",
    takes: (word) => sinceOf(word) !== null,
  },
};
export const RUN_KEYS = Object.keys(RUN_SYNTAX);

// The spans since: takes, by their letter, in seconds
/** @type {Readonly<Record<string, number>>} */
const SPANS = { m: 60, h: 3600, d: 86400, w: 604800 };
const SPAN = /^([0-9]{1,6})([mhdw])$/;
const DAY = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/;

/**
 * The time a value of since: names, in seconds since the epoch, to the
 * minute before it: a span back from now (30m, 2h, 3d, 1w), the start of
 * today or of a day (2026-12-01), now by the dashboard's clock (see
 * clock.js) and the days in the browser's zone. None for what names no
 * time.
 * @param {string} word
 * @param {number} [now] In milliseconds
 * @returns {number | null}
 */
export function sinceOf(word, now = serverNow() * 1000) {
  const span = SPAN.exec(word);
  /** @type {number | null} */
  let at = null;
  if (span) {
    at = now / 1000 - Number(span[1]) * (SPANS[span[2] ?? ""] ?? 0);
  } else if (word === "today") {
    const today = new Date(now);
    at = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime() / 1000;
  } else {
    const day = DAY.exec(word);
    const [year, month, date] = (day ?? []).slice(1).map(Number);
    if (day && year !== undefined && month !== undefined && date !== undefined) {
      const named = new Date(year, month - 1, date);
      // A day that is not one, 2026-02-31, is none
      if (named.getMonth() === month - 1) at = named.getTime() / 1000;
    }
  }
  return at === null || at < 0 ? null : Math.floor(at / 60) * 60;
}

/**
 * The first time some values of since: name, none where none does
 * @param {readonly string[] | undefined} words
 */
const firstSince = (words) =>
  (words ?? []).map((word) => sinceOf(word)).find((at) => at !== null) ?? null;

/**
 * What the API is asked for a query of runs (see RunQuery of queries.py):
 * status:running (or cut, ended), net:open (or filtered), project:name,
 * reached:host, since:2h (see sinceOf) for those that ran since, a minus
 * before any for its opposite, and words each found in the project, the
 * container or the conversation
 * @param {string} text
 * @returns {Query}
 */
export function runAsk(text) {
  const { terms, against, free } = parseQuery(text, RUN_KEYS);
  /**
   * @param {readonly string[] | undefined} list
   * @param {(one: string) => string} [word]
   */
  const names = (list, word = (one) => one) => (list ?? []).map(word).slice(0, MOST_NAMES);
  return {
    status: names(terms.status, statusWord),
    not_status: names(against.status, statusWord),
    net: names(terms.net),
    not_net: names(against.net),
    project: names(terms.project),
    not_project: names(against.project),
    reached: names(terms.reached),
    not_reached: names(against.reached),
    since: firstSince(terms.since),
    not_since: firstSince(against.since),
    q: free.slice(0, MOST_TEXTS),
  };
}

/**
 * What a list of runs asks the API for the text of its filter (see
 * runAsk), worked out once for each text: since: names a time back from
 * when the text was given, which the list read again as sessions start
 * and end does not move, nor send it back to its first page. One for
 * each list.
 * @returns {(text: string) => Query}
 */
export function runAsker() {
  /** @type {{ text: string, ask: Query } | null} */
  let last = null;
  return (text) => {
    if (last?.text !== text) last = { text, ask: runAsk(text) };
    return last.ask;
  };
}

/**
 * The pages of a project, as links that read as tabs
 * @param {{ slug: string, current: "sessions" | "network" | "code" }} props
 */
export function ProjectNav({ slug, current }) {
  const pages = /** @type {const} */ ([
    ["sessions", "sessions and conversations", link.project(slug)],
    ["network", "network", link.projectNetwork(slug)],
    ["code", "code", link.projectCode(slug)],
  ]);
  return h(
    "nav",
    { class: "subnav", "aria-label": "Of this project" },
    pages.map(([id, label, href]) =>
      h(
        "a",
        { class: "subnav__link", href, "aria-current": id === current ? "page" : undefined },
        label,
      ),
    ),
  );
}

/**
 * A count of what failed, quiet when none did
 * @param {{ value: number | null | undefined }} props
 */
export function FailedCount({ value }) {
  if (!fmt.isNumber(value)) return fmt.NONE;
  return value
    ? h("span", { class: "text-critical" }, fmt.count(value))
    : h("span", { class: "text-quiet" }, "0");
}

/**
 * Of a line that says what was done, how many of it went wrong, as ", 2
 * failed": the number alone in red, so a line of a few failures among
 * many calls does not read as all wrong. None of none
 * @param {number} count
 * @param {string} how
 * @returns {ComponentChildren}
 */
export const wrongAmong = (count, how) =>
  count ? [", ", h("span", { class: "text-critical" }, fmt.count(count)), ` ${how}`] : null;

/**
 * How many subagents did something, quiet when none did
 * @param {{ value: number | null | undefined }} props
 */
export function AgentCount({ value }) {
  if (!fmt.isNumber(value)) return fmt.NONE;
  return value ? fmt.count(value) : h("span", { class: "text-quiet" }, "0");
}

/** @param {{ run: Run }} props */
function NetCell({ run }) {
  const net = netOf(run);
  return h("span", { class: cx("net", `net--${net}`) }, net === "unknown" ? fmt.NONE : net);
}

/** @param {{ run: Run }} props */
function SessionCell({ run }) {
  const name = runName(run);
  return h("span", { class: "cell-name", title: name }, name);
}

/**
 * The columns every list of runs has, by name
 * @type {Record<"status" | "project" | "title" | "start" | "length" | "network" | "prompts" | "calls" | "failed" | "agents" | "cost", Column<Run>>}
 */
export const RUN_COLUMNS = {
  status: {
    id: "status",
    label: "st",
    text: true,
    sort: (run) => run.status,
    cell: (run) => h(Status, { name: run.status, live: false, short: true }),
  },
  project: {
    id: "project",
    label: "project",
    text: true,
    className: "cell-project",
    sort: (run) => run.project.name.toLowerCase(),
    cell: (run) => run.project.name,
  },
  title: {
    id: "title",
    label: "session",
    text: true,
    link: true,
    className: "cell-title",
    sort: (run) => runName(run).toLowerCase(),
    cell: (run) => h(SessionCell, { run }),
  },
  start: {
    id: "start",
    label: "started",
    sort: (run) => run.start,
    cell: (run) => h(Ago, { epoch: run.start }),
  },
  length: {
    id: "length",
    label: "up",
    numeric: true,
    sort: (run) => runLength(run, serverNow()),
    cell: (run) => h(Length, { run }),
  },
  network: {
    id: "network",
    label: "net",
    text: true,
    sort: (run) => netOf(run),
    cell: (run) => h(NetCell, { run }),
  },
  prompts: {
    id: "prompts",
    label: "prompts",
    numeric: true,
    sort: (run) => run.figures?.prompts,
    cell: (run) => fmt.count(run.figures?.prompts),
  },
  calls: {
    id: "calls",
    label: "calls",
    numeric: true,
    sort: (run) => run.figures?.calls,
    cell: (run) => fmt.count(run.figures?.calls),
  },
  failed: {
    id: "failed",
    label: "fail",
    numeric: true,
    sort: (run) => run.figures?.failed,
    cell: (run) => h(FailedCount, { value: run.figures?.failed }),
  },
  agents: {
    id: "agents",
    label: "agents",
    numeric: true,
    sort: (run) => run.figures?.agents,
    cell: (run) => h(AgentCount, { value: run.figures?.agents }),
  },
  cost: {
    id: "cost",
    label: "cost",
    numeric: true,
    sort: (run) => run.figures?.cost,
    cell: (run) => fmt.cost(run.figures?.cost),
  },
};

/**
 * The latest thing a running run did, as the stream told it: when, who,
 * what, and its lines
 * @param {{ event: TraceEvent }} props
 */
function LatestEvent({ event }) {
  return [
    h(
      "span",
      { class: "text-quiet" },
      `${fmt.time(event.t)} ${event.who} `,
      h("span", { class: "latest__what" }, event.what),
    ),
    h(Lines, {
      lines: event.lines,
      alerts: event.alerts,
      wrong: event.wrong,
      words: [],
      who: event.who,
    }),
  ];
}

/**
 * The tabs and sections a row of a conversation links its page open on,
 * by their labels and the tab each names: its overview first, by none,
 * then the sections of it, that of its subagents where it had any, then
 * its other tabs. What went wrong is linked apart, to the calls that
 * failed.
 * @param {boolean} agents
 * @returns {[string, string | undefined][]}
 */
const tabLinks = (agents) => {
  const [overview, ...others] = TABS;
  return [
    [overview.label, undefined],
    ...sectionsOf({ wrong: false, turns: true, agents }).map(
      (one) => /** @type {[string, string]} */ ([one.label, one.id]),
    ),
    ...others.map((one) => /** @type {[string, string]} */ ([one.label, one.id])),
  ];
};

/**
 * Links to a conversation's page open on each of its sections and tabs,
 * after one to the calls that failed in it where any did. None for a
 * conversation no page opens.
 * @param {{ slug: string, conversation: Pick<ConversationRef, "id" | "opens">, figures?: Pick<ListedFigures, "failed" | "agents"> | null }} props
 */
function TabLinks({ slug, conversation, figures }) {
  if (conversation.opens === false) return null;
  const { id } = conversation;
  const failed = figures?.failed ?? 0;
  return h(
    "span",
    { class: "tab-links" },
    failed
      ? h(
          EventsLink,
          {
            slug,
            id,
            q: EVENT_QUERY.failedCalls,
            title: "The calls that failed",
            className: "text-critical",
          },
          `${fmt.count(failed)} failed`,
        )
      : null,
    tabLinks(Boolean(figures?.agents)).map(([label, tab]) =>
      h("a", { class: "link", href: link.conversation(slug, id, undefined, tab) }, label),
    ),
  );
}

// What is said of figures the dashboard made of a part of a
// conversation's transcripts alone
const CUT_FIGURES = "only the start of its transcripts was read, claude-airlock --trace has it all";

/**
 * All a row of a run holds, as it opens: its conversation's title and
 * last prompt whole, which its cells cut short, its branch and container,
 * when it started and ended, and of one that runs the latest thing it did
 * @param {{ run: Run }} props
 */
export function RunRowDetail({ run }) {
  const own = run.conversation;
  const latest = run.live?.latest;
  return h(Facts, {
    rows: [
      own?.title ? ["title", own.title] : ["session", runName(run)],
      own?.latest && own.latest !== own.title ? ["last prompt", own.latest] : null,
      own?.branch ? ["branch", own.branch] : null,
      ["container", run.container],
      ["started", fmt.fullTime(run.start)],
      run.over ? ["ended", fmt.fullTime(run.over)] : null,
      run.conversations > 1 ? ["conversations", fmt.count(run.conversations)] : null,
      run.figures?.cut ? ["figures", CUT_FIGURES] : null,
      own && own.opens !== false
        ? [
            "open on",
            h(TabLinks, { slug: run.project.slug, conversation: own, figures: run.figures }),
          ]
        : null,
      latest ? ["latest", h(LatestEvent, { event: latest })] : null,
    ],
  });
}

/**
 * All a row of a conversation holds, as it opens: its title and last
 * prompt whole, its branch, its whole id, when it was last written, and
 * of figures that are of a part of its transcripts alone, that they are,
 * and links to its page open on each of its sections and tabs (slug: its
 * project's)
 * @param {{ one: ConversationRef & { figures?: ListedFigures | null }, slug: string }} props
 */
export function ConversationRowDetail({ one, slug }) {
  return h(Facts, {
    rows: [
      ["title", one.title || fmt.NONE],
      one.latest && one.latest !== one.title ? ["last prompt", one.latest] : null,
      one.branch ? ["branch", one.branch] : null,
      ["id", one.id],
      one.opens === false ? ["page", `none, ${TRACE_ALONE.why}`] : null,
      fmt.isNumber(one.last) ? ["written", fmt.fullTime(one.last)] : null,
      one.removed ? ["transcript", "removed, a copy of it is kept"] : null,
      one.figures?.cut ? ["figures", CUT_FIGURES] : null,
      one.opens !== false
        ? ["open on", h(TabLinks, { slug, conversation: one, figures: one.figures })]
        : null,
    ],
  });
}

/** @param {Run} run */
export const runRowClass = (run) => run.status === "cut-short" && "row--serious";

/**
 * How gravely a place a session reached went wrong, none where nothing
 * did: a connection the egress filter denied, one refused or never
 * answered, or a place flagged
 * @param {{ denied: number, refused: number, unanswered: number, flagged: number }} one
 * @returns {Gravity | null}
 */
export const placeGravity = (one) =>
  one.denied || one.refused || one.unanswered ? "critical" : one.flagged ? "serious" : null;
