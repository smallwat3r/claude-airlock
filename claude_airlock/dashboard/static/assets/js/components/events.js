// The events of a conversation as a log: one query above it, in the
// syntax of every search here (who:claude what:bash,read is:call -is:call
// is:wrong, and words each line must hold), presets that write its keys,
// a page of events at a time as the reader scrolls, the oldest or the
// newest first as the reader last chose, each opening in place on its
// whole lines and values. What a session wrote is text in a <pre>, never
// markup, the words looked for marked in it.

import { h } from "preact";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, isAbort, isStale, Latest, Locked, MOST_NAMES, MOST_TEXTS, Stale } from "../api.js";
import { cx, focusRow, keep, kept, scrollerOf, viewOf } from "../dom.js";
import * as fmt from "../format.js";
import { memo, useNearEnd } from "../hooks.js";
import { Icon } from "../icons.js";
import { EVENT_FLAGS, EVENT_QUERY, followQuery, nearQuery, whatQuery } from "../filters.js";
import { goLocked, pushQuery } from "../router.js";
import * as store from "../store.js";
import { FilterInput, oneOf } from "./filter.js";
import { highlighted, isWrong, parseQuery, Presets, useFilter } from "./search.js";
import { CopyButton, Empty, ErrorState, Loading, Switch } from "./ui.js";

/** @import { Query } from "../api.js" */
/** @import { EventAnswer, EventsPage, RanUnder, TraceAgent, TraceEvent, TraceRead, Who } from "../types" */
/** @import { Syntax } from "./filter.js" */
/** @import { Filter } from "./search.js" */

const PAGE = 200;
// The label of the line of a call that says why Claude made it, as the
// trace writes it (see calls.py), and who makes calls
const WHY = "why: ";
const CALLERS = new Set(["claude", "agent"]);
// The most events asked for at once, as a list is read again from its
// start: within what the API gives (see MOST_PAGE_EVENTS of api.py)
const MOST_PAGE = 500;
// How many times a list is read from its start for all its pages to be
// of one trace, and how many times an event opened asks again after its
// list was read again for it
const START_TRIES = 3;
const STALE_TRIES = 2;
// Of a list the oldest first, how many of the last events held are read
// again with those that came after them, as the trace a session writes
// is made again: what the latest say changes as their calls end
const OVERLAP = 100;
// How far past the end of a list the trace grows at the reader can be,
// in pixels, and still be at that end: the list stays there as more
// comes, as a terminal that follows a file does. And how long it is held
// there as the rows that came take their height, in milliseconds
const EDGE_PX = 48;
const SETTLE_MS = 1000;
// The keys of the filter: link: is what ties events, see follow, turn:
// the turns of the conversation by their numbers, near: the events
// around one by its place, see inContext
/** @type {Syntax} */
const SYNTAX = {
  who: oneOf(["user", "claude", "agent", "sandbox"]),
  what: { says: "a tool or a record, as bash" },
  is: oneOf(["call", "wrong", ...EVENT_FLAGS], ["failed", "flagged"]),
  link: { says: "f on an event writes it" },
  turn: { says: "3, or 1-3" },
  near: { says: "c on an event writes it" },
};
const KEYS = Object.keys(SYNTAX);
const TYPING_MS = 220;
// Where the order the reader last chose is kept, as the theme is
const ORDER_KEY = "airlock-events-order";
// A time since the event before that stands out, in seconds: longer than
// a command or a step of the model takes as a rule, a stall or a wait,
// where most follow each other within a second or two
const LONG_GAP = 10;

/**
 * The kind of an event, as the presets choose it and its colour says it
 * (see kindOf), other for an event of none of them
 * @typedef {"chat" | "tools" | "net" | "proc" | "health" | "doors" | "other"} Kind
 */

// Who the lines of the chat are of
const TALKING = ["user", "claude", "agent"];
// The launcher's records of the sandbox by their kind, what each is: no
// session names them, a call of a tool being no record of the sandbox
/** @type {Readonly<Record<"net" | "proc" | "health" | "doors", readonly string[]>>} */
const RECORDED = {
  net: ["net", "dns"],
  proc: ["exec", "listen", "secret"],
  health: ["health"],
  doors: ["ssh-agent", "docker"],
};
// The kind of each record of the sandbox, by what it is
/** @type {ReadonlyMap<string, Kind>} */
const RECORDED_KINDS = new Map(
  /** @type {[Kind, readonly string[]][]} */ (Object.entries(RECORDED)).flatMap(([kind, whats]) =>
    whats.map((what) => /** @type {[string, Kind]} */ ([what, kind])),
  ),
);

/**
 * A preset's query, with the kinds of the tally its count comes from,
 * and the kind of event it shows, its colour (see kindOf). over: of the
 * sandbox's records, which the trace of a session that runs has not
 * until it is over (the doors are the launcher's, and come as they are
 * used)
 * @typedef {{ id: string, label: string, query: string, kind?: Kind, kinds?: readonly string[], over?: boolean }} EventPreset
 */

// What a preset of the records of the sandbox asks with its kinds: the
// records alone, as the tally counts them, never a call a session named
// as one (see kindOf)
const OF_THE_SANDBOX = "who:sandbox";

/** @type {readonly EventPreset[]} */
export const PRESETS = [
  { id: "all", label: "all", query: "" },
  { id: "chat", label: "chat", query: `who:${TALKING.join(",")} -is:call`, kind: "chat" },
  { id: "tools", label: "tools", query: "is:call", kind: "tools" },
  {
    id: "net",
    label: "net",
    query: `${OF_THE_SANDBOX} ${whatQuery(...RECORDED.net)}`,
    kind: "net",
    kinds: RECORDED.net,
    over: true,
  },
  {
    id: "proc",
    label: "proc",
    query: `${OF_THE_SANDBOX} ${whatQuery(...RECORDED.proc)}`,
    kind: "proc",
    kinds: RECORDED.proc,
    over: true,
  },
  {
    id: "health",
    label: "health",
    query: `${OF_THE_SANDBOX} ${whatQuery(...RECORDED.health)}`,
    kind: "health",
    kinds: RECORDED.health,
    over: true,
  },
  {
    id: "doors",
    label: "doors",
    query: `${OF_THE_SANDBOX} ${whatQuery(...RECORDED.doors)}`,
    kind: "doors",
    kinds: RECORDED.doors,
  },
  { id: "wrong", label: "wrong", query: EVENT_QUERY.wrong },
];

