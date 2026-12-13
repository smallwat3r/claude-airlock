// The projects claude-airlock ran in, and the page of one: its sessions
// and every conversation of it, the two filtered by one query and each
// read a page at a time, then what its conversations did, summed.

import { h } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, isMissing, MOST_TEXTS } from "../api.js";
import * as fmt from "../format.js";
import { useAnswer, useTitle } from "../hooks.js";
import { conversationHref, link } from "../router.js";
import * as store from "../store.js";
import { RankedBars } from "../components/chart.js";
import { pagedTable, shownOf } from "../components/paged.js";
import { FilterInput, holdsAll, parseQuery, useFilter } from "../components/search.js";
import { dataTable } from "../components/table.js";
import {
  Empty,
  Loading,
  PageHeader,
  Panel,
  Stats,
  Status,
  Tag,
  TraceAlone,
} from "../components/ui.js";
import { NotFound } from "./locked.js";
import {
  Ago,
  ConversationRowDetail,
  conversationName,
  Failed,
  AgentCount,
  FailedCount,
  ProjectNav,
  RUN_COLUMNS,
  RUN_KEYS,
  runAsk,
  RunRowDetail,
  runRowClass,
  useRunReloads,
} from "./parts.js";

/** @import { ComponentChildren } from "preact" */
/** @import { RankedItem } from "../components/chart.js" */
/** @import { ConversationsPage, Project, ProjectAnswer, RunsPage } from "../types" */

// How often a project's page asks again for figures still being read, and
// how many times
const PENDING_EVERY = 2500;
const PENDING_TRIES = 12;
// The rows of each list of a project's page, more on a click
const PAGE = 25;
const TYPING_MS = 220;
// The bars each box of what a project's conversations did shows, the
// rest on a click
const MOST_BARS = 10;
// The most of each list the figures of one conversation keep, see
// MOST_MIXED of mix.py
const MOST_MIXED = 40;

/** @param {{ q: string }} props */
export function Projects({ q }) {
  useTitle("projects");
  const filter = useFilter(q, { delay: TYPING_MS });
  const { answer, problem, reload } = useAnswer((signal) => api.projects(signal), []);
  const all = answer?.projects ?? null;
  useEffect(() => {
    if (all) store.nameProjects(all);
  }, [all]);

  const { free } = parseQuery(filter.text);
  const shown = useMemo(() => {
    if (!all || !free.length) return all;
    return all.filter((one) => holdsAll(`${one.name} ${one.path}`.toLowerCase(), free));
  }, [all, free.join(" ")]);

  return [
    h(PageHeader, {
      crumbs: [
        ["airlock", link.overview()],
        ["projects", null],
      ],
      title: "projects",
      meta: "every directory claude-airlock ran a session in",
    }),
    h(
      "div",
      { class: "toolbar" },
      h(FilterInput, {
        filter,
        placeholder: "words of the name or the path",
        label: "Filter the projects by name or path",
      }),
      h(
        "div",
        { class: "toolbar__end" },
        h(
          "span",
          { class: "log-status", role: "status" },
          all && shown && all.length ? `${fmt.count(shown.length)}/${fmt.count(all.length)}` : null,
        ),
      ),
    ),
    h(
      "div",
      null,
      !all
        ? problem
          ? h(Failed, { problem, retry: reload })
          : h(Loading, { label: "reading the projects" })
        : !all.length
          ? h(Empty, {
              text: "no project yet",
              hint: "run claude-airlock in a project and it shows here",
            })
          : dataTable({
              caption: "Projects",
              rows: shown ?? [],
              rowKey: (one) => one.slug,
              sortBy: "last",
              columns: [
                {
                  id: "running",
                  label: "st",
                  numeric: false,
                  sort: (one) => one.running,
                  cell: (one) =>
                    one.running
                      ? h(Status, { name: "running", short: true })
                      : h(Status, { name: "ended", live: false, short: true }),
                },
                {
                  id: "name",
                  label: "project",
                  text: true,
                  link: true,
                  className: "cell-project",
                  sort: (one) => one.name.toLowerCase(),
                  cell: (one) => one.name,
                },
                {
                  id: "path",
                  label: "path",
                  text: true,
                  data: true,
                  className: "cell-path",
                  cell: (one) => h("span", { class: "cell-name", title: one.path }, one.path),
                },
                {
                  id: "runs",
                  label: "sessions",
                  numeric: true,
                  cell: (one) => fmt.count(one.runs),
                },
                {
                  id: "now",
                  label: "running",
                  numeric: true,
                  sort: (one) => one.running,
                  cell: (one) =>
                    one.running
                      ? h("span", { class: "text-good" }, fmt.count(one.running))
                      : h("span", { class: "text-quiet" }, "0"),
                },
                {
                  id: "cut_short",
                  label: "cut",
                  numeric: true,
                  cell: (one) =>
                    one.cut_short
                      ? h("span", { class: "text-serious" }, fmt.count(one.cut_short))
                      : h("span", { class: "text-quiet" }, "0"),
                },
                {
                  id: "last",
                  label: "last",
                  sort: (one) => one.last,
                  cell: (one) =>
                    one.running
                      ? h("span", { class: "text-good" }, "now")
                      : h(Ago, { epoch: one.last }),
                },
              ],
              rowHref: (one) => link.project(one.slug),
              empty: "no project matches",
            }),
    ),
  ];
}

