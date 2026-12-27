// The pages, each at a route of the hash: #/runs/ID is a run's page, and
// what follows a ? its query (#/runs?q=status:running), which a page
// keeps in step with its filter so a search can be linked to, the tab
// chosen of a page that has tabs (&tab=commands), and the page of a list
// shown (&page=3), so a link or a reload opens the page as it was. What a
// route takes from the hash is decoded and checked against what an id can
// be, anything else is the page that says there is no such page.

import { signal } from "@preact/signals";

/** @import { ConversationRef } from "./types" */

/**
 * Where the reader is: the page and what its route names, with its query
 * and the tab chosen on it, empty for its first. visit: the count of hash
 * changes, a page drawn anew for each.
 * @typedef {{ q: string, tab: string, visit: number }} Visit
 * @typedef {Visit & { name: "overview" | "runs" | "projects" | "network" | "locked" | "missing" }} PlainRoute
 * @typedef {Visit & { name: "run", run: string }} RunRoute
 * @typedef {Visit & { name: "project" | "projectNetwork" | "projectCode", project: string }} ProjectRoute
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
  ["projectCode", new RegExp(`^/projects/${SEGMENT}/code/?$`), ["project"]],
  ["network", /^\/network\/?$/, []],
  [
    "conversation",
    new RegExp(`^/projects/${SEGMENT}/conversations/${SEGMENT}/?$`),
    ["project", "conversation"],
  ],
  ["locked", /^\/locked\/?$/, []],
];

// The longest query a page takes from its link, and the longest name of
// a tab
const MOST_QUERY = 400;
const MOST_TAB = 40;
// The longest a value of the link is kept, of those it names
/** @type {Readonly<Record<string, number>>} */
const MOST_KEPT = { q: MOST_QUERY, tab: MOST_TAB };
// A page of a list, as a link says it
const PAGE_SAID = /^[1-9][0-9]{0,5}$/;

// A turn, by its number
const TURN_SAID = /^[1-9][0-9]{0,8}$/;
// A line of a file
const LINE_SAID = /^[1-9][0-9]{0,8}$/;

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
  const asked = new URLSearchParams(rawQuery);
  const q = (asked.get("q") || "").slice(0, MOST_QUERY);
  const tab = (asked.get("tab") || "").slice(0, MOST_TAB);
  // A path that is not encoded as a link is, is no page there is
  if (path === null) return { name: "missing", q, tab, visit };
  for (const [name, pattern, keys] of ROUTES) {
    const matched = pattern.exec(path);
    if (!matched) continue;
    /** @type {Record<string, string>} */
    const params = {};
    keys.forEach((key, at) => {
      params[key] = matched[at + 1] ?? "";
    });
    return /** @type {Route} */ ({ name, q, tab, visit, ...params });
  }
  return { name: "missing", q, tab, visit };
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
 * The link to a page, with a query and a tab where one is given
 * @param {string} path
 * @param {string} [q]
 * @param {string} [tab]
 */
function withQuery(path, q, tab) {
  const asked = new URLSearchParams();
  if (q) asked.set("q", q);
  if (tab) asked.set("tab", tab);
  return asked.size ? `#${path}?${asked}` : `#${path}`;
}

/**
 * The path of a conversation's page, each part of it encoded
 * @param {string} slug
 * @param {string} id
 */
const conversationPath = (slug, id) =>
  `/projects/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(id)}`;

// The link to each page, each part of it encoded
export const link = {
  /** @param {string} [q] */
  overview: (q) => withQuery("/", q),
  /** @param {string} [q] */
  runs: (q) => withQuery("/runs", q),
  /** @param {string} id */
  run: (id) => `#/runs/${encodeURIComponent(id)}`,
  // A page of its own, see terminal/page.js
  /** @param {string} id Of the run */
  terminal: (id) => `/terminal#${encodeURIComponent(id)}`,
  // The same page for a session just started, which is no run yet: by its
  // project and the process id of its launcher, see startedIn
  /**
   * @param {string} slug
   * @param {number} launcher
   */
  started: (slug, launcher) => `/terminal#${encodeURIComponent(slug)}~${launcher}`,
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
  /**
   * The code of a project, open on one of its files, by its path below the
   * project, at a line of it
   * @param {string} slug
   * @param {string} [file]
   * @param {number | null} [line]
   */
  projectCode: (slug, file, line) => {
    const asked = new URLSearchParams();
    if (file) asked.set("file", file);
    if (file && line) asked.set("line", String(line));
    const path = `#/projects/${encodeURIComponent(slug)}/code`;
    return asked.size ? `${path}?${asked}` : path;
  },
  /** @param {string} [q] */
  network: (q) => withQuery("/network", q),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {string} [q]
   * @param {string} [tab]
   */
  conversation: (slug, id, q, tab) => withQuery(conversationPath(slug, id), q, tab),
  /**
   * A conversation's page open on its events, those a query finds where
   * one is given
   * @param {string} slug
   * @param {string} id
   * @param {string} [q]
   */
  events: (slug, id, q) => withQuery(conversationPath(slug, id), q, "events"),
  /**
   * A conversation's page open on the files it changed, or on those a
   * turn of it did
   * @param {string} slug
   * @param {string} id
   * @param {number} turn
   */
  changes: (slug, id, turn) => `#${conversationPath(slug, id)}?tab=files&turn=${turn}`,
  locked: () => "#/locked",
};

