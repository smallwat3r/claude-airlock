// The dashboard's shell: the bar at the top, the status line at the foot
// (the stream, Docker, the egress proxy, what runs), the theme, the keys,
// the palette that searches every session, and the page the hash names.

// First, for every element of every page to go through it
import "./guard.js";

import { h, render } from "preact";
import { useEffect, useRef } from "preact/hooks";
import { signal } from "@preact/signals";
import { openWhileShown, Stream } from "./api.js";
import { serverNow, startClock } from "./clock.js";
import {
  cx,
  focusRow,
  followPixelRatio,
  isShown,
  keep,
  kept,
  nextFitting,
  rowTarget,
  stepped,
} from "./dom.js";
import * as fmt from "./format.js";
import { followHash, go, goLocked, leaveLocked, link, route } from "./router.js";
import * as store from "./store.js";
import { alertsOn, sayAlert, switchAlerts } from "./components/alerts.js";
import { Dialog } from "./components/dialog.js";
import { Palette } from "./components/search.js";
import { startSession } from "./components/starting.js";
import { keyOfTab, pressTab, pressTabAt, showInPanel } from "./components/tabs.js";
import { Toasts } from "./components/toasts.js";
import { Brand, Keys } from "./components/ui.js";
import { ProjectCode } from "./views/code.js";
import { Conversation } from "./views/conversation.js";
import { Boundary, Locked, Missing } from "./views/locked.js";
import { Network, ProjectNetwork } from "./views/network.js";
import { Overview } from "./views/overview.js";
import { ProjectPage, Projects } from "./views/projects.js";
import { RunPage } from "./views/run.js";
import { Runs } from "./views/runs.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Connection } from "./api.js" */
/** @import { Route, RouteName } from "./router.js" */
/** @import { Command } from "./components/search.js" */
/** @import { Overlay } from "./store.js" */

const NAV = /** @type {const} */ ([
  ["overview", "overview", link.overview()],
  ["runs", "sessions", link.runs()],
  ["projects", "projects", link.projects()],
  ["network", "network", link.network()],
]);
/**
 * Which item of the navigation each page is under
 * @type {Partial<Record<RouteName, string>>}
 */
const SECTION = {
  overview: "overview",
  runs: "runs",
  run: "runs",
  projects: "projects",
  project: "projects",
  projectNetwork: "projects",
  projectCode: "projects",
  conversation: "projects",
  network: "network",
};
const THEMES = /** @type {const} */ (["auto", "light", "dark"]);
const THEME_KEY = "airlock-theme";
// How long g waits for the letter of a page
const LEADER_MS = 1200;
// How long a new page's title waits to be drawn to take the focus
const TITLE_WATCH_MS = 5000;
/** @type {Record<string, () => string>} */
const LEADS = { o: link.overview, s: link.runs, p: link.projects, n: link.network };

/** @typedef {(typeof THEMES)[number]} Theme */

/** @returns {Theme} */
function chosenTheme() {
  const chosen = kept(THEME_KEY);
  return chosen === "light" || chosen === "dark" ? chosen : "auto";
}

const theme = signal(chosenTheme());
/** @param {Theme} shown */
const nextTheme = (shown) => THEMES[(THEMES.indexOf(shown) + 1) % THEMES.length] ?? "auto";

function cycleTheme() {
  const next = nextTheme(theme.value);
  theme.value = next;
  keep(THEME_KEY, next === "auto" ? null : next);
}

