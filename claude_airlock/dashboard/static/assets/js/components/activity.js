// The log of what the running sessions do, as the stream tells it, the
// latest first and filtered by a query: of every running session, as the
// overview shows it, or of one, on its own page.

import { h, reconcile, replace } from "../dom.js";
import * as fmt from "../format.js";
import { keepQuery, link } from "../router.js";
import { store } from "../store.js";
import { empty, panel } from "./ui.js";
import { filterInput, highlighted, holdsAll, parseQuery } from "./search.js";

// The most lines the log shows
const LOG_SHOWN = 120;
const LOG_KEYS = ["project", "who", "what", "is"];

// A line of the log: when, where (named: of a log of several sessions,
// leading to the session), who, what, and its first line
function logLine(item, names, words, named) {
  const event = item.event;
  const where = names.get(item.project) || item.project;
  const target = item.run ? link.run(item.run) : link.project(item.project);
  return h(
    "li",
    { class: ["logline", event.wrong && "logline--wrong"], dataset: { row: "" } },
    h("time", { class: "logline__time", datetime: fmt.isNumber(event.t) ? new Date(event.t * 1000).toISOString() : null, title: fmt.fullTime(event.t) }, fmt.time(event.t)),
    named ? h("a", { class: "logline__project", href: target, "aria-label": `${where}, ${item.run ? "its session" : "the project"}, ${event.who} ${event.what} at ${fmt.time(event.t)}` }, highlighted(where, words)) : null,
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

// of(item): whether a line of the stream is of this log, all of them by
// default. named: whether each line names its project, as a log of
// several sessions does. q: the query it opens with, kept in the page's
// link where kept. label: what the list is read out as. idle(): what the
// log says, and the hint under it, with nothing to show and no query.
export function activityLog({ scope, q = "", of = () => true, named = true, kept = true, label, idle }) {
  let paused = false;
  let waiting = 0;
  let text = q;
  const names = new Map();
  const list = h("ol", { class: ["loglines", !named && "loglines--one"], "aria-label": label });
  const count = h("span", { class: "log-status" });
  const pause = h("button", { class: "btn btn--sm", type: "button", "aria-pressed": "false" }, "pause");

  const draw = () => {
    for (const run of store.runs?.runs || []) names.set(run.project.slug, run.project.name);
    const test = logMatcher(text, names);
    const words = parseQuery(text, LOG_KEYS).free;
    const items = [];
    let own = 0;
    let matched = 0;
    for (const item of store.activity) {
      if (!of(item)) continue;
      own += 1;
      if (!test(item)) continue;
      matched += 1;
      if (items.length < LOG_SHOWN) items.push(item);
    }
    replace(count, text.trim() ? `${fmt.count(matched)}/${fmt.count(own)}` : fmt.count(own));
    if (!items.length) {
      const [said, hint] = text.trim() ? ["no line matches", null] : idle();
      replace(list, h("li", { class: "loglines__empty" }, empty(said, hint)));
      return;
    }
    if (list.querySelector(".loglines__empty")) replace(list);
    // The words looked for are in what each line shows: made again when
    // they change, kept otherwise
    reconcile(list, items, (item) => `${item.seq}:${words.join(" ")}`, (item) => logLine(item, names, words, named), () => {});
  };
  const filter = filterInput({
    value: q,
    placeholder: `${named ? "project:api " : ""}who:claude what:bash is:wrong words`,
    label: `Filter the log: ${named ? "project:, " : ""}who:, what:, is:wrong, a minus for the opposite, and words`,
    delay: 120,
    onChange: (value) => {
      text = value;
      if (kept) keepQuery(value);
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
    store.on("activity", (item) => {
      if (!of(item)) return;
      if (!paused) return draw();
      waiting += 1;
      replace(pause, `resume +${fmt.count(waiting)}`);
    }),
  );
  // What an empty log says follows the runs
  scope.add(store.on("runs", () => !paused && !list.querySelector(".logline") && draw()));
  draw();
  return panel(
    { title: "log", className: "panel--log", actions: [count, pause] },
    h("div", { class: "toolbar toolbar--tight" }, filter.element),
    list,
  );
}
