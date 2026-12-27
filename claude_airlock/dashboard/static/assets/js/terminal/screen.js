// The terminal as the page draws it: xterm.js in the dashboard's colours,
// its characters as large as the room there is lets the whole of it show.
// It is there to be read: what is typed goes in the box under it (dock.js),
// and it answers nothing a program asks its terminal, which tmux did.

import { Terminal } from "@xterm/xterm";
import { followSwipes } from "./swipe.js";

/** @import { ITheme } from "@xterm/xterm" */
/** @import { Cursor } from "./prompt.js" */

// The sizes of its characters, in pixels: the one they are measured at,
// which a terminal made to fill the page is read at too, the largest and
// the smallest, and by how much one is tried smaller than the other
const MEASURED = 14;
const LARGEST = 17;
const SMALLEST = 5;
const STEP = 0.5;
// The width of its scroll bar, in pixels, kept free beside its last column
const SCROLL_BAR = 14;
// The lines it keeps to scroll back to
const SCROLLBACK = 5000;
// The colours a program names, by the dashboard's token for each: of both
// themes, and each readable on their background
const COLOURS = {
  background: "--color-surface-sunken",
  foreground: "--color-text-primary",
  cursor: "--color-accent",
  cursorAccent: "--color-surface-sunken",
  selectionBackground: "--color-surface-cursor",
  black: "--color-surface-hover",
  red: "--color-critical",
  green: "--color-good",
  yellow: "--color-warning",
  blue: "--color-kind-chat",
  magenta: "--color-kind-tools",
  cyan: "--color-accent",
  white: "--color-text-secondary",
  brightBlack: "--color-text-tertiary",
  brightRed: "--color-critical",
  brightGreen: "--color-good",
  brightYellow: "--color-warning",
  brightBlue: "--color-kind-chat",
  brightMagenta: "--color-kind-tools",
  brightCyan: "--color-accent",
  brightWhite: "--color-text-primary",
};
// To the other screen and back: xterm.js draws no cursor before the
// terminal has had the focus or a program did this
const SHOW_CURSOR = "\x1b[?47h\x1b[?47l";
// The contrast a colour is brought to where a program puts it on another
// than the background
const CONTRAST = 4.5;
// What a program sets the colours of its terminal by: the page keeps its own
const COLOUR_CODES = [4, 10, 11, 12];

/**
 * @param {CSSStyleDeclaration} style
 * @returns {ITheme}
 */
const themeOf = (style) =>
  Object.fromEntries(
    Object.entries(COLOURS).map(([name, token]) => [name, style.getPropertyValue(token).trim()]),
  );

/**
 * The face of what is data, as the pages name it
 * @param {CSSStyleDeclaration} style
 */
const fontOf = (style) => style.getPropertyValue("--font-mono").trim();

/**
 * Resolves once the terminal's face is there: its characters are measured
 * as it opens, which in another face gives another size. Without it the
 * system's is drawn, and measured.
 */
export const fontLoaded = () =>
  Promise.allSettled(
    ["normal", "bold"].map((weight) =>
      document.fonts.load(
        `${weight} ${MEASURED}px ${fontOf(getComputedStyle(document.documentElement))}`,
      ),
    ),
  );

/**
 * The bytes a line of the stream has
 * @param {string} base64
 */
export function bytesOf(base64) {
  const binary = atob(base64);
  return Uint8Array.from(binary, (character) => character.charCodeAt(0));
}

/**
 * How large characters are for so many of them to fit in a room, within
 * SMALLEST and LARGEST, by the size of one at MEASURED
 * @param {{ width: number, height: number }} room
 * @param {{ width: number, height: number }} cell
 * @param {{ columns: number, rows: number }} size
 */
export function fontFor(room, cell, { columns, rows }) {
  const share = Math.min(room.width / (cell.width * columns), room.height / (cell.height * rows));
  const fitting = Math.floor((MEASURED * share) / STEP) * STEP;
  return Math.max(SMALLEST, Math.min(LARGEST, fitting));
}

/**
 * The size of a terminal that fills a room with characters of MEASURED
 * @param {{ width: number, height: number }} room
 * @param {{ width: number, height: number }} cell
 * @returns {[number, number]}
 */
export const sizeFor = (room, cell) => [
  Math.floor(room.width / cell.width),
  Math.floor(room.height / cell.height),
];

/**
 * Whether the terminal takes a key: to scroll by a page alone. The others
 * are the page's, Tab to leave it among them.
 * @param {Pick<KeyboardEvent, "key" | "shiftKey">} event
 */
