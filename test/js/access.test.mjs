// What a conversation's access tab looks for (views/conversation/access.js): each
// thing says what came of it, in the colour of its gravity, with the
// events it is of where something did, and plainly where nothing did,
// and where the sandbox listened, a line for each address.

import assert from "node:assert/strict";
import { test } from "node:test";
import { checksOf, listenedLine, listenedSaid } from "/assets/js/views/conversation/access.js";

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
      counted: {
        secrets: { all: 0, count: 0 },
        listening: { all: 0, count: 0, addresses: 0, open: 0 },
      },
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
      listening: [
        { address: "0.0.0.0", open: true, ports: 1, count: 1, most: [{ name: "8080", count: 1 }] },
      ],
      counted: {
        secrets: { all: 1, count: 2 },
        listening: { all: 1, count: 1, addresses: 1, open: 1 },
      },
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
    ["listening", "on 1 socket, 1 past its loopback", null, "who:sandbox what:listen"],
    ["outside the sandbox", "2 calls", "serious", '"outside sandbox"'],
  ]);
  const checks = checksOf(trace, false);
  assert.deepEqual(checks[0]?.listed, {
    lines: [{ name: "/home/me/.config/gh/hosts.yml, the login of gh", times: "2" }],
    all: 1,
  });
  assert.deepEqual(checks[5]?.listed, {
    lines: [{ name: "0.0.0.0", times: "1 port", more: "8080", open: true }],
    all: 1,
  });
});

test("an address says its ports, those listened on the most first, and how many more", () => {
  const loopback = {
    address: "127.0.0.1",
    open: false,
    ports: 1298,
    count: 1306,
    most: [
      { name: "29490", count: 9 },
      { name: "40000", count: 1 },
    ],
  };
  assert.deepEqual(listenedLine(loopback), {
    name: "127.0.0.1",
    times: "1,298 ports",
    more: "29490 ×9, 40000 and 1,296 more",
    open: false,
  });
  const vite = {
    address: "0.0.0.0",
    open: true,
    ports: 1,
    count: 2,
    most: [{ name: "5173", count: 2 }],
  };
  assert.deepEqual(listenedLine(vite), {
    name: "0.0.0.0",
    times: "1 port",
    more: "5173 ×2",
    open: true,
  });
});

test("what came of listening says how many sockets were past the loopback", () => {
  const counted = (all, open) => ({ all, count: all, addresses: 1, open });
  assert.equal(listenedSaid(counted(0, 0), false), "nothing listened");
  assert.equal(listenedSaid(counted(0, 0), true), "nothing so far");
  assert.equal(listenedSaid(counted(1297, 0), false), "on 1,297 sockets, all on its loopback");
  assert.equal(listenedSaid(counted(1300, 3), true), "on 1,300 sockets, 3 past its loopback");
});
