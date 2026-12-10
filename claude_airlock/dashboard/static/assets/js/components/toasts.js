// What the dashboard says for a moment in a corner, such as that a text
// was copied: read out once, then gone.

import { h } from "preact";
import { signal } from "@preact/signals";
import { cx } from "../dom.js";

/** @import { Tone } from "./ui.js" */

/** @typedef {{ id: number, message: string, tone: Tone, leaving: boolean }} Toast */

// How long one is shown, and how long it takes to go
const SHOWN_MS = 2400;
const LEAVING_MS = 400;

const shown = signal(/** @type {readonly Toast[]} */ ([]));
let made = 0;

/**
 * Say something for a moment
 * @param {string} message
 * @param {Tone} [tone]
 */
export function toast(message, tone = "neutral") {
  made += 1;
  const id = made;
  shown.value = [...shown.value, { id, message, tone, leaving: false }];
  setTimeout(() => {
    shown.value = shown.value.map((one) => (one.id === id ? { ...one, leaving: true } : one));
  }, SHOWN_MS);
  setTimeout(() => {
    shown.value = shown.value.filter((one) => one.id !== id);
  }, SHOWN_MS + LEAVING_MS);
}

// Where they are shown, there from the start for each to be read out
export function Toasts() {
  return h(
    "div",
    { class: "toasts", role: "status", "aria-live": "polite" },
    shown.value.map((one) =>
      h(
        "div",
        { key: one.id, class: cx("toast", `toast--${one.tone}`, one.leaving && "toast--leaving") },
        h("span", { class: "toast__glyph", "aria-hidden": "true" }),
        h("span", null, one.message),
      ),
    ),
  );
}
