// The overview: what the last day came to, what runs now across every
// project of the machine (a row each, as top lists processes), the latest
// sessions that ended, and the log of what the running ones do as they do
// it, which a query filters.

import { Fragment, h } from "preact";
import { useEffect, useState } from "preact/hooks";
import { api, isAbort } from "../api.js";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { useTitle } from "../hooks.js";
import { Icon } from "../icons.js";
import { link } from "../router.js";
import * as store from "../store.js";
import { ActivityLog } from "../components/activity.js";
import { StartButton } from "../components/starting.js";
import { dataTable, rowClick } from "../components/table.js";
import {
  Empty,
  Meter,
  PageHeader,
  Panel,
  RowToggle,
  Sparkline,
  Stats,
  Tag,
  useOpenRows,
} from "../components/ui.js";
import {
  Ago,
  Failed,
  AgentCount,
  FailedCount,
  healthMissing,
  latestHealth,
  Length,
  netOf,
  openTags,
  RUN_COLUMNS,
  runName,
  RunRowDetail,
  runRowClass,
} from "./parts.js";

/** @import { Run, Totals } from "../types" */
/** @import { Stat } from "../components/ui.js" */

// The most ended sessions listed
const RECENT_SHOWN = 15;
// The most notes listed
const NOTES_SHOWN = 20;

const DAY_FIGURES = [
  "running",
  "sessions 24h",
  "prompts 24h",
  "calls 24h",
  "cost 24h",
  "flagged live",
];
const DAY_LABEL = "The last day";

/**
 * What the last day came to, each figure being read until the first
 * payload. Those of conversations are being read while what is read of
 * them so far comes to nothing, rather than 0.
 * @param {{ totals: Totals | null, runs: readonly Run[] }} props
 */
function DayStats({ totals, runs }) {
  if (!totals)
    return h(Stats, {
      items: DAY_FIGURES.map((label) => ({ label, reading: true })),
      label: DAY_LABEL,
    });
  const projects = new Set(
    runs.filter((run) => run.status === "running").map((run) => run.project.slug),
  ).size;
  const unread = totals.partial > 0 && !totals.prompts_day && !totals.calls_day && !totals.cost_day;
  /** @type {Stat[]} */
  const items = [
    {
      label: "running",
      value: fmt.count(totals.running),
      detail: totals.running ? `in ${fmt.plural(projects, "project")}` : null,
      tone: totals.running ? "good" : null,
    },
    {
      label: "sessions 24h",
      value: fmt.count(totals.runs_day),
      detail: `${fmt.count(totals.active_projects)}/${fmt.count(totals.projects)} projects`,
    },
    { label: "prompts 24h", value: fmt.count(totals.prompts_day), reading: unread },
    {
      label: "calls 24h",
      value: fmt.count(totals.calls_day),
      detail: totals.failed_day ? `${fmt.count(totals.failed_day)} failed` : null,
      tone: totals.failed_day ? "warning" : null,
      reading: unread,
    },
    {
      label: "cost 24h",
      value: fmt.cost(totals.cost_day),
      detail: totals.partial ? `${fmt.count(totals.partial)} still read` : null,
      reading: unread,
    },
    {
      label: "flagged live",
      value: fmt.count(totals.alerts_live),
      tone: totals.alerts_live ? "serious" : null,
    },
  ];
  return h(Stats, { items, label: DAY_LABEL });
}

// The columns of the running sessions, as top heads them: each its name,
// and the class of its figures
const RUNNING_HEAD = /** @type {const} */ ([
  ["project", null],
  ["session", null],
  ["up", "num"],
  ["mem", null],
  ["cpu", null],
  ["pids", "num"],
  ["calls", "num"],
  ["fail", "num"],
  ["agents", "num"],
  ["cost", "num"],
  ["net", null],
  ["latest", null],
]);

/**
 * The cells of a running session's row, in the order of RUNNING_HEAD
 * @param {Run} run
 */
