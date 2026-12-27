// A conversation as --trace tells of it: its figures and its tabs, each
// a card that says what it holds: its overview (see sections.js), its
// events, the commands the sandbox ran, what Claude was told, the files
// and pages it touched, where it connected, what it reached past its
// work, the health of the sandbox and where it is kept. Shown on its own
// page and on the page of the run it belongs to.

import { h } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, isMissing } from "../api.js";
import { Follow } from "../follow.js";
import * as fmt from "../format.js";
import { useAnswer, useTitle } from "../hooks.js";
import { keepTab, link } from "../router.js";
import * as store from "../store.js";
import { EVENT_QUERY } from "../filters.js";
import { kindOf, Timeline } from "../components/events.js";
import { HealthBoard } from "../components/health.js";
import { RecordShelves } from "../components/records.js";
import { Tabs } from "../components/tabs.js";
import {
  Box,
  Command as ShellCommand,
  Empty,
  Facts,
  Loading,
  PageHeader,
  said,
  Stats,
  Status,
  Tag,
} from "../components/ui.js";
import { AccessChecks } from "./conversation/access.js";
import { AgentsSection } from "./conversation/agents.js";
import { Review } from "./conversation/review.js";
import { CommandsTab } from "./conversation/commands.js";
import {
  loneRunOf,
  ONCE_OVER,
  programsLive,
  records,
  runningOf,
  samplesOf,
  useHealth,
} from "./conversation/live.js";
import { NotFound } from "./locked.js";
import { NetworkTab } from "./conversation/net.js";
import { sectionsOf, TABS, tabOpened } from "./conversation/outline.js";
import {
  eventsTitle,
  Failed,
  healthMissing,
  ListBox,
  outsideMarked,
  samplesSaid,
  traceCommand,
  Unlisted,
  useProjectName,
  useTracePart,
} from "./parts.js";
import { briefCards, Sections, tabCards } from "./conversation/sections.js";
import { TimelineSection } from "./conversation/timeline.js";
import { ToldTab } from "./conversation/told.js";
import { ToolsSection } from "./conversation/tools.js";
import { TroublesSection } from "./conversation/troubles.js";
import { TurnsSection } from "./conversation/turns.js";

/** @import { ComponentChildren } from "preact" */
/** @import { TabItem } from "../components/tabs.js" */
/** @import { Stat, Tone } from "../components/ui.js" */
/** @import { Has, PartId, SectionId, TabId } from "./conversation/outline.js" */
/** @import { Opened } from "./parts.js" */
/** @import { Card } from "./conversation/sections.js" */
/** @import { ConversationBrief, Figures, HealthPoint, ListedFigures, ProjectRef, RunRef, TraceAnswer, TraceRead } from "../types" */

// The rows each section of the overview shows of its tables and lists at
// first, the rest on a click
const FIRST_ROWS = 5;
// The items each list of the files tab shows at first, wide enough for
// whole paths
const FIRST_FILES = 40;

/**
 * An answer whose trace was made
 * @typedef {TraceAnswer & { trace: TraceRead }} ReadAnswer
 */

/**
 * Whether the trace of an answer was made, rather than said why it could
 * not be
 * @param {TraceAnswer} answer
 * @returns {answer is ReadAnswer}
 */
const isRead = (answer) => !answer.trace.why;

/**
 * Where a figure leads, and what its link says
 * @typedef {Pick<Stat, "href" | "title">} Lead
 */

/**
 * The figures of a trace, each leading to what makes it up: the turns,
 * the calls that failed or what the tools took, the events that went
 * wrong or all of them, the timeline
 * @param {{ slug: string, id: string, trace: TraceRead, embedded: boolean }} props
 */
