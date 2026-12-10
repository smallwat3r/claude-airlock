// One run of claude-airlock: the command that reaches it from a terminal,
// the session and how its sandbox was started side by side, with how it
// does now while it runs, then the log of what it does and its health,
// and its conversation as --trace tells of it, last: one that is long
// would push what comes after it out of reach.

import { get } from "../api.js";
import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { currentQuery, link } from "../router.js";
import { Scope } from "../scope.js";
import { store } from "../store.js";
import { activityLog } from "../components/activity.js";
import { healthBoard } from "../components/chart.js";
import { bar, dataTable, empty, facts, loading, pageHeader, panel, status, tag } from "../components/ui.js";
import { conversationPanel } from "./conversation.js";
import { ago, failed, healthMissing, latestHealth, length, networkTag, openTags, runCommand, runName, titled } from "./parts.js";
import { notFound } from "./locked.js";

// How often the charts of a running run are drawn again, at the most
const CHARTS_EVERY = 5000;

function words(values) {
  if (!values?.length) return h("span", { class: "text-quiet" }, "none");
  return h("span", { class: "tags" }, values.map((value) => tag(value)));
}

function lines(values) {
  if (!values?.length) return h("span", { class: "text-quiet" }, "none");
  return h("ul", { class: "plain" }, values.map((value) => h("li", null, value)));
}

function sandboxFacts(run) {
  const started = run.started;
  if (!started) return empty("how it was started is not recorded", "sessions of an earlier claude-airlock have no record of it");
  return facts([
    ["runtime", started.runtime || fmt.NONE],
    ["image", started.image || fmt.NONE],
    ["limits", started.limits],
    ["network", networkTag(started)],
    ["recorded", words(started.recorded)],
    ["opened", started.open?.length ? h("span", { class: "tags" }, openTags(started)) : h("span", { class: "text-quiet" }, "nothing past the defaults")],
    started.dirs?.length ? ["mounted", lines(started.dirs)] : null,
    started.plugins?.length ? ["plugins", words(started.plugins)] : null,
    started.servers?.length ? ["servers", words(started.servers)] : null,
    started.model_hosts?.length ? ["model api", lines(started.model_hosts)] : null,
  ]);
}

function sessionFacts(run) {
  return facts([
    ["project", h("a", { class: "link", href: link.project(run.project.slug) }, run.project.name)],
    ["path", run.project.path],
    ["container", run.container],
    ["started", h("span", null, fmt.fullTime(run.start), " ", h("span", { class: "text-quiet" }, ago(run.start)))],
    run.over ? ["ended", fmt.fullTime(run.over)] : null,
    ["up", length(run)],
    run.launcher ? ["launcher", `pid ${run.launcher}`] : null,
    ["conversations", fmt.count(run.conversations)],
  ]);
}

function liveNow(run) {
  const point = latestHealth(run);
  const seen = run.live;
  return h(
    "div",
    { class: "now" },
    point
      ? h(
          "div",
          { class: "now__bars" },
          h("span", { class: "now__label" }, "mem"),
          bar({ label: "memory", used: point.memory, limit: point.memory_limit, format: fmt.memory, wide: true }),
          h("span", { class: "now__label" }, "pids"),
          bar({ label: "processes", used: point.pids, limit: point.pids_limit, wide: true }),
          h("span", { class: "now__label" }, "cpu"),
          bar({ label: "CPU", used: point.cpu, limit: fmt.isNumber(point.cpus) ? point.cpus * 100 : null, format: (value) => fmt.percent(value), share: false, wide: true }),
        )
      : h("p", { class: "text-quiet" }, `health ${healthMissing(run)}`),
    seen ? h("p", { class: "now__seen" }, `${fmt.plural(seen.events, "event")} seen since this page opened`, seen.wrong ? h("span", { class: "text-critical" }, `, ${fmt.count(seen.wrong)} flagged`) : null) : null,
  );
}

function conversationsTable(run) {
  const name = (one) => one.title || one.latest || fmt.shortId(one.id);
  return dataTable({
    caption: "Conversations of this session",
    rows: run.all_conversations || [],
    sortBy: "last",
    columns: [
      { id: "title", label: "conversation", text: true, className: "cell-title", sort: (one) => name(one).toLowerCase(), cell: (one) => h("span", { class: "cell-name", title: name(one) }, name(one)) },
      { id: "last", label: "written", sort: (one) => one.last, cell: (one) => ago(one.last) },
      { id: "prompts", label: "prompts", numeric: true, sort: (one) => one.figures?.prompts, cell: (one) => fmt.count(one.figures?.prompts) },
      { id: "calls", label: "calls", numeric: true, sort: (one) => one.figures?.calls, cell: (one) => fmt.count(one.figures?.calls) },
      { id: "cost", label: "cost", numeric: true, sort: (one) => one.figures?.cost, cell: (one) => fmt.cost(one.figures?.cost) },
      { id: "bytes", label: "size", numeric: true, cell: (one) => fmt.bytes(one.bytes) },
    ],
    rowHref: (one) => link.conversation(run.project.slug, one.id),
    compact: true,
  });
}

