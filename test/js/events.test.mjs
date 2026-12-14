// The events of a conversation (components/events.js): what a query of
// them asks the API, the joining of a page to those shown, of a trace
// that a running session makes grow between two pages, the kind each is
// coloured as, its tint across its row, and the time since the one
// before each.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { query } from "/assets/js/api.js";
import {
  askedBy,
  AGENTS_SHOWN,
  agentsShown,
  askOf,
  caughtUp,
  dayStarts,
  eventKeys,
  fromStart,
  gapsOf,
  joined,
  kindOf,
  linkValue,
  listRows,
  outcomeOf,
  wrongSaid,
  PRESETS,
  whyOf,
  withPage,
} from "/assets/js/components/events.js";
import {
  EVENT_FLAGS,
  EVENT_QUERY,
  followQuery,
  nearQuery,
  turnQuery,
  whatQuery,
} from "/assets/js/filters.js";

const event = (i) => ({
  i,
  t: 1796900000 + i,
  who: "claude",
  what: "bash",
  call: true,
  wrong: 0,
  link: String(i),
  lines: [`event number ${i}`],
  more_lines: 0,
  alerts: [],
});

// A conversation as the API pages it, the newest first: made again, as a
// live trace is, each time it is told to grow
class Conversation {
  made = 1;
  requests = [];

  constructor(count) {
    this.count = count;
  }

  grow(by) {
    this.count += by;
    this.made += 1;
  }

  // told(request): what happens to the conversation as each page is asked for
  reader(told = () => {}) {
    return async (offset, limit) => {
      told(this.requests.length);
      this.requests.push([offset, limit]);
      const places = Array.from({ length: this.count }, (_, at) => this.count - 1 - at);
      return {
        schema: 1,
        made: this.made,
        total: this.count,
        all: this.count,
        offset,
        events: places.slice(offset, offset + limit).map(event),
      };
    };
  }
}

const places = (held) => held.events.map((one) => one.i);
const NOTHING = { events: [], made: null, total: 0, all: 0 };

function assertNewestFirst(held) {
  const shown = places(held);
  assert.deepEqual(
    shown,
    shown.toSorted((a, b) => b - a),
  );
  assert.equal(new Set(shown).size, shown.length, "an event is shown twice");
}

test("the first page is shown as it came, a page of the same trace after it", async () => {
  const read = new Conversation(450).reader();
  const first = withPage(NOTHING, await read(0, 200));
  assert.deepEqual(places(first).slice(0, 3), [449, 448, 447]);
  assert.equal(first.made, 1);
  const second = withPage(first, await read(200, 200));
  assert.equal(second.events.length, 400);
  assert.equal(second.total, 450);
  assertNewestFirst(second);
});

test("a page of a trace made again is not put after the pages of the one before", async () => {
  const conversation = new Conversation(1000);
  const read = conversation.reader();
  const first = withPage(NOTHING, await read(0, 200));
  conversation.grow(250);
  // The page at the same offset is now of events newer than those held
  const page = await read(200, 200);
  assert.deepEqual([page.events[0].i, page.events.at(-1).i], [1049, 850]);
  assert.equal(withPage(first, page), null);
});

test("a page that says another total is of another list, whatever it says of when", async () => {
  const conversation = new Conversation(1000);
  const read = conversation.reader();
  const first = withPage(NOTHING, await read(0, 200));
  conversation.count += 50;
  assert.equal(withPage(first, await read(200, 200)), null);
});

test("an event a later page gives again is shown once", async () => {
  const read = new Conversation(300).reader();
  const first = withPage(NOTHING, await read(0, 200));
  const overlapping = withPage(first, await read(150, 200));
  assert.equal(overlapping.events.length, 300);
  assertNewestFirst(overlapping);
});

test("a list whose trace grew by more than a page is read again from its start, in order", async () => {
  const conversation = new Conversation(1000);
  const read = conversation.reader();
  const first = withPage(NOTHING, await read(0, 200));
  conversation.grow(250);
  assert.equal(withPage(first, await read(200, 200)), null);
  const again = await fromStart(read, 400);
  assert.equal(again.made, 2);
  assert.equal(again.total, 1250);
  assert.deepEqual([again.events[0].i, again.events.at(-1).i], [1249, 850]);
  assertNewestFirst(again);
  // And the page after it comes after it
  const further = withPage(again, await read(400, 200));
  assert.deepEqual(places(further).slice(398, 402), [851, 850, 849, 848]);
});

