// The events of a conversation as a log: one query above it, in the
// syntax of every search here (who:claude what:bash,read is:call -is:call
// is:wrong, and words each line must hold), presets that write its keys,
// a page of events at a time as the reader scrolls, the oldest or the
// newest first as the reader last chose, each opening in place on its
// whole lines and values. What a session wrote is text in a <pre>, never
// markup, the words looked for marked in it.

import { h } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { api, isAbort, Latest, Locked, MOST_NAMES, MOST_TEXTS } from "../api.js";
import { cx, keep, kept } from "../dom.js";
import * as fmt from "../format.js";
import { useNearEnd } from "../hooks.js";
import { Icon } from "../icons.js";
import { go, link } from "../router.js";
import { FilterInput, highlighted, isWrong, parseQuery, Presets, useFilter } from "./search.js";
import { CopyButton, Empty, ErrorState, Loading } from "./ui.js";

/** @import { Query } from "../api.js" */
/** @import { EventAnswer, TraceEvent, TraceRead } from "../types" */

const PAGE = 200;
const KEYS = ["who", "what", "is"];
const TYPING_MS = 220;
// Where the order the reader last chose is kept, as the theme is
const ORDER_KEY = "airlock-events-order";

/**
 * A preset's query, with the kinds of the tally its count comes from.
 * over: of the sandbox's records, which the trace of a session that runs
 * has not until it is over (the doors are the launcher's, and come as
 * they are used)
 * @typedef {{ id: string, label: string, query: string, kinds?: readonly string[], over?: boolean }} EventPreset
 */

/** @type {readonly EventPreset[]} */
const PRESETS = [
  { id: "all", label: "all", query: "" },
  { id: "chat", label: "chat", query: "who:user,claude,agent -is:call" },
  { id: "tools", label: "tools", query: "is:call" },
  { id: "net", label: "net", query: "what:net,dns", kinds: ["net", "dns"], over: true },
  {
    id: "proc",
    label: "proc",
    query: "what:exec,listen,secret",
    kinds: ["exec", "listen", "secret"],
    over: true,
  },
  { id: "health", label: "health", query: "what:health", kinds: ["health"], over: true },
  { id: "doors", label: "doors", query: "what:ssh-agent,docker", kinds: ["ssh-agent", "docker"] },
  { id: "wrong", label: "wrong", query: "is:wrong" },
];

/**
 * The count of a preset's button, none where it is not known yet
 * @param {EventPreset} preset
 * @param {TraceRead} trace
 * @param {boolean} live
 */
function presetCount(preset, trace, live) {
  if (live && preset.over) return undefined;
  const kinds = trace.tally.kinds;
  if (preset.id === "all") return trace.events;
  if (preset.id === "wrong") return trace.tally.wrong;
  if (preset.id === "tools") return trace.figures.calls;
  if (preset.kinds) return preset.kinds.reduce((sum, kind) => sum + (kinds[kind] ?? 0), 0);
  return undefined;
}

/**
 * The names of a key with those against it taken out, of all there are
 * when none is asked for: none when nothing is left, which no event takes
 * @param {readonly string[] | undefined} asked
 * @param {readonly string[] | undefined} against
 * @param {Record<string, number>} all
 */
function namesOf(asked, against, all) {
  if (!against?.length) return (asked ?? []).slice(0, MOST_NAMES);
  const left = (asked?.length ? asked : Object.keys(all)).filter((one) => !against.includes(one));
  return left.length ? left.slice(0, MOST_NAMES) : null;
}

/**
 * What the API is asked for a query, none for one no event can match
 * @param {string} text
 * @param {TraceRead} trace
 * @returns {{ ask: Query, free: string[] } | null}
 */
function askOf(text, trace) {
  const { terms, against, free } = parseQuery(text, KEYS);
  const who = namesOf(terms.who, against.who, trace.tally.who);
  const what = namesOf(terms.what, against.what, trace.tally.kinds);
  if (who === null || what === null) return null;
  const is = terms.is ?? [];
  const isNot = against.is ?? [];
  /** @type {Query} */
  const ask = { who, what, q: free.slice(0, MOST_TEXTS) };
  if (is.includes("call")) ask.call = "1";
  else if (isNot.includes("call")) ask.call = "0";
  if (is.some(isWrong)) ask.wrong = "1";
  else if (isNot.some(isWrong)) ask.wrong = "0";
  return { ask, free };
}

/**
 * The lines of an event, those that tell of something wrong marked and
 * the words looked for marked in each
 * @param {{ lines: readonly string[], alerts: readonly number[], wrong: number, words: readonly string[] }} props
 */
export function Lines({ lines, alerts, wrong, words }) {
  return h(
    "pre",
    { class: "ev__lines" },
    lines.map((line, at) =>
      h(
        "span",
        { class: cx("ev__line", (wrong > 1 || alerts.includes(at)) && "ev__line--wrong") },
        highlighted(line, words),
        "\n",
      ),
    ),
  );
}

