// What the pages share of the browser: an element's list of classes, the
// clipboard, and what is kept in its storage, which it may refuse.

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

/**
 * Whether an element is shown: one under a hidden element is not
 * @param {Element | null | undefined} element
 * @returns {element is HTMLElement}
 */
export function isShown(element) {
  return element instanceof HTMLElement && element.offsetParent !== null;
}
