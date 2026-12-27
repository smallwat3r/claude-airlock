// The turns of a conversation, each from a prompt to the next: how long
// Claude worked on it and where that time went, the model's or its calls',
// what it called, used, changed and reached, its share of the cost, and
// how long the next prompt was waited for. Over them, a chart of the
// context as each step read it, how much of it was cached, and where it
// was compacted, the cache missed, the mode or the model was switched or
// the API failed. Read apart from the trace, again as it is (see
// Dashboard.section of api.py), each row leads to the turn's events. Of a
// session followed as it runs, the turn that runs works on to now by the
// dashboard's clock between readings, as the timeline draws it.

import { h } from "preact";
import { useMemo } from "preact/hooks";
import { api } from "../../api.js";
import { now } from "../../clock.js";
import * as fmt from "../../format.js";
import { link } from "../../router.js";
import { LineChart } from "../../components/chart.js";
import { workedBy } from "../../components/timeline.js";
import { followQuery, turnQuery } from "../../filters.js";
import { firstRows } from "../../components/table.js";
import { Empty, Facts, Tag, useFirst } from "../../components/ui.js";
import {
  CutShort,
  EventsLink,
  FailedCount,
  PartPending,
  SaidStart,
  useTracePart,
  wrongAmong,
} from "../parts.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Mark, MarkKind, Series } from "../../components/chart.js" */
/** @import { Column } from "../../components/table.js" */
/** @import { CacheMiss, Compaction, SlowCall, Told, ToldApiError, ToldSwitch, TraceRead, Turn, TurnsAnswer, TurnsContext, TurnsCounted, TurnsTime } from "../../types" */

/**
 * A part of a whole, as a share of it, none of no whole
 * @param {number} part
 * @param {number} whole
 */
export const shareOf = (part, whole) => (whole > 0 ? fmt.percent((part / whole) * 100) : fmt.NONE);

/**
 * A turn's bar: how much of its track it takes, as long as the longest
 * turn's the whole track, and how much of it is the model's, the rest
 * its calls', each from 0 to 1
 * @param {{ took: number, model: number }} turn
 * @param {number} longest
 */
export function splitOf(turn, longest) {
  const share = longest > 0 ? Math.min(1, turn.took / longest) : 0;
  const model = turn.took > 0 ? turn.model / turn.took : 0;
  return { share, model };
}

/**
 * A turn as it is at a later time than it was read: one that runs works
 * on to then (see workedBy), the time past what was read its calls'
 * @param {Turn} turn
 * @param {number} until
 * @returns {Turn}
 */
export function turnBy(turn, until) {
  const took = workedBy(turn, until);
  return took === turn.took ? turn : { ...turn, took, tools: turn.tools + took - turn.took };
}

/**
 * The turns of an answer as they are at a later time than it was made,
 * as they were of none (see turnBy): each, where their time went in all,
 * and how long the longest worked
 * @param {TurnsAnswer} answer
 * @param {number | null} until
 * @returns {{ turns: Turn[], time: TurnsTime, longest: number }}
 */
export function turnsOf(answer, until) {
  const turns = until === null ? answer.turns : answer.turns.map((turn) => turnBy(turn, until));
  const more = turns.reduce((sum, turn, at) => sum + turn.took - (answer.turns[at]?.took ?? 0), 0);
  const time = { ...answer, took: answer.took + more, tools: answer.tools + more };
  return { turns, time, longest: Math.max(0, ...turns.map((turn) => turn.took)) };
}

/**
 * Where the time of turns went, in a line: worked, of that the model's
 * and the calls', then waited for the next prompts
 * @param {TurnsTime} time
 */
export function timeSaid(time) {
  const worked = `worked ${fmt.gap(time.took)}`;
  if (!(time.took > 0)) return worked;
  const model = `the model ${fmt.gap(time.model)} (${shareOf(time.model, time.took)})`;
  const tools = `its calls ${fmt.gap(time.tools)} (${shareOf(time.tools, time.took)})`;
  const waited = time.waited > 0 ? `, waited ${fmt.gap(time.waited)} for prompts` : "";
  return `${worked}: ${model}, ${tools}${waited}`;
}

