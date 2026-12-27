// The pages for a reader the dashboard does not know (no key, or not the
// one it keeps), for a route that leads nowhere, for what the dashboard
// has not, or no longer (a session, a project, a conversation), and for a
// page that failed as it was drawn.

import { Component, h } from "preact";
import { useEffect } from "preact/hooks";
import { api } from "../api.js";
import { useTitle } from "../hooks.js";
import { link } from "../router.js";
import { Command, Empty, ErrorState, said } from "../components/ui.js";

/** @import { ComponentChildren } from "preact" */

// How often the locked page asks whether the browser has the key again
const UNLOCK_EVERY = 4000;
// When a locked page last found the key there: one that is locked again
// at once waits before it asks, not to go to and fro
let unlockedAt = 0;

/**
 * Ask whether the browser has the key, now, every UNLOCK_EVERY and as the
 * page comes back into sight, while it is shown: told once it has. Gives
 * what stops asking.
 * @param {() => void} unlocked
 */
export function untilUnlocked(unlocked) {
  const controller = new AbortController();
  let done = false;
  const ask = () => {
    if (done || document.hidden) return;
    api.meta(controller.signal).then(
      () => {
        if (done) return;
        done = true;
        unlockedAt = Date.now();
        unlocked();
      },
      () => {},
    );
  };
  if (Date.now() - unlockedAt > UNLOCK_EVERY) ask();
  const timer = setInterval(ask, UNLOCK_EVERY);
  document.addEventListener("visibilitychange", ask);
  return () => {
    done = true;
    controller.abort();
    clearInterval(timer);
    document.removeEventListener("visibilitychange", ask);
  };
}

// Whether the page is at a name of the loopback, and not at the address the
// dashboard is reached at from elsewhere
const LOOPBACK = /^(127\.0\.0\.1|\[::1\]|(.+\.)?localhost)$/;

/**
 * The page of a browser without the key. A page left open past the life
 * of its cookie comes here, and the key is then given again in another
 * tab: so it asks by itself whether the key is there, and tells once it
 * is, for the reader to be taken back to where they were.
 * @param {{ onUnlocked: () => void }} props
 */
export function Locked({ onUnlocked }) {
  useTitle("locked");
  useEffect(() => untilUnlocked(onUnlocked), []);
  const local = LOOPBACK.test(location.hostname);
  return h(
    "section",
    { class: "locked" },
    h("h1", { class: "head__title", tabIndex: -1 }, "401 locked"),
    h(
      "p",
      null,
      "The dashboard answers the browser that opened the address it prints, which holds its key. Print it on the host and open it here:",
    ),
    h(Command, { text: local ? "claude-airlock --dashboard" : "claude-airlock --dashboard --url" }),
    local
      ? [
          h(
            "p",
            { class: "text-quiet" },
            "Over SSH, forward its port first, then open the address on this machine:",
          ),
          h(Command, { text: "ssh -L 29480:127.0.0.1:29480 you@host" }),
        ]
      : null,
    h(
      "p",
      { class: "text-quiet" },
      "Opened in another tab, this one goes back to where it was by itself.",
    ),
  );
}

/**
 * what: what is not there, hint: why it may not be, back: the label and
 * the address of where to go instead
 * @param {{ what: string, hint: string, back?: readonly [string, string] }} props
 */
export function NotFound({ what, hint, back = ["overview", link.overview()] }) {
  useTitle("not found");
  return h(
    "section",
    { class: "locked" },
    h("h1", { class: "head__title", tabIndex: -1 }, `404 no such ${what}`),
    h(Empty, { text: hint }),
    h("a", { class: "btn", href: back[1] }, back[0]),
  );
}

export function Missing() {
  return h(NotFound, {
    what: "page",
    hint: "the link may be of an older version of the dashboard",
  });
}

/**
 * The page in the place of one that threw as it was drawn: that it
 * failed, with what was thrown, and a way to draw it again. Not that
 * there is no such page, there is one.
 * @param {{ problem: unknown, retry: () => void }} props
 */
function Broken({ problem, retry }) {
  useTitle("failed");
  return h(
    "section",
    { class: "locked" },
    h("h1", { class: "head__title", tabIndex: -1 }, "this page failed"),
    h(ErrorState, {
      problem: new Error(`the page could not be drawn: ${said(problem)}`),
      retry,
    }),
    h("a", { class: "btn", href: link.overview() }, "overview"),
  );
}

/**
 * A page that throws as it is drawn, such as one the guard stopped, is
 * the page that says it failed, with what was thrown and a way to draw
 * it again
 * @extends {Component<{ children?: ComponentChildren }, { failed: boolean, problem: unknown }>}
 */
export class Boundary extends Component {
  /** @override */
  state = { failed: false, problem: /** @type {unknown} */ (null) };

  /**
   * @override
   * @param {unknown} problem
   */
  static getDerivedStateFromError(problem) {
    return { failed: true, problem };
  }

  /**
   * @override
   * @param {unknown} problem
   */
  componentDidCatch(problem) {
    console.error(problem);
  }

  /** @override */
  render() {
    if (!this.state.failed) return this.props.children;
    return h(Broken, {
      problem: this.state.problem,
      retry: () => this.setState({ failed: false, problem: null }),
    });
  }
}
