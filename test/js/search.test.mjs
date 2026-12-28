// Search (components/search.js): how a query is read, what the palette
// finds for it, and where the words found are marked in a text.

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  asks,
  highlighted,
  parseQuery,
  projectsOf,
  toggledQuery,
  search,
  statusWord,
} from "/assets/js/components/search.js";
import { runAsk } from "/assets/js/views/parts.js";

// A text as highlighted gives it, the marks as [brackets]
const marked = (text, words) => {
  const parts = highlighted(text, words);
  if (!Array.isArray(parts)) return parts;
  return parts
    .map((part) => (typeof part === "string" ? part : `[${part.props.children}]`))
    .join("");
};

// A session as the palette holds one
const session = (title, status) => ({
  kind: "session",
  key: `s:${title}`,
  title,
  sub: "web  claude-web",
  hay: `${title} web  claude-web`.toLowerCase(),
  project: "web",
  href: "#/runs/x",
  last: 1,
  status,
  running: status === "running",
});

const SESSIONS = [
  session("Move the build to Vite", "running"),
  session("Dark mode", "ended"),
  session("Fix the login test", "cut-short"),
  session("Plan the bucket", "unknown"),
];

const found = (text) => search(SESSIONS, text).items.map((item) => item.title);

test("a query is words, keys a page knows with their values, and a minus for the opposite", () => {
  assert.deepEqual(
    parseQuery('who:claude what:bash,read -is:call "two words" free', ["who", "what", "is"]),
    {
      terms: { who: ["claude"], what: ["bash", "read"] },
      against: { is: ["call"] },
      free: ["two words", "free"],
    },
  );
});

test("a key no page knows and a minus before a word are words", () => {
  assert.deepEqual(parseQuery("Who:claude -word", ["what"]).free, ["who:claude", "-word"]);
  assert.deepEqual(parseQuery("constructor:x __proto__:y", ["who"]), {
    terms: {},
    against: {},
    free: ["constructor:x", "__proto__:y"],
  });
});

test("a key whose value is not typed yet asks nothing", () => {
  assert.deepEqual(parseQuery("word what: -what:", ["what"]), {
    terms: {},
    against: {},
    free: ["word"],
  });
  assert.equal(toggledQuery("what:bash", "word what:", ["what"]), "what:bash word");
});

test("the values of a key are in small letters, the empty ones left out", () => {
  assert.deepEqual(parseQuery("what:Bash,,READ -what:", ["what"]).terms, {
    what: ["bash", "read"],
  });
});

test("a value in quotes is one value, its commas and its spaces with it", () => {
  assert.deepEqual(parseQuery('what:"exfil,data" -what:"a b",c what:x,y', ["what"]), {
    terms: { what: ["exfil,data", "x", "y"] },
    against: { what: ["a b"] },
    free: [",c"],
  });
});

test("a status goes by its other words, and any other word is itself", () => {
  assert.equal(statusWord("cut"), "cut-short");
  assert.equal(statusWord("short"), "cut-short");
  assert.equal(statusWord("live"), "running");
  assert.equal(statusWord("done"), "ended");
  assert.equal(statusWord("cut-short"), "cut-short");
  // What every object has is no other word for a status
  for (const word of ["constructor", "__proto__", "toString", "nothing"]) {
    assert.equal(statusWord(word), word);
  }
});

test("the palette finds the sessions of a status by any word the sessions' page takes for it", () => {
  for (const word of ["cut", "cut-short", "cutshort", "short"]) {
    assert.deepEqual(found(`status:${word}`), ["Fix the login test"], word);
  }
  for (const word of ["running", "live", "run", "up"]) {
    assert.deepEqual(found(`status:${word}`), ["Move the build to Vite"], word);
  }
  for (const word of ["ended", "done", "over"]) {
    assert.deepEqual(found(`status:${word}`), ["Dark mode"], word);
  }
  assert.deepEqual(found("status:cut,live").toSorted(), [
    "Fix the login test",
    "Move the build to Vite",
  ]);
  assert.deepEqual(found("status:nothing"), []);
});