/**
 * The time each tool's calls took, the longest first
 * @param {Record<string, number>} byTool
 */
export const byToolSaid = (byTool) =>
  Object.entries(byTool)
    .map(([tool, seconds]) => `${tool} ${fmt.gap(seconds)}`)
    .join(", ");

/**
 * What the card of the turns tab says: the longest, and how many the
 * user stopped
 * @param {TurnsCounted} counted
 */
export function turnsCard(counted) {
  if (!counted.all) return { count: 0, detail: "no prompt" };
  const stopped = counted.interrupted ? `, ${fmt.count(counted.interrupted)} stopped` : "";
  return { count: counted.all, detail: `longest ${fmt.gap(counted.longest)}${stopped}` };
}

// How a turn's cost is had: Claude Code says what a session cost, not
// what each step did
const COST_SHARE =
  "Claude Code says what the session cost, not what each step did: each turn has its share, by the tokens its steps used at the API's prices for each kind";

/**
 * Of the time a turn worked, the share its calls ran, to sort by
 * @param {Turn} turn
 */
const toolsShare = (turn) => (turn.took > 0 ? turn.tools / turn.took : 0);

/**
 * A turn's time as a bar, as long against the longest turn's: the
 * model's, then its calls'
 * @param {{ turn: Turn, longest: number }} props
 */
function TimeSplit({ turn, longest }) {
  const { share, model } = splitOf(turn, longest);
  const text = `the model ${fmt.gap(turn.model)}, its calls ${fmt.gap(turn.tools)}`;
  return h(
    "span",
    { class: "time-split", role: "img", "aria-label": text, title: text },
    h("span", {
      class: "time-split__track",
      style: { "--share": String(share), "--model": String(model) },
    }),
  );
}

/**
 * What a turn's prompt is said with: that it came from outside, that the
 * user stopped it, that a call of it has no result, which of a session
 * that runs (live) runs still
 * @param {{ turn: Turn, live: boolean }} props
 */
function TurnTags({ turn, live }) {
  return [
    turn.outside
      ? h(Tag, { title: "Its prompt came from outside the session, not from you" }, "outside")
      : null,
    turn.interrupted ? h(Tag, { tone: "warning", title: "You stopped it" }, "stopped") : null,
    turn.running
      ? live
        ? h(Tag, { tone: "accent", title: "A call of it has no result yet" }, "running")
        : h(Tag, { title: "A call of it has no result recorded" }, "no result")
      : null,
  ];
}

/**
 * Whether the first line of a slow call is shown: not where it says no
 * more than why it was made, as an Agent call's does
 * @param {SlowCall} call
 */
export const lineShown = (call) =>
  Boolean(call.line) && !(call.why && call.line.includes(call.why));

// How many of the slowest calls show before the button that shows them all
const SLOWEST_FIRST = 3;

/**
 * The slowest calls of a turn, or of a whole conversation, each leading
 * to all of it in the events, with why Claude made it: the first
 * SLOWEST_FIRST, under a button that shows them all
 * @param {{ calls: readonly SlowCall[], slug: string, id: string }} props
 */
export function SlowestCalls({ calls, slug, id }) {
  const { from, most, more } = useFirst(calls.length, SLOWEST_FIRST);
  const shown = calls.slice(from, from + most);
  const list = h(
    "ol",
    { class: "turn-calls" },
    shown.map((call) =>
      h(
        "li",
        { key: call.link },
        h(
          EventsLink,
          { slug, id, q: followQuery(call.link), title: "The call" },
          `${call.tool} ${fmt.gap(call.seconds)}`,
        ),
        call.failed ? h("span", { class: "text-critical" }, " failed") : null,
        lineShown(call) ? [" ", h("span", { class: "text-quiet" }, call.line)] : null,
        call.why
          ? h(
              "span",
              { class: "turn-calls__why why" },
              h("span", { class: "why__label" }, "why "),
              call.why,
            )
          : null,
      ),
    ),
  );
  return more ? h("div", { class: "slowest" }, list, more) : list;
}