test("a list read from its start is of one trace, read again when it is made again meanwhile", async () => {
  const conversation = new Conversation(2000);
  // The session writes as the second page is asked for, twice over
  const read = conversation.reader((request) => {
    if (request === 1 || request === 3) conversation.grow(10);
  });
  const held = await fromStart(read, 1200);
  assert.equal(held.made, 3);
  assert.equal(held.events.length, 1200);
  assert.deepEqual([held.events[0].i, held.events.at(-1).i], [2019, 820]);
  assertNewestFirst(held);
  assert.deepEqual(
    conversation.requests.map(([offset]) => offset),
    [0, 500, 0, 500, 0, 500, 1000],
  );
});

test("a trace made again at each page is read a few times, then shown as far as one trace went", async () => {
  const conversation = new Conversation(5000);
  const read = conversation.reader(() => conversation.grow(1));
  const held = await fromStart(read, 1200);
  assert.equal(held.events.length, 500);
  assertNewestFirst(held);
  assert.equal(conversation.requests.length, 6);
});

test("a list shorter than what is wanted is read to its end, and a page that adds nothing ends it", async () => {
  const short = new Conversation(120);
  const all = await fromStart(short.reader(), 400);
  assert.equal(all.events.length, 120);
  assert.equal(short.requests.length, 1);

  // A server that says more than it gives
  const lying = new Conversation(120);
  const read = lying.reader();
  const held = await fromStart(
    async (offset, limit) => ({ ...(await read(offset, limit)), total: 900 }),
    400,
  );
  assert.equal(held.events.length, 120);
  assert.equal(lying.requests.length, 2);
});

test("an event keeps its key as a record that came late moves its place", () => {
  const before = [event(5), event(6), event(7)];
  // One more now comes before the last two, which each have the next place
  const late = { ...event(99), t: event(5).t + 0.5 };
  const after = [event(5), { ...late, i: 6 }, { ...event(6), i: 7 }, { ...event(7), i: 8 }];
  const [five, six, seven] = eventKeys(before);
  assert.deepEqual(eventKeys(after), [five, eventKeys([late])[0], six, seven]);
});

test("events that say the same have a key each", () => {
  const twins = [event(1), { ...event(1), i: 2 }, { ...event(1), i: 3 }, event(4)];
  const keys = eventKeys(twins);
  assert.equal(new Set(keys).size, 4);
  // The same keys when the list is read again as it is
  assert.deepEqual(eventKeys(twins), keys);
});

test("what a session names its tools cannot give two events one key", () => {
  // The parts of a key run together: one tool named as another's name and link
  const forged = [
    { ...event(1), what: "a b", link: "" },
    { ...event(1), i: 2, what: "a", link: "b " },
  ];
  assert.equal(new Set(eventKeys(forged)).size, 2);
});

test("a minus on who or what is asked of the server, not made into a list of all the others", () => {
  assert.deepEqual(askOf("-what:health -who:sandbox").ask, {
    who: [],
    not_who: ["sandbox"],
    what: [],
    not_what: ["health"],
    flag: [],
    not_flag: [],
    link: [],
    turn: [],
    near: [],
    q: [],
  });
  assert.equal(query(askOf("-what:health,net").ask), "?not_what=health&not_what=net");
});

test("what is asked for and what is left out are sent side by side", () => {
  const { ask, free } = askOf("who:claude,agent what:bash -what:read is:call -is:wrong two words");
  assert.deepEqual(ask, {
    who: ["claude", "agent"],
    not_who: [],
    what: ["bash"],
    not_what: ["read"],
    flag: [],
    not_flag: [],
    link: [],
    turn: [],
    near: [],
    q: ["two", "words"],
    call: "1",
    wrong: "0",
  });
  assert.deepEqual(free, ["two", "words"]);
});

test("what an event is followed by is a term of the filter, sent as link", () => {
  const { ask, free } = askOf(followQuery("c3f9a1b2c4d5e"));
  assert.deepEqual(ask.link, ["c3f9a1b2c4d5e"]);
  assert.deepEqual(free, []);
  assert.equal(query(askOf("link:n2,n3 make").ask), "?link=n2&link=n3&q=make");
});

