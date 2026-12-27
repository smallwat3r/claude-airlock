// One run of claude-airlock: the session and how its sandbox was started
// side by side, with how it does now while it runs, then its
// conversation as --trace tells of it, last: one that is long would push
// what comes after it out of reach. Its health is a tab of the
// conversation. Until a running session has a conversation to show, the
// log of what it does and its health stand in for it.

import { h } from "preact";
import { useEffect, useId, useState } from "preact/hooks";
import { api, isMissing } from "../api.js";
import * as fmt from "../format.js";
import { useAnswer, useTitle } from "../hooks.js";
import { conversationHref, currentQuery, currentTab, link } from "../router.js";
import * as store from "../store.js";
import { ActivityLog } from "../components/activity.js";
import { HealthBoard } from "../components/health.js";
import { RecordShelves } from "../components/records.js";
import { dataTable } from "../components/table.js";
import {
  Empty,
  Facts,
  Loading,
  Meter,
  PageHeader,
  Panel,
  Status,
  Tag,
  TRACE_ALONE,
  TraceAlone,
} from "../components/ui.js";
import { ConversationPanel } from "./conversation.js";
import { NotFound } from "./locked.js";
import {
  AgentCount,
  Ago,
  ConversationRowDetail,
  conversationName,
  Failed,
  healthMissing,
  latestHealth,
  Length,
  NetworkTag,
  openTags,
  runName,
  samplesSaid,
  useLiveHealth,
} from "./parts.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Run, RunDetail } from "../types" */

// What the log of a running session leaves out as the page opens: the
// samples of its health, drawn under it
const QUIET_HEALTH = "-what:health";

/** @param {{ values: readonly string[] }} props */
function Words({ values }) {
  if (!values.length) return h("span", { class: "text-quiet" }, "none");
  return h(
    "span",
    { class: "tags" },
    values.map((value) => h(Tag, null, value)),
  );
}

/**
 * Words that can be many, said by how many there are, under a button that
 * shows them, or hides them again
 * @param {{ values: readonly string[], label: string }} props
 */
function FoldedWords({ values, label }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return h(
    "div",
    { class: "folded-words" },
    h(
      "span",
      { class: "folded-words__head" },
      fmt.count(values.length),
      h(
        "button",
        {
          type: "button",
          class: "btn btn--sm",
          "aria-expanded": String(open),
          "aria-controls": id,
          "aria-label": `${open ? "hide" : "show"} the ${label}`,
          onClick: () => setOpen(!open),
        },
        open ? "hide" : "show",
      ),
    ),
    h("div", { id, hidden: !open }, open ? h(Words, { values }) : null),
  );
}

/** @param {{ values: readonly string[] }} props */
function Lines({ values }) {
  if (!values.length) return h("span", { class: "text-quiet" }, "none");
  return h(
    "ul",
    { class: "plain" },
    values.map((value) => h("li", null, value)),
  );
}

/** @param {{ run: Run }} props */
function SandboxFacts({ run }) {
  const started = run.started;
  if (!started) {
    return h(Empty, {
      text: "how it was started is not recorded",
      hint: "sessions of an earlier claude-airlock have no record of it",
    });
  }
  return h(Facts, {
    rows: [
      ["runtime", started.runtime || fmt.NONE],
      ["image", started.image || fmt.NONE],
      ["limits", started.limits],
      ["network", h(NetworkTag, { started })],
      ["recorded", h(Words, { values: started.recorded })],
      [
        "opened",
        started.open.length
          ? h("span", { class: "tags" }, openTags(started))
          : h("span", { class: "text-quiet" }, "nothing past the defaults"),
      ],
      started.dirs.length ? ["mounted", h(Lines, { values: started.dirs })] : null,
      started.plugins.length
        ? ["plugins", h(FoldedWords, { values: started.plugins, label: "plugins" })]
        : null,
      started.servers.length
        ? ["servers", h(FoldedWords, { values: started.servers, label: "servers" })]
        : null,
      started.model_hosts.length ? ["model api", h(Lines, { values: started.model_hosts })] : null,
    ],
  });
}

/** @param {{ run: RunDetail }} props */
function SessionFacts({ run }) {
  return h(Facts, {
    rows: [
      [
        "project",
        h("a", { class: "link", href: link.project(run.project.slug) }, run.project.name),
      ],
      ["path", run.project.path],
      ["container", run.container],
      [
        "started",
        h(
          "span",
          null,
          fmt.fullTime(run.start),
          " ",
          h("span", { class: "text-quiet" }, h(Ago, { epoch: run.start })),
        ),
      ],
      run.over ? ["ended", fmt.fullTime(run.over)] : null,
      ["up", h(Length, { run })],
      run.launcher ? ["launcher", `pid ${run.launcher}`] : null,
      ["conversations", fmt.count(run.conversations)],
    ],
  });
}

/**
 * How a running run does now: its latest health against its limits, and
 * what the feed saw of it
 * @param {{ run: Run }} props
 */
