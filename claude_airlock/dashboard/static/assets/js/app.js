// The dashboard's shell: the bar at the top, the status line at the foot
// (the stream, Docker, the egress proxy, what runs), the theme, the keys,
// the palette that searches every session, and the page the hash names.

import { Stream } from "./api.js";
import { h, replace } from "./dom.js";
import * as fmt from "./format.js";
import { Router, link } from "./router.js";
import { Scope } from "./scope.js";
import { store } from "./store.js";
import { openPalette } from "./components/search.js";
import { dialog, keys } from "./components/ui.js";
import { conversation } from "./views/conversation.js";
import { locked, missing } from "./views/locked.js";
import { network, projectNetwork } from "./views/network.js";
import { overview } from "./views/overview.js";
import { project, projects } from "./views/projects.js";
import { run } from "./views/run.js";
import { runs } from "./views/runs.js";

const VIEWS = { overview, runs, run, projects, project, projectNetwork, network, conversation, locked, missing };
const NAV = [
  ["overview", "overview", link.overview()],
  ["runs", "sessions", link.runs()],
  ["projects", "projects", link.projects()],
  ["network", "network", link.network()],
];
// Which item of the navigation each page is under
const SECTION = { overview: "overview", runs: "runs", run: "runs", projects: "projects", project: "projects", projectNetwork: "projects", conversation: "projects", network: "network" };
const THEMES = ["auto", "light", "dark"];
const THEME_KEY = "airlock-theme";
// How long g waits for the letter of a page
const LEADER_MS = 1200;
// How long a new page's title waits to be drawn to take the focus
const TITLE_WATCH_MS = 5000;

const main = document.getElementById("main");
const nav = document.getElementById("nav");
const themeButton = document.getElementById("theme");
const searchButton = document.getElementById("search");
const statusline = document.getElementById("statusline");

let scope = null;
let firstRoute = true;
let palette = null;
let help = null;

function chosenTheme() {
  try {
    const chosen = localStorage.getItem(THEME_KEY);
    return THEMES.includes(chosen) ? chosen : "auto";
  } catch {
    return "auto";
  }
}

function applyTheme(theme) {
  if (theme === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  try {
    if (theme === "auto") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Storage refused: the theme lasts as long as the page
  }
  const next = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
  replace(themeButton, h("span", { class: "text-quiet" }, "theme "), theme);
  themeButton.setAttribute("aria-label", `Theme ${theme}, switch to ${next}`);
  themeButton.title = `switch to ${next} (t)`;
}

function cycleTheme() {
  const shown = document.documentElement.dataset.theme || "auto";
  applyTheme(THEMES[(THEMES.indexOf(shown) + 1) % THEMES.length]);
}

function go(href) {
  location.hash = href.slice(1);
}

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
  { title: "switch the theme", keys: "t", run: () => cycleTheme() },
  { title: "show the keys", keys: "?", run: () => showHelp() },
];

function showPalette() {
  if (palette || help) return;
  palette = openPalette({
    commands: COMMANDS,
    onClose: () => {
      palette = null;
    },
  });
}

const HELP = [
  ["anywhere", [[["ctrl", "k"], "search every project, session and conversation"], [["/"], "filter this page, or search"], [["?"], "these keys"], [["t"], "switch the theme"]]],
  ["go to", [[["g", "o"], "the overview"], [["g", "s"], "the sessions"], [["g", "p"], "the projects"], [["g", "n"], "the network"]]],
  ["in a list", [[["j"], "next row"], [["k"], "previous row"], [["enter"], "open it"], [["esc"], "leave the filter"]]],
  [
    "queries",
    [
      [["status:running"], "a key and its value, a list after a comma: what:bash,read"],
      [["-is:call"], "a minus for the opposite"],
      [['"two words"'], "words kept together, every word must be found"],
    ],
  ],
];

function showHelp() {
  if (help || palette) return;
  help = dialog({
    label: "Keys",
    className: "help",
    onClose: () => {
      help = null;
    },
    content: [
      // A button closes it too, for a reader with a pointer alone
      h("div", { class: "help__top" }, h("h2", { class: "help__title" }, "keys"), h("button", { class: "btn btn--sm", type: "button", on: { click: () => help?.close() } }, "close")),
      HELP.map(([title, rows]) =>
        h("section", { class: "help__group" }, h("h3", { class: "help__head" }, title), h("dl", { class: "help__list" }, rows.map(([pressed, said]) => h("div", { class: "help__row" }, h("dt", null, keys(...pressed)), h("dd", null, said))))),
      ),
      h("p", { class: "help__foot" }, keys("esc"), " closes"),
    ],
  });
}

