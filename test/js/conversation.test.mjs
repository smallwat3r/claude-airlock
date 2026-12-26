// A conversation's page: what its tabs say while its trace is read
// (briefCards of views/conversation/sections.js), what the figures the dashboard
// already made say, that each of the others is being read; what the card
// of its timeline says; how its tokens are said (views/conversation.js);
// the sections of its overview it has and the tab a link opens it on
// (views/conversation/outline.js); the health of a session that runs, as
// its trace and the stream have it (views/conversation/live.js), counted
// and its peak said with what the stream said; and what it says of the
// other sessions of its project that ran in its time, whose record its
// tabs leave out, drawn in node's stand-in for a page (drawing.mjs).

import assert from "node:assert/strict";
import { test } from "node:test";
import { h, render } from "preact";
import { when } from "/assets/js/format.js";
import * as store from "/assets/js/store.js";
import { HealthTab, OthersSaid, tokensDetail } from "/assets/js/views/conversation.js";
import { healthOn, samplesOf } from "/assets/js/views/conversation/live.js";
import { sectionsOf, tabOpened } from "/assets/js/views/conversation/outline.js";
import { briefCards, tabCards, timelineCard } from "/assets/js/views/conversation/sections.js";
import { drawing } from "./drawing.mjs";

const FIGURES = {
  prompts: 3,
  calls: 21,
  failed: 1,
  refused: 0,
  tokens: { out: 1, in: 2, cached: 1, steps: 4 },
  cost: 0.5,
  agents: 2,
  last: 1,
  cut: false,
};
const COUNTED = {
  by_tool: { all: 3, count: 21 },
  written: { all: 4, count: 9 },
  written_outside: { all: 0, count: 0 },
  read: { all: 7, count: 12 },
  read_outside: { all: 1, count: 1 },
  pages: { all: 1, count: 2 },
};

/**
 * What is known of a conversation of these figures and counts
 * @param {object} [figures]
 * @param {object} [counted]
 */
const brief = (figures = FIGURES, counted = COUNTED) => ({
  schema: 1,
  project: { slug: "s", name: "api", path: "/w/api" },
  conversation: { id: "c", title: "t" },
  figures,
  mix: counted && {
    by_tool: [
      { name: "Read", count: 12 },
      { name: "Bash", count: 6 },
      { name: "Edit", count: 3 },
    ],
    counted,
  },
  live: false,
});

test("the tools, files, turns and subagents say what the figures made already do", () => {
  const cards = briefCards(brief());
  assert.deepEqual(cards.tools, { count: 21, detail: "Read 12, Bash 6" });
  assert.deepEqual(cards.files, { count: 4, detail: "7 files read" });
  assert.deepEqual(cards.turns, { detail: "3 prompts" });
  assert.deepEqual(cards.agents, { count: 2, detail: "reading" });
  assert.deepEqual(cards.wrong, { detail: "1 call failed", tone: "critical" });
  const none = briefCards(brief({ ...FIGURES, failed: 0 }));
  assert.deepEqual(none.wrong, { detail: "reading" });
});

test("the files written outside the project come first, in a warning", () => {
  const cards = briefCards(brief(FIGURES, { ...COUNTED, written_outside: { all: 1, count: 2 } }));
  assert.deepEqual(cards.files, {
    count: 4,
    detail: "1 outside the project",
    tone: "warning",
  });
});

test("the others, and all of them before the figures are made, are being read", () => {
  const cards = briefCards(brief());
  for (const id of ["events", "context", "commands", "network", "access", "health", "record"]) {
    assert.deepEqual(cards[id], { detail: "reading" }, id);
  }
  const none = briefCards({ ...brief(), figures: null, mix: null });
  for (const card of Object.values(none)) assert.deepEqual(card, { detail: "reading" });
});

test("the card of the timeline says its slowest call, in a tone where it failed", () => {
  /** @param {object[]} slowest @param {number} [calls] */
  const trace = (slowest, calls = 3) =>
    /** @type {never} */ ({ timed: { slowest }, figures: { calls } });
  const slow = { seconds: 13.4, tool: "Bash", failed: false };
  assert.deepEqual(timelineCard(trace([slow])), { detail: "slowest Bash 13.4s", tone: null });
  assert.equal(timelineCard(trace([{ ...slow, failed: true }])).tone, "serious");
  assert.deepEqual(timelineCard(trace([])), { detail: "no call timed" });
  assert.deepEqual(timelineCard(trace([], 0)), { detail: "no call" });
});