function LiveNow({ run }) {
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
          h(Meter, {
            label: "memory",
            used: point.memory,
            limit: point.memory_limit,
            format: fmt.memory,
            wide: true,
          }),
          h("span", { class: "now__label" }, "pids"),
          h(Meter, { label: "processes", used: point.pids, limit: point.pids_limit, wide: true }),
          h("span", { class: "now__label" }, "cpu"),
          h(Meter, {
            label: "CPU",
            used: point.cpu,
            limit: fmt.isNumber(point.cpus) ? point.cpus * 100 : null,
            format: fmt.percent,
            share: false,
            wide: true,
          }),
        )
      : h("p", { class: "text-quiet" }, `health ${healthMissing(run)}`),
    seen
      ? h(
          "p",
          { class: "now__seen" },
          `${fmt.plural(seen.events, "event")} seen since the dashboard followed it`,
          seen.wrong
            ? h("span", { class: "text-critical" }, `, ${fmt.count(seen.wrong)} flagged`)
            : null,
        )
      : null,
  );
}

/** @param {{ run: RunDetail }} props */
function ConversationsTable({ run }) {
  return dataTable({
    caption: "Conversations of this session",
    rows: run.all_conversations,
    rowKey: (one) => one.id,
    sortBy: "last",
    columns: [
      {
        id: "title",
        label: "conversation",
        text: true,
        className: "cell-title",
        sort: (one) => conversationName(one).toLowerCase(),
        cell: (one) =>
          h(
            "span",
            { class: "cell-line" },
            h("span", { class: "cell-name", title: conversationName(one) }, conversationName(one)),
            h(TraceAlone, { conversation: one }),
          ),
      },
      {
        id: "last",
        label: "written",
        sort: (one) => one.last,
        cell: (one) => h(Ago, { epoch: one.last }),
      },
      {
        id: "prompts",
        label: "prompts",
        numeric: true,
        sort: (one) => one.figures?.prompts,
        cell: (one) => fmt.count(one.figures?.prompts),
      },
      {
        id: "calls",
        label: "calls",
        numeric: true,
        sort: (one) => one.figures?.calls,
        cell: (one) => fmt.count(one.figures?.calls),
      },
      {
        id: "agents",
        label: "agents",
        numeric: true,
        sort: (one) => one.figures?.agents,
        cell: (one) => h(AgentCount, { value: one.figures?.agents }),
      },
      {
        id: "cost",
        label: "cost",
        numeric: true,
        sort: (one) => one.figures?.cost,
        cell: (one) => fmt.cost(one.figures?.cost),
      },
      { id: "bytes", label: "size", numeric: true, cell: (one) => fmt.bytes(one.bytes) },
    ],
    rowHref: (one) => conversationHref(run.project.slug, one),
    detail: (one) => h(ConversationRowDetail, { one, slug: run.project.slug }),
    compact: true,
  });
}

/** @param {{ run: RunDetail }} props */
function RunHeader({ run }) {
  const figures = run.figures;
  return h(PageHeader, {
    crumbs: [
      ["airlock", link.overview()],
      [run.project.name, link.project(run.project.slug)],
      [run.container, null],
    ],
    title: runName(run),
    status: h(Status, { name: run.status }),
    actions: run.terminal
      ? h("a", { class: "btn btn--sm", href: link.terminal(run.id) }, "terminal")
      : null,
    meta: h(
      "span",
      { class: "head__items" },
      h("span", null, "up ", h(Length, { run })),
      h("span", null, "started ", h(Ago, { epoch: run.start })),
      figures ? h("span", null, `${fmt.count(figures.prompts)} prompts`) : null,
      figures ? h("span", null, `${fmt.count(figures.calls)} calls`) : null,
      figures?.failed
        ? h(
            "span",
            null,
            h("span", { class: "text-critical" }, fmt.count(figures.failed)),
            " failed",
          )
        : null,
      figures?.agents ? h("span", null, fmt.plural(figures.agents, "agent")) : null,
      figures ? h("span", null, fmt.cost(figures.cost)) : null,
    ),
  });
}

/**
 * The conversation of a run its page shows, its first, none while it has
 * none or of one no page opens
 * @param {Pick<RunDetail, "all_conversations" | "conversation" | "project">} run
 */
function shownConversation(run) {
  const own = run.all_conversations[0] ?? run.conversation;
  return own && conversationHref(run.project.slug, own) ? own : null;
}

/**
 * Whether the page of a run shows the log of what it does: while it runs
 * and shows no conversation, whose events follow it once there is one
 * @param {Pick<RunDetail, "status" | "all_conversations" | "conversation" | "project">} run
 */
export const showsLog = (run) => run.status === "running" && !shownConversation(run);

/**
 * Where what was recorded of a session is kept on the host, folded to its
 * bar, for one whose page shows no conversation: the record tab of its
 * conversation says it where there is one. Read as the page is, a file
 * the session writes meanwhile is its size of then.
 * @param {{ run: RunDetail }} props
 */