/**
 * The kind of an event, as the presets show it: a call is of tools
 * whatever its tool is named, a line of the chat is of who talks, and a
 * record of the sandbox is of what it records. Never of a name alone: a
 * session names its tools, one of an MCP server can be named net or exec,
 * and a call is no record of the sandbox's. Other for an event of none,
 * such as the start the launcher noted.
 * @param {Pick<TraceEvent, "who" | "what" | "call">} event
 * @returns {Kind}
 */
export function kindOf(event) {
  if (event.call) return "tools";
  if (event.who === "sandbox") return RECORDED_KINDS.get(event.what) ?? "other";
  return TALKING.includes(event.who) ? "chat" : "other";
}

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
 * What the API is asked for a query (see EventQuery of queries.py): who:
 * and what: as the lists they are, those with a minus as not_who and
 * not_what for the events of none of them, is:call and is:wrong, the
 * flags of is: as flag and not_flag (see EVENT_FLAGS), and the words.
 * The server leaves out what a minus names: the names of tools are the
 * session's, as many as it likes, and a list of all the others made here
 * would be cut short without a sign.
 * @param {string} text
 * @returns {{ ask: Query, free: string[] }}
 */
export function askOf(text) {
  const { terms, against, free } = parseQuery(text, KEYS);
  /** @param {readonly string[] | undefined} list */
  const names = (list) => (list ?? []).slice(0, MOST_NAMES);
  const is = terms.is ?? [];
  const isNot = against.is ?? [];
  /** @param {readonly string[]} list */
  const flags = (list) => names(list.filter((one) => EVENT_FLAGS.includes(one)));
  /** @type {Query} */
  const ask = {
    who: names(terms.who),
    not_who: names(against.who),
    what: names(terms.what),
    not_what: names(against.what),
    flag: flags(is),
    not_flag: flags(isNot),
    link: names(terms.link),
    turn: names(terms.turn),
    near: names(terms.near),
    q: free.slice(0, MOST_TEXTS),
  };
  if (is.includes("call")) ask.call = "1";
  else if (isNot.includes("call")) ask.call = "0";
  if (is.some(isWrong)) ask.wrong = "1";
  else if (isNot.some(isWrong)) ask.wrong = "0";
  return { ask, free };
}

/**
 * Of a line of an event, the reason Claude gave for its call, as the
 * trace says it after why:, null for a line that says none: of a call
 * of Claude's or of a subagent's alone, a prompt is the user's to write
 * @param {string} line
 * @param {Who} who
 */
export const whyOf = (line, who) =>
  CALLERS.has(who) && line.startsWith(WHY) ? line.slice(WHY.length) : null;

// What the lines of a call's diff start with, as the trace writes them
const DIFF = "diff: ";

/**
 * Of a line of an edit's diff, what it is: a hunk's head, a line added or
 * one removed, null for any other line
 * @param {string} line
 * @returns {"hunk" | "added" | "removed" | null}
 */
export function diffKind(line) {
  if (!line.startsWith(DIFF)) return null;
  const text = line.slice(DIFF.length);
  return text.startsWith("@@")
    ? "hunk"
    : text.startsWith("+")
      ? "added"
      : text.startsWith("-")
        ? "removed"
        : null;
}

/**
 * Why Claude made a call, in its words, set apart from what the call did:
 * its label as the trace writes it, for a copy of the lines to read so
 * @param {{ why: string, words: readonly string[] }} props
 */
function Why({ why, words }) {
  return h(
    "span",
    { class: "why" },
    h("span", { class: "why__label" }, "why:"),
    " ",
    highlighted(why, words),
  );
}

/**
 * The lines of an event, those that tell of something wrong marked, the
 * reason of a call set apart, the lines of its diff in their colours, and
 * the words looked for marked in each.
 * who: who did it, which tells a call's reason from a line alike.
 * @param {{ lines: readonly string[], alerts: readonly number[], wrong: number, words: readonly string[], who: Who }} props
 */
