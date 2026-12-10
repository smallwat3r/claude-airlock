// The events of a conversation as a log: one query above it, in the
// syntax of every search here (who:claude what:bash,read is:call -is:call
// is:wrong, and words each line must hold), presets that write its keys,
// a page of events at a time as the reader scrolls, the oldest or the
// newest first as the reader last chose, each opening in place on its
// whole lines and values. What a session wrote is text in a <pre>, never
// markup, the words looked for marked in it.

import { get, query } from "../api.js";
import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { keepQuery } from "../router.js";
import { copyButton, empty, errorState, loading } from "./ui.js";
import { filterInput, highlighted, parseQuery, presets } from "./search.js";

const PAGE = 200;
// Past these the server refuses a query, see MOST_TEXTS of queries.py
// and MOST_NAMES of web/params.py
const MOST_TEXTS = 20;
const MOST_NAMES = 50;
const KEYS = ["who", "what", "is"];
const TYPING_MS = 220;
// Where the order the reader last chose is kept, as the theme is
const ORDER_KEY = "airlock-events-order";

function newestFirst() {
  try {
    return localStorage.getItem(ORDER_KEY) === "desc";
  } catch {
    return false;
  }
}

function keepOrder(latest) {
  try {
    if (latest) localStorage.setItem(ORDER_KEY, "desc");
    else localStorage.removeItem(ORDER_KEY);
  } catch {
    // Storage refused: the order lasts as long as the page
  }
}

// Each a query its button writes, with the kinds of the tally its count
// comes from. over: of the sandbox's records, which the trace of a session
// that runs has not until it is over (the doors are the launcher's, and
// come as they are used)
const PRESETS = [
  { id: "all", label: "all", query: "" },
  { id: "chat", label: "chat", query: "who:user,claude,agent -is:call" },
  { id: "tools", label: "tools", query: "is:call" },
  { id: "net", label: "net", query: "what:net,dns", kinds: ["net", "dns"], over: true },
  { id: "proc", label: "proc", query: "what:exec,listen,secret", kinds: ["exec", "listen", "secret"], over: true },
  { id: "health", label: "health", query: "what:health", kinds: ["health"], over: true },
  { id: "doors", label: "doors", query: "what:ssh-agent,docker", kinds: ["ssh-agent", "docker"] },
  { id: "wrong", label: "wrong", query: "is:wrong" },
];

// The count of a preset's button, none where it is not known yet
function presetCount(preset, trace, live) {
  if (live && preset.over) return undefined;
  const kinds = trace.tally?.kinds || {};
  if (preset.id === "all") return trace.events;
  if (preset.id === "wrong") return trace.tally?.wrong;
  if (preset.id === "tools") return trace.figures?.calls;
  if (preset.kinds) return preset.kinds.reduce((sum, kind) => sum + (kinds[kind] || 0), 0);
  return undefined;
}

// The names of a key with those against it taken out, of all there are
// when none is asked for: none when nothing is left, which no event takes
function namesOf(asked, against, all) {
  if (!against?.length) return (asked || []).slice(0, MOST_NAMES);
  const kept = (asked?.length ? asked : Object.keys(all)).filter((one) => !against.includes(one));
  return kept.length ? kept.slice(0, MOST_NAMES) : null;
}

// What the API is asked for a query, none for one no event can match
function askOf(text, trace) {
  const { terms, against, free } = parseQuery(text, KEYS);
  const who = namesOf(terms.who, against.who, trace.tally?.who || {});
  const what = namesOf(terms.what, against.what, trace.tally?.kinds || {});
  if (who === null || what === null) return null;
  const is = terms.is || [];
  const isNot = against.is || [];
  const ask = { who, what, q: free.slice(0, MOST_TEXTS) };
  if (is.includes("call")) ask.call = "1";
  else if (isNot.includes("call")) ask.call = "0";
  const wrong = (one) => one === "wrong" || one === "failed" || one === "flagged";
  if (is.some(wrong)) ask.wrong = "1";
  else if (isNot.some(wrong)) ask.wrong = "0";
  return { ask, free };
}

