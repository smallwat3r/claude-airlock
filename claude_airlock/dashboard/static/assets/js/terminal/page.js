// The page of a running session's terminal: what it shows as it shows it,
// under a bar that says whose it is (head.js), over the keys and the box to
// write in (dock.js).

import { h } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { api, isAbort, Locked } from "../api.js";
import { cx, keep, kept } from "../dom.js";
import { Scanner } from "../components/ui.js";
import { Icon } from "../icons.js";
import { Connection, MOST_TYPED } from "./connection.js";
import { Composer, KeyBar, keepFocus, Outcome, Told } from "./dock.js";
import { Head, STATES } from "./head.js";
import { uncovered } from "./keyboard.js";
import { bytesOf, Screen } from "./screen.js";

/** @import { TargetedClipboardEvent } from "preact" */
/** @import { Run, TerminalAsked, TerminalState, TerminalTold } from "../types" */

// Where a browser keeps that its reader has the session's window left as
// large as it is, see fit
const UNFITTED_KEY = "airlock-terminal-unfitted";
// How long the page waits for its window to keep still before it measures
// the room for the terminal again
const STILL_MS = 250;

/**
 * What the page says in place of a terminal it has nothing of: that it is
 * on its way, or why it is not
 * @param {{ state: TerminalState, run: Run | null }} props
 */
function Blank({ state, run }) {
  return h(
    "div",
    { class: "tty__blank" },
    "why" in state
      ? h(Outcome, { state, run })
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
 * The terminal of a run, as it is read from the launcher of the session
 * @param {{ run: Run }} props
 */
function LiveTerminal({ run }) {
  const box = useRef(/** @type {HTMLDivElement | null} */ (null));
  const screen = useRef(/** @type {Screen | null} */ (null));
  const connection = useRef(/** @type {Connection | null} */ (null));
  const [state, setState] = useState(/** @type {TerminalState} */ ({ name: "connecting" }));
  const [notice, setNotice] = useState("");
  const [fitted, setFitted] = useState(() => kept(UNFITTED_KEY) === null);
  const [draft, setDraft] = useState("");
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
   * Make the session's window a size, or let it go back to its own. Not
   * said where it was not sent: a page that is not connected holds no
   * size, and asks again once it is.
   * @param {[number, number] | null} to
   */
  const fit = (to) => connection.current?.ask({ type: "fit", size: to }).catch(() => {});

  useEffect(() => {
    if (!box.current) return undefined;
    const drawn = new Screen(box.current, (text) => ask({ type: "keys", text }), setAway);
    /** @param {TerminalTold} told */
    const take = async (told) => {
      if ("screen" in told) {
        setSize(told.size);
        await drawn.draw(bytesOf(told.screen), told.size);
      } else if ("out" in told) await drawn.write(bytesOf(told.out));
    };
    const live = new Connection(run.container, take, setState);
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
  }, [run.container]);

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
  /** @param {TargetedClipboardEvent<HTMLDivElement>} event */
  const pasted = (event) => {
    event.preventDefault();
    event.stopPropagation();
    const text = event.clipboardData?.getData("text/plain") ?? "";
    if (text.length > MOST_TYPED) setNotice("not pasted: the text is too long");
    else if (text) ask({ type: "paste", text, enter: false });
  };

  return [
    h(Head, { run, state, size, fitted, onFit: toggleFit }),
    h(
      "main",
      { class: cx("tty__pane", !ready && !over && "tty__pane--stale"), "aria-label": "Terminal" },
      h(
        "div",
        { class: "tty__room" },
        h("div", { class: "tty__screen", ref: box, onPasteCapture: pasted }),
      ),
      size ? null : h(Blank, { state, run }),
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
      size ? h(Outcome, { state, run }) : null,
      notice ? h(Told, { tone: "critical", glyph: "×", text: notice }) : null,
      over ? null : h(KeyBar, { ready, ask }),
      // What was written and not sent stays, for the reader to copy
      over && !draft ? null : h(Composer, { text: draft, onText: setDraft, ready, ask }),
    ),
  ];
}

/**
 * The page, for the run named in its address
 * @param {{ id: string }} props
 */
export function TerminalPage({ id }) {
  const [run, setRun] = useState(/** @type {Run | null} */ (null));
  const [why, setWhy] = useState("");
  useEffect(() => {
    const reading = new AbortController();
    api.run(id, reading.signal).then(
      ({ run: found }) => {
        document.title = `${found.project.name}: terminal - airlock`;
        setRun(found);
      },
      (problem) => {
        if (problem instanceof Locked) location.replace("/#/locked");
        else if (!isAbort(problem)) setWhy(problem.message);
      },
    );
    return () => reading.abort();
  }, [id]);
  if (run) return h(LiveTerminal, { run });
  const state = /** @type {TerminalState} */ (
    why ? { name: "refused", why } : { name: "connecting" }
  );
  return [
    h(Head, { run, state }),
    h("main", { class: "tty__pane", "aria-label": "Terminal" }, h(Blank, { state, run })),
  ];
}