// What names a session just started, see link.started: the id of a run
// has three parts
const STARTED = /^([^~]+)~([1-9][0-9]{0,9})$/;

/**
 * The project and the launcher of the session just started that the page
 * of a terminal is opened for, null for that of a run
 * @param {string} id What the address of the page names, decoded
 */
export function startedIn(id) {
  const [, slug, launcher] = STARTED.exec(id) ?? [];
  return slug && launcher ? { slug, launcher: Number(launcher) } : null;
}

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

// The tab of the page as its link holds it now, as chosen since it opened
export function currentTab() {
  return resolve(location.hash, visits).tab;
}

// The turn whose changes the link names, none for those of all of them
export function currentTurn() {
  const said = new URLSearchParams(parts(location.hash)[1]).get("turn") ?? "";
  return TURN_SAID.test(said) ? Number(said) : null;
}

// The file of a project the link names, empty for none, and the line of it
export function currentFile() {
  const asked = new URLSearchParams(parts(location.hash)[1]);
  const line = asked.get("line") ?? "";
  return { file: asked.get("file") ?? "", line: LINE_SAID.test(line) ? Number(line) : null };
}

// The page of a list its link says, by the name the list keeps it under:
// the first where it says none
/** @param {string} key */
export function currentPage(key) {
  const said = new URLSearchParams(parts(location.hash)[1]).get(key) ?? "";
  return PAGE_SAID.test(said) ? Number(said) : 1;
}

/**
 * The link of the page with what changed of what follows its ?, set
 * without going anywhere: the history keeps one entry for the page,
 * whatever was typed or chosen on it, or, with push, a new one, for Back
 * to come back to the page as it was. What is not changed is kept, an
 * empty value takes its name away. Nothing where the link is the same.
 * @param {Record<string, string>} changed
 * @param {boolean} [push]
 */
function keep(changed, push = false) {
  const [path, rawQuery] = parts(location.hash);
  const asked = new URLSearchParams(rawQuery);
  for (const [key, value] of Object.entries(changed)) {
    const kept = value.trim().slice(0, MOST_KEPT[key]);
    if (kept) asked.set(key, kept);
    else asked.delete(key);
  }
  const next = asked.size ? `#${path || "/"}?${asked}` : `#${path || "/"}`;
  if (next === (location.hash || "#/")) return;
  if (push) history.pushState(history.state, "", next);
  else history.replaceState(history.state, "", next);
}

/**
 * The query of the page kept in its link, see keep
 * @param {string} q
 */
export const keepQuery = (q) => keep({ q });

/**
 * A query that takes the reader elsewhere on the page, as showing what is
 * tied to an event or the event in context, in a new entry of the
 * history, see keep: Back comes back to the page as it was, read anew
 * @param {string} q
 */
export const pushQuery = (q) => keep({ q }, true);

/**
 * The tab chosen on the page kept in its link, see keep: none for its
 * first tab, which a link without one opens on
 * @param {string} tab
 */
export const keepTab = (tab) => keep({ tab });

/**
 * The turn whose changes are shown kept in its link, see keep: none for
 * those of all of them
 * @param {number | null} turn
 */
export const keepTurn = (turn) => keep({ turn: turn === null ? "" : String(turn) });

/**
 * The page of a list shown kept in its link under the name the list
 * keeps it by, see keep: none for its first
 * @param {string} key
 * @param {number} page
 */
export const keepPage = (key, page) => keep({ [key]: page > 1 ? String(page) : "" });

/**
 * Another file of the project shown, in a new entry of the history, see
 * keep: Back goes to the one before it
 * @param {string} file
 */
export const pushFile = (file) => keep({ file, line: "" }, true);