test("the sessions' page and the palette ask for the same status of the same word", () => {
  for (const word of ["cut", "short", "live", "done", "ended", "constructor"]) {
    const asked = runAsk(`status:${word}`).status;
    assert.deepEqual(asked, [statusWord(word)]);
    assert.equal(typeof asked[0], "string");
  }
});

test("the palette finds by words, each of which must be found, the running first", () => {
  assert.deepEqual(found("the"), [
    "Move the build to Vite",
    "Fix the login test",
    "Plan the bucket",
  ]);
  assert.deepEqual(found("the login"), ["Fix the login test"]);
  assert.deepEqual(found("nowhere"), []);
});

test("a word found is marked where it is, whatever the case", () => {
  assert.equal(marked("Hello hello", ["hello"]), "[Hello] [hello]");
  assert.equal(marked("aaa", ["aa", "a"]), "[aaa]");
  assert.equal(marked("plain", ["x"]), "plain");
  assert.equal(marked("plain", []), "plain");
  assert.equal(marked(null, ["x"]), "");
});

test("a word is marked at its own letters after a letter that takes more room once small", () => {
  // The dotted capital I is two places in small letters, one in the text
  assert.equal(marked("İstanbul test", ["test"]), "İstanbul [test]");
  assert.equal(marked("İİİİ test end", ["test"]), "İİİİ [test] end");
  assert.equal(marked("İstanbul", ["stan"]), "İ[stan]bul");
  // The letter itself, found by the small letters a query is read in
  assert.equal(marked("in İstanbul", ["İst".toLowerCase()]), "in [İst]anbul");
  // Found by half of what it is in small letters: marked whole
  assert.equal(marked("İx", ["i"]), "[İ]x");
});

test("what a session wrote is marked as text, never made an element of", () => {
  const parts = highlighted("<img src=x onerror=alert(1)>", ["img"]);
  assert.equal(marked("<img src=x onerror=alert(1)>", ["img"]), "<[img] src=x onerror=alert(1)>");
  for (const part of parts) {
    if (typeof part !== "string") assert.equal(part.type, "mark");
  }
});

test("a button shows pressed while the filter asks what it does, in any order, the words aside", () => {
  const known = ["who", "what", "is", "link"];
  assert.ok(asks("link:a1 redis", "link:a1", known));
  assert.ok(asks("is:wrong who:Claude", "who:claude is:wrong", known));
  assert.ok(!asks("link:a1 is:wrong", "link:a1", known));
  assert.ok(asks("redis", "", known));
});

test("a button writes its keys over those typed, and pressed lets go of them, the words kept", () => {
  const known = ["who", "what", "is", "link"];
  assert.equal(toggledQuery("link:a2", "link:a1 redis", known), "link:a2 redis");
  assert.equal(toggledQuery("link:a1", "link:a1 redis", known), "redis");
  assert.equal(toggledQuery("link:a1", "link:a1", known), "");
  assert.equal(toggledQuery("", "is:wrong redis", known), "redis");
});

test("a project is chosen among the projects alone, by its name or its path", () => {
  /** @type {object[]} */
  const chosen = [];
  /** @param {string} kind @param {string} title @param {object} more */
  const item = (kind, title, more = {}) =>
    /** @type {any} */ ({ kind, key: title, title, sub: `/code/${title}`, hay: title, ...more });
  const items = projectsOf(
    [
      item("project", "api", { slug: "api-1a2b3c4d", href: "#/projects/api-1a2b3c4d" }),
      item("session", "fix the api", { href: "#/runs/x" }),
      item("project", "web", { slug: "web-1a2b3c4d", href: "#/projects/web-1a2b3c4d" }),
    ],
    (project) => chosen.push(project),
  );
  const { items: shown } = search(items, "api");
  assert.deepEqual(
    shown.map(({ title, href }) => [title, href]),
    [["api", undefined]],
  );
  shown[0]?.run?.();
  assert.deepEqual(chosen, [{ slug: "api-1a2b3c4d", name: "api" }]);
});
