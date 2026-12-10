// A modal dialog, the one every overlay is: focus held in it (Tab goes
// round), Escape and the backdrop close it, and focus goes back to where
// it was once it closes.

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
 * @param {{ label: string, className?: string, initialFocus?: RefObject<HTMLElement | null>, onClose: () => void, children?: ComponentChildren }} props
 */
export function Dialog({ label, className, initialFocus, onClose, children }) {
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
      const all = focusable(element);
      const first = all[0];
      const last = all.at(-1);
      if (!first || !last) {
        event.preventDefault();
        element.focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey, true);
    document.body.classList.add("has-dialog");
    (initialFocus?.current ?? focusable(element)[0] ?? element).focus();
    return () => {
      document.removeEventListener("keydown", onKey, true);
      document.body.classList.remove("has-dialog");
      if (opener instanceof HTMLElement && opener.isConnected)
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