/**
 * What a list cut short names, and how many more it had
 * @param {readonly string[]} names
 * @param {number} more
 */
const namesSaid = (names, more) =>
  [names.join(", "), more ? `${fmt.count(more)} more` : ""].filter(Boolean).join(", and ");

/**
 * All a turn holds, as its row opens: its prompt and what Claude answered
 * last, when it ran, where its time went, its slowest calls, what it did
 * and used, what it changed and reached, and the way to its events.
 * live: whether its session runs
 * @param {{ turn: Turn, slug: string, id: string, live: boolean }} props
 */
function TurnDetail({ turn, slug, id, live }) {
  const { tokens } = turn;
  /** @type {ComponentChildren[]} */
  const did = [
    fmt.plural(turn.calls, "call"),
    turn.agents ? fmt.plural(turn.agents, "subagent") : null,
    turn.compactions ? fmt.plural(turn.compactions, "compaction") : null,
  ].filter(Boolean);
  return h(Facts, {
    rows: [
      [
        "prompt",
        [
          turn.prompt || h("span", { class: "text-quiet" }, "none said"),
          " ",
          h(TurnTags, { turn, live }),
        ],
      ],
      turn.answer ? ["answer", h(SaidStart, { said: turn.answer, slug, id })] : null,
      [
        "events",
        h(EventsLink, { slug, id, q: turnQuery(turn.n), title: "All of it" }, turnQuery(turn.n)),
      ],
      ["started", fmt.fullTime(turn.start)],
      ["time", timeSaid({ ...turn, waited: turn.waited ?? 0 })],
      Object.keys(turn.by_tool).length ? ["by tool", byToolSaid(turn.by_tool)] : null,
      turn.slowest.length ? ["slowest", h(SlowestCalls, { calls: turn.slowest, slug, id })] : null,
      ["did", [did.join(", "), wrongAmong(turn.failed, "failed"), wrongAmong(turn.wrong, "wrong")]],
      tokens.steps
        ? [
            "steps",
            `${fmt.count(tokens.steps)}, ${fmt.tokens(tokens.out)} out${tokens.thinking ? ` (${fmt.tokens(tokens.thinking)} thinking)` : ""}, ${fmt.tokens(tokens.in)} in of which ${fmt.tokens(tokens.new)} not cached`,
          ]
        : null,
      fmt.isNumber(turn.cost)
        ? [
            "cost",
            h(
              "span",
              { title: COST_SHARE },
              `${fmt.cost(turn.cost)}, its share of the session's by what its steps used`,
            ),
          ]
        : null,
      tokens.context ? ["context", `at most ${fmt.tokens(tokens.context)}`] : null,
      turn.files.length
        ? [
            "changed",
            h(
              "a",
              { class: "link", href: link.changes(slug, id, turn.n), title: "What it changed" },
              namesSaid(turn.files, turn.more_files),
            ),
          ]
        : null,
      turn.connections
        ? [
            "reached",
            [
              namesSaid(turn.hosts, 0),
              h("span", { class: "text-quiet" }, `, ${fmt.plural(turn.connections, "connection")}`),
            ],
          ]
        : null,
    ],
  });
}

/**
 * The columns of the turns, each row leading to its events. live:
 * whether their session runs
 * @param {number} longest
 * @param {boolean} live
 * @returns {Column<Turn>[]}
 */
