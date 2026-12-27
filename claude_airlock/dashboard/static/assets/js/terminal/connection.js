// What the page of a terminal and the dashboard say to each other: the
// stream of what the terminal shows, opened again when it breaks, and
// what is asked of it, one request at a time and in order (see
// remote/wire.py).

/** @import { TerminalAsked, TerminalState, TerminalTold } from "../types" */

const TERMINALS = "/api/v1/terminals";
// How long the page waits before it opens a stream that broke again
const RETRY_MS = 2000;
// The server says a line at least every 15 seconds, an empty one when
// nothing is written: a stream quiet for longer than this is a dead one, as
// after the tablet slept, and how often that is looked at
const QUIET_MS = 40_000;
const LOOK_MS = 5000;
// How long a request may take before it counts as not sent
const ASK_MS = 15_000;
// The most characters typed or pasted at once, see MOST_TYPED of wire.py
export const MOST_TYPED = 65_536;

/** What the dashboard refuses for good, with why: not tried again */
class Refused extends Error {}

/**
 * The lines of a stream of text, as they are whole
 * @param {ReadableStream<Uint8Array>} body
 */
export async function* linesOf(body) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      const lines = (rest + decoder.decode(value, { stream: true })).split("\n");
      rest = lines.pop() ?? "";
      yield* lines;
    }
  } finally {
    reader.cancel().catch(() => {});
  }
}

/**
 * Why the dashboard refused a request, in its own words
 * @param {Response} response
 */
async function whyRefused(response) {
  try {
    const { error } = await response.json();
    if (typeof error === "string") return error;
  } catch {
    // No JSON: what a proxy in front of the dashboard says
  }
  return `the dashboard answered ${response.status}`;
}

/**
 * A request that waits its turn, and what is told how it went
 * @typedef {{ asked: TerminalAsked, resolve: () => void, reject: (problem: unknown) => void }} Waiting
 */

/**
 * What is asked of a terminal, one request after the other: two on their
 * way at once could arrive the other way round.
 */
export class Outbox {
  /** @param {(asked: TerminalAsked) => Promise<void>} post */
  constructor(post) {
    this.post = post;
    /** @type {Waiting[]} */
    this.waiting = [];
    this.sending = false;
  }

  /**
   * Resolves once the session has it, rejects when it was not sent
   * @param {TerminalAsked} asked
   * @returns {Promise<void>}
   */
  send(asked) {
    return new Promise((resolve, reject) => {
      this.waiting.push({ asked, resolve, reject });
      if (!this.sending) this.#run();
    });
  }

  async #run() {
    this.sending = true;
    for (let next = this.waiting.shift(); next; next = this.waiting.shift()) {
      try {
        await this.post(next.asked);
        next.resolve();
      } catch (problem) {
        // What was asked after it was asked on top of it
        for (const { reject } of [next, ...this.waiting.splice(0)]) reject(problem);
      }
    }
    this.sending = false;
  }
}

/** The terminal of a session as the page has it. */
export class Connection {
  /**
   * @param {number} launcher The process id of the launcher of the session
   * @param {(told: TerminalTold) => Promise<void>} take Takes each line,
   * the next once it is done
   * @param {(state: TerminalState) => void} become
   */
  constructor(launcher, take, become) {
    this.address = `${TERMINALS}/${launcher}`;
    this.take = take;
    this.become = become;
    this.view = "";
    this.closing = new AbortController();
    this.outbox = new Outbox((asked) => this.#post(asked));
  }

  /** @param {TerminalAsked} asked */
  ask(asked) {
    return this.outbox.send(asked);
  }

  close() {
    this.closing.abort();
  }

  /** Follow the terminal until it is over, refused or closed. */
  async open() {
    const { signal } = this.closing;
    this.become({ name: "connecting" });
    while (!signal.aborted) {
      try {
        const over = await this.#stream(signal);
        if (over !== null) {
          this.become({ name: "over", why: over });
          return;
        }
      } catch (problem) {
        if (signal.aborted) return;
        if (problem instanceof Refused) {
          this.become({ name: "refused", why: problem.message });
          return;
        }
      } finally {
        this.view = "";
      }
      this.become({ name: "lost" });
      await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
    }
  }

  /**
   * One stream, to its end: why there is no more to show, or null for one
   * that broke
   * @param {AbortSignal} closing
   * @returns {Promise<string | null>}
   */
  async #stream(closing) {
    const quiet = new AbortController();
    let heard = Date.now();
    const look = setInterval(() => {
      if (Date.now() - heard > QUIET_MS) quiet.abort();
    }, LOOK_MS);
    try {
      const signal = AbortSignal.any([closing, quiet.signal]);
      const response = await fetch(this.address, { signal });
      // A proxy says 502 to 504 while the dashboard starts again
      if (response.status >= 500 || !response.body) return null;
      if (!response.ok) throw new Refused(await whyRefused(response));
      for await (const line of linesOf(response.body)) {
        heard = Date.now();
        if (!line) continue;
        /** @type {TerminalTold} */
        const told = JSON.parse(line);
        if ("over" in told) return told.over;
        if ("view" in told) this.view = told.view;
        else await this.take(told);
        if ("screen" in told) this.become({ name: "shown" });
      }
      return null;
    } finally {
      clearInterval(look);
    }
  }

  /** @param {TerminalAsked} asked */
  async #post(asked) {
    if (!this.view) throw new Error("the terminal is not connected");
    const response = await fetch(`${this.address}/${encodeURIComponent(this.view)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(asked),
      // A size is let go of as the page is left, and has to arrive still
      keepalive: asked.type === "fit",
      signal: AbortSignal.any([this.closing.signal, AbortSignal.timeout(ASK_MS)]),
    }).catch(() => {
      // What the browser says of it differs from one to the other
      throw new Error("the dashboard does not answer");
    });
    if (!response.ok) throw new Error(await whyRefused(response));
  }
}
