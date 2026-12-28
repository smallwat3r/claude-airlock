// The input of a page's filter (components/filter.js): what completes the
// word being typed, and what of a query its page does not know.

import assert from "node:assert/strict";
import { test } from "node:test";
import { completions, oneOf, unknownIn } from "/assets/js/components/filter.js";
import { RUN_SYNTAX } from "/assets/js/views/parts.js";

const SYNTAX = {
  is: oneOf(["failed", "flagged", "denied"], ["wrong"]),
  program: { says: "a name", values: ["node", "npm", "my tool"] },
  port: { says: "a number" },
};

/** @param {string} text */
const labels = (text) => completions(text, SYNTAX).map(({ label }) => label);
/** @param {string} text */
const written = (text) => completions(text, SYNTAX).map((one) => one.text);

test("an empty query offers every key, with what each takes", () => {
  assert.deepEqual(
    completions("", SYNTAX).map(({ label, hint }) => [label, hint]),
    [
      ["is:", "failed, flagged, denied"],
      ["program:", "a name"],
      ["port:", "a number"],
    ],
  );
});

test("nothing is offered between two words", () => {
  assert.deepEqual(labels("is:failed "), []);
  assert.deepEqual(labels("words "), []);
});

test("a word begun offers the keys it starts, what is before it kept", () => {
  assert.deepEqual(written("words p"), ["words program:", "words port:"]);
  assert.deepEqual(written("-I"), ["-is:"]);
  assert.deepEqual(labels("words"), []);
});

test("a key offers its values, after those it lists, a minus kept", () => {
  assert.deepEqual(labels("is:"), ["is:failed", "is:flagged", "is:denied"]);
  assert.deepEqual(written("x -is:denied,f"), ["x -is:denied,failed ", "x -is:denied,flagged "]);
  assert.deepEqual(written("program:my"), ['program:"my tool" ']);
  assert.deepEqual(labels("port:4"), []);
});

test("a value typed whole, a key of no page and words in quotes offer nothing", () => {
  for (const text of ["is:failed", "constructor:", "http://x", '"i', 'program:"my t'])
    assert.deepEqual(labels(text), [], text);
});

test("a value its key does not take is said, with those it does", () => {
  assert.deepEqual(unknownIn("is:worng -is:nothing words", SYNTAX), [
    "is:worng is not known, is: takes failed, flagged, denied",
    "is:nothing is not known, is: takes failed, flagged, denied",
  ]);
  assert.deepEqual(unknownIn("is:failed,wrong program:any port:x is: other:word", SYNTAX), []);
});

test("the filter of the sessions knows its statuses by their other words, and the times", () => {
  assert.deepEqual(
    unknownIn("status:live,cut-short net:open since:3d since:today", RUN_SYNTAX),
    [],
  );
  assert.deepEqual(unknownIn("since:yesterday", RUN_SYNTAX), [
    "since:yesterday is not known, since: takes 30m, 2h, 3d, 1w, today or a day, as 2026-12-01",
  ]);
});
