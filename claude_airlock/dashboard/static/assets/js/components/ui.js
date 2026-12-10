// The dashboard's primitives: one of each, used by every page.

import { copyText, h, replace, s, uid } from "../dom.js";
import { icon } from "../icons.js";
import * as fmt from "../format.js";

// What a run's status is shown as: a status colour, always with its
// glyph and its word
const STATUS = {
  running: { tone: "good", label: "running", glyph: "●" },
  ended: { tone: "neutral", label: "ended", glyph: "○" },
  "cut-short": { tone: "serious", label: "cut short", glyph: "×" },
  unknown: { tone: "warning", label: "unknown", glyph: "?" },
};

// short: the glyph alone on the screen, its word still read out, for a
// column that says what the glyphs are
export function status(name, { live = true, short = false } = {}) {
  const shown = STATUS[name] || STATUS.unknown;
  return h(
    "span",
    { class: ["st", `st--${shown.tone}`, live && name === "running" && "st--live"], title: short ? shown.label : null },
    h("span", { class: "st__glyph", "aria-hidden": "true" }, shown.glyph),
    h("span", { class: short ? "visually-hidden" : "st__word" }, shown.label),
  );
}

// A short label of a fact, bordered: neutral unless its tone says
export function tag(text, { tone = "neutral", title } = {}) {
  return h("span", { class: ["tag", `tag--${tone}`], title }, text);
}

// A box of the page with a title bar, as a pane of tmux: its title, how
// many it holds, what acts on it, then its body. flush: a body without
// padding, for a table or a list that reaches the edges.
export function panel({ title, count, actions, id, className, flush = false, label }, ...body) {
  const titleId = id || uid("panel");
  return h(
    "section",
    { class: ["panel", className], "aria-labelledby": title ? titleId : null, "aria-label": title ? null : label },
    title
      ? h(
          "header",
          { class: "panel__head" },
          h("h2", { class: "panel__title", id: titleId }, title, count !== undefined && count !== null ? h("span", { class: "panel__count" }, typeof count === "number" ? fmt.count(count) : count) : null),
          actions ? h("div", { class: "panel__actions" }, actions) : null,
        )
      : null,
    h("div", { class: ["panel__body", flush && "panel__body--flush"] }, body),
  );
}

// Figures in a row, each a label over its value and what it is out of.
// reading: a figure the server is still making, the cursor in place of a
// value that would say nothing yet, such as a 0 that is only nothing read
export function stats(items, { label } = {}) {
  return h(
    "dl",
    { class: "stats", "aria-label": label },
    items.filter(Boolean).map(({ label: name, value, detail, tone, reading = false }) =>
      h(
        "div",
        { class: ["stat", tone && !reading && `stat--${tone}`] },
        h("dt", { class: "stat__label" }, name),
        reading
          ? h("dd", { class: "stat__value", "aria-busy": "true" }, h("span", { class: "visually-hidden" }, "reading"), cursor())
          : h("dd", { class: "stat__value", title: detail ? `${value} ${detail}` : null }, value, detail ? h("span", { class: "stat__detail" }, detail) : null),
      ),
    ),
  );
}

// A ratio against its limit, as top draws one: a bar of cells whose fill
// carries severity, and the figures after it. share: whether the share of
// the limit is said, where the values do not read as one already.
export function bar({ label, used, limit, format = fmt.count, share: sayShare = true, wide = false }) {
  const known = fmt.isNumber(used) && fmt.isNumber(limit) && limit > 0;
  const share = known ? Math.min(1, used / limit) : 0;
  const tone = share >= 0.9 ? "critical" : share >= 0.75 ? "warning" : "accent";
  const value = known ? `${format(used)}/${format(limit)}` : fmt.isNumber(used) ? `${format(used)}, no limit` : "not recorded";
  const said = known && sayShare ? `${fmt.percent(share * 100)} ${value}` : value;
  return h(
    "span",
    {
      class: ["hbar", `hbar--${tone}`, wide && "hbar--wide"],
      role: "meter",
      "aria-label": label,
      "aria-valuemin": "0",
      "aria-valuemax": known ? String(limit) : "100",
      "aria-valuenow": known ? String(used) : "0",
      "aria-valuetext": said,
    },
    h("span", { class: "hbar__track", "aria-hidden": "true" }, h("span", { class: "hbar__fill", style: { width: `${(share * 100).toFixed(1)}%` } })),
    h("span", { class: "hbar__text" }, said),
  );
}

