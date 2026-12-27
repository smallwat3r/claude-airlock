// The page of a running session's terminal: what it shows as it shows it,
// under a bar that says whose it is (head.js), over the keys and the box to
// write in (dock.js), the one place it is written to from. That of a
// session just started from the dashboard is shown from its first line on,
// before docker has the session.

import { h } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { api, isAbort, Locked } from "../api.js";
import { cx, keep, kept } from "../dom.js";
import { takeDraft } from "../drafts.js";
import { Scanner } from "../components/ui.js";
import { Icon } from "../icons.js";
import { link, startedIn } from "../router.js";
import { runName } from "../views/parts.js";
import { Connection } from "./connection.js";
import { Composer, handedOn, KeyBar, keepFocus, Outcome, Told, writes } from "./dock.js";
import { Head, STATES } from "./head.js";
import { uncovered } from "./keyboard.js";
import { givePrompt } from "./prompt.js";
import { bytesOf, Screen } from "./screen.js";

/** @import { TargetedKeyboardEvent } from "preact" */
/** @import { Run, TerminalAsked, TerminalState, TerminalTold, TerminalWork } from "../types" */

// Where a browser keeps that its reader has the session's window left as
// large as it is, see fit
const UNFITTED_KEY = "airlock-terminal-unfitted";
// How long the page waits for its window to keep still before it measures
// the room for the terminal again
const STILL_MS = 250;
// How often the run of a session just started is looked for, and how many
// times: its image can have to be built first
const LOOK_MS = 3000;
const MOST_LOOKS = 600;
// A reader with a keyboard of their own: on a tablet, the box taking the
// focus would raise the keyboard over the terminal
const KEYBOARD = "(hover: hover) and (pointer: fine)";
// What is said of a text the session does not show, see givePrompt
const UNSEEN =
  "not entered: the session does not show it. Clear the box to answer a question, with the number of a choice or the arrows and enter";
// Why the terminal of a run is not asked for
const NONE = "this session has no terminal to show: it is over, or runs outside tmux";

/**
 * A run as the page of its terminal says it
 * @param {Run} run
 * @returns {TerminalWork}
 */
const workOf = (run) => ({
  project: run.project.name,
  title: runName(run),
  href: `/${link.run(run.id)}`,
  place: "session",
});

/**
 * A session just started, as the page of its terminal says it until its
 * run is found: its project by the name its records have, less what tells
 * two of a name apart
 * @param {string} slug
 * @returns {TerminalWork}
 */
export const startedWork = (slug) => ({
  project: slug.replace(/-[0-9a-f]{8}$/, ""),
  title: "new session",
  href: `/${link.project(slug)}`,
  place: "project",
});

/**
 * What the page says in place of a terminal it has nothing of: that it is
 * on its way, or why it is not
 * @param {{ state: TerminalState, work: TerminalWork | null }} props
 */
function Blank({ state, work }) {
  return h(
    "div",
    { class: "tty__blank" },
    "why" in state
      ? h(Outcome, { state, work })
      : // Said by the mark in the head
        h(
          "p",
          { class: "loading", "aria-hidden": "true" },
          STATES[state.name].word,
          h(Scanner, null),
        ),
  );
}

/**
 * The terminal of a session, as it is read from its launcher. page: its
 * address, for what another page left to be written to it.
 * @param {{ launcher: number, work: TerminalWork, page: string }} props
 */
