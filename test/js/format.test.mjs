// How figures and texts are written (format.js): what a session wrote
// that shows nothing, or turns a line round, written out where the page
// gives it as it is.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as fmt from "/assets/js/format.js";

const EVENTS_PY = new URL("../../claude_airlock/events.py", import.meta.url);

// What the launcher's clean() drops or makes a line break of, read from
// its source: the page's set is this one, held here against it. A change
// of how events.py writes it fails here, to be followed in format.js.
function launcherUnseen() {
  const source = readFileSync(EVENTS_PY, "utf8");
  const part = (pattern, what) => {
    const found = pattern.exec(source);
    assert.ok(found, `events.py no longer writes ${what} as this test reads it`);
    return found[1];
  };
  const bidi = Array.from(
    part(/^_BIDI = "".join\(map\(chr, \[(.*)\]\)\)$/m, "_BIDI").matchAll(
      /\*range\(0x([0-9A-Fa-f]+), 0x([0-9A-Fa-f]+)\)/g,
    ),
    ([, from, to]) => `\\u{${from}}-\\u{${(parseInt(to, 16) - 1).toString(16)}}`,
  );
  assert.equal(bidi.length, 2);
  const literals = (text) => Array.from(text.matchAll(/"([^"]*)"/g), ([, inner]) => inner).join("");
  const unseen = literals(part(/^_UNSEEN = \(\n((?: +"[^"\n]*"\n)+)\)$/m, "_UNSEEN"));
  const unsafe = part(
    /^_UNSAFE = re\.compile\(\n +r"\[([^"\]]*)" \+ _BIDI \+ _UNSEEN \+ "\]"\n\)$/m,
    "_UNSAFE",
  );
  const separators = part(/^_SEPARATORS = re\.compile\("\[([^"\]]*)\]"\)$/m, "_SEPARATORS");
  // Python's \UXXXXXXXX is \u{...} here
  const set = (unsafe + bidi.join("") + unseen + separators)
    .replace(/\\U([0-9A-Fa-f]{8})/g, "\\u{$1}")
    .replace(/\\u([0-9A-Fa-f]{4})/g, "\\u{$1}");
  return new RegExp(`[${set}]`, "u");
}

const escaped = (code) =>
  fmt.unseenShown(String.fromCodePoint(code)) !== String.fromCodePoint(code);

test("what the page writes out is what the launcher's clean drops, every character of it", () => {
  const dropped = launcherUnseen();
  const differ = [];
  for (let code = 0; code <= 0x10ffff; code += 1) {
    if (dropped.test(String.fromCodePoint(code)) !== escaped(code)) differ.push(code.toString(16));
  }
  assert.deepEqual(differ, []);
  // Sanity of the reading itself: these are in, these are out
  for (const code of [0x1b, 0x7f, 0x85, 0x202e, 0x2066, 0x200b, 0xfeff, 0x2028, 0xd800, 0xe0001]) {
    assert.ok(escaped(code), code.toString(16));
  }
  for (const code of [0x09, 0x0a, 0x20, 0x41, 0xe9, 0xfe0f, 0x1f600, 0x3000]) {
    assert.ok(!escaped(code), code.toString(16));
  }
});

test("an override of direction in a value is written out, not followed", () => {
  const values = { argv: ["echo safe \u202e# ~ fr- mr ;"], exe: "/bin/\u202ehsab" };
  const shown = fmt.unseenShown(JSON.stringify(values, null, 2));
  assert.ok(shown.includes('"echo safe \\u202e# ~ fr- mr ;"'));
  assert.ok(shown.includes('"/bin/\\u202ehsab"'));
  assert.doesNotMatch(shown, /\u202e/);
});

test("JSON with its unseen characters written out is the JSON of the same values", () => {
  const values = {
    "key\u200bwith\u2066none": "a\u0000b\u001b[31m\u007f\u0085\u00ad",
    path: "src/\u202etxt.exe",
    lines: "one\u2028two\u2029three\nfour\ttab",
    tags: "\u{e0041}\u{e0042} \u{1bca0}\u{1d173}\u{13430}",
    marks: "\ufeffstart \u061c \u3164 \uffa0 \ufff9",
    kept: "café \u{1f600} ❤\ufe0f 日本",
    half: "\ud800 and \udfff",
  };
  const shown = fmt.unseenShown(JSON.stringify(values, null, 2));
  assert.deepEqual(JSON.parse(shown), values);
  // Nothing unseen is left as it was, and what shows is
  assert.equal(fmt.unseenShown(shown), shown);
  assert.ok(shown.includes("café \u{1f600} ❤\ufe0f 日本"));
  // The lines the JSON is laid out in are kept
  assert.equal(shown.split("\n").length, JSON.stringify(values, null, 2).split("\n").length);
});

test("a character past the first plane is written as its two halves, as JSON has it", () => {
  assert.equal(fmt.unseenShown("a\u{e0001}b"), "a\\udb40\\udc01b");
  assert.equal(JSON.parse(`"${fmt.unseenShown("\u{e0001}")}"`), "\u{e0001}");
});

test("a text with nothing unseen is as it was", () => {
  for (const text of ["", "plain", "tab\there\nand a line", '{\n  "a": 1\n}']) {
    assert.equal(fmt.unseenShown(text), text);
  }
});
