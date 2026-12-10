// The pages for a reader the dashboard does not know (no key, or not the
// one it keeps), for a route that leads nowhere and for what the dashboard
// has not, or no longer: a session, a project, a conversation.

import { h } from "preact";
import { useEffect } from "preact/hooks";
import { api } from "../api.js";
import { useTitle } from "../hooks.js";
import { link } from "../router.js";
import { Command, Empty } from "../components/ui.js";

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
  return h(
    "section",
    { class: "locked" },
    h("h1", { class: "head__title", tabIndex: -1 }, "401 locked"),
    h(
      "p",
      null,
      "The dashboard answers the browser that opened the address it prints, which holds its key. Print it on the host and open it here:",
    ),
    h(Command, { text: "claude-airlock --dashboard" }),
    h(
      "p",
      { class: "text-quiet" },
      "Over SSH, forward its port first, then open the address on this machine:",
    ),
    h(Command, { text: "ssh -L 29480:127.0.0.1:29480 you@host" }),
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
