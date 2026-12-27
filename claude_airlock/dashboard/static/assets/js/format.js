// How figures are written, tersely as a terminal writes them: sizes as
// --trace writes them (950 B, 1 kB, 2.3 GB), memory as top does (1.8G),
// lengths of time run together (24m49s), times ago short (3m ago),
// counts compact past ten thousand.

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
const money = new Intl.NumberFormat(undefined, {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const clock = new Intl.DateTimeFormat(undefined, {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const dayTime = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const day = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
// The same with the year, for what is not of this one
const dayTimeYear = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const dayYear = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "short",
  day: "numeric",
});
// A time of day with its day, for times that are not all of one day
const dayClock = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const full = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "medium",
  hourCycle: "h23",
});

// What stands for a value that is not known
export const NONE = "-";

/**
 * @param {unknown} value
 * @returns {value is number}
 */
export const isNumber = (value) => typeof value === "number" && Number.isFinite(value);

/** @param {unknown} value */
export function count(value) {
  if (!isNumber(value)) return NONE;
  return Math.abs(value) >= 10000 ? compact.format(value) : whole.format(value);
}

/** @param {unknown} value */
export function cost(value) {
  return isNumber(value) ? money.format(value) : NONE;
}

/**
 * A figure to so many decimals as Python writes one, which --trace does:
 * one exactly half way between two goes to the even of them (6.5 is 6,
 * 2.25 is 2.2), where toFixed takes the larger
 * @param {number} value
 * @param {number} digits
 */
function fixed(value, digits) {
  // Half way exactly, as a figure in binary can be: an odd count of the
  // halves of the last decimal's power of two
  const halves = value * 2 ** (digits + 1);
  if (!Number.isInteger(halves) || halves % 2 === 0) return value.toFixed(digits);
  const below = Math.round(value * 10 ** digits - 0.5);
  return ((below % 2 === 0 ? below : below + 1) / 10 ** digits).toFixed(digits);
}

/**
 * In the unit its figure is under 1000 in once rounded, as --trace
 * writes it (see size of shown.py)
 * @param {unknown} value
 */
export function bytes(value) {
  if (!isNumber(value)) return NONE;
  let left = value;
  for (const [unit, digits] of /** @type {const} */ ([
    ["B", 0],
    ["kB", 0],
    ["MB", 0],
    ["GB", 1],
  ])) {
    const text = fixed(left, digits);
    if (Number(text) < 1000) return `${text} ${unit}`;
    left /= 1000;
  }
  return `${fixed(left, 1)} TB`;
}

// Memory as the limits are set, in binary units, as top writes it: one
// rounded up to a whole unit above is written in it (1023.9M is 1.0G)
const MEMORY_UNITS = /** @type {const} */ ([
  ["T", 2 ** 40],
  ["G", 2 ** 30],
  ["M", 2 ** 20],
  ["K", 2 ** 10],
  ["B", 1],
]);

/** @param {unknown} value */
export function memory(value) {
  if (!isNumber(value)) return NONE;
  /** @param {number} shown */
  const written = (shown) => (shown < 10 ? shown.toFixed(1) : shown.toFixed(0));
  for (const [at, [unit, size]] of MEMORY_UNITS.entries()) {
    if (value < size && size > 1) continue;
    const text = unit === "B" ? value.toFixed(0) : written(value / size);
    const above = MEMORY_UNITS[at - 1];
    if (Number(text) >= 1024 && above) return `${written(1)}${above[0]}`;
    return `${text}${unit}`;
  }
  return NONE;
}

/**
 * @param {unknown} value
 * @param {number} [digits]
 */
export function percent(value, digits = 0) {
  return isNumber(value) ? `${value.toFixed(digits)}%` : NONE;
}

/** @param {number} number */
const pad = (number) => String(number).padStart(2, "0");

/**
 * A length of time: one below none, as a clock a little off makes it, is
 * none at all
 * @param {unknown} seconds
 */
export function duration(seconds) {
  if (!isNumber(seconds)) return NONE;
  const s = Math.max(0, Math.floor(seconds));
  const days = Math.floor(s / 86400);
  const hours = Math.floor((s % 86400) / 3600);
  const minutes = Math.floor((s % 3600) / 60);
  if (days) return `${days}d${pad(hours)}h`;
  if (hours) return `${hours}h${pad(minutes)}m`;
  if (minutes) return `${minutes}m${pad(s % 60)}s`;
  return `${s}s`;
}