const turnColumns = (longest, live) => [
  {
    id: "n",
    label: "turn",
    data: true,
    link: true,
    cell: (turn) => String(turn.n),
  },
  { id: "start", label: "started", data: true, cell: (turn) => fmt.time(turn.start) },
  {
    id: "prompt",
    label: "prompt",
    text: true,
    className: "cell-prompt",
    cell: (turn) =>
      h(
        "span",
        { class: "cell-line" },
        h("span", { class: "cell-name", title: turn.prompt }, turn.prompt || fmt.NONE),
        h(TurnTags, { turn, live }),
      ),
  },
  { id: "took", label: "worked", numeric: true, cell: (turn) => fmt.gap(turn.took) },
  {
    id: "split",
    label: "model · calls",
    numeric: true,
    sort: toolsShare,
    cell: (turn) => h(TimeSplit, { turn, longest }),
  },
  { id: "calls", label: "calls", numeric: true, cell: (turn) => fmt.count(turn.calls) },
  {
    id: "failed",
    label: "fail",
    numeric: true,
    cell: (turn) => h(FailedCount, { value: turn.failed }),
  },
  {
    id: "out",
    label: "out",
    numeric: true,
    sort: (turn) => turn.tokens.out,
    cell: (turn) => fmt.tokens(turn.tokens.out),
  },
  {
    id: "cost",
    label: "cost",
    numeric: true,
    cell: (turn) => fmt.cost(turn.cost),
  },
  {
    id: "context",
    label: "context",
    numeric: true,
    sort: (turn) => turn.tokens.context,
    cell: (turn) => fmt.tokens(turn.tokens.context),
  },
  {
    id: "waited",
    label: "waited",
    numeric: true,
    cell: (turn) => (turn.waited === null ? fmt.NONE : fmt.gap(turn.waited)),
  },
];

/** @type {readonly MarkKind[]} */
const CONTEXT_MARKS = [
  { kind: "turn", label: "turn" },
  { kind: "compaction", label: "compaction" },
  { kind: "miss", label: "cache miss" },
  { kind: "switch", label: "mode or model" },
  { kind: "api", label: "API error" },
];

/**
 * What the chart says of a compaction: what started it, and how many
 * tokens the context held before and after, what is said of them
 * @param {Compaction} one
 */
export function compactionSaid(one) {
  const trigger = one.trigger ? ` (${one.trigger})` : "";
  const before = fmt.isNumber(one.before) ? `, ${fmt.tokens(one.before)}` : "";
  const after = before && fmt.isNumber(one.after) ? ` to ${fmt.tokens(one.after)}` : "";
  return `compacted${trigger}${before}${after}`;
}

/**
 * What the chart says of a step the cache missed for
 * @param {CacheMiss} one
 */
export const missSaid = (one) =>
  `cache missed, ${fmt.tokens(one.read)} read anew${one.why ? `: ${one.why}` : ""}`;

/**
 * What the chart says of a switch of mode or of model
 * @param {ToldSwitch} one
 */
export const switchSaid = (one) =>
  one.was ? `${one.kind} ${one.was} to ${one.to}` : `${one.kind} ${one.to}`;

/**
 * What the chart says of an error of the API, and the retry it led to
 * @param {ToldApiError} one
 */
export function apiErrorSaid(one) {
  const retry = one.retry ? `, retry ${fmt.count(one.retry)} of ${fmt.count(one.retries)}` : "";
  return `API error${one.error ? `: ${one.error}` : ""}${retry}`;
}

/**
 * The moments the context's chart marks, in the order they came: where
 * each turn started, the compactions and the misses of the cache, and of
 * what the conversation was told, the switches of mode and model and the
 * errors of the API
 * @param {TurnsContext} context
 * @param {readonly Turn[]} turns
 * @param {Pick<Told, "switches" | "api_errors">} told
 * @returns {Mark[]}
 */
export function contextMarks(context, turns, told) {
  return [
    ...turns.map((turn) => ({ t: turn.start, kind: "turn", label: `turn ${turn.n}` })),
    ...context.compactions.map((one) => ({
      t: one.t,
      kind: "compaction",
      label: compactionSaid(one),
    })),
    ...context.misses.map((one) => ({ t: one.t, kind: "miss", label: missSaid(one) })),
    ...told.switches.map((one) => ({ t: one.t, kind: "switch", label: switchSaid(one) })),
    ...told.api_errors.map((one) => ({ t: one.t, kind: "api", label: apiErrorSaid(one) })),
  ].sort((one, other) => one.t - other.t);
}