/**
 * A trace of a conversation over, of nothing but these subagents, for
 * what the cards of its tabs say
 * @param {object[]} agents
 */
const traceOfAgents = (agents) =>
  /** @type {never} */ ({
    id: "c",
    tally: {
      wrong: 0,
      network: { connections: 0, refused: 0, unanswered: 0, destinations: 0, denied: 0 },
      health: { points: [], samples: 0, out_of_memory: false },
      counted: { secrets: { all: 0 }, listening: { all: 0 } },
      doors: { uses: {}, denied: 0 },
    },
    figures: {
      prompts: 1,
      calls: 0,
      by_tool: {},
      counted: {
        written: { all: 0 },
        written_outside: { all: 0 },
        pages: { count: 0 },
        read: { all: 0 },
      },
    },
    flagged: { secrets: 0, outside_sandbox: 0 },
    commands: { all: 0, flagged: 0, git: 0 },
    changes: { changes: 0 },
    troubles: { events: 0 },
    turns: { all: 1, interrupted: 0, longest: 1 },
    told: { planted: [], hooks: [], counted: {} },
    timed: { slowest: [] },
    agents,
  });

test("the subagents' kinds are counted whatever the session names them", () => {
  const agents = (kinds) => kinds.map((kind) => ({ kind, failed: 0 }));
  const cards = tabCards(
    traceOfAgents(agents(["constructor", "__proto__", "toString", "__proto__", "Explore", ""])),
    false,
  );
  assert.deepEqual(cards.agents, { detail: "__proto__ 2, constructor 1" });
  assert.deepEqual(tabCards(traceOfAgents(agents(["toString", "", ""])), false).agents, {
    detail: "agent 2, toString 1",
  });
  assert.deepEqual(tabCards(traceOfAgents([]), false).agents, { detail: "none" });
});

test("the tokens are said by those written and the share read from the cache", () => {
  assert.equal(
    tokensDetail({ out: 27500, in: 1200000, cached: 1150000, steps: 3 }),
    "27.5K out, 96% cached",
  );
  assert.equal(tokensDetail({ out: 12, in: 0, cached: 0, steps: 1 }), "12 out");
});

test("a page opens on the tab its link names, the overview for a box of it, the events for a query", () => {
  assert.equal(tabOpened("", ""), "");
  assert.equal(tabOpened("network", ""), "network");
  assert.equal(tabOpened("turns", ""), "overview");
  assert.equal(tabOpened("wrong", ""), "overview");
  assert.equal(tabOpened("timeline", "link:7"), "overview");
  assert.equal(tabOpened("", "is:wrong"), "events");
  assert.equal(tabOpened("context", "is:wrong"), "context");
});

test("the overview has what went wrong, the turns and the subagents only where there are any", () => {
  const ids = (has) => sectionsOf(has).map((one) => one.id);
  assert.deepEqual(ids({ wrong: true, turns: true, agents: true }), [
    "wrong",
    "timeline",
    "turns",
    "agents",
    "tools",
  ]);
  assert.deepEqual(ids({ wrong: false, turns: false, agents: false }), ["timeline", "tools"]);
});

/**
 * A sample of a session's health
 * @param {number} t
 * @param {number} [memory]
 */
const point = (t, memory = 1) => ({
  t,
  memory,
  memory_limit: null,
  pids: null,
  pids_limit: null,
  cpu: 1,
  cpus: null,
  stalled: null,
  flagged: "",
});

test("the health of a session that runs is its trace's, then what the stream said since", () => {
  const traced = [point(10), point(20)];
  assert.deepEqual(
    healthOn(traced, [point(15), point(20), point(30)]).map((one) => one.t),
    [10, 20, 30],
  );
  assert.equal(healthOn(traced, [point(5)]), traced);
  assert.deepEqual(
    healthOn([], [point(5), point(6)]).map((one) => one.t),
    [5, 6],
  );
});

