// What the pages do the same way as they are drawn: read the API, name
// the tab they are in, follow a value no more often than they can draw
// it, ask for more of a list as its end comes into view, measure how
// wide a drawing has room to be, hold what a link goes to in view, or the
// row of a tree that is shown, scroll the page with the wheel past the top
// or end of a box, keep how the reader left a switch, and draw a row of a
// long list again only as what it shows changes.

import { Component, h } from "preact";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { Locked } from "./api.js";
import { keep, kept, pageWheel, scrollerOf, showWithin, viewOf } from "./dom.js";
import { goLocked } from "./router.js";

/** @import { FunctionComponent, RefObject } from "preact" */

/**
 * @template T
 * @typedef {object} Reading
 * @property {T | null} answer The latest answer, kept while it is read
 *   again and when reading it again failed
 * @property {unknown} problem What went wrong with the latest reading,
 *   null when nothing did
 * @property {boolean} reading Whether it is being read
 * @property {() => void} reload Read it again
 */

/**
 * What a page reads of the API: at once, again when one of deps changes,
 * and on reload(). A reading not done when the page goes, or when another
 * starts, is aborted. Without the key, the locked page.
 * @template T
 * @param {(signal: AbortSignal) => Promise<T>} read
 * @param {readonly unknown[]} deps
 * @returns {Reading<T>}
 */
export function useAnswer(read, deps) {
  const [state, setState] = useState(
    /** @type {{ answer: T | null, problem: unknown, reading: boolean }} */ ({
      answer: null,
      problem: null,
      reading: true,
    }),
  );
  const [reads, setReads] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setState((was) => (was.reading ? was : { ...was, reading: true }));
    read(controller.signal).then(
      (answer) => {
        if (!controller.signal.aborted) setState({ answer, problem: null, reading: false });
      },
      (problem) => {
        if (controller.signal.aborted) return;
        if (problem instanceof Locked) goLocked();
        else setState((was) => ({ ...was, problem, reading: false }));
      },
    );
    return () => controller.abort();
  }, [...deps, reads]);
  const reload = useCallback(() => setReads((count) => count + 1), []);
  return { ...state, reload };
}

/**
 * The title of the browser's tab, as the page is named
 * @param {string} text
 */
export function useTitle(text) {
  useEffect(() => {
    document.title = `${text} - airlock`;
  }, [text]);
}

/**
 * A value as it was at most once every ms, the latest of it once they
 * are past: for what is drawn at a cost, such as charts given samples
 * every few seconds
 * @template T
 * @param {T} value
 * @param {number} ms
 * @returns {T}
 */
export function useThrottled(value, ms) {
  const [shown, setShown] = useState(value);
  // When a value was last taken, none for the one it started with: the
  // first that comes after it is shown at once
  const at = useRef(0);
  useEffect(() => {
    if (Object.is(value, shown)) return undefined;
    const take = () => {
      at.current = Date.now();
      setShown(() => value);
    };
    const wait = at.current + ms - Date.now();
    if (wait <= 0) {
      take();
      return undefined;
    }
    const timer = setTimeout(take, wait);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return shown;
}

// How far below the view the end of a list asks for more, a screen, of
// the box it scrolls in or of the window
const NEAR_END = "0px 0px 100% 0px";

/**
 * Whether the end of a list is in view, or as near as it asks for more
 * at, in the box it scrolls in, of the page the window
 * @param {Element | null} end
 */
function nearEnd(end) {
  if (!(end instanceof HTMLElement) || !end.isConnected || end.offsetParent === null) return false;
  const box = end.getBoundingClientRect();
  const view = viewOf(scrollerOf(end));
  return box.top < view.bottom + (view.bottom - view.top) && box.bottom > view.top;
}

/**
 * Ask for more of a list as the element at its end comes near the view,
 * and again once it is drawn while that element still is, as when the
 * rows that came did not fill the screen. more decides whether there is
 * more to ask for.
 * @param {RefObject<HTMLElement | null>} end
 * @param {() => void} more
 */
export function useNearEnd(end, more) {
  const latest = useRef(more);
  latest.current = more;
  useEffect(() => {
    const element = end.current;
    if (!element) return undefined;
    /** @type {IntersectionObserver | null} */
    let observer = null;
    /** @type {HTMLElement | null} */
    let root = null;
    // Watched within the box that scrolls it, and again within another
    // as the window is made wide or narrow enough for that to change
    const watch = () => {
      const now = scrollerOf(element);
      if (observer && now === root) return;
      observer?.disconnect();
      root = now;
      observer = new IntersectionObserver(
        (entries) => {
          if (entries.some((entry) => entry.isIntersecting)) latest.current();
        },
        { root, rootMargin: NEAR_END },
      );
      observer.observe(element);
    };
    watch();
    window.addEventListener("resize", watch);
    return () => {
      window.removeEventListener("resize", watch);
      observer?.disconnect();
    };
  }, [end]);
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      if (nearEnd(end.current)) latest.current();
    });
    return () => cancelAnimationFrame(frame);
  });
}

