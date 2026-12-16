// The history of the machine's projects, or of one: what their sessions
// and conversations did, day by day, as far back as what is kept of them
// goes. Its figures, then a calendar of the days and the hours of the
// week, shaded by a measure the reader picks (how long Claude worked,
// how long the sandboxes ran, prompts, calls or cost), and what each day
// spent, split by project, by model, by kind of token or by the time
// Claude worked. The server sums the conversations' figures by the hour
// of the page's time zone (see history.py), which days.js gathers.

import { h } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, MOST_NAMES } from "../api.js";
import { cx, keep, kept } from "../dom.js";
import * as fmt from "../format.js";
import { useAnswer, useTitle, useWidth } from "../hooks.js";
import { keepTab, link } from "../router.js";
import * as store from "../store.js";
import { FilterInput, parseQuery, useFilter } from "../components/search.js";
import { Loading, PageHeader, Panel, Stats } from "../components/ui.js";
import { NotFound } from "./locked.js";
import { Failed, useRunReloads } from "./parts.js";
import { ProjectHeader } from "./projects.js";
import { Calendar, CellTip, cellFor, ShadesLegend, WeekHours } from "./history/calendar.js";
import {
  dateSaid,
  DAY_HOURS,
  daysOf,
  nothing,
  ranked,
  shadesOf,
  shiftOf,
  WEEKDAYS,
} from "./history/days.js";
import { hoursSaid, partsOf, Spent, SpentLegend } from "./history/spent.js";

/** @import { ComponentChildren } from "preact" */
/** @import { HistoryAnswer, Project } from "../types" */
/** @import { Day, Did, Days, Group } from "./history/days.js" */
/** @import { Part } from "./history/spent.js" */

const TYPING_MS = 220;
const KEYS = ["project"];
// How long the page waits before asking again while some conversations'
// figures are still made, and how many times
const PENDING_EVERY = 2500;
const PENDING_TRIES = 12;
// Where the split of the bars chosen is kept
const SPLIT_KEY = "airlock-history-split";

/**
 * A measure the calendar is shaded by: its name on its button, what it
 * is of a span, and how its values are said
 * @typedef {{ label: string, of: (did: Did) => number, format: (value: number) => string }} Measure
 */

/** @type {Readonly<Record<string, Measure>>} */
export const MEASURES = {
  worked: { label: "claude worked", of: (did) => did.worked, format: fmt.duration },
  sandbox: { label: "sandboxes ran", of: (did) => did.sandbox, format: fmt.duration },
  prompts: { label: "prompts", of: (did) => did.prompts, format: fmt.count },
  calls: { label: "calls", of: (did) => did.calls, format: fmt.count },
  cost: { label: "cost", of: (did) => did.cost, format: fmt.cost },
};
const FIRST_MEASURE = "worked";

/**
 * How the bars of the days are split: its name on its button, the parts
 * of the bars, the hollow part over them, how values are said and what a
 * tick of the axis is a round number of
 * @typedef {{ label: string, parts: (days: Days) => Part[], over?: Part, format: (value: number) => string, unit?: (top: number) => number, note: string }} Split
 */

/** @type {Part} */
const SAVED = { name: "saved by the cache", swatch: "saved", of: (day) => day.did.saved };

/**
 * The parts of a day's tokens, by kind
 * @type {Part[]}
 */
const TOKEN_KINDS = [
  { name: "read from the cache", swatch: 1, of: (day) => day.did.cached },
  { name: "put in the cache", swatch: 2, of: (day) => day.did.written },
  { name: "read anew", swatch: 3, of: (day) => day.did.fresh },
  { name: "written", swatch: 4, of: (day) => day.did.out },
];

/** @type {Readonly<Record<string, Split>>} */
export const SPLITS = {
  project: {
    label: "cost by project",
    parts: (days) => partsOf(ranked(byName(days.projects), costOf), costOf),
    over: SAVED,
    format: fmt.cost,
    note: "what each day cost, by project, and over it what the cache saved",
  },
  model: {
    label: "cost by model",
    parts: (days) => partsOf(ranked(byName(days.models), costOf), costOf),
    over: SAVED,
    format: fmt.cost,
    note: "what each day cost, by model, and over it what the cache saved",
  },
  tokens: {
    label: "tokens",
    parts: () => TOKEN_KINDS,
    format: fmt.tokens,
    note: "the tokens each day's steps read and wrote, by kind",
  },
  time: {
    label: "time by project",
    parts: (days) => partsOf(ranked(byName(days.projects), workedOf), workedOf),
    format: hoursSaid,
    unit: (top) => (top >= 7200 ? 3600 : 60),
    note: "how long Claude worked each day, by project",
  },
};
const FIRST_SPLIT = "project";
// The splits of the history of one project: by project says nothing
const ONE_PROJECT_SPLITS = Object.fromEntries(
  Object.entries(SPLITS).filter(([name]) => name !== "project"),
);
const FIRST_ONE_PROJECT_SPLIT = "model";