function RunRecord({ run }) {
  const { answer, problem, reload } = useAnswer(
    (signal) => api.runRecords(run.id, signal),
    [run.id],
  );
  const shelves = answer?.records ?? [];
  const kept = shelves.reduce((sum, shelf) => sum + shelf.records.length + shelf.more, 0);
  return h(
    Panel,
    { title: "record", count: kept || null, folded: true },
    answer
      ? h(RecordShelves, { shelves })
      : problem
        ? h(Failed, { problem, retry: reload })
        : h(Loading, { label: "reading where it is kept" }),
  );
}

/**
 * The conversation of a run, and every one of them when it has several,
 * or what was recorded of it where it shows none
 * @param {{ run: RunDetail }} props
 */
function RunConversations({ run }) {
  const own = run.all_conversations[0] ?? run.conversation;
  const slug = run.project.slug;
  const shown = shownConversation(run);
  // What stands for a conversation that is not shown here: one no page
  // opens, which the command at the top of the page shows, or none yet
  const [text, hint] = own
    ? ["no page opens this conversation", TRACE_ALONE.why]
    : [
        "no conversation yet",
        run.status === "running"
          ? "its transcript shows here once Claude Code writes it"
          : "this session left no transcript",
      ];
  return [
    shown
      ? h(
          Panel,
          {
            title: "conversation",
            bare: true,
            actions: h("a", { class: "link", href: conversationHref(slug, shown) }, "open alone"),
          },
          // Each conversation its own panel: another one shown is read
          // anew, with the query the reader typed last
          h(ConversationPanel, {
            key: shown.id,
            slug,
            id: shown.id,
            q: currentQuery(),
            tab: currentTab(),
          }),
        )
      : [
          h(Panel, { key: "none", title: "conversation" }, h(Empty, { text, hint })),
          h(RunRecord, { key: "record", run }),
        ],
    run.all_conversations.length > 1
      ? h(
          Panel,
          {
            title: "every conversation of this session",
            count: run.all_conversations.length,
            flush: true,
          },
          h(ConversationsTable, { run }),
        )
      : null,
  ];
}

/**
 * The page of a run, as it was read and as the stream says more of it. A
 * change of status reads it again.
 * @param {{ run: string }} props
 */
export function RunPage({ run: id }) {
  const { answer, problem, reload } = useAnswer((signal) => api.run(id, signal), [id]);
  const found = answer?.run ?? null;
  const fresh = store.runs.value?.runs.find((one) => one.id === id) ?? null;
  const changed = Boolean(found && fresh && fresh.status !== found.status);
  useEffect(() => {
    if (changed) reload();
  }, [changed]);
  // What the stream says over what was read, but while it is read again
  /** @type {RunDetail | null} */
  const run =
    found && fresh && !changed
      ? { ...found, ...fresh, all_conversations: found.all_conversations }
      : found;
  const running = run?.status === "running";
  const points = useLiveHealth(run);
  useTitle(run ? `${run.project.name}: ${runName(run)}` : "session");

  if (isMissing(problem))
    return h(NotFound, { what: "session", hint: "it may be of another state directory" });
  if (!run)
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading the session" });

  // The health of a running session shows in its conversation's tab,
  // the whole of it: here only while it has none to show
  /** @type {ComponentChildren} */
  const health =
    running && !shownConversation(run)
      ? h(
          Panel,
          {
            title: "health",
            count: h("span", null, samplesSaid(points.length)),
          },
          h(HealthBoard, { points, empty: healthMissing(run), runsOn: true }),
        )
      : null;
  // The session, as it runs what it does now and its health, then what
  // it did, at the foot for its events to run as long as they go
  return [
    h(RunHeader, { run }),
    h(
      "div",
      null,
      h(
        "section",
        { class: "about", "aria-label": "About this session" },
        h(Panel, { title: "session" }, h(SessionFacts, { run })),
        h(Panel, { title: "sandbox" }, h(SandboxFacts, { run })),
        h(
          "div",
          { class: "slot" },
          running ? h(Panel, { title: "now" }, h(LiveNow, { run })) : null,
        ),
      ),
    ),
    h(
      "div",
      { class: "slot" },
      showsLog(run)
        ? h(ActivityLog, {
            of: (item) => item.run === id,
            // Its health is drawn below, a sample every few seconds that
            // would bury what it does: left out in the filter, to bring
            // back by clearing it
            q: QUIET_HEALTH,
            named: false,
            kept: false,
            label: "Latest events of this session",
            idle: () =>
              /** @type {const} */ ([
                "waiting for activity",
                "what this session does shows here as it does it, from when the dashboard opened",
              ]),
          })
        : null,
    ),
    h("div", { class: "slot" }, health),
    h("div", null, h(RunConversations, { run })),
  ];
}
