// What a conversation's access tab looks for (views/access.js): each
// thing says what came of it, in the colour of its gravity, with the
// events it is of where something did, and plainly where nothing did.

import assert from "node:assert/strict";
import { test } from "node:test";
import { checksOf } from "/assets/js/views/access.js";

/**
 * A trace of what the tab reads, nothing reached past its work but what
 * is given
 * @param {{ tally?: object, flagged?: object }} [given]
 */
function traceOf({ tally = {}, flagged = {} } = {}) {
  return /** @type {any} */ ({
    tally: {
      secrets: [],
      listening: [],
      counted: { secrets: { all: 0, count: 0 }, listening: { all: 0, count: 0 } },
      doors: { uses: {}, denied: 0 },
      ...tally,
    },
    flagged: { injection: 0, outside_sandbox: 0, secrets: 0, removed: 0, put_in: 0, ...flagged },
  });
}

const said = (checks) => checks.map((one) => [one.what, one.came, one.gravity, one.query]);

test("nothing reached past its work is said plainly, with no events to show", () => {
  assert.deepEqual(said(checksOf(traceOf(), false)), [
    ["files of secrets", "none opened", null, null],
    ["Claude's tools on them", "none", null, null],
    ["the SSH agent", "not used", null, null],
    ["the Docker socket", "not used", null, null],
    ["listening", "nothing listened", null, null],
    ["outside the sandbox", "none", null, null],
  ]);
  // Of a session whose processes are not all read yet, not that none were
  const yet = checksOf(traceOf(), true);
  assert.equal(yet[0]?.came, "none opened so far");
  assert.equal(yet[4]?.came, "nothing so far");
});

test("what it reached is said in the colour of its gravity, with its events", () => {
  const trace = traceOf({
    tally: {
      secrets: [{ name: "/home/me/.config/gh/hosts.yml, the login of gh", count: 2 }],
      listening: [{ name: "tcp 0.0.0.0:8080, OPEN to its network", count: 1 }],
      counted: { secrets: { all: 1, count: 2 }, listening: { all: 1, count: 1 } },
      doors: { uses: { "ssh-agent": 2 }, denied: 1 },
    },
    flagged: { secrets: 1, outside_sandbox: 2 },
  });
  assert.deepEqual(said(checksOf(trace, false)), [
    ["files of secrets", "1 file opened by its processes", "critical", "who:sandbox what:secret"],
    ["Claude's tools on them", "1 call", "serious", '"secrets file"'],
    ["the SSH agent", "used 2 times", "warning", "who:sandbox what:ssh-agent"],
    ["the Docker socket", "not used", null, null],
    ["denied at a door", "1 use denied", "critical", "who:sandbox what:ssh-agent,docker is:wrong"],
    ["listening", "on 1 socket", null, "who:sandbox what:listen"],
    ["outside the sandbox", "2 calls", "serious", '"outside sandbox"'],
  ]);
  const [secrets] = checksOf(trace, false);
  assert.deepEqual(secrets?.listed, { items: trace.tally.secrets, all: 1 });
});
