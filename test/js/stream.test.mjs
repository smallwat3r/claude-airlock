// The stream of what the running sessions do (api.js): open while its
// page is shown and no longer, and what it does once the server closed
// it. EventSource, fetch and the page are stood in for.

import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";
import { openWhileShown, Stream } from "/assets/js/api.js";

// A page as far as its being shown goes
class Page {
  hidden = false;
  listeners = [];

  addEventListener(kind, listener) {
    assert.equal(kind, "visibilitychange");
    this.listeners.push(listener);
  }

  show(shown) {
    this.hidden = !shown;
    for (const listener of this.listeners) listener();
  }
}

// A stream that notes what was asked of it
const noting = () => {
  const did = [];
  return { did, open: () => did.push("open"), close: () => did.push("close") };
};

test("a page that is shown opens its stream, one that is not waits to be", () => {
  const shown = new Page();
  const stream = noting();
  openWhileShown(stream, () => assert.fail("nothing was missed"), shown);
  assert.deepEqual(stream.did, ["open"]);

  const hidden = new Page();
  hidden.hidden = true;
  const later = noting();
  openWhileShown(later, () => assert.fail("nothing was followed yet"), hidden);
  assert.deepEqual(later.did, []);
  hidden.show(true);
  assert.deepEqual(later.did, ["open"]);
});

test("a page out of sight lets go of its stream, and opens it again once shown", () => {
  const page = new Page();
  const stream = noting();
  const missed = [];
  const before = Date.now() / 1000;
  openWhileShown(stream, (since) => missed.push(since), page);
  page.show(false);
  assert.deepEqual(stream.did, ["open", "close"]);
  assert.deepEqual(missed, []);
  page.show(true);
  assert.deepEqual(stream.did, ["open", "close", "open"]);
  // Told once, with when it stopped following
  assert.equal(missed.length, 1);
  assert.ok(missed[0] >= before && missed[0] <= Date.now() / 1000);
});

test("when a page stopped following is told by the clock it is given", () => {
  const page = new Page();
  const missed = [];
  openWhileShown(
    noting(),
    (since) => missed.push(since),
    page,
    () => 1234.5,
  );
  page.show(false);
  page.show(true);
  assert.deepEqual(missed, [1234.5]);
});

test("a change that changes nothing asks nothing of the stream", () => {
  const page = new Page();
  const stream = noting();
  openWhileShown(stream, () => {}, page);
  page.show(true);
  page.show(false);
  page.show(false);
  assert.deepEqual(stream.did, ["open", "close"]);
});

// What stands in for the browser's EventSource: those made, and what
// each was told to listen for
class Source {
  static CLOSED = 2;
  static made = [];
  readyState = 0;
  listeners = new Map();
  closed = false;

  constructor(address) {
    this.address = address;
    Source.made.push(this);
  }

  addEventListener(kind, listener) {
    this.listeners.set(kind, listener);
  }

  close() {
    this.closed = true;
  }

  // The server closed it for good, as with a 401 or a 503
  refuse() {
    this.readyState = Source.CLOSED;
    return this.listeners.get("error")();
  }
}

const globals = { EventSource: globalThis.EventSource, fetch: globalThis.fetch };

beforeEach(() => {
  Source.made = [];
  globalThis.EventSource = Source;
  mock.timers.enable({ apis: ["setTimeout"] });
});

afterEach(() => {
  mock.timers.reset();
  Object.assign(globalThis, globals);
});

// The stream with what it said of its connection, and /meta answered
// with a status once told to
function opened() {
  const said = [];
  const stream = new Stream({
    onRuns: (payload) => said.push(["runs", payload]),
    onActivity: () => {},
    onNote: () => {},
    onConnection: (state) => said.push(state),
  });
  let answer = () => {};
  globalThis.fetch = () =>
    new Promise((resolve) => {
      answer = (status) => resolve(new Response("{}", { status }));
    });
  stream.open();
  return { stream, said, answer: (status) => answer(status) };
}

// Past every wait of the stream for an answer
const settled = () => new Promise((resolve) => setImmediate(resolve));

test("a stream the server closed opens again after a while, unless the page is locked", async () => {
  const { said, answer } = opened();
  const refused = Source.made[0].refuse();
  answer(200);
  await refused;
  assert.deepEqual(said, ["connecting", "closed"]);
  assert.equal(Source.made.length, 1);
  mock.timers.tick(5000);
  assert.equal(Source.made.length, 2);

  const locked = Source.made[1].refuse();
  await settled();
  answer(401);
  await locked;
  assert.equal(said.at(-1), "locked");
  mock.timers.tick(60000);
  assert.equal(Source.made.length, 2);
});

test("a stream let go of while it asks why it closed stays closed, and says nothing more", async () => {
  const { stream, said, answer } = opened();
  const refused = Source.made[0].refuse();
  // The page goes out of sight before the answer comes
  stream.close();
  answer(200);
  await refused;
  mock.timers.tick(60000);
  assert.equal(Source.made.length, 1);
  assert.deepEqual(said, ["connecting", "closed"]);

  // The same when the answer is that the page is locked
  stream.open();
  const again = Source.made[1].refuse();
  stream.close();
  await settled();
  answer(401);
  await again;
  assert.notEqual(said.at(-1), "locked");
});

test("what the stream tells is given as it was parsed, what is no JSON dropped", () => {
  const { said } = opened();
  const runs = Source.made[0].listeners.get("runs");
  runs({ data: '{"runs": []}' });
  runs({ data: "<script>" });
  assert.deepEqual(said, ["connecting", ["runs", { runs: [] }]]);
});
