// An event read whole, as a row of the events, the output of a command's
// call or the diff of a change shows it (eventAt and cameOf of
// components/events.js): asked with the made of the list it was taken
// from, and of a trace made again since, asked once more with the made
// the list says once it was read again, a few times at most. fetch is
// stood in for, as the server answers.

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { afterEach, test } from "node:test";
import { isStale } from "/assets/js/api.js";
import { cameOf, eventAt } from "/assets/js/components/events.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

const EVENT = { i: 776, who: "claude", what: "bash", lines: ["output: done"] };

/**
 * A server whose trace was made at made.now: an event asked with another
 * made is refused as stale, as the dashboard does, the addresses asked
 * for kept
 * @param {{ now: number }} made
 * @param {number} [status] What it answers else
 */
function serving(made, status = 200) {
  const asked = [];
  globalThis.fetch = async (address, { signal }) => {
    signal?.throwIfAborted();
    asked.push(String(address));
    const said = new URL(String(address), "http://page").searchParams.get("made");
    if (said !== null && Number(said) !== made.now)
      return Response.json({ error: "the trace was made again", made: made.now }, { status: 409 });
    if (status !== 200) return Response.json({ error: "failed" }, { status });
    return Response.json({ schema: 1, made: made.now, event: EVENT });
  };
  return asked;
}

/**
 * What the page does with an event opened, of a list read at listed.made:
 * it asks, and each time it is told stale the list is read again, which
 * then says the trace as the server has it, and it asks once more
 * @param {{ now: number }} server
 * @param {{ made: number }} listed
 */
async function opened(server, listed) {
  let stales = 0;
  for (;;) {
    const reading = eventAt("api-1", "c-1", EVENT.i, listed.made);
    const came = await cameOf(reading, stales, () => {
      stales += 1;
      listed.made = server.now;
    });
    if (came) return { ...came, stales };
  }
}

test("an event of a trace made again since is asked once more with the made its list says then", async () => {
  const server = { now: 2 };
  const asked = serving(server);
  const came = await opened(server, { made: 1 });
  assert.deepEqual(came.answer?.event, EVENT);
  assert.equal(came.problem, null);
  assert.equal(came.stales, 1);
  assert.deepEqual(
    asked.map((address) => address.slice(address.indexOf("/events/"))),
    ["/events/776?made=1", "/events/776?made=2"],
  );
});

test("a trace made again at each ask is said to be, after a few times", async () => {
  const server = { now: 2 };
  const asked = serving(server);
  let told = 0;
  let stales = 0;
  /** @type {unknown} */
  let problem = null;
  while (problem === null) {
    const came = await cameOf(eventAt("api-1", "c-1", EVENT.i, 1), stales, () => {
      told += 1;
      stales += 1;
    });
    problem = came?.problem ?? null;
  }
  assert.ok(isStale(problem));
  assert.equal(told, 2);
  assert.equal(asked.length, 3);
});

test("what else goes wrong is said at once, its list not read again", async () => {
  serving({ now: 1 }, 500);
  let told = 0;
  const came = await cameOf(eventAt("api-1", "c-1", EVENT.i, 1), 0, () => (told += 1));
  assert.equal(came?.answer, null);
  assert.ok(came?.problem);
  assert.ok(!isStale(came?.problem));
  assert.equal(told, 0);
});

test("a reading given up on says nothing came, and tells nothing", async () => {
  serving({ now: 1 });
  const controller = new AbortController();
  controller.abort();
  let told = 0;
  const came = await cameOf(eventAt("api-1", "c-1", EVENT.i, 1, controller.signal), 0, () => {
    told += 1;
  });
  assert.equal(came, null);
  assert.equal(told, 0);
});

// The page's own scripts, as the server gives them
const SCRIPTS = new URL("../../claude_airlock/dashboard/static/assets/js/", import.meta.url);

test("every part that shows an event whole asks for it so, none by the API alone", () => {
  /** @type {Record<string, string>} */
  const asking = {};
  for (const name of readdirSync(SCRIPTS, { recursive: true })) {
    if (!String(name).endsWith(".js")) continue;
    const text = readFileSync(new URL(String(name), SCRIPTS), "utf8");
    const said = [
      text.includes("api.event(") ? "api.event" : "",
      text.includes("useWholeEvent(") ? "useWholeEvent" : "",
    ].filter(Boolean);
    if (said.length) asking[String(name)] = said.join(" ");
  }
  assert.deepEqual(asking, {
    "components/events.js": "api.event useWholeEvent",
    "views/conversation/changes.js": "useWholeEvent",
    "views/conversation/commands.js": "useWholeEvent",
  });
});

test("an answer of another trace than its list's is stale, of a list that says none it is taken", async () => {
  // A server that answers whatever it was asked with: the page itself
  // finds the answer of another trace
  globalThis.fetch = async () => Response.json({ schema: 1, made: 3, event: EVENT });
  const problem = await eventAt("api-1", "c-1", EVENT.i, 1).then(
    () => null,
    (failed) => failed,
  );
  assert.ok(isStale(problem));
  const answer = await eventAt("api-1", "c-1", EVENT.i, null);
  assert.equal(answer.made, 3);
});