test("the events of a turn are a term of the filter, sent as turn", () => {
  const { ask, free } = askOf(`${turnQuery(3)} make`);
  assert.deepEqual(ask.turn, ["3"]);
  assert.deepEqual(free, ["make"]);
  assert.equal(query(askOf("turn:2,5").ask), "?turn=2&turn=5");
  // Several turns in one term, as one turn's query takes them
  assert.equal(turnQuery(2, 5), "turn:2,5");
  assert.deepEqual(askOf(turnQuery(2, 5)).ask.turn, ["2", "5"]);
});

test("turns that follow each other are one range of the filter, sent as one value", () => {
  assert.equal(turnQuery(1, 2, 3, 5), "turn:1-3,5");
  assert.equal(turnQuery(5, 3, 2, 1, 3), "turn:1-3,5");
  assert.equal(turnQuery(7, 8), "turn:7-8");
  // A zoom over a thousand turns, past what a filter's values may be
  const thousand = Array.from({ length: 999 }, (_, at) => at + 1);
  assert.equal(turnQuery(...thousand), "turn:1-999");
  assert.equal(query(askOf(turnQuery(...thousand)).ask), "?turn=1-999");
  // Read back as typed, a range a value as a turn is, its dash no minus
  const typed = askOf("turn:1-4,7 make");
  assert.deepEqual(typed.ask.turn, ["1-4", "7"]);
  assert.deepEqual(typed.free, ["make"]);
  assert.equal(query(typed.ask), "?turn=1-4&turn=7&q=make");
});

test("the events of what they are are a term of the filter, several in one", () => {
  assert.equal(whatQuery("hook"), "what:hook");
  assert.deepEqual(askOf(whatQuery("mode", "model")).ask.what, ["mode", "model"]);
});

test("the events around one are a term of the filter, sent as near, its place marked", () => {
  const { ask, free } = askOf(`${nearQuery(120)} make`);
  assert.deepEqual(ask.near, ["120"]);
  assert.deepEqual(free, ["make"]);
  assert.equal(query(askOf("near:0,9").ask), "?near=0&near=9");
  assert.deepEqual(askedBy("near:0,9 is:wrong near:31").near, [0, 9, 31]);
  // What is no place marks nothing, as the server takes nothing by it
  assert.deepEqual(askedBy("near:x,-1,01,1.5 -near:4 near").near, []);
});

test("a filter of the events around some alone is their context, of a link alone it follows it", () => {
  assert.equal(askedBy("near:3 near:9").nearOnly, true);
  assert.equal(askedBy("near:3 make").nearOnly, false);
  assert.equal(askedBy("near:3 is:wrong").nearOnly, false);
  assert.equal(askedBy("link:a1").followed, "a1");
  // The words aside, as a preset's button shows pressed
  assert.equal(askedBy("link:A1.3 make").followed, "a1.3");
  assert.equal(askedBy("link:a1,a2").followed, null);
  assert.equal(askedBy("link:a1 is:wrong").followed, null);
  assert.equal(askedBy("link:a1 -is:call").followed, null);
  assert.equal(askedBy("make").followed, null);
});

test("a link is followed by itself, a thing sent over a connection by the connection", () => {
  for (const link of ["7", "a3", "a3.7", "n2", "c3f9a1b2c4d5e"]) {
    assert.equal(linkValue(link), link, link);
  }
  assert.equal(linkValue("n2.8"), "n2");
  // What no filter follows shows no button
  for (const link of ["", "a3.", "c3f9", "make it so", "7.2"]) {
    assert.equal(linkValue(link), null, link);
  }
  const { ask } = askOf(followQuery(linkValue("a3.7") ?? ""));
  assert.deepEqual(ask.link, ["a3.7"]);
});

test("of many subagents the strip shows the first few, and the one the filter follows", () => {
  const agents = Array.from({ length: 25 }, (_, at) => ({ link: `a${at + 1}` }));
  const links = (shown) => shown.map((one) => one.link);
  assert.equal(AGENTS_SHOWN, 6);
  assert.deepEqual(links(agentsShown(agents, "", false)), links(agents.slice(0, 6)));
  assert.equal(agentsShown(agents, "", true).length, 25);
  // Followed by itself or by one of its calls, with other words
  for (const query of ["link:a20", "link:a20.3 make", "who:agent link:a20"]) {
    assert.deepEqual(links(agentsShown(agents, query, false)).slice(6), ["a20"], query);
  }
  // A few are all shown, whatever is asked
  assert.equal(agentsShown(agents.slice(0, 6), "", false).length, 6);
});