/** @param {Did} did */
const costOf = (did) => did.cost;
/** @param {Did} did */
const workedOf = (did) => did.worked;

/**
 * Groups by their name
 * @param {readonly Group[]} groups
 */
const byName = (groups) => new Map(groups.map((group) => [group.name, group]));

/**
 * The figures of a span, a line each, as a tooltip says them
 * @param {Did} did
 * @returns {([string, string] | null)[]}
 */
export function didRows(did) {
  return [
    ["claude worked", fmt.duration(did.worked)],
    ["sandboxes ran", fmt.duration(did.sandbox)],
    ["prompts", fmt.count(did.prompts)],
    [
      "calls",
      did.failed
        ? `${fmt.count(did.calls)}, ${fmt.count(did.failed)} failed`
        : fmt.count(did.calls),
    ],
    ["cost", fmt.cost(did.cost)],
    did.saved > 0 ? ["cache saved", fmt.cost(did.saved)] : null,
  ];
}

/**
 * What the history comes to in all, of the days it covers. Before the
 * first answer, and while no conversation was read yet, each is being read.
 * @param {{ days: Days | null, answer: HistoryAnswer | null, reading: boolean }} props
 */
function HistoryFigures({ days, answer, reading }) {
  const label = "What the sessions did";
  if (!days || !answer || (reading && !answer.conversations)) {
    return h(Stats, {
      label,
      items: ["days", "sandboxes", "claude worked", "calls", "cost", "cache saved"].map((name) => ({
        label: name,
        reading: true,
      })),
    });
  }
  const total = days.total;
  const active = days.days.filter((day) => day.did.worked > 0 || day.did.sandbox > 0).length;
  const read = total.fresh + total.written + total.cached;
  const would = total.cost + total.saved;
  const partly = answer.pending ? `${fmt.count(answer.pending)} still read` : null;
  return h(Stats, {
    label,
    items: [
      { label: "days", value: fmt.count(active), detail: `of ${fmt.count(days.days.length)}` },
      { label: "sandboxes", value: fmt.duration(total.sandbox) },
      {
        label: "claude worked",
        value: fmt.duration(total.worked),
        detail:
          total.sandbox > 0 ? `${fmt.percent((100 * total.worked) / total.sandbox)} of it` : null,
      },
      { label: "prompts", value: fmt.count(total.prompts), detail: partly },
      {
        label: "calls",
        value: fmt.count(total.calls),
        detail: total.failed ? `${fmt.count(total.failed)} failed` : null,
        tone: total.failed ? "warning" : null,
      },
      {
        label: "cost",
        value: fmt.cost(total.cost),
        detail: answer.unpriced ? `${fmt.count(answer.unpriced)} not priced` : null,
      },
      {
        label: "cache saved",
        value: fmt.cost(total.saved),
        detail: would > 0 ? `${fmt.percent((100 * total.saved) / would)} off` : null,
        tone: total.saved > 0 ? "good" : null,
      },
      {
        label: "tokens",
        value: fmt.tokens(read + total.out),
        detail: read > 0 ? `${fmt.percent((100 * total.cached) / read)} cached` : null,
      },
    ],
  });
}

/**
 * Buttons that pick one of a few, the one picked pressed
 * @param {{ items: Readonly<Record<string, { label: string }>>, picked: string, onPick: (name: string) => void, label: string }} props
 */
function Picks({ items, picked, onPick, label }) {
  return h(
    "div",
    { class: "segs", role: "group", "aria-label": label },
    Object.entries(items).map(([name, item]) =>
      h(
        "button",
        {
          key: name,
          class: "seg",
          type: "button",
          "aria-pressed": String(name === picked),
          onClick: () => onPick(name),
        },
        item.label,
      ),
    ),
  );
}

/**
 * The day picked, a line of what was done in it, by project too
 * @param {{ day: Day, days: Days }} props
 */
function DayPicked({ day, days }) {
  const projects = days.projects
    .map((group) => ({ name: group.name, did: group.days.get(day.key) ?? nothing() }))
    .filter((one) => one.did.worked > 0 || one.did.cost > 0 || one.did.sandbox > 0)
    .sort((one, other) => other.did.cost - one.did.cost || other.did.worked - one.did.worked);
  const said = didRows(day.did)
    .filter((row) => row !== null)
    .map(([name, value]) => `${name} ${value}`);
  return h(
    "p",
    { class: "day-picked" },
    h("span", { class: "day-picked__day" }, dateSaid(day.date)),
    h("span", { class: "day-picked__did" }, said.join(", ")),
    projects.length
      ? h(
          "span",
          { class: "day-picked__projects" },
          projects
            .map((one) => `${one.name} ${fmt.cost(one.did.cost)} ${fmt.duration(one.did.worked)}`)
            .join(", "),
        )
      : null,
  );
}

