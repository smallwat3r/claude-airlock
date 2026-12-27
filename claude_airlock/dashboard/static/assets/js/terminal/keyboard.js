// The tablet's keyboard, which covers the foot of the page: the browser
// says it by what is seen of the page, not by the size of its window.

/**
 * What the tablet's keyboard leaves of the window, none where the browser
 * does not say or the user zoomed in: that is a part of the page then
 */
export function uncovered() {
  const seen = window.visualViewport;
  return seen && seen.scale < 1.01 ? seen : null;
}

/**
 * Keep the page as high as what the keyboard leaves of the window, and
 * where that is: a browser moves the page up under it
 * @param {HTMLElement} root
 */
export function followKeyboard(root) {
  const follow = () => {
    const seen = uncovered();
    if (!seen) return;
    root.style.setProperty("--tty-height", `${seen.height}px`);
    root.style.setProperty("--tty-top", `${seen.offsetTop}px`);
  };
  window.visualViewport?.addEventListener("resize", follow);
  window.visualViewport?.addEventListener("scroll", follow);
  follow();
}