export function Lines({ lines, alerts, wrong, words, who }) {
  return h(
    "pre",
    { class: "ev__lines" },
    lines.map((line, at) => {
      const bad = wrong > 1 || alerts.includes(at);
      const why = bad ? null : whyOf(line, who);
      const diff = bad || !CALLERS.has(who) ? null : diffKind(line);
      return h(
        "span",
        { class: cx("ev__line", bad && "ev__line--wrong", diff && `ev__line--${diff}`) },
        why === null ? highlighted(line, words) : h(Why, { why, words }),
        "\n",
      );
    }),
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
  // As they are, not cleaned as the lines are: what of them shows nothing
  // or turns a line round is written out, on the page and in what is
  // copied of it
  const text = values ? fmt.unseenShown(JSON.stringify(values, null, 2)) : "";
  return [
    whole.lines.length > event.lines.length
      ? [
          h("p", { class: "ev__label" }, whole.more_lines ? "its first lines" : "all lines"),
          h(Lines, {
            lines: whole.lines,
            alerts: whole.alerts,
            wrong: whole.wrong,
            words,
            who: event.who,
          }),
        ]
      : null,
    whole.more_lines
      ? h(
          "p",
          { class: "ev__more" },
          `+${fmt.plural(whole.more_lines, "line")} past what the dashboard keeps of an event: claude-airlock --trace --verbose has them`,
        )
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
 * How an event of a list is read whole. read: all of an event of the
 * list, at its place in the trace the list is of. stale(): told that the
 * trace was made again since, for the list to be read again. listed: what
 * changes as the list is read again, for an event that waits for it to
 * ask again.
 * @typedef {object} WholeReader
 * @property {(event: TraceEvent, signal: AbortSignal) => Promise<EventAnswer>} read
 * @property {() => void} stale
 * @property {string} listed
 */

/**
 * The event at a place of the trace made then, as the list it was taken
 * from said (see api.event): refused as stale once the trace was made
 * again, by the server, or here of an answer of another trace than made,
 * for it not to be shown under a row it may not be the event of
 * @param {string} slug
 * @param {string} id
 * @param {number} index
 * @param {number | null} made
 * @param {AbortSignal} [signal]
 */
export async function eventAt(slug, id, index, made, signal) {
  const answer = await api.event(slug, id, index, made, signal);
  if (made !== null && fmt.isNumber(answer.made) && answer.made !== made) throw new Stale();
  return answer;
}

/**
 * What came of asking for an event whole: its answer, or what went wrong.
 * Of a trace made again since (see isStale) nothing went wrong while it
 * asked again fewer than STALE_TRIES times: stale is told, for its list to
 * be read again and the event asked for once more with what the list says
 * then, and nothing came yet (null), as of a reading given up on.
 * @param {Promise<EventAnswer>} reading
 * @param {number} stales How many times it asked again so far
 * @param {() => void} stale
 * @returns {Promise<{ answer: EventAnswer | null, problem: unknown } | null>}
 */
export async function cameOf(reading, stales, stale) {
  try {
    return { answer: await reading, problem: null };
  } catch (problem) {
    if (isAbort(problem)) return null;
    if (!isStale(problem) || stales >= STALE_TRIES) return { answer: null, problem };
    stale();
    return null;
  }
}

/**
 * An event read whole while asked (see eventAt and cameOf), as a row of
 * the events, the output of a command's call or the diff of a change
 * shows it. key: what it is asked by, its place and the made of its list,
 * a new one read again. listed: what changes as its list is read again,
 * for one told stale to ask once more, what it read kept meanwhile. Its
 * tries count again from each time it is asked, and once it is answered.
 * @param {(signal: AbortSignal) => Promise<EventAnswer>} read
 * @param {{ asked?: boolean, key?: string, listed?: string, stale: () => void }} how
 * @returns {{ answer: EventAnswer | null, problem: unknown }}
 */
export function useWholeEvent(read, { asked = true, key = "", listed = "", stale }) {
  const [said, setSaid] = useState(
    /** @type {{ answer: EventAnswer | null, problem: unknown, key: string }} */ ({
      answer: null,
      problem: null,
      key,
    }),
  );
  // How many times it asked again since it was asked
  const stales = useRef(0);
  useEffect(() => {
    if (!asked) {
      stales.current = 0;
      return undefined;
    }
    if (said.answer && said.key === key) return undefined;
    const controller = new AbortController();
    setSaid((was) => (was.problem ? { ...was, problem: null } : was));
    const restale = () => {
      stales.current += 1;
      stale();
    };
    cameOf(read(controller.signal), stales.current, restale).then((came) => {
      if (!came || controller.signal.aborted) return;
      if (came.answer) stales.current = 0;
      setSaid({ ...came, key });
    });
    return () => controller.abort();
  }, [asked, key, listed]);
  return said;
}

/**
 * The time since the event before, quiet, and less so where it is long:
 * blank where there is none to tell. Said in words to a screen reader.
 * @param {{ seconds: number | null }} props
 */
function Gap({ seconds }) {
  if (seconds === null) return h("span", { class: "ev__gap" });
  const said = `${fmt.gap(seconds)} since the event before`;
  return h(
    "span",
    { class: cx("ev__gap", seconds >= LONG_GAP && "ev__gap--long"), title: said },
    h("span", { "aria-hidden": "true" }, seconds < 0 ? fmt.gap(seconds) : `+${fmt.gap(seconds)}`),
    h("span", { class: "visually-hidden" }, said),
  );
}

/**
 * How the call a command ran under ended, in a word: ok, failed with its
 * exit code where its result says it, or what that code means where it
 * is no failure, running before its result came
 * @param {Pick<RanUnder, "done" | "interrupted" | "failed" | "exit" | "meaning">} call
 */
export function outcomeOf(call) {
  if (!call.done) return "running";
  if (call.interrupted) return "interrupted";
  if (!call.failed) return call.meaning ? `ok, ${call.meaning}` : "ok";
  return call.exit === null ? "failed" : `exit ${call.exit}`;
}

/**
 * What an event that went wrong is said to be: failed where what it is
 * of failed, a call or a hook, or where all of it tells of something
 * wrong, a connection refused, flagged where some of it does
 * @param {Pick<TraceEvent, "wrong" | "failed">} event
 */
export const wrongSaid = (event) => (event.failed || event.wrong > 1 ? "failed" : "flagged");

// A place of an event in the conversation, as near: names it
const PLACE = /^(?:0|[1-9][0-9]{0,11})$/;

/**
 * What a filter of the events asks that the list shows apart: the places
 * of the events it shows those around, which the list shows in its view
 * and marks (those near: names that are places), whether it asks for
 * those alone, and the link it follows where it follows one alone, the
 * words aside, whose buttons show pressed
 * @param {string} text
 * @returns {{ near: number[], nearOnly: boolean, followed: string | null }}
 */
export function askedBy(text) {
  const { terms, against, free } = parseQuery(text, KEYS);
  const keys = Object.keys(terms);
  const alone = keys.length === 1 && !Object.keys(against).length;
  const links = terms.link ?? [];
  return {
    near: (terms.near ?? []).filter((value) => PLACE.test(value)).map(Number),
    nearOnly: alone && keys[0] === "near" && !free.length,
    followed: alone && links.length === 1 ? (links[0] ?? null) : null,
  };
}

// What a filter follows (see FOLLOWED of ties.py): a call by its number
// (7, a3.7) or its digest, a connection (n2) or a subagent (a3)
const FOLLOWED = /^(?:c[0-9a-f]{12}|n[0-9]{1,12}|a[0-9]{1,12}(?:\.[0-9]{1,12})?|[0-9]{1,12})$/;

/**
 * What a filter follows an event's link by: the link, of a thing sent
 * over a connection (n2.8) the connection's, none for a link no filter
 * follows
 * @param {string} link
 */
export function linkValue(link) {
  const value = /^n[0-9]{1,12}\./.test(link) ? link.slice(0, link.indexOf(".")) : link;
  return FOLLOWED.test(value) ? value : null;
}

// How many subagents the strip over the events shows, the first by
// their numbers, until the reader asks for them all: as many as there
// are tints, each in its own, on one line however long their kinds
export const AGENTS_SHOWN = 6;

/**
 * The subagents a strip shows: all once the reader asks, else the first
 * so many and those the filter follows, that the button pressed is there
 * @param {readonly TraceAgent[]} agents
 * @param {string} query
 * @param {boolean} whole
 */
export function agentsShown(agents, query, whole) {
  if (whole || agents.length <= AGENTS_SHOWN) return agents;
  const followed = new Set((parseQuery(query, KEYS).terms.link ?? []).map(fmt.agentOf));
  return agents.filter((one, at) => at < AGENTS_SHOWN || followed.has(one.link));
}

/**
 * The subagents of a trace as buttons over its events, each of which
 * shows all that subagent did, marked by its tint, with how many calls it
 * made, what it was asked for in its title. Of many, the first few, and
 * a button for the rest.
 * @param {{ agents: readonly TraceAgent[], filter: Filter }} props
 */
function AgentStrip({ agents, filter }) {
  const [whole, setWhole] = useState(false);
  const shown = agentsShown(agents, filter.text, whole);
  const hidden = agents.length - shown.length;
  return h(
    "div",
    { class: "agent-strip" },
    h("span", { class: "agent-strip__label", "aria-hidden": "true" }, "agents"),
    h(Presets, {
      items: shown.map((one) => ({
        label: [one.link, one.kind].filter(Boolean).join(" "),
        query: followQuery(one.link),
        count: one.calls,
        tint: fmt.agentTint(one.link),
        title: `${one.description || one.kind || "a subagent"}: all it did, ${followQuery(one.link)}`,
      })),
      filter,
      known: KEYS,
      label: "Show all a subagent did",
    }),
    hidden || whole
      ? h(
          "button",
          {
            class: "btn btn--sm agent-strip__more",
            type: "button",
            "aria-expanded": whole ? "true" : "false",
            "aria-label": whole
              ? `Show the first ${AGENTS_SHOWN} subagents only`
              : `Show ${fmt.plural(hidden, "more subagent")}`,
            onClick: () => setWhole((was) => !was),
          },
          whole ? "fewer" : `+${fmt.count(hidden)} more`,
        )
      : null,
  );
}

/**
 * An event of the log, which opens on all of it. whole: how all of it is
 * read. gap: the time since the event before, none where there is none
 * to tell, undefined while the reader has not asked for it. onTie: what
 * shows the events tied to a link of it, by what a filter follows, from
 * its link and its follow button. onContext: what shows it among the
 * events around it, none where the list is not filtered. focal: whether
 * it is the event the list shows those around, which it marks. followed:
 * the link the list follows alone, whose buttons show pressed, a click
 * again showing all the events. Drawn by the list as Row.
 * @param {{ event: TraceEvent, words: readonly string[], whole: WholeReader, gap?: number | null, onTie: (value: string, event: TraceEvent) => void, onContext?: (event: TraceEvent) => void, focal: boolean, followed: string | null }} props
 */
function EventRow({ event, words, whole, gap, onTie, onContext, focal, followed }) {
  const [open, setOpen] = useState(false);
  const read = useWholeEvent((signal) => whole.read(event, signal), {
    asked: open,
    listed: whole.listed,
    stale: whole.stale,
  });

  const wrong = event.wrong > 0;
  const kind = kindOf(event);
  const head = [
    h("span", { class: "ev__caret" }, h(Icon, { name: "chevron", className: "chevron" })),
    h(
      "time",
      { class: "ev__time", dateTime: fmt.isoTime(event.t), title: fmt.fullTime(event.t) },
      fmt.time(event.t),
    ),
    gap === undefined ? null : h(Gap, { seconds: gap }),
    h("span", { class: cx("ev__who", `ev__who--${event.who}`) }, event.who),
    h("span", { class: cx("ev__what", `kind--${kind}`) }, event.what),
    // Which part of a connection it is: its opening, what became of it,
    // an upload or an answer, which its lines say further on
    event.part ? h("span", { class: "ev__part" }, event.part) : null,
    wrong
      ? h(
          "span",
          { class: "ev__flag" },
          h("span", { "aria-hidden": "true" }, "! "),
          wrongSaid(event),
        )
      : null,
  ];
  const value = linkValue(event.link);
  const following = Boolean(event.follow);
  // Whether the list shows what its link, and what its follow, show
  const linkShown = value !== null && value === followed;
  const followShown = following && event.follow === followed;
  const placing = Boolean(onContext) && !focal;
  // Its link, which shows what is tied to it, what follows it, and what
  // shows it in context, at the end of its head: not in it, a button
  // holds no other
  const ties =
    event.link || following || placing
      ? h(
          "div",
          { class: "ev__ties" },
          !event.link
            ? null
            : value && !event.alone
              ? h(
                  "button",
                  {
                    class: cx("ev__link", fmt.agentTint(event.link)),
                    type: "button",
                    "data-link": value,
                    "aria-pressed": String(linkShown),
                    title: linkShown
                      ? "Show all the events again"
                      : `Show what is tied to it: ${followQuery(value)}`,
                    onClick: () => onTie(value, event),
                  },
                  event.link,
                )
              : h(
                  "span",
                  {
                    class: cx("ev__link", fmt.agentTint(event.link)),
                    title: event.alone ? "Tied to no other event" : "What ties it to other events",
                  },
                  event.link,
                ),
          event.follow
            ? h(
                "button",
                {
                  class: "btn btn--sm ev__follow",
                  type: "button",
                  "data-follow": event.follow,
                  "aria-pressed": String(followShown),
                  title: followShown
                    ? "Show all the events again (f)"
                    : `Show what is tied to it: ${followQuery(event.follow)} (f)`,
                  onClick: () => onTie(event.follow ?? "", event),
                },
                "follow",
              )
            : null,
          placing && onContext
            ? h(
                "button",
                {
                  class: "btn btn--sm ev__context",
                  type: "button",
                  "data-context": event.i,
                  title: `Show it among the events around it: ${nearQuery(event.i)} (c)`,
                  onClick: () => onContext(event),
                },
                "in context",
              )
            : null,
        )
      : null;
  return h(
    "li",
    {
      class: cx(
        "ev",
        `ev--${kind}`,
        wrong && "ev--wrong",
        event.call && "ev--call",
        open && "ev--open",
        following && "ev--follows",
        ties && "ev--tied",
        placing && "ev--placing",
        focal && "ev--at",
      ),
      "data-row": "",
      "data-event": event.i,
    },
    h(
      "button",
      {
        class: "ev__head",
        type: "button",
        "aria-expanded": String(open),
        onClick: () => setOpen(!open),
      },
      head,
    ),
    ties,
    h(Lines, {
      lines: event.lines,
      alerts: event.alerts,
      wrong: event.wrong,
      words,
      who: event.who,
    }),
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

// An event of the log as the list draws it: again only as what it shows
// changes, not for each page more or trace read again, which would draw
// thousands of rows again each time (see memo). What the list gives it
// stays the same while that holds.
const Row = memo(EventRow);

/**
 * The events of a list read so far: of how many the query takes (total),
 * of how many there are (all), and when the trace they are of was made,
 * null before a page of them came
 * @typedef {object} Held
 * @property {readonly TraceEvent[]} events
 * @property {number | null} made
 * @property {number} total
 * @property {number} all
 */

/** @type {Held} */
const NOTHING = { events: [], made: null, total: 0, all: 0 };

/**
 * The events held with a further page of them after, each shown once.
 * Null for a page of another trace than theirs: a live trace is made
 * again as its session writes, an event has another place in each, and a
 * page of one put after the pages of another shows events twice, out of
 * their order, and never those between. The list is then read again from
 * its start.
 * @param {Held} held
 * @param {Pick<EventsPage, "events" | "made" | "total" | "all">} page
 * @returns {Held | null}
 */
export function withPage(held, page) {
  const same =
    held.made === null ||
    (page.made === held.made && page.total === held.total && page.all === held.all);
  if (!same) return null;
  const places = new Set(held.events.map((event) => event.i));
  const further = page.events.filter((event) => !places.has(event.i));
  return {
    events: [...held.events, ...further],
    made: page.made,
    total: page.total,
    all: page.all,
  };
}

/**
 * The first events of a list, as many as wanted where there are, all of
 * one trace: read a page at a time, and from the start again when the
 * trace was made again between two pages. After a few times, as far as
 * the pages of one trace went.
 * @param {(offset: number, limit: number) => Promise<EventsPage>} read
 * @param {number} want
 * @returns {Promise<Held>}
 */
export async function fromStart(read, want) {
  let held = NOTHING;
  for (let tries = 0; tries < START_TRIES; tries += 1) {
    held = NOTHING;
    for (;;) {
      const at = held.events.length;
      const next = withPage(held, await read(at, Math.min(MOST_PAGE, want - at)));
      if (next === null) break;
      held = next;
      const length = held.events.length;
      if (length >= want || length >= held.total || length === at) return held;
    }
  }
  return held;
}

/**
 * An event as one trace has it: where it is in it and what it is. A
 * trace made again has it at the same place unless a record that came
 * late was put before it, which moves every event after.
 * @param {TraceEvent} event
 */
const placed = (event) => `${event.i} ${event.t} ${event.who} ${event.what} ${event.link}`;

/**
 * The events held, of a trace made again since, with a page of the new
 * one read where the trace grows: the page in place of what it covers,
 * the rest as they were. Of a list the newest first, the page is its
 * first; else it starts at from. Null where the page does not meet the
 * events held at one both have at the same place (see placed), past
 * which nothing moved: a record that came late moved those held, and
 * the list is read again whole.
 * @param {Held} held
 * @param {Pick<EventsPage, "events" | "made" | "total" | "all">} page
 * @param {number} from
 * @param {boolean} newest
 * @returns {Held | null}
 */
export function joined(held, page, from, newest) {
  const events = held.events;
  const read = page.events;
  let kept;
  if (newest) {
    // Where the oldest of the page that is held is held
    const places = new Map(events.map((event, at) => [placed(event), at]));
    let met;
    for (let at = read.length - 1; at >= 0 && met === undefined; at -= 1) {
      met = places.get(placed(/** @type {TraceEvent} */ (read[at])));
    }
    if (met === undefined && events.length) return null;
    kept = [...read, ...events.slice((met ?? -1) + 1)];
  } else {
    const first = events[from];
    if (first && (!read[0] || placed(read[0]) !== placed(first))) return null;
    kept = [...events.slice(0, from), ...read];
  }
  return { events: kept, made: page.made, total: page.total, all: page.all };
}

/**
 * The events held, of a trace made again since, brought up to the new
 * one: a page of it read where the trace grows and joined to them (see
 * joined), as many more as came where the reader has them all of a list
 * the oldest first. Else read again from the start, as many again.
 * @param {(offset: number, limit: number) => Promise<EventsPage>} read
 * @param {Held} held
 * @param {boolean} newest
 * @returns {Promise<Held>}
 */
export async function caughtUp(read, held, newest) {
  const count = held.events.length;
  const more = !newest && count >= held.total ? PAGE : 0;
  const from = newest ? 0 : Math.max(0, count - OVERLAP);
  const page = await read(from, newest ? PAGE : Math.max(1, count - from + more));
  return joined(held, page, from, newest) ?? (await fromStart(read, Math.max(PAGE, count + more)));
}

/**
 * The places in a list of events where a day starts, none while they are
 * all of one day: a row gives the time of day alone, and over a
 * conversation of several days each day is said before its first event
 * @param {readonly TraceEvent[]} events
 * @returns {ReadonlySet<number>}
 */
export function dayStarts(events) {
  /** @type {Set<number>} */
  const starts = new Set();
  const first = events[0];
  const last = events.at(-1);
  if (!first || !last || fmt.sameDay(first.t, last.t)) return starts;
  events.forEach((event, at) => {
    const before = events[at - 1];
    if (!before || !fmt.sameDay(before.t, event.t)) starts.add(at);
  });
  return starts;
}

/**
 * A key for each event of a list, the same as the list is read again
 * while the event is: when it happened, who did what and what ties it to
 * others, counted where several say the same. Not its place, which a
 * record that comes late moves: its row keeps what the reader opened of
 * it, and asks for all of it by the place it has now.
 * @param {readonly TraceEvent[]} events
 */
export function eventKeys(events) {
  /** @type {Map<string, number>} */
  const said = new Map();
  return events.map((event) => {
    const what = `${event.t} ${event.who} ${event.what} ${event.link}`;
    const nth = said.get(what) ?? 0;
    said.set(what, nth + 1);
    return `${what} ${nth}`;
  });
}

/**
 * What the log shows: the events read so far, and what went wrong with
 * the latest reading
 * @typedef {object} ShownState
 * @property {readonly string[]} words The words looked for, marked in each
 * @property {"reading" | "read" | "failed"} state failed: the reading of
 *   it failed
 * @property {unknown} problem
 * @property {boolean} stuck Whether the latest page added nothing: no
 *   more is asked for until the reader does
 * @property {boolean} newest Whether they are the newest first, as they
 *   were asked for: the order chosen since is not theirs until they are
 *   read again in it
 * @typedef {Held & ShownState} Shown
 */

/** @type {Shown} */
const READING = {
  ...NOTHING,
  words: [],
  state: "reading",
  problem: null,
  stuck: false,
  newest: false,
};

/**
 * The time since the event before each, in seconds, of those shown: the
 * one under it newest first, the one above it oldest first. None for the
 * first of them all, and none newest first for the last shown until the
 * page after it is read, which has the one before it.
 * @param {readonly TraceEvent[]} events
 * @param {boolean} newest
 * @returns {(number | null)[]}
 */
export function gapsOf(events, newest) {
  return events.map((event, at) => {
    const before = events[newest ? at + 1 : at - 1];
    return before && fmt.isNumber(event.t) && fmt.isNumber(before.t) ? event.t - before.t : null;
  });
}

/**
 * The rows of a list of events, in the order drawn: one for each event,
 * and before the first event of each day one that says the day (see
 * dayStarts). One list, each row by a key of its own (see eventKeys): a
 * row keeps what the reader opened of it by its key, which rows in a
 * list within the list would not have. Each event's with the time since
 * the event before it (see gapsOf), as they are listed newest first or
 * not.
 * @param {readonly TraceEvent[]} events
 * @param {boolean} [newest]
 * @returns {{ key: string, event: TraceEvent, day: boolean, gap: number | null }[]}
 */
export function listRows(events, newest = false) {
  const keys = eventKeys(events);
  const days = dayStarts(events);
  const gaps = gapsOf(events, newest);
  return events.flatMap((event, at) => {
    const key = keys[at] ?? "";
    const row = { key, event, day: false, gap: gaps[at] ?? null };
    return days.has(at) ? [{ ...row, key: `day ${key}`, day: true, gap: null }, row] : [row];
  });
}

/**
 * Where the end of a list that a trace grows at is, by the top of the
 * view: its top of one the newest first, its bottom of one the oldest
 * first
 * @param {HTMLElement} list
 * @param {boolean} newest
 */
function edgeAt(list, newest) {
  const box = list.getBoundingClientRect();
  return newest ? box.top : box.bottom;
}

/**
 * Where the end of a list that a trace grows at is in the view, see
 * edgeAt: of the box it scrolls in, of the page the window. Null where
 * the reader is not at that end, but further in the list or before it,
 * or where the list is not shown, its tab not open.
 * @param {HTMLElement | null} list
 * @param {boolean} newest
 * @returns {number | null}
 */
function edgeOf(list, newest) {
  if (!list || list.offsetParent === null) return null;
  const edge = edgeAt(list, newest);
  const view = viewOf(scrollerOf(list));
  return edge > view.top - EDGE_PX && edge < view.bottom + EDGE_PX ? edge : null;
}

/**
 * The log of one conversation, its query and its pages. q: the query it
 * opens with, kept in the page's link as it changes. trace: the trace as
 * it was read last, the counts of the presets and the names a minus
 * leaves out of are of it, the events shown stay until read again. tail:
 * whether they are read again as each trace is, at the end the trace
 * grows at (see caughtUp), where the reader who is there stays. One
 * request at a time is the log's, as a list's is (see PagedTable).
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, tail?: boolean, q?: string }} props
 */
export function Timeline({ slug, id, trace, live, tail = false, q = "" }) {
  const filter = useFilter(q, { delay: TYPING_MS });
  const [latest, setLatest] = useState(() => kept(ORDER_KEY) === "desc");
  const [reads, setReads] = useState(0);
  const [shown, setShown] = useState(READING);
  const [requests] = useState(() => new Latest());
  const end = useRef(/** @type {HTMLDivElement | null} */ (null));
  const order = latest ? "desc" : "asc";
  // The query the pages shown were asked with, which more of them are
  // asked with too
  const asked = useRef(/** @type {Query} */ ({}));
  // What is shown now, for what is asked later than it was drawn
  const latestShown = useRef(shown);
  latestShown.current = shown;
  // How many times the list was read again for an event opened of a
  // trace made again since
  const [rereads, setRereads] = useState(0);
  // The event a link was followed from, whose row takes the focus back
  // once the list of what is tied to it, or of all of them, is drawn
  const refocus = useRef(/** @type {number | null} */ (null));
  const list = useRef(/** @type {HTMLOListElement | null} */ (null));
  // Where the end of the list the trace grows at was in the view as the
  // events of a trace made again came, for it to stay there once they
  // are drawn: null where the reader was not there (see edgeOf)
  const pinned = useRef(/** @type {number | null} */ (null));
  // When the trace the list was last brought up to was made: once for
  // each, whatever came of it
  const caught = useRef(/** @type {number | null} */ (null));
  // The filter whose event near: names was last put in the view, once
  // for each, not again as more is read
  const placed = useRef(/** @type {string | null} */ (null));
  // The bar of the filter, which stays at the top of the panel the list
  // scrolls in, its height set on the list as it changes: a row put in
  // view comes under it
  const log = useRef(/** @type {HTMLElement | null} */ (null));
  const bar = useRef(/** @type {HTMLDivElement | null} */ (null));
  useLayoutEffect(() => {
    const element = bar.current;
    if (!element) return undefined;
    const observer = new ResizeObserver(() =>
      log.current?.style.setProperty("--log-bar", `${Math.ceil(element.offsetHeight)}px`),
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const filterAsked = useMemo(() => askedBy(filter.text), [filter.text]);

  /**
   * Show what a query takes, the list as it was kept for Back
   * @param {string} query
   */
  const goQuery = (query) => {
    pushQuery(query);
    filter.set(query);
  };

  /**
   * Show the events tied to a link, by what a filter follows it by, or,
   * shown already, all of them again: the row it was asked from takes
   * the focus back in the list either way
   * @param {string} value
   * @param {TraceEvent} event
   */
  const tied = (value, event) => {
    refocus.current = event.i;
    goQuery(value === filterAsked.followed ? "" : followQuery(value));
  };

  /**
   * Show an event among those around it, the filter let go of
   * @param {TraceEvent} event
   */
  const inContext = (event) => goQuery(nearQuery(event.i));

  /**
   * A page of the list as the query shown asks for it
   * @param {AbortSignal} signal
   * @returns {(offset: number, limit: number) => Promise<EventsPage>}
   */
  const pageOf = (signal) => (offset, limit) =>
    api.events(slug, id, { ...asked.current, order, offset, limit }, signal);

  /**
   * Show what a reading of the list comes to, in place of what was held,
   * which stays when the reading fails. The log's one request at a time:
   * an answer overtaken is dropped.
   * @param {(signal: AbortSignal) => Promise<Held & { stuck?: boolean }>} work
   * @param {Held} before
   * @param {readonly string[]} words
   * @param {boolean} newest Whether they are asked for the newest first
   * @param {boolean} [pin] Whether the reader at the end the trace grows
   *   at stays there as they are drawn
   */
  const show = (work, before, words, newest, pin = false) =>
    requests.run(work).then(
      (done) => {
        if (done) {
          const value = done.value;
          // Where the reader is as they come, not as they were asked for
          pinned.current = pin ? edgeOf(list.current, newest) : null;
          setShown({ stuck: false, ...value, words, newest, state: "read", problem: null });
        }
      },
      (problem) => {
        if (problem instanceof Locked) goLocked();
        else {
          const { events, made } = before;
          setShown({ ...READING, events, made, words, newest, state: "failed", problem });
        }
      },
    );

  useEffect(() => {
    const query = askOf(filter.text);
    asked.current = query.ask;
    setShown({ ...READING, words: query.free, newest: latest });
    show((signal) => fromStart(pageOf(signal), PAGE), NOTHING, query.free, latest);
  }, [filter.text, order, reads]);
  useEffect(() => () => requests.stop(), []);

  // The page after those shown. A page of a trace made again since is
  // not put after them: the list is read again from its start, a page
  // further. asked: whether the reader asked for it, as the end of the
  // list in view does not once more came to nothing, or it would ask
  // again each time the page is drawn.
  const more = (asked = false) => {
    const held = latestShown.current;
    if (requests.busy || held.state !== "read" || held.events.length >= held.total) return;
    if (held.stuck && !asked) return;
    const at = held.events.length;
    show(
      async (signal) => {
        const read = pageOf(signal);
        const next = withPage(held, await read(at, PAGE)) ?? (await fromStart(read, at + PAGE));
        return { ...next, stuck: next.events.length <= at };
      },
      held,
      held.words,
      held.newest,
    );
  };
  useNearEnd(end, () => more());

  // The list as far as it is shown, brought up to the trace as it is
  // made now: an event opened was of a trace made again since
  const again = () => {
    const held = latestShown.current;
    if (held.state !== "read") return;
    show(
      (signal) => caughtUp(pageOf(signal), held, held.newest),
      held,
      held.words,
      held.newest,
      tail,
    ).finally(() => setRereads((count) => count + 1));
  };

  // What a row asks of the list, as the list is drawn now: the rows are
  // given calls through it that stay the same, for each to be drawn again
  // for what it shows alone (see Row)
  const asks = useRef({ tied, inContext, again });
  asks.current = { tied, inContext, again };
  const onTie = useCallback(
    /** @type {(value: string, event: TraceEvent) => void} */
    (value, event) => asks.current.tied(value, event),
    [],
  );
  const onContext = useCallback(
    /** @param {TraceEvent} event */ (event) => asks.current.inContext(event),
    [],
  );
  // How a row reads its event whole, the same for every row however often
  // the list is drawn: at its place in the list as it is now, which the
  // events it still holds keep (see joined). One it no longer holds, read
  // again as the row asked, may have another's place there: stale, for
  // the row to ask again once the list is read again.
  /** @type {WholeReader} */
  const whole = useMemo(
    () => ({
      read: async (event, signal) => {
        const now = latestShown.current;
        if (!now.events.includes(event)) throw new Stale();
        return eventAt(slug, id, event.i, now.made, signal);
      },
      stale: () => asks.current.again(),
      listed: String(rereads),
    }),
    [slug, id, rereads],
  );

  // Of a trace followed, the list brought up to each made again, once
  // for each: after what the list was reading, in the order it was read
  // in, and where it was read whole or failed to be brought up to the
  // one before
  useEffect(() => {
    const held = latestShown.current;
    if (!tail || held.made === null || held.made >= trace.made || caught.current === trace.made) {
      return;
    }
    if (requests.busy || held.state === "reading" || held.newest !== latest) return;
    caught.current = trace.made;
    show(
      (signal) => caughtUp(pageOf(signal), held, held.newest),
      held,
      held.words,
      held.newest,
      true,
    );
  }, [tail, trace.made, shown]);

  // The reader at the end the trace grows at stays there as more is
  // drawn: in the view where it was, past what the browser does to keep
  // what is in view in place as rows come before it
  useLayoutEffect(() => {
    const was = pinned.current;
    pinned.current = null;
    const element = list.current;
    if (was === null || !element) return undefined;
    const newest = shown.newest;
    const keep = () => {
      const moved = edgeAt(element, newest) - was;
      if (moved) (scrollerOf(element) ?? window).scrollBy(0, moved);
    };
    keep();
    // And as the rows come into view, each drawn at its own height then,
    // not at the one it is given until it is (see .ev of app.css)
    const observer = new ResizeObserver(keep);
    observer.observe(element);
    const timer = setTimeout(() => observer.disconnect(), SETTLE_MS);
    return () => {
      clearTimeout(timer);
      observer.disconnect();
    };
  }, [shown]);

  const filtered = filter.text.trim() !== "";
  // A list of the events around some alone is their context already
  const placing = filtered && !filterAsked.nearOnly;
  const near = useMemo(() => new Set(filterAsked.near), [filterAsked]);
  const { events, total, all, state } = shown;
  const status =
    state === "reading"
      ? h(Loading, { label: "reading" })
      : state === "failed"
        ? ""
        : total
          ? `${fmt.count(Math.min(events.length, total))}/${fmt.count(total)} events${total !== all ? `, of ${fmt.count(all)}` : ""}`
          : `0/${fmt.count(all)} events`;
  const rows = useMemo(() => listRows(events, shown.newest), [events, shown.newest]);
  const gaps = store.gaps.value;

  /**
   * Focus the row of an event, where it is drawn, and bring it into view
   * @param {number} place
   * @param {ScrollLogicalPosition} [block]
   */
  const focusEvent = (place, block) => {
    const row = list.current?.querySelector(`[data-event="${place}"]`);
    if (row) focusRow(row, block);
  };

  useEffect(() => {
    if (refocus.current === null || state === "reading") return;
    focusEvent(refocus.current);
    refocus.current = null;
  }, [shown]);

  // The event the list shows those around, in the middle of the view
  // and focused, once it is read: the first of them
  useEffect(() => {
    if (state !== "read" || !near.size || placed.current === filter.text) return;
    placed.current = filter.text;
    focusEvent(Math.min(...near), "center");
  }, [shown]);

  return h(
    "section",
    { class: "log", "aria-label": "Events", ref: log },
    h(
      "div",
      { class: "toolbar log__bar", ref: bar },
      h(Presets, {
        items: PRESETS.map((preset) => ({ ...preset, count: presetCount(preset, trace, live) })),
        filter,
        known: KEYS,
        label: "Show events of",
      }),
      h(FilterInput, {
        filter,
        syntax: { ...SYNTAX, what: { ...SYNTAX.what, values: Object.keys(trace.tally.kinds) } },
        placeholder: "who:claude what:bash,read is:wrong turn:2 -is:call words",
        label: "Filter the events",
      }),
      h(
        "div",
        { class: "toolbar__end" },
        h("p", { class: "log-status", role: "status", "aria-live": "polite" }, status),
        h(Switch, {
          on: gaps,
          label: "delta",
          title: "Show the time since the event before each",
          keys: "d",
          onSwitch: store.switchGaps,
        }),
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
    trace.agents?.length ? h(AgentStrip, { agents: trace.agents, filter }) : null,
    h(
      "ol",
      {
        ref: list,
        class: cx("evs", gaps && "evs--gaps"),
        "aria-label": "Events",
        "aria-busy": state === "reading" ? "true" : undefined,
      },
      rows.map((row) =>
        row.day
          ? h("li", { key: row.key, class: "evs__day" }, fmt.dayOf(row.event.t))
          : h(Row, {
              key: row.key,
              event: row.event,
              words: shown.words,
              whole,
              gap: gaps ? row.gap : undefined,
              onTie,
              onContext: placing ? onContext : undefined,
              focal: near.has(row.event.i),
              followed: filterAsked.followed,
            }),
      ),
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
        onClick: () => more(true),
      },
      "more",
    ),
  );
}