/**
 * The time between two events, tersely: in milliseconds below a second,
 * in seconds to a tenth below a minute, then as a length of time (see
 * duration). One below none, of events out of order, with its minus.
 * @param {unknown} seconds
 * @returns {string}
 */
export function gap(seconds) {
  if (!isNumber(seconds)) return NONE;
  if (seconds < 0) return `-${gap(-seconds)}`;
  const ms = Math.round(seconds * 1000);
  if (ms < 1000) return `${ms}ms`;
  const tenths = Math.round(seconds * 10);
  if (tenths < 600) return `${(tenths / 10).toFixed(1)}s`;
  return duration(Math.round(seconds));
}

/** @param {unknown} epoch */
export function time(epoch) {
  return isNumber(epoch) ? clock.format(new Date(epoch * 1000)) : NONE;
}

/**
 * Whether two times are of the same year, as the reader's clock has them
 * @param {number} one
 * @param {number} other
 */
const sameYear = (one, other) =>
  new Date(one * 1000).getFullYear() === new Date(other * 1000).getFullYear();

/**
 * Whether two times are of the same day, as the reader's clock has them
 * @param {number} one
 * @param {number} other
 */
export const sameDay = (one, other) =>
  new Date(one * 1000).toDateString() === new Date(other * 1000).toDateString();

/**
 * A day and a time of it, with its year when that is not this one
 * @param {unknown} epoch
 * @param {number} [now]
 */
export function when(epoch, now = Date.now() / 1000) {
  if (!isNumber(epoch)) return NONE;
  return (sameYear(epoch, now) ? dayTime : dayTimeYear).format(new Date(epoch * 1000));
}

/**
 * A day, with its year when that is not this one
 * @param {unknown} epoch
 * @param {number} [now]
 */
export function dayOf(epoch, now = Date.now() / 1000) {
  if (!isNumber(epoch)) return NONE;
  return (sameYear(epoch, now) ? day : dayYear).format(new Date(epoch * 1000));
}

/**
 * A time among those from first to last: of the day alone while they are
 * all of one day, with its day once they are not, as over a conversation
 * of several days
 * @param {unknown} epoch
 * @param {number} first
 * @param {number} last
 */
export function timeAmong(epoch, first, last) {
  if (!isNumber(epoch)) return NONE;
  return (sameDay(first, last) ? clock : dayClock).format(new Date(epoch * 1000));
}

/** @param {unknown} epoch */
export function fullTime(epoch) {
  return isNumber(epoch) ? full.format(new Date(epoch * 1000)) : "";
}

/**
 * The time as a <time> element's datetime says it, none for one not known
 * @param {unknown} epoch
 */
export function isoTime(epoch) {
  return isNumber(epoch) ? new Date(epoch * 1000).toISOString() : undefined;
}

// The units a time ago is said in, each up to the span it is used under
const AGO_STEPS = /** @type {const} */ ([
  [60, "s", 1],
  [3600, "m", 60],
  [86400, "h", 3600],
  [604800, "d", 86400],
]);

/**
 * How long ago, in the largest unit that fits, a date past a week, with
 * its year when that is not this one
 * @param {unknown} epoch
 * @param {number} [now]
 */
export function ago(epoch, now = Date.now() / 1000) {
  if (!isNumber(epoch)) return NONE;
  const span = now - epoch;
  // A clock a little off says a moment ahead: that is now
  if (span < -60) return "soon";
  if (span < 10) return "now";
  for (const [under, unit, size] of AGO_STEPS) {
    if (span < under) return `${Math.floor(span / size)}${unit} ago`;
  }
  return dayOf(epoch, now);
}

/**
 * @param {number} number
 * @param {string} one
 * @param {string} [many]
 */
export function plural(number, one, many = `${one}s`) {
  return `${count(number)} ${number === 1 ? one : many}`;
}

// Of the words the dashboard writes, in English whatever the locale
const and = new Intl.ListFormat("en-GB", { type: "conjunction" });

