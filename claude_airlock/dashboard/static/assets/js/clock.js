// The time the pages say lengths and times ago against, as a signal: a
// page that reads it is drawn again each second, not while it is hidden.

import { signal } from "@preact/signals";

export const now = signal(Date.now() / 1000);

export function startClock() {
  setInterval(() => {
    if (!document.hidden) now.value = Date.now() / 1000;
  }, 1000);
}
