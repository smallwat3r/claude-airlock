// Where the sessions reached, of the machine or of one project: every
// place their captures saw, with what was done there in all, filtered by
// a query (project:api port:443 proto:https is:failed and words of the
// host) and read a page at a time. Each place leads to the sessions that
// reached it. What each session reached is read once it is over, in the
// background: the page asks again while some are not read yet.

import { get } from "../api.js";
import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { keepQuery, link } from "../router.js";
import { cursor, loading, pageHeader, stats, tag } from "../components/ui.js";
import { pagedTable, shownOf } from "../components/paged.js";
import { filterInput, parseQuery, presets } from "../components/search.js";
import { projectHeader } from "./projects.js";
import { MOST_NAMES, MOST_TEXTS, ago, failed, failedCell, titled } from "./parts.js";
import { notFound } from "./locked.js";
import { store } from "../store.js";

const PAGE = 100;
const TYPING_MS = 220;
// How many times a query is read again while some captures are still
// being read
const PENDING_TRIES = 60;
const KEYS = ["project", "port", "proto", "is"];

const PRESETS = [
  { label: "all", query: "" },
  { label: "failed", query: "is:failed" },
  { label: "denied", query: "is:denied" },
  { label: "flagged", query: "is:flagged" },
  { label: "inbound", query: "is:inbound" },
];

// The most projects a place's cell names, the others counted after them,
// and the most its title names
const MOST_PROJECTS_NAMED = 3;
const MOST_PROJECTS_TITLED = 40;

// What the API is asked for a query, see PlaceQuery of queries.py
function askOf(text) {
  const { terms, against, free } = parseQuery(text, KEYS);
  const names = (list) => (list || []).slice(0, MOST_NAMES);
  return {
    project: names(terms.project),
    not_project: names(against.project),
    port: names(terms.port),
    not_port: names(against.port),
    protocol: names(terms.proto),
    not_protocol: names(against.proto),
    is: names(terms.is),
    not_is: names(against.is),
    q: free.slice(0, MOST_TEXTS),
  };
}

// The projects of a place: the first few by name, how many others after
// them, and all of them, or the first MOST_PROJECTS_TITLED, in its title
function projectsCell(projects) {
  const names = projects.map((each) => each.name);
  const others = names.length - MOST_PROJECTS_NAMED;
  const untitled = names.length - MOST_PROJECTS_TITLED;
  const title = names.slice(0, MOST_PROJECTS_TITLED).join(", ") + (untitled > 0 ? `, and ${fmt.count(untitled)} more` : "");
  return h(
    "span",
    { class: "cell-line", title },
    h("span", { class: "cell-name" }, names.slice(0, MOST_PROJECTS_NAMED).join(", ")),
    others > 0 ? h("span", { class: "cell-more" }, `+${fmt.count(others)}`, h("span", { class: "visually-hidden" }, " more")) : null,
  );
}