function FigureStats({ slug, id, trace, embedded }) {
  const { figures, tally } = trace;
  /**
   * @param {string} what
   * @param {string} q
   * @returns {Lead}
   */
  const into = (what, q) => ({ href: link.events(slug, id, q), title: eventsTitle(what, q) });
  /** @param {string} tab */
  const tabLink = (tab) => link.conversation(slug, id, undefined, tab);
  const turns = tabLink("turns");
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
          ? into("The calls that failed", EVENT_QUERY.failedCalls)
          : { href: tabLink("tools"), title: "What its tools took" },
        tokens: { href: turns, title: "What each turn's steps read, over its turns" },
        cost: { href: turns, title: "What each turn cost" },
      }),
      {
        label: "events",
        value: fmt.count(trace.events),
        detail: tally.wrong ? `${fmt.count(tally.wrong)} wrong` : null,
        tone: tally.wrong ? "serious" : null,
        ...(tally.wrong
          ? into("All that went wrong", EVENT_QUERY.wrong)
          : { href: link.events(slug, id), title: "Its events" }),
      },
      embedded
        ? null
        : {
            label: "span",
            value: fmt.duration(span),
            detail: fmt.isNumber(figures.first) ? `from ${fmt.when(figures.first)}` : null,
            href: tabLink("timeline"),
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
 * those of its trace or those a list has, each leading where its lead
 * says, none where it has none
 * @param {Pick<Figures, "calls" | "failed" | "refused" | "tokens" | "cost">} figures
 * @param {Partial<Record<"calls" | "tokens" | "cost", Lead>>} [leads]
 * @returns {Stat[]}
 */
function spentItems(figures, leads = {}) {
  const tokens = figures.tokens;
  return [
    {
      ...leads.calls,
      label: "calls",
      value: fmt.count(figures.calls),
      detail:
        figures.failed || figures.refused
          ? `${fmt.count(figures.failed)} failed, ${fmt.count(figures.refused)} refused`
          : null,
      tone: /** @type {Tone | null} */ (figures.failed ? "warning" : null),
    },
    {
      ...leads.tokens,
      label: "tokens",
      value: fmt.tokens(tokens.out + tokens.in),
      detail: tokensDetail(tokens),
    },
    {
      ...leads.cost,
      label: "cost",
      value: fmt.cost(figures.cost),
      detail: fmt.isNumber(tokens.steps) ? fmt.plural(tokens.steps, "step") : null,
    },
  ];
}

/**
 * What the conversation changed in each file, then the files written outside the project, the
 * files it read and the searches it made, those outside the project
 * first, and the pages it fetched. root: where the project is.
 * @param {{ slug: string, id: string, trace: TraceRead, root: string, opened: Opened }} props
 */
function FilesTab({ slug, id, trace, root, opened }) {
  const { figures } = trace;
  const { counted } = figures;
  const outside = figures.written_outside;
  return [
    h(Review, { slug, id, trace, root }),
    h(
      "div",
      { class: "boxes boxes--wide files-boxes" },
      h(
        Box,
        {
          title: "written outside the project",
          listed: outside.length,
          all: counted.written_outside.all,
          empty: "nothing",
        },
        outside.length
          ? [
              h(
                "ul",
                { class: "plain" },
                outside.map((name) => h("li", null, name)),
              ),
              h(Unlisted, { all: counted.written_outside.all, listed: outside }),
            ]
          : null,
      ),
      h(ListBox, {
        title: "files read",
        items: outsideMarked(figures.read),
        opened,
        all: counted.read.all,
        empty: "no file was read with Read",
        first: FIRST_FILES,
      }),
      h(ListBox, {
        title: "searched, with Grep and Glob",
        items: outsideMarked(figures.searched),
        opened,
        all: counted.searched.all,
        empty: "no search",
        first: FIRST_FILES,
      }),
      h(ListBox, {
        title: "pages fetched, by host",
        items: figures.pages,
        opened,
        all: counted.pages.all,
        empty: "no page was fetched",
        first: FIRST_FILES,
      }),
    ),
  ];
}

/**
 * The health of a running session whose trace draws none, as the stream
 * says it of the one that runs alone in its project (see useHealth), its
 * time running on to now while followed (tail)
 * @param {{ id: string, points: readonly HealthPoint[], tail: boolean }} props
 */
function LiveHealth({ id, points, tail }) {
  const run = loneRunOf(id);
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
    h(HealthBoard, { points, empty: healthMissing(run), runsOn: tail }),
  ];
}

/**
 * The health board of a conversation's session, with the programs it ran
 * read apart, for the board to say which ran at a time
 * @param {{ slug: string, id: string, trace: TraceRead, tail: boolean, points: readonly HealthPoint[] }} props
 */
function TracedHealth({ slug, id, trace, tail, points }) {
  const { answer } = useTracePart(api.processes, slug, id, trace);
  return h(HealthBoard, {
    points,
    runsOn: tail,
    processes: answer?.programs.length ? answer : null,
  });
}

/**
 * What the health tab says in place of the readings of sessions that ran
 * at once, none of them known for the conversation's own (see OthersSaid,
 * which says that over the tabs): a line through those of both would be
 * of neither. Of what its trace has, whenever that was: the one session
 * that runs now is drawn under it as the stream says it, see HealthTab
 */