test("a kind named with a comma is chosen whole in quotes, a parameter of its own", () => {
  const { ask } = askOf('what:"exfil,data",bash -what:"a,b"');
  assert.deepEqual(ask.what, ["exfil,data"]);
  assert.deepEqual(ask.not_what, ["a,b"]);
  assert.equal(query(ask), "?what=exfil%2Cdata&not_what=a%2Cb&q=%2Cbash");
  // Without quotes a comma is between two names
  assert.deepEqual(askOf("what:exfil,data").ask.what, ["exfil", "data"]);
});

test("a session's many kinds do not cut what a minus leaves out", () => {
  // 71 kinds of tools: nothing of them is in what is asked, the one left out alone
  const asked = query(askOf("-what:health").ask);
  assert.equal(asked, "?not_what=health");
  // And of a list typed past what the server takes, its first names
  const many = Array.from({ length: 60 }, (_, at) => `tool${at}`).join(",");
  assert.equal(askOf(`-what:${many}`).ask.not_what.length, 50);
});

test("is:call and is:wrong ask for them, a minus for those that are not, neither for all", () => {
  assert.deepEqual(
    [askOf("is:call").ask.call, askOf("-is:call").ask.call, askOf("").ask.call],
    ["1", "0", undefined],
  );
  for (const word of ["wrong", "failed", "flagged"]) {
    assert.equal(askOf(`is:${word}`).ask.wrong, "1");
    assert.equal(askOf(`-is:${word}`).ask.wrong, "0");
  }
});

test("a flag of is: is asked for as flag, with a minus as not_flag, a word of no flag not at all", () => {
  for (const flag of EVENT_FLAGS) {
    assert.deepEqual(askOf(`is:${flag}`).ask.flag, [flag]);
    assert.deepEqual(askOf(`-is:${flag}`).ask.not_flag, [flag]);
  }
  assert.equal(
    query(askOf("is:secret,planted -is:put-in is:call").ask),
    "?flag=secret&flag=planted&not_flag=put-in&call=1",
  );
  // A word of is: that is no flag asks for none
  const { ask } = askOf("is:secrets -is:injection");
  assert.deepEqual([ask.flag, ask.not_flag], [[], []]);
  // As many as the server takes of a list
  const many = Array.from({ length: 60 }, () => "planted").join(",");
  assert.equal(askOf(`is:${many}`).ask.flag.length, 50);
});

test("the links of what was flagged find its events by their flags, not by a word they say", () => {
  const flagged = {
    planted: EVENT_QUERY.planted,
    secret: EVENT_QUERY.secrets,
    outside: EVENT_QUERY.outsideSandbox,
    removed: EVENT_QUERY.removed,
    "put-in": EVENT_QUERY.putIn,
  };
  assert.deepEqual(Object.keys(flagged).sort(), [...EVENT_FLAGS].sort());
  for (const [flag, link] of Object.entries(flagged)) {
    const { ask, free } = askOf(link);
    assert.deepEqual(ask.flag, [flag]);
    assert.deepEqual(ask.q, []);
    assert.deepEqual(free, []);
  }
});

// An event at an hour of a day of December 2026, the tests' clock being UTC
const at = (day, hour) => ({ ...event(day * 100 + hour), t: Date.UTC(2026, 11, day, hour) / 1000 });

test("events of one day have no day said between them", () => {
  assert.deepEqual([...dayStarts([at(9, 1), at(9, 12), at(9, 23)])], []);
  assert.deepEqual([...dayStarts([])], []);
  assert.deepEqual([...dayStarts([at(9, 1)])], []);
});

test("over several days each day is said before its first event, whichever way they are listed", () => {
  const oldestFirst = [at(8, 22), at(8, 23), at(9, 0), at(9, 12), at(11, 3)];
  assert.deepEqual([...dayStarts(oldestFirst)], [0, 2, 4]);
  assert.deepEqual([...dayStarts(oldestFirst.toReversed())], [0, 1, 3]);
});

