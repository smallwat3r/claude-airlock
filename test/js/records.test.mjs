// What the page says of the records of a run or a conversation
// (components/records.js): where each is, what a copy of its path takes,
// and what a list of them cut short leaves out.

import assert from "node:assert/strict";
import { test } from "node:test";
import { absent, copyOf, placeOf, unlistedSaid } from "/assets/js/components/records.js";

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
