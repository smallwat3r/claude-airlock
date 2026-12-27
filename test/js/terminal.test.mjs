// The page of a running session's terminal (assets/js/terminal/): what it
// asks of the session and in which order, the lines it is told, and how
// large its characters are.

import assert from "node:assert/strict";
import { test } from "node:test";
import { linesOf, MOST_TYPED, Outbox } from "/assets/js/terminal/connection.js";
import { handedOn, sends, writes } from "/assets/js/terminal/dock.js";
import { givePrompt, isWritten, pastesOf } from "/assets/js/terminal/prompt.js";
import { bytesOf, fontFor, scrollsBy, sizeFor } from "/assets/js/terminal/screen.js";
import { followSwipes, glided } from "/assets/js/terminal/swipe.js";

/** @import { TerminalAsked } from "../../claude_airlock/dashboard/static/assets/js/types" */

/**
 * @param {string} text
 * @returns {TerminalAsked}
 */
const keys = (text) => ({ type: "keys", text });
/** @type {TerminalAsked} */
const ENTER = { type: "key", key: "Enter" };

/** What was posted, each held until it is let go of */
function heldPost() {
  /** @type {{ asked: TerminalAsked, done: () => void, fail: (why: Error) => void }[]} */
  const posted = [];
  /** @param {TerminalAsked} asked */
  const post = (asked) =>
    /** @type {Promise<void>} */ (
      new Promise((resolve, reject) => {
        posted.push({ asked, done: resolve, fail: reject });
      })
    );
  return { posted, post };
}

const settled = () => new Promise((resolve) => setImmediate(resolve));

test("what is typed while a request is on its way goes together, in order, with the next", async () => {
  const { posted, post } = heldPost();
  const outbox = new Outbox(post);
  const sent = [keys("a"), keys("b"), keys("c"), ENTER, keys("d")].map((one) => outbox.send(one));
  assert.deepEqual(
    posted.map(({ asked }) => asked),
    [keys("a")],
  );
  for (let at = 0; at < 4; at += 1) {
    posted[at]?.done();
    await settled();
  }
  await Promise.all(sent);
  assert.deepEqual(
    posted.map(({ asked }) => asked),
    [keys("a"), keys("bc"), ENTER, keys("d")],
  );
});

test("no more is typed in one request than the session takes", async () => {
  const { posted, post } = heldPost();
  const outbox = new Outbox(post);
  outbox.send(keys("a"));
  outbox.send(keys("b".repeat(MOST_TYPED)));
  outbox.send(keys("c"));
  posted[0]?.done();
  await settled();
  assert.deepEqual(posted[1]?.asked, keys("b".repeat(MOST_TYPED)));
  posted[1]?.done();
  await settled();
  assert.deepEqual(posted[2]?.asked, keys("c"));
});

test("what waits behind a request that was not sent is not sent either, and what comes after is", async () => {
  const { posted, post } = heldPost();
  const outbox = new Outbox(post);
  const sent = [keys("rm "), ENTER].map((one) => outbox.send(one));
  posted[0]?.fail(new Error("gone"));
  const ended = await Promise.allSettled(sent);
  assert.deepEqual(
    ended.map(({ status }) => status),
    ["rejected", "rejected"],
  );
  assert.equal(posted.length, 1);
  const next = outbox.send(keys("ls"));
  posted[1]?.done();
  await next;
});

test("the lines of a stream are read whole however it comes, a character cut in two too", async () => {
  const bytes = new TextEncoder().encode('{"over":"é"}\n\n{"out":""}\nhalf');
  const body = new ReadableStream({
    start(stream) {
      for (const byte of bytes) stream.enqueue(Uint8Array.of(byte));
      stream.close();
    },
  });
  const lines = [];
  for await (const line of linesOf(body)) lines.push(line);
  assert.deepEqual(lines, ['{"over":"é"}', "", '{"out":""}']);
});

test("the bytes a session wrote are read as they were", () => {
  assert.deepEqual([...bytesOf("AP+AGw==")], [0, 255, 128, 27]);
  assert.deepEqual([...bytesOf("")], []);
});

