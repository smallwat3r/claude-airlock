// A finger that moves over the terminal scrolls it, and it goes on for a
// while once the finger is lifted, as pages do on a tablet: xterm.js
// scrolls by a wheel alone.

// What is left of the speed of a swipe a millisecond after the other, and
// the speed it ends at, in pixels a millisecond
const KEPT = 0.997;
const SLOWEST = 0.05;
// How long the finger rests before it is lifted for the swipe to end there
const REST_MS = 60;

/**
 * How far a swipe goes on in a while, and its speed after it
 * @param {number} speed In pixels a millisecond
 * @param {number} ms
 * @returns {{ moved: number, speed: number }}
 */
export function glided(speed, ms) {
  const after = speed * KEPT ** ms;
  return { moved: ((speed + after) / 2) * ms, speed: Math.abs(after) < SLOWEST ? 0 : after };
}

/**
 * Follow the fingers over a box, until what is given back is called
 * @param {HTMLElement} box
 * @param {(pixels: number) => void} scroll Told how far to move, down for
 * more than 0
 * @returns {() => void}
 */
export function followSwipes(box, scroll) {
  /** @type {{ id: number, y: number, at: number } | null} */
  let finger = null;
  let speed = 0;
  let frame = 0;

  /** @param {number} from When it was moved last */
  const glide = (from) => {
    frame = requestAnimationFrame((now) => {
      const next = glided(speed, Math.max(0, now - from));
      speed = next.speed;
      scroll(next.moved);
      if (speed) glide(now);
    });
  };
  /** @param {PointerEvent} event */
  const pressed = ({ pointerType, pointerId, clientY, timeStamp }) => {
    if (pointerType !== "touch") return;
    cancelAnimationFrame(frame);
    speed = 0;
    // With a second one the user zooms
    finger = finger ? null : { id: pointerId, y: clientY, at: timeStamp };
  };
  /** @param {PointerEvent} event */
  const moved = ({ pointerId, clientY, timeStamp }) => {
    if (finger?.id !== pointerId) return;
    const by = clientY - finger.y;
    const ms = timeStamp - finger.at;
    if (ms > 0) speed = (speed + by / ms) / 2;
    finger = { id: pointerId, y: clientY, at: timeStamp };
    scroll(by);
  };
  /** @param {PointerEvent} event */
  const lifted = ({ type, pointerId, timeStamp }) => {
    if (finger?.id !== pointerId) return;
    const rested = timeStamp - finger.at > REST_MS;
    finger = null;
    if (type === "pointerup" && !rested) glide(performance.now());
  };

  const listening = new AbortController();
  const { signal } = listening;
  box.addEventListener("pointerdown", pressed, { signal });
  box.addEventListener("pointermove", moved, { signal });
  box.addEventListener("pointerup", lifted, { signal });
  box.addEventListener("pointercancel", lifted, { signal });
  return () => {
    listening.abort();
    cancelAnimationFrame(frame);
  };
}