/**
 * Words as a list: a, b and c
 * @param {readonly string[]} words
 */
export const listed = (words) => and.format(words);

/**
 * How many a list holds, of how many there are where it holds fewer, as
 * of a list the API gives cut: 12 of 40, or 12
 * @param {number} shown
 * @param {number} [all] None where the list is whole
 */
export const listedCount = (shown, all) =>
  isNumber(all) && all > shown ? `${count(shown)} of ${count(all)}` : count(shown);

/**
 * The first few names of a list and their counts, as a line: Read 12,
 * Bash 6. Empty for an empty list.
 * @param {readonly { name: string, count: number }[]} items The largest first
 * @param {number} [most]
 */
export const topSaid = (items, most = 2) =>
  items
    .slice(0, most)
    .map(({ name, count: number }) => `${name} ${count(number)}`)
    .join(", ");

/** @param {unknown} id */
export function shortId(id) {
  return typeof id === "string" ? id.slice(0, 8) : "";
}

/** @param {unknown} value */
export function tokens(value) {
  return isNumber(value) ? compact.format(value) : NONE;
}

// What shows nothing or changes how a line reads, as the launcher drops
// it before --trace shows a text (see _UNSAFE and _SEPARATORS of
// events.py, whose set this is): the controls but tab and newline, the
// overrides and isolates of direction, what a display may ignore, the
// separators of lines and paragraphs, and half a surrogate pair
const UNSEEN = new RegExp(
  "[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f" +
    "\\u202a-\\u202e\\u2066-\\u2069" +
    "\\u00ad\\u034f\\u061c\\u115f\\u1160\\u17b4\\u17b5\\u180b-\\u180f\\u200b-\\u200f" +
    "\\u2060-\\u206f\\u3164\\ufeff\\uffa0\\ufff0-\\ufffb\\u{1bca0}-\\u{1bca3}" +
    "\\u{1d173}-\\u{1d17a}\\u{13430}-\\u{1343f}\\u{e0000}-\\u{e0fff}" +
    "\\u2028\\u2029\\ud800-\\udfff]",
  "gu",
);

/**
 * A text with each character that shows nothing or changes how a line
 * reads written as JSON writes one, \uXXXX: shown, not followed. Where
 * --trace drops them, what is given to be copied as it is keeps them, in
 * sight. JSON so written is still the JSON of the same values.
 * @param {string} text
 */
export function unseenShown(text) {
  return text.replace(UNSEEN, (found) =>
    Array.from(
      { length: found.length },
      (_, at) => `\\u${found.charCodeAt(at).toString(16).padStart(4, "0")}`,
    ).join(""),
  );
}

// How many tints the subagents are told apart by, each after the one
// before, the first again after the last
const AGENT_TINTS = 6;
// A link of a subagent's, its own (a3) or one of its calls' (a3.7)
const OF_AGENT = /^a([0-9]{1,12})(?:\.[0-9]{1,12})?$/;

/**
 * The subagent a link is of (a3 of a3 and of a3.7), none for a link of
 * no subagent
 * @param {string} link
 */
export function agentOf(link) {
  const found = OF_AGENT.exec(link);
  return found ? `a${found[1]}` : null;
}

/**
 * The number of the subagent a link is of (12 of a12 and of a12.4), for
 * subagents to be put in the order of their numbers and not as text: 0
 * for a link of no subagent
 * @param {string} link
 */
export function agentNumber(link) {
  const found = OF_AGENT.exec(link);
  return found ? Number(found[1]) : 0;
}

/**
 * The class of the tint a subagent is told apart by, by a link of its
 * (a3, a3.7): the same for all of them, none for a link of no subagent.
 * Its number says which it is, the tint is never all there is to it.
 * @param {string} link
 */
export function agentTint(link) {
  const found = OF_AGENT.exec(link);
  if (!found) return null;
  return `agent-tint--${((Math.max(1, Number(found[1])) - 1) % AGENT_TINTS) + 1}`;
}

/**
 * The lines added and removed, as a diff's stat says them, those removed
 * where there are any
 * @param {{ added: number, removed: number }} counts
 */
export const linesSaid = ({ added, removed }) =>
  removed ? `+${count(added)} -${count(removed)}` : `+${count(added)}`;
