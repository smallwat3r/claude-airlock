// What the history of the projects comes to in the page's own time: the
// hours the server sums (see history.py) gathered into the local days of
// a calendar, the hours of a week, and each day's spending split by
// project, by model or by kind of token. Pure, for the drawings of
// calendar.js and spent.js and their tests.

/** @import { HistoryAnswer } from "../../types" */

// Seconds of an hour and of a day, and the days a week has, from Monday
export const HOUR = 3600;
export const DAY = 86400;
export const WEEK_DAYS = 7;
export const DAY_HOURS = 24;
// The fewest days the calendar covers, those a session's records are kept
// by default: a fresh machine shows a month, not a week
export const LEAST_DAYS = 30;
// The groups a day's bar is split into apart, those that spent the most,
// the others summed as one
export const MOST_GROUPS = 5;
export const OTHERS = "others";
// The shades of a cell besides none: of the days that did something, a
// quarter each, the least first
export const SHADES = 4;
// The names of the weekdays, from Monday, and of the months, as the
// page says them whatever the browser's language
export const WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
export const MONTHS = [
  "jan",
  "feb",
  "mar",
  "apr",
  "may",
  "jun",
  "jul",
  "aug",
  "sep",
  "oct",
  "nov",
  "dec",
];

/**
 * A day as the page names it, tue 8 dec 2026, or 8 dec without its
 * weekday and year
 * @param {Date} date
 * @param {boolean} [whole]
 */
export const dateSaid = (date, whole = true) => {
  const day = `${date.getDate()} ${MONTHS[date.getMonth()]}`;
  return whole ? `${WEEKDAYS[weekday(date)]} ${day} ${date.getFullYear()}` : day;
};

/**
 * What was done in a span of time: how long the sandboxes ran and Claude
 * worked, in seconds, the prompts, calls and failures, what the steps cost
 * and the cache saved them in dollars, the tokens they read and wrote, of
 * those read the ones from the cache and those put in it, and the steps
 * whose cost is not known
 * @typedef {object} Did
 * @property {number} sandbox
 * @property {number} worked
 * @property {number} prompts
 * @property {number} calls
 * @property {number} failed
 * @property {number} cost
 * @property {number} saved
 * @property {number} out
 * @property {number} fresh
 * @property {number} written
 * @property {number} cached
 * @property {number} unpriced
 */

/** @returns {Did} */
export const nothing = () => ({
  sandbox: 0,
  worked: 0,
  prompts: 0,
  calls: 0,
  failed: 0,
  cost: 0,
  saved: 0,
  out: 0,
  fresh: 0,
  written: 0,
  cached: 0,
  unpriced: 0,
});

/**
 * Add what was done to a sum of it
 * @param {Did} sum
 * @param {Partial<Did>} more
 */
export function addTo(sum, more) {
  for (const [name, value] of Object.entries(more)) {
    const key = /** @type {keyof Did} */ (name);
    sum[key] += value ?? 0;
  }
  return sum;
}

/** @param {Did} did */
export const didSomething = (did) =>
  did.sandbox > 0 || did.worked > 0 || did.prompts > 0 || did.calls > 0 || did.out > 0;

/**
 * The shift of the hours of the page's time zone from those of UTC, in
 * minutes, as the server takes it: how far past a whole hour its offset
 * is, a quarter of an hour at a time
 * @param {Date} [now]
 */
export function shiftOf(now = new Date()) {
  const past = ((-now.getTimezoneOffset() % 60) + 60) % 60;
  return past - (past % 15);
}

/**
 * When an hour of the answer starts, in seconds since the epoch
 * @param {HistoryAnswer} answer
 * @param {number} hour
 */
export const hourStart = (answer, hour) => hour * HOUR - answer.shift;

/**
 * A day of the calendar by its date in the page's time zone
 * @param {Date} date
 */
export const dayKey = (date) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;

/**
 * The weekday of a date, Monday 0 to Sunday 6
 * @param {Date} date
 */
export const weekday = (date) => (date.getDay() + 6) % WEEK_DAYS;

/**
 * Midnight of the day of a date, in the page's time zone
 * @param {Date} date
 */
export const midnight = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());

/**
 * The day after a date, at midnight: a day of a change of the clock is
 * 23 or 25 hours long
 * @param {Date} date
 * @param {number} [by]
 */
export const dayAfter = (date, by = 1) =>
  new Date(date.getFullYear(), date.getMonth(), date.getDate() + by);

/**
 * A day of the calendar: its date at midnight, its key, its weekday and
 * what was done in it
 * @typedef {{ date: Date, key: string, weekday: number, did: Did }} Day
 */

/**
 * A group a day's bar is split by: its name and what it did each day by
 * the key of the day
 * @typedef {{ name: string, days: Map<string, Did>, total: Did }} Group
 */

/**
 * The history in the page's time: every day of the calendar from the
 * Monday of the first week it covers to today, what was done in each
 * hour of the week, and the groups a day's bar is split by, by project
 * and by model, with what was done in all
 * @typedef {object} Days
 * @property {Day[]} days
 * @property {Did[][]} week what was done each hour of each weekday, [weekday][hour]
 * @property {Group[]} projects
 * @property {Group[]} models
 * @property {Did} total
 * @property {Day | null} first the first day anything was done
 */

/**
 * Of a map by name, the entry of a name, made where it is not there yet
 * @param {Map<string, Group>} groups
 * @param {string} name
 */