// A host as a query word: its own, quoted where it has to be
const asWord = (host) => (/^[^\s",]+$/.test(host) ? host : `"${host.replace(/"/g, "")}"`);

function placeColumns(slug) {
  const sessionsOf = (one) => link.runs([slug ? `project:${slug}` : null, `reached:${asWord(one.host)}`].filter(Boolean).join(" "));
  return [
    {
      id: "host",
      label: "host",
      text: true,
      className: "cell-title",
      cell: (one) => h("span", { class: "cell-line" }, h("span", { class: "cell-name", title: one.host }, one.host), one.named ? null : tag("address", { title: "No name was seen for it" })),
    },
    { id: "port", label: "port", numeric: true, cell: (one) => one.port ?? fmt.NONE },
    { id: "protocol", label: "proto", text: true, cell: (one) => one.protocol },
    { id: "sessions", label: "sessions", numeric: true, cell: (one) => h("a", { href: sessionsOf(one), title: "The sessions that reached it", "aria-label": `${fmt.plural(one.sessions, "session")} that reached ${one.host}` }, fmt.count(one.sessions)) },
    slug ? null : { id: "projects", label: "projects", text: true, sortable: true, className: "cell-projects", cell: (one) => projectsCell(one.projects) },
    { id: "connections", label: "conns", numeric: true, cell: (one) => fmt.count(one.connections) },
    { id: "failed", label: "fail", numeric: true, cell: (one) => failedCell(one.refused + one.unanswered) },
    { id: "denied", label: "denied", numeric: true, cell: (one) => failedCell(one.denied) },
    { id: "bytes_out", label: "sent", numeric: true, cell: (one) => fmt.bytes(one.bytes_out) },
    { id: "bytes_in", label: "recv", numeric: true, cell: (one) => fmt.bytes(one.bytes_in) },
    {
      id: "notes",
      label: "notes",
      sortable: false,
      cell: (one) =>
        h(
          "span",
          { class: "tags" },
          one.refused ? tag(`${fmt.count(one.refused)} refused`, { tone: "critical" }) : null,
          one.unanswered ? tag(`${fmt.count(one.unanswered)} no answer`, { tone: "critical" }) : null,
          one.denied ? tag(`${fmt.count(one.denied)} denied`, { tone: "critical" }) : null,
          one.flagged ? tag("flagged", { tone: "serious" }) : null,
          one.inbound ? tag("inbound") : null,
        ),
    },
    { id: "last", label: "last", cell: (one) => ago(one.last) },
  ].filter(Boolean);
}

// What is said of the sessions the places are of: those read, and those
// that tell nothing yet or at all
function sessionsSaid(sessions) {
  const parts = [`of ${fmt.plural(sessions.read, "session")} whose capture was read`];
  if (sessions.pending) parts.push(`${fmt.count(sessions.pending)} still being read, the list fills in`);
  if (sessions.running) parts.push(`${fmt.count(sessions.running)} running, whose capture is read once over`);
  if (sessions.not_recorded) parts.push(`${fmt.count(sessions.not_recorded)} not recorded`);
  if (sessions.not_kept) parts.push(`${fmt.count(sessions.not_kept)} whose capture is no longer kept`);
  if (sessions.left_out) parts.push(`${fmt.count(sessions.left_out)} older left out`);
  if (sessions.places_left_out) parts.push(`${fmt.count(sessions.places_left_out)} places past what is kept of a session`);
  return parts.join(", ");
}

const FIGURES = ["places", "connections", "failed", "denied", "sent"];
const FIGURES_LABEL = "Where the sessions reached";

// What the places come to. Before the first answer, and while what is
// read so far holds no place, each is being read rather than 0.
function figures(answer, reading) {
  if (!answer || (reading && !answer.total)) return stats(FIGURES.map((label) => ({ label, reading: true })), { label: FIGURES_LABEL });
  const totals = answer.totals;
  const failedCount = totals.refused + totals.unanswered;
  return stats(
    [
      { label: "places", value: fmt.count(answer.total), detail: answer.total !== answer.all ? `of ${fmt.count(answer.all)}` : null },
      { label: "connections", value: fmt.count(totals.connections) },
      { label: "failed", value: fmt.count(failedCount), detail: failedCount ? `${fmt.count(totals.refused)} refused, ${fmt.count(totals.unanswered)} no answer` : null, tone: failedCount ? "critical" : null },
      { label: "denied", value: fmt.count(totals.denied), tone: totals.denied ? "critical" : null },
      { label: "sent", value: fmt.bytes(totals.bytes_out), detail: `${fmt.bytes(totals.bytes_in)} recv` },
    ],
    { label: FIGURES_LABEL },
  );
}

function drawn(main, params, scope, head) {
  const slug = params.project || "";
  let text = params.q || "";
  const figuresSlot = h("div", { class: "stats-slot" }, figures(null));
  const counts = h("span", { class: "log-status", role: "status" });
  const note = h("p", { class: "list-note", role: "status" });

  const list = pagedTable({
    path: "/network",
    ask: () => ({ ...askOf(text), slug }),
    rowsOf: (answer) => answer.places,
    scope,
    page: PAGE,
    endless: true,
    caption: "Where the sessions reached",
    sortBy: "last",
    rowKey: (one) => `${one.protocol} ${one.named ? "name" : "address"} ${one.host} ${one.port}`,
    rowClass: (one) => (one.denied || one.refused || one.unanswered) && "row--critical",
    columns: placeColumns(slug),
    empty: () => (text.trim() ? "no place matches" : "no place reached yet"),
    pending: { count: (answer) => answer.sessions.pending, tries: PENDING_TRIES, label: "reading the captures" },
    onAnswer: (answer, shown, reading) => {
      replace(figuresSlot, figures(answer, reading));
      replace(counts, reading && !answer.total ? null : shownOf(shown, answer.total, answer.all, "place"));
      replace(note, sessionsSaid(answer.sessions), reading ? cursor() : null);
    },
  });
  const changed = (value) => {
    text = value;
    bar.sync();
    keepQuery(value);
    list.refresh();
  };
  const filter = filterInput({
    value: text,
    placeholder: `${slug ? "" : "project:api "}port:443 proto:https is:failed -is:inbound words of the host`,
    label: "Filter the places: project:, port:, proto:, is:failed, denied, flagged or inbound, a minus for the opposite, and words of the host",
    delay: TYPING_MS,
    onChange: changed,
  });
  const bar = presets({ items: PRESETS, input: filter.input, known: KEYS, label: "Show places", onChange: changed });
  scope.add(() => filter.stop());
  replace(main, ...head, figuresSlot, h("div", { class: "toolbar" }, bar.element, filter.element, h("div", { class: "toolbar__end" }, counts)), note, list.element);
}

export function network(main, params, scope) {
  titled("network");
  drawn(main, params, scope, [
    pageHeader({
      crumbs: [["airlock", link.overview()], ["network", null]],
      title: "network",
      meta: "every place the sessions of this machine reached, as their captures saw",
    }),
  ]);
}

// The network of a project, under its header: the project as the list of
// them says it, which is all the header shows. The route of the project
// adds up what its conversations come to, reading each of them once.
export function projectNetwork(main, params, scope) {
  titled("network");
  replace(main, loading("reading the project"));
  const load = () =>
    get("/projects", { signal: scope.signal })
      .then((said) => {
        store.nameProjects(said.projects);
        const project = said.projects.find((one) => one.slug === params.project);
        if (!project) {
          notFound(main, { what: "project", hint: "it may be of another state directory", back: ["all projects", link.projects()] });
          return;
        }
        titled(`${project.name} network`);
        drawn(main, params, scope, projectHeader(project, "network"));
      })
      .catch((problem) => failed(main, problem, load));
  load();
}
