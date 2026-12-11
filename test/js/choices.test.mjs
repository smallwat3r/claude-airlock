// How the reader's choices of how events are drawn are kept (store.js):
// as the theme is, in the browser's storage, each only where it is not
// the default, read again by the pages opened after, and for the page
// alone where the browser refuses its storage.

import assert from "node:assert/strict";
import { test } from "node:test";

// The browser's storage, as a page finds it
class Storage {
  /** @type {Map<string, string>} */
  kept = new Map();

  getItem(key) {
    return this.kept.get(key) ?? null;
  }

  setItem(key, value) {
    this.kept.set(key, String(value));
  }

  removeItem(key) {
    this.kept.delete(key);
  }
}

/**
 * The store as a page opened with the storage given loads it, a module
 * of its own each time
 * @param {string} page
 * @param {() => unknown} storage
 */
async function opened(page, storage) {
  Object.defineProperty(globalThis, "localStorage", { get: storage, configurable: true });
  return import(`/assets/js/store.js?${page}`);
}

test("the kinds are coloured unless the reader turned that off", async () => {
  const storage = new Storage();
  const store = await opened("first", () => storage);
  assert.equal(store.kindColours.value, true);
  assert.deepEqual([...storage.kept], []);

  store.switchKindColours();
  assert.equal(store.kindColours.value, false);
  assert.deepEqual([...storage.kept], [["airlock-kind-colours", "off"]]);

  store.switchKindColours();
  assert.equal(store.kindColours.value, true);
  assert.deepEqual([...storage.kept], []);
});

test("a page opened after the reader turned them off has them off", async () => {
  const storage = new Storage();
  (await opened("before", () => storage)).switchKindColours();
  const after = await opened("after", () => storage);
  assert.equal(after.kindColours.value, false);
});

test("what is kept other than off leaves them on", async () => {
  const storage = new Storage();
  storage.setItem("airlock-kind-colours", "on");
  assert.equal((await opened("other", () => storage)).kindColours.value, true);
});

test("where the browser refuses its storage the choice lasts as long as the page", async () => {
  const store = await opened("refused", () => {
    throw new Error("SecurityError");
  });
  assert.equal(store.kindColours.value, true);
  store.switchKindColours();
  assert.equal(store.kindColours.value, false);
  store.switchGaps();
  assert.equal(store.gaps.value, true);
});

test("the time since the event before is said once the reader asked for it", async () => {
  const storage = new Storage();
  const store = await opened("gaps", () => storage);
  assert.equal(store.gaps.value, false);
  assert.deepEqual([...storage.kept], []);

  store.switchGaps();
  assert.equal(store.gaps.value, true);
  assert.deepEqual([...storage.kept], [["airlock-event-gaps", "on"]]);
  assert.equal((await opened("gaps-after", () => storage)).gaps.value, true);

  store.switchGaps();
  assert.equal(store.gaps.value, false);
  assert.deepEqual([...storage.kept], []);
  assert.equal((await opened("gaps-off-after", () => storage)).gaps.value, false);
});

test("the two choices are kept apart", async () => {
  const storage = new Storage();
  const store = await opened("apart", () => storage);
  store.switchGaps();
  store.switchKindColours();
  const after = await opened("apart-after", () => storage);
  assert.deepEqual([after.gaps.value, after.kindColours.value], [true, false]);
  storage.setItem("airlock-event-gaps", "off");
  assert.equal((await opened("gaps-other", () => storage)).gaps.value, false);
});