test("the rows of a list are one list, each with a key of its own", () => {
  const newestFirst = [at(11, 3), at(9, 12), at(9, 0), at(8, 23)];
  const rows = listRows(newestFirst);
  assert.deepEqual(
    rows.map((row) => row.day),
    [true, false, true, false, false, true, false],
  );
  assert.equal(new Set(rows.map((row) => row.key)).size, rows.length);
  assert.ok(rows.every((row) => typeof row.key === "string" && !Array.isArray(row)));
  // Of one day: the events alone
  assert.deepEqual(
    listRows([at(9, 1), at(9, 2)]).map((row) => row.day),
    [false, false],
  );
});

test("a row keeps its key as newer events come before it, of another day too", () => {
  const held = [at(9, 12), at(9, 0)];
  const keyOf = (rows, event) => rows.find((row) => !row.day && row.event === event).key;
  const before = listRows(held);
  // Read again, newest first: three more at the top, one past midnight
  const after = listRows([at(10, 1), at(9, 23), at(9, 22), ...held]);
  for (const event of held) assert.equal(keyOf(after, event), keyOf(before, event));
});

test("each event is of the kind its preset shows, what the launcher records by what it is", () => {
  const sandbox = (what) => kindOf({ who: "sandbox", what, call: false });
  assert.equal(kindOf({ who: "user", what: "prompt", call: false }), "chat");
  assert.equal(kindOf({ who: "claude", what: "reply", call: false }), "chat");
  assert.equal(kindOf({ who: "agent", what: "step", call: false }), "chat");
  assert.equal(kindOf({ who: "claude", what: "bash", call: true }), "tools");
  assert.deepEqual(
    ["net", "dns", "exec", "listen", "secret", "health", "ssh-agent", "docker"].map(sandbox),
    ["net", "net", "proc", "proc", "proc", "health", "doors", "doors"],
  );
  // What the launcher noted of its start, or of a transcript it could
  // not read, is of none
  assert.equal(sandbox("started"), "other");
  assert.equal(sandbox("transcript"), "other");
});

test("a tool a session names after a kind is of the tools, whatever the name", () => {
  const named = ["net", "dns", "exec", "secret", "health", "ssh-agent", "docker", "prompt"];
  for (const what of [...named, "__proto__", "constructor", "toString", "hasOwnProperty"]) {
    assert.equal(kindOf({ who: "claude", what, call: true }), "tools", what);
    assert.equal(kindOf({ who: "agent", what, call: true }), "tools", what);
  }
  // Nor is a line of the chat a record of the sandbox for what it says it is
  assert.equal(kindOf({ who: "claude", what: "net", call: false }), "chat");
  // And a sandbox's record is of no kind by a name no record has
  for (const what of ["__proto__", "constructor", "NET", "net ", ""]) {
    assert.equal(kindOf({ who: "sandbox", what, call: false }), "other", what);
  }
});

test("a preset of the sandbox's records shows them alone, as its count and its colour are", () => {
  const recorded = PRESETS.filter((preset) => preset.kinds);
  assert.deepEqual(
    recorded.map((preset) => preset.id),
    ["net", "proc", "health", "doors"],
  );
  for (const preset of recorded) {
    const { ask } = askOf(preset.query);
    assert.deepEqual(ask.who, ["sandbox"], preset.id);
    assert.deepEqual(ask.what, [...(preset.kinds ?? [])], preset.id);
    // What it asks for is of its kind, a call a session named as one never
    for (const what of ask.what) {
      assert.equal(kindOf({ who: "sandbox", what, call: false }), preset.kind, what);
      assert.notEqual(kindOf({ who: "claude", what, call: true }), preset.kind, what);
    }
  }
});

test("someone the page does not know is of no kind", () => {
  for (const who of ["system", "Sandbox", "__proto__", ""]) {
    assert.equal(kindOf({ who, what: "net", call: false }), "other", who);
  }
});

const when = (i, t) => ({ ...event(i), t });