// The page of a run. What the stream says of it changes the parts that
// say something else, each in its place: its header when what it shows
// changed, its health in the charts it has, given new samples. A change of
// status reads the run again, its conversation kept unless it is another,
// with what the reader typed and opened in it.
export function run(main, params, scope) {
  titled("session");
  replace(main, loading("reading the session"));
  const headerSlot = h("div");
  const commandSlot = h("div");
  const factsSlot = h("div");
  const liveSlot = h("div", { class: "slot" });
  const logSlot = h("div", { class: "slot" });
  const chartsSlot = h("div", { class: "slot" });
  const conversationsSlot = h("div");
  let current = null;
  let drawn = false;
  let headerSaid = null;
  // The charts of a running run, made once, given samples every so often
  let health = null;
  let chartsAt = 0;
  // The log of a running run, made once, in a scope that ends as it does
  let log = null;
  // The conversation shown, and the scope it lives in
  let shownConversation = null;

  const drawHeader = (shown) => {
    const figures = shown.figures;
    const said = JSON.stringify([shown.project, shown.container, shown.status, shown.start, shown.over, runName(shown), figures]);
    if (said === headerSaid) return;
    headerSaid = said;
    titled(`${shown.project.name}: ${runName(shown)}`);
    replace(
      headerSlot,
      pageHeader({
        crumbs: [["airlock", link.overview()], [shown.project.name, link.project(shown.project.slug)], [shown.container, null]],
        title: runName(shown),
        status: status(shown.status),
        meta: h(
          "span",
          { class: "head__items" },
          h("span", null, "up ", length(shown)),
          h("span", null, "started ", ago(shown.start)),
          figures ? h("span", null, `${fmt.count(figures.prompts)} prompts`) : null,
          figures ? h("span", null, `${fmt.count(figures.calls)} calls`) : null,
          figures?.failed ? h("span", { class: "text-critical" }, `${fmt.count(figures.failed)} failed`) : null,
          figures ? h("span", null, fmt.cost(figures.cost)) : null,
        ),
      }),
    );
  };

  const drawLog = (shown) => {
    if (log) return;
    log = new Scope();
    const own = log;
    scope.add(() => own.end());
    replace(
      logSlot,
      activityLog({
        scope: own,
        of: (item) => item.run === shown.id,
        named: false,
        kept: false,
        label: "Latest events of this session",
        idle: () => ["waiting for activity", "what this session does shows here as it does it, from when the dashboard opened"],
      }),
    );
  };

  const drawLive = (shown) => {
    if (shown.status !== "running") {
      replace(liveSlot);
      replace(logSlot);
      replace(chartsSlot);
      health = null;
      log?.end();
      log = null;
      return;
    }
    replace(liveSlot, panel({ title: "now" }, liveNow(shown)));
    drawLog(shown);
    const points = shown.live?.health || [];
    const counted = `${fmt.count(points.length)} samples since this page opened`;
    if (!health) {
      const count = h("span", null, counted);
      const board = healthBoard(points, { scope, empty: healthMissing(shown) });
      health = { count, board };
      chartsAt = Date.now();
      replace(chartsSlot, panel({ title: "health", count }, board.element));
      return;
    }
    const now = Date.now();
    if (now - chartsAt < CHARTS_EVERY) return;
    chartsAt = now;
    health.count.textContent = counted;
    health.board.update(points, healthMissing(shown));
  };

  const drawConversations = (shown) => {
    const own = shown.all_conversations?.[0] || shown.conversation;
    const others = (shown.all_conversations || []).length > 1;
    const key = `${own?.id || ""} ${others ? shown.all_conversations.length : 0}`;
    if (shownConversation && shownConversation.key === key) return;
    if (shownConversation) shownConversation.scope.end();
    const ownScope = new Scope();
    scope.add(() => ownScope.end());
    // The conversation kept is of the query the reader typed last
    const q = shownConversation ? currentQuery() : params.q || "";
    shownConversation = { key, scope: ownScope };
    const parts = [];
    if (own) {
      parts.push(
        panel(
          { title: "conversation", actions: h("a", { class: "link", href: link.conversation(shown.project.slug, own.id) }, "open alone") },
          conversationPanel({ slug: shown.project.slug, id: own.id, scope: ownScope, embedded: true, q }),
        ),
      );
    } else {
      parts.push(panel({ title: "conversation" }, empty("no conversation yet", shown.status === "running" ? "its transcript shows here once Claude Code writes it" : "this session left no transcript")));
    }
    if (others) {
      parts.push(panel({ title: "every conversation of this session", count: shown.all_conversations.length, flush: true }, conversationsTable(shown).element));
    }
    replace(conversationsSlot, ...parts);
  };

  const draw = (shown, whole) => {
    current = shown;
    drawHeader(shown);
    drawLive(shown);
    if (!whole) return;
    replace(commandSlot, runCommand(shown));
    // How it does now beside them, its slot kept with what it holds
    replace(factsSlot, h("section", { class: "about", "aria-label": "About this session" }, panel({ title: "session" }, sessionFacts(shown)), panel({ title: "sandbox" }, sandboxFacts(shown)), liveSlot));
    drawConversations(shown);
    if (!drawn) {
      drawn = true;
      replace(main, headerSlot, commandSlot, factsSlot, logSlot, chartsSlot, conversationsSlot);
    }
  };

  const load = () =>
    get(`/runs/${encodeURIComponent(params.run)}`, { signal: scope.signal })
      .then(({ run: found }) => draw(found, true))
      .catch((problem) => {
        if (problem.status === 404) {
          drawn = false;
          notFound(main, { what: "session", hint: "it may be of another state directory" });
          return;
        }
        if (drawn) return;
        failed(main, problem, load);
      });

  let reading = false;
  scope.add(
    store.on("runs", (payload) => {
      if (!current || reading) return;
      const fresh = payload.runs.find((one) => one.id === current.id);
      if (!fresh) return;
      if (fresh.status !== current.status) {
        reading = true;
        load().finally(() => {
          reading = false;
        });
        return;
      }
      draw({ ...current, ...fresh, all_conversations: current.all_conversations }, false);
    }),
  );
  load();
}
