// The page of a run (views/run.js): the log of what a running session
// does stands in for its conversation until there is one to show.

import assert from "node:assert/strict";
import { test } from "node:test";
import { showsLog } from "/assets/js/views/run.js";

const PROJECT = { slug: "api-1", name: "api" };
const CONVERSATION = { id: "c1", title: "Add rate limiting" };

/**
 * A run of that status, with those conversations
 * @param {string} status
 * @param {readonly object[]} conversations
 */
const run = (status, conversations) =>
  /** @type {never} */ ({
    status,
    project: PROJECT,
    conversation: conversations[0] ?? null,
    all_conversations: conversations,
  });

test("a running session's page logs what it does until it shows a conversation", () => {
  assert.equal(showsLog(run("running", [])), true);
  assert.equal(showsLog(run("running", [CONVERSATION])), false);
  // One no page opens is not shown, the log stands in for it
  assert.equal(showsLog(run("running", [{ ...CONVERSATION, opens: false }])), true);
});

test("an ended session's page has no log, conversation or not", () => {
  assert.equal(showsLog(run("ended", [])), false);
  assert.equal(showsLog(run("ended", [CONVERSATION])), false);
});