// A sparkline of the latest values, the last one marked
export function sparkline(values, { label, max } = {}) {
  const points = values.filter(fmt.isNumber);
  const width = 72;
  const height = 16;
  const svg = s("svg", {
    class: "spark",
    viewBox: `0 0 ${width} ${height}`,
    preserveAspectRatio: "none",
    role: "img",
    "aria-label": label ? `${label}: ${points.length ? fmt.count(points[points.length - 1]) : "no samples yet"}` : "trend",
  });
  if (points.length < 2) {
    svg.appendChild(s("line", { class: "spark__base", x1: 0, x2: width, y1: height - 0.5, y2: height - 0.5 }));
    return svg;
  }
  const top = Math.max(max ?? 0, ...points) || 1;
  const step = width / (points.length - 1);
  const y = (value) => height - 1 - (value / top) * (height - 3);
  const line = points.map((value, at) => `${at === 0 ? "M" : "L"}${(at * step).toFixed(1)},${y(value).toFixed(1)}`).join("");
  svg.appendChild(s("path", { class: "spark__area", d: `${line}L${width},${height}L0,${height}Z` }));
  svg.appendChild(s("path", { class: "spark__line", d: line }));
  return svg;
}

export function copyButton(text, { label = "Copy" } = {}) {
  const button = h("button", { class: "btn btn--icon copy", type: "button", title: label, "aria-label": label }, icon("copy", "icon"));
  button.addEventListener("click", async (event) => {
    event.stopPropagation();
    event.preventDefault();
    const done = await copyText(text);
    replace(button, icon(done ? "check" : "xCircle", "icon"));
    button.classList.toggle("copy--done", done);
    toast(done ? "copied" : "the browser did not allow copying", done ? "good" : "warning");
    setTimeout(() => {
      replace(button, icon("copy", "icon"));
      button.classList.remove("copy--done");
    }, 1400);
  });
  return button;
}

// A command to run in a terminal, with a button that copies it
export function command(text) {
  return h("div", { class: "cmd" }, h("span", { class: "cmd__prompt", "aria-hidden": "true" }, "$"), h("code", { class: "cmd__text" }, text), copyButton(text, { label: "Copy the command" }));
}

// What a place says when it holds nothing: one line, and a hint after it
export function empty(text, hint) {
  return h("div", { class: "empty" }, h("p", { class: "empty__text" }, text), hint ? h("p", { class: "empty__hint" }, hint) : null);
}

export function errorState(problem, retry) {
  return h(
    "div",
    { class: "empty empty--error", role: "alert" },
    h("p", { class: "empty__text" }, h("span", { class: "empty__label" }, "error"), " ", problem.message || String(problem)),
    retry ? h("button", { class: "btn", type: "button", on: { click: retry } }, "retry") : null,
  );
}

// A terminal's cursor, waiting for what comes next: what is still being
// read
export function cursor() {
  return h("span", { class: "loading__cursor", "aria-hidden": "true" });
}

export function loading(label = "loading") {
  return h("p", { class: "loading", role: "status", "aria-live": "polite" }, label, cursor());
}

// A list of facts, a term and its value each
export function facts(rows) {
  return h(
    "dl",
    { class: "facts" },
    rows.filter(Boolean).map(([term, value]) => h("div", { class: "facts__row" }, h("dt", { class: "facts__term" }, term), h("dd", { class: "facts__value" }, value))),
  );
}

