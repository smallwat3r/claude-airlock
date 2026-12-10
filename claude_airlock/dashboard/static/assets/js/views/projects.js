// The projects claude-airlock ran in, and the page of one: its sessions
// and every conversation of it, the two filtered by one query and each
// read a page at a time.

import { get } from "../api.js";
import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { keepQuery, link } from "../router.js";
import { store } from "../store.js";
import { dataTable, empty, loading, pageHeader, panel, stats, status, tag } from "../components/ui.js";
import { pagedTable, shownOf } from "../components/paged.js";
import { filterInput, holdsAll, parseQuery } from "../components/search.js";
import { MOST_TEXTS, RUN_COLUMNS, RUN_KEYS, ago, failed, failedCell, projectNav, runAsk, runRowClass, titled } from "./parts.js";
import { notFound } from "./locked.js";

// How often a project's page asks again for figures still being read, and
// how many times
const PENDING_EVERY = 2500;
const PENDING_TRIES = 12;
// The rows of each list of a project's page, more on a click
const PAGE = 25;
const TYPING_MS = 220;

// A test of the words of a query over a text each item has, none when
// there is no word
function wordsTest(text, known, hayOf) {
  const { free } = parseQuery(text, known);
  if (!free.length) return null;
  const hays = new WeakMap();
  return (item) => {
    let hay = hays.get(item);
    if (hay === undefined) {
      hay = hayOf(item).toLowerCase();
      hays.set(item, hay);
    }
    return holdsAll(hay, free);
  };
}

export function projects(main, params, scope) {
  titled("projects");
  const body = h("div", null, loading("reading the projects"));
  const counts = h("span", { class: "log-status", role: "status" });
  let all = [];
  let table = null;
  let text = params.q || "";
  const refilter = () => {
    if (!table) return;
    const shown = table.filter(wordsTest(text, [], (one) => `${one.name} ${one.path}`));
    replace(counts, `${fmt.count(shown)}/${fmt.count(all.length)}`);
  };
  const filter = filterInput({
    value: text,
    placeholder: "words of the name or the path",
    label: "Filter the projects by name or path",
    delay: TYPING_MS,
    onChange: (value) => {
      text = value;
      keepQuery(value);
      refilter();
    },
  });
  scope.add(() => filter.stop());
  replace(
    main,
    pageHeader({ crumbs: [["airlock", link.overview()], ["projects", null]], title: "projects", meta: "every directory claude-airlock ran a session in" }),
    h("div", { class: "toolbar" }, filter.element, h("div", { class: "toolbar__end" }, counts)),
    body,
  );
  const load = () =>
    get("/projects", { signal: scope.signal })
      .then((answer) => {
        all = answer.projects;
        store.nameProjects(all);
        if (!all.length) {
          replace(body, empty("no project yet", "run claude-airlock in a project and it shows here"));
          return;
        }
        table = dataTable({
          caption: "Projects",
          rows: all,
          sortBy: "last",
          rowKey: (one) => one.slug,
          columns: [
            { id: "running", label: "st", numeric: false, sort: (one) => one.running, cell: (one) => (one.running ? status("running", { short: true }) : status("ended", { live: false, short: true })) },
            { id: "name", label: "project", text: true, link: true, className: "cell-project", sort: (one) => one.name.toLowerCase(), cell: (one) => one.name },
            { id: "path", label: "path", text: true, className: "cell-path", cell: (one) => h("span", { class: "cell-name", title: one.path }, one.path) },
            { id: "runs", label: "sessions", numeric: true, cell: (one) => fmt.count(one.runs) },
            { id: "now", label: "running", numeric: true, sort: (one) => one.running, cell: (one) => (one.running ? h("span", { class: "text-good" }, fmt.count(one.running)) : h("span", { class: "text-quiet" }, "0")) },
            { id: "cut_short", label: "cut", numeric: true, cell: (one) => (one.cut_short ? h("span", { class: "text-serious" }, fmt.count(one.cut_short)) : h("span", { class: "text-quiet" }, "0")) },
            { id: "last", label: "last", sort: (one) => one.last, cell: (one) => (one.running ? h("span", { class: "text-good" }, "now") : ago(one.last)) },
          ],
          rowHref: (one) => link.project(one.slug),
          empty: "no project matches",
        });
        replace(body, table.element);
        refilter();
      })
      .catch((problem) => failed(body, problem, load));
  load();
}

function conversationName(each) {
  return each.title || each.latest || fmt.shortId(each.id);
}

// The head of a project's pages: where it is, its name, and its pages
export function projectHeader(one, current) {
  return [
    pageHeader({
      crumbs: [["airlock", link.overview()], ["projects", link.projects()], [one.name, null]],
      title: one.name,
      status: one.running ? status("running") : null,
      meta: h("span", { class: "head__path" }, one.path),
    }),
    projectNav(one.slug, current),
  ];
}