function HealthAtOnce() {
  return h(
    "p",
    { class: "unlisted" },
    "Sessions of the project ran at once in this conversation's time: their health is not drawn as one. Each reading is in the events, starting with its container.",
  );
}

/**
 * That processes ended for want of memory, said first of a session's
 * health, whether or not its readings are drawn
 * @param {{ ended: number }} props
 */
function OutOfMemory({ ended }) {
  if (!ended) return null;
  return h(
    "div",
    { class: "alert alert--critical", role: "note" },
    h(
      "p",
      { class: "alert__title" },
      h("span", { "aria-hidden": "true" }, "! "),
      `${fmt.plural(ended, "process", "processes")} ended for want of memory`,
    ),
  );
}

/**
 * The health of a conversation's session. points: as the page shows them,
 * see useHealth, their time running on to now while it is followed (tail)
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, tail: boolean, points: readonly HealthPoint[] }} props
 */
export function HealthTab({ slug, id, trace, live, tail, points }) {
  const health = trace.tally.health;
  const ended = h(OutOfMemory, { ended: health.out_of_memory });
  if (health.at_once) {
    const alone = live && loneRunOf(trace.id);
    return [
      ended,
      h(HealthAtOnce, null),
      alone ? h(LiveHealth, { id: trace.id, points, tail }) : null,
    ];
  }
  if (!health.samples) {
    return [
      ended,
      live
        ? h(LiveHealth, { id: trace.id, points, tail })
        : h(Empty, {
            text: "no health recorded",
            hint: "memory, CPU and processes are recorded with CLAUDE_AIRLOCK_PROC_LOG=1",
          }),
    ];
  }
  const samples = samplesOf(health, points);
  const drawn = points.length < samples ? `, ${fmt.count(points.length)} drawn` : "";
  return [
    ended,
    h("p", { class: "text-quiet" }, `${fmt.plural(samples, "sample")}${drawn}`),
    h(TracedHealth, { slug, id, trace, tail, points }),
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

// How many of the sessions a conversation was written in its record tab
// shows what was kept of, the latest, until the reader asks for them all
const SESSIONS_SHOWN = 3;

/**
 * All that is kept of a conversation on the host, read as its tab opens
 * and again as its trace is made anew (made): its own records, then
 * those of each session it was written in, the latest first
 * @param {{ slug: string, id: string, made: number }} props
 */
function KeptOnHost({ slug, id, made }) {
  const { answer, problem, reload } = useAnswer(
    (signal) => api.conversationRecords(slug, id, signal),
    [slug, id, made],
  );
  const [whole, setWhole] = useState(false);
  if (!answer)
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading where it is kept" });
  const hidden = Math.max(0, answer.runs.length - SESSIONS_SHOWN);
  const runs = whole ? answer.runs : answer.runs.slice(0, SESSIONS_SHOWN);
  return [
    h(RecordShelves, { shelves: answer.records }),
    runs.map(({ run, records: shelves }) =>
      h(
        "section",
        { key: run.id, class: "records__run" },
        h(
          "p",
          { class: "ev__label" },
          "of the session ",
          h("a", { class: "link", href: link.run(run.id) }, run.container),
          h("span", { class: "text-quiet" }, ` ${fmt.when(run.start)}`),
        ),
        h(RecordShelves, { shelves }),
      ),
    ),
    hidden
      ? h(
          "button",
          {
            class: "btn btn--sm records__more",
            type: "button",
            "aria-expanded": whole ? "true" : "false",
            onClick: () => setWhole((was) => !was),
          },
          whole ? "fewer" : `+${fmt.plural(hidden, "earlier session")}`,
        )
      : null,
  ];
}

/**
 * Where a conversation was written and is kept, and the commands that
 * show its trace in a terminal, followed while live
 * @param {{ trace: TraceRead, project: ProjectRef, runs: readonly RunRef[], slug: string, id: string, live: boolean }} props
 */
function RecordTab({ trace, project, runs, slug, id, live }) {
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
    h(KeptOnHost, { slug, id, made: trace.made }),
    h("p", { class: "ev__label" }, "header, as --trace writes it"),
    h(
      "pre",
      { class: "code-block", tabIndex: 0, role: "region", "aria-label": "The header of the trace" },
      trace.header.join("\n"),
    ),
  ];
}

/**
 * What a section of the overview holds, and how many where its card does
 * not say
 * @typedef {{ count?: number, render: () => ComponentChildren }} SectionBody
 */

/**
 * What the panel of a tab holds, and how its tab is shown but its card
 * @typedef {Omit<TabItem, "id" | "label">} TabBody
 */

/** @typedef {Exclude<TabId, "overview">} PanelId */

/**
 * A conversation's tabs, each a card that says what it holds, under what
 * is said over them, and alone on its page under a heading of their own,
 * as they are under the panel of the session's page: the overview, of
 * the sections the conversation has (see Has), then each other tab.
 * @param {{ cards: Record<PartId, Card>, has: Has, sectionOf: (id: SectionId) => SectionBody, panelOf: (id: PanelId) => TabBody, embedded: boolean, tab: string, q: string, onSelect: (id: string) => void, children?: ComponentChildren }} props
 */
function ConversationTabs({
  cards,
  has,
  sectionOf,
  panelOf,
  embedded,
  tab,
  q,
  onSelect,
  children,
}) {
  const sections = sectionsOf(has).map((one) => ({
    ...one,
    ...sectionOf(one.id),
    ...cards[one.id],
  }));
  /** @type {TabBody} */
  const overview = { keep: true, render: () => h(Sections, { items: sections, tab }) };
  const items = TABS.map((one) => ({
    ...one,
    ...(one.id === "overview" ? overview : panelOf(one.id)),
    ...cards[one.id],
  }));
  return [
    embedded ? null : h("h2", { class: "visually-hidden" }, "what it did"),
    children,
    h(Tabs, { items, label: "What the conversation did", initial: tabOpened(tab, q), onSelect }),
  ];
}

// What a panel says while the trace is read
const READING_TRACE = "reading the trace, a long conversation takes a few seconds";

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
  /** @type {SectionBody} */
  const section = { render: () => h(Loading, { label: "reading the trace" }) };
  /** @type {TabBody} */
  const panel = { render: () => h(Loading, { label: READING_TRACE }) };
  return h(
    ConversationTabs,
    {
      cards: briefCards(brief),
      // Of a conversation whose figures are not made, each section it may have
      has: {
        wrong: figures ? figures.failed + figures.refused > 0 : false,
        turns: figures ? figures.prompts > 0 : true,
        agents: figures ? figures.agents > 0 : true,
      },
      sectionOf: () => section,
      panelOf: () => panel,
      embedded,
      tab,
      q,
      onSelect,
    },
    figures ? h(BriefStats, { figures }) : null,
  );
}

