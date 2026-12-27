// What is under a terminal on its page: buttons for the keys a tablet's
// keyboard has not, a box to write a prompt in, and what went wrong.

import { h } from "preact";
import { useState } from "preact/hooks";
import { cx } from "../dom.js";
import { Icon } from "../icons.js";
import { MOST_TYPED } from "./connection.js";
import { STATES } from "./head.js";

/** @import { TargetedKeyboardEvent, TargetedPointerEvent } from "preact" */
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
// The most lines the box shows at once where the browser does not size it
// by what is in it, see .composer__text
const MOST_LINES = 6;

/**
 * Whether a key pressed in the box sends what is in it: Enter alone, and
 * not the one that ends a word composed (Japanese, Chinese)
 * @param {Pick<KeyboardEvent, "key" | "shiftKey" | "isComposing">} event
 */
export const sends = (event) => event.key === "Enter" && !event.shiftKey && !event.isComposing;

// A command of the session before a text of several lines: /btw and what
// is asked aside
const COMMAND = /^\/[a-z][\w:-]* (?=[^]*\n)/;

/**
 * What a text in the box asks of the terminal, one after the other:
 * pasted whole and entered, or for an empty one Enter, which takes what a
 * question offers. A command before several lines is typed ahead of them:
 * Claude Code takes one that is pasted with its lines for a prompt.
 * @param {string} text
 * @returns {TerminalAsked[]}
 */
export function promptOf(text) {
  if (!text) return [{ type: "key", key: "Enter" }];
  const [command = ""] = COMMAND.exec(text) ?? [];
  /** @type {TerminalAsked} */
  const pasted = { type: "paste", text: text.slice(command.length), enter: true };
  return command ? [{ type: "keys", text: command }, pasted] : [pasted];
}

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
 * The box a prompt is written in: kept as it is until the session has it
 * @param {{ text: string, onText: (text: string) => void, ready: boolean, ask: (asked: TerminalAsked) => Promise<boolean> }} props
 */
export function Composer({ text, onText, ready, ask }) {
  const [sending, setSending] = useState(false);
  const send = async () => {
    if (!ready || sending) return;
    setSending(true);
    let sent = true;
    for (const asked of promptOf(text)) sent = sent && (await ask(asked));
    if (sent) onText("");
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
          if (!sends(event)) return;
          event.preventDefault();
          send();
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
