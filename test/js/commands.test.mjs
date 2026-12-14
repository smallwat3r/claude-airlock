// The programs a conversation's sandbox started (views/conversation/
// commands.js): the word of the filter a click on a program writes,
// which asks the API for that program's commands, and none for a name
// the filter cannot read back. A program's name is the session's.

import assert from "node:assert/strict";
import { test } from "node:test";
import { commandsAsked, programWord } from "/assets/js/views/conversation/commands.js";

test("a program's word asks for that program whole, in quotes where it holds a space or a comma", () => {
  const words = {
    node: "program:node",
    "my tool": 'program:"my tool"',
    "a,b": 'program:"a,b"',
    "tab\there": 'program:"tab\there"',
    Node: "program:Node",
    "-x": "program:-x",
    "a:b": "program:a:b",
    // A quote within a name of no space is read as a part of it
    'a"b': 'program:a"b',
    'x"': 'program:x"',
  };
  for (const [name, word] of Object.entries(words)) {
    assert.equal(programWord(name), word, name);
    assert.deepEqual(commandsAsked(word).program, [name.toLowerCase()], name);
  }
});

test("a name the filter cannot read back whole is no word, not one that asks for another", () => {
  for (const name of ['say "hi"', '"quoted"', '"a"b', 'a b"', 'x,"y', ""]) {
    assert.equal(programWord(name), null, name);
  }
});