test("enter sends what is in the box, not with shift nor at the end of a composed word", () => {
  const enter = { key: "Enter", shiftKey: false, isComposing: false };
  assert.equal(sends(enter), true);
  assert.equal(sends({ ...enter, shiftKey: true }), false);
  assert.equal(sends({ ...enter, isComposing: true }), false);
  assert.equal(sends({ ...enter, key: "a" }), false);
});

/** A key pressed alone */
const pressed = (/** @type {string} */ key) => ({
  key,
  shiftKey: false,
  ctrlKey: false,
  altKey: false,
  metaKey: false,
  isComposing: false,
});

test("an empty box hands on the keys that answer a question or stop it, none once it is written in", () => {
  const interrupt = { ...pressed("c"), ctrlKey: true };
  assert.equal(handedOn(pressed("Escape"), ""), "Escape");
  assert.equal(handedOn(pressed("ArrowUp"), ""), "Up");
  assert.equal(handedOn(interrupt, ""), "C-c");
  for (const event of [pressed("Escape"), pressed("ArrowUp"), interrupt]) {
    assert.equal(handedOn(event, "a"), null);
  }
  // Tab leaves the box, and the rest is the browser's
  for (const event of [
    pressed("Tab"),
    pressed("c"),
    pressed("toString"),
    { ...pressed("v"), ctrlKey: true },
    { ...pressed("c"), metaKey: true },
    { ...pressed("ArrowLeft"), altKey: true },
    { ...pressed("Escape"), isComposing: true },
  ]) {
    assert.equal(handedOn(event, ""), null);
  }
});

test("over the terminal what writes or pastes goes to the box, and a page up or down scrolls it", () => {
  assert.equal(writes(pressed("a")), true);
  assert.equal(writes({ ...pressed("v"), ctrlKey: true }), true);
  assert.equal(writes({ ...pressed("c"), metaKey: true }), false);
  for (const key of ["Tab", "Enter", "Shift", "PageUp"]) assert.equal(writes(pressed(key)), false);
  assert.equal(scrollsBy({ key: "PageUp", shiftKey: true }), true);
  assert.equal(scrollsBy({ key: "PageUp", shiftKey: false }), false);
  assert.equal(scrollsBy({ key: "Tab", shiftKey: true }), false);
});

/** A cursor at the end of what is shown */
const cursorAfter = (/** @type {string} */ before) => ({
  row: before.split("\n").length - 1,
  column: before.length - before.lastIndexOf("\n") - 1,
  before,
});

/**
 * A session, and what it was asked. shows: what its screen has before the
 * cursor once it was asked something, the same as ever for a question.
 * @param {(asked: TerminalAsked, before: string) => string} shows
 */
function session(shows) {
  let before = "> ";
  /** @type {TerminalAsked[]} */
  const asked = [];
  return {
    asked,
    ask: async (/** @type {TerminalAsked} */ one) => {
      asked.push(one);
      before = shows(one, before);
      return true;
    },
    cursor: () => cursorAfter(before),
    pause: async () => {},
  };
}
/** What a prompt shows of what it is asked */
const atPrompt = (/** @type {TerminalAsked} */ asked, /** @type {string} */ before) =>
  "text" in asked ? before + asked.text.replaceAll("\n", "\n  ") : before;
const atQuestion = (/** @type {TerminalAsked} */ _, /** @type {string} */ before) => before;
/** @returns {TerminalAsked} */
const paste = (/** @type {string} */ text) => ({ type: "paste", text });

test("a prompt is pasted, and entered once the session shows it", async () => {
  const given = session(atPrompt);
  assert.equal(await givePrompt("fix\nthis", given), "given");
  assert.deepEqual(given.asked, [paste("fix\nthis"), ENTER]);
});

test("what a question does not take is not entered: that would accept what it offers", async () => {
  const given = session(atQuestion);
  assert.equal(await givePrompt("no", given), "unseen");
  assert.deepEqual(given.asked, [paste("no")]);
});

test("a character alone is typed: the choice of a question, or a prompt that is entered", async () => {
  const question = session(atQuestion);
  assert.equal(await givePrompt("2", question), "given");
  assert.deepEqual(question.asked, [keys("2")]);
  const prompt = session(atPrompt);
  assert.equal(await givePrompt("y", prompt), "given");
  assert.deepEqual(prompt.asked, [keys("y"), ENTER]);
});