/**
 * The head of a project's pages: where it is, its name, and its pages
 * @param {{ project: Project, current: "sessions" | "network" }} props
 */
export function ProjectHeader({ project, current }) {
  return [
    h(PageHeader, {
      crumbs: [
        ["airlock", link.overview()],
        ["projects", link.projects()],
        [project.name, null],
      ],
      title: project.name,
      status: project.running ? h(Status, { name: "running" }) : null,
      meta: h("span", { class: "head__path" }, project.path),
    }),
    h(ProjectNav, { slug: project.slug, current }),
  ];
}

/**
 * The figures of a project. reading: whether they are still being read,
 * and asked for again
 * @param {{ said: ProjectAnswer, reading: boolean }} props
 */
function ProjectFigures({ said, reading }) {
  const one = said.project;
  const totals = said.totals;
  const partly = said.pending ? `${fmt.count(said.pending)} still read` : null;
  // Totals of no conversation read yet say nothing, not 0
  const unread = reading && said.pending === said.conversations;
  return h(Stats, {
    label: "This project",
    items: [
      { label: "running", value: fmt.count(one.running), tone: one.running ? "good" : null },
      {
        label: "sessions",
        value: fmt.count(one.runs),
        detail: one.cut_short ? `${fmt.count(one.cut_short)} cut short` : null,
        tone: one.cut_short ? "serious" : null,
      },
      { label: "conversations", value: fmt.count(said.conversations) },
      {
        label: "calls",
        value: fmt.count(totals.calls),
        detail: totals.failed ? `${fmt.count(totals.failed)} failed` : partly,
        tone: totals.failed ? "warning" : null,
        reading: unread,
      },
      { label: "cost", value: fmt.cost(totals.cost), detail: partly, reading: unread },
    ],
  });
}

/**
 * A box of a list of what a project's conversations did, the most first
 * @param {{ title: string, items: readonly RankedItem[], all: number, empty: string }} props
 */
function SumBox({ title, items, all, empty }) {
  const count =
    all > items.length ? `${fmt.count(items.length)} of ${fmt.count(all)}` : fmt.count(all);
  return h(
    "section",
    { class: "box" },
    h(
      "h3",
      { class: "box__title" },
      title,
      items.length ? h("span", { class: "box__count" }, count) : null,
    ),
    items.length
      ? h(RankedBars, { items, label: title, most: MOST_BARS, all })
      : h("p", { class: "text-quiet" }, empty),
  );
}

/**
 * A path as a project's page says it: from the project where it is in
 * it, whole in its title
 * @param {string} path
 * @param {string} root
 * @returns {Pick<RankedItem, "name" | "title">}
 */
export function pathIn(path, root) {
  const within = root && path.startsWith(`${root.replace(/\/+$/, "")}/`);
  return within
    ? { name: path.slice(root.replace(/\/+$/, "").length + 1), title: path }
    : { name: path };
}