// The lines of an event, those that tell of something wrong marked and
// the words looked for marked in each
function linesOf(lines, alerts, wrong, words) {
  const marked = new Set(alerts);
  return h(
    "pre",
    { class: "ev__lines" },
    lines.map((line, at) => h("span", { class: ["ev__line", (wrong > 1 || marked.has(at)) && "ev__line--wrong"] }, highlighted(line, words), "\n")),
  );
}

function eventRow(event, { whole, words = [] } = {}) {
  const wrong = event.wrong > 0;
  const detail = h("div", { class: "ev__detail", hidden: true });
  const head = h(
    whole ? "button" : "div",
    { class: "ev__head", type: whole ? "button" : null, "aria-expanded": whole ? "false" : null },
    h("span", { class: "ev__caret", "aria-hidden": "true" }, whole ? "▸" : " "),
    h("time", { class: "ev__time", datetime: fmt.isNumber(event.t) ? new Date(event.t * 1000).toISOString() : null, title: fmt.fullTime(event.t) }, fmt.time(event.t)),
    h("span", { class: ["ev__who", `ev__who--${event.who}`] }, event.who),
    h("span", { class: "ev__what" }, event.what),
    wrong ? h("span", { class: "ev__flag" }, h("span", { "aria-hidden": "true" }, "! "), event.wrong > 1 ? "failed" : "flagged") : null,
    event.link ? h("span", { class: "ev__link", title: "what ties it to other events" }, event.link) : null,
  );
  const row = h(
    "li",
    { class: ["ev", wrong && "ev--wrong", event.call && "ev--call"], dataset: { row: "" } },
    head,
    linesOf(event.lines, event.alerts || [], event.wrong, words),
    event.more_lines ? h("p", { class: "ev__more" }, `+${fmt.plural(event.more_lines, "line")}`) : null,
    detail,
  );
  if (!whole) return row;
  let opened = false;
  head.addEventListener("click", async () => {
    const open = head.getAttribute("aria-expanded") !== "true";
    head.setAttribute("aria-expanded", String(open));
    head.firstChild.textContent = open ? "▾" : "▸";
    row.classList.toggle("ev--open", open);
    detail.hidden = !open;
    if (!open || opened) return;
    opened = true;
    replace(detail, loading("reading the event"));
    try {
      const answer = await whole(event.i);
      const values = answer.event.values;
      const text = values ? JSON.stringify(values, null, 2) : "";
      replace(
        detail,
        answer.event.lines.length > event.lines.length ? [h("p", { class: "ev__label" }, "all lines"), linesOf(answer.event.lines, answer.event.alerts, answer.event.wrong, words)] : null,
        values
          ? [h("p", { class: "ev__label" }, "values, as --trace --json writes them ", copyButton(text, { label: "Copy the values" })), h("pre", { class: "ev__json", tabindex: "0", role: "region", "aria-label": "The values of the event" }, text)]
          : h("p", { class: "ev__more" }, "past what the dashboard keeps whole: claude-airlock --trace has it"),
      );
    } catch (problem) {
      opened = false;
      replace(detail, errorState(problem));
    }
  });
  return row;
}

