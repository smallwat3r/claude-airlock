// A conversation as --trace tells of it: its figures, what was flagged,
// and its events, with what they come to by subject (the network, the
// tools and programs, the files and pages, the health of the sandbox).
// Shown on its own page and on the page of the run it belongs to.

import { Locked, get } from "../api.js";
import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { link } from "../router.js";
import { healthBoard, healthCharts, rankedBars } from "../components/chart.js";
import { timeline } from "../components/events.js";
import { dataTable, empty, facts, loading, pageHeader, stats, tabs, tag } from "../components/ui.js";
import { failed, healthMissing, projectName, titled } from "./parts.js";
import { notFound } from "./locked.js";
import { store } from "../store.js";
import { Scope } from "../scope.js";

// How often the charts of a running session are drawn again, at the most
const CHARTS_EVERY = 5000;

const base = (slug, id) => `/projects/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(id)}`;

function flaggedBox(flagged) {
  const said = [
    [flagged.injection, "read that looks like planted instructions", "reads that look like planted instructions"],
    [flagged.outside_sandbox, "call acted outside the sandbox, through Anthropic", "calls acted outside the sandbox, through Anthropic"],
    [flagged.secrets, "call of Claude's file tools on a file of secrets", "calls of Claude's file tools on files of secrets"],
  ].filter(([number]) => number > 0);
  if (!said.length) return null;
  return h(
    "div",
    { class: "alert alert--serious", role: "note" },
    h("p", { class: "alert__title" }, h("span", { "aria-hidden": "true" }, "! "), "flagged"),
    h("ul", { class: "alert__list" }, said.map(([number, one, many]) => h("li", null, `${fmt.count(number)} ${number === 1 ? one : many}`))),
  );
}

function figureStats(trace, { embedded = false } = {}) {
  const figures = trace.figures || {};
  const tokens = figures.tokens || {};
  const span = fmt.isNumber(figures.first) && fmt.isNumber(figures.last) ? figures.last - figures.first : null;
  const outside = Object.values(figures.from_outside || {}).reduce((a, b) => a + b, 0);
  return stats(
    [
      { label: "prompts", value: fmt.count(figures.prompts), detail: outside ? `${fmt.count(outside)} from outside` : null },
      { label: "calls", value: fmt.count(figures.calls), detail: figures.failed || figures.refused ? `${fmt.count(figures.failed)} failed, ${fmt.count(figures.refused)} refused` : null, tone: figures.failed ? "warning" : null },
      { label: "tokens", value: fmt.tokens((tokens.out || 0) + (tokens.in || 0)), detail: `${fmt.tokens(tokens.in)} in ${fmt.tokens(tokens.out)} out ${fmt.tokens(tokens.cached)} cached` },
      { label: "cost", value: fmt.cost(figures.cost), detail: fmt.isNumber(tokens.steps) ? fmt.plural(tokens.steps, "step") : null },
      { label: "events", value: fmt.count(trace.events), detail: trace.tally?.wrong ? `${fmt.count(trace.tally.wrong)} wrong` : null, tone: trace.tally?.wrong ? "serious" : null },
      embedded ? null : { label: "span", value: fmt.duration(span), detail: fmt.isNumber(figures.first) ? `from ${fmt.when(figures.first)}` : null },
    ],
    { label: "What the conversation came to" },
  );
}

// What a session's capture and the record of its processes hold shows
// once it is over, as its launcher copies them out of its sidecars and
// notes them: none of it while it runs, but for what a filtered session
// asks the egress proxy, see filteredRun
const ONCE_OVER = "once the session is over";
const IN_SIDECARS = "its launcher copies it out of the session's sidecars as it ends, claude-airlock --trace --follow shows it as it happens";
// How often a live conversation is read again, when asked to
const REFRESH_EVERY = 15000;
// The most of each list the files tab shows, wide enough for whole paths
const MOST_FILES = 40;

// The running session of a conversation whose network is filtered: the
// dashboard reads the egress proxy's log, so what the session asks the
// proxy is in its trace as it runs, its capture only once it is over
function filteredRun(trace, live) {
  const run = live ? runningOf(trace.id) : null;
  return run?.started?.net_filter ? run : null;
}