// The theme on the page, as theme.js set it first
theme.subscribe((shown) => {
  if (shown === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = shown;
});

/** @param {Overlay} which */
function open(which) {
  if (!store.overlay.value) store.overlay.value = which;
}
const close = () => {
  store.overlay.value = null;
};

/**
 * The command that starts a session, where one can be
 * @returns {readonly Command[]}
 */
const startCommands = () =>
  store.runs.peek()?.host.starts === "up"
    ? [{ title: "start a session in a project", run: () => open("start") }]
    : [];

/** @type {readonly Command[]} */
const COMMANDS = [
  { title: "go to the overview", keys: "g o", run: () => go(link.overview()) },
  { title: "go to the sessions", keys: "g s", run: () => go(link.runs()) },
  { title: "go to the projects", keys: "g p", run: () => go(link.projects()) },
  { title: "go to the network", keys: "g n", run: () => go(link.network()) },
  { title: "sessions running", run: () => go(link.runs("status:running")) },
  { title: "sessions cut short", run: () => go(link.runs("status:cut-short")) },
  { title: "sessions with an open network", run: () => go(link.runs("net:open")) },
  { title: "connections that failed", run: () => go(link.network("is:failed")) },
  { title: "connections the egress filter denied", run: () => go(link.network("is:denied")) },
  { title: "log of what went wrong", run: () => go(link.overview("is:wrong")) },
  { title: "switch the theme", keys: "t", run: cycleTheme },
  {
    title: "mute the alerts of the running sessions, or show them again",
    keys: "a",
    run: switchAlerts,
  },
  {
    title: "the time since the event before each, or not",
    keys: "d",
    run: store.switchGaps,
  },
  { title: "show the keys", keys: "?", run: () => open("help") },
];

/** @type {readonly [string, readonly [readonly string[], string][]][]} */
const HELP = [
  [
    "anywhere",
    [
      [["ctrl", "k"], "search every project, session and conversation"],
      [["/"], "filter this page, or search"],
      [["?"], "these keys"],
      [["t"], "switch the theme"],
      [["a"], "mute the alerts of the running sessions, or show them again"],
    ],
  ],
  [
    "go to",
    [
      [["g", "o"], "the overview"],
      [["g", "s"], "the sessions"],
      [["g", "p"], "the projects"],
      [["g", "n"], "the network"],
    ],
  ],
  [
    "in a list",
    [
      [["j"], "next row, or ↓"],
      [["k"], "previous row, or ↑"],
      [["]", "["], "next or previous row that went wrong"],
      [["n", "p"], "next or previous page"],
      [["enter"], "open it"],
      [["o"], "show all the row holds, or less again"],
      [["esc"], "leave the filter"],
    ],
  ],
  ["a conversation", [[["1-9"], "its tabs in order, the overview first"]]],
  [
    "the events",
    [
      [["d"], "the time since the one before each, or not"],
      [
        ["f"],
        "follow the row: its call, what ran under it and its connections, or its subagent, again for all",
      ],
      [["c"], "of a filtered list, show the row among the events around it"],
    ],
  ],
  [
    "the files changed",
    [
      [["j", "k"], "the next or previous file"],
      [["o"], "fold the file, or open it again"],
    ],
  ],
  [
    "the code of a project",
    [
      [["/"], "find a file by its name, enter opens the first"],
      [["j", "k"], "the next or previous row of the tree"],
      [["enter"], "open the file, or the directory"],
    ],
  ],
  [
    "the timeline, focused",
    [
      [["←", "→"], "the call or connection before or after"],
      [["enter"], "show it in the events"],
      [["esc"], "let go of it, then see all the time again after a drag zoomed in"],
    ],
  ],
  [
    "queries",
    [
      [["status:running"], "a key and its value, a list after a comma: what:bash,read"],
      [["-is:call"], "a minus for the opposite"],
      [
        ["link:a1.3"],
        "the events tied to a call (7), a subagent (a1) or a connection (n2), as f puts it",
      ],
      [["near:120"], "the events around one, by its place, as c puts it"],
      [['"two words"'], "words kept together, every word must be found"],
    ],
  ],
];

/**
 * The tabs of the page, each a command of the palette that chooses it,
 * with its key where it takes one, see pressTabAt
 * @param {HTMLElement | null} main
 * @returns {Command[]}
 */
function tabCommands(main) {
  const list = main?.querySelector("[data-tabs]");
  if (!main || !list) return [];
  return Array.from(list.querySelectorAll('[role="tab"]')).flatMap((tab, at) => {
    const label = tab.getAttribute("data-label");
    if (!label) return [];
    const title = `the ${label} tab of this conversation`;
    const run = () => pressTabAt(main, at);
    const key = keyOfTab(at);
    return [key ? { title, keys: key, run } : { title, run }];
  });
}

/**
 * The sections of the page, each a command of the palette that goes to
 * it, opening it where it was folded
 * @param {HTMLElement | null} main
 * @returns {Command[]}
 */
function sectionCommands(main) {
  if (!main) return [];
  return Array.from(main.querySelectorAll(".sections > .section")).flatMap((section) => {
    const fold = section.querySelector(".panel__fold");
    if (!(fold instanceof HTMLElement)) return [];
    const label = fold.getAttribute("data-label");
    if (!label) return [];
    const run = () => {
      // In a tab's panel kept out of sight, its tab chosen first
      const panel = section.closest('[role="tabpanel"]');
      if (panel instanceof HTMLElement && panel.hidden) {
        document.getElementById(panel.getAttribute("aria-labelledby") ?? "")?.click();
      }
      if (fold.getAttribute("aria-expanded") === "false") fold.click();
      requestAnimationFrame(() => {
        showInPanel(section);
        fold.focus({ preventScroll: true });
      });
    };
    return [{ title: `the ${label} of this conversation`, run }];
  });
}

function Help() {
  return h(
    Dialog,
    { label: "Keys", className: "help", onClose: close },
    // A button closes it too, for a reader with a pointer alone
    h(
      "div",
      { class: "help__top" },
      h("h2", { class: "help__title" }, "keys"),
      h("button", { class: "btn btn--sm", type: "button", onClick: close }, "close"),
    ),
    HELP.map(([title, rows]) =>
      h(
        "section",
        { class: "help__group" },
        h("h3", { class: "help__head" }, title),
        h(
          "dl",
          { class: "help__list" },
          rows.map(([pressed, said]) =>
            h(
              "div",
              { class: "help__row" },
              h("dt", null, h(Keys, { keys: pressed })),
              h("dd", null, said),
            ),
          ),
        ),
      ),
    ),
    h("p", { class: "help__foot" }, h(Keys, { keys: ["esc"] }), " closes"),
  );
}

/** @type {Record<Connection, readonly [string, string, string]>} */
const CONNECTION = {
  connecting: ["warning", "◌ connecting", "Trying to reach the dashboard"],
  live: ["good", "● live", "Updates as the sessions run"],
  closed: ["warning", "◌ reconnecting", "The stream dropped, it opens again by itself"],
  locked: ["critical", "× locked", "Open the address claude-airlock --dashboard prints"],
};

/** @param {{ tone?: string | null, title?: string, children?: ComponentChildren }} props */
function Segment({ tone, title, children }) {
  return h("span", { class: cx("sl__seg", tone && `sl__seg--${tone}`), title }, children);
}

// The status line, as tmux draws one: a segment each
function Statusline() {
  const [tone, text, title] = CONNECTION[store.connection.value];
  const payload = store.runs.value;
  const host = payload?.host;
  const proxy = host?.proxies?.[host.egress_proxy];
  const running = payload?.totals.running ?? 0;
  const flagged = payload?.totals.alerts_live ?? 0;
  return h(
    "footer",
    { class: "statusline", "aria-label": "Status" },
    h(
      "div",
      { class: "sl__side" },
      h(Segment, { tone: "brand" }, "airlock"),
      h(Segment, { tone, title }, text),
      host
        ? [
            host.docker.answered
              ? h(Segment, { title: "Docker answers" }, "docker ok")
              : h(
                  Segment,
                  { tone: "critical", title: host.docker.why || "Docker does not answer" },
                  "docker down",
                ),
            host.proxies === null
              ? h(Segment, { title: "Not known" }, "proxy ?")
              : proxy?.state === "running"
                ? h(Segment, { title: proxy.status }, "proxy up")
                : h(
                    Segment,
                    { title: proxy ? proxy.status : "Starts with a filtered session" },
                    "proxy off",
                  ),
            h(Segment, { tone: running ? "good" : null }, `${fmt.count(running)} running`),
            flagged ? h(Segment, { tone: "serious" }, `${fmt.count(flagged)} flagged`) : null,
          ]
        : null,
    ),
    h(
      "div",
      { class: "sl__side sl__side--end" },
      host
        ? h(Segment, { tone: "quiet", title: "The state directory it reads" }, host.state_dir)
        : null,
      h(AlertsButton, null),
      // The keys, a button for a reader with a pointer alone
      h(
        "button",
        {
          class: "sl__seg sl__seg--quiet sl__button",
          type: "button",
          "aria-keyshortcuts": "?",
          title: "list the keys (?)",
          onClick: () => open("help"),
        },
        "? keys",
      ),
      host ? h(Segment, { tone: "quiet", title: "claude-airlock" }, `v${host.version}`) : null,
    ),
  );
}

// Whether what calls for a look is said as it comes, a button that
// switches it
function AlertsButton() {
  const on = alertsOn.value;
  return h(
    "button",
    {
      class: cx("sl__seg sl__button", on ? "sl__seg--quiet" : "sl__seg--warning"),
      type: "button",
      "aria-keyshortcuts": "a",
      title: on
        ? "Denials, secrets files opened and low health pop up as they come, mute them (a)"
        : "Muted, show denials, secrets files opened and low health as they come (a)",
      onClick: switchAlerts,
    },
    on ? "alerts on" : "alerts muted",
  );
}

function ThemeButton() {
  const shown = theme.value;
  const next = nextTheme(shown);
  return h(
    "button",
    {
      class: "btn topbar__theme",
      type: "button",
      "aria-label": `Theme ${shown}, switch to ${next}`,
      title: `switch to ${next} (t)`,
      onClick: cycleTheme,
    },
    h("span", { class: "text-quiet" }, "theme "),
    shown,
  );
}

/** @param {{ name: RouteName }} props */
function Topbar({ name }) {
  const section = SECTION[name];
  return h(
    "header",
    { class: "topbar" },
    h(Brand, { href: "#/" }),
    h(
      "nav",
      { class: "nav", "aria-label": "Pages" },
      NAV.map(([id, label, href]) =>
        h(
          "a",
          { class: "nav__link", href, "aria-current": id === section ? "page" : undefined },
          label,
        ),
      ),
    ),
    h(
      "button",
      {
        class: "search-trigger",
        type: "button",
        "aria-keyshortcuts": "Control+K Meta+K",
        onClick: () => open("palette"),
      },
      h("span", { class: "search-trigger__prompt", "aria-hidden": "true" }, ">"),
      h(
        "span",
        { class: "search-trigger__text" },
        "search",
        h("span", { class: "visually-hidden" }, " every project, session and conversation"),
      ),
      h(
        "span",
        { class: "keys", "aria-hidden": "true" },
        h("kbd", { class: "kbd" }, "ctrl"),
        h("kbd", { class: "kbd" }, "k"),
      ),
    ),
    h(ThemeButton, null),
  );
}

// The stream of what the running sessions do, told to the store, and
// what of it calls for a look said as it comes
const stream = new Stream({
  onRuns: store.setRuns,
  onActivity: (item) => {
    store.addActivity(item);
    sayAlert(item);
  },
  onNote: store.addNote,
  onConnection: (state) => {
    store.connection.value = state;
  },
});

// The browser has the key again: the stream that was refused for want
// of it is opened anew, and the reader taken back to where they were
function unlocked() {
  if (store.connection.value === "locked") stream.open();
  leaveLocked();
}

/**
 * The page a route names
 * @param {{ at: Route }} props
 */
function View({ at }) {
  switch (at.name) {
    case "overview":
      return h(Overview, { q: at.q });
    case "runs":
      return h(Runs, { q: at.q });
    case "run":
      return h(RunPage, { run: at.run });
    case "projects":
      return h(Projects, { q: at.q });
    case "project":
      return h(ProjectPage, { project: at.project, q: at.q });
    case "projectNetwork":
      return h(ProjectNetwork, { project: at.project, q: at.q });
    case "projectCode":
      return h(ProjectCode, { project: at.project });
    case "network":
      return h(Network, { q: at.q });
    case "conversation":
      return h(Conversation, {
        project: at.project,
        conversation: at.conversation,
        q: at.q,
        tab: at.tab,
      });
    case "locked":
      return h(Locked, { onUnlocked: unlocked });
    case "missing":
      return h(Missing, null);
  }
}

/**
 * The title of a new page takes the focus, as a page load would give it,
 * once it is drawn: a page that reads before it draws its title, or
 * draws it again as more is read, has it focused then. Not once the
 * reader has gone on with a key or a click. Gives what stops watching.
 * @param {HTMLElement} main
 */
function focusTitle(main) {
  const focused = () => {
    const title = main.querySelector("h1");
    if (!title) return;
    const active = document.activeElement;
    if (active === title || (active && active !== document.body && active !== main)) {
      stop();
      return;
    }
    title.tabIndex = -1;
    title.focus({ preventScroll: true });
  };
  const observer = new MutationObserver(focused);
  const timer = setTimeout(() => stop(), TITLE_WATCH_MS);
  function stop() {
    observer.disconnect();
    clearTimeout(timer);
    document.removeEventListener("keydown", stop, true);
    document.removeEventListener("pointerdown", stop, true);
  }
  observer.observe(main, { childList: true, subtree: true });
  document.addEventListener("keydown", stop, true);
  document.addEventListener("pointerdown", stop, true);
  focused();
  return stop;
}

/**
 * The rows of the page that are shown
 * @param {HTMLElement} main
 */
const rowsOf = (main) => Array.from(main.querySelectorAll("[data-row]")).filter(isShown);

/**
 * The rows of the page j and k move through: those shown that lead
 * somewhere or open, each its link or button focused (see rowTarget).
 * Whether the page has any
 * @param {HTMLElement} main
 * @param {number} step
 * @returns {boolean}
 */
function moveRow(main, step) {
  const rows = rowsOf(main).filter((row) => rowTarget(row));
  const at = rows.findIndex((row) => row.contains(document.activeElement));
  const row = rows[stepped(rows.length, at, step)];
  return row ? focusRow(row) : false;
}

// What a row that went wrong is marked by: an event's, a line of a log's
// and a table's
const WRONG_ROW = ".ev--wrong, .logline--wrong, .row--wrong";

/**
 * Move to the next row that went wrong, after the row of the focus, or
 * the one before it with a step of -1, as j and k move to the next row.
 * Whether there was one.
 * @param {HTMLElement} main
 * @param {1 | -1} step
 */
function moveWrong(main, step) {
  const rows = rowsOf(main);
  const from = rows.findIndex((row) => row.contains(document.activeElement));
  const fits = (/** @type {number} */ at) => {
    const row = rows[at];
    return Boolean(row?.matches(WRONG_ROW) && rowTarget(row));
  };
  const row = rows[nextFitting(rows.length, from, step, fits)];
  return row ? focusRow(row) : false;
}

/**
 * What presses a button of the row of the focus, where it has one
 * @param {string} selector
 */
const pressInRow = (selector) => () => {
  const button = document.activeElement?.closest("[data-row]")?.querySelector(selector);
  if (button instanceof HTMLElement) button.click();
};

// Open the row of the focus on all it holds, or close it: by its arrow
// (see RowToggle), or by its head where the row is an event that opens
const toggleRow = pressInRow("button[data-toggle], button[aria-expanded]");
// Follow it to what is tied to it, and show its event among those around
// it, by their buttons (see EventRow), where it has them
const followRow = pressInRow("[data-follow]");
const placeRow = pressInRow("[data-context]");

/**
 * Turn the page of the list of the focus, or of the first list shown that
 * has pages, by its button (see Pager), where there is one to turn to
 * @param {HTMLElement} main
 * @param {"next" | "previous"} way
 */
function turnPage(main, way) {
  const list = document.activeElement?.closest("[data-paged]");
  const within = list instanceof HTMLElement && main.contains(list) ? list : main;
  const button = Array.from(within.querySelectorAll(`[data-turn="${way}"]`)).find(isShown);
  if (button instanceof HTMLButtonElement && !button.disabled) button.click();
}

// The arrows that move through the rows, and which way, see keysOf
/** @type {Record<string, number>} */
const ARROWS = { ArrowDown: 1, ArrowUp: -1 };

/**
 * The keys of the dashboard, see HELP
 * @param {HTMLElement} main
 */
function keysOf(main) {
  let leader = 0;
  /** @param {KeyboardEvent} event */
  return (event) => {
    if (event.defaultPrevented || event.altKey || store.overlay.value) return;
    // Ctrl-K and Cmd-K search from anywhere, a field too
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      open("palette");
      return;
    }
    if (event.ctrlKey || event.metaKey) return;
    const target = event.target instanceof Element ? event.target : null;
    if (target?.closest("input, textarea, select, [contenteditable]")) {
      if (
        event.key === "Escape" &&
        target instanceof HTMLElement &&
        target.matches("[data-filter]")
      ) {
        event.preventDefault();
        target.blur();
        // Back to the rows it filters, for j and k
        main.focus({ preventScroll: true });
      }
      return;
    }
    const at = Date.now();
    if (at - leader < LEADER_MS) {
      leader = 0;
      const to = LEADS[event.key];
      if (to) {
        event.preventDefault();
        go(to());
      }
      return;
    }
    /** @type {Record<string, () => void>} */
    const actions = {
      g: () => {
        leader = at;
      },
      "/": () => {
        const filter = Array.from(main.querySelectorAll("[data-filter]")).find(isShown);
        if (filter instanceof HTMLInputElement) {
          filter.focus();
          filter.select();
        } else open("palette");
      },
      "?": () => open("help"),
      t: cycleTheme,
      a: switchAlerts,
      d: store.switchGaps,
      j: () => moveRow(main, 1),
      k: () => moveRow(main, -1),
      o: toggleRow,
      f: followRow,
      c: placeRow,
      "]": () => moveWrong(main, 1),
      "[": () => moveWrong(main, -1),
      n: () => turnPage(main, "next"),
      p: () => turnPage(main, "previous"),
    };
    const action = actions[event.key];
    if (action) {
      event.preventDefault();
      action();
      return;
    }
    // A digit chooses a tab of the page, where its tabs take keys
    if (!event.shiftKey && pressTab(main, event.key)) {
      event.preventDefault();
      return;
    }
    // The arrows move through the rows as j and k do, and scroll a page
    // that has none, as they would without
    const step = ARROWS[event.key];
    if (step !== undefined && !event.shiftKey && moveRow(main, step)) {
      event.preventDefault();
    }
  };
}