export const scrollsBy = ({ key, shiftKey }) =>
  shiftKey && (key === "PageUp" || key === "PageDown");

export class Screen {
  /**
   * @param {HTMLElement} box What it is drawn in
   * @param {(away: boolean) => void} scrolled Told whether it shows
   * something else than its end
   */
  constructor(box, scrolled) {
    this.box = box;
    const style = getComputedStyle(document.documentElement);
    this.terminal = new Terminal({
      fontFamily: fontOf(style),
      fontSize: MEASURED,
      scrollback: SCROLLBACK,
      disableStdin: true,
      minimumContrastRatio: CONTRAST,
      theme: themeOf(style),
      // A link a session writes leads nowhere, as in the rest of the pages
      linkHandler: { activate: () => {} },
    });
    for (const code of COLOUR_CODES) this.terminal.parser.registerOscHandler(code, () => true);
    this.terminal.attachCustomKeyEventHandler(scrollsBy);
    this.terminal.onScroll(() => {
      const { viewportY, baseY } = this.terminal.buffer.active;
      scrolled(viewportY < baseY);
    });
    this.terminal.open(box);
    this.terminal.write(SHOW_CURSOR);
    // The size of a character, measured while they are MEASURED
    const drawn = this.#drawn();
    this.cell = {
      width: drawn.width / this.terminal.cols || MEASURED * 0.6,
      height: drawn.height / this.terminal.rows || MEASURED * 1.2,
    };
    /** @type {{ width: number, height: number }} */
    this.room = { width: 0, height: 0 };
    // What a finger moved that is not a whole line yet
    this.swiped = 0;
    this.letGo = followSwipes(box, (pixels) => this.#scroll(pixels));
  }

  /** @param {number} pixels */
  #scroll(pixels) {
    const line = (this.cell.height * (this.terminal.options.fontSize ?? MEASURED)) / MEASURED;
    this.swiped += pixels;
    const lines = Math.trunc(this.swiped / line);
    this.swiped -= lines * line;
    if (lines) this.terminal.scrollLines(-lines);
  }

  /**
   * Draw the terminal anew, of a size
   * @param {Uint8Array} bytes
   * @param {[number, number]} size
   */
  draw(bytes, [columns, rows]) {
    this.terminal.reset();
    this.terminal.resize(columns, rows);
    this.scale();
    return this.write(bytes);
  }

  /**
   * Resolves once it is drawn: what comes after waits for it
   * @param {Uint8Array} bytes
   * @returns {Promise<void>}
   */
  write(bytes) {
    return new Promise((resolve) => this.terminal.write(bytes, resolve));
  }

  /**
   * Have the characters fit the room there is for all of them
   * @param {{ width: number, height: number }} [room]
   */
  scale(room) {
    if (room) this.room = { ...room, width: room.width - SCROLL_BAR };
    const size = { columns: this.terminal.cols, rows: this.terminal.rows };
    this.terminal.options.fontSize = fontFor(this.room, this.cell, size);
    // For what does not fit to be cut between two of its lines
    this.box.style.setProperty("--tty-row", `${this.#drawn().height / size.rows}px`);
  }

  /** How large all of its characters are together */
  #drawn() {
    const drawn = this.box.querySelector(".xterm-screen")?.getBoundingClientRect();
    return { width: drawn?.width ?? 0, height: drawn?.height ?? 0 };
  }

  /** The size of a terminal that would fill the room */
  filling() {
    return sizeFor(this.room, this.cell);
  }

  /**
   * Where its cursor is, and what the screen shows before it
   * @returns {Cursor}
   */
  cursor() {
    const shown = this.terminal.buffer.active;
    const { cursorX: column, cursorY: row } = shown;
    const lines = Array.from({ length: row + 1 }, (_, at) =>
      shown.getLine(shown.baseY + at)?.translateToString(true, 0, at === row ? column : undefined),
    );
    return { row, column, before: lines.join("\n") };
  }

  /** Whether a part of its text is selected, to be copied */
  selected() {
    return this.terminal.hasSelection();
  }

  /** Scroll to its end, where a session is read */
  toEnd() {
    this.terminal.scrollToBottom();
  }

  /** Take the colours of the page's theme again */
  recolour() {
    this.terminal.options.theme = themeOf(getComputedStyle(document.documentElement));
  }

  close() {
    this.letGo();
    this.terminal.dispose();
  }
}
