// What the dashboard says for a moment in a corner, such as that a text
// was copied: read out once, then gone. One can lead to a page, as an
// alert of a running session leads to it (see alerts.js), which a button
// lets go of before its time, and offer a text to copy, as a denial its
// host for the allowlist.

import { h } from "preact";
import { signal } from "@preact/signals";
import { copyText, cx } from "../dom.js";

/** @import { Tone } from "./ui.js" */

/**
 * A text one offers to copy, with what its button says and what is said
 * once it is copied
 * @typedef {{ text: string, label: string, done: string }} Copied
 */

/**
 * @typedef {{ id: number, message: string, tone: Tone, href: string | null, title: string | null, copy: Copied | null, leaving: boolean }} Toast
 */

/**
 * How long one is shown, in milliseconds, the page it leads to, what its
 * link says of where it goes, and a text it offers to copy
 * @typedef {{ ms?: number, href?: string | null, title?: string | null, copy?: Copied | null }} Shown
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
  { ms = SHOWN_MS, href = null, title = null, copy = null } = {},
) {
  made += 1;
  const id = made;
  shown.value = [...shown.value, { id, message, tone, href, title, copy, leaving: false }];
  setTimeout(() => leave(id), ms);
}

/**
 * Copy the text a toast offers, then say whether it was
 * @param {Copied} copy
 */
async function copyOffered(copy) {
  const copied = await copyText(copy.text);
  toast(copied ? copy.done : "the browser did not allow copying", copied ? "good" : "warning");
}

/** @param {{ one: Toast }} props */
function ToastItem({ one }) {
  const gone = () => leave(one.id);
  const { copy } = one;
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
          copy
            ? h(
                "button",
                {
                  class: "btn btn--sm toast__copy",
                  type: "button",
                  title: `copy ${copy.text}`,
                  onClick: () => copyOffered(copy),
                },
                copy.label,
              )
            : null,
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
