// A modal dialog, the one every overlay is: focus held in it (Tab goes
// round, from wherever the focus is), what is behind it out of reach
// while it is open, Escape and the backdrop close it, and focus goes back
// to where it was once it closes.

import { h } from "preact";
import { useLayoutEffect, useRef } from "preact/hooks";
import { cx } from "../dom.js";

/** @import { ComponentChildren, RefObject } from "preact" */

const FOCUSABLE =
  "a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])";

/**
 * What can take the focus in a box, in the order Tab goes through it
 * @param {HTMLElement} box
 */
const focusable = (box) =>
  Array.from(box.querySelectorAll(FOCUSABLE)).filter(
    /** @returns {one is HTMLElement} */ (one) =>
      one instanceof HTMLElement && !one.closest("[hidden]"),
  );

/**
 * Where Tab takes the focus in a dialog, null where the browser takes it
 * to the next that can have it by itself. Round from the last to the
 * first, and into the dialog from anywhere else: from the dialog itself,
 * where a click on its text leaves the focus, the browser would go on to
 * what is behind it.
 * @param {readonly HTMLElement[]} all What can take the focus in it, in order
 * @param {HTMLElement} box The dialog
 * @param {Element | null} active What has the focus
 * @param {boolean} back Whether Tab goes backwards, with Shift
 * @returns {HTMLElement | null}
 */
export function tabTo(all, box, active, back) {
  const first = all[0];
  const last = all.at(-1);
  if (!first || !last) return box;
  const among = active !== box && box.contains(active);
  if (!among) return back ? last : first;
  if (back && active === first) return last;
  if (!back && active === last) return first;
  return null;
}

/**
 * Put what is behind a dialog out of reach while it is open, of Tab, of a
 * click and of a screen reader: all that is beside its backdrop, but what
 * is read out as it changes (the toasts). Gives what puts it back.
 * @param {HTMLElement} box The dialog
 */
function holdBehind(box) {
  const backdrop = box.parentElement;
  const behind = Array.from(backdrop?.parentElement?.children ?? []).filter(
    /** @returns {one is HTMLElement} */ (one) =>
      one instanceof HTMLElement && one !== backdrop && !one.inert && !one.matches("[aria-live]"),
  );
  for (const one of behind) one.inert = true;
  return () => {
    for (const one of behind) one.inert = false;
  };
}

/**
 * leaves: set to true by a dialog that closes for another page, whose
 * title takes the focus, not what opened the dialog
 * @param {{ label: string, className?: string, initialFocus?: RefObject<HTMLElement | null>, leaves?: { current: boolean }, onClose: () => void, children?: ComponentChildren }} props
 */
export function Dialog({ label, className, initialFocus, leaves, onClose, children }) {
  const box = useRef(/** @type {HTMLDivElement | null} */ (null));
  const close = useRef(onClose);
  close.current = onClose;

  useLayoutEffect(() => {
    const element = box.current;
    if (!element) return undefined;
    const opener = document.activeElement;
    /** @param {KeyboardEvent} event */
    const onKey = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        close.current();
        return;
      }
      if (event.key !== "Tab") return;
      const to = tabTo(focusable(element), element, document.activeElement, event.shiftKey);
      if (!to) return;
      event.preventDefault();
      to.focus();
    };
    document.addEventListener("keydown", onKey, true);
    document.body.classList.add("has-dialog");
    const release = holdBehind(element);
    (initialFocus?.current ?? focusable(element)[0] ?? element).focus();
    return () => {
      document.removeEventListener("keydown", onKey, true);
      document.body.classList.remove("has-dialog");
      // Before the focus goes back to what is among it
      release();
      if (!leaves?.current && opener instanceof HTMLElement && opener.isConnected)
        opener.focus({ preventScroll: true });
    };
  }, []);

  return h(
    "div",
    {
      class: "backdrop",
      onMouseDown: (/** @type {MouseEvent} */ event) => {
        if (event.target === event.currentTarget) close.current();
      },
    },
    h(
      "div",
      {
        ref: box,
        class: cx("dialog", className),
        role: "dialog",
        "aria-modal": "true",
        "aria-label": label,
        tabIndex: -1,
      },
      children,
    ),
  );
}