// Tabs, as the ARIA pattern has them: arrows move between them, the panel
// follows the selection. cards: each tab a card that says what its panel
// holds, an item's detail under its label and count, in its tone.
// update(items) says the items anew: the tabs change in place, and the
// panel shown is drawn again, unless its item is to keep it (keep).
export function tabs(items, { selected, onSelect, label, cards = false }) {
  const list = h("div", { class: ["tabs", cards && "tabs--cards"], role: "tablist", "aria-label": label });
  const panels = h("div", { class: "tab-panels" });
  const ids = items.map(() => uid("tab"));
  const heads = [];
  let given = items;
  let current = Math.max(0, items.findIndex((item) => item.id === selected));

  const select = (at, focus = false) => {
    current = at;
    Array.from(list.children).forEach((tab, index) => {
      const on = index === at;
      tab.setAttribute("aria-selected", on ? "true" : "false");
      if (on) tab.setAttribute("aria-controls", `${ids[index]}-panel`);
      else tab.removeAttribute("aria-controls");
      tab.tabIndex = on ? 0 : -1;
      if (on && focus) tab.focus();
    });
    const shown = h("div", { class: "tab-panel", role: "tabpanel", id: `${ids[at]}-panel`, "aria-labelledby": ids[at], tabindex: "0" });
    replace(panels, shown);
    given[at].render(shown);
    if (onSelect) onSelect(given[at].id);
  };

  const mark = () =>
    given.forEach((item, at) => {
      const { count, detail } = heads[at];
      const counted = item.count !== undefined && item.count !== null;
      // A card keeps the line of its count, empty, for its label to stand
      // where those of the others do
      count.hidden = !counted && !cards;
      count.textContent = counted ? fmt.count(item.count) : cards ? "\u00a0" : "";
      if (detail) {
        detail.className = ["tab__detail", item.tone && `tab__detail--${item.tone}`].filter(Boolean).join(" ");
        detail.textContent = item.detail || "\u00a0";
      }
    });

  items.forEach((item, at) => {
    const count = h("span", { class: "tab__count" });
    const detail = cards ? h("span", { class: "tab__detail" }) : null;
    heads.push({ count, detail });
    const tab = h("button", { class: "tab", role: "tab", type: "button", id: ids[at] }, cards ? h("span", { class: "tab__head" }, h("span", { class: "tab__label" }, item.label), count) : [item.label, count], detail);
    tab.addEventListener("click", () => select(at));
    tab.addEventListener("keydown", (event) => {
      const moves = { ArrowRight: 1, ArrowLeft: -1 };
      if (event.key in moves) {
        event.preventDefault();
        select((current + moves[event.key] + items.length) % items.length, true);
      } else if (event.key === "Home") {
        event.preventDefault();
        select(0, true);
      } else if (event.key === "End") {
        event.preventDefault();
        select(items.length - 1, true);
      }
    });
    list.appendChild(tab);
  });
  mark();
  select(current);
  return {
    element: h("div", { class: "tabs-root" }, list, panels),
    update(next) {
      given = next;
      mark();
      if (given[current].keep) return;
      const inside = panels.contains(document.activeElement);
      select(current);
      if (inside) panels.firstChild.focus({ preventScroll: true });
    },
  };
}

const absent = (value) => value === null || value === undefined || value === "";