test("the samples of a session that runs are those its trace counts, then those the stream said", () => {
  // A trace of 1000 samples draws 720 of them
  const traced = Array.from({ length: 720 }, (_, at) => point(at));
  const health = { points: traced, samples: 1000, out_of_memory: 0 };
  assert.equal(samplesOf(health, healthOn(traced, [point(719), point(800), point(801)])), 1002);
  assert.equal(samplesOf(health, traced), 1000);
});

test("the card of the health says its peak with what the stream said since", () => {
  const trace = traceOfAgents([]);
  trace.tally.health = { points: [point(10, 2 ** 30)], samples: 1, out_of_memory: 0 };
  assert.deepEqual(tabCards(trace, true).health, { detail: "peak 1.0G" });
  const shown = healthOn(trace.tally.health.points, [point(20, 3 * 2 ** 30)]);
  assert.deepEqual(tabCards(trace, true, shown).health, { detail: "peak 3.0G" });
});

test("the card of what went wrong counts the conversation's own, not all its events list", () => {
  const trace = traceOfAgents([]);
  // Three of another session's among its events, tagged there
  trace.tally.wrong = 5;
  trace.troubles = { events: 2 };
  assert.deepEqual(tabCards(trace, false).wrong, { detail: "2 events", tone: "critical" });
});

/**
 * What a component says, drawn alone on a page
 * @param {import("preact").ComponentChild} component
 */
function drawnText(component) {
  const page = drawing();
  render(component, page.root);
  const text = page.root.textContent;
  render(null, page.root);
  page.end();
  return text;
}

test("the other sessions of its time are named once, with what of them the tabs leave out", () => {
  const LEFT_OUT =
    "is in the events and the commands, each starting with its container, and in no other tab.";
  /** @param {string[]} sessions @param {number} all @param {number} count @param {object[]} [alike] */
  const said = (sessions, all, count, alike = []) =>
    drawnText(
      h(OthersSaid, {
        others: /** @type {never} */ ({
          own_known: true,
          sessions,
          alike,
          counted: { all, count },
        }),
      }),
    );
  assert.equal(
    said(["claude-api-2"], 1, 14),
    `claude-api-2, another session of the project, ran in this conversation's time. What it did, 14 events, ${LEFT_OUT}`,
  );
  assert.equal(
    said(["claude-api-2", "claude-api-3"], 2, 1),
    `claude-api-2 and claude-api-3, other sessions of the project, ran in this conversation's time. What they did, 1 event, ${LEFT_OUT}`,
  );
  // More of them than the trace names
  assert.ok(said(["a", "b"], 9, 40).startsWith("a, b and 7 more, other sessions of the project,"));
  // A name is the launcher's, and drawn as text all the same
  assert.ok(said(["<b>x</b>"], 1, 1).startsWith("<b>x</b>, another session"));
  // One that ran in a container of its own, between two of them: the
  // events name no container where the trace has one, its time tells
  const between = said(["claude-api"], 1, 2, [{ name: "claude-api", from: 3600, to: 7200 }]);
  assert.ok(between.startsWith("claude-api, another session of the project, ran in"));
  assert.ok(
    between.endsWith(
      ` In the events, nothing but its time tells what one did in a container of this conversation's own: claude-api from ${when(3600)} to ${when(7200)}.`,
    ),
  );
  // Nothing of a conversation alone in its time
  assert.equal(said([], 0, 0), "");
});

test("where which session is its own is not known, the line says the tabs count each", () => {
  /** @param {string[]} sessions @param {number} all */
  const said = (sessions, all) =>
    drawnText(
      h(OthersSaid, {
        others: { own_known: false, sessions, alike: [], counted: { all, count: 40 } },
      }),
    );
  assert.equal(
    said(["claude-api", "claude-api-2"], 2),
    "claude-api and claude-api-2, sessions of the project, ran in this conversation's time, and which is its own is not known: every tab counts what both did.",
  );
  assert.ok(said(["a", "b", "c"], 3).endsWith("every tab counts what all of them did."));
  assert.ok(said(["a", "b"], 9).startsWith("a, b and 7 more, sessions of the project,"));
  // One session alone in its time is its own, known or not
  assert.equal(said([], 0), "");
});

