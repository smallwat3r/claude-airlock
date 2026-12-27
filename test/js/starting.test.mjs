// A session started from a page (components/starting.js): when its button
// is there and can be pressed, what it asks of the dashboard, and where
// the browser goes from there. The page, fetch and the address are stood
// in for.

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { found, until } from "./drawing.mjs";
import { h, render } from "preact";
import { StartButton, startSession } from "/assets/js/components/starting.js";
import { Toasts } from "/assets/js/components/toasts.js";
import { link, startedIn } from "/assets/js/router.js";
import * as store from "/assets/js/store.js";
import { startedWork } from "/assets/js/terminal/page.js";

const PROJECT = { slug: "my-proj-1a2b3c4d", name: "my proj" };
const HERE = "http://airlock.localhost:29480";
const THERE = "https://machine.tailnet.ts.net";
const globals = { fetch: globalThis.fetch, location: globalThis.location };
/** @type {{ address: string, sent: RequestInit }[]} */
let asked;
/** @type {string[]} */
let went;

/** @param {() => Response | Promise<Response>} answer */
const answers = (answer) => {
  globalThis.fetch = async (address, sent) => {
    asked.push({ address: String(address), sent: sent ?? {} });
    return answer();
  };
};

/** @param {string} starts @param {string} [terminals_at] */
const told = (starts, terminals_at = "") => {
  store.runs.value = /** @type {any} */ ({ host: { starts, terminals_at }, runs: [] });
};

const page = () => /** @type {any} */ (document.createElement("div"));

beforeEach(() => {
  asked = [];
  went = [];
  told("up");
  Object.defineProperty(globalThis, "location", {
    configurable: true,
    value: { hash: "", origin: HERE, assign: (/** @type {string} */ to) => went.push(to) },
  });
});

afterEach(() => {
  globalThis.fetch = globals.fetch;
  Object.defineProperty(globalThis, "location", { configurable: true, value: globals.location });
});

test("its button is there once turned on, and says what it waits for", () => {
  const root = page();
  const drawn = (/** @type {string} */ starts) => {
    told(starts);
    render(null, root);
    render(h(StartButton, { onStart: () => {} }), root);
    return found(root, (one) => one.localName === "button");
  };
  assert.equal(drawn("off").length, 0);
  assert.equal(root.textContent, "");
  const [down] = drawn("down");
  assert.notEqual(down?.getAttribute("disabled") ?? null, null);
  assert.match(root.textContent, /needs claude-airlock --dashboard running/);
  const [up] = drawn("up");
  assert.equal(up?.getAttribute("disabled") ?? null, null);
  assert.equal(root.textContent, "new session");
});

test("a session is asked for by its project alone, and its terminal gone to", async () => {
  answers(() => new Response('{"launcher": 4242}', { status: 201 }));
  await startSession(PROJECT);
  const [{ address, sent } = { address: "", sent: {} }] = asked;
  assert.equal(address, "/api/v1/sessions");
  assert.equal(sent.method, "POST");
  assert.equal(new Headers(sent.headers).get("Content-Type"), "application/json");
  assert.deepEqual(JSON.parse(String(sent.body)), { start: PROJECT.slug });
  assert.deepEqual(went, ["/terminal#my-proj-1a2b3c4d~4242"]);
});

test("why one is not started is said, and another can be asked for", async () => {
  const root = page();
  render(h(Toasts, null), root);
  answers(() => new Response('{"error": "refusing to run in /x"}', { status: 409 }));
  await startSession(PROJECT);
  assert.deepEqual(went, []);
  await until(() => root.textContent.includes("not started: refusing to run in /x"), "why");
  await startSession(PROJECT);
  assert.equal(asked.length, 2);
});

test("on the loopback the project is opened at the address that starts sessions, and none is", async () => {
  told("up", THERE);
  assert.equal(await startSession(PROJECT), false);
  assert.deepEqual(asked, []);
  assert.deepEqual(went, [`${THERE}/#/projects/my-proj-1a2b3c4d`]);
  // At that address itself it is started
  told("up", HERE);
  answers(() => new Response('{"launcher": 1}', { status: 201 }));
  assert.equal(await startSession(PROJECT), true);
});

test("one is started at a time", async () => {
  let done = () => {};
  answers(
    () =>
      new Promise((resolve) => {
        done = () => resolve(new Response('{"launcher": 1}', { status: 201 }));
      }),
  );
  const first = startSession(PROJECT);
  await startSession(PROJECT);
  done();
  await first;
  assert.equal(asked.length, 1);
  assert.equal(went.length, 1);
});

test("the address of a session just started says its project and its launcher", () => {
  const named = (/** @type {string} */ href) => decodeURIComponent(href.split("#")[1] ?? "");
  assert.deepEqual(startedIn(named(link.started(PROJECT.slug, 4242))), {
    slug: PROJECT.slug,
    launcher: 4242,
  });
  for (const id of ["", PROJECT.slug, `${PROJECT.slug}~claude-my-proj~1765270800000`, "a~0", "~1"])
    assert.equal(startedIn(id), null, id);
});

test("until its run is found it is said by its project", () => {
  assert.deepEqual(startedWork(PROJECT.slug), {
    project: "my-proj",
    title: "new session",
    href: "/#/projects/my-proj-1a2b3c4d",
    place: "project",
  });
});