// A table whose columns sort, each by a value of its own. Rows that lead
// somewhere are links, in the cell of the column marked link (the first
// without one), the whole row takes a click, and j and k move between
// them (see app.js). Each row is made once for what it shows and kept by
// its key: a filter, a sort or new rows move the rows there are, made
// again are only those whose item says something else, and the row the
// reader is on keeps the focus. With onSort, the rows are shown in the
// order given, and a column chosen is told to it, for the server to put
// them in order (see pagedTable).
export function dataTable({ columns, rows, sortBy, descending = true, rowHref, rowKey, rowClass, caption, empty: emptyText, compact = false, onSort }) {
  let key = sortBy ?? columns[0].id;
  let down = descending;
  let current = rows;
  let chosen = () => true;
  const keyOf = rowKey || ((row) => row.id);
  const linkAt = Math.max(0, columns.findIndex((each) => each.link));
  const made = new Map();
  const table = h("table", { class: ["table", compact && "table--compact"] });
  if (caption) table.appendChild(h("caption", { class: "visually-hidden" }, caption));
  const head = h("thead");
  const body = h("tbody");
  table.append(head, body);

  const cellOf = (content) => (Array.isArray(content) ? content : [content]).filter((part) => part !== null && part !== undefined && part !== false).map((part) => (part instanceof Node ? part : document.createTextNode(String(part))));

  const sorted = (list) => {
    if (onSort) return list;
    const column = columns.find((each) => each.id === key) || columns[0];
    const value = column.sort || ((row) => row[column.id]);
    const keyed = list.map((row) => [value(row), row]);
    keyed.sort(([left], [right]) => {
      const order = left === right ? 0 : absent(left) ? 1 : absent(right) ? -1 : left < right ? -1 : 1;
      // Rows without a value stay last, whichever way it sorts
      return absent(left) || absent(right) ? order : down ? -order : order;
    });
    return keyed.map(([, row]) => row);
  };

  // What a row says, to tell one that changed from one given again
  const saidOf = (row) => {
    try {
      return JSON.stringify(row);
    } catch {
      return row;
    }
  };

  const rowOf = (row) => {
    const id = String(keyOf(row));
    const said = saidOf(row);
    const seen = made.get(id);
    if (seen && seen.said === said) return seen.element;
    const href = rowHref ? rowHref(row) : null;
    const tr = h("tr", { class: [href && "row-link", rowClass && rowClass(row)], dataset: href ? { row: "", key: id } : { key: id } });
    columns.forEach((each, at) => {
      const td = h("td", { class: [each.numeric && "num", each.className] });
      const content = cellOf(each.cell(row));
      if (at === linkAt && href) td.appendChild(h("a", { class: "row-link__anchor", href }, content));
      else td.append(...content);
      tr.appendChild(td);
    });
    if (href) {
      tr.addEventListener("click", (event) => {
        if (event.target.closest("a, button") || window.getSelection().toString()) return;
        location.hash = href.slice(1);
      });
    }
    made.set(id, { said, element: tr });
    return tr;
  };

  // The head is made once: a sort changes it in place, and the button
  // pressed keeps the focus
  const heads = [];
  const markHead = () => {
    for (const { id, th, button, arrow } of heads) {
      const active = id === key;
      th.setAttribute("aria-sort", active ? (down ? "descending" : "ascending") : "none");
      button.classList.toggle("th-sort--active", active);
      arrow.textContent = active ? (down ? "↓" : "↑") : "";
    }
  };
  const drawHead = () => {
    const cells = columns.map((each) => {
      const th = h("th", { scope: "col", class: [each.numeric && "num", each.className] });
      if (each.sortable === false) {
        th.textContent = each.label;
        return th;
      }
      const arrow = h("span", { class: "th-sort__arrow", "aria-hidden": "true" });
      const button = h(
        "button",
        {
          class: "th-sort",
          type: "button",
          on: {
            click: () => {
              if (key === each.id) down = !down;
              else {
                key = each.id;
                down = each.numeric !== false && each.text !== true;
              }
              markHead();
              if (onSort) onSort(key, down);
              else drawBody();
            },
          },
        },
        each.label,
        arrow,
      );
      th.appendChild(button);
      heads.push({ id: each.id, th, button, arrow });
      return th;
    });
    replace(head, h("tr", null, cells));
    markHead();
  };

  const drawBody = () => {
    const shown = sorted(current.filter((row) => chosen(row)));
    if (!shown.length) {
      replace(body, h("tr", null, h("td", { colspan: String(columns.length), class: "table__empty" }, (typeof emptyText === "function" ? emptyText() : emptyText) || "nothing here yet")));
      return 0;
    }
    const focused = body.contains(document.activeElement) ? document.activeElement.closest("tr")?.dataset.key : undefined;
    const elements = shown.map(rowOf);
    let before = body.firstChild;
    for (const element of elements) {
      if (element !== before) body.insertBefore(element, before);
      before = element.nextSibling;
    }
    while (before) {
      const next = before.nextSibling;
      before.remove();
      before = next;
    }
    // The row the reader was on, made again or moved, keeps the focus
    if (focused !== undefined && !body.contains(document.activeElement)) {
      const again = elements.find((element) => element.dataset.key === focused);
      const target = again && again.querySelector("a[href], button");
      if (target) target.focus({ preventScroll: true });
    }
    return shown.length;
  };

  drawHead();
  drawBody();
  return {
    element: h("div", { class: "table-wrap" }, table),
    // New rows from the stream, the sort and the filter kept
    update(next) {
      current = next;
      const keys = new Set(next.map((row) => String(keyOf(row))));
      for (const id of made.keys()) if (!keys.has(id)) made.delete(id);
      return drawBody();
    },
    // Show only the rows a test takes: how many it took
    filter(test) {
      chosen = test || (() => true);
      return drawBody();
    },
  };
}

