// Tabs (components/tabs.js): the tab a page opens on, as its link names
// it, and the keys that choose pinned tabs.

import assert from "node:assert/strict";
import { test } from "node:test";
import { keyOfTab, tabAt, tabOfKey } from "/assets/js/components/tabs.js";

const TABS = [{ id: "events" }, { id: "network" }, { id: "commands" }];

test("a page opens on the tab its link names", () => {
  assert.equal(tabAt(TABS, "commands"), 2);
  assert.equal(tabAt(TABS, "events"), 0);
});

test("a link without a tab, or with one the page has not, opens on the first", () => {
  for (const named of [undefined, "", "nothing", "__proto__", "Commands"]) {
    assert.equal(tabAt(TABS, named), 0, String(named));
  }
});

test("the keys of pinned tabs run 1 to 9, then 0 for the tenth", () => {
  assert.deepEqual(
    Array.from({ length: 11 }, (_, at) => keyOfTab(at)),
    ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", null],
  );
  for (let at = 0; at < 10; at += 1) assert.equal(tabOfKey(String(keyOfTab(at))), at);
});

test("no other key chooses a tab", () => {
  for (const key of ["", "a", "-1", "10", "01", " 1", "Digit1", "length"]) {
    assert.equal(tabOfKey(key), -1, key);
  }
});