function LiveTerminal({ launcher, work, page }) {
  const box = useRef(/** @type {HTMLDivElement | null} */ (null));
  const screen = useRef(/** @type {Screen | null} */ (null));
  const connection = useRef(/** @type {Connection | null} */ (null));
  const written = useRef(/** @type {HTMLTextAreaElement | null} */ (null));
  const [state, setState] = useState(/** @type {TerminalState} */ ({ name: "connecting" }));
  const [notice, setNotice] = useState("");
  const [fitted, setFitted] = useState(() => kept(UNFITTED_KEY) === null);
  const [draft, setDraft] = useState(() => takeDraft(page));
  // Its columns and rows, null until it was drawn
  const [size, setSize] = useState(/** @type {[number, number] | null} */ (null));
  // Whether the reader scrolled back from its end
  const [away, setAway] = useState(false);
  const ready = state.name === "shown";
  const over = "why" in state;

  /**
   * Whether the session has what was asked, said where it has not. What
   * comes of it shows at the end of the terminal.
   * @param {TerminalAsked} asked
   */
  const ask = async (asked) => {
    screen.current?.toEnd();
    try {
      await connection.current?.ask(asked);
      setNotice("");
      return true;
    } catch (problem) {
      setNotice(`not sent: ${problem instanceof Error ? problem.message : problem}`);
      return false;
    }
  };

  /**
   * Give the session what was written, and say whether it has it
   * @param {string} text
   */
  const give = async (text) => {
    const drawn = screen.current;
    if (!drawn) return false;
    const pause = (/** @type {number} */ ms) => new Promise((resolve) => setTimeout(resolve, ms));
    const came = await givePrompt(text, { ask, cursor: () => drawn.cursor(), pause });
    if (came === "unseen") setNotice(UNSEEN);
    return came === "given";
  };

  /**
   * Make the session's window a size, or let it go back to its own. Not
   * said where it was not sent: a page that is not connected holds no
   * size, and asks again once it is.
   * @param {[number, number] | null} to
   */
  const fit = (to) => connection.current?.ask({ type: "fit", size: to }).catch(() => {});

  useEffect(() => {
    if (!box.current) return undefined;
    const drawn = new Screen(box.current, setAway);
    /** @param {TerminalTold} told */
    const take = async (told) => {
      if ("screen" in told) {
        setSize(told.size);
        await drawn.draw(bytesOf(told.screen), told.size);
      } else if ("out" in told) await drawn.write(bytesOf(told.out));
    };
    const live = new Connection(launcher, take, setState);
    screen.current = drawn;
    connection.current = live;
    live.open();
    const light = matchMedia("(prefers-color-scheme: light)");
    const recolour = () => drawn.recolour();
    light.addEventListener("change", recolour);
    return () => {
      light.removeEventListener("change", recolour);
      live.close();
      drawn.close();
    };
  }, [launcher]);

  useEffect(() => {
    if (matchMedia(KEYBOARD).matches) written.current?.focus();
  }, []);

  // The room for the terminal, by the box as it is without the tablet's
  // keyboard: that covers it, and does not make it another size
  useEffect(() => {
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let still;
    // The session's other terminals are as small as this one while it is
    // fitted: only for as long as the page is looked at
    const hold = () => {
      if (!fitted || !ready || !screen.current) return;
      fit(document.hidden ? null : screen.current.filling());
    };
    const measure = () => {
      const room = box.current?.parentElement;
      if (!room || !screen.current) return;
      const covered = window.innerHeight - (uncovered()?.height ?? window.innerHeight);
      screen.current.scale({ width: room.clientWidth, height: room.clientHeight + covered });
      hold();
    };
    // Once it keeps still: the browser says the size of the window before
    // that of what is seen of it, which the page is as high as
    const resized = () => {
      clearTimeout(still);
      still = setTimeout(measure, STILL_MS);
    };
    measure();
    window.addEventListener("resize", resized);
    document.addEventListener("visibilitychange", hold);
    return () => {
      clearTimeout(still);
      window.removeEventListener("resize", resized);
      document.removeEventListener("visibilitychange", hold);
    };
  }, [fitted, ready]);

  const toggleFit = () => {
    if (fitted) fit(null);
    keep(UNFITTED_KEY, fitted ? "1" : null);
    setFitted(!fitted);
  };
  // What is typed over the terminal is written in the box: with the focus
  // moved to it as the key goes down, it is where the key arrives
  const write = () => written.current?.focus();
  /** @param {TargetedKeyboardEvent<HTMLDivElement>} event */
  const onKeyDown = (event) => {
    const key = handedOn(event, draft);
    // Of a part that is selected, ctrl-c is to copy it
    if (key && !(key === "C-c" && screen.current?.selected())) {
      event.preventDefault();
      if (ready) ask({ type: "key", key });
      write();
    } else if (writes(event)) write();
  };
  const onClick = () => {
    if (!screen.current?.selected()) write();
  };

  return [
    h(Head, { work, state, size, fitted, onFit: toggleFit }),
    h(
      "main",
      { class: cx("tty__pane", !ready && !over && "tty__pane--stale"), "aria-label": "Terminal" },
      h(
        "div",
        { class: "tty__room" },
        h("div", { class: "tty__screen", ref: box, onClick, onKeyDownCapture: onKeyDown }),
      ),
      size ? null : h(Blank, { state, work }),
      away
        ? h(
            "button",
            {
              type: "button",
              class: "btn tty__end",
              onPointerDown: keepFocus,
              onClick: () => screen.current?.toEnd(),
            },
            "latest",
            h(Icon, { name: "arrowDown" }),
          )
        : null,
    ),
    h(
      "footer",
      { class: "dock" },
      size ? h(Outcome, { state, work }) : null,
      notice ? h(Told, { tone: "critical", glyph: "×", text: notice }) : null,
      over ? null : h(KeyBar, { ready, ask }),
      // What was written and not sent stays, for the reader to copy
      over && !draft
        ? null
        : h(Composer, { text: draft, onText: setDraft, ready, ask, give, box: written }),
    ),
  ];
}