const toasts = () => document.getElementById("toasts");

function toast(message, tone = "neutral") {
  const region = toasts();
  if (!region) return;
  const item = h("div", { class: ["toast", `toast--${tone}`] }, h("span", { class: "toast__glyph", "aria-hidden": "true" }), h("span", null, message));
  region.appendChild(item);
  setTimeout(() => item.classList.add("toast--leaving"), 2400);
  setTimeout(() => item.remove(), 2800);
}

// The head of a page: where it is, as a path of links, then its title,
// what it is in a word, and a line of what is known of it
export function pageHeader({ crumbs = [], title, status: badge, meta, actions }) {
  return h(
    "header",
    { class: "head" },
    crumbs.length
      ? h(
          "nav",
          { class: "crumbs", "aria-label": "Breadcrumb" },
          h(
            "ol",
            null,
            crumbs.map(([label, href]) => h("li", { class: "crumbs__item" }, href ? h("a", { href }, label) : h("span", { "aria-current": "page" }, label))),
          ),
        )
      : null,
    h("div", { class: "head__main" }, h("h1", { class: "head__title" }, title), badge || null, actions ? h("div", { class: "head__actions" }, actions) : null),
    meta ? h("div", { class: "head__meta" }, meta) : null,
  );
}

// Keys as they are pressed, one after the other
export function keys(...pressed) {
  return h("span", { class: "keys" }, pressed.map((one) => h("kbd", { class: "kbd" }, one)));
}

// A modal dialog, the one every overlay is: focus held in it (Tab goes
// round), Escape and the backdrop close it, and focus goes back to where
// it was once it closes.
export function dialog({ label, className, content, initialFocus, onClose }) {
  const opener = document.activeElement;
  const box = h("div", { class: ["dialog", className], role: "dialog", "aria-modal": "true", "aria-label": label, tabindex: "-1" }, content);
  const backdrop = h("div", { class: "backdrop" }, box);
  let closed = false;
  const focusable = () => Array.from(box.querySelectorAll("a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])")).filter((one) => !one.closest("[hidden]"));
  const close = () => {
    if (closed) return;
    closed = true;
    document.removeEventListener("keydown", onKey, true);
    backdrop.remove();
    document.body.classList.remove("has-dialog");
    if (onClose) onClose();
    if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus({ preventScroll: true });
  };
  const onKey = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === "Tab") {
      const all = focusable();
      if (!all.length) {
        event.preventDefault();
        box.focus();
        return;
      }
      const first = all[0];
      const last = all[all.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  };
  backdrop.addEventListener("mousedown", (event) => {
    if (event.target === backdrop) close();
  });
  document.addEventListener("keydown", onKey, true);
  document.body.classList.add("has-dialog");
  document.body.appendChild(backdrop);
  (initialFocus || focusable()[0] || box).focus();
  return { element: box, close };
}
