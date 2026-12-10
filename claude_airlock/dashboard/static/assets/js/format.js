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
    const text = left.toFixed(digits);
    if (Number(text) < 1000) return `${text} ${unit}`;
    left /= 1000;
  }
  return `${left.toFixed(1)} TB`;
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

/** @param {unknown} epoch */
export function time(epoch) {
  return isNumber(epoch) ? clock.format(new Date(epoch * 1000)) : NONE;
}

/** @param {unknown} epoch */
export function when(epoch) {
  return isNumber(epoch) ? dayTime.format(new Date(epoch * 1000)) : NONE;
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
 * How long ago, in the largest unit that fits, a date past a week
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
  return day.format(new Date(epoch * 1000));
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

/** @param {unknown} id */
export function shortId(id) {
  return typeof id === "string" ? id.slice(0, 8) : "";
}

/** @param {unknown} value */
export function tokens(value) {
  return isNumber(value) ? compact.format(value) : NONE;
}
