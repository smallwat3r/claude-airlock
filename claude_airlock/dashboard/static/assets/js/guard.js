// What no page can make of what a session wrote, whatever it gives
// Preact: markup (Trusted Types refuse it as well), an element or a
// source that loads or runs something, a listener that is not a function,
// or a link out of the dashboard. A slip throws as the page is drawn,
// instead of being shown. Imported first, for every element of every page
// to go through it.

import { options } from "preact";

// A link of the dashboard's own: a route of its hash, a place in the page
// by its id, or the page of a session's terminal and the way back from it.
// A session's text is never made a link.
const OWN_LINK = /^(#(\/|[A-Za-z][\w-]*$)|\/#\/|\/terminal#[\w.~%-]+$)/;
// The elements that load, run or send something, or that change an
// attribute once drawn (SVG's animations), none of which the dashboard
// draws: by their local name, after any prefix
const REFUSED_ELEMENTS = new Set([
  "animate",
  "animatemotion",
  "animatetransform",
  "base",
  "embed",
  "form",
  "frame",
  "iframe",
  "link",
  "meta",
  "object",
  "script",
  "set",
  "style",
]);
// The properties that would load or run something besides the
// dashboard's own files, in small letters: HTML reads the names of
// attributes in any case
const REFUSED = new Set([
  "action",
  "attributename",
  "background",
  "dangerouslysetinnerhtml",
  "formaction",
  "innerhtml",
  "outerhtml",
  "ping",
  "poster",
  "src",
  "srcdoc",
  "srcset",
]);
// A link by any of its names: Preact writes xlinkHref as href
const LINK = /^(xlink:?)?href$/;
const LISTENER = /^on/i;

/**
 * @param {string} type
 * @param {Record<string, unknown>} props
 */
function check(type, props) {
  const local = type.toLowerCase().split(":").at(-1) ?? "";
  if (REFUSED_ELEMENTS.has(local)) throw new Error(`refused <${type}>`);
  for (const [name, value] of Object.entries(props)) {
    if (value === null || value === undefined) continue;
    const lower = name.toLowerCase();
    if (REFUSED.has(lower)) throw new Error(`refused ${name} on <${type}>`);
    if (LINK.test(lower) && !(typeof value === "string" && OWN_LINK.test(value))) {
      throw new Error(`refused a link out of the dashboard on <${type}>`);
    }
    if (LISTENER.test(name) && typeof value !== "function") {
      throw new Error(`refused ${name} that is not a function on <${type}>`);
    }
  }
}

const before = options.vnode;
options.vnode = (vnode) => {
  if (typeof vnode.type === "string") {
    check(vnode.type, /** @type {Record<string, unknown>} */ (vnode.props));
  }
  if (before) before(vnode);
};
