// The dashboard's API as the page asks it (api.js): what a request is
// made of, and what its answers are taken for. fetch is stood in for.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { api, ApiError, isMissing, isStale, Locked, query, Stale } from "/assets/js/api.js";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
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
