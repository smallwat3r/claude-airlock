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
 * Copy a text, then say for a moment whether it was, as done says where
 * it was, and how that is shown. Whether it was.
 * @param {string} text
 * @param {string} [done]
 * @param {Shown} [how]
 */
export async function copySaying(text, done = "copied", how = {}) {
  const copied = await copyText(text);
  if (copied) toast(done, "good", how);
  else toast("the browser did not allow copying", "warning");
  return copied;
}

/**
 * One said: its text, a link where it leads to a page, and where it
 * leads somewhere or offers a text to copy, the button for that and one
 * that lets go of it before its time
 * @param {{ one: Toast }} props
 */
function ToastItem({ one }) {
  const gone = () => leave(one.id);
  const { copy } = one;
  return h(
    "div",
    { class: cx("toast", `toast--${one.tone}`, one.leaving && "toast--leaving") },
    h("span", { class: "toast__glyph", "aria-hidden": "true" }),
    one.href
      ? h(
          "a",
          { class: "toast__text link", href: one.href, title: one.title, onClick: gone },
          one.message,
        )
      : h("span", { class: "toast__text" }, one.message),
    copy
      ? h(
          "button",
          {
            class: "btn btn--sm toast__copy",
            type: "button",
            title: `copy ${copy.text}`,
            onClick: () => copySaying(copy.text, copy.done),
          },
          copy.label,
        )
      : null,
    one.href || copy
      ? h(
          "button",
          { class: "toast__close", type: "button", "aria-label": "Dismiss", onClick: gone },
          "×",
        )
      : null,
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