/**
 * The calendar of the days and the hours of the week, side by side where
 * they fit
 * @param {{ days: Days, measure: string, onMeasure: (name: string) => void, picked: Day | null, onPick: (day: Day | null) => void }} props
 */
function Activity({ days, measure, onMeasure, picked, onPick }) {
  const body = useRef(/** @type {HTMLDivElement | null} */ (null));
  const width = useWidth(body);
  const shown = MEASURES[measure] ?? /** @type {Measure} */ (MEASURES[FIRST_MEASURE]);
  const weeks = Math.ceil(days.days.length / 7);
  const { cell, apart } = cellFor(width || 900, weeks);
  const shades = useMemo(() => shadesOf(days.days.map((day) => shown.of(day.did))), [days, shown]);
  const today = days.days.at(-1);
  return h(
    Panel,
    {
      title: "activity",
      actions: h(Picks, {
        items: MEASURES,
        picked: measure,
        onPick: onMeasure,
        label: "Shade the days by",
      }),
    },
    h(
      "div",
      { ref: body, class: cx("activity", apart && "activity--apart") },
      h(
        "figure",
        { class: "activity__part" },
        h("figcaption", { class: "activity__title" }, `${shown.label}, each day`),
        h(Calendar, {
          days: days.days,
          value: shown.of,
          shades,
          cell,
          today: today ? dateSaid(today.date) : "",
          picked: picked?.key ?? null,
          onPick: (day) => onPick(day.key === picked?.key ? null : day),
          tip: (day) => h(CellTip, { title: dateSaid(day.date), rows: didRows(day.did) }),
        }),
      ),
      h(
        "figure",
        { class: "activity__part" },
        h("figcaption", { class: "activity__title" }, `${shown.label}, each hour of the week`),
        h(WeekHours, {
          week: days.week,
          value: shown.of,
          cell,
          rowNames: apart,
          tip: (weekday, hour) =>
            h(CellTip, {
              title: `${WEEKDAYS[weekday]}, ${String(hour).padStart(2, "0")}:00 to ${String((hour + 1) % DAY_HOURS).padStart(2, "0")}:00, every week`,
              rows: didRows(days.week[weekday]?.[hour] ?? nothing()),
            }),
        }),
      ),
    ),
    h(
      "div",
      { class: "activity__foot" },
      h(ShadesLegend, null),
      picked
        ? h(DayPicked, { day: picked, days })
        : h("p", { class: "text-quiet" }, "a click on a day says what was done in it"),
    ),
  );
}

/**
 * What each day spent, split as the reader picks
 * @param {{ days: Days, picked: Day | null, onPick: (day: Day | null) => void }} props
 */
function SpentPanel({ days, picked, onPick }) {
  const [split, setSplit] = useState(() => {
    const was = kept(SPLIT_KEY);
    return was && was in SPLITS ? was : FIRST_SPLIT;
  });
  const alone = days.projects.length <= 1;
  const splits = alone ? ONE_PROJECT_SPLITS : SPLITS;
  const first = alone ? FIRST_ONE_PROJECT_SPLIT : FIRST_SPLIT;
  const shownSplit = split in splits ? split : first;
  const chosen = splits[shownSplit] ?? /** @type {Split} */ (SPLITS[first]);
  const parts = useMemo(() => chosen.parts(days), [days, chosen]);
  const top = Math.max(
    0,
    ...days.days.map((day) => parts.reduce((sum, part) => sum + part.of(day), 0)),
  );
  return h(
    Panel,
    {
      title: "each day",
      actions: h(Picks, {
        items: splits,
        picked: shownSplit,
        onPick: (name) => {
          setSplit(name);
          keep(SPLIT_KEY, name === FIRST_SPLIT ? null : name);
        },
        label: "Split each day by",
      }),
    },
    h(
      "figure",
      { class: "chart chart--bare" },
      h(
        "figcaption",
        { class: "chart__head" },
        h("span", { class: "chart__title" }, chosen.note),
        h(SpentLegend, { parts, over: chosen.over ?? null }),
      ),
      parts.length
        ? h(Spent, {
            days: days.days,
            parts,
            over: chosen.over ?? null,
            format: chosen.format,
            unit: chosen.unit ? chosen.unit(top) : 1,
            label: chosen.note,
            picked: picked?.key ?? null,
            onPick: (day) => onPick(day.key === picked?.key ? null : day),
            title: (day) => dateSaid(day.date),
          })
        : h("div", { class: "chart__empty" }, "nothing spent yet"),
    ),
  );
}