// What is said of the capture of a filtered session that runs, after
// what its trace has so far: nothing for one not captured
function captureLater(run) {
  return (run.started?.recorded || []).includes("connections") ? `, what its capture holds shows ${ONCE_OVER}` : "";
}

function networkTab(panel, trace, live) {
  const network = trace.tally?.network || {};
  const dns = trace.tally?.dns || {};
  const filtered = filteredRun(trace, live);
  if (!network.connections && !dns.lookups) {
    replace(
      panel,
      filtered
        ? empty("no request through the egress proxy yet", `they show as its trace is read again${captureLater(filtered)}`)
        : live
          ? empty(`the connections show ${ONCE_OVER}`, IN_SIDECARS)
          : empty("no connection recorded", "connections are recorded with CLAUDE_AIRLOCK_NET_LOG=1"),
    );
    return;
  }
  // Of what it opened, those not made: refused, or never answered
  const failedCount = (network.refused || 0) + (network.unanswered || 0);
  const failedSaid =
    [network.refused ? `${fmt.count(network.refused)} refused` : null, network.unanswered ? `${fmt.count(network.unanswered)} no answer` : null].filter(Boolean).join(", ") || "refused or no answer";
  const table = dataTable({
    caption: "Where the session connected",
    rows: network.listed || [],
    sortBy: "traffic",
    rowKey: (one) => `${one.protocol} ${one.name || ""} ${one.address || ""} ${one.port}`,
    columns: [
      { id: "name", label: "destination", text: true, className: "cell-title", sort: (one) => (one.name || one.address || "").toLowerCase(), cell: (one) => h("span", { class: "cell-name", title: [one.name, one.address].filter(Boolean).join(" ") }, one.name || one.address || "?", one.name && one.address ? h("span", { class: "text-quiet" }, ` ${one.address}`) : null) },
      { id: "port", label: "port", numeric: true, cell: (one) => one.port ?? fmt.NONE },
      { id: "protocol", label: "proto", text: true, cell: (one) => one.protocol },
      { id: "count", label: "conns", numeric: true, cell: (one) => fmt.count(one.count) },
      { id: "traffic", label: "sent", numeric: true, sort: (one) => one.bytes_out, cell: (one) => fmt.bytes(one.bytes_out) },
      { id: "in", label: "recv", numeric: true, sort: (one) => one.bytes_in, cell: (one) => fmt.bytes(one.bytes_in) },
      {
        id: "state",
        label: "notes",
        sortable: false,
        cell: (one) =>
          h(
            "span",
            { class: "tags" },
            one.denied ? tag(`${fmt.count(one.denied)} denied`, { tone: "critical" }) : null,
            one.refused ? tag(`${fmt.count(one.refused)} refused`, { tone: "critical" }) : null,
            one.unanswered ? tag(`${fmt.count(one.unanswered)} no answer`, { tone: "critical" }) : null,
            one.flagged ? tag("flagged", { tone: "serious" }) : null,
            one.new ? tag("new", { tone: "warning" }) : null,
            one.inbound ? tag("inbound") : null,
          ),
      },
      { id: "last", label: "last", sort: (one) => one.last, cell: (one) => fmt.time(one.last) },
    ],
    rowClass: (one) => (one.denied || one.refused || one.unanswered) && "row--critical",
    empty: "no connection",
    compact: true,
  });
  replace(
    panel,
    filtered ? h("p", { class: "text-quiet" }, `its requests through the egress proxy so far${captureLater(filtered)}`) : null,
    stats([
      { label: "connections", value: fmt.count(network.connections), detail: `to ${fmt.count(network.destinations)}` },
      { label: "denied", value: fmt.count(network.denied), tone: network.denied ? "critical" : null },
      { label: "failed", value: fmt.count(failedCount), detail: failedSaid, tone: failedCount ? "critical" : null },
      { label: "new hosts", value: fmt.count(network.new), detail: "not seen before", tone: network.new ? "warning" : null },
      { label: "sent", value: fmt.bytes(network.bytes_out), detail: `${fmt.bytes(network.bytes_in)} recv` },
      { label: "dns", value: fmt.count(dns.lookups), detail: dns.failed ? `${fmt.count(dns.failed)} failed of ${fmt.count(dns.names)} names` : `${fmt.count(dns.names)} names`, tone: dns.failed ? "warning" : null },
    ]),
    table.element,
    unlistedNote(network.destinations, network.listed, "destination"),
  );
}