/**
 * What the conversations of a project did, summed as --trace stats sums
 * them: the calls of each tool, the files written, those outside the
 * project first and marked, the files read outside it and the hosts
 * pages were fetched from. Asked for again as the figures of more of
 * them are made (reloads). root: where the project is, its files said
 * from there.
 * @param {{ slug: string, root: string, reloads: number }} props
 */
function ProjectStatsPanel({ slug, root, reloads }) {
  const { answer, problem, reload } = useAnswer(
    (signal) => api.projectStats(slug, signal),
    [slug, reloads],
  );
  /** @type {ComponentChildren} */
  let shown;
  if (!answer) {
    shown = problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "summing its conversations" });
  } else if (!answer.conversations) {
    shown = h(Empty, {
      text: answer.pending ? "its conversations are still read" : "no conversation",
    });
  } else {
    const { counted } = answer;
    const pending = answer.pending ? `, ${fmt.count(answer.pending)} still read` : "";
    shown = [
      h(
        "p",
        { class: "text-quiet" },
        `of ${fmt.plural(answer.conversations, "conversation")}${pending}, each its ${MOST_MIXED} most of each list`,
      ),
      h(
        "div",
        { class: "boxes" },
        h(SumBox, {
          title: "tool calls",
          items: answer.by_tool.map(({ name, count }) => ({ name, value: count })),
          all: counted.by_tool,
          empty: "no tool was called",
        }),
        h(SumBox, {
          title: "files written",
          items: answer.written.map(({ name, count, outside }) => ({
            ...pathIn(name, root),
            value: count,
            wrong: outside
              ? { gravity: /** @type {const} */ ("warning"), tag: "outside" }
              : undefined,
          })),
          all: counted.written,
          empty: "no file was written",
        }),
        h(SumBox, {
          title: "files read outside the project",
          items: answer.read_outside.map(({ name, count }) => ({ name, value: count })),
          all: counted.read_outside,
          empty: "none",
        }),
        h(SumBox, {
          title: "pages fetched, by host",
          items: answer.pages.map(({ name, count }) => ({ name, value: count })),
          all: counted.pages,
          empty: "no page was fetched",
        }),
      ),
    ];
  }
  return h(Panel, { title: "what its conversations did" }, shown);
}

/**
 * How many rows a list of a project shows, of how many
 * @typedef {{ total: number, all: number, shown: number }} Shown
 */

