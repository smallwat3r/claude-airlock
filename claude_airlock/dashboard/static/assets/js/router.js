// The pages, each at a route of the hash: #/runs/ID is a run's page, and
// what follows a ? its query (#/runs?q=status:running), which a page
// keeps in step with its filter so a search can be linked to. What a
// route takes from the hash is decoded and checked against what an id can
// be, anything else is the page that says there is no such page.

import { signal } from "@preact/signals";

/** @import { ConversationRef } from "./types" */

/**
 * Where the reader is: the page and what its route names, with its query.
 * visit: the count of hash changes, a page drawn anew for each.
 * @typedef {{ q: string, visit: number }} Visit
 * @typedef {Visit & { name: "overview" | "runs" | "projects" | "network" | "locked" | "missing" }} PlainRoute
 * @typedef {Visit & { name: "run", run: string }} RunRoute
 * @typedef {Visit & { name: "project" | "projectNetwork", project: string }} ProjectRoute
 * @typedef {Visit & { name: "conversation", project: string, conversation: string }} ConversationRoute
 * @typedef {PlainRoute | RunRoute | ProjectRoute | ConversationRoute} Route
 * @typedef {Route["name"]} RouteName
 */

const SEGMENT = "([A-Za-z0-9_.~-]{1,400})";

/** @type {readonly [RouteName, RegExp, readonly string[]][]} */
const ROUTES = [
  ["overview", /^\/?$/, []],
  ["runs", /^\/runs\/?$/, []],
  ["run", new RegExp(`^/runs/${SEGMENT}/?$`), ["run"]],
  ["projects", /^\/projects\/?$/, []],
  ["project", new RegExp(`^/projects/${SEGMENT}/?$`), ["project"]],
  ["projectNetwork", new RegExp(`^/projects/${SEGMENT}/network/?$`), ["project"]],
  ["network", /^\/network\/?$/, []],
  [
    "conversation",
    new RegExp(`^/projects/${SEGMENT}/conversations/${SEGMENT}/?$`),
    ["project", "conversation"],
  ],
  ["locked", /^\/locked\/?$/, []],
];

// The longest query a page takes from its link
const MOST_QUERY = 400;

/** @param {string} part */
function decoded(part) {
  try {
    return decodeURIComponent(part);
  } catch {
    return null;
  }
}

/** @param {string} hash */
function parts(hash) {
  const raw = hash.replace(/^#/, "");
  const at = raw.indexOf("?");
  return at < 0 ? [raw, ""] : [raw.slice(0, at), raw.slice(at + 1)];
}

/**
 * @param {string} hash
 * @param {number} visit
 * @returns {Route}
 */
function resolve(hash, visit) {
  const [rawPath = "", rawQuery = ""] = parts(hash);
  const path = decoded(rawPath);
  const q = (new URLSearchParams(rawQuery).get("q") || "").slice(0, MOST_QUERY);
  // A path that is not encoded as a link is, is no page there is
  if (path === null) return { name: "missing", q, visit };
  for (const [name, pattern, keys] of ROUTES) {
    const matched = pattern.exec(path);
    if (!matched) continue;
    /** @type {Record<string, string>} */
    const params = {};
    keys.forEach((key, at) => {
      params[key] = matched[at + 1] ?? "";
    });
    return /** @type {Route} */ ({ name, q, visit, ...params });
  }
  return { name: "missing", q, visit };
}

let visits = 0;

// The page the hash names now
export const route = signal(resolve(location.hash, visits));

// Where the reader was before the page that says the dashboard is
// locked, as a link: where to go back to once it is not (see leaveLocked)
let beforeLocked = "";

// Follow the hash as the reader goes from page to page
export function followHash() {
  window.addEventListener("hashchange", (event) => {
    visits += 1;
    const next = resolve(location.hash, visits);
    if (next.name === "locked" && route.value.name !== "locked") {
      beforeLocked = new URL(event.oldURL).hash;
    }
    route.value = next;
  });
}

/**
 * The link to a page, with a query where one is given
 * @param {string} path
 * @param {string} [q]
 */
const withQuery = (path, q) => (q ? `#${path}?${new URLSearchParams({ q })}` : `#${path}`);

// The link to each page, each part of it encoded
export const link = {
  /** @param {string} [q] */
  overview: (q) => withQuery("/", q),
  /** @param {string} [q] */
  runs: (q) => withQuery("/runs", q),
  /** @param {string} id */
  run: (id) => `#/runs/${encodeURIComponent(id)}`,
  /** @param {string} [q] */
  projects: (q) => withQuery("/projects", q),
  /**
   * @param {string} slug
   * @param {string} [q]
   */
  project: (slug, q) => withQuery(`/projects/${encodeURIComponent(slug)}`, q),
  /**
   * @param {string} slug
   * @param {string} [q]
   */
  projectNetwork: (slug, q) => withQuery(`/projects/${encodeURIComponent(slug)}/network`, q),
  /** @param {string} [q] */
  network: (q) => withQuery("/network", q),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {string} [q]
   */
  conversation: (slug, id, q) =>
    withQuery(`/projects/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(id)}`, q),
  locked: () => "#/locked",
};

/**
 * The link to a conversation's page, null for one no page opens by its
 * id, which --trace alone shows (see CONVERSATION_ID of conversations.py)
 * @param {string} slug
 * @param {Pick<ConversationRef, "id" | "opens">} conversation
 */
export function conversationHref(slug, conversation) {
  return conversation.opens === false ? null : link.conversation(slug, conversation.id);
}

/**
 * Go to a page by its link
 * @param {string} href
 */
export function go(href) {
  location.hash = href.slice(1);
}

// Go to the page that says the dashboard is locked, in the place in the
// history of the page that was refused, which leaveLocked puts back
export function goLocked() {
  location.replace(link.locked());
}

/**
 * Leave the page that says the dashboard is locked for where the reader
 * was before it, the overview when nowhere, as a page loaded locked: in
 * its place in the history, where it took the place of that page
 */
export function leaveLocked() {
  const to = beforeLocked.startsWith("#") ? beforeLocked : link.overview();
  beforeLocked = "";
  location.replace(to);
}

// The query of the page as its link holds it now, as typed since it opened
export function currentQuery() {
  return resolve(location.hash, visits).q;
}

/**
 * The query of the page as its link, set without going anywhere: the
 * history keeps one entry for the page, whatever was typed
 * @param {string} q
 */
export function keepQuery(q) {
  const [path] = parts(location.hash);
  const next = withQuery(path || "/", q.trim());
  if (next !== (location.hash || "#/")) history.replaceState(history.state, "", next);
}