function runningCells(run) {
  const point = latestHealth(run);
  const missing = healthMissing(run);
  const figures = run.figures;
  const net = netOf(run);
  const latest = run.live?.latest;
  const name = runName(run);
  return [
    [
      h(
        "span",
        { class: "st st--good st--live" },
        h("span", { class: "st__glyph", "aria-hidden": "true" }, "●"),
      ),
      h("a", { class: "row-link__anchor", href: link.run(run.id) }, run.project.name),
    ],
    h(
      "span",
      { class: "cell-line" },
      h("span", { class: "cell-name", title: name }, name),
      run.terminal ? h("a", { class: "link", href: link.terminal(run.id) }, "terminal") : null,
    ),
    h(Length, { run }),
    point
      ? h(Meter, {
          label: "memory",
          used: point.memory,
          limit: point.memory_limit,
          format: fmt.memory,
          share: false,
        })
      : h("span", { class: "text-quiet", title: missing }, fmt.NONE),
    point
      ? [
          h(Sparkline, {
            values: (run.live?.health ?? []).map((each) => each.cpu),
            label: "CPU",
            max: fmt.isNumber(point.cpus) ? point.cpus * 100 : undefined,
          }),
          h("span", { class: "cpu" }, fmt.percent(point.cpu)),
        ]
      : h("span", { class: "text-quiet" }, fmt.NONE),
    !point
      ? fmt.NONE
      : fmt.isNumber(point.pids_limit)
        ? `${fmt.count(point.pids)}/${fmt.count(point.pids_limit)}`
        : fmt.count(point.pids),
    fmt.count(figures?.calls),
    h(FailedCount, { value: figures?.failed }),
    h(AgentCount, { value: figures?.agents }),
    fmt.cost(figures?.cost),
    [
      h("span", { class: cx("net", `net--${net}`) }, net === "unknown" ? fmt.NONE : net),
      openTags(run.started),
    ],
    latest
      ? h(
          "span",
          {
            class: cx("latest", latest.wrong > 0 && "latest--wrong"),
            title: latest.lines[0] ?? "",
          },
          h("span", { class: "latest__what" }, latest.what),
          " ",
          latest.lines[0] ?? "",
        )
      : h("span", { class: "text-quiet" }, "no activity seen yet"),
  ];
}

/**
 * The running sessions, a row each as top lists processes, each row kept
 * as the stream says more of it: what the reader has focused stays, and
 * a row opened stays open, on all it holds (see RunRowDetail)
 * @param {{ running: readonly Run[] }} props
 */
function RunningTable({ running }) {
  const opened = useOpenRows();
  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { class: "table table--top" },
      h("caption", { class: "visually-hidden" }, "Running sessions"),
      h(
        "thead",
        null,
        h(
          "tr",
          null,
          h(
            "th",
            { scope: "col", class: "cell-toggle" },
            h("span", { class: "visually-hidden" }, "open"),
          ),
          RUNNING_HEAD.map(([name, kind]) =>
            h("th", { scope: "col", class: cx(kind, `col-${name}`) }, name),
          ),
        ),
      ),
      h(
        "tbody",
        null,
        running.map((run) => {
          const open = opened.open.has(run.id);
          return h(
            Fragment,
            { key: run.id },
            h(
              "tr",
              {
                class: cx("row-link", open && "row--open"),
                "data-row": "",
                "data-key": run.id,
                onClick: rowClick(link.run(run.id)),
              },
              h(
                "td",
                { class: "cell-toggle" },
                h(RowToggle, { open, onToggle: () => opened.toggle(run.id) }),
              ),
              runningCells(run).map((cell, at) => {
                const [name, kind] = RUNNING_HEAD[at] ?? ["", null];
                return h("td", { class: cx(kind, `cell-${name}`, `col-${name}`) }, cell);
              }),
            ),
            open
              ? h(
                  "tr",
                  { class: "row-detail", "data-detail": "" },
                  h("td", { colSpan: RUNNING_HEAD.length + 1 }, h(RunRowDetail, { run })),
                )
              : null,
          );
        }),
      ),
    ),
  );
}