const AT_ONCE =
  "Sessions of the project ran at once in this conversation's time: their health is not drawn as one. Each reading is in the events, starting with its container.";

/**
 * What the health tab of conversation c draws and what its card says,
 * of a trace that says this of its health, over or live with the points
 * the page has of the stream
 * @param {object} health
 * @param {boolean} [live]
 * @param {object[]} [points]
 */
function healthSaid(health, live = false, points = []) {
  const trace = traceOfAgents([]);
  trace.tally.health = { points: [], samples: 0, out_of_memory: 0, at_once: false, ...health };
  const drawn = drawnText(h(HealthTab, { slug: "s", id: "c", trace, live, tail: live, points }));
  return { drawn, card: tabCards(trace, live, points).health };
}

test("the health of sessions that ran at once is said not to be drawn, and why", () => {
  const both = healthSaid({ at_once: true });
  assert.equal(both.drawn, AT_ONCE);
  assert.deepEqual(both.card, { detail: "not drawn" });
  const none = healthSaid({});
  assert.ok(none.drawn.startsWith("no health recorded"));
  assert.deepEqual(none.card, { detail: "none recorded" });
});

/**
 * The stream saying that sessions of those ids run, each naming
 * conversation c and with these points of its health
 * @param {string[]} ids
 * @param {object[]} points
 */
function runningSaid(ids, points) {
  store.runs.value = /** @type {never} */ ({
    runs: ids.map((id) => ({
      id,
      project: { slug: "p" },
      status: "running",
      conversation: { id: "c" },
      started: { recorded: ["processes"] },
      live: { health: points, latest: "" },
    })),
  });
}

test("live, the health tab draws the stream's readings of the one session of its project that runs", () => {
  const points = [point(10, 300 * 2 ** 20)];
  const LIVE = "1 sample, the latest the dashboard followed, the whole of its health shows";
  try {
    // Two that ran at once before, the conversation carried on in one
    // alone: under what its trace says of those, the one that runs
    runningSaid(["r3"], points);
    const carried = healthSaid({ at_once: true }, true, points);
    assert.ok(carried.drawn.startsWith(`${AT_ONCE}${LIVE}`));
    assert.deepEqual(carried.card, { count: null, detail: "live" });
    const alone = healthSaid({}, true, points);
    assert.ok(alone.drawn.startsWith(LIVE));
    assert.deepEqual(alone.card, { count: null, detail: "live" });
    // Two run and both name it, which is its own is not known: neither
    // is drawn, whether or not its trace says they ran at once yet
    runningSaid(["r2", "r1"], points);
    const both = healthSaid({ at_once: true }, true);
    assert.equal(both.drawn, AT_ONCE);
    assert.deepEqual(both.card, { count: null, detail: "not drawn" });
    const unread = healthSaid({}, true);
    assert.ok(unread.drawn.startsWith("the health shows once the session is over"));
    assert.deepEqual(unread.card, { count: null, detail: "once over" });
    // One names it alone next to another session of its project, on a
    // conversation of its own: it may be that one's, after /clear
    runningSaid(["r2"], points);
    const runs = /** @type {never[]} */ (store.runs.value?.runs ?? []);
    const other = { ...runs[0], id: "r1", conversation: { id: "d" } };
    store.runs.value = /** @type {never} */ ({ runs: [...runs, other] });
    const beside = healthSaid({ at_once: true }, true);
    assert.equal(beside.drawn, AT_ONCE);
    assert.deepEqual(beside.card, { count: null, detail: "not drawn" });
  } finally {
    store.runs.value = null;
  }
});

test("a process ended for want of memory is said first, whether or not the health is drawn", () => {
  const ended = healthSaid({ out_of_memory: 3, at_once: true });
  assert.equal(ended.drawn, `! 3 processes ended for want of memory${AT_ONCE}`);
  assert.deepEqual(ended.card, { detail: "out of memory", tone: "critical" });
  const unread = healthSaid({ out_of_memory: 1 });
  assert.ok(unread.drawn.startsWith("! 1 process ended for want of memory"));
  assert.deepEqual(unread.card, { detail: "out of memory", tone: "critical" });
});