// The status line, as tmux draws one: a segment each, drawn again only
// where what it says changed
const segments = {};
function segment(name, text, tone, title) {
  let element = segments[name];
  if (!element) {
    element = h("span", { class: "sl__seg" });
    segments[name] = element;
  }
  const className = ["sl__seg", tone && `sl__seg--${tone}`].filter(Boolean).join(" ");
  if (element.className !== className) element.className = className;
  if (element.textContent !== text) element.textContent = text;
  if (title !== undefined && element.title !== title) element.title = title;
  return element;
}

// The keys, a button for a reader with a pointer alone
const keysButton = h("button", { class: "sl__seg sl__seg--quiet sl__button", type: "button", "aria-keyshortcuts": "?", title: "list the keys (?)", on: { click: () => showHelp() } }, "? keys");

const CONNECTION = {
  connecting: ["warning", "◌ connecting", "Trying to reach the dashboard"],
  live: ["good", "● live", "Updates as the sessions run"],
  closed: ["warning", "◌ reconnecting", "The stream dropped, it opens again by itself"],
  locked: ["critical", "× locked", "Open the address claude-airlock --dashboard prints"],
};

function drawStatusline() {
  const [tone, text, title] = CONNECTION[store.status] || CONNECTION.connecting;
  const payload = store.runs;
  const host = payload?.host;
  const left = [segment("brand", "airlock", "brand"), segment("stream", text, tone, title)];
  if (host) {
    left.push(host.docker.answered ? segment("docker", "docker ok", null, "Docker answers") : segment("docker", "docker down", "critical", host.docker.why || "Docker does not answer"));
    const proxy = host.proxies ? host.proxies[host.egress_proxy] : undefined;
    if (host.proxies === null) left.push(segment("proxy", "proxy ?", null, "Not known"));
    else if (proxy?.state === "running") left.push(segment("proxy", "proxy up", null, proxy.status));
    else left.push(segment("proxy", "proxy off", null, proxy ? proxy.status : "Starts with a filtered session"));
    const running = payload.totals.running;
    left.push(segment("running", `${fmt.count(running)} running`, running ? "good" : null));
    if (payload.totals.alerts_live) left.push(segment("alerts", `${fmt.count(payload.totals.alerts_live)} flagged`, "serious"));
  }
  const right = [
    host ? segment("state", host.state_dir, "quiet", "The state directory it reads") : null,
    keysButton,
    host ? segment("version", `v${host.version}`, "quiet", "claude-airlock") : null,
  ].filter(Boolean);
  const leftBox = statusline.firstElementChild || statusline.appendChild(h("div", { class: "sl__side" }));
  const rightBox = leftBox.nextElementSibling || statusline.appendChild(h("div", { class: "sl__side sl__side--end" }));
  const sync = (box, items) => {
    if (box.children.length === items.length && items.every((item, at) => box.children[at] === item)) return;
    box.replaceChildren(...items);
  };
  sync(leftBox, left);
  sync(rightBox, right);
}

function drawNav(route) {
  const section = SECTION[route.name];
  replace(
    nav,
    NAV.map(([id, label, href]) => h("a", { class: "nav__link", href, "aria-current": id === section ? "page" : null }, label)),
  );
}

// The title of a new page takes the focus, as a page load would give it,
// once it is drawn: a page that reads before it draws its title, or draws
// it again as more is read, has it focused then. Not once the reader has
// gone on with a key or a click.
let titleWatch = null;
function focusTitle() {
  if (titleWatch) titleWatch.stop();
  const focused = () => {
    const title = main.querySelector("h1");
    if (!title) return false;
    if (document.activeElement === title) return true;
    const away = document.activeElement && document.activeElement !== document.body && document.activeElement !== main;
    if (away) return true;
    title.setAttribute("tabindex", "-1");
    title.focus({ preventScroll: true });
    return true;
  };
  focused();
  const observer = new MutationObserver(focused);
  observer.observe(main, { childList: true, subtree: true });
  const stop = () => {
    observer.disconnect();
    clearTimeout(timer);
    document.removeEventListener("keydown", stop, true);
    document.removeEventListener("pointerdown", stop, true);
    titleWatch = null;
  };
  const timer = setTimeout(stop, TITLE_WATCH_MS);
  document.addEventListener("keydown", stop, true);
  document.addEventListener("pointerdown", stop, true);
  titleWatch = { stop };
}