/**
 * What the history of the projects comes to: the history of all of them
 * or of a project by its slug, filtered by project: on the first
 * @param {{ slug: string, q: string, tab: string }} props
 */
function HistoryBody({ slug, q, tab }) {
  const filter = useFilter(q, { delay: TYPING_MS });
  const { terms, against } = parseQuery(slug ? "" : filter.text, KEYS);
  const ask = {
    slug,
    shift: shiftOf(),
    project: (terms.project ?? []).slice(0, MOST_NAMES),
    not_project: (against.project ?? []).slice(0, MOST_NAMES),
  };
  const asked = JSON.stringify(ask);
  const { answer, problem, reload } = useAnswer((signal) => api.history(ask, signal), [asked]);
  const tries = useRef(0);
  const [picked, setPicked] = useState(/** @type {Day | null} */ (null));
  const measure = tab in MEASURES ? tab : FIRST_MEASURE;

  // Figures are made in the background: ask again while some are not
  const reading = Boolean(answer && answer.pending > 0 && tries.current < PENDING_TRIES);
  useEffect(() => {
    if (!reading) return undefined;
    const timer = setTimeout(() => {
      tries.current += 1;
      reload();
    }, PENDING_EVERY);
    return () => clearTimeout(timer);
  }, [answer]);

  // Read again as a session of it starts or ends
  const runReloads = useRunReloads((run) => !slug || run.project.slug === slug);
  useEffect(() => {
    if (runReloads) reload();
  }, [runReloads]);

  useEffect(() => {
    if (answer) store.nameProjects(answer.projects);
  }, [answer]);

  const days = useMemo(
    () => (answer ? daysOf(answer, new Date(answer.at * 1000)) : null),
    [answer],
  );
  // A day picked of another answer is the same day of this one
  const pickedNow =
    picked && days ? (days.days.find((day) => day.key === picked.key) ?? null) : null;

  /** @type {ComponentChildren} */
  let shown;
  if (!answer || !days) {
    shown = problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading the history" });
  } else {
    shown = [
      h(Activity, {
        days,
        measure,
        onMeasure: (name) => keepTab(name === FIRST_MEASURE ? "" : name),
        picked: pickedNow,
        onPick: setPicked,
      }),
      h(SpentPanel, { days, picked: pickedNow, onPick: setPicked }),
    ];
  }
  return [
    h("div", { class: "stats-slot history-figures" }, h(HistoryFigures, { days, answer, reading })),
    slug
      ? null
      : h(
          "div",
          { class: "toolbar" },
          h(FilterInput, {
            filter,
            placeholder: "project:api -project:infra",
            label: "Filter the history: project: and -project: for the opposite",
          }),
        ),
    h("p", { class: "list-note", role: "status" }, days && answer ? spanSaid(days, answer) : null),
    shown,
  ];
}

/**
 * What the history covers, and how much of it is still read
 * @param {Days} days
 * @param {HistoryAnswer} answer
 */
export function spanSaid(days, answer) {
  const parts = [
    days.first
      ? `since ${dateSaid(days.first.date)}, as far back as the records go`
      : "nothing recorded yet",
    `of ${fmt.plural(answer.conversations, "conversation")}`,
  ];
  if (answer.pending)
    parts.push(`${fmt.count(answer.pending)} still being read, the page fills in`);
  return parts.join(", ");
}

/** @param {{ q: string, tab: string }} props */
export function History({ q, tab }) {
  useTitle("history");
  return [
    h(PageHeader, {
      crumbs: [
        ["airlock", link.overview()],
        ["history", null],
      ],
      title: "history",
      meta: "what the sessions of this machine did, day by day",
    }),
    h(HistoryBody, { slug: "", q, tab }),
  ];
}

/**
 * The history of a project, under its header
 * @param {{ project: string, q: string, tab: string }} props
 */
export function ProjectHistory({ project: slug, q, tab }) {
  const { answer, problem, reload } = useAnswer((signal) => api.projects(signal), []);
  const projects = answer?.projects ?? null;
  /** @type {Project | null} */
  const project = projects?.find((one) => one.slug === slug) ?? null;
  useTitle(project ? `${project.name} history` : "history");
  useEffect(() => {
    if (projects) store.nameProjects(projects);
  }, [projects]);
  if (!projects) {
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading the project" });
  }
  if (!project) {
    return h(NotFound, {
      what: "project",
      hint: "it may be of another state directory",
      back: ["all projects", link.projects()],
    });
  }
  return [h(ProjectHeader, { project, current: "history" }), h(HistoryBody, { slug, q, tab })];
}
