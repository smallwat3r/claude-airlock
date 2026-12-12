// What the page says of the records of a run or a conversation
// (components/records.js): where each is, what a copy of its path takes,
// what a list of them cut short leaves out, and what the conversations of
// a run keep.

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  absent,
  copyOf,
  keptKinds,
  keptSaid,
  placeOf,
  unlistedSaid,
  writtenOf,
} from "/assets/js/components/records.js";
import { when } from "/assets/js/format.js";

// A record as the server says it, with what a check changes
const record = (changed = {}) => ({
  what: "subagent's transcript",
  path: "/home/me/.claude/projects/-home-me-web/s/subagents/agent-a.jsonl",
  altered: false,
  volume: "",
  found: "file",
  size: 12,
  written: 1765400000,
  note: "",
  lines: null,
  ...changed,
});

// A shelf as the server says it
const shelf = (changed = {}) => ({
  title: "transcripts",
  records: [record()],
  more: 0,
  more_of: "subagents' transcripts",
  counted: true,
  conversation: "",
  ...changed,
});

test("a path is copied as it is, one the server changed to show it never", () => {
  assert.equal(copyOf(record()), record().path);
  // A name with a line break, shown as \n, or cut short: not the file's
  const shown = record({ path: "/p/agent-a\\nb.jsonl", altered: true });
  assert.equal(copyOf(shown), null);
});

test("a record in a volume of docker is said with its volume", () => {
  const logged = record({ path: "access.log", volume: "claude-egress-log" });
  assert.equal(placeOf(logged), "claude-egress-log:access.log");
  assert.equal(copyOf(logged), "access.log");
  assert.equal(placeOf(record()), record().path);
});

test("what is missing or kept from the dashboard is not there to look at", () => {
  assert.equal(absent(record({ found: "missing" })), true);
  assert.equal(absent(record({ found: "unseen" })), true);
  for (const found of ["file", "directory", "link", "other"]) {
    assert.equal(absent(record({ found })), false, found);
  }
});

test("a shelf cut short says how many more, at least where they were not all counted", () => {
  assert.equal(unlistedSaid(shelf()), null);
  assert.equal(
    unlistedSaid(shelf({ more: 1234 })),
    "1,234 more subagents' transcripts, not listed",
  );
  assert.equal(
    unlistedSaid(shelf({ more: 99900, counted: false })),
    "at least 99.9K more subagents' transcripts, not listed",
  );
});

// The shelf of a conversation of a run as the server says it: its
// transcript, the launcher's copy and the dashboard's view
const conversation = (id, changed = {}) =>
  shelf({
    title: id,
    conversation: id,
    records: [
      record({ what: "transcript", written: 1765400000 }),
      record({ what: "copy", written: 1765400100 }),
      record({ what: "view", found: "missing", size: null, written: null }),
    ],
    ...changed,
  });

test("the conversations of a run keep a column of each kind, in the order first said", () => {
  const gone = conversation("b", { records: [record({ what: "copy" })] });
  assert.deepEqual(keptKinds([conversation("a"), gone]), ["transcript", "copy", "view"]);
  assert.deepEqual(keptKinds([gone, conversation("a")]), ["copy", "transcript", "view"]);
  assert.deepEqual(keptKinds([]), []);
});

test("a conversation was last written when its transcript was, else its copy", () => {
  assert.equal(writtenOf(conversation("a")), 1765400000);
  const removed = conversation("a", {
    records: [
      record({ what: "transcript", found: "missing", size: null, written: null }),
      record({ what: "copy", written: 1765400100 }),
    ],
  });
  assert.equal(writtenOf(removed), 1765400100);
  assert.equal(writtenOf(shelf({ records: [] })), null);
});

test("a record is said by its size, last write, lines and note, what there is of them", () => {
  assert.equal(keptSaid(record({ written: null })), "12 B");
  assert.equal(
    keptSaid(record({ size: 2048, lines: 3, note: "being written" })),
    `2 kB · written ${when(1765400000)} · 3 lines · being written`,
  );
  const missing = record({ found: "missing", size: null, written: null, note: "none kept" });
  assert.equal(keptSaid(missing), "none kept");
  const shown = record({ size: null, written: null, altered: true });
  assert.match(keptSaid(shown), /not copied$/);
});