// The log of one conversation, its query and its pages. q: the query it
// opens with, kept in the page's link as it changes. update(trace) gives
// it the trace read again: the counts of its presets, and the names a
// minus leaves out of, are of it, the events shown stay until reloaded.
// One request at a time is the log's, as a list's is (see pagedTable).
export function timeline({ base, trace, live, scope, q = "" }) {
  let text = q;
  let words = [];
  let offset = 0;
  let total = 0;
  let controller = null;
  let generation = 0;
  let busy = false;
  let latest = newestFirst();

  const status = h("p", { class: "log-status", role: "status", "aria-live": "polite" });
  const order = h("button", { class: "btn btn--sm", type: "button" });
  const drawOrder = () => {
    replace(order, latest ? "newest first ↓" : "oldest first ↑");
    order.title = `Show the ${latest ? "oldest" : "newest"} first`;
    order.setAttribute("aria-label", `Events ${latest ? "newest" : "oldest"} first, show the ${latest ? "oldest" : "newest"} first`);
  };
  drawOrder();
  const list = h("ol", { class: "evs", "aria-label": "Events" });
  const sentinel = h("div", { class: "log-sentinel", "aria-hidden": "true" });
  const more = h("button", { class: "btn btn--sm log-more", type: "button", hidden: true }, "more");
  const refresh = live ? h("button", { class: "btn btn--sm", type: "button", title: "Read the trace again" }, "reload") : null;
  const whole = (index) => get(`${base}/events/${index}`);

  // Whether the end of the log is in view, or as near as the observer
  // asks for more at
  const nearEnd = () => {
    if (!sentinel.isConnected || sentinel.offsetParent === null) return false;
    const box = sentinel.getBoundingClientRect();
    return box.top < window.innerHeight * 2 && box.bottom > 0;
  };

  const load = async (fresh) => {
    // More is asked for once what is being read came
    if (!fresh && busy) return;
    if (controller) controller.abort();
    controller = new AbortController();
    generation += 1;
    const mine = generation;
    const current = () => mine === generation;
    const asked = askOf(text, trace);
    if (fresh) {
      offset = 0;
      words = asked?.free || [];
      replace(list);
      replace(status, loading("reading"));
    }
    if (asked === null) {
      total = 0;
      more.hidden = true;
      replace(status, "0 events");
      list.appendChild(h("li", { class: "evs__empty" }, empty("no event matches", "what is left out with a minus leaves nothing")));
      return;
    }
    busy = true;
    list.setAttribute("aria-busy", "true");
    try {
      const answer = await get(`${base}/events${query({ ...asked.ask, order: latest ? "desc" : "asc", offset, limit: PAGE })}`, { signal: controller.signal });
      if (!current()) return;
      total = answer.total;
      const rows = answer.events.map((event) => eventRow(event, { whole, words }));
      list.append(...rows);
      offset += answer.events.length;
      more.hidden = offset >= total;
      replace(
        status,
        total ? `${fmt.count(Math.min(offset, total))}/${fmt.count(total)} events${total !== answer.all ? `, of ${fmt.count(answer.all)}` : ""}` : `0/${fmt.count(answer.all)} events`,
      );
      if (!total) list.appendChild(h("li", { class: "evs__empty" }, empty(text.trim() ? "no event matches" : "no event yet", text.trim() ? "try fewer words, or another preset" : null)));
      // The end still in view once the events came asks for more again
      requestAnimationFrame(() => !busy && offset < total && nearEnd() && load(false));
    } catch (problem) {
      if (problem.name === "AbortError" || !current()) return;
      replace(status, "");
      list.appendChild(h("li", { class: "evs__empty" }, errorState(problem, () => load(true))));
    } finally {
      if (current()) {
        busy = false;
        list.removeAttribute("aria-busy");
      }
    }
  };

  const changed = (value) => {
    text = value;
    bar.sync();
    keepQuery(value);
    load(true);
  };
  const filter = filterInput({
    value: q,
    placeholder: "who:claude what:bash,read is:call -is:call is:wrong words",
    label: "Search the events: who:, what:, is:call, is:wrong, a minus for the opposite, and words",
    delay: TYPING_MS,
    onChange: changed,
  });
  const bar = presets({
    items: PRESETS.map((preset) => ({ ...preset, count: presetCount(preset, trace, live) })),
    input: filter.input,
    known: KEYS,
    label: "Show events of",
    onChange: changed,
  });

  const observer = new IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting) && !busy && offset < total) load(false);
    },
    { rootMargin: "0px 0px 100% 0px" },
  );
  scope.observe(observer, sentinel);
  scope.add(() => {
    filter.stop();
    generation += 1;
    if (controller) controller.abort();
  });
  more.addEventListener("click", () => load(false));
  order.addEventListener("click", () => {
    latest = !latest;
    keepOrder(latest);
    drawOrder();
    load(true);
  });
  if (refresh) refresh.addEventListener("click", () => load(true));

  load(true);
  return {
    element: h(
      "section",
      { class: "log", "aria-label": "Events" },
      h("div", { class: "toolbar" }, bar.element, filter.element, h("div", { class: "toolbar__end" }, status, order, refresh)),
      list,
      sentinel,
      more,
    ),
    update(next, nowLive) {
      trace = next;
      bar.counted(PRESETS.map((preset) => presetCount(preset, trace, nowLive)));
    },
  };
}
