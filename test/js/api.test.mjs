// The dashboard's API as the page asks it (api.js): what a request is
// made of, and what its answers are taken for. fetch is stood in for.

import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import { api, ApiError, isMissing, isStale, Locked, query, Stale } from "/assets/js/api.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
  mock.timers.reset();
});

// Every request answered the same, the addresses asked for kept
function answering(status, body, headers = {}) {
  const asked = [];
  globalThis.fetch = async (address) => {
    asked.push(String(address));
    return new Response(body === undefined ? "not json" : JSON.stringify(body), {
      status,
      headers,
    });
  };
  return asked;
}

const failure = (work) =>
  work.then(
    () => assert.fail("it was answered"),
    (problem) => problem,
  );

test("a list of a query is its name once for each value, a value with a comma whole", () => {
  assert.equal(query({ what: ["bash", "exfil,data"] }), "?what=bash&what=exfil%2Cdata");
  assert.equal(
    query({ q: ["two words"], offset: 0, limit: 200 }),
    "?q=two+words&offset=0&limit=200",
  );
});

test("what is empty, false or not known is left out of a query", () => {
  assert.equal(query({ who: [], call: "", wrong: null, made: undefined, live: false }), "");
  assert.equal(query({ call: "0", offset: 0 }), "?call=0&offset=0");
});

test("an event is asked for with the made of the list its place is of", async () => {
  const asked = answering(200, { schema: 1, made: 1796944209.7019358, event: {}, kept: true });
  await api.event("web-1", "70c0f35a", 12, 1796944209.7019358);
  assert.deepEqual(asked, [
    "/api/v1/projects/web-1/conversations/70c0f35a/events/12?made=1796944209.7019358",
  ]);
});

test("what a route is named by is encoded, whatever a session named it", async () => {
  const asked = answering(200, { schema: 1 });
  await api.trace("web 1", "../../meta?x=#y");
  assert.deepEqual(asked, ["/api/v1/projects/web%201/conversations/..%2F..%2Fmeta%3Fx%3D%23y"]);
});

test("a 409 says the trace was made again, in the server's words", async () => {
  answering(409, { error: "the trace was made again", made: 2 });
  const problem = await failure(api.event("web-1", "70c0f35a", 12, 1));
  assert.ok(isStale(problem));
  assert.equal(problem.message, "the trace was made again");
  assert.ok(isStale(new Stale()));
  assert.ok(!isStale(new ApiError(404, "no such event")));
  assert.ok(!isStale(new Locked()));
});

test("a 401 is the page locked, a 404 what is missing, anything else said as it is", async () => {
  answering(401, { error: "no key" });
  assert.ok((await failure(api.meta())) instanceof Locked);
  answering(404, { error: "no such conversation" });
  assert.ok(isMissing(await failure(api.meta())));
  answering(500, undefined);
  const problem = await failure(api.meta());
  assert.equal(problem.status, 500);
  assert.equal(problem.message, "The dashboard answered 500");
});

test("an answer that is no JSON is a failure, not an answer", async () => {
  answering(200, undefined);
  const problem = await failure(api.meta());
  assert.ok(problem instanceof ApiError);
});

test("a dashboard that does not answer says so", async () => {
  globalThis.fetch = async () => {
    throw new TypeError("fetch failed");
  };
  const problem = await failure(api.meta());
  assert.equal(problem.status, 0);
});

// The answers of a conversation whose trace is being read: each request
// answered by the next of them, the last one for good
function answeringInTurn(...answers) {
  mock.timers.enable({ apis: ["setTimeout"] });
  const asked = [];
  globalThis.fetch = async (address, { signal }) => {
    signal?.throwIfAborted();
    asked.push(String(address));
    const [status, body, headers = {}] = answers[Math.min(asked.length, answers.length) - 1];
    return new Response(JSON.stringify(body), { status, headers });
  };
  return asked;
}

const READING = [
  503,
  { error: "the conversation is being read", reading: true },
  { "Retry-After": "2" },
];
// Past what a request does between two waits
const settled = () => new Promise((resolve) => setImmediate(resolve));

// What became of a request, without waiting for it
function following(work) {
  const state = { answer: undefined, problem: undefined };
  work.then(
    (answer) => (state.answer = answer),
    (problem) => (state.problem = problem),
  );
  return state;
}

test("a trace still being read is asked for again after the wait its answer names", async () => {
  const asked = answeringInTurn(READING, READING, [200, { schema: 1, trace: {} }]);
  const state = following(api.trace("web-1", "70c0f35a"));
  await settled();
  assert.equal(asked.length, 1);
  // Not before the wait is over
  mock.timers.tick(1999);
  await settled();
  assert.equal(asked.length, 1);
  mock.timers.tick(1);
  await settled();
  assert.equal(asked.length, 2);
  mock.timers.tick(2000);
  await settled();
  assert.deepEqual(state.answer, { schema: 1, trace: {} });
  assert.equal(new Set(asked).size, 1);
});

test("a trace read for too long is said so, in the server's words, to be tried again", async () => {
  const asked = answeringInTurn(READING);
  const state = following(api.events("web-1", "70c0f35a", { limit: 200 }));
  for (let waits = 0; waits < 40 && !state.problem; waits += 1) {
    await settled();
    mock.timers.tick(2000);
  }
  assert.ok(state.problem instanceof ApiError);
  assert.equal(state.problem.status, 503);
  assert.equal(state.problem.message, "the conversation is being read");
  // The first and twelve more
  assert.equal(asked.length, 13);
});

test("a 503 that does not say it is reading is a failure at once", async () => {
  const asked = answeringInTurn([
    503,
    { error: "too many pages are open" },
    { "Retry-After": "2" },
  ]);
  const problem = await failure(api.meta());
  assert.equal(problem.message, "too many pages are open");
  assert.equal(asked.length, 1);
  // Nor a 500 that says it is
  mock.timers.reset();
  answeringInTurn([500, { error: "it failed", reading: true }]);
  assert.equal((await failure(api.meta())).status, 500);
});

test("a page that goes while its trace is read asks no more", async () => {
  const asked = answeringInTurn(READING);
  const controller = new AbortController();
  const state = following(api.trace("web-1", "70c0f35a", controller.signal));
  await settled();
  controller.abort();
  await settled();
  assert.equal(state.problem?.name, "AbortError");
  mock.timers.tick(60000);
  await settled();
  assert.equal(asked.length, 1);
});

test("the wait an answer names is kept within bounds, whatever it says", async () => {
  for (const [named, least, most] of [
    ["0", 2000, 2000],
    ["soon", 2000, 2000],
    ["-5", 2000, 2000],
    ["0.001", 1000, 1000],
    ["86400", 30000, 30000],
    ["Wed, 21 Oct 2026 07:28:00 GMT", 2000, 2000],
  ]) {
    const reading = [503, { error: "being read", reading: true }, { "Retry-After": named }];
    const asked = answeringInTurn(reading, [200, { schema: 1 }]);
    const state = following(api.trace("web-1", "70c0f35a"));
    await settled();
    mock.timers.tick(least - 1);
    await settled();
    assert.equal(asked.length, 1, `Retry-After: ${named}, asked again too soon`);
    mock.timers.tick(most - least + 1);
    await settled();
    assert.deepEqual(state.answer, { schema: 1 }, `Retry-After: ${named}`);
    mock.timers.reset();
  }
});
