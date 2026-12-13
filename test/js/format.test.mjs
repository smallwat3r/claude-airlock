// How figures and texts are written (format.js): what a session wrote
// that shows nothing, or turns a line round, written out where the page
// gives it as it is.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as fmt from "/assets/js/format.js";

const EVENTS_PY = new URL("../../claude_airlock/events.py", import.meta.url);

// What the launcher's clean() drops or makes a line break of, read from
// its source: the page's set is this one, held here against it. A change
// of how events.py writes it fails here, to be followed in format.js.
function launcherUnseen() {
  const source = readFileSync(EVENTS_PY, "utf8");
  const part = (pattern, what) => {
    const found = pattern.exec(source);
    assert.ok(found, `events.py no longer writes ${what} as this test reads it`);
    return found[1];
  };
  const bidi = Array.from(
    part(/^_BIDI = "".join\(map\(chr, \[(.*)\]\)\)$/m, "_BIDI").matchAll(
      /\*range\(0x([0-9A-Fa-f]+), 0x([0-9A-Fa-f]+)\)/g,
    ),
    ([, from, to]) => `\\u{${from}}-\\u{${(parseInt(to, 16) - 1).toString(16)}}`,
  );
  assert.equal(bidi.length, 2);
  const literals = (text) => Array.from(text.matchAll(/"([^"]*)"/g), ([, inner]) => inner).join("");
  const unseen = literals(part(/^_UNSEEN = \(\n((?: +"[^"\n]*"\n)+)\)$/m, "_UNSEEN"));
  const unsafe = part(
    /^_UNSAFE = re\.compile\(\n +r"\[([^"\]]*)" \+ _BIDI \+ _UNSEEN \+ "\]"\n\)$/m,
    "_UNSAFE",
  );
  const separators = part(/^_SEPARATORS = re\.compile\("\[([^"\]]*)\]"\)$/m, "_SEPARATORS");
  // Python's \UXXXXXXXX is \u{...} here
  const set = (unsafe + bidi.join("") + unseen + separators)
    .replace(/\\U([0-9A-Fa-f]{8})/g, "\\u{$1}")
    .replace(/\\u([0-9A-Fa-f]{4})/g, "\\u{$1}");
  return new RegExp(`[${set}]`, "u");
}

const escaped = (code) =>
  fmt.unseenShown(String.fromCodePoint(code)) !== String.fromCodePoint(code);

test("what the page writes out is what the launcher's clean drops, every character of it", () => {
  const dropped = launcherUnseen();
  const differ = [];
  for (let code = 0; code <= 0x10ffff; code += 1) {
    if (dropped.test(String.fromCodePoint(code)) !== escaped(code)) differ.push(code.toString(16));
  }
  assert.deepEqual(differ, []);
  // Sanity of the reading itself: these are in, these are out
  for (const code of [0x1b, 0x7f, 0x85, 0x202e, 0x2066, 0x200b, 0xfeff, 0x2028, 0xd800, 0xe0001]) {
    assert.ok(escaped(code), code.toString(16));
  }
  for (const code of [0x09, 0x0a, 0x20, 0x41, 0xe9, 0xfe0f, 0x1f600, 0x3000]) {
    assert.ok(!escaped(code), code.toString(16));
  }
});

test("an override of direction in a value is written out, not followed", () => {
  const values = { argv: ["echo safe \u202e# ~ fr- mr ;"], exe: "/bin/\u202ehsab" };
  const shown = fmt.unseenShown(JSON.stringify(values, null, 2));
  assert.ok(shown.includes('"echo safe \\u202e# ~ fr- mr ;"'));
  assert.ok(shown.includes('"/bin/\\u202ehsab"'));
  assert.doesNotMatch(shown, /\u202e/);
});

