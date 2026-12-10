// The time the pages say lengths and times ago against, as a signal: a
// page that reads it is drawn again each second, not while it is hidden.
// It is the dashboard's time, not the browser's: over SSH from another
// machine the two clocks differ, and every time a page is given was read
// off the dashboard's.

import { signal } from "@preact/signals";

// How many of the latest differences between the two clocks are kept,
// and below how many seconds they are taken for one clock: an answer is
// made a moment before it comes, which is no difference of clocks
const DIFFERENCES_KEPT = 10;
const SAME_CLOCK = 5;

// The dashboard's clock less the browser's as the latest answers showed
// it, and the difference taken of them, in seconds
/** @type {number[]} */
const differences = [];
let ahead = 0;

// The time it is by the dashboard's clock, as far as its answers told
export const serverNow = () => Date.now() / 1000 + ahead;

export const now = signal(serverNow());

/**
 * Told when the dashboard made an answer, by its own clock. An answer
 * takes a while to come, so it shows the dashboard's clock no further
 * ahead than it is: the largest of the latest differences is the nearest.
 * @param {unknown} at
 * @param {number} [received] When it came, by the browser's clock
 */
export function toldAt(at, received = Date.now() / 1000) {
  if (typeof at !== "number" || !Number.isFinite(at)) return;
  differences.push(at - received);
  if (differences.length > DIFFERENCES_KEPT) differences.shift();
  const nearest = Math.max(...differences);
  ahead = Math.abs(nearest) < SAME_CLOCK ? 0 : nearest;
}

export function startClock() {
  setInterval(() => {
    if (!document.hidden) now.value = serverNow();
  }, 1000);
}