test("each event shown says the time since the one shown before it, whichever way they are listed", () => {
  const oldestFirst = [when(1, 100), when(2, 100.25), when(5, 130), when(9, 131.5)];
  assert.deepEqual(gapsOf(oldestFirst, false), [null, 0.25, 29.75, 1.5]);
  // Newest first the one before is under it, and the last has none until
  // the page after it is read
  assert.deepEqual(gapsOf(oldestFirst.toReversed(), true), [1.5, 29.75, 0.25, null]);
  assert.deepEqual(gapsOf([], false), []);
  assert.deepEqual(gapsOf([when(1, 100)], true), [null]);
});

test("an event without a time, or after one without, has no time since", () => {
  const events = [when(1, 100), when(2, null), when(3, 104), when(4, 107)];
  assert.deepEqual(gapsOf(events, false), [null, null, null, 3]);
  assert.deepEqual(gapsOf(events.toReversed(), true), [3, null, null, null]);
});

test("the last shown newest first has its time since once the page after it is read", () => {
  const first = [when(9, 140), when(8, 120)];
  const both = [...first, when(7, 119.5), when(6, 100)];
  assert.deepEqual(gapsOf(first, true), [20, null]);
  assert.deepEqual(gapsOf(both, true), [20, 0.5, 19.5, null]);
});

test("a row says the time since the event before it, the row of its day none of its own", () => {
  const newestFirst = [at(10, 1), at(9, 23), at(9, 22)];
  const rows = listRows(newestFirst, true);
  assert.deepEqual(
    rows.map((row) => [row.day, row.gap]),
    [
      [true, null],
      [false, 7200],
      [true, null],
      [false, 3600],
      [false, null],
    ],
  );
  assert.deepEqual(
    listRows(newestFirst.toReversed()).map((row) => [row.day, row.gap]),
    [
      [true, null],
      [false, null],
      [false, 3600],
      [true, null],
      [false, 7200],
    ],
  );
});

// The stylesheets, as the server gives them
const ASSETS = new URL("../../claude_airlock/dashboard/static/assets/", import.meta.url);
const TOKENS = readFileSync(new URL("tokens.css", ASSETS), "utf8");
const STYLES = readFileSync(new URL("app.css", ASSETS), "utf8");
const KINDS = PRESETS.flatMap((preset) => (preset.kind ? [preset.kind] : []));

/**
 * The block of tokens.css that opens where start is
 * @param {string} start
 */
function themeOf(start) {
  const at = TOKENS.indexOf(start);
  assert.ok(at >= 0, `tokens.css has no ${start}`);
  return TOKENS.slice(at, TOKENS.indexOf("}", at));
}

test("each kind has its colour and the tint of its rows in every theme", () => {
  assert.deepEqual(KINDS, ["chat", "tools", "net", "proc", "health", "doors"]);
  const themes = [":root {", ':root:where(:not([data-theme="dark"]))', ':root[data-theme="light"]'];
  for (const start of themes) {
    const theme = themeOf(start);
    for (const kind of KINDS) {
      assert.match(theme, new RegExp(`--color-kind-${kind}: #`), `${start} ${kind}`);
      assert.match(theme, new RegExp(`--color-kind-${kind}-tint: rgba\\(`), `${start} ${kind}`);
    }
  }
});

test("each kind tints its rows, and what went wrong takes the place of that tint", () => {
  const wrong = STYLES.indexOf(".ev--wrong,\n.logline--wrong,");
  assert.ok(wrong >= 0, "app.css tints no row that went wrong");
  for (const kind of KINDS) {
    const rule = STYLES.indexOf(`.ev--${kind},\n.logline--${kind} {`);
    assert.ok(rule >= 0, `app.css tints no row of ${kind}`);
    assert.ok(
      STYLES.slice(rule, STYLES.indexOf("}", rule)).includes(`var(--color-kind-${kind}-tint)`),
      kind,
    );
    // Of the same weight, the later rule is the one a row takes
    assert.ok(rule < wrong, `the tint of ${kind} comes after that of what went wrong`);
  }
  // What is of no kind has no tint
  assert.ok(!STYLES.includes(".ev--other"));
});

