// The one way the dashboard makes elements. What a session wrote reaches
// the page as text alone: a child that is a string becomes a text node,
// attributes are set one by one by name, and no markup is ever parsed.
// The content security policy refuses any HTML string besides (Trusted
// Types), so a slip here fails loudly instead of running.

const SVG = "http://www.w3.org/2000/svg";

// Attributes that would run or load something are never set, whatever
// asks: listeners go through `on`, and links through `href` below.
const REFUSED = /^(on|srcdoc$|formaction$|xlink:href$)/i;

function append(parent, child) {
  if (child === null || child === undefined || child === false) return;
  if (Array.isArray(child)) {
    for (const each of child) append(parent, each);
    return;
  }
  if (child instanceof Node) {
    parent.appendChild(child);
    return;
  }
  parent.appendChild(document.createTextNode(String(child)));
}

// A link of the dashboard's own: a route of its hash, nothing else. A
// session's text is never made a link.
function safeHref(href) {
  return typeof href === "string" && href.startsWith("#/") ? href : "#/";
}

function setProps(element, props) {
  for (const [name, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "on") {
      for (const [type, listener] of Object.entries(value)) element.addEventListener(type, listener);
    } else if (name === "class") {
      element.className = Array.isArray(value) ? value.filter(Boolean).join(" ") : value;
    } else if (name === "dataset") {
      for (const [key, data] of Object.entries(value)) element.dataset[key] = String(data);
    } else if (name === "style") {
      for (const [property, data] of Object.entries(value)) element.style.setProperty(property, String(data));
    } else if (name === "href") {
      element.setAttribute("href", safeHref(value));
    } else if (name === "text") {
      element.textContent = String(value);
    } else if (REFUSED.test(name)) {
      throw new Error(`refused attribute ${name}`);
    } else {
      element.setAttribute(name, value === true ? "" : String(value));
    }
  }
}

// h("div", {class: "card"}, "text", child, [more])
export function h(tag, props, ...children) {
  const element = document.createElement(tag);
  setProps(element, props);
  append(element, children);
  return element;
}

// The same in SVG, for icons and charts
export function s(tag, props, ...children) {
  const element = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "class") element.setAttribute("class", Array.isArray(value) ? value.filter(Boolean).join(" ") : value);
    else if (name === "on") for (const [type, listener] of Object.entries(value)) element.addEventListener(type, listener);
    else if (REFUSED.test(name)) throw new Error(`refused attribute ${name}`);
    else element.setAttribute(name, String(value));
  }
  append(element, children);
  return element;
}

function clear(element) {
  while (element.firstChild) element.removeChild(element.firstChild);
  return element;
}

export function replace(element, ...children) {
  clear(element);
  append(element, children);
  return element;
}

// Keep a list of elements in step with a list of items, by a key of each:
// those already there are updated in place, so what the reader has open,
// focused or scrolled to stays as it was while the list changes.
export function reconcile(container, items, key, make, update) {
  const there = new Map();
  for (const child of Array.from(container.children)) {
    if (child.dataset.key !== undefined) there.set(child.dataset.key, child);
  }
  let before = container.firstChild;
  for (const item of items) {
    const id = String(key(item));
    let element = there.get(id);
    if (element) {
      there.delete(id);
      update(element, item);
    } else {
      element = make(item);
      element.dataset.key = id;
    }
    if (element !== before) container.insertBefore(element, before);
    before = element.nextSibling;
  }
  for (const gone of there.values()) gone.remove();
}

let counter = 0;
export function uid(prefix = "id") {
  counter += 1;
  return `${prefix}-${counter}`;
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
