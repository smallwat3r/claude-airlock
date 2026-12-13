// What the dashboard says for a moment in a corner, such as that a text
// was copied: read out once, then gone. One can lead to a page, as an
// alert of a running session leads to it (see alerts.js), which a button
// lets go of before its time.

import { h } from "preact";
import { signal } from "@preact/signals";
import { cx } from "../dom.js";

/** @import { Tone } from "./ui.js" */

/**
 * @typedef {{ id: number, message: string, tone: Tone, href: string | null, title: string | null, leaving: boolean }} Toast
 */

/**
 * How long one is shown, in milliseconds, the page it leads to, and what
 * its link says of where it goes
 * @typedef {{ ms?: number, href?: string | null, title?: string | null }} Shown
 */

// How long one is shown, and how long it takes to go
const SHOWN_MS = 2400;
const LEAVING_MS = 400;

const shown = signal(/** @type {readonly Toast[]} */ ([]));
let made = 0;

/** @param {number} id */
function leave(id) {
  if (!shown.value.some((one) => one.id === id && !one.leaving)) return;
  shown.value = shown.value.map((one) => (one.id === id ? { ...one, leaving: true } : one));
  setTimeout(() => {
    shown.value = shown.value.filter((one) => one.id !== id);
  }, LEAVING_MS);
}

/**
 * Say something for a moment
 * @param {string} message
 * @param {Tone} [tone]
 * @param {Shown} [how]
 */
export function toast(
  message,
  tone = "neutral",
  { ms = SHOWN_MS, href = null, title = null } = {},
) {
  made += 1;
  const id = made;
  shown.value = [...shown.value, { id, message, tone, href, title, leaving: false }];
  setTimeout(() => leave(id), ms);
}

/** @param {{ one: Toast }} props */
function ToastItem({ one }) {
  const gone = () => leave(one.id);
  return h(
    "div",
    { class: cx("toast", `toast--${one.tone}`, one.leaving && "toast--leaving") },
    h("span", { class: "toast__glyph", "aria-hidden": "true" }),
    one.href
      ? [
          h(
            "a",
            { class: "toast__text link", href: one.href, title: one.title, onClick: gone },
            one.message,
          ),
          h(
            "button",
            { class: "toast__close", type: "button", "aria-label": "Dismiss", onClick: gone },
            "×",
          ),
        ]
      : h("span", { class: "toast__text" }, one.message),
  );
}

// Where they are shown, there from the start for each to be read out
export function Toasts() {
  return h(
    "div",
    { class: "toasts", role: "status", "aria-live": "polite" },
    shown.value.map((one) => h(ToastItem, { key: one.id, one })),
  );
}