test("JSON with its unseen characters written out is the JSON of the same values", () => {
  const values = {
    "key\u200bwith\u2066none": "a\u0000b\u001b[31m\u007f\u0085\u00ad",
    path: "src/\u202etxt.exe",
    lines: "one\u2028two\u2029three\nfour\ttab",
    tags: "\u{e0041}\u{e0042} \u{1bca0}\u{1d173}\u{13430}",
    marks: "\ufeffstart \u061c \u3164 \uffa0 \ufff9",
    kept: "café \u{1f600} ❤\ufe0f 日本",
    half: "\ud800 and \udfff",
  };
  const shown = fmt.unseenShown(JSON.stringify(values, null, 2));
  assert.deepEqual(JSON.parse(shown), values);
  // Nothing unseen is left as it was, and what shows is
  assert.equal(fmt.unseenShown(shown), shown);
  assert.ok(shown.includes("café \u{1f600} ❤\ufe0f 日本"));
  // The lines the JSON is laid out in are kept
  assert.equal(shown.split("\n").length, JSON.stringify(values, null, 2).split("\n").length);
});

test("a character past the first plane is written as its two halves, as JSON has it", () => {
  assert.equal(fmt.unseenShown("a\u{e0001}b"), "a\\udb40\\udc01b");
  assert.equal(JSON.parse(`"${fmt.unseenShown("\u{e0001}")}"`), "\u{e0001}");
});

test("a text with nothing unseen is as it was", () => {
  for (const text of ["", "plain", "tab\there\nand a line", '{\n  "a": 1\n}']) {
    assert.equal(fmt.unseenShown(text), text);
  }
});

test("what is no number is written as none, never as NaN or undefined", () => {
  for (const value of [null, undefined, NaN, Infinity, -Infinity, "12", {}, [], true]) {
    for (const name of [
      "count",
      "cost",
      "bytes",
      "memory",
      "percent",
      "duration",
      "tokens",
      "ago",
    ]) {
      const said = fmt[name](value);
      assert.equal(said, fmt.NONE, `${name}(${String(value)})`);
    }
    assert.equal(fmt.time(value), fmt.NONE);
    assert.equal(fmt.when(value), fmt.NONE);
    assert.equal(fmt.fullTime(value), "");
    assert.equal(fmt.isoTime(value), undefined);
  }
});

// As size() of report/shown.py writes each, which --trace shows: taken
// from it, the values at the change of each unit and those exactly half
// way between two figures among them
const SIZES = [
  [0, "0 B"],
  [1, "1 B"],
  [950, "950 B"],
  [999, "999 B"],
  [1000, "1 kB"],
  [1499, "1 kB"],
  [1500, "2 kB"],
  [1536, "2 kB"],
  [2500, "2 kB"],
  [6500, "6 kB"],
  [7500, "8 kB"],
  [999499, "999 kB"],
  [999500, "1 MB"],
  [999600, "1 MB"],
  [1000000, "1 MB"],
  [1500000, "2 MB"],
  [2500000, "2 MB"],
  [999499999, "999 MB"],
  [999500000, "1.0 GB"],
  [1000000000, "1.0 GB"],
  [1250000000, "1.2 GB"],
  [2250000000, "2.2 GB"],
  [2300000000, "2.3 GB"],
  [2350000000, "2.4 GB"],
  [2750000000, "2.8 GB"],
  [999949999999, "999.9 GB"],
  [999950000000, "1.0 TB"],
  [1000000000000, "1.0 TB"],
  [1250000000000, "1.2 TB"],
  [2250000000000000, "2250.0 TB"],
];

test("a size is written as --trace writes it, half way between two figures too", () => {
  for (const [value, said] of SIZES) assert.equal(fmt.bytes(value), said, String(value));
});

test("memory is written as top does, in binary units, one rounded up to a unit in the next", () => {
  assert.equal(fmt.memory(0), "0B");
  assert.equal(fmt.memory(1023), "1023B");
  assert.equal(fmt.memory(1024), "1.0K");
  assert.equal(fmt.memory(1.8 * 2 ** 30), "1.8G");
  assert.equal(fmt.memory(16 * 2 ** 30), "16G");
  assert.equal(fmt.memory(2 ** 30 - 1), "1.0G");
});

