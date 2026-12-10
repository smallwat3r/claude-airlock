// The overview: what the last day came to, what runs now across every
// project of the machine (a row each, as top lists processes), the latest
// sessions that ended, and the log of what the running ones do as they do
// it, which a query filters.

import { get } from "../api.js";
import { h, reconcile, replace } from "../dom.js";
import * as fmt from "../format.js";
import { keepQuery, link } from "../router.js";
import { store } from "../store.js";
import { bar, dataTable, empty, pageHeader, panel, sparkline, stats, tag } from "../components/ui.js";
import { filterInput, highlighted, holdsAll, parseQuery } from "../components/search.js";
import { RUN_COLUMNS, ago, failed, failedCell, healthMissing, latestHealth, length, netOf, openTags, runName, runRowClass, titled } from "./parts.js";

// The most lines the log shows, and the most ended sessions listed
const LOG_SHOWN = 120;
const RECENT_SHOWN = 15;
const LOG_KEYS = ["project", "who", "what", "is"];

const DAY_FIGURES = ["running", "sessions 24h", "prompts 24h", "calls 24h", "cost 24h", "flagged live"];
const DAY_LABEL = "The last day";

// What the last day came to, each figure being read until the first
// payload. Those of conversations are being read while what is read of
// them so far comes to nothing, rather than 0.
function dayStats(totals, runs) {
  if (!totals) return stats(DAY_FIGURES.map((label) => ({ label, reading: true })), { label: DAY_LABEL });
  const projects = new Set(runs.filter((run) => run.status === "running").map((run) => run.project.slug)).size;
  const unread = totals.partial > 0 && !totals.prompts_day && !totals.calls_day && !totals.cost_day;
  return stats(
    [
      { label: "running", value: fmt.count(totals.running), detail: totals.running ? `in ${fmt.plural(projects, "project")}` : null, tone: totals.running ? "good" : null },
      { label: "sessions 24h", value: fmt.count(totals.runs_day), detail: `${fmt.count(totals.active_projects)}/${fmt.count(totals.projects)} projects` },
      { label: "prompts 24h", value: fmt.count(totals.prompts_day), reading: unread },
      { label: "calls 24h", value: fmt.count(totals.calls_day), detail: totals.failed_day ? `${fmt.count(totals.failed_day)} failed` : null, tone: totals.failed_day ? "warning" : null, reading: unread },
      { label: "cost 24h", value: fmt.cost(totals.cost_day), detail: totals.partial ? `${fmt.count(totals.partial)} still read` : null, reading: unread },
      { label: "flagged live", value: fmt.count(totals.alerts_live), tone: totals.alerts_live ? "serious" : null },
    ],
    { label: DAY_LABEL },
  );
}

// A running session as a row of top, its cells changed in place as the
// stream says more of it: what the reader has focused stays
const RUNNING_HEAD = [
  ["project", null],
  ["session", null],
  ["up", "num"],
  ["mem", null],
  ["cpu", null],
  ["pids", "num"],
  ["calls", "num"],
  ["fail", "num"],
  ["cost", "num"],
  ["net", null],
  ["latest", null],
];

function runningRow(run) {
  const anchor = h("a", { class: "row-link__anchor", href: link.run(run.id) });
  const cells = RUNNING_HEAD.map(([name, kind]) => h("td", { class: [kind, `cell-${name}`, `col-${name}`] }));
  cells[0].appendChild(h("span", { class: "st st--good st--live" }, h("span", { class: "st__glyph", "aria-hidden": "true" }, "●")));
  cells[0].appendChild(anchor);
  const tr = h("tr", { class: "row-link", dataset: { row: "" } }, cells);
  tr.addEventListener("click", (event) => {
    if (event.target.closest("a, button") || window.getSelection().toString()) return;
    location.hash = link.run(run.id).slice(1);
  });
  const said = new Map();
  // A cell is drawn again only when what it says changed
  const put = (at, key, make) => {
    if (said.get(at) === key) return;
    said.set(at, key);
    replace(cells[at], make());
  };
  const update = (next) => {
    if (anchor.textContent !== next.project.name) anchor.textContent = next.project.name;
    const name = runName(next);
    put(1, name, () => h("span", { class: "cell-name", title: name }, name));
    put(2, next.start, () => length(next));
    const point = latestHealth(next);
    if (point) {
      put(3, `${point.memory}/${point.memory_limit}`, () => bar({ label: "memory", used: point.memory, limit: point.memory_limit, format: fmt.memory, share: false }));
      const values = (next.live?.health || []).map((each) => each.cpu);
      put(4, `${point.t}`, () => [sparkline(values, { label: "CPU", max: fmt.isNumber(point.cpus) ? point.cpus * 100 : undefined }), h("span", { class: "cpu" }, fmt.percent(point.cpu))]);
      put(5, `${point.pids}/${point.pids_limit}`, () => (fmt.isNumber(point.pids_limit) ? `${fmt.count(point.pids)}/${fmt.count(point.pids_limit)}` : fmt.count(point.pids)));
    } else {
      const missing = healthMissing(next);
      put(3, missing, () => h("span", { class: "text-quiet", title: missing }, fmt.NONE));
      put(4, missing, () => h("span", { class: "text-quiet" }, fmt.NONE));
      put(5, missing, () => fmt.NONE);
    }
    const figures = next.figures;
    put(6, figures?.calls, () => fmt.count(figures?.calls));
    put(7, figures?.failed, () => failedCell(figures?.failed));
    put(8, figures?.cost, () => fmt.cost(figures?.cost));
    const open = next.started?.open || [];
    put(9, `${netOf(next)} ${open.join(",")}`, () => [h("span", { class: ["net", `net--${netOf(next)}`] }, netOf(next) === "unknown" ? fmt.NONE : netOf(next)), openTags(next.started)]);
    const latest = next.live?.latest;
    put(10, latest ? `${latest.t}${latest.what}` : "", () =>
      latest
        ? h("span", { class: ["latest", latest.wrong && "latest--wrong"], title: latest.lines[0] || "" }, h("span", { class: "latest__what" }, latest.what), " ", latest.lines[0] || "")
        : h("span", { class: "text-quiet" }, "no activity seen yet"),
    );
  };
  update(run);
  return { element: tr, update };
}