/**
 * The width of an element in whole pixels, as it is laid out and again as
 * it changes: 0 until it is measured
 * @param {RefObject<HTMLElement | null>} ref
 */
export function useWidth(ref) {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return undefined;
    const observer = new ResizeObserver((entries) => {
      const next = Math.floor(entries[0]?.contentRect.width ?? 0);
      if (next > 0) setWidth(next);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return width;
}

/**
 * Scroll the page with the wheel over a box that scrolls within, once
 * neither the box nor any box in it under the pointer can go further
 * that way (see pageWheel). The browser would not: it keeps a run of
 * wheel steps on the box the run started on, held at its top or end,
 * until the wheel rests or the pointer moves.
 * @param {RefObject<HTMLElement | null>} ref
 */
export function useWheelToPage(ref) {
  useEffect(() => {
    const box = ref.current;
    if (!box) return undefined;
    /** @param {WheelEvent} event */
    const onWheel = (event) => {
      if (event.defaultPrevented) return;
      const by = pageWheel(event, box, document.scrollingElement);
      if (by === null) return;
      event.preventDefault();
      window.scrollBy(0, by);
    };
    box.addEventListener("wheel", onWheel, { passive: false });
    return () => box.removeEventListener("wheel", onWheel);
  }, [ref]);
}

// How long an element a link goes to is held at the top while what is
// above it is drawn, and what the reader does that lets it go at once
const HOLD = Object.freeze({
  ms: 4000,
  letGoOn: Object.freeze(["wheel", "touchstart", "keydown", "pointerdown"]),
});

/**
 * Bring the element of an id to the top as the page is first drawn, by
 * show, and hold it there while what is above it is read after it:
 * brought back each time its parent changes size, until the reader moves
 * or a few seconds pass. Nothing for no id, or one of no element.
 * @param {string | null} id
 * @param {(element: Element) => void} show
 */
export function useHeldAtTop(id, show) {
  useEffect(() => {
    const element = id === null ? null : document.getElementById(id);
    if (!element) return undefined;
    show(element);
    const held = new ResizeObserver(() => show(element));
    if (element.parentElement) held.observe(element.parentElement);
    const stop = () => {
      held.disconnect();
      clearTimeout(timer);
      for (const kind of HOLD.letGoOn) window.removeEventListener(kind, stop);
    };
    const timer = setTimeout(stop, HOLD.ms);
    for (const kind of HOLD.letGoOn) window.addEventListener(kind, stop, { passive: true });
    return stop;
  }, []);
}

/**
 * What a row of a tree is held by, for the one shown (now) to be in view
 * as it becomes it: by the box of the tree alone, not by the page
 * @param {boolean} now
 */
export function useShownRow(now) {
  const row = useRef(/** @type {any} */ (null));
  useEffect(() => {
    const tree = row.current?.closest(".tree");
    if (now && tree) showWithin(tree, row.current);
  }, [now]);
  return row;
}

/**
 * A switch the browser keeps as the reader left it, off at first: whether
 * it is on, and what turns it
 * @param {string} key What it is kept under
 * @returns {[boolean, () => void]}
 */
export function useKeptSwitch(key) {
  const [on, setOn] = useState(() => kept(key) !== null);
  const turn = () => {
    keep(key, on ? null : "1");
    setOn(!on);
  };
  return [on, turn];
}

/**
 * Whether props differ from those before: any of them added, taken away,
 * or not the very same value (===)
 * @param {Readonly<Record<string, unknown>>} was
 * @param {Readonly<Record<string, unknown>>} now
 */
function propsChanged(was, now) {
  const names = Object.keys(now);
  return (
    names.length !== Object.keys(was).length ||
    names.some((name) => !(name in was) || was[name] !== now[name])
  );
}

/**
 * A component drawn again only where its props changed (see
 * propsChanged), or where its own state does: for the rows of a long
 * list, which are not all drawn again for one of them, or for a page
 * more. What its props hold is made once for it, a call through a ref, a
 * value kept, or it is drawn each time all the same.
 * @template {Record<string, unknown>} P
 * @param {FunctionComponent<P>} draw
 */
export function memo(draw) {
  /** @extends {Component<P, {}>} */
  class Memo extends Component {
    /**
     * @override
     * @param {Readonly<P>} next
     */
    shouldComponentUpdate(next) {
      return propsChanged(this.props, next);
    }

    /**
     * @override
     * @param {P} props
     */
    render(props) {
      return h(draw, props);
    }
  }
  return Memo;
}
