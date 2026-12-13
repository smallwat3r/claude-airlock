// The outline of a conversation's page: its tabs, in their order, and the
// sections of its overview, by the ids a link names them by (tab=turns),
// and the tab a link opens the page on.

// The tabs of a conversation, in their order, in three groups: what
// happened (its overview, its events and the commands it ran), what
// Claude was told and what it touched, and the sandbox it ran in and
// where it is kept. Its overview first, open at first.
export const TABS = /** @type {const} */ ([
  { id: "overview", label: "overview" },
  { id: "events", label: "events" },
  { id: "commands", label: "commands" },
  { id: "context", label: "context", opensGroup: true },
  { id: "files", label: "files" },
  { id: "network", label: "net" },
  { id: "access", label: "access" },
  { id: "health", label: "health", opensGroup: true },
  { id: "record", label: "record" },
]);

// The parts of its overview, one above another, each in a box that
// folds: what went wrong, where its time went, its turns, its subagents
// and what its tools took
export const SECTIONS = /** @type {const} */ ([
  { id: "wrong", label: "went wrong" },
  { id: "timeline", label: "timeline" },
  { id: "turns", label: "turns" },
  { id: "agents", label: "agents" },
  { id: "tools", label: "tools" },
]);

/** @typedef {(typeof TABS)[number]["id"]} TabId */
/** @typedef {(typeof SECTIONS)[number]["id"]} SectionId */
/** @typedef {TabId | SectionId} PartId */

/**
 * Whether a conversation has what the sections that may not be shown are
 * of: something that went wrong, turns and subagents
 * @typedef {{ wrong: boolean, turns: boolean, agents: boolean }} Has
 */

/**
 * The sections a conversation has: what went wrong, its turns and its
 * subagents where it has any, the others always
 * @param {Has} has
 */
export const sectionsOf = (has) =>
  SECTIONS.filter((one) =>
    one.id === "wrong" || one.id === "turns" || one.id === "agents" ? has[one.id] : true,
  );

/**
 * The tab a conversation's page opens on: the one its link names, the
 * overview for a section of it, and the events for a query of them
 * @param {string} tab
 * @param {string} q
 * @returns {string}
 */
export function tabOpened(tab, q) {
  if (SECTIONS.some((one) => one.id === tab)) return "overview";
  if (!tab && q) return "events";
  return tab;
}