// How many a box lists, and of a list given cut, how many there are
function listedCount(listed, all) {
  return all > listed ? `${fmt.count(listed)} of ${fmt.count(all)}` : fmt.count(listed);
}

// What a list given cut leaves out, said under it, none of one given whole
function unlistedNote(all, listed = [], one = null) {
  const left = (all || 0) - listed.length;
  if (left <= 0) return null;
  return h("p", { class: "unlisted" }, one ? `${fmt.plural(left, one)} not listed` : `${fmt.count(left)} not listed`);
}

// A box of a list, the largest first. opened: the titles of the boxes
// whose whole list is shown, kept as the tab is drawn again. all: how
// many there are, of a list the API gives cut.
function listBox(title, items, { opened, all, tone, empty: none, format, most = 12 }) {
  const asBar = (item) => ({ name: item.name, value: item.count });
  const onOpen = (on) => (on ? opened.add(title) : opened.delete(title));
  return h(
    "section",
    { class: "box" },
    h("h3", { class: "box__title" }, title, items.length ? h("span", { class: "box__count" }, listedCount(items.length, all)) : null),
    items.length ? rankedBars(items.map(asBar), { label: title, tone, format, most, all, open: opened.has(title), onOpen }) : h("p", { class: "text-quiet" }, none),
  );
}

function toolsTab(panel, trace, live, opened) {
  const figures = trace.figures || {};
  const tally = trace.tally || {};
  const counted = tally.counted || {};
  const tools = Object.entries(figures.by_tool || {}).map(([name, count]) => ({ name, count })).sort((a, b) => b.count - a.count);
  const doors = Object.entries(tally.doors?.uses || {}).map(([name, count]) => ({ name, count }));
  replace(
    panel,
    h(
      "div",
      { class: "boxes" },
      listBox("tool calls", tools, { opened, empty: "no tool was called" }),
      listBox("programs run", tally.programs || [], { opened, all: counted.programs?.all, empty: live ? `listed ${ONCE_OVER}` : "none recorded (CLAUDE_AIRLOCK_PROC_LOG)" }),
      listBox("files of secrets opened", tally.secrets || [], { opened, all: counted.secrets?.all, tone: "critical", empty: live ? `listed ${ONCE_OVER}` : "none" }),
      listBox("listening", tally.listening || [], { opened, all: counted.listening?.all, empty: live ? `listed ${ONCE_OVER}` : "nothing listened" }),
      listBox("doors out of the sandbox", doors, { opened, tone: "warning", empty: tally.doors?.denied ? `${fmt.count(tally.doors.denied)} denied` : "no use of the SSH agent or the Docker socket" }),
    ),
  );
}

function filesTab(panel, trace, opened) {
  const figures = trace.figures || {};
  const counted = figures.counted || {};
  const outside = figures.written_outside || [];
  replace(
    panel,
    h(
      "div",
      { class: "boxes boxes--wide" },
      listBox("files written", figures.written || [], { opened, all: counted.written?.all, empty: "no file was written", most: MOST_FILES }),
      h(
        "section",
        { class: "box" },
        h("h3", { class: "box__title" }, "written outside the project", outside.length ? h("span", { class: "box__count" }, listedCount(outside.length, counted.written_outside?.all)) : null),
        outside.length ? h("ul", { class: "plain" }, outside.map((name) => h("li", null, name))) : h("p", { class: "text-quiet" }, "nothing"),
        unlistedNote(counted.written_outside?.all, outside),
      ),
      listBox("pages fetched, by host", figures.pages || [], { opened, all: counted.pages?.all, empty: "no page was fetched", most: MOST_FILES }),
    ),
  );
}

// The running session a conversation is the own conversation of, as the
// stream last said it
function runningOf(id) {
  return (store.runs?.runs || []).find((run) => run.status === "running" && run.conversation?.id === id) || null;
}

