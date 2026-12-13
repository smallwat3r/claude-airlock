// What the pages share of the browser: an element's list of classes, the
// clipboard, what is kept in its storage, which it may refuse, what of a
// row of a list takes the focus, and the box a list scrolls in.

/**
 * The classes of an element, those given as false, null or undefined
 * left out
 * @param {...(string | false | null | undefined)} names
 */
export function cx(...names) {
  return names.filter(Boolean).join(" ");
}

/**
 * Whether the text could be copied: the browser may refuse it
 * @param {string} text
 */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * What is kept under a key, null when nothing is or storage is refused
 * @param {string} key
 */
export function kept(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/**
 * Keep a value under a key, or nothing with null. Where storage is
 * refused, what was chosen lasts as long as the page.
 * @param {string} key
 * @param {string | null} value
 */
export function keep(key, value) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // Storage refused
  }
}

// What marks a box that scrolls what it holds, as the panel of a
// conversation's tabs does on a screen wide and tall enough
export const SCROLLER = "data-scroller";

/**
 * The box a node scrolls in, the nearest around it marked so that does
 * scroll now, none where the page itself does
 * @param {Element | null | undefined} node
 * @returns {HTMLElement | null}
 */
export function scrollerOf(node) {
  const box = node?.parentElement?.closest(`[${SCROLLER}]`);
  return box instanceof HTMLElement && getComputedStyle(box).overflowY !== "visible" ? box : null;
}

/**
 * Where what a box scrolls shows in the window, from its top to its
 * bottom, of the page the window
 * @param {HTMLElement | null} box
 */
export function viewOf(box) {
  if (!box) return { top: 0, bottom: window.innerHeight };
  const at = box.getBoundingClientRect();
  return { top: Math.max(at.top, 0), bottom: Math.min(at.bottom, window.innerHeight) };
}

/**
 * Whether an element is shown: one under a hidden element is not
 * @param {Element | null | undefined} element
 * @returns {element is HTMLElement}
 */
export function isShown(element) {
  return element instanceof HTMLElement && element.offsetParent !== null;
}

/**
 * What of a row of a list takes the focus, as j and k move to it: its
 * first link or button, the arrow that opens it (see RowToggle) only
 * where it has nothing else, so that enter still follows its link
 * @param {Element} row
 * @returns {HTMLElement | null}
 */
export function rowTarget(row) {
  return (
    row.querySelector(/** @type {"a"} */ ("a[href], button:not([data-toggle])")) ??
    row.querySelector(/** @type {"button"} */ ("button[data-toggle]"))
  );
}

/**
 * Focus a row by its link or button (see rowTarget) and bring it into
 * view as block says. Whether it has one to focus.
 * @param {Element} row
 * @param {ScrollLogicalPosition} [block]
 */
export function focusRow(row, block = "nearest") {
  const target = rowTarget(row);
  if (!(target instanceof HTMLElement)) return false;
  target.focus({ preventScroll: true });
  row.scrollIntoView({ block });
  return true;
}

// The keys that step along items in a row, and how far each goes: Home
// and End to either end
const STEP_KEYS = Object.freeze({ ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity });

/**
 * How far a key steps along items in a row, none for a key that does not
 * @param {string} key
 * @returns {number | null}
 */
export const keyStep = (key) =>
  Object.hasOwn(STEP_KEYS, key) ? STEP_KEYS[/** @type {keyof typeof STEP_KEYS} */ (key)] : null;

/**
 * Where a step goes among so many items, from the one at at: from none
 * (-1) to the first going on and the last going back, and a step of
 * Infinity either way to that end. Never past either end.
 * @param {number} count
 * @param {number} at
 * @param {number} step
 */
export function stepped(count, at, step) {
  let to = step;
  if (Number.isFinite(step)) to = at < 0 ? (step > 0 ? 0 : count - 1) : at + step;
  return Math.max(0, Math.min(count - 1, to));
}

/**
 * Of so many rows, the next one after the row at from that fits, or the
 * one before it with a step of -1: from the first or the last where from
 * is none (-1). -1 where none fits that way.
 * @param {number} count
 * @param {number} from
 * @param {1 | -1} step
 * @param {(at: number) => boolean} fits
 */
export function nextFitting(count, from, step, fits) {
  const start = from < 0 ? (step > 0 ? -1 : count) : from;
  for (let at = start + step; at >= 0 && at < count; at += step) {
    if (fits(at)) return at;
  }
  return -1;
}