/**
 * What an event opened shows: all its lines past those the log has, and
 * its values to copy
 * @param {{ event: TraceEvent, answer: EventAnswer, words: readonly string[] }} props
 */
function Whole({ event, answer, words }) {
  const whole = answer.event;
  const values = whole.values;
  const text = values ? JSON.stringify(values, null, 2) : "";
  return [
    whole.lines.length > event.lines.length
      ? [
          h("p", { class: "ev__label" }, "all lines"),
          h(Lines, { lines: whole.lines, alerts: whole.alerts, wrong: whole.wrong, words }),
        ]
      : null,
    values
      ? [
          h(
            "p",
            { class: "ev__label" },
            "values, as --trace --json writes them ",
            h(CopyButton, { text, label: "Copy the values" }),
          ),
          h(
            "pre",
            {
              class: "ev__json",
              tabIndex: 0,
              role: "region",
              "aria-label": "The values of the event",
            },
            text,
          ),
        ]
      : h(
          "p",
          { class: "ev__more" },
          "past what the dashboard keeps whole: claude-airlock --trace has it",
        ),
  ];
}

/**
 * An event of the log. whole: how all of it is read, for one that opens.
 * @param {{ event: TraceEvent, words: readonly string[], whole: ((index: number, signal: AbortSignal) => Promise<EventAnswer>) | null }} props
 */
function EventRow({ event, words, whole }) {
  const [open, setOpen] = useState(false);
  const [read, setRead] = useState(
    /** @type {{ answer: EventAnswer | null, problem: unknown }} */ ({
      answer: null,
      problem: null,
    }),
  );
  useEffect(() => {
    if (!open || !whole || read.answer) return undefined;
    const controller = new AbortController();
    setRead({ answer: null, problem: null });
    whole(event.i, controller.signal).then(
      (answer) => setRead({ answer, problem: null }),
      (problem) => {
        if (!isAbort(problem)) setRead({ answer: null, problem });
      },
    );
    return () => controller.abort();
  }, [open]);

  const wrong = event.wrong > 0;
  const head = [
    h(
      "span",
      { class: "ev__caret" },
      whole ? h(Icon, { name: "chevron", className: "chevron" }) : null,
    ),
    h(
      "time",
      { class: "ev__time", dateTime: fmt.isoTime(event.t), title: fmt.fullTime(event.t) },
      fmt.time(event.t),
    ),
    h("span", { class: cx("ev__who", `ev__who--${event.who}`) }, event.who),
    h("span", { class: "ev__what" }, event.what),
    wrong
      ? h(
          "span",
          { class: "ev__flag" },
          h("span", { "aria-hidden": "true" }, "! "),
          event.wrong > 1 ? "failed" : "flagged",
        )
      : null,
    event.link
      ? h("span", { class: "ev__link", title: "what ties it to other events" }, event.link)
      : null,
  ];
  return h(
    "li",
    {
      class: cx("ev", wrong && "ev--wrong", event.call && "ev--call", open && "ev--open"),
      "data-row": "",
    },
    whole
      ? h(
          "button",
          {
            class: "ev__head",
            type: "button",
            "aria-expanded": String(open),
            onClick: () => setOpen(!open),
          },
          head,
        )
      : h("div", { class: "ev__head" }, head),
    h(Lines, { lines: event.lines, alerts: event.alerts, wrong: event.wrong, words }),
    event.more_lines
      ? h("p", { class: "ev__more" }, `+${fmt.plural(event.more_lines, "line")}`)
      : null,
    h(
      "div",
      { class: "ev__detail", hidden: !open },
      !open
        ? null
        : read.answer
          ? h(Whole, { event, answer: read.answer, words })
          : read.problem
            ? h(ErrorState, { problem: read.problem })
            : h(Loading, { label: "reading the event" }),
    ),
  );
}

/**
 * What the log shows: the events read so far, how many there are of how
 * many, and what went wrong with the latest reading
 * @typedef {object} Shown
 * @property {readonly TraceEvent[]} events
 * @property {readonly string[]} words The words looked for, marked in each
 * @property {number} total
 * @property {number} all
 * @property {"reading" | "read" | "none" | "failed"} state none: a query
 *   no event can match, failed: the reading of it failed
 * @property {unknown} problem
 */

/** @type {Shown} */
const READING = { events: [], words: [], total: 0, all: 0, state: "reading", problem: null };

/**
 * The log of one conversation, its query and its pages. q: the query it
 * opens with, kept in the page's link as it changes. trace: the trace as
 * it was read last, the counts of the presets and the names a minus
 * leaves out of are of it, the events shown stay until read again. One
 * request at a time is the log's, as a list's is (see PagedTable).
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, q?: string }} props
 */