// The health of a running session, as the stream says it: the charts are
// made once and given the samples as they come, no more often than the
// page of the session gives them
function liveHealth(panel, run, scope) {
  let at = Date.now();
  const said = (points) => `${fmt.plural(points.length, "sample")} since the dashboard followed it, the whole of its health shows ${ONCE_OVER}`;
  const first = run.live?.health || [];
  const count = h("p", { class: "text-quiet" }, said(first));
  const board = healthBoard(first, { scope, empty: healthMissing(run) });
  replace(panel, count, board.element);
  scope.add(
    store.on("runs", (payload) => {
      const fresh = payload.runs.find((one) => one.id === run.id && one.status === "running");
      const now = Date.now();
      if (!fresh || now - at < CHARTS_EVERY) return;
      at = now;
      const points = fresh.live?.health || [];
      count.textContent = said(points);
      board.update(points, healthMissing(fresh));
    }),
  );
}

function healthTab(panel, trace, scope, live) {
  const health = trace.tally?.health || {};
  if (!health.samples) {
    const running = live ? runningOf(trace.id) : null;
    if (running) {
      liveHealth(panel, running, scope);
      return;
    }
    replace(
      panel,
      live
        ? empty(`the health shows ${ONCE_OVER}`, "the page of its session draws it as it runs")
        : empty("no health recorded", "memory, CPU and processes are recorded with CLAUDE_AIRLOCK_PROC_LOG=1"),
    );
    return;
  }
  replace(
    panel,
    health.out_of_memory ? h("div", { class: "alert alert--critical", role: "note" }, h("p", { class: "alert__title" }, h("span", { "aria-hidden": "true" }, "! "), `${fmt.plural(health.out_of_memory, "process", "processes")} ended for want of memory`)) : null,
    h("p", { class: "text-quiet" }, `${fmt.plural(health.samples, "sample")}${health.points.length < health.samples ? `, ${fmt.count(health.points.length)} drawn` : ""}`),
    healthCharts(health.points, { scope }),
  );
}

function recordTab(panel, trace) {
  replace(
    panel,
    facts([
      ["conversation", trace.id],
      ["trace read", fmt.fullTime(trace.made)],
      trace.tally?.first ? ["events", `${fmt.fullTime(trace.tally.first)} to ${fmt.fullTime(trace.tally.last)}`] : null,
      ["by whom", Object.entries(trace.tally?.who || {}).map(([who, number]) => `${who} ${fmt.count(number)}`).join("  ") || fmt.NONE],
    ]),
    h("p", { class: "ev__label" }, "header, as --trace writes it"),
    h("pre", { class: "code-block", tabindex: "0", role: "region", "aria-label": "The header of the trace" }, trace.header.join("\n")),
  );
}

// What the card of each tab says of its panel, and in what tone
function tabCards(trace, live) {
  const tally = trace.tally || {};
  const network = tally.network || {};
  const figures = trace.figures || {};
  const health = tally.health || {};
  const failedNet = (network.refused || 0) + (network.unanswered || 0);
  const secrets = tally.counted?.secrets?.count || 0;
  const topTools = Object.entries(figures.by_tool || {})
    .sort((a, b) => b[1] - a[1])
    .slice(0, 2)
    .map(([name, count]) => `${name} ${fmt.count(count)}`)
    .join(", ");
  const written = figures.counted?.written?.all || 0;
  const outside = figures.counted?.written_outside?.all || 0;
  const pages = figures.counted?.pages?.count || 0;
  const peak = Math.max(0, ...(health.points || []).map((point) => point.memory).filter(fmt.isNumber));
  const once = live ? "once over" : "none recorded";
  // Of a live session, no count until it is over: not one of nothing
  const unknown = live ? { count: null } : {};
  return {
    events: tally.wrong ? { detail: `${fmt.count(tally.wrong)} wrong`, tone: "serious" } : { detail: fmt.plural(figures.prompts || 0, "prompt") },
    network: network.connections
      ? {
          detail: [`${fmt.plural(network.destinations, "destination")}`, failedNet ? `${fmt.count(failedNet)} failed` : null, network.denied ? `${fmt.count(network.denied)} denied` : null].filter(Boolean).join(", "),
          tone: failedNet || network.denied ? "critical" : null,
        }
      : { ...unknown, detail: filteredRun(trace, live) ? "live" : once },
    tools: secrets ? { detail: `${fmt.plural(secrets, "secret")} opened`, tone: "critical" } : { detail: topTools || "no call" },
    files: outside
      ? { count: written, detail: `${fmt.count(outside)} outside the project`, tone: "warning" }
      : { count: written, detail: written ? (pages ? `${fmt.plural(pages, "page")} fetched` : "in the project") : pages ? `${fmt.plural(pages, "page")} fetched` : "none written" },
    health: health.samples
      ? health.out_of_memory
        ? { detail: "out of memory", tone: "critical" }
        : { detail: `peak ${fmt.memory(peak)}` }
      : { ...unknown, detail: live && runningOf(trace.id) ? "live" : once },
    record: { detail: "the trace's header" },
  };
}