/** @param {{ project: string, q: string }} props */
export function ProjectPage({ project: slug, q }) {
  const filter = useFilter(q, { delay: TYPING_MS });
  const {
    answer: said,
    problem,
    reload,
  } = useAnswer((signal) => api.project(slug, signal), [slug]);
  const [runsShown, setRunsShown] = useState(/** @type {Shown | null} */ (null));
  const [conversationsShown, setConversationsShown] = useState(/** @type {Shown | null} */ (null));
  const [pendingReloads, setPendingReloads] = useState(0);
  const tries = useRef(0);
  useTitle(said?.project.name ?? "project");

  // Figures are read in the background: ask again while some are not, a
  // few times
  const reading = Boolean(said && said.pending > 0 && tries.current < PENDING_TRIES);
  useEffect(() => {
    if (!reading) return undefined;
    const timer = setTimeout(() => {
      tries.current += 1;
      reload();
      setPendingReloads((count) => count + 1);
    }, PENDING_EVERY);
    return () => clearTimeout(timer);
  }, [said]);

  // Its sessions are read again as one of them starts or ends
  const runReloads = useRunReloads((run) => run.project.slug === slug);
  useEffect(() => {
    if (runReloads) reload();
  }, [runReloads]);

  if (!said) {
    if (isMissing(problem)) {
      return h(NotFound, {
        what: "project",
        hint: "it may be of another state directory",
        back: ["all projects", link.projects()],
      });
    }
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading the project" });
  }

  /**
   * @param {(shown: Shown) => void} set
   * @returns {(answer: RunsPage | ConversationsPage, shown: number) => void}
   */
  const counted = (set) => (answer, shown) => set({ total: answer.total, all: answer.all, shown });
  const countOf = (/** @type {Shown | null} */ shown) =>
    h("span", null, shown ? shownOf(shown.shown, shown.total, shown.all) : null);
  const { status, title, start, length, network, calls, failed, agents, cost } = RUN_COLUMNS;

  return [
    h(ProjectHeader, { project: said.project, current: "sessions" }),
    h(
      "div",
      { class: "stats-slot" },
      problem ? h(Failed, { problem, retry: reload }) : h(ProjectFigures, { said, reading }),
    ),
    h(
      "div",
      { class: "toolbar" },
      h(FilterInput, {
        filter,
        placeholder: "status:running net:open reached:pypi.org words of a title, a branch or an id",
        label: "Filter the sessions and conversations of this project",
      }),
    ),
    h(
      Panel,
      { title: "sessions", count: countOf(runsShown), flush: true },
      // One query over both lists: status:, net:, reached: are of
      // sessions, the words of both
      pagedTable({
        read: api.runs,
        ask: { ...runAsk(filter.text), slug },
        rowsOf: (answer) => answer.runs,
        rowKey: (run) => run.id,
        onAnswer: counted(setRunsShown),
        page: PAGE,
        reloads: pendingReloads + runReloads,
        caption: "Sessions of this project",
        sortBy: "start",
        columns: [status, title, start, length, network, calls, failed, agents, cost],
        rowHref: (run) => link.run(run.id),
        rowClass: runRowClass,
        detail: (run) => h(RunRowDetail, { run }),
        empty: "no session matches",
        compact: true,
      }),
    ),
    h(
      Panel,
      { title: "conversations", count: countOf(conversationsShown), flush: true },
      pagedTable({
        read: (asked, signal) => api.conversations(slug, asked, signal),
        ask: { q: parseQuery(filter.text, RUN_KEYS).free.slice(0, MOST_TEXTS) },
        rowsOf: (answer) => answer.conversations,
        rowKey: (each) => each.id,
        onAnswer: counted(setConversationsShown),
        page: PAGE,
        reloads: pendingReloads,
        caption: "Conversations of this project",
        sortBy: "last",
        columns: [
          {
            id: "title",
            label: "conversation",
            text: true,
            className: "cell-title",
            cell: (each) =>
              h(
                "span",
                { class: "cell-line" },
                h(
                  "span",
                  { class: "cell-name", title: conversationName(each) },
                  conversationName(each),
                ),
                each.live ? h(Tag, { tone: "good" }, "live") : null,
                each.removed ? h(Tag, null, "removed") : null,
                h(TraceAlone, { conversation: each }),
              ),
          },
          {
            id: "id",
            label: "id",
            text: true,
            data: true,
            sortable: false,
            cell: (each) => h("span", { class: "text-quiet" }, fmt.shortId(each.id)),
          },
          {
            id: "branch",
            label: "branch",
            text: true,
            data: true,
            cell: (each) => each.branch || fmt.NONE,
          },
          { id: "last", label: "written", cell: (each) => h(Ago, { epoch: each.last }) },
          {
            id: "prompts",
            label: "prompts",
            numeric: true,
            cell: (each) => fmt.count(each.figures?.prompts),
          },
          {
            id: "calls",
            label: "calls",
            numeric: true,
            cell: (each) => fmt.count(each.figures?.calls),
          },
          {
            id: "failed",
            label: "fail",
            numeric: true,
            cell: (each) => h(FailedCount, { value: each.figures?.failed }),
          },
          {
            id: "agents",
            label: "agents",
            numeric: true,
            cell: (each) => h(AgentCount, { value: each.figures?.agents }),
          },
          {
            id: "cost",
            label: "cost",
            numeric: true,
            cell: (each) => fmt.cost(each.figures?.cost),
          },
          { id: "bytes", label: "size", numeric: true, cell: (each) => fmt.bytes(each.bytes) },
        ],
        rowHref: (each) => conversationHref(slug, each),
        detail: (one) => h(ConversationRowDetail, { one, slug }),
        empty: "no conversation matches",
        compact: true,
      }),
      said.left_out
        ? h(
            "p",
            { class: "unlisted" },
            `the latest ${fmt.count(said.conversations)} are listed, ${fmt.count(said.left_out)} older are not: claude-airlock --trace list has them`,
          )
        : null,
    ),
    h(ProjectStatsPanel, { slug, root: said.project.path, reloads: pendingReloads }),
  ];
}
