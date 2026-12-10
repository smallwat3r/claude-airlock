// The page of a browser without the key (views/locked.js): it asks by
// itself whether the key is there again, while it is shown, and tells
// once. The page, fetch and the timers are stood in for. And what stands
// in the place of a page that threw as it was drawn.

import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";
import { Boundary, untilUnlocked } from "/assets/js/views/locked.js";

// How long the page waits between two asks, and more than that
const EVERY = 4000;
const LONG = 60000;

const globals = { document: globalThis.document, fetch: globalThis.fetch };
let page;
let asked;
let status;
// The page remembers when it was last unlocked: each test starts long
// after the one before
let now = 1_000_000_000;

beforeEach(() => {
  now += 10 * LONG;
  mock.timers.enable({ apis: ["setInterval", "Date"], now });
  page = {
    hidden: false,
    listeners: new Set(),
    addEventListener: (_, listener) => page.listeners.add(listener),
    removeEventListener: (_, listener) => page.listeners.delete(listener),
    show(shown) {
      page.hidden = !shown;
      for (const listener of page.listeners) listener();
    },
  };
  globalThis.document = page;
  asked = 0;
  status = 401;
  globalThis.fetch = async () => {
    asked += 1;
    return new Response("{}", { status });
  };
});

afterEach(() => {
  mock.timers.reset();
  Object.assign(globalThis, globals);
});

// Past the answers of what was asked so far
const settled = () => new Promise((resolve) => setImmediate(resolve));

test("a locked page asks at once, then every few seconds, and tells once the key is there", async () => {
  let told = 0;
  const stop = untilUnlocked(() => (told += 1));
  await settled();
  assert.equal(asked, 1);
  mock.timers.tick(EVERY);
  mock.timers.tick(EVERY);
  await settled();
  assert.deepEqual([asked, told], [3, 0]);
  // The key is given again in another tab
  status = 200;
  mock.timers.tick(EVERY);
  await settled();
  assert.deepEqual([asked, told], [4, 1]);
  // Told once, and nothing more is asked
  mock.timers.tick(LONG);
  await settled();
  assert.deepEqual([asked, told], [4, 1]);
  stop();
  assert.equal(page.listeners.size, 0);
});

test("a locked page out of sight asks nothing, and asks as it is shown again", async () => {
  page.hidden = true;
  let told = 0;
  const stop = untilUnlocked(() => (told += 1));
  mock.timers.tick(LONG);
  await settled();
  assert.equal(asked, 0);
  status = 200;
  page.show(true);
  await settled();
  assert.deepEqual([asked, told], [1, 1]);
  stop();
});

test("a page locked again as soon as it was unlocked waits before it asks", async () => {
  status = 200;
  let told = 0;
  const first = untilUnlocked(() => (told += 1));
  await settled();
  assert.deepEqual([asked, told], [1, 1]);
  first();
  // Locked again at once: a server that says yes to this and no to the rest
  const stop = untilUnlocked(() => (told += 1));
  await settled();
  assert.deepEqual([asked, told], [1, 1]);
  mock.timers.tick(EVERY);
  await settled();
  assert.deepEqual([asked, told], [2, 2]);
  stop();
});

test("a locked page that went asks no more, and is told nothing of what it asked", async () => {
  status = 200;
  let told = 0;
  const stop = untilUnlocked(() => (told += 1));
  stop();
  await settled();
  mock.timers.tick(LONG);
  await settled();
  assert.equal(told, 0);
});

test("two answers that come together tell once", async () => {
  status = 200;
  let told = 0;
  const stop = untilUnlocked(() => (told += 1));
  page.show(true);
  await settled();
  assert.equal(asked, 2);
  assert.equal(told, 1);
  stop();
});

// The boundary of a page, as Preact drives it: told what was thrown, then
// asked what to draw
function thrownIn(problem) {
  const boundary = new Boundary({ children: "the page" });
  boundary.setState = (state) => Object.assign(boundary.state, state);
  assert.equal(boundary.render(), "the page");
  boundary.setState(Boundary.getDerivedStateFromError(problem));
  return boundary;
}

test("a page that throws as it is drawn is said to have failed, with what was thrown", () => {
  const problem = new Error("refused <script>");
  const shown = thrownIn(problem).render();
  assert.equal(shown.type.name, "Broken");
  assert.equal(shown.props.problem, problem);
});

test("retry draws the page that failed again", () => {
  const boundary = thrownIn(new Error("no figures"));
  boundary.render().props.retry();
  assert.equal(boundary.render(), "the page");
});