// What a live conversation says over its tabs: when its trace was read,
// a button that reads it again, and a box that does every so often. Made
// once: said(trace) and problem(error) change what it says in place.
// tagged: whether it says live, where the head of the page does not.
function liveBar({ onRefresh, onAuto, tagged }) {
  const box = h("input", { type: "checkbox", class: "check__box" });
  box.addEventListener("change", () => onAuto(box.checked));
  const text = h("span", { class: "live-bar__said" });
  const element = h(
    "div",
    { class: "live-bar", role: "group", "aria-label": "Reading the trace again" },
    tagged ? tag("live", { tone: "good" }) : null,
    text,
    h("span", { class: "live-bar__end" }, h("button", { class: "btn btn--sm", type: "button", on: { click: onRefresh } }, "refresh"), h("label", { class: "check" }, box, `every ${REFRESH_EVERY / 1000} s`)),
  );
  return {
    element,
    said(trace) {
      const run = runningOf(trace.id);
      const shown = !run
        ? `the sandbox's connections, programs and health show ${ONCE_OVER}`
        : run.started?.net_filter
          ? `the sandbox's requests through the egress proxy and its health show as it runs, the rest ${ONCE_OVER}`
          : `the sandbox's connections and programs show ${ONCE_OVER}, its health as it runs`;
      replace(text, `read ${fmt.time(trace.made)}, ${shown}`);
    },
    problem(error) {
      replace(text, h("span", { class: "text-critical" }, `could not read it again: ${error.message || error}`));
    },
    stop() {
      box.checked = false;
    },
  };
}