/** @param {number | undefined} value */
const tokensOf = (value) => fmt.tokens(value);

/**
 * The context over the conversation: what each step of Claude's read and
 * how much of that was cached, with the turns, compactions, misses of the
 * cache, switches and errors of the API marked across it
 * @param {{ context: TurnsContext, turns: readonly Turn[], told: Told }} props
 */
function ContextChart({ context, turns, told }) {
  const series = useMemo(
    () =>
      /** @type {Series[]} */ ([
        { name: "context", values: context.points.map(([t, read]) => [t, read]) },
        { name: "cached", values: context.points.map(([t, , cached]) => [t, cached]) },
      ]),
    [context],
  );
  const marks = useMemo(() => contextMarks(context, turns, told), [context, turns, told]);
  const most = `at most ${fmt.tokens(context.peak)} over ${fmt.plural(context.steps, "step")}`;
  return h(LineChart, {
    title: `context, ${most}`,
    series,
    format: tokensOf,
    marks,
    markKinds: CONTEXT_MARKS,
    empty: "no step read",
  });
}

/**
 * The turns of a conversation, read apart and again as its trace is, a
 * row each, which opens on where its time went and leads to its events:
 * the first so many of them, then all on a click. live: whether its
 * session runs, tail: whether it is followed as it does
 * @param {{ slug: string, id: string, trace: TraceRead, live: boolean, tail: boolean, first: number }} props
 */
export function TurnsSection({ slug, id, trace, live, tail, first }) {
  const reading = useTracePart(api.turns, slug, id, trace);
  const { answer } = reading;
  if (!answer) return h(PartPending, { reading, label: "reading the turns" });
  if (!answer.turns.length)
    return h(Empty, { text: "no prompt", hint: "a turn starts at a prompt of yours" });
  const { context } = answer;
  return [
    context.steps ? h(ContextChart, { context, turns: answer.turns, told: trace.told }) : null,
    h(TurnsWorked, { answer, slug, id, live, tail, first }),
  ];
}

/**
 * Where the time of the turns went, then a row each, see TurnsSection:
 * of a session followed as it runs (tail), as they are by the dashboard's
 * clock (see turnBy), drawn again as it ticks while a turn runs, the
 * chart over them not
 * @param {{ answer: TurnsAnswer, slug: string, id: string, live: boolean, tail: boolean, first: number }} props
 */
function TurnsWorked({ answer, slug, id, live, tail, first }) {
  // The clock is read while a turn runs alone, for the rows not to be
  // drawn again with it otherwise
  const until = tail && answer.turns.some((turn) => turn.running) ? now.value : null;
  const { turns, time, longest } = turnsOf(answer, until);
  return [
    h(
      "p",
      { class: "turns-time" },
      h("span", null, `Claude ${timeSaid(time)}`),
      h(
        "span",
        { class: "turns-time__legend", "aria-hidden": "true" },
        h(
          "span",
          { class: "legend-item" },
          h("span", { class: "legend-swatch legend-swatch--model" }),
          "model",
        ),
        h(
          "span",
          { class: "legend-item" },
          h("span", { class: "legend-swatch legend-swatch--calls" }),
          "calls",
        ),
      ),
    ),
    firstRows(
      {
        caption: "Turns",
        rows: turns,
        rowKey: (turn) => String(turn.n),
        sortBy: "n",
        columns: turnColumns(longest, live),
        rowHref: (turn) => link.events(slug, id, turnQuery(turn.n)),
        detail: (turn) => h(TurnDetail, { turn, slug, id, live }),
        empty: "no turn",
        compact: true,
      },
      first,
    ),
    h(CutShort, { listed: answer.turns.length, more: answer.more }),
  ];
}