export function project(main, params, scope) {
  titled("project");
  replace(main, loading("reading the project"));
  const slug = params.project;
  let tries = 0;
  let timer = 0;
  let text = params.q || "";
  let drawn = false;
  const figures = h("div", { class: "stats-slot" });
  const runsCount = h("span");
  const conversationsCount = h("span");
  const counted = (into) => (answer, shown) => {
    into.textContent = shownOf(shown, answer.total, answer.all);
  };

  // One query over both lists: status:, net:, reached: are of sessions,
  // the words of both
  const { status: st, title, start, length, network, calls: callsColumn, failed: fail, cost: costColumn } = RUN_COLUMNS;
  const runsList = pagedTable({
    path: "/runs",
    ask: () => ({ ...runAsk(text), slug }),
    rowsOf: (answer) => answer.runs,
    onAnswer: counted(runsCount),
    scope,
    page: PAGE,
    caption: "Sessions of this project",
    sortBy: "start",
    columns: [st, title, start, length, network, callsColumn, fail, costColumn],
    rowHref: (run) => link.run(run.id),
    rowClass: runRowClass,
    empty: "no session matches",
    compact: true,
  });
  const conversationsList = pagedTable({
    path: `/projects/${encodeURIComponent(slug)}/conversations`,
    ask: () => ({ q: parseQuery(text, RUN_KEYS).free.slice(0, MOST_TEXTS) }),
    rowsOf: (answer) => answer.conversations,
    onAnswer: counted(conversationsCount),
    scope,
    page: PAGE,
    caption: "Conversations of this project",
    sortBy: "last",
    columns: [
      { id: "title", label: "conversation", text: true, className: "cell-title", cell: (each) => h("span", { class: "cell-line" }, h("span", { class: "cell-name", title: conversationName(each) }, conversationName(each)), each.live ? tag("live", { tone: "good" }) : null, each.removed ? tag("removed") : null) },
      { id: "id", label: "id", text: true, sortable: false, cell: (each) => h("span", { class: "text-quiet" }, fmt.shortId(each.id)) },
      { id: "branch", label: "branch", text: true, cell: (each) => each.branch || fmt.NONE },
      { id: "last", label: "written", cell: (each) => ago(each.last) },
      { id: "prompts", label: "prompts", numeric: true, cell: (each) => fmt.count(each.figures?.prompts) },
      { id: "calls", label: "calls", numeric: true, cell: (each) => fmt.count(each.figures?.calls) },
      { id: "failed", label: "fail", numeric: true, cell: (each) => failedCell(each.figures?.failed) },
      { id: "cost", label: "cost", numeric: true, cell: (each) => fmt.cost(each.figures?.cost) },
      { id: "bytes", label: "size", numeric: true, cell: (each) => fmt.bytes(each.bytes) },
    ],
    rowHref: (each) => link.conversation(slug, each.id),
    empty: "no conversation matches",
    compact: true,
  });
  const filter = filterInput({
    value: text,
    placeholder: "status:running net:open reached:pypi.org words of a title, a branch or an id",
    label: "Filter the sessions and conversations of this project",
    delay: TYPING_MS,
    onChange: (value) => {
      text = value;
      keepQuery(value);
      runsList.refresh();
      conversationsList.refresh();
    },
  });
  scope.add(() => {
    filter.stop();
    clearTimeout(timer);
  });

  // reading: whether figures are still being read, and asked for again
  const draw = (said, reading) => {
    const one = said.project;
    titled(one.name);
    const totals = said.totals;
    const partly = said.pending ? `${fmt.count(said.pending)} still read` : null;
    // Totals of no conversation read yet say nothing, not 0
    const unread = reading && said.pending === said.conversations;
    replace(
      figures,
      stats(
        [
          { label: "running", value: fmt.count(one.running), tone: one.running ? "good" : null },
          { label: "sessions", value: fmt.count(one.runs), detail: one.cut_short ? `${fmt.count(one.cut_short)} cut short` : null, tone: one.cut_short ? "serious" : null },
          { label: "conversations", value: fmt.count(said.conversations) },
          { label: "calls", value: fmt.count(totals.calls), detail: totals.failed ? `${fmt.count(totals.failed)} failed` : partly, tone: totals.failed ? "warning" : null, reading: unread },
          { label: "cost", value: fmt.cost(totals.cost), detail: partly, reading: unread },
        ],
        { label: "This project" },
      ),
    );
    if (drawn) return;
    drawn = true;
    replace(
      main,
      ...projectHeader(one, "sessions"),
      figures,
      h("div", { class: "toolbar" }, filter.element),
      panel({ title: "sessions", count: runsCount, flush: true }, runsList.element),
      panel({ title: "conversations", count: conversationsCount, flush: true }, conversationsList.element),
    );
  };

  const load = () =>
    get(`/projects/${encodeURIComponent(slug)}`, { signal: scope.signal })
      .then((said) => {
        // Figures are read in the background: ask again while some are
        // not, a few times
        const reading = said.pending > 0 && tries < PENDING_TRIES;
        draw(said, reading);
        if (reading) {
          tries += 1;
          timer = setTimeout(() => {
            load();
            runsList.reload();
            conversationsList.reload();
          }, PENDING_EVERY);
        }
      })
      .catch((problem) => {
        if (problem.status === 404) {
          drawn = false;
          notFound(main, { what: "project", hint: "it may be of another state directory", back: ["all projects", link.projects()] });
          return;
        }
        // Once drawn, a failure is said where the figures are, the lists kept
        failed(drawn ? figures : main, problem, load);
      });
  load();

  // Its sessions are read again as one of them starts or ends
  const runningOf = (payload) =>
    payload.runs
      .filter((run) => run.project.slug === slug && run.status === "running")
      .map((run) => run.id)
      .join(",");
  let running = store.runs ? runningOf(store.runs) : null;
  scope.add(
    store.on("runs", (payload) => {
      const now = runningOf(payload);
      if (running !== null && now !== running) {
        load();
        runsList.reload();
      }
      running = now;
    }),
  );
}
