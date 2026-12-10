// Tabs (components/tabs.js): the tab a page opens on, as its link names
// it.

import assert from "node:assert/strict";
import { test } from "node:test";
import { tabAt } from "/assets/js/components/tabs.js";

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