/** @param {{ runs: readonly Run[] }} props */
function RecentTable({ runs }) {
  const { status, project, title, start, length, calls, failed, agents, cost } = RUN_COLUMNS;
  return dataTable({
    caption: "Latest sessions that ended",
    rows: runs,
    rowKey: (run) => run.id,
    sortBy: "start",
    // The latest, by when each started: too few to sort otherwise
    columns: [status, project, title, start, length, calls, failed, agents, cost].map((column) => ({
      ...column,
      sortable: false,
    })),
    rowHref: (run) => link.run(run.id),
    rowClass: runRowClass,
    detail: (run) => h(RunRowDetail, { run }),
    empty: "no session has ended yet",
    compact: true,
  });
}

// What the notes are, for they come when nothing on the page says why
function NotesAbout() {
  return h(
    "p",
    { class: "notes__about text-quiet" },
    "the log follows the running sessions from when the dashboard picked them up, as it" +
      " opened or as they started. a note says what that leaves out of the log: of a session" +
      " already running, all but its last few events, or what was read late or could not be" +
      " read. ",
    h("code", null, "claude-airlock --trace"),
    " shows the whole of a session.",
  );
}

function Notes() {
  const notes = store.notes.value;
  if (!notes.length) return null;
  const names = store.names.value;
  return h(
    "details",
    { class: "notes" },
    h(
      "summary",
      null,
      h(Icon, { name: "chevron", className: "chevron" }),
      h(
        "span",
        null,
        `notes ${fmt.count(notes.length)}`,
        h("span", { class: "text-quiet" }, ": what the log leaves out, and why"),
      ),
    ),
    h(NotesAbout, null),
    h(
      "ul",
      { class: "notes__list" },
      notes
        .slice(0, NOTES_SHOWN)
        .map((note) =>
          h(
            "li",
            null,
            h(Ago, { epoch: note.at }),
            " ",
            note.project ? h(Tag, null, names.get(note.project) ?? note.project) : null,
            " ",
            note.text,
          ),
        ),
    ),
  );
}

/** @param {{ q: string }} props */
export function Overview({ q }) {
  useTitle("overview");
  const [problem, setProblem] = useState(/** @type {unknown} */ (null));
  const [reads, setReads] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api.overview(controller.signal).then(
      (payload) => {
        const held = store.runs.value;
        if (!held || held.at <= payload.at) store.setRuns(payload);
      },
      (failed) => {
        if (!isAbort(failed)) setProblem(failed);
      },
    );
    return () => controller.abort();
  }, [reads]);

  const payload = store.runs.value;
  const running = payload ? payload.runs.filter((run) => run.status === "running") : [];
  const ended = payload
    ? payload.runs.filter((run) => run.status !== "running").slice(0, RECENT_SHOWN)
    : null;

  return [
    h(PageHeader, { title: "overview", meta: "every claude-airlock session of this machine" }),
    h(
      "div",
      { class: "stats-slot" },
      problem && !payload
        ? h(Failed, {
            problem,
            retry: () => {
              setProblem(null);
              setReads(reads + 1);
            },
          })
        : h(DayStats, { totals: payload?.totals ?? null, runs: payload?.runs ?? [] }),
    ),
    h(
      Panel,
      {
        title: "running",
        count: h("span", null, payload ? fmt.count(running.length) : null),
        actions: h(StartButton, {
          onStart: () => {
            store.overlay.value = "start";
          },
        }),
        flush: true,
      },
      payload && !running.length
        ? h(Empty, {
            text: "no session is running",
            hint: "sessions started with claude-airlock in any project show here as they start",
          })
        : h(RunningTable, { running }),
    ),
    h(
      "div",
      { class: "split" },
      h(
        Panel,
        {
          title: "ended",
          actions: h("a", { class: "link", href: link.runs() }, "all sessions"),
          flush: true,
        },
        h("div", null, ended ? h(RecentTable, { runs: ended }) : null),
      ),
      h(ActivityLog, {
        q,
        label: "Latest events of the running sessions",
        idle: () =>
          /** @type {const} */ ([
            store.runs.value?.totals.running ? "waiting for activity" : "no session is running",
            "what the running sessions do shows here as they do it",
          ]),
      }),
    ),
    h("div", null, h(Notes, null)),
  ];
}
