// Following a conversation (follow.js): when its trace is read again as
// the stream tells of more of it, and as the server says when the next
// is made. The clock and the page are stood in for.

import assert from "node:assert/strict";
import { test } from "node:test";
import { Follow, FOLLOW_GAP_MS } from "/assets/js/follow.js";

// The time as a test moves it, and what waits on it
class Clock {
  time = 0;
  timers = [];
  out = false;
  now = () => this.time;
  after = (work, ms) => {
    const timer = { at: this.time + ms, work };
    this.timers.push(timer);
    return timer;
  };
  cancel = (timer) => {
    this.timers = this.timers.filter((one) => one !== timer);
  };
  hidden = () => this.out;

  // So many milliseconds on, each timer due meanwhile run at its time
  advance(ms) {
    const until = this.time + ms;
    for (;;) {
      const [next] = this.timers.filter((one) => one.at <= until).sort((a, b) => a.at - b.at);
      if (!next) break;
      this.time = next.at;
      this.cancel(next);
      next.work();
    }
    this.time = until;
  }
}

// A conversation followed, with when each reading of it started
function followed() {
  const clock = new Clock();
  const reads = [];
  const follow = new Follow(() => reads.push(clock.time), clock);
  follow.follow(true);
  return { clock, reads, follow };
}

test("nothing is read again until the stream tells of more", () => {
  const { clock, reads } = followed();
  clock.advance(60_000);
  assert.deepEqual(reads, []);
});

test("what its transcripts write is read at once, the next no sooner than a gap after", () => {
  const { clock, reads, follow } = followed();
  follow.told(true);
  clock.advance(0);
  assert.deepEqual(reads, [0]);
  clock.advance(100);
  follow.answered(false, 2);
  clock.advance(100);
  follow.told(true);
  clock.advance(FOLLOW_GAP_MS);
  assert.deepEqual(reads, [0, FOLLOW_GAP_MS]);
});

test("a trace older than its transcripts is read again once the newer one is made", () => {
  const { clock, reads, follow } = followed();
  follow.told(true);
  clock.advance(300);
  follow.answered(true, 2.5);
  clock.advance(2499);
  assert.deepEqual(reads, [0]);
  clock.advance(1);
  assert.deepEqual(reads, [0, 2800]);
  // Up to date, it waits for the stream again
  clock.advance(100);
  follow.answered(false, 3);
  clock.advance(60_000);
  assert.equal(reads.length, 2);
});

test("what its sandbox records alone is read once the server makes the trace anew", () => {
  const { clock, reads, follow } = followed();
  follow.told(true);
  clock.advance(200);
  follow.answered(false, 15);
  clock.advance(800);
  follow.told(false);
  clock.advance(14_199);
  assert.deepEqual(reads, [0]);
  clock.advance(1);
  assert.deepEqual(reads, [0, 15_200]);
});

test("one reading at a time: what is told meanwhile is read once it answered", () => {
  const { clock, reads, follow } = followed();
  follow.told(true);
  clock.advance(100);
  follow.told(true);
  clock.advance(1400);
  assert.deepEqual(reads, [0]);
  follow.answered(false, 3);
  clock.advance(0);
  assert.deepEqual(reads, [0, 1500]);
});

test("a reading the reader asked for counts as one", () => {
  const { clock, reads, follow } = followed();
  follow.started();
  clock.advance(10);
  follow.told(true);
  clock.advance(490);
  follow.answered(false, 3);
  clock.advance(499);
  assert.deepEqual(reads, []);
  clock.advance(1);
  assert.deepEqual(reads, [FOLLOW_GAP_MS]);
});

test("not followed, nothing is read, and what was told is read once followed again", () => {
  const { clock, reads, follow } = followed();
  follow.follow(false);
  follow.told(true);
  clock.advance(60_000);
  assert.deepEqual(reads, []);
  follow.follow(true);
  clock.advance(0);
  assert.deepEqual(reads, [60_000]);
});

test("out of sight nothing is read, and once shown, when the stream tells again", () => {
  const { clock, reads, follow } = followed();
  clock.out = true;
  follow.told(true);
  clock.advance(60_000);
  assert.deepEqual(reads, []);
  clock.out = false;
  follow.told(true);
  clock.advance(0);
  assert.deepEqual(reads, [60_000]);
});

test("a reading that failed is not tried again by itself, nor once stopped", () => {
  const { clock, reads, follow } = followed();
  follow.told(true);
  clock.advance(100);
  follow.failed();
  clock.advance(60_000);
  assert.deepEqual(reads, [0]);
  follow.stop();
  follow.told(true);
  clock.advance(60_000);
  assert.deepEqual(reads, [0]);
});
