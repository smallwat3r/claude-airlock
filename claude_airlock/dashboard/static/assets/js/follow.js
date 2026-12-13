// Reading the trace of a conversation again as its session writes it,
// while the reader follows it: soon after the stream tells of more of its
// transcripts, and of what its sandbox recorded alone once the server
// makes the trace anew. The server makes the trace of a running session
// again every few seconds at the most, and says when it will next (see
// Newer of conversations.py): a reading sooner gives the one before, and
// says again when.

// The least time between the starts of two readings, in milliseconds:
// the stream tells of what a session writes about once a second
export const FOLLOW_GAP_MS = 1000;

/**
 * What a follow reads the time by, waits with, and asks whether the page
 * is out of sight: the browser's, unless a test gives its own
 * @typedef {object} FollowClock
 * @property {() => number} now The time, in milliseconds
 * @property {(work: () => void, ms: number) => unknown} after
 * @property {(timer: unknown) => void} cancel
 * @property {() => boolean} hidden
 */

/** @type {FollowClock} */
const BROWSER = {
  now: () => Date.now(),
  after: (work, ms) => setTimeout(work, ms),
  cancel: (timer) => clearTimeout(/** @type {ReturnType<typeof setTimeout>} */ (timer)),
  hidden: () => document.hidden,
};

/**
 * When the trace of a conversation followed is read again. Told when a
 * reading starts and how it ended, whoever asked for it, and what the
 * stream tells of the conversation. One reading at a time, FOLLOW_GAP_MS
 * apart at the least. None while the page is out of sight: its stream is
 * closed then, and tells once it is open again.
 */
export class Follow {
  #read;
  #clock;
  #on = false;
  #busy = false;
  // When the latest reading started, and when the server said a newer
  // trace would be made as the latest answer came
  #started = -Infinity;
  #newerAt = -Infinity;
  // When the next reading is due, Infinity for none
  #due = Infinity;
  /** @type {unknown} */
  #timer = null;

  /**
   * @param {() => void} read Read the trace again
   * @param {FollowClock} [clock]
   */
  constructor(read, clock = BROWSER) {
    this.#read = read;
    this.#clock = clock;
  }

  /**
   * Follow the conversation, or no longer. Followed again, it is read
   * for what was told meanwhile.
   * @param {boolean} on
   */
  follow(on) {
    this.#on = on;
    if (on) this.#plan();
    else this.#cancel();
  }

  /**
   * Told of more of the conversation. written: of its transcripts, read
   * as soon as may be; else of its sandbox alone, read once the server
   * makes the trace anew, which it does without its transcripts changing
   * only every so often.
   * @param {boolean} written
   */
  told(written) {
    const at = Math.max(
      this.#clock.now(),
      this.#started + FOLLOW_GAP_MS,
      written ? -Infinity : this.#newerAt,
    );
    this.#due = Math.min(this.#due, at);
    this.#plan();
  }

  // A reading started, by this or by the reader: it reads what was told
  // before it
  started() {
    this.#busy = true;
    this.#started = this.#clock.now();
    this.#due = Infinity;
    this.#cancel();
  }

  /**
   * A reading answered. behind: its trace is of transcripts that changed
   * since, read again once the newer one is made. newerIn: in how many
   * seconds that is, null for a conversation that is not live.
   * @param {boolean} behind
   * @param {number | null} newerIn
   */
  answered(behind, newerIn) {
    this.#busy = false;
    this.#newerAt = this.#clock.now() + (newerIn ?? 0) * 1000;
    if (behind) {
      this.#due = Math.min(this.#due, Math.max(this.#newerAt, this.#started + FOLLOW_GAP_MS));
    }
    this.#plan();
  }

  // A reading failed: what was told meanwhile is read all the same, and
  // what was not, at the next the stream tells
  failed() {
    this.#busy = false;
    this.#plan();
  }

  stop() {
    this.#on = false;
    this.#cancel();
  }

  #plan() {
    this.#cancel();
    if (!this.#on || this.#busy || this.#due === Infinity) return;
    const wait = Math.max(0, this.#due - this.#clock.now());
    this.#timer = this.#clock.after(() => this.#readDue(), wait);
  }

  #readDue() {
    this.#timer = null;
    if (!this.#on || this.#busy || this.#clock.hidden()) return;
    this.started();
    this.#read();
  }

  #cancel() {
    if (this.#timer !== null) this.#clock.cancel(this.#timer);
    this.#timer = null;
  }
}
