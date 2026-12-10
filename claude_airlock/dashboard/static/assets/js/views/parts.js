// What several pages say of a run the same way: its name, its length, how
// its sandbox was started, the latest of its health, the commands that
// reach it from a terminal, and what a filter of runs asks the API for.

import { get, Locked } from "../api.js";
import { store } from "../store.js";
import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { command, errorState, status, tag } from "../components/ui.js";
import { parseQuery } from "../components/search.js";
import { link } from "../router.js";

export function runName(run) {
  return run.conversation?.title || run.conversation?.latest || `session of ${fmt.when(run.start)}`;
}

function runLength(run, now = Date.now() / 1000) {
  const end = run.status === "running" ? now : run.over;
  return fmt.isNumber(end) ? end - run.start : null;
}

// A time that says how long ago it was, kept current by the ticker
export function ago(epoch) {
  const known = fmt.isNumber(epoch);
  return h("time", { class: "ago", datetime: known ? new Date(epoch * 1000).toISOString() : null, title: fmt.fullTime(epoch), dataset: known ? { ago: epoch } : null }, fmt.ago(epoch));
}

// A length that runs on while its run does, kept current by the ticker
export function length(run) {
  const element = h("span", { class: "length" }, fmt.duration(runLength(run)));
  if (run.status === "running") element.dataset.since = String(run.start);
  return element;
}

// How a run reached the network, in a word a query can ask for
export function netOf(run) {
  const started = run.started;
  if (!started) return "unknown";
  return started.net_filter ? "filtered" : "open";
}

export function networkTag(started) {
  if (!started) return tag("net ?", { title: "How it was started is not recorded" });
  if (!started.net_filter) return tag("net open", { tone: "warning", title: "The sandbox reaches any host" });
  return tag(started.net_ask ? "net filtered+ask" : "net filtered", { tone: "good", title: "Egress goes through the allow list" });
}

// What is open to the session that is closed by default: each is a door
// out of the sandbox, worth seeing at a glance
export function openTags(started) {
  return (started?.open || []).map((name) => tag(name, { tone: "warning", title: "Open to this session, closed by default" }));
}

// The latest point of a run's health, as the live feed saw it
export function latestHealth(run) {
  const points = run.live?.health || [];
  return points.length ? points[points.length - 1] : null;
}

function healthRecorded(run) {
  return (run.started?.recorded || []).some((what) => what === "processes" || what === "memory and CPU use");
}

export function healthMissing(run) {
  return healthRecorded(run) ? "waiting for the first sample" : "not recorded (CLAUDE_AIRLOCK_PROC_LOG)";
}

// A text as a POSIX shell reads it whole, for the commands to copy
function shellQuoted(text) {
  return /^[A-Za-z0-9_./:@%+=,-]+$/.test(text) ? text : `'${text.replace(/'/g, "'\\''")}'`;
}

export function runCommand(run) {
  if (!run.conversation) return null;
  const id = fmt.shortId(run.conversation.id);
  const follow = run.status === "running" ? " --follow" : "";
  return command(`cd ${shellQuoted(run.project.path)} && claude-airlock --trace ${id}${follow}`);
}

export function titled(text) {
  document.title = `${text} - airlock`;
}

// What a page does when it cannot load: the locked page when the key is
// missing, the error in place otherwise
export function failed(container, problem, retry) {
  if (problem?.name === "AbortError") return;
  if (problem instanceof Locked) {
    location.hash = "/locked";
    return;
  }
  replace(container, errorState(problem, retry));
}

// The name of a project, by its slug: as the store knows it, or once the
// list of projects said it
export async function projectName(slug, signal) {
  if (store.names.has(slug)) return store.names.get(slug);
  try {
    const answer = await get("/projects", { signal });
    store.nameProjects(answer.projects);
  } catch {
    return slug;
  }
  return store.names.get(slug) || slug;
}

