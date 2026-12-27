// A line of code as every view of code draws it, a diff (diff.js) or a
// file as it is (source.js): its numbers, and its text in the colours of
// its language (see code.js). And what its lines are picked with, by their
// numbers. The numbers and signs are the page's, not text of it: what is
// copied is the lines alone.

import { h } from "preact";
import { useRef } from "preact/hooks";
import { cx } from "../dom.js";

/** @import { Picked } from "../hunks.js" */
/** @import { Piece } from "./code.js" */

/**
 * The pieces of a line, each in the colour of what it is
 * @param {{ pieces: readonly (Piece & { marked?: boolean })[] }} props
 */
function CodePieces({ pieces }) {
  return pieces.map(({ text, kind, marked = false }) =>
    kind || marked
      ? h(
          "span",
          { class: cx(kind && `code--${kind}`, marked && "code--changed") || undefined },
          text,
        )
      : text,
  );
}

/**
 * A line: its number in each column there is of them, which picks it. A
 * number is drawn and not text, and the lines are picked from the keyboard
 * by the button of the head of their hunk. at: where the line is among
 * those it is picked with, side: of two columns, the one it is in, kind:
 * whether it was added or removed, in a diff.
 * @param {{ at: number, numbers: readonly (number | null)[], pieces: readonly (Piece & { marked?: boolean })[], kind?: string, side?: "old" | "now", picked?: boolean }} props
 */
export function CodeLine({ at, numbers, pieces, kind, side, picked = false }) {
  return h(
    "div",
    {
      class: cx("dline", kind && `dline--${kind}`, picked && "dline--picked"),
      "data-at": String(at),
      "data-side": side,
    },
    numbers.map((number) =>
      h("span", { class: "dline__n", "data-n": String(number ?? ""), "aria-hidden": "true" }),
    ),
    h("code", { class: "dline__code" }, h(CodePieces, { pieces }), "\n"),
  );
}

/**
 * The line an element is of the number of, or of any part of where any is
 * asked for, and the column it is in
 * @param {EventTarget | Element | null} target
 * @param {boolean} [any]
 * @returns {{ at: number, side: Picked["side"], on: Element } | null}
 */
function lineAt(target, any = false) {
  if (!(target instanceof Element) || !(any || target.closest(".dline__n"))) return null;
  const line = target.closest("[data-at]");
  if (!(line instanceof HTMLElement)) return null;
  const { at, side } = line.dataset;
  return { at: Number(at), side: side === "old" || side === "now" ? side : null, on: line };
}

/**
 * What the lines of a box are picked with: a press on the number of one,
 * dragged over others by a mouse, or on another with shift. By a finger,
 * which scrolls as it is dragged, a tap on one, then on the last of them
 * while nothing is written yet (more).
 * @param {Picked | null} picked
 * @param {boolean} more
 * @param {(picked: Picked, done: boolean) => void} onPick Told of each
 *   line more, done: whether the last of them is picked too
 */
export function usePicking(picked, more, onPick) {
  const from = useRef(/** @type {{ at: number, side: Picked["side"] } | null} */ (null));
  /** @param {PointerEvent} event @param {boolean} done */
  const pick = (event, done) => {
    const start = from.current;
    const over = lineAt(document.elementFromPoint(event.clientX, event.clientY), true);
    const box = /** @type {Element} */ (event.currentTarget);
    if (!start) return;
    const inside = over && over.side === start.side && box.contains(over.on);
    const to = inside ? over.at : (picked?.to ?? start.at);
    // The pointer moved within the line it was on
    if (!done && picked?.from === start.at && picked.to === to) return;
    onPick({ side: start.side, from: start.at, to }, done);
  };
  return {
    onPointerDown: (/** @type {PointerEvent} */ event) => {
      const line = event.button === 0 ? lineAt(event.target) : null;
      if (!line) return;
      const goesOn =
        picked &&
        picked.side === line.side &&
        (event.shiftKey || (event.pointerType !== "mouse" && more));
      if (event.pointerType === "mouse") event.preventDefault();
      if (goesOn) {
        onPick({ ...picked, to: line.at }, true);
        return;
      }
      from.current = line;
      if (event.pointerType === "mouse") {
        /** @type {Element} */ (event.currentTarget).setPointerCapture(event.pointerId);
        onPick({ side: line.side, from: line.at, to: line.at }, false);
      }
    },
    onPointerMove: (/** @type {PointerEvent} */ event) => {
      if (from.current && event.pointerType === "mouse") pick(event, false);
    },
    onPointerUp: (/** @type {PointerEvent} */ event) => {
      if (from.current) pick(event, true);
      from.current = null;
    },
    onPointerCancel: () => {
      from.current = null;
    },
  };
}