test("each subagent's tint has its colour in every theme, and a rule that draws in it", () => {
  const themes = [":root {", ':root:where(:not([data-theme="dark"]))', ':root[data-theme="light"]'];
  for (const start of themes) {
    const theme = themeOf(start);
    for (let tint = 1; tint <= 6; tint += 1) {
      assert.match(theme, new RegExp(`--color-agent-${tint}: #[0-9a-f]{6};`), `${start} ${tint}`);
    }
  }
  for (let tint = 1; tint <= 6; tint += 1) {
    const rule = STYLES.indexOf(`.agent-tint--${tint} {`);
    assert.ok(rule >= 0, `app.css draws no tint ${tint}`);
    assert.match(
      STYLES.slice(rule, STYLES.indexOf("}", rule)),
      new RegExp(`color: var\\(--color-agent-${tint}\\);`),
    );
  }
});

test("a word found reads the same on whatever row it is found, in the primary text on an opaque mark", () => {
  const themes = [":root {", ':root:where(:not([data-theme="dark"]))', ':root[data-theme="light"]'];
  for (const start of themes) assert.match(themeOf(start), /--color-mark: #[0-9a-f]{6};/, start);
  const at = STYLES.indexOf(".hit {");
  assert.ok(at >= 0, "app.css draws no word found");
  assert.match(STYLES.slice(at, STYLES.indexOf("}", at)), /color: var\(--color-text-primary\);/);
});

test("a command says how the call it ran under ended, in a word", () => {
  const call = {
    follow: "c3f9a1b2c4d5e",
    i: 4,
    tool: "bash",
    done: true,
    failed: false,
    exit: null,
    meaning: "",
    seconds: 1.5,
    interrupted: false,
    programs: 1,
  };
  assert.equal(outcomeOf(call), "ok");
  assert.equal(outcomeOf({ ...call, meaning: "No matches found" }), "ok, No matches found");
  assert.equal(outcomeOf({ ...call, failed: true, exit: 2 }), "exit 2");
  assert.equal(outcomeOf({ ...call, failed: true }), "failed");
  assert.equal(outcomeOf({ ...call, interrupted: true, failed: true }), "interrupted");
  assert.equal(outcomeOf({ ...call, done: false, failed: null }), "running");
});

test("an event that went wrong says it failed where what it is of did, or all of it tells so", () => {
  assert.equal(wrongSaid({ wrong: 1, failed: true }), "failed");
  assert.equal(wrongSaid({ wrong: 2 }), "failed");
  assert.equal(wrongSaid({ wrong: 1 }), "flagged");
});

test("the reason of a call is its line after why:, of Claude's calls and its subagents' alone", () => {
  assert.equal(whyOf("why: Build the app", "claude"), "Build the app");
  assert.equal(whyOf("why: Time the endpoint", "agent"), "Time the endpoint");
  // What a user wrote or the sandbox did is never a call's reason
  assert.equal(whyOf("why: is it slow?", "user"), null);
  assert.equal(whyOf("why: x", "sandbox"), null);
  // Nor another line of a call
  for (const line of ["$ npm run build", "out: why: no", "why:no space", " why: indented"]) {
    assert.equal(whyOf(line, "claude"), null, line);
  }
});

// A trace as a session writes it, made again at each change, the API
// paging it in either order: events said at its end, a record that came
// late put among them, which moves every event after it, and a line of
// an event changed, as when its call ends
class Written {
  made = 1;
  requests = [];
  said = 0;
  events = [];

  constructor(count) {
    this.say(count);
  }

  say(count) {
    for (let at = 0; at < count; at += 1) {
      const n = this.said++;
      this.events.push({ ...event(n), i: undefined, lines: [`event number ${n}`] });
    }
  }

  grow(by) {
    this.say(by);
    this.made += 1;
  }

  late(at) {
    const n = this.said++;
    const before = this.events[at - 1];
    const record = { ...before, t: before.t + 0.5, who: "sandbox", what: "net", call: false };
    this.events.splice(at, 0, { ...record, link: `n${n}`, lines: [`late ${n}`] });
    this.made += 1;
  }

  changed(at, line) {
    this.events[at] = { ...this.events[at], lines: [line] };
    this.made += 1;
  }

  reader(newest) {
    return async (offset, limit) => {
      this.requests.push([offset, limit]);
      const listed = this.events.map((one, i) => ({ ...one, i }));
      if (newest) listed.reverse();
      return {
        schema: 1,
        made: this.made,
        total: listed.length,
        all: listed.length,
        offset,
        events: listed.slice(offset, offset + limit),
      };
    };
  }
}

// What a list read from nothing of the trace as it is now holds, so many
const readAfresh = (trace, newest, count) => fromStart(trace.reader(newest), count);

test("the newest first, what came is put on top of what was held, in one page", async () => {
  const trace = new Written(1000);
  const read = trace.reader(true);
  const held = await fromStart(read, 400);
  trace.grow(30);
  trace.requests.length = 0;
  const caught = await caughtUp(read, held, true);
  assert.equal(trace.requests.length, 1);
  assert.equal(caught.events.length, 430);
  assert.equal(caught.made, trace.made);
  assert.equal(caught.total, 1030);
  assert.deepEqual(caught.events, (await readAfresh(trace, true, 430)).events);
  // Those past the page as they were held, not read again
  assert.equal(caught.events.at(-1), held.events.at(-1));
});

test("the newest first, a record that came late among the latest is taken in its place", async () => {
  const trace = new Written(1000);
  const read = trace.reader(true);
  const held = await fromStart(read, 400);
  trace.late(990);
  trace.grow(5);
  trace.requests.length = 0;
  const caught = await caughtUp(read, held, true);
  assert.equal(trace.requests.length, 1);
  assert.deepEqual(caught.events, (await readAfresh(trace, true, 406)).events);
  assert.ok(caught.events.some((one) => one.what === "net"));
});

test("the newest first, a record that came late further down has the list read again", async () => {
  // Every event after it has another place, those held past the page too
  const trace = new Written(1000);
  const read = trace.reader(true);
  const held = await fromStart(read, 400);
  trace.late(500);
  trace.grow(5);
  trace.requests.length = 0;
  const caught = await caughtUp(read, held, true);
  assert.equal(trace.requests.length, 2);
  assert.deepEqual(caught.events, (await readAfresh(trace, true, 400)).events);
});

test("the oldest first, held to its end, what came is put after it and the last held read again", async () => {
  const trace = new Written(250);
  const read = trace.reader(false);
  const held = await fromStart(read, 400);
  assert.equal(held.events.length, 250);
  trace.changed(240, "its call ended");
  trace.grow(20);
  trace.requests.length = 0;
  const caught = await caughtUp(read, held, false);
  assert.deepEqual(trace.requests, [[150, 300]]);
  assert.deepEqual(caught.events, (await readAfresh(trace, false, 270)).events);
  assert.deepEqual(caught.events[240].lines, ["its call ended"]);
  assert.equal(caught.events[0], held.events[0]);
});

test("the oldest first, short of its end, the last held are read again and no more", async () => {
  const trace = new Written(1000);
  const read = trace.reader(false);
  const held = await fromStart(read, 200);
  trace.grow(50);
  trace.requests.length = 0;
  const caught = await caughtUp(read, held, false);
  assert.deepEqual(trace.requests, [[100, 100]]);
  assert.equal(caught.events.length, 200);
  assert.equal(caught.total, 1050);
  assert.equal(caught.made, trace.made);
});

test("the oldest first, a record that came late before those read again has the list read again", async () => {
  const trace = new Written(250);
  const read = trace.reader(false);
  const held = await fromStart(read, 400);
  trace.late(50);
  trace.grow(5);
  const caught = await caughtUp(read, held, false);
  assert.deepEqual(caught.events, (await readAfresh(trace, false, 450)).events);
  assert.equal(caught.events.length, 256);
});

test("an empty list takes what came, in either order", async () => {
  for (const newest of [true, false]) {
    const trace = new Written(0);
    const read = trace.reader(newest);
    const held = await fromStart(read, 200);
    assert.deepEqual([held.events.length, held.total], [0, 0]);
    trace.grow(3);
    const caught = await caughtUp(read, held, newest);
    assert.deepEqual(caught.events, (await readAfresh(trace, newest, 200)).events);
  }
});

test("a page that meets none of the events held is not joined to them", () => {
  const held = { events: [{ ...event(5), i: 5 }], made: 1, total: 1, all: 1 };
  const nothing = { events: [], made: 2, total: 0, all: 0 };
  assert.equal(joined(held, nothing, 0, true), null);
  assert.equal(joined(held, nothing, 0, false), null);
  const moved = { events: [{ ...event(5), i: 6 }], made: 2, total: 2, all: 2 };
  assert.equal(joined(held, moved, 0, true), null);
  assert.equal(joined(held, moved, 0, false), null);
});