function show(route) {
  if (scope) scope.end();
  scope = new Scope();
  if (palette) palette.close();
  if (help) help.close();
  drawNav(route);
  main.setAttribute("aria-busy", "true");
  try {
    VIEWS[route.name](main, route.params, scope);
  } catch (problem) {
    console.error(problem);
    missing(main);
  }
  main.removeAttribute("aria-busy");
  if (!firstRoute) {
    window.scrollTo({ top: 0 });
    focusTitle();
  }
  firstRoute = false;
}

// Lengths and times that run on, written each second where they changed,
// not while the page is hidden
function tick() {
  if (document.hidden) return;
  const now = Date.now() / 1000;
  for (const element of main.querySelectorAll("[data-ago]")) {
    const text = fmt.ago(Number(element.dataset.ago), now);
    if (element.textContent !== text) element.textContent = text;
  }
  for (const element of main.querySelectorAll("[data-since]")) {
    const text = fmt.duration(now - Number(element.dataset.since));
    if (element.textContent !== text) element.textContent = text;
  }
}

// The rows of the page j and k move through: those shown, each the first
// link or button in it focused
function moveRow(step) {
  const rows = Array.from(main.querySelectorAll("[data-row]")).filter((row) => row.offsetParent !== null);
  if (!rows.length) return;
  const at = rows.findIndex((row) => row.contains(document.activeElement));
  const next = at < 0 ? (step > 0 ? 0 : rows.length - 1) : Math.max(0, Math.min(rows.length - 1, at + step));
  const target = rows[next].querySelector("a[href], button");
  if (!target) return;
  target.focus({ preventScroll: true });
  rows[next].scrollIntoView({ block: "nearest" });
}

let leader = 0;
function onKey(event) {
  if (event.defaultPrevented || event.altKey || palette || help) return;
  // Ctrl-K and Cmd-K search from anywhere, a field too
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    showPalette();
    return;
  }
  if (event.ctrlKey || event.metaKey) return;
  const target = event.target;
  if (target.closest("input, textarea, select, [contenteditable]")) {
    if (event.key === "Escape" && target.matches("[data-filter]")) {
      event.preventDefault();
      target.blur();
      // Back to the rows it filters, for j and k
      main.focus({ preventScroll: true });
    }
    return;
  }
  const now = Date.now();
  if (now - leader < LEADER_MS) {
    leader = 0;
    const to = { o: link.overview(), s: link.runs(), p: link.projects(), n: link.network() }[event.key];
    if (to) {
      event.preventDefault();
      go(to);
    }
    return;
  }
  const actions = {
    g: () => {
      leader = now;
    },
    "/": () => {
      const filter = main.querySelector("[data-filter]");
      if (filter && filter.offsetParent !== null) {
        filter.focus();
        filter.select();
      } else showPalette();
    },
    "?": showHelp,
    t: cycleTheme,
    j: () => moveRow(1),
    k: () => moveRow(-1),
  };
  const action = actions[event.key];
  if (!action) return;
  event.preventDefault();
  action();
}

function start() {
  applyTheme(chosenTheme());
  themeButton.addEventListener("click", cycleTheme);
  searchButton.addEventListener("click", showPalette);
  document.getElementById("skip").addEventListener("click", (event) => {
    event.preventDefault();
    main.focus();
  });
  document.addEventListener("keydown", onKey);

  store.on("status", (status) => {
    drawStatusline();
    if (status === "locked" && location.hash !== "#/locked") location.hash = "/locked";
  });
  store.on("runs", drawStatusline);
  drawStatusline();
  const stream = new Stream({
    onMessage: (kind, data) => {
      if (kind === "runs") store.setRuns(data);
      else if (kind === "activity") store.addActivity(data);
      else if (kind === "note") store.addNote(data);
    },
    onStatus: (status) => store.setStatus(status),
  });
  stream.open();
  setInterval(tick, 1000);

  const router = new Router(show);
  router.go();
}

start();