// The cell of a run's name, its project under it where a list is of
// several
function sessionCell(run) {
  const name = runName(run);
  return h("span", { class: "cell-name", title: name }, name);
}

const STATUS_WORDS = { cut: "cut-short", cutshort: "cut-short", short: "cut-short", live: "running", run: "running", up: "running", done: "ended", over: "ended" };
const statusWord = (word) => STATUS_WORDS[word] || word;

// Past these the server refuses a query, see MOST_NAMES of web/params.py
// and MOST_TEXTS of queries.py
export const MOST_NAMES = 50;
export const MOST_TEXTS = 20;

// The keys a filter of runs knows
export const RUN_KEYS = ["status", "net", "project", "reached"];

// What the API is asked for a query of runs (see RunQuery of queries.py):
// status:running (or cut, ended), net:open (or filtered), project:name,
// reached:host, a minus before any for its opposite, and words each found
// in the project, the container or the conversation
export function runAsk(text) {
  const { terms, against, free } = parseQuery(text, RUN_KEYS);
  const names = (list, word = (one) => one) => (list || []).map(word).slice(0, MOST_NAMES);
  return {
    status: names(terms.status, statusWord),
    not_status: names(against.status, statusWord),
    net: names(terms.net),
    not_net: names(against.net),
    project: names(terms.project),
    not_project: names(against.project),
    reached: names(terms.reached),
    not_reached: names(against.reached),
    q: free.slice(0, MOST_TEXTS),
  };
}

// The pages of a project, as links that read as tabs
export function projectNav(slug, current) {
  const pages = [
    ["sessions", "sessions and conversations", link.project(slug)],
    ["network", "network", link.projectNetwork(slug)],
  ];
  return h(
    "nav",
    { class: "subnav", "aria-label": "Of this project" },
    pages.map(([id, label, href]) => h("a", { class: "subnav__link", href, "aria-current": id === current ? "page" : null }, label)),
  );
}

// The columns every list of runs has, by name
export const RUN_COLUMNS = {
  status: { id: "status", label: "st", text: true, sort: (run) => run.status, cell: (run) => status(run.status, { live: false, short: true }) },
  project: { id: "project", label: "project", text: true, className: "cell-project", sort: (run) => run.project.name.toLowerCase(), cell: (run) => run.project.name },
  title: { id: "title", label: "session", text: true, link: true, className: "cell-title", sort: (run) => runName(run).toLowerCase(), cell: (run) => sessionCell(run) },
  start: { id: "start", label: "started", sort: (run) => run.start, cell: (run) => ago(run.start) },
  length: { id: "length", label: "up", numeric: true, sort: (run) => runLength(run), cell: (run) => length(run) },
  network: { id: "network", label: "net", text: true, sort: (run) => netOf(run), cell: (run) => netCell(run) },
  prompts: { id: "prompts", label: "prompts", numeric: true, sort: (run) => run.figures?.prompts, cell: (run) => fmt.count(run.figures?.prompts) },
  calls: { id: "calls", label: "calls", numeric: true, sort: (run) => run.figures?.calls, cell: (run) => fmt.count(run.figures?.calls) },
  failed: { id: "failed", label: "fail", numeric: true, sort: (run) => run.figures?.failed, cell: (run) => failedCell(run.figures?.failed) },
  cost: { id: "cost", label: "cost", numeric: true, sort: (run) => run.figures?.cost, cell: (run) => fmt.cost(run.figures?.cost) },
};

function netCell(run) {
  const net = netOf(run);
  return h("span", { class: ["net", `net--${net}`] }, net === "unknown" ? fmt.NONE : net);
}

export function failedCell(value) {
  if (!fmt.isNumber(value)) return fmt.NONE;
  return value ? h("span", { class: "text-critical" }, fmt.count(value)) : h("span", { class: "text-quiet" }, "0");
}

export const runRowClass = (run) => run.status === "cut-short" && "row--serious";
