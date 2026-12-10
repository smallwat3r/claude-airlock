// How figures are written, tersely as a terminal writes them: sizes as
// --trace writes them (950 B, 1 kB, 2.3 GB), memory as top does (1.8G),
// lengths of time run together (24m49s), times ago short (3m ago),
// counts compact past ten thousand.

const compact = new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
const money = new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
const dayTime = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
const day = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
const full = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium", hourCycle: "h23" });

// What stands for a value that is not known
export const NONE = "-";

export const isNumber = (value) => typeof value === "number" && Number.isFinite(value);

export function count(value) {
  if (!isNumber(value)) return NONE;
  return Math.abs(value) >= 10000 ? compact.format(value) : whole.format(value);
}

export function cost(value) {
  return isNumber(value) ? money.format(value) : NONE;
}

// In the unit its figure is under 1000 in once rounded, as --trace
// writes it (see size of shown.py)
export function bytes(value) {
  if (!isNumber(value)) return NONE;
  let left = value;
  for (const [unit, digits] of [["B", 0], ["kB", 0], ["MB", 0], ["GB", 1]]) {
    const text = left.toFixed(digits);
    if (Number(text) < 1000) return `${text} ${unit}`;
    left /= 1000;
  }
  return `${left.toFixed(1)} TB`;
}

// Memory as the limits are set, in binary units, as top writes it: one
// rounded up to a whole unit above is written in it (1023.9M is 1.0G)
const MEMORY_UNITS = [["T", 2 ** 40], ["G", 2 ** 30], ["M", 2 ** 20], ["K", 2 ** 10], ["B", 1]];
export function memory(value) {
  if (!isNumber(value)) return NONE;
  const written = (shown) => (shown < 10 ? shown.toFixed(1) : shown.toFixed(0));
  for (const [at, [unit, size]] of MEMORY_UNITS.entries()) {
    if (value < size && size > 1) continue;
    const text = unit === "B" ? value.toFixed(0) : written(value / size);
    if (Number(text) >= 1024 && at > 0) return `${written(1)}${MEMORY_UNITS[at - 1][0]}`;
    return `${text}${unit}`;
  }
  return NONE;
}

export function percent(value, digits = 0) {
  return isNumber(value) ? `${value.toFixed(digits)}%` : NONE;
}

const pad = (number) => String(number).padStart(2, "0");

// A length of time: one below none, as a clock a little off makes it, is
// none at all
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

export function time(epoch) {
  return isNumber(epoch) ? clock.format(new Date(epoch * 1000)) : NONE;
}

export function when(epoch) {
  return isNumber(epoch) ? dayTime.format(new Date(epoch * 1000)) : NONE;
}

export function fullTime(epoch) {
  return isNumber(epoch) ? full.format(new Date(epoch * 1000)) : "";
}

// How long ago, in the largest unit that fits, a date past a week
export function ago(epoch, now = Date.now() / 1000) {
  if (!isNumber(epoch)) return NONE;
  const span = now - epoch;
  // A clock a little off says a moment ahead: that is now
  if (span < -60) return "soon";
  if (span < 10) return "now";
  const steps = [
    [60, "s", 1],
    [3600, "m", 60],
    [86400, "h", 3600],
    [604800, "d", 86400],
  ];
  for (const [under, unit, size] of steps) {
    if (span < under) return `${Math.floor(span / size)}${unit} ago`;
  }
  return day.format(new Date(epoch * 1000));
}

export function plural(number, one, many = `${one}s`) {
  return `${count(number)} ${number === 1 ? one : many}`;
}

export function shortId(id) {
  return typeof id === "string" ? id.slice(0, 8) : "";
}

export function tokens(value) {
  return isNumber(value) ? compact.format(value) : NONE;
}