export function Timeline({ slug, id, trace, live, q = "" }) {
  const filter = useFilter(q, { delay: TYPING_MS });
  const [latest, setLatest] = useState(() => kept(ORDER_KEY) === "desc");
  const [reads, setReads] = useState(0);
  const [shown, setShown] = useState(READING);
  const [requests] = useState(() => new Latest());
  const end = useRef(/** @type {HTMLDivElement | null} */ (null));
  const order = latest ? "desc" : "asc";
  // The trace the next query is asked of, and the query the pages shown
  // were asked with, which more of them are asked with too
  const traced = useRef(trace);
  traced.current = trace;
  const asked = useRef(/** @type {Query} */ ({}));

  /**
   * @param {number} offset
   * @param {readonly TraceEvent[]} before
   * @param {readonly string[]} words
   */
  const read = (offset, before, words) =>
    requests
      .run((signal) =>
        api.events(slug, id, { ...asked.current, order, offset, limit: PAGE }, signal),
      )
      .then(
        (done) => {
          if (!done) return;
          const answer = done.value;
          // Of a live trace read newest first, the events written since
          // move those read to later pages: each is shown once
          const held = new Set(before.map((event) => event.i));
          setShown({
            events: [...before, ...answer.events.filter((event) => !held.has(event.i))],
            words,
            total: answer.total,
            all: answer.all,
            state: "read",
            problem: null,
          });
        },
        (problem) => {
          if (problem instanceof Locked) go(link.locked());
          else setShown({ events: before, words, total: 0, all: 0, state: "failed", problem });
        },
      );

  useEffect(() => {
    const query = askOf(filter.text, traced.current);
    if (query === null) {
      requests.stop();
      setShown({ ...READING, state: "none" });
      return;
    }
    asked.current = query.ask;
    setShown({ ...READING, words: query.free });
    read(0, [], query.free);
  }, [filter.text, order, reads]);
  useEffect(() => () => requests.stop(), []);

  const more = () => {
    if (requests.busy || shown.state !== "read" || shown.events.length >= shown.total) return;
    read(shown.events.length, shown.events, shown.words);
  };
  useNearEnd(end, more);

  const filtered = filter.text.trim() !== "";
  const { events, total, all, state } = shown;
  const status =
    state === "reading"
      ? h(Loading, { label: "reading" })
      : state === "none"
        ? "0 events"
        : state === "failed"
          ? ""
          : total
            ? `${fmt.count(Math.min(events.length, total))}/${fmt.count(total)} events${total !== all ? `, of ${fmt.count(all)}` : ""}`
            : `0/${fmt.count(all)} events`;
  const whole = (/** @type {number} */ index, /** @type {AbortSignal} */ signal) =>
    api.event(slug, id, index, signal);

  return h(
    "section",
    { class: "log", "aria-label": "Events" },
    h(
      "div",
      { class: "toolbar" },
      h(Presets, {
        items: PRESETS.map((preset) => ({ ...preset, count: presetCount(preset, trace, live) })),
        filter,
        known: KEYS,
        label: "Show events of",
      }),
      h(FilterInput, {
        filter,
        placeholder: "who:claude what:bash,read is:call -is:call is:wrong words",
        label:
          "Search the events: who:, what:, is:call, is:wrong, a minus for the opposite, and words",
      }),
      h(
        "div",
        { class: "toolbar__end" },
        h("p", { class: "log-status", role: "status", "aria-live": "polite" }, status),
        h(
          "button",
          {
            class: "btn btn--sm",
            type: "button",
            title: `Show the ${latest ? "oldest" : "newest"} first`,
            "aria-label": `Events ${latest ? "newest" : "oldest"} first, show the ${latest ? "oldest" : "newest"} first`,
            onClick: () => {
              keep(ORDER_KEY, latest ? null : "desc");
              setLatest(!latest);
            },
          },
          latest ? "newest first ↓" : "oldest first ↑",
        ),
        live
          ? h(
              "button",
              {
                class: "btn btn--sm",
                type: "button",
                title: "Read the trace again",
                onClick: () => setReads(reads + 1),
              },
              "reload",
            )
          : null,
      ),
    ),
    h(
      "ol",
      {
        class: "evs",
        "aria-label": "Events",
        "aria-busy": state === "reading" ? "true" : undefined,
      },
      events.map((event) => h(EventRow, { key: event.i, event, words: shown.words, whole })),
      state === "none"
        ? h(
            "li",
            { class: "evs__empty" },
            h(Empty, {
              text: "no event matches",
              hint: "what is left out with a minus leaves nothing",
            }),
          )
        : null,
      state === "read" && !total
        ? h(
            "li",
            { class: "evs__empty" },
            h(Empty, {
              text: filtered ? "no event matches" : "no event yet",
              hint: filtered ? "try fewer words, or another preset" : null,
            }),
          )
        : null,
      state === "failed"
        ? h(
            "li",
            { class: "evs__empty" },
            h(ErrorState, { problem: shown.problem, retry: () => setReads(reads + 1) }),
          )
        : null,
    ),
    h("div", { ref: end, class: "log-sentinel", "aria-hidden": "true" }),
    h(
      "button",
      {
        class: "btn btn--sm log-more",
        type: "button",
        hidden: state !== "read" || events.length >= total,
        onClick: more,
      },
      "more",
    ),
  );
}
