// A page for Preact to draw in under node, for a test to draw a
// component, draw it again and click in it: elements and texts in a tree,
// their attributes and listeners, and what a component asks of a browser
// that lays nothing out. Its observers never see anything, its frames are
// timers, no element is shown. Put in place as it is imported, for the
// tests of that file alone, each run in a process of its own: what a
// component left to do once taken off the page still finds it there. What
// is drawn is counted by the name of each component's function.

import { options } from "preact";

class Node {
  /** @type {Node | null} */
  parentNode = null;
  /** @type {Node[]} */
  childNodes = [];

  get firstChild() {
    return this.childNodes[0] ?? null;
  }

  get nextSibling() {
    const siblings = this.parentNode?.childNodes ?? [];
    return siblings[siblings.indexOf(this) + 1] ?? null;
  }

  get parentElement() {
    return this.parentNode;
  }

  // Nothing is shown, as of a tab not open
  get isConnected() {
    return false;
  }

  get textContent() {
    return this.childNodes.map((child) => child.textContent).join("");
  }

  /**
   * @param {Node} node
   * @param {Node | null} before
   */
  insertBefore(node, before) {
    node.remove();
    const at = before ? this.childNodes.indexOf(before) : -1;
    if (at < 0) this.childNodes.push(node);
    else this.childNodes.splice(at, 0, node);
    node.parentNode = this;
    return node;
  }

  /** @param {Node} node */
  appendChild(node) {
    return this.insertBefore(node, null);
  }

  /** @param {Node} node */
  removeChild(node) {
    this.childNodes.splice(this.childNodes.indexOf(node), 1);
    node.parentNode = null;
    return node;
  }

  remove() {
    this.parentNode?.removeChild(this);
  }
}

class Text extends Node {
  nodeType = 3;

  /** @param {unknown} data */
  constructor(data) {
    super();
    this.data = String(data);
  }

  get textContent() {
    return this.data;
  }
}

// The style of an element, the custom properties a component sets kept
// to be read back
class Style {
  cssText = "";
  /** @type {Map<string, string>} */
  #properties = new Map();

  /** @param {string} name */
  getPropertyValue(name) {
    return this.#properties.get(name) ?? "";
  }

  /**
   * @param {string} name
   * @param {unknown} value
   */
  setProperty(name, value) {
    this.#properties.set(name, String(value));
  }
}

export class Element extends Node {
  nodeType = 1;
  offsetParent = null;
  style = new Style();
  /** @type {Map<string, string>} */
  #attributes = new Map();
  /** @type {Map<string, Set<(event: object) => void>>} */
  #listeners = new Map();

  /**
   * @param {string | null} namespaceURI
   * @param {string} localName
   */
  constructor(namespaceURI, localName) {
    super();
    this.namespaceURI = namespaceURI;
    this.localName = localName;
  }

  get attributes() {
    return [...this.#attributes].map(([name, value]) => ({ name, value }));
  }

  /** @param {string} name */
  getAttribute(name) {
    return this.#attributes.get(name) ?? null;
  }

  /**
   * @param {string} name
   * @param {unknown} value
   */
  setAttribute(name, value) {
    this.#attributes.set(name, String(value));
  }

  /** @param {string} name */
  removeAttribute(name) {
    this.#attributes.delete(name);
  }

  /**
   * @param {string} type
   * @param {(event: object) => void} listener
   */
  addEventListener(type, listener) {
    const all = this.#listeners.get(type) ?? new Set();
    all.add(listener);
    this.#listeners.set(type, all);
  }

  /**
   * @param {string} type
   * @param {(event: object) => void} listener
   */
  removeEventListener(type, listener) {
    this.#listeners.get(type)?.delete(listener);
  }

  // A click on it alone, as the reader's on a button
  click() {
    const event = {
      type: "click",
      target: this,
      currentTarget: this,
      preventDefault() {},
      stopPropagation() {},
    };
    for (const listener of this.#listeners.get("click") ?? []) listener.call(this, event);
  }

  closest() {
    return null;
  }

  getBoundingClientRect() {
    return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 };
  }
}

// What a component asks the browser for that sees nothing here
class Observer {
  observe() {}
  unobserve() {}
  disconnect() {}
}

/**
 * The elements under one, in the order of the page, that pass a test
 * @param {Node} root
 * @param {(element: Element) => boolean} test
 * @returns {Element[]}
 */
export function found(root, test) {
  return root.childNodes.flatMap((child) =>
    child instanceof Element ? [...(test(child) ? [child] : []), ...found(child, test)] : [],
  );
}

/**
 * Whether an element is of a class
 * @param {Element} element
 * @param {string} name
 */
export const hasClass = (element, name) =>
  (element.getAttribute("class") ?? "").split(" ").includes(name);

/**
 * Wait for a condition, a few seconds at the most
 * @param {() => boolean} condition
 * @param {string} what What is waited for, said if it never comes
 */
export async function until(condition, what) {
  const deadline = Date.now() + 5000;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error(`never came: ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

Object.assign(globalThis, {
  document: {
    /**
     * @param {string | null} namespace
     * @param {string} name
     */
    createElementNS: (namespace, name) => new Element(namespace, name),
    /** @param {string} name */
    createElement: (name) => new Element(null, name),
    /** @param {unknown} data */
    createTextNode: (data) => new Text(data),
    addEventListener() {},
    removeEventListener() {},
    documentElement: new Element(null, "html"),
  },
  window: { addEventListener() {}, removeEventListener() {}, scrollBy() {} },
  // Of a page laid out, the styles read back: none set
  getComputedStyle: () => new Style(),
  HTMLElement: Element,
  ResizeObserver: Observer,
  IntersectionObserver: Observer,
  requestAnimationFrame: (/** @type {() => void} */ callback) => setTimeout(callback, 0),
  cancelAnimationFrame: (/** @type {ReturnType<typeof setTimeout>} */ frame) => clearTimeout(frame),
});

/**
 * An element to draw in, and how many times each component was drawn in
 * it since, by its name, the places of the events each EventRow was drawn
 * with among them. end() stops the count.
 */
export function drawing() {
  /** @type {Map<string, number>} */
  const drawn = new Map();
  /** @type {number[]} */
  const places = [];
  const diffed = options.diffed;
  options.diffed = (vnode) => {
    const name = typeof vnode.type === "function" ? vnode.type.name : null;
    if (name) drawn.set(name, (drawn.get(name) ?? 0) + 1);
    if (name === "EventRow")
      places.push(/** @type {{ event: { i: number } }} */ (vnode.props).event.i);
    diffed?.(vnode);
  };
  return {
    root: new Element(null, "div"),
    drawn,
    places,
    // Counted again from now
    restart() {
      drawn.clear();
      places.length = 0;
    },
    end() {
      options.diffed = diffed;
    },
  };
}