// The panel of a conversation: its figures, then its tabs, each a card
// that says what it holds. Embedded in the page of its run, which says how
// long it ran. q: the query of its events, from the page's link. A live
// one is read again on a click, or every REFRESH_EVERY when asked: what
// it shows is changed in place, the tab open drawn again but the events,
// which keep where the reader is in them, and the focus where it was.
// onMissing: what is drawn instead of a conversation there is not.
export function conversationPanel({ slug, id, scope, onTrace, onMissing, embedded = false, q = "" }) {
  const root = h("div", { class: "conversation" }, loading("reading the trace, a long conversation takes a few seconds"));
  const path = base(slug, id);
  let selected = "events";
  let timer = 0;
  let events = null;
  let tabScope = new Scope();
  // What is shown, made with the first trace that could be read
  let shown = null;
  // The lists of the tabs shown whole, as the reader left them
  const opened = new Set();
  scope.add(() => {
    tabScope.end();
    clearInterval(timer);
  });
  const inTab = (render) => (panel) => {
    tabScope.end();
    tabScope = new Scope();
    render(panel, tabScope);
  };
  // The log of the events, made once and kept as the tabs change and the
  // trace is read again
  const eventsTab = (trace, live) => (panel) => {
    tabScope.end();
    if (!events) {
      const own = new Scope();
      scope.add(() => own.end());
      events = timeline({ base: path, trace, live, scope: own, q });
    } else events.update(trace, live);
    panel.appendChild(events.element);
  };
  const itemsOf = (trace, live) => {
    const cards = tabCards(trace, live);
    return [
      { id: "events", label: "events", count: trace.events, keep: true, render: eventsTab(trace, live) },
      { id: "network", label: "net", count: trace.tally?.network?.connections, render: inTab((panel) => networkTab(panel, trace, live)) },
      { id: "tools", label: "tools", count: trace.figures?.calls, render: inTab((panel) => toolsTab(panel, trace, live, opened)) },
      { id: "files", label: "files", render: inTab((panel) => filesTab(panel, trace, opened)) },
      { id: "health", label: "health", count: trace.tally?.health?.samples, render: inTab((panel, inner) => healthTab(panel, trace, inner, live)) },
      { id: "record", label: "record", render: inTab((panel) => recordTab(panel, trace)) },
    ].map((item) => ({ ...item, ...cards[item.id] }));
  };
  const setAuto = (on) => {
    clearInterval(timer);
    if (on) timer = setInterval(() => !document.hidden && load(), REFRESH_EVERY);
  };

  const draw = ({ trace, live }) => {
    if (onTrace) onTrace(trace, live);
    if (trace.why) {
      shown = null;
      replace(root, empty("the trace could not be read", trace.why));
      return;
    }
    const items = itemsOf(trace, live);
    if (!shown) {
      shown = {
        flagged: h("div"),
        figures: h("div"),
        bar: liveBar({ onRefresh: () => load(), onAuto: setAuto, tagged: embedded }),
        tabs: tabs(items, { label: "What the conversation did", cards: true, selected, onSelect: (chosen) => (selected = chosen) }),
      };
      // Alone on its page, the tabs' boxes come under a heading of their
      // own, as they do under the panel of the session's page
      const heading = embedded ? null : h("h2", { class: "visually-hidden" }, "what it did");
      replace(root, heading, shown.flagged, shown.figures, shown.bar.element, shown.tabs.element);
    } else {
      if (events) events.update(trace, live);
      shown.tabs.update(items);
    }
    replace(shown.flagged, flaggedBox(trace.flagged || {}));
    replace(shown.figures, figureStats(trace, { embedded }));
    shown.bar.element.hidden = !live;
    if (live) shown.bar.said(trace);
    else {
      clearInterval(timer);
      shown.bar.stop();
    }
  };
  const load = () =>
    get(path, { signal: scope.signal })
      .then(draw)
      .catch((problem) => {
        if (problem?.name === "AbortError") return;
        if (problem?.status === 404 && !shown) {
          if (onMissing) onMissing();
          else replace(root, empty("no such conversation", "its transcript may have been removed"));
          return;
        }
        // Read again and failed: said where it was asked, what is shown kept
        if (shown && !(problem instanceof Locked)) shown.bar.problem(problem);
        else failed(root, problem, load);
      });
  load();
  return root;
}

export function conversation(main, params, scope) {
  const { project, conversation: id } = params;
  let name = store.names.get(project) || project;
  let said = { title: `conversation ${fmt.shortId(id)}`, status: null, meta: h("span", { class: "head__path" }, id) };
  const headerSlot = h("div");
  const drawHeader = () => {
    titled(said.title);
    replace(
      headerSlot,
      pageHeader({
        crumbs: [["airlock", link.overview()], ["projects", link.projects()], [name, link.project(project)], [fmt.shortId(id), null]],
        ...said,
      }),
    );
  };
  drawHeader();
  projectName(project, scope.signal).then((found) => {
    name = found;
    drawHeader();
  });
  const panel = conversationPanel({
    slug: project,
    id,
    scope,
    q: params.q || "",
    onMissing: () => notFound(main, { what: "conversation", hint: "its transcript may have been removed, or be of another state directory", back: [name, link.project(project)] }),
    onTrace: (trace, live) => {
      said = {
        title: trace.title || said.title,
        status: live ? tag("live", { tone: "good" }) : null,
        meta: h("span", { class: "head__items" }, h("span", { class: "head__path" }, id), trace.figures?.last ? h("span", null, "written ", fmt.when(trace.figures.last)) : null),
      };
      drawHeader();
    },
  });
  replace(main, headerSlot, panel);
}