function runningTable() {
  const body = h("tbody");
  const rows = new Map();
  const table = h(
    "table",
    { class: "table table--top" },
    h("caption", { class: "visually-hidden" }, "Running sessions"),
    h("thead", null, h("tr", null, RUNNING_HEAD.map(([name, kind]) => h("th", { scope: "col", class: [kind, `col-${name}`] }, name)))),
    body,
  );
  const update = (running) => {
    for (const id of rows.keys()) if (!running.some((run) => run.id === id)) rows.delete(id);
    reconcile(
      body,
      running,
      (run) => run.id,
      (run) => {
        const made = runningRow(run);
        rows.set(run.id, made);
        return made.element;
      },
      (_element, run) => rows.get(run.id)?.update(run),
    );
  };
  return { element: h("div", { class: "table-wrap" }, table), update };
}

// A line of the log: when, where, who, what, and its first line
function logLine(item, names, words) {
  const event = item.event;
  const where = names.get(item.project) || item.project;
  const target = item.run ? link.run(item.run) : link.project(item.project);
  return h(
    "li",
    { class: ["logline", event.wrong && "logline--wrong"], dataset: { row: "" } },
    h("time", { class: "logline__time", datetime: fmt.isNumber(event.t) ? new Date(event.t * 1000).toISOString() : null, title: fmt.fullTime(event.t) }, fmt.time(event.t)),
    h("a", { class: "logline__project", href: target, "aria-label": `${where}, ${item.run ? "its session" : "the project"}, ${event.who} ${event.what} at ${fmt.time(event.t)}` }, highlighted(where, words)),
    h("span", { class: ["logline__who", `ev__who--${event.who}`] }, event.who),
    h("span", { class: "logline__what" }, event.what),
    h("span", { class: "logline__text", title: event.lines[0] || null }, event.wrong ? h("span", { class: "logline__flag" }, "! ") : null, highlighted(event.lines[0] || "", words)),
  );
}

// The words is: takes for a line that tells of something wrong
const isWrong = (one) => one === "wrong" || one === "failed" || one === "flagged";

// What a query of the log takes: project:, who:, what:, is:wrong, a minus
// for the opposite of each, and words each line holds
function logMatcher(text, names) {
  const { terms, against, free } = parseQuery(text, LOG_KEYS);
  const has = (list, value) => (list || []).some((one) => value.includes(one));
  return (item) => {
    const event = item.event;
    const project = `${names.get(item.project) || ""} ${item.project}`.toLowerCase();
    if (terms.project && !has(terms.project, project)) return false;
    if (has(against.project, project)) return false;
    if (terms.who && !terms.who.includes(event.who)) return false;
    if ((against.who || []).includes(event.who)) return false;
    if (terms.what && !terms.what.includes(event.what)) return false;
    if ((against.what || []).includes(event.what)) return false;
    if ((terms.is || []).some(isWrong) && !event.wrong) return false;
    if ((against.is || []).some(isWrong) && event.wrong) return false;
    if (!free.length) return true;
    if (item.hay === undefined) item.hay = `${project} ${event.who} ${event.what} ${event.lines.join(" ")}`.toLowerCase();
    return holdsAll(item.hay, free);
  };
}

