// The links of the pages (router.js): each part encoded, and none to a
// conversation no page opens. And where the reader is taken back to from
// the page that says the dashboard is locked.

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  conversationHref,
  followHash,
  goLocked,
  leaveLocked,
  link,
  route,
} from "/assets/js/router.js";

test("a conversation that opens leads to its page, its id encoded", () => {
  assert.equal(
    conversationHref("web-1", { id: "70c0f35a", opens: true }),
    "#/projects/web-1/conversations/70c0f35a",
  );
  assert.equal(
    conversationHref("web-1", { id: "a b", opens: true }),
    link.conversation("web-1", "a b"),
  );
});

test("a conversation no page opens leads nowhere", () => {
  assert.equal(conversationHref("web-1", { id: "$(sh x)", opens: false }), null);
});

// The page as the reader goes from one to another: the hash set, and the
// browser telling of it with the address there was before
const went = [];
let hashChanged = () => {};
globalThis.window = { addEventListener: (_, listener) => (hashChanged = listener) };
location.replace = (to) => went.push(to);
followHash();

function visit(hash) {
  const oldURL = `http://127.0.0.1:29480/${location.hash}`;
  location.hash = hash;
  hashChanged({ oldURL });
}

test("the locked page takes the place of the page that was refused", () => {
  visit("#/runs");
  goLocked();
  assert.deepEqual(went.splice(0), ["#/locked"]);
});

test("a reader locked out is taken back to where they were, its query with it", () => {
  visit("#/runs?q=status%3Arunning");
  visit("#/locked");
  assert.equal(route.value.name, "locked");
  leaveLocked();
  assert.deepEqual(went.splice(0), ["#/runs?q=status%3Arunning"]);
});

test("a page asked for while locked out is the one gone back to", () => {
  visit("#/runs");
  visit("#/locked");
  // The reader asks for another page, and is sent to the locked one again
  visit("#/projects/web-1");
  visit("#/locked");
  leaveLocked();
  assert.deepEqual(went.splice(0), ["#/projects/web-1"]);
});

test("a page loaded locked, or left once already, goes to the overview", () => {
  visit("#/locked");
  leaveLocked();
  leaveLocked();
  assert.deepEqual(went.splice(0), ["#/", "#/"]);
});