function App() {
  const at = route.value;
  const main = useRef(/** @type {HTMLElement | null} */ (null));
  const first = useRef(true);

  useEffect(() => {
    const element = main.current;
    if (!element) return undefined;
    const onKey = keysOf(element);
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  // A new page closes what is over it, and is read from its top, its
  // title focused, but the first, which the browser opened
  useEffect(() => {
    close();
    const element = main.current;
    if (first.current || !element) {
      first.current = false;
      return undefined;
    }
    window.scrollTo({ top: 0 });
    return focusTitle(element);
  }, [at.visit]);

  // Locked out, the page that says how to get in
  const locked = store.connection.value === "locked";
  useEffect(() => {
    if (locked && at.name !== "locked") goLocked();
  }, [locked, at.name]);

  const shown = store.overlay.value;
  return [
    h(
      "a",
      {
        class: "skip-link",
        href: "#main",
        onClick: (/** @type {MouseEvent} */ event) => {
          event.preventDefault();
          main.current?.focus();
        },
      },
      "skip to content",
    ),
    h(Topbar, { name: at.name }),
    h(
      "main",
      { class: "page", id: "main", tabIndex: -1, ref: main },
      h(Boundary, { key: at.visit }, h(View, { at })),
    ),
    h(Statusline, null),
    h(Toasts, null),
    shown === "palette"
      ? h(Palette, {
          commands: [
            ...sectionCommands(main.current),
            ...tabCommands(main.current),
            ...startCommands(),
            ...COMMANDS,
          ],
          onClose: close,
        })
      : null,
    shown === "start" ? h(Palette, { choose: startSession, onClose: close }) : null,
    shown === "help" ? h(Help, null) : null,
  ];
}

function start() {
  const root = document.getElementById("app");
  if (!root) return;
  followHash();
  followPixelRatio(document.documentElement);
  startClock();
  render(h(App, null), root);
  // What the sessions did while the page was out of sight is not in its
  // log: a note says from when to when, as the notes say what else it
  // leaves out
  openWhileShown(
    stream,
    (since) => {
      const now = serverNow();
      const text = `the log has nothing from ${fmt.time(since)} to ${fmt.time(now)}, while this page was out of sight`;
      store.addAbsence({ project: null, text }, now - since);
    },
    document,
    serverNow,
  );
}

start();