/** @param {TerminalWork} work */
const sayTitle = (work) => {
  document.title = `${work.project}: terminal - airlock`;
};

/**
 * The terminal of a run, once it is read which
 * @param {{ id: string }} props
 */
function RunTerminal({ id }) {
  const [run, setRun] = useState(/** @type {Run | null} */ (null));
  const [why, setWhy] = useState("");
  useEffect(() => {
    const reading = new AbortController();
    api.run(id, reading.signal).then(
      ({ run: found }) => {
        sayTitle(workOf(found));
        setRun(found);
        if (found.terminal === null) setWhy(NONE);
      },
      (problem) => {
        if (problem instanceof Locked) location.replace("/#/locked");
        else if (!isAbort(problem)) setWhy(problem.message);
      },
    );
    return () => reading.abort();
  }, [id]);
  const work = run && workOf(run);
  if (work && run.terminal !== null)
    return h(LiveTerminal, { launcher: run.terminal, work, page: link.terminal(id) });
  const state = /** @type {TerminalState} */ (
    why ? { name: "refused", why } : { name: "connecting" }
  );
  return [
    h(Head, { work, state }),
    h("main", { class: "tty__pane", "aria-label": "Terminal" }, h(Blank, { state, work })),
  ];
}

/**
 * The terminal of a session just started. Its run is looked for
 * meanwhile, and once there is one the page is that of its terminal, by
 * its address too.
 * @param {{ slug: string, launcher: number }} props
 */
function StartedTerminal({ slug, launcher }) {
  const [work, setWork] = useState(() => startedWork(slug));
  useEffect(() => sayTitle(work), [work]);
  useEffect(() => {
    const looking = new AbortController();
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let next;
    /** @param {number} left */
    const look = async (left) => {
      try {
        const { runs } = await api.runs({ slug }, looking.signal);
        const run = runs.find((one) => one.terminal === launcher);
        if (run) {
          history.replaceState(null, "", link.terminal(run.id));
          setWork(workOf(run));
          return;
        }
      } catch (problem) {
        if (isAbort(problem)) return;
        if (problem instanceof Locked) {
          location.replace("/#/locked");
          return;
        }
      }
      if (left) next = setTimeout(look, LOOK_MS, left - 1);
    };
    look(MOST_LOOKS);
    return () => {
      looking.abort();
      clearTimeout(next);
    };
  }, [slug, launcher]);
  return h(LiveTerminal, { launcher, work, page: link.started(slug, launcher) });
}

/**
 * The page, for the run named in its address, or the session just started
 * @param {{ id: string }} props
 */
export function TerminalPage({ id }) {
  const started = startedIn(id);
  return started ? h(StartedTerminal, { key: id, ...started }) : h(RunTerminal, { key: id, id });
}