/**
 * What is said of the other sessions that ran in a container a session
 * of the conversation's own ran in too, the sessions of a project one
 * after another: when each ran, which is all that tells its events
 * from the conversation's own. Nothing where there is none.
 * @param {TraceRead["others"]["alike"]} alike
 */
function alikeSaid(alike) {
  if (!alike.length) return "";
  const when = alike.map((one) => `${one.name} from ${fmt.when(one.from)} to ${fmt.when(one.to)}`);
  return ` In the events, nothing but its time tells what one did in a container of this conversation's own: ${fmt.listed(when)}.`;
}

/**
 * What is said once over a conversation's tabs of the other sessions of
 * its project that ran in its time. With its own session known, that the
 * tabs leave their record out: its events and its commands alone list
 * it, each line starting with its container, and of one that ran in a
 * container of its own, when: the events do not name a container where
 * the trace has one alone. Where which is its own is not known, that
 * every tab counts what each did. Nothing of a conversation alone in its
 * time.
 * @param {{ others: TraceRead["others"] }} props
 */
export function OthersSaid({ others }) {
  const { sessions, alike, counted } = others;
  if (!counted.all) return null;
  const unnamed = counted.all - sessions.length;
  const named = fmt.listed([...sessions, ...(unnamed > 0 ? [`${fmt.count(unnamed)} more`] : [])]);
  const ran = "ran in this conversation's time";
  const [who, did] =
    counted.all > 1
      ? ["other sessions of the project", "What they did"]
      : ["another session of the project", "What it did"];
  return h(
    "p",
    { class: "unlisted" },
    others.own_known
      ? `${named}, ${who}, ${ran}. ${did}, ${fmt.plural(counted.count, "event")}, is in the events and the commands, each starting with its container, and in no other tab.${alikeSaid(alike)}`
      : `${named}, sessions of the project, ${ran}, and which is its own is not known: every tab counts what ${counted.all > 2 ? "all of them" : "both"} did.`,
  );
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
    // Of the one session of its project that runs, see useHealth
    ...(loneRunOf(trace.id) ? ["health"] : []),
  ];
  const later = filtered ? "the rest" : "its connections";
  const shown =
    run && asItRuns.length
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

