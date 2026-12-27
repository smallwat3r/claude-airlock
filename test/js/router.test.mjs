// The links of the pages (router.js): each part encoded, and none to a
// conversation no page opens. Where the reader is taken back to from the
// page that says the dashboard is locked, and what an address keeps of a
// page: its query, the tab chosen on it and the page of each of its lists.

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  conversationHref,
  currentFile,
  currentPage,
  currentTab,
  followHash,
  goLocked,
  keepPage,
  keepQuery,
  pushFile,
  pushQuery,
  keepTab,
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

test("a link into a conversation's events opens its page on them, with a query where given", () => {
  assert.equal(link.events("web-1", "a b"), "#/projects/web-1/conversations/a%20b?tab=events");
  assert.equal(
    link.events("web-1", "c", "is:call is:wrong"),
    link.conversation("web-1", "c", "is:call is:wrong", "events"),
  );
});

test("the code of a project opens on a file, at a line of it", () => {
  assert.equal(link.projectCode("web-1"), "#/projects/web-1/code");
  assert.equal(
    link.projectCode("web-1", "a b/c&d.py"),
    "#/projects/web-1/code?file=a+b%2Fc%26d.py",
  );
  assert.equal(link.projectCode("web-1", "a.py", 12), "#/projects/web-1/code?file=a.py&line=12");
  location.hash = link.projectCode("web-1", "a b/c&d.py", 12);
  assert.deepEqual(currentFile(), { file: "a b/c&d.py", line: 12 });
  location.hash = "#/projects/web-1/code?file=a.py&line=-1";
  assert.deepEqual(currentFile(), { file: "a.py", line: null });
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

// The address as the page rewrites it without going anywhere, and the
// entries it keeps for Back
/** @type {string[]} */
const entries = [];
globalThis.history = {
  state: null,
  replaceState: (_state, _title, next) => (location.hash = next),
  pushState: (_state, _title, next) => {
    entries.push(next);
    location.hash = next;
  },
};

test("a link says the query of its page and the tab chosen on it", () => {
  visit("#/projects/web-1/conversations/70c0f35a?q=who%3Aclaude&tab=commands");
  assert.equal(route.value.name, "conversation");
  assert.equal(route.value.q, "who:claude");
  assert.equal(route.value.tab, "commands");
  assert.equal(currentTab(), "commands");
  visit("#/runs");
  assert.equal(route.value.tab, "");
});

test("a tab chosen is kept in the address with the query, and a query typed with the tab", () => {
  visit("#/projects/web-1/conversations/70c0f35a?q=who%3Aclaude");
  keepTab("files");
  assert.equal(location.hash, "#/projects/web-1/conversations/70c0f35a?q=who%3Aclaude&tab=files");
  keepQuery("is:wrong");
  assert.equal(location.hash, "#/projects/web-1/conversations/70c0f35a?q=is%3Awrong&tab=files");
  keepQuery("");
  assert.equal(location.hash, "#/projects/web-1/conversations/70c0f35a?tab=files");
  // The first tab is the one a link without a tab opens on
  keepTab("");
  assert.equal(location.hash, "#/projects/web-1/conversations/70c0f35a");
});

test("a query that takes the reader elsewhere keeps the page as it was for Back", () => {
  visit("#/projects/web-1/conversations/70c0f35a?q=is%3Awrong&tab=events");
  pushQuery("near:78");
  assert.deepEqual(entries.splice(0), [
    "#/projects/web-1/conversations/70c0f35a?q=near%3A78&tab=events",
  ]);
  assert.equal(location.hash, "#/projects/web-1/conversations/70c0f35a?q=near%3A78&tab=events");
  // Kept as it is typed after, the query it has already is no other place
  keepQuery("near:78");
  pushQuery("near:78 ");
  assert.deepEqual(entries, []);
});

test("the page of a list is kept in the address under its name, with the rest", () => {
  visit("#/projects/web-1?q=status%3Arunning");
  assert.equal(currentPage("sessions-page"), 1);
  keepPage("sessions-page", 3);
  keepPage("conversations-page", 2);
  assert.equal(
    location.hash,
    "#/projects/web-1?q=status%3Arunning&sessions-page=3&conversations-page=2",
  );
  assert.equal(currentPage("sessions-page"), 3);
  assert.equal(currentPage("conversations-page"), 2);
  // A query typed keeps the pages, which the lists turn back to their first
  keepQuery("is:wrong");
  assert.equal(currentPage("sessions-page"), 3);
  // Their first is the page a link without one opens on
  keepPage("sessions-page", 1);
  keepPage("conversations-page", 1);
  assert.equal(location.hash, "#/projects/web-1?q=is%3Awrong");
  assert.deepEqual(entries, []);
});

test("a page of a link that is no page is the first", () => {
  for (const said of ["0", "-2", "2.5", "x", "", "1e3", "9999999", "03"]) {
    visit(`#/network?page=${said}`);
    assert.equal(currentPage("page"), 1, said);
  }
  visit("#/network?page=12");
  assert.equal(currentPage("page"), 12);
});

test("a tab of a link is cut to what a name of one can be", () => {
  visit(`#/runs/x?tab=${"t".repeat(500)}`);
  assert.equal(route.value.tab.length, 40);
});

test("a file chosen is a place of its own in the history, at no line", () => {
  const pushed = [];
  globalThis.history = { state: null, pushState: (_state, _title, to) => pushed.push(to) };
  location.hash = "#/projects/web-1/code?file=a.py&line=3";
  pushFile("src/b.py");
  assert.deepEqual(pushed, ["#/projects/web-1/code?file=src%2Fb.py"]);
});
