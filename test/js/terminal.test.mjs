// The page of a running session's terminal (assets/js/terminal/): what it
// asks of the session and in which order, the lines it is told, and how
// large its characters are.

import assert from "node:assert/strict";
import { test } from "node:test";
import { linesOf, MOST_TYPED, Outbox } from "/assets/js/terminal/connection.js";
import { promptOf, sends } from "/assets/js/terminal/dock.js";
import { bytesOf, fontFor, sizeFor } from "/assets/js/terminal/screen.js";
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

test("a prompt is pasted and entered, an empty one is enter alone", () => {
  assert.deepEqual(promptOf("a\nb"), [{ type: "paste", text: "a\nb", enter: true }]);
  assert.deepEqual(promptOf(""), [ENTER]);
});

test("a command before several lines is typed, and what comes after it pasted", () => {
  assert.deepEqual(promptOf("/btw why\nthis?"), [
    keys("/btw "),
    { type: "paste", text: "why\nthis?", enter: true },
  ]);
  for (const text of ["/btw why", "/home/me/a.py is\nlong", "a /btw b\nc"]) {
    assert.deepEqual(promptOf(text), [{ type: "paste", text, enter: true }]);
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
