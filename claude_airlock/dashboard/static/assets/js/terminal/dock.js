// What is under a terminal on its page: buttons for the keys a tablet's
// keyboard has not, a box to write a prompt in, and what went wrong.

import { h } from "preact";
import { useState } from "preact/hooks";
import { cx } from "../dom.js";
import { Icon } from "../icons.js";
import { MOST_TYPED } from "./connection.js";
import { STATES } from "./head.js";

/** @import { RefObject, TargetedKeyboardEvent, TargetedPointerEvent } from "preact" */
/** @import { IconName } from "../icons.js" */
/** @import { TerminalAsked, TerminalKey, TerminalState, TerminalWork } from "../types" */

/**
 * A button: its key as tmux names it, what it is called, and what is on
 * it, a word or an arrow
 * @typedef {{ key: TerminalKey, name: string, word?: string, icon?: IconName }} KeyButton
 */

// The buttons, those of each hand together
/** @type {readonly (readonly KeyButton[])[]} */
const KEYS = [
  [
    { key: "Escape", name: "Escape", word: "esc" },
    { key: "C-c", name: "Control C", word: "ctrl-c" },
    { key: "Tab", name: "Tab", word: "tab" },
    { key: "BTab", name: "Shift Tab", word: "shift-tab" },
  ],
  [
    { key: "Left", name: "left", icon: "arrowLeft" },
    { key: "Up", name: "up", icon: "arrowUp" },
    { key: "Down", name: "down", icon: "arrowDown" },
    { key: "Right", name: "right", icon: "arrowRight" },
    { key: "Enter", name: "Enter", word: "enter" },
  ],
];
// The keys an empty box hands on, by their names in a browser: those that
// answer what a session asks, or stop it. Tab is not one, it leaves the box.
/** @type {Readonly<Record<string, TerminalKey>>} */
const HANDED_ON = Object.freeze({
  Escape: "Escape",
  ArrowUp: "Up",
  ArrowDown: "Down",
  ArrowLeft: "Left",
  ArrowRight: "Right",
});
// The most lines the box shows at once where the browser does not size it
// by what is in it, see .composer__text
const MOST_LINES = 6;

/**
 * Whether a key pressed in the box sends what is in it: Enter alone, and
 * not the one that ends a word composed (Japanese, Chinese)
 * @param {Pick<KeyboardEvent, "key" | "shiftKey" | "isComposing">} event
 */
export const sends = (event) => event.key === "Enter" && !event.shiftKey && !event.isComposing;

/**
 * The key of the session's that one pressed in the box is, null for one
 * that is the box's own: any while there is something in it
 * @param {Pick<KeyboardEvent, "key" | "shiftKey" | "ctrlKey" | "altKey" | "metaKey" | "isComposing">} event
 * @param {string} text What is in the box
 * @returns {TerminalKey | null}
 */
export function handedOn({ key, shiftKey, ctrlKey, altKey, metaKey, isComposing }, text) {
  if (text || isComposing || shiftKey || altKey || metaKey) return null;
  if (ctrlKey) return key === "c" ? "C-c" : null;
  return Object.hasOwn(HANDED_ON, key) ? HANDED_ON[key] : null;
}

/**
 * Whether a key pressed over the terminal writes, or pastes, in the box
 * @param {Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey">} event
 */
export const writes = ({ key, ctrlKey, metaKey }) =>
  ctrlKey || metaKey ? key === "v" : key.length === 1;

/**
 * For a button pressed to leave the focus where it is, and the tablet its
 * keyboard
 * @param {TargetedPointerEvent<HTMLButtonElement>} event
 */
export const keepFocus = (event) => event.preventDefault();

/** @param {{ ready: boolean, ask: (asked: TerminalAsked) => Promise<boolean> }} props */
export function KeyBar({ ready, ask }) {
  return h(
    "div",
    { class: "keybar", role: "group", "aria-label": "Keys" },
    KEYS.map((group) =>
      h(
        "div",
        { class: "keybar__group" },
        group.map(({ key, name, word, icon }) =>
          h(
            "button",
            {
              type: "button",
              class: "keybar__key",
              "aria-label": name,
              disabled: !ready,
              onPointerDown: keepFocus,
              onClick: () => ask({ type: "key", key }),
            },
            icon ? h(Icon, { name: icon }) : word,
          ),
        ),
      ),
    ),
  );
}

/**
 * The box a prompt is written in: kept as it is until the session has it.
 * Empty, it hands on the keys that answer what the session asks. box: where
 * the page finds it, to write in it. give: gives the session what was
 * written, and says whether it has it.
 * @param {{ text: string, onText: (text: string) => void, ready: boolean, ask: (asked: TerminalAsked) => Promise<boolean>, give: (text: string) => Promise<boolean>, box: RefObject<HTMLTextAreaElement | null> }} props
 */
export function Composer({ text, onText, ready, ask, give, box }) {
  const [sending, setSending] = useState(false);
  const send = async () => {
    if (!ready || sending) return;
    setSending(true);
    if (await give(text)) onText("");
    setSending(false);
  };
  return h(
    "div",
    { class: "composer" },
    h(
      "label",
      { class: "composer__line" },
      h("span", { class: "composer__prompt", "aria-hidden": "true" }, ">"),
      h("textarea", {
        class: "composer__text",
        ref: box,
        rows: Math.min(MOST_LINES, text.split("\n").length),
        maxLength: MOST_TYPED,
        value: text,
        placeholder: "write to the session",
        "aria-label": "Write to the session",
        enterkeyhint: "send",
        readOnly: sending,
        onInput: (/** @type {{ currentTarget: HTMLTextAreaElement }} */ { currentTarget }) =>
          onText(currentTarget.value),
        onKeyDown: (/** @type {TargetedKeyboardEvent<HTMLTextAreaElement>} */ event) => {
          const key = handedOn(event, text);
          if (!key && !sends(event)) return;
          event.preventDefault();
          if (!key) send();
          else if (ready) ask({ type: "key", key });
        },
      }),
    ),
    h(
      "button",
      {
        type: "button",
        class: cx("btn", "composer__send", text && "composer__send--full"),
        disabled: !ready || sending,
        onPointerDown: keepFocus,
        onClick: send,
      },
      "send",
    ),
  );
}

/**
 * What the reader has to know of what they asked, or of a terminal that
 * is not shown any more, with the way back to what it was of
 * @param {{ tone: string, glyph: string, text: string, work?: TerminalWork | null }} props
 */
export function Told({ tone, glyph, text, work = null }) {
  return h(
    "p",
    { class: cx("told-line", "st", `st--${tone}`), role: "alert" },
    h("span", { class: "st__glyph", "aria-hidden": "true" }, glyph),
    h("span", { class: "told-line__text" }, text),
    work ? h("a", { class: "link", href: work.href }, `open the ${work.place}`) : null,
  );
}

/**
 * Why a terminal is not shown any more, none while it is or will be
 * @param {{ state: TerminalState, work: TerminalWork | null }} props
 */
export function Outcome({ state, work }) {
  if (!("why" in state)) return null;
  const { tone, glyph } = STATES[state.name];
  return h(Told, { tone, glyph, text: state.why, work });
}