function groupOf(groups, name) {
  let group = groups.get(name);
  if (!group) {
    group = { name, days: new Map(), total: nothing() };
    groups.set(name, group);
  }
  return group;
}

/**
 * Add what was done on a day to a group
 * @param {Group} group
 * @param {string} key
 * @param {Partial<Did>} did
 */
function addToGroup(group, key, did) {
  let day = group.days.get(key);
  if (!day) {
    day = nothing();
    group.days.set(key, day);
  }
  addTo(day, did);
  addTo(group.total, did);
}

/**
 * The groups that did the most, by a measure, apart, the others summed
 * as OTHERS after them
 * @param {Map<string, Group>} groups
 * @param {(did: Did) => number} measure
 */
export function ranked(groups, measure) {
  const all = [...groups.values()]
    .filter((group) => measure(group.total) > 0)
    .sort(
      (one, other) => measure(other.total) - measure(one.total) || (one.name < other.name ? -1 : 1),
    );
  if (all.length <= MOST_GROUPS) return all;
  /** @type {Group} */
  const others = { name: OTHERS, days: new Map(), total: nothing() };
  for (const group of all.slice(MOST_GROUPS - 1)) {
    for (const [key, did] of group.days) addToGroup(others, key, did);
  }
  return [...all.slice(0, MOST_GROUPS - 1), others];
}

/**
 * The history of an answer in the page's time zone, up to now, see Days
 * @param {HistoryAnswer} answer
 * @param {Date} now
 * @returns {Days}
 */
export function daysOf(answer, now) {
  /** @type {Map<string, Did>} */
  const byDay = new Map();
  const week = Array.from({ length: WEEK_DAYS }, () => Array.from({ length: DAY_HOURS }, nothing));
  /** @type {Map<string, Group>} */
  const projects = new Map();
  /** @type {Map<string, Group>} */
  const models = new Map();
  const total = nothing();
  /** @type {Date | null} */
  let earliest = null;

  /**
   * @param {number} hour
   * @param {Partial<Did>} did
   */
  const place = (hour, did) => {
    const date = new Date(hourStart(answer, hour) * 1000);
    const key = dayKey(date);
    let day = byDay.get(key);
    if (!day) {
      day = nothing();
      byDay.set(key, day);
    }
    addTo(day, did);
    addTo(/** @type {Did} */ (week[weekday(date)]?.[date.getHours()]), did);
    addTo(total, did);
    if (!earliest || date < earliest) earliest = date;
    return key;
  };

  for (const [hour, project, sandbox, worked, prompts, calls, failed] of answer.work) {
    const did = { sandbox, worked, prompts, calls, failed };
    const key = place(hour, did);
    const named = answer.projects[project]?.name ?? "?";
    addToGroup(groupOf(projects, named), key, did);
  }
  for (const [
    hour,
    project,
    model,
    ,
    out,
    fresh,
    written,
    cached,
    cost,
    saved,
    unpriced,
  ] of answer.used) {
    const did = { out, fresh, written, cached, cost, saved, unpriced };
    const key = place(hour, did);
    addToGroup(groupOf(projects, answer.projects[project]?.name ?? "?"), key, did);
    addToGroup(groupOf(models, answer.models[model] ?? "?"), key, did);
  }

  const today = midnight(now);
  const least = dayAfter(today, 1 - LEAST_DAYS);
  /** @type {Date} */
  const from = earliest && /** @type {Date} */ (earliest) < least ? midnight(earliest) : least;
  const start = dayAfter(from, -weekday(from));
  /** @type {Day[]} */
  const days = [];
  for (let date = start; date <= today; date = dayAfter(date)) {
    const key = dayKey(date);
    days.push({ date, key, weekday: weekday(date), did: byDay.get(key) ?? nothing() });
  }
  const first = days.find((day) => didSomething(day.did)) ?? null;
  return {
    days,
    week,
    projects: [...projects.values()],
    models: [...models.values()],
    total,
    first,
  };
}

/**
 * The least value of each shade past none, of the values of the days
 * that did something: the quarters of them, so that a day of a lot does
 * not leave the others all of the faintest shade
 * @param {readonly number[]} values
 * @returns {number[]}
 */
export function shadesOf(values) {
  const some = values.filter((value) => value > 0).sort((one, other) => one - other);
  if (!some.length) return [];
  return Array.from({ length: SHADES }, (_, at) => {
    const index = Math.floor((at * some.length) / SHADES);
    return /** @type {number} */ (some[Math.min(index, some.length - 1)]);
  });
}

/**
 * The shade of a value, 0 for none, else 1 to SHADES by the least value
 * of each (see shadesOf)
 * @param {number} value
 * @param {readonly number[]} shades
 */
export function shadeOf(value, shades) {
  if (!(value > 0)) return 0;
  let shade = 1;
  shades.forEach((least, at) => {
    if (value >= least) shade = at + 1;
  });
  return shade;
}

/**
 * The weeks of the days, each a column of the calendar from Monday
 * @param {readonly Day[]} days
 * @returns {Day[][]}
 */
export function weeksOf(days) {
  /** @type {Day[][]} */
  const weeks = [];
  for (const day of days) {
    if (day.weekday === 0 || !weeks.length) weeks.push([]);
    weeks.at(-1)?.push(day);
  }
  return weeks;
}