test("a length of time runs its two largest units together, none below nothing", () => {
  assert.equal(fmt.duration(0), "0s");
  assert.equal(fmt.duration(59.9), "59s");
  assert.equal(fmt.duration(60), "1m00s");
  assert.equal(fmt.duration(24 * 60 + 49), "24m49s");
  assert.equal(fmt.duration(3661), "1h01m");
  assert.equal(fmt.duration(86400 + 3 * 3600), "1d03h");
  // A clock a little off
  assert.equal(fmt.duration(-5), "0s");
});

test("the time between two events is in milliseconds below a second, tenths below a minute", () => {
  assert.equal(fmt.gap(0), "0ms");
  assert.equal(fmt.gap(0.0123), "12ms");
  assert.equal(fmt.gap(0.999), "999ms");
  assert.equal(fmt.gap(1), "1.0s");
  assert.equal(fmt.gap(1.44), "1.4s");
  assert.equal(fmt.gap(10), "10.0s");
  assert.equal(fmt.gap(59.94), "59.9s");
  assert.equal(fmt.gap(60), "1m00s");
  assert.equal(fmt.gap(89.6), "1m30s");
  assert.equal(fmt.gap(3725), "1h02m");
  // Rounded up to the next unit, never to a thousand of the one below it
  assert.equal(fmt.gap(0.9996), "1.0s");
  assert.equal(fmt.gap(59.96), "1m00s");
  // Of events the trace has out of order of their times
  assert.equal(fmt.gap(-0.25), "-250ms");
  assert.equal(fmt.gap(-75), "-1m15s");
  assert.equal(fmt.gap(-0), "0ms");
  for (const value of [null, undefined, NaN, Infinity, "1"]) assert.equal(fmt.gap(value), fmt.NONE);
});

test("a time ago is said in its largest unit, a moment ahead as now", () => {
  const now = Date.UTC(2026, 11, 10, 12, 0, 0) / 1000;
  assert.equal(fmt.ago(now - 5, now), "now");
  assert.equal(fmt.ago(now + 30, now), "now");
  assert.equal(fmt.ago(now + 3600, now), "soon");
  assert.equal(fmt.ago(now - 59, now), "59s ago");
  assert.equal(fmt.ago(now - 180, now), "3m ago");
  assert.equal(fmt.ago(now - 2 * 3600, now), "2h ago");
  assert.equal(fmt.ago(now - 6 * 86400, now), "6d ago");
});

test("counts are whole, compact past ten thousand, and said with their noun", () => {
  assert.equal(fmt.count(0), "0");
  assert.equal(fmt.count(1.5), "2");
  assert.equal(fmt.plural(1, "session"), "1 session");
  assert.equal(fmt.plural(0, "session"), "0 sessions");
  assert.equal(fmt.plural(2, "match", "matches"), "2 matches");
  assert.notEqual(fmt.count(12345), "12345");
  assert.equal(fmt.percent(12.345), "12%");
  assert.equal(fmt.percent(12.345, 1), "12.3%");
});

test("an id is cut to its first eight characters, what is no text to none", () => {
  assert.equal(fmt.shortId("70c0f35a-59bc-456c-bdec-7c1aaf1450a6"), "70c0f35a");
  assert.equal(fmt.shortId("$(sh x)"), "$(sh x)");
  assert.equal(fmt.shortId(null), "");
  assert.equal(fmt.shortId({ toString: () => "$(sh x)" }), "");
});

test("words are listed as a sentence has them", () => {
  assert.equal(fmt.listed(["health"]), "health");
  assert.equal(fmt.listed(["programs", "health"]), "programs and health");
  assert.equal(fmt.listed(["a", "b", "c"]), "a, b and c");
});

test("a list given cut says how many it lists of all there are, one given whole how many alone", () => {
  assert.equal(fmt.listedCount(12, 40), "12 of 40");
  assert.equal(fmt.listedCount(12, 12), "12");
  assert.equal(fmt.listedCount(12), "12");
  assert.equal(fmt.listedCount(3, 25000), "3 of 25K");
});