function activityLog(scope, q) {
  let paused = false;
  let waiting = 0;
  let text = q;
  const names = new Map();
  const list = h("ol", { class: "loglines", "aria-label": "Latest events of the running sessions" });
  const count = h("span", { class: "log-status" });
  const pause = h("button", { class: "btn btn--sm", type: "button", "aria-pressed": "false" }, "pause");

  const draw = () => {
    for (const run of store.runs?.runs || []) names.set(run.project.slug, run.project.name);
    const test = logMatcher(text, names);
    const words = parseQuery(text, LOG_KEYS).free;
    const items = [];
    let matched = 0;
    for (const item of store.activity) {
      if (!test(item)) continue;
      matched += 1;
      if (items.length < LOG_SHOWN) items.push(item);
    }
    replace(count, text.trim() ? `${fmt.count(matched)}/${fmt.count(store.activity.length)}` : fmt.count(store.activity.length));
    if (!items.length) {
      const said = text.trim() ? "no line matches" : store.runs?.totals.running ? "waiting for activity" : "no session is running";
      replace(list, h("li", { class: "loglines__empty" }, empty(said, text.trim() ? null : "what the running sessions do shows here as they do it")));
      return;
    }
    if (list.querySelector(".loglines__empty")) replace(list);
    // The words looked for are in what each line shows: made again when
    // they change, kept otherwise
    reconcile(list, items, (item) => `${item.seq}:${words.join(" ")}`, (item) => logLine(item, names, words), () => {});
  };
  const filter = filterInput({
    value: q,
    placeholder: "project:api who:claude what:bash is:wrong words",
    label: "Filter the log: project:, who:, what:, is:wrong, a minus for the opposite, and words",
    delay: 120,
    onChange: (value) => {
      text = value;
      keepQuery(value);
      draw();
    },
  });
  scope.add(filter.stop);
  pause.addEventListener("click", () => {
    paused = !paused;
    pause.setAttribute("aria-pressed", String(paused));
    waiting = 0;
    replace(pause, paused ? "resume" : "pause");
    if (!paused) draw();
  });
  scope.add(
    store.on("activity", () => {
      if (!paused) return draw();
      waiting += 1;
      replace(pause, `resume +${fmt.count(waiting)}`);
    }),
  );
  scope.add(store.on("runs", () => !paused && !store.activity.length && draw()));
  draw();
  return panel(
    { title: "log", className: "panel--log", actions: [count, pause] },
    h("div", { class: "toolbar toolbar--tight" }, filter.element),
    list,
  );
}

function recentTable(runs) {
  const { status, project, title, start, length: up, calls, failed: fail, cost } = RUN_COLUMNS;
  return dataTable({
    caption: "Latest sessions that ended",
    rows: runs,
    sortBy: "start",
    // The latest, by when each started: too few to sort otherwise
    columns: [status, project, title, start, up, calls, fail, cost].map((column) => ({ ...column, sortable: false })),
    rowHref: (run) => link.run(run.id),
    rowClass: runRowClass,
    empty: "no session has ended yet",
    compact: true,
  });
}

export function overview(main, params, scope) {
  titled("overview");
  const day = h("div", { class: "stats-slot" }, dayStats(null));
  const running = runningTable();
  const runningCount = h("span");
  const runningBody = h("div", null, running.element);
  const recentBody = h("div");
  const notes = h("div");
  let recent = null;

  replace(
    main,
    pageHeader({ title: "overview", meta: "every claude-airlock session of this machine" }),
    day,
    panel({ title: "running", count: runningCount, flush: true }, runningBody),
    h(
      "div",
      { class: "split" },
      panel({ title: "ended", actions: h("a", { class: "link", href: link.runs() }, "all sessions"), flush: true }, recentBody),
      activityLog(scope, params.q || ""),
    ),
    notes,
  );

  const drawNotes = () => {
    if (!store.notes.length) return replace(notes);
    replace(
      notes,
      h(
        "details",
        { class: "notes" },
        h("summary", null, `notes ${fmt.count(store.notes.length)}`, h("span", { class: "text-quiet" }, " from following the sessions")),
        h("ul", { class: "notes__list" }, store.notes.slice(0, 20).map((note) => h("li", null, ago(note.at), " ", note.project ? tag(note.project) : null, " ", note.text))),
      ),
    );
  };

  const draw = (payload) => {
    replace(day, dayStats(payload.totals, payload.runs));
    const now = payload.runs.filter((run) => run.status === "running");
    runningCount.textContent = fmt.count(now.length);
    if (!now.length) {
      replace(runningBody, empty("no session is running", "sessions started with claude-airlock in any project show here as they start"));
    } else {
      if (!runningBody.contains(running.element)) replace(runningBody, running.element);
      running.update(now);
    }
    const ended = payload.runs.filter((run) => run.status !== "running").slice(0, RECENT_SHOWN);
    if (!recent) {
      recent = recentTable(ended);
      replace(recentBody, recent.element);
    } else recent.update(ended);
  };

  if (store.runs) draw(store.runs);
  drawNotes();
  scope.add(store.on("runs", draw));
  scope.add(store.on("note", drawNotes));
  get("/overview", { signal: scope.signal })
    .then((payload) => {
      if (!store.runs || store.runs.at <= payload.at) store.setRuns(payload);
    })
    .catch((problem) => failed(day, problem, () => location.reload()));
}
