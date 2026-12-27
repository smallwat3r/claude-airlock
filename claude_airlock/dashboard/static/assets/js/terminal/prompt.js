// How what is written in the box (dock.js) is given to a session: pasted,
// and entered once the terminal shows it. A question of the session's takes
// no paste, and Enter alone would accept what it offers, whatever was
// written.

/** @import { TerminalAsked } from "../types" */

/**
 * Where the cursor of a terminal is, and all its screen shows before it
 * @typedef {{ row: number, column: number, before: string }} Cursor
 */

/**
 * What a prompt is given through: what asks the session, and says whether
 * it has it, where the cursor is, and a wait
 * @typedef {object} Given
 * @property {(asked: TerminalAsked) => Promise<boolean>} ask
 * @property {() => Cursor} cursor
 * @property {(ms: number) => Promise<void>} pause
 */

/**
 * What came of a prompt: the session has it, it was not sent, or the
 * session does not show it, and it was not entered
 * @typedef {"given" | "unsent" | "unseen"} Outcome
 */

// How often the terminal is looked at for what was written, and for how
// long: a session that is busy shows it late. A character alone is often
// the key of a choice, which nothing shows.
const LOOK_MS = 50;
const PASTE_LOOKS = 60;
const KEY_LOOKS = 10;
// Between a paste of several lines and what comes after it. Not every
// program is told where a paste ends: line mode where it reads with
// editline (see PASTE_GAP of chat/terminal/console.py) goes by how close
// together it comes, and would take the Enter for one of its line breaks.
const LINES_MS = 400;
// How much of the end of a text is looked for
const TAIL = 12;
// A command of the session before a text of several lines: /btw and what
// is asked aside
const COMMAND = /^\/[a-z][\w:-]* (?=[^]*\n)/;
// What Claude Code shows in place of a long paste or a picture's path
const FOLDED = /\[(?:Pastedtext|Image)#\d+[^\]]*\]$/;

/** @type {TerminalAsked} */
const ENTER = { type: "key", key: "Enter" };

/**
 * What a text is pasted as: a command before several lines ahead of them,
 * as Claude Code takes one that is pasted with its lines for a prompt
 * @param {string} text
 */
export function pastesOf(text) {
  const [command = ""] = COMMAND.exec(text) ?? [];
  return command ? [command, text.slice(command.length)] : [text];
}

/** @param {string} text */
const squeezed = (text) => text.replace(/\s+/g, "");

/**
 * Whether a text was written where the cursor is, by where it was before.
 * What the lines are broken and indented with is the session's.
 * @param {string} text
 * @param {Cursor} was
 * @param {Cursor} now
 */
export function isWritten(text, was, now) {
  const tail = squeezed(text.trimEnd().split("\n").at(-1) ?? "").slice(-TAIL);
  if (!tail || (was.row === now.row && was.column === now.column)) return false;
  const before = squeezed(now.before);
  return before.endsWith(tail) || FOLDED.test(before);
}

/**
 * Ask something that writes a text, and wait for the terminal to show it
 * @param {TerminalAsked & { text: string }} asked
 * @param {number} looks
 * @param {Given} given
 * @returns {Promise<Outcome>}
 */
async function write(asked, looks, { ask, cursor, pause }) {
  const was = cursor();
  if (!(await ask(asked))) return "unsent";
  for (let left = looks; left; left -= 1) {
    if (isWritten(asked.text, was, cursor())) return "given";
    await pause(LOOK_MS);
  }
  return "unseen";
}

/**
 * Give a session what was written. Nothing is Enter, which takes what a
 * question offers. A character alone is typed: it picks the choice of a
 * question, and is entered where it was written as a prompt.
 * @param {string} text
 * @param {Given} given
 * @returns {Promise<Outcome>}
 */
export async function givePrompt(text, given) {
  const enter = async () => ((await given.ask(ENTER)) ? "given" : "unsent");
  if (!text) return enter();
  if ([...text].length === 1 && text !== "\n") {
    const typed = await write({ type: "keys", text }, KEY_LOOKS, given);
    if (typed === "unseen") return "given";
    return typed === "given" ? enter() : typed;
  }
  for (const part of pastesOf(text)) {
    const pasted = await write({ type: "paste", text: part }, PASTE_LOOKS, given);
    if (pasted !== "given") return pasted;
    if (part.includes("\n")) await given.pause(LINES_MS);
  }
  return enter();
}