test("the first names of a list are said with their counts, two unless said otherwise", () => {
  const items = [
    { name: "Read", count: 12 },
    { name: "Bash", count: 6 },
    { name: "Edit", count: 3 },
  ];
  assert.equal(fmt.topSaid(items), "Read 12, Bash 6");
  assert.equal(fmt.topSaid(items, 3), "Read 12, Bash 6, Edit 3");
  assert.equal(fmt.topSaid([]), "");
});

// Noon of a day, in seconds, the tests' clock being UTC (see page.mjs)
const noon = (year, month, day) => Date.UTC(year, month - 1, day, 12) / 1000;
const NOW = noon(2026, 12, 10);

test("a day of this year is written without its year, one of another with it", () => {
  assert.doesNotMatch(fmt.when(noon(2026, 3, 9), NOW), /2026/);
  assert.match(fmt.when(noon(2025, 12, 9), NOW), /2025/);
  assert.doesNotMatch(fmt.dayOf(noon(2026, 1, 1), NOW), /2026/);
  assert.match(fmt.dayOf(noon(2025, 12, 31), NOW), /2025/);
  // Each still says its day, and when its time
  assert.match(fmt.when(noon(2025, 12, 9), NOW), /9.*12:00|12:00.*9/);
});

test("a session of a year ago is said with its year, one of this year without", () => {
  assert.match(fmt.ago(noon(2025, 12, 9), NOW), /2025/);
  assert.doesNotMatch(fmt.ago(noon(2026, 11, 9), NOW), /2026|ago/);
  // Within a week it is still said by how long ago, across a new year too
  assert.equal(fmt.ago(noon(2025, 12, 30), noon(2026, 1, 2)), "3d ago");
});

test("times of one day are written by their time of day, of several days with their day", () => {
  const morning = Date.UTC(2026, 11, 9, 8, 30, 5) / 1000;
  const evening = Date.UTC(2026, 11, 9, 23, 59, 59) / 1000;
  const next = Date.UTC(2026, 11, 10, 0, 0, 5) / 1000;
  assert.equal(fmt.timeAmong(morning, morning, evening), fmt.time(morning));
  const withDay = fmt.timeAmong(morning, morning, next);
  assert.notEqual(withDay, fmt.time(morning));
  assert.match(withDay, /9/);
  assert.match(withDay, /30:05/);
  assert.ok(fmt.sameDay(morning, evening));
  assert.ok(!fmt.sameDay(evening, next));
  assert.equal(fmt.timeAmong(null, morning, next), fmt.NONE);
});

test("a subagent is told apart by the tint of its number, its calls in the same, the first again after the last", () => {
  assert.equal(fmt.agentTint("a1"), "agent-tint--1");
  assert.equal(fmt.agentTint("a3"), "agent-tint--3");
  assert.equal(fmt.agentTint("a3.7"), "agent-tint--3");
  assert.equal(fmt.agentTint("a6.1"), "agent-tint--6");
  assert.equal(fmt.agentTint("a7"), "agent-tint--1");
  assert.equal(fmt.agentTint("a12.4"), "agent-tint--6");
  // What is of no subagent has no tint: the session's own calls, its
  // connections and the digests of the calls of a live trace
  for (const link of ["", "7", "n2", "n2.8", "c3f9a1b2c4d5e", "a", "a3.", "xa3"]) {
    assert.equal(fmt.agentTint(link), null, link);
    assert.equal(fmt.agentOf(link), null, link);
  }
  assert.equal(fmt.agentOf("a3"), "a3");
  assert.equal(fmt.agentOf("a12.4"), "a12");
});

test("a subagent's number is that of its link, for a12 to come after a3, none of no subagent", () => {
  assert.equal(fmt.agentNumber("a3"), 3);
  assert.equal(fmt.agentNumber("a12"), 12);
  assert.equal(fmt.agentNumber("a12.4"), 12);
  assert.deepEqual(
    ["a12", "a3", "a1"].sort((one, other) => fmt.agentNumber(one) - fmt.agentNumber(other)),
    ["a1", "a3", "a12"],
  );
  for (const link of ["", "7", "n2", "a", "xa3"]) assert.equal(fmt.agentNumber(link), 0, link);
});