test("an empty box is enter alone, and what is not sent is not entered", async () => {
  const given = session(atPrompt);
  assert.equal(await givePrompt("", given), "given");
  assert.deepEqual(given.asked, [ENTER]);
  assert.equal(await givePrompt("fix", { ...given, ask: async () => false }), "unsent");
});

test("a text is written where the cursor went to its end, or to what stands for it", () => {
  const was = cursorAfter("> ");
  const long = "word ".repeat(9);
  assert.equal(isWritten(long, was, cursorAfter("> word word word\n  word word")), true);
  assert.equal(isWritten("a\nb\n", was, cursorAfter("> [Pasted text #1 +2 lines]")), true);
  assert.equal(isWritten("/a.png", was, cursorAfter("> [Image #2]")), true);
  assert.equal(isWritten("no", was, cursorAfter("> n")), false);
  // On the screen already, by a cursor that did not move
  const menu = cursorAfter("say no\n  ");
  assert.equal(isWritten("no", menu, menu), false);
});

test("a command before several lines is pasted ahead of them", () => {
  assert.deepEqual(pastesOf("/btw why\nthis?"), ["/btw ", "why\nthis?"]);
  for (const text of ["/btw why", "/home/me/a.py is\nlong", "a /btw b\nc"]) {
    assert.deepEqual(pastesOf(text), [text]);
  }
});

test("the characters are as large as lets the whole terminal show, within bounds", () => {
  const cell = { width: 8, height: 16 };
  const size = { columns: 100, rows: 50 };
  const filled = fontFor({ width: 800, height: 800 }, cell, size);
  assert.equal(fontFor({ width: 400, height: 800 }, cell, size), filled / 2);
  assert.equal(fontFor({ width: 800, height: 400 }, cell, size), filled / 2);
  const most = fontFor({ width: 5000, height: 5000 }, cell, size);
  assert.ok(most > filled);
  assert.equal(fontFor({ width: 9000, height: 9000 }, cell, size), most);
  const least = fontFor({ width: 1, height: 1 }, cell, size);
  assert.ok(least > 0 && least < filled / 2);
  assert.deepEqual(sizeFor({ width: 807, height: 815 }, cell), [100, 50]);
});

test("a swipe goes on slower and slower, and ends", () => {
  let speed = 2;
  let far = 0;
  let frames = 0;
  while (speed) {
    const next = glided(speed, 16);
    assert.ok(next.speed < speed);
    assert.ok(next.moved > 0 && next.moved < speed * 16);
    ({ speed } = next);
    far += next.moved;
    frames += 1;
    assert.ok(frames < 1000);
  }
  assert.ok(far > 100);
  assert.deepEqual(glided(-2, 16).moved, -glided(2, 16).moved);
});

/** @param {string} type @param {object} more */
const pointer = (type, more) =>
  Object.assign(new Event(type), { pointerType: "touch", pointerId: 1, clientY: 0, ...more });

test("one finger scrolls by as much as it moves, a mouse and two fingers do not", () => {
  globalThis.cancelAnimationFrame ??= () => {};
  const box = /** @type {HTMLElement} */ (/** @type {unknown} */ (new EventTarget()));
  /** @type {number[]} */
  const moved = [];
  const stop = followSwipes(box, (pixels) => moved.push(pixels));
  box.dispatchEvent(pointer("pointerdown", { clientY: 100 }));
  box.dispatchEvent(pointer("pointermove", { clientY: 130 }));
  box.dispatchEvent(pointer("pointermove", { clientY: 120 }));
  box.dispatchEvent(pointer("pointerdown", { pointerId: 2, clientY: 300 }));
  box.dispatchEvent(pointer("pointermove", { clientY: 200 }));
  box.dispatchEvent(pointer("pointerdown", { pointerId: 3, pointerType: "mouse" }));
  box.dispatchEvent(pointer("pointermove", { pointerId: 3, clientY: 50 }));
  assert.deepEqual(moved, [30, -10]);
  stop();
  box.dispatchEvent(pointer("pointerdown", { clientY: 100 }));
  box.dispatchEvent(pointer("pointermove", { clientY: 130 }));
  assert.equal(moved.length, 2);
});
