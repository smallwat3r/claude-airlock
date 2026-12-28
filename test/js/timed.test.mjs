// What the drawings over time do the same way (timedEvents of
// components/timed.js): a pointer says what is under it, a click does what
// it leads to, a drag zooms in on what it covers, whichever way it went and
// no further than the plot, and keys go through what is drawn, do what a
// click does and let go, then zoom out.

import assert from "node:assert/strict";
import { test } from "node:test";
import { NowLine, timedEvents, ZoomOut } from "/assets/js/components/timed.js";
import { foldedAxis } from "/assets/js/components/timeline.js";

// A plot from 100 to 300 of a drawing 320 wide, a second two pixels, and
// what is drawn on it: a thing each 40 seconds, by the second it is at
const LEFT = 100;
const PLOT = 200;
const STOPS = [0, 40, 80];

/**
 * A drawing and what was done on it: at(x) is an event there, what the
 * events changed is in held, what a click did in clicked
 * @param {{ reads?: boolean, does?: boolean }} [how]
 */
function drawn({ reads = false, does = true } = {}) {
  /** @type {number[]} */
  const clicked = [];
  const axis = foldedAxis([[0, 100]], null, LEFT, PLOT);
  /** @type {any} */
  const held = {
    zoom: null,
    chosen: null,
    drag: null,
    setZoom: (/** @type {unknown} */ zoom) => (held.zoom = zoom),
    setChosen: (/** @type {unknown} */ chosen) => (held.chosen = chosen),
    setDrag: (/** @type {unknown} */ drag) => (held.drag = drag),
    zoomIn(/** @type {unknown} */ zoom) {
      held.zoom = zoom;
      held.chosen = null;
    },
  };
  const svg = { getBoundingClientRect: () => ({ left: 0, top: 0, width: 320 }) };
  const at = (/** @type {number} */ x, button = 0) =>
    /** @type {any} */ ({
      button,
      clientX: x,
      clientY: 5,
      pointerId: 1,
      currentTarget: { ownerSVGElement: svg, setPointerCapture() {} },
    });
  // As they are drawn again after each change
  const events = () =>
    timedEvents(held, {
      axis,
      width: 320,
      left: LEFT,
      plotWidth: PLOT,
      stops: STOPS,
      keyAt: ({ x }) => STOPS.find((stop) => Math.abs(LEFT + stop * 2 - x) < 5) ?? null,
      ...(does ? { activate: (key) => (clicked.push(key), key !== 40) } : {}),
      reads,
    });
  return {
    held,
    clicked,
    down: (/** @type {number} */ x, button = 0) => events().pointer.onPointerDown(at(x, button)),
    move: (/** @type {number} */ x) => events().pointer.onPointerMove(at(x)),
    up: (/** @type {number} */ x) => events().pointer.onPointerUp(at(x)),
    leave: () => events().pointer.onPointerLeave(),
    // Whether the page was kept from doing what it does of the key
    key(/** @type {string} */ key) {
      let kept = false;
      events().keys.onKeyDown(/** @type {any} */ ({ key, preventDefault: () => (kept = true) }));
      return kept;
    },
  };
}

test("a pointer says what is under it, nothing where nothing is or once it left", () => {
  const { held, move, leave } = drawn();
  move(181);
  assert.equal(held.chosen, 40);
  move(140);
  assert.equal(held.chosen, null);
  move(100);
  assert.equal(held.chosen, 0);
  leave();
  assert.equal(held.chosen, null);
});

test("a click does what it leads to, where it ended, with the first button alone", () => {
  const { held, clicked, down, up } = drawn();
  down(178);
  up(182);
  assert.deepEqual(clicked, [40]);
  assert.equal(held.drag, null);
  assert.equal(held.zoom, null);
  down(180, 2);
  up(180);
  assert.deepEqual(clicked, [40]);
});

test("a drag zooms in on what it covers, whichever way it went", () => {
  for (const [from, to] of [
    [120, 220],
    [220, 120],
  ]) {
    const { held, clicked, move, down, up } = drawn();
    move(100);
    down(/** @type {number} */ (from));
    move(/** @type {number} */ (to));
    assert.deepEqual(held.drag, { x0: from, x1: to });
    assert.equal(held.chosen, 0, "what was pointed at is said until it ends");
    up(/** @type {number} */ (to));
    assert.deepEqual(held.zoom, [10, 60]);
    assert.equal(held.chosen, null);
    assert.equal(held.drag, null);
    assert.deepEqual(clicked, []);
  }
});

test("a drag goes no further than the plot", () => {
  const { held, down, move, up } = drawn();
  down(200);
  move(900);
  assert.deepEqual(held.drag, { x0: 200, x1: 300 });
  up(900);
  assert.deepEqual(held.zoom, [50, 100]);
});

test("a drawing read along a drag says what is under it all along, and still once zoomed", () => {
  const { held, down, move, up } = drawn({ reads: true });
  down(120);
  move(180);
  assert.equal(held.chosen, 40);
  up(180);
  assert.deepEqual(held.zoom, [10, 40]);
  assert.equal(held.chosen, 40);
});

test("the arrow keys go through what is drawn, no further than its ends", () => {
  const { held, key } = drawn();
  assert.ok(key("ArrowRight"));
  assert.equal(held.chosen, 0);
  key("ArrowRight");
  key("ArrowRight");
  key("ArrowRight");
  assert.equal(held.chosen, 80);
  key("Home");
  assert.equal(held.chosen, 0);
  assert.equal(key("a"), false);
  assert.equal(held.chosen, 0);
});

test("Enter does what a click does, and is the page's where that is nothing", () => {
  const { held, clicked, key } = drawn();
  assert.equal(key("Enter"), false);
  held.chosen = 80;
  assert.ok(key("Enter"));
  held.chosen = 40;
  assert.equal(key("Enter"), false);
  assert.deepEqual(clicked, [80, 40]);
  const still = drawn({ does: false });
  still.held.chosen = 80;
  assert.equal(still.key("Enter"), false);
});

test("Escape lets go of what is pointed at, then zooms out, then is the page's", () => {
  const { held, key } = drawn();
  held.zoom = [10, 60];
  held.chosen = 40;
  assert.ok(key("Escape"));
  assert.deepEqual([held.chosen, held.zoom], [null, [10, 60]]);
  assert.ok(key("Escape"));
  assert.equal(held.zoom, null);
  assert.equal(key("Escape"), false);
});

test("now is drawn at the end of what runs on, not past a zoom", () => {
  const axis = foldedAxis([[0, 100]], [0, 50], 0, 200);
  assert.equal(NowLine({ axis, at: null, height: 9 }), null);
  assert.equal(NowLine({ axis, at: 90, height: 9 }), null);
  const line = NowLine({ axis, at: 50, top: 3, height: 9 });
  assert.deepEqual(
    [line?.props.x1, line?.props.x2, line?.props.y1, line?.props.y2],
    [200, 200, 3, 12],
  );
});

test("what zooms out is there once zoomed in alone", () => {
  const { held } = drawn();
  assert.equal(ZoomOut({ timed: held }), null);
  held.zoom = [10, 60];
  /** @type {any} */ (ZoomOut({ timed: held })).props.onClick();
  assert.equal(held.zoom, null);
});