/** @typedef {ReturnType<typeof useTrace>} TraceReadings */

/**
 * A trace's figures, then its tabs, each a card that says what it holds.
 * Embedded in the page of its run, which says how long it ran. q: the
 * query of its events, from the page's link. Read again, what it shows
 * changes in place: the tab open, the lists opened in it, the events
 * where the reader is in them and the focus stay. answer: the latest
 * answer of reading, its trace made.
 * @param {{ slug: string, id: string, answer: ReadAnswer, reading: TraceReadings, embedded: boolean, q: string, tab: string }} props
 */
function TraceShown({ slug, id, answer, reading, embedded, q, tab }) {
  const { trace, live, project, runs } = answer;
  const { problem, reload, following, setFollowing } = reading;
  const opened = useRef(/** @type {Opened} */ (new Set())).current;
  // The same log while the trace is not read again, not drawn anew as
  // the stream says more of the session. Followed, it is brought up to
  // each trace as it is read
  const tail = live && following;
  const health = useHealth(trace, tail);
  const timeline = useMemo(
    () => h(Timeline, { slug, id, trace, live, tail, q }),
    [slug, id, trace, live, tail, q],
  );
  /** @type {Record<SectionId, SectionBody>} */
  const sections = {
    wrong: { render: () => h(TroublesSection, { slug, id, trace, first: FIRST_ROWS }) },
    timeline: { render: () => h(TimelineSection, { slug, id, trace, live, tail }) },
    turns: { render: () => h(TurnsSection, { slug, id, trace, live, tail, first: FIRST_ROWS }) },
    agents: {
      count: trace.agents.length,
      render: () => h(AgentsSection, { slug, id, trace, first: FIRST_ROWS }),
    },
    tools: {
      count: trace.figures.calls,
      render: () => h(ToolsSection, { slug, id, trace, first: FIRST_ROWS }),
    },
  };
  /** @type {Record<PanelId, TabBody>} */
  const panels = {
    events: { count: trace.events, keep: true, render: () => timeline },
    commands: { keep: true, render: () => h(CommandsTab, { slug, id, trace, live, tail, opened }) },
    context: { render: () => h(ToldTab, { slug, id, told: trace.told }) },
    files: { render: () => h(FilesTab, { slug, id, trace, root: project.path, opened }) },
    network: {
      count: trace.tally.network.connections,
      render: () => h(NetworkTab, { trace, live }),
    },
    access: {
      render: () => h(AccessChecks, { trace, slug, id, yet: programsLive(trace.id, live) }),
    },
    health: {
      count: samplesOf(trace.tally.health, health),
      render: () => h(HealthTab, { slug, id, trace, live, tail, points: health }),
    },
    record: {
      render: () => h(RecordTab, { trace, project, runs, slug, id, live }),
    },
  };
  return h(
    ConversationTabs,
    {
      cards: tabCards(trace, live, health),
      has: {
        wrong: trace.troubles.events > 0,
        turns: trace.turns.all > 0,
        agents: trace.agents.length > 0,
      },
      sectionOf: (one) => sections[one],
      panelOf: (one) => panels[one],
      embedded,
      tab,
      q,
      // The tab chosen is kept in the page's link, which opens on it again
      onSelect: keepTab,
    },
    h(FigureStats, { slug, id, trace, embedded }),
    h(OthersSaid, { others: trace.others }),
    live
      ? h(LiveBar, {
          trace,
          problem,
          tagged: embedded,
          following,
          onFollow: setFollowing,
          onRefresh: reload,
        })
      : null,
  );
}

/**
 * The body of a conversation as a reading of its trace has it
 * @param {{ slug: string, id: string, trace: TraceReadings, embedded: boolean, q: string, tab: string }} props
 */
function ConversationBody({ slug, id, trace: reading, embedded, q, tab }) {
  const { answer, problem, reload, brief } = reading;
  // The tab chosen while the trace was read, for its page to open on: the
  // link keeps it, but the page is not drawn again as it does
  const [chosen, setChosen] = useState(tab);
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
  } else if (!isRead(answer)) {
    shown = h(Empty, { text: "the trace could not be read", hint: answer.trace.why });
  } else {
    shown = h(TraceShown, { slug, id, answer, reading, embedded, q, tab: chosen });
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
  const title =
    answer?.trace.title || brief?.conversation.title || `conversation ${fmt.shortId(id)}`;
  const last =
    answer && isRead(answer) ? answer.trace.figures.last : (brief?.conversation.last ?? null);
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
