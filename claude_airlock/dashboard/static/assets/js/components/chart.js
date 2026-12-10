// Charts of a session's health over time: one measure each, on one axis,
// with its limit drawn as a line where it has one. A crosshair follows the
// pointer or the arrow keys and a tooltip says the values; the same data
// is one click away as a table.

import { h, replace, s, uid } from "../dom.js";
import * as fmt from "../format.js";

const MARGIN = { top: 8, right: 8, bottom: 18, left: 44 };
const HEIGHT = 136;

// Round steps for an axis, so its ticks read as numbers people use
function niceStep(span, ticks) {
  const raw = span / Math.max(1, ticks);
  const power = 10 ** Math.floor(Math.log10(raw));
  const fraction = raw / power;
  const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10;
  return nice * power;
}

// unit: what a tick is a round number of (a GiB for memory), 1 for none
function niceTicks(top, ticks = 4, unit = 1) {
  if (!(top > 0)) return [0, unit];
  const step = niceStep(top / unit, ticks) * unit;
  const values = [];
  for (let at = 0; at <= top + step * 0.001; at += step) values.push(at);
  if (values[values.length - 1] < top) values.push(values[values.length - 1] + step);
  return values;
}

// A line chart of one measure. series: [{name, values: [[t, v], ...]}], up
// to three, coloured in the fixed order; limit: a value drawn as a dashed
// line and named; format: how a value of the measure is written. It is
// made once and given new samples with update: what the reader chose (the
// table, the sample the crosshair is on) and the focus stay as they were.
function lineChart({ title, series, limit, limitLabel = "limit", format = fmt.count, empty = "no samples yet", unitMax, unit, scope }) {
  const id = uid("chart");
  const root = h("figure", { class: "chart", "aria-labelledby": `${id}-title` });
  const legend = h("div", { class: "chart__legend" });
  const toggle = h(
    "button",
    { class: "btn btn--sm", type: "button", "aria-pressed": "false", "aria-label": `${title}: show as a table`, title: "Show the values as a table" },
    "table",
  );
  const body = h("div", { class: "chart__body" });
  root.append(h("figcaption", { class: "chart__head" }, h("span", { class: "chart__title", id: `${id}-title` }, title), legend, toggle), body);

  // What is drawn, see measure, null with no sample
  let data = null;
  let asTable = false;
  let width = 0;
  // The time the crosshair is on, null when it is not shown
  let pointed = null;
  // The plot, made with the first samples and kept: its picture is drawn
  // anew, the element the keys are read on is not
  const tip = h("div", { class: "tooltip", role: "status", "aria-live": "polite", hidden: true });
  const wrap = h("div", { class: "chart__plot", tabindex: "0", "aria-label": `${title}, use the arrow keys to read the values` }, tip);
  let plot = null;

  const measure = (given, ceiling) => {
    const shown = given.filter((one) => one.values.some(([, v]) => fmt.isNumber(v)));
    if (!shown.length) return null;
    const times = Array.from(new Set(shown.flatMap((one) => one.values.map(([t]) => t)))).sort((a, b) => a - b);
    const valueAt = shown.map((one) => new Map(one.values.filter(([, v]) => fmt.isNumber(v))));
    const top = Math.max(fmt.isNumber(ceiling) ? ceiling : 0, fmt.isNumber(unitMax) ? unitMax : 0, ...shown.flatMap((one) => one.values.map(([, v]) => (fmt.isNumber(v) ? v : 0))));
    const ticks = niceTicks(top, 4, unit ? unit(top) : 1);
    return { shown, times, valueAt, ticks, yMax: ticks[ticks.length - 1] || 1, limit: ceiling };
  };

  const drawLegend = () => {
    const shown = data ? data.shown : [];
    const ceiling = data ? data.limit : undefined;
    replace(
      legend,
      shown.length > 1 ? shown.map((one, at) => h("span", { class: "legend-item" }, h("span", { class: ["legend-swatch", `legend-swatch--${at + 1}`], "aria-hidden": "true" }), one.name)) : null,
      fmt.isNumber(ceiling) ? h("span", { class: "legend-item" }, h("span", { class: "legend-swatch legend-swatch--limit", "aria-hidden": "true" }), `${limitLabel} ${format(ceiling)}`) : null,
    );
  };

  const drawTable = () => {
    const { shown, times, valueAt } = data;
    const rows = times.slice(-200).reverse();
    replace(
      body,
      h(
        "div",
        { class: "table-wrap chart__table" },
        h(
          "table",
          { class: "table table--compact" },
          h("caption", { class: "visually-hidden" }, `${title}, the latest ${rows.length} samples`),
          h("thead", null, h("tr", null, h("th", { scope: "col" }, "time"), shown.map((one) => h("th", { scope: "col", class: "num" }, one.name)))),
          h(
            "tbody",
            null,
            rows.map((t) => h("tr", null, h("td", { class: "num" }, fmt.time(t)), valueAt.map((values) => h("td", { class: "num" }, format(values.get(t)))))),
          ),
        ),
      ),
    );
  };

  const drawPlot = () => {
    const { shown, times, valueAt, ticks, yMax, limit: ceiling } = data;
    const plotWidth = Math.max(10, width - MARGIN.left - MARGIN.right);
    const plotHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
    const first = times[0];
    const last = times[times.length - 1];
    const span = last - first || 1;
    const x = (t) => MARGIN.left + ((t - first) / span) * plotWidth;
    const y = (v) => MARGIN.top + plotHeight - (v / yMax) * plotHeight;

    const svg = s("svg", {
      class: "chart__svg",
      viewBox: `0 0 ${width} ${HEIGHT}`,
      width,
      height: HEIGHT,
      role: "img",
      "aria-label": `${title}: ${shown.map((one) => `${one.name} latest ${format(one.values.filter(([, v]) => fmt.isNumber(v)).at(-1)?.[1])}`).join(", ")}${fmt.isNumber(ceiling) ? `, ${limitLabel} ${format(ceiling)}` : ""}`,
    });
    for (const tick of ticks) {
      svg.appendChild(s("line", { class: "chart__grid", x1: MARGIN.left, x2: MARGIN.left + plotWidth, y1: y(tick), y2: y(tick) }));
      svg.appendChild(s("text", { class: "chart__tick", x: MARGIN.left - 6, y: y(tick), "text-anchor": "end", "dominant-baseline": "middle" }, format(tick)));
    }
    svg.appendChild(s("line", { class: "chart__axis", x1: MARGIN.left, x2: MARGIN.left + plotWidth, y1: y(0), y2: y(0) }));
    const labels = span > 1 ? [first, first + span / 2, last] : [first];
    labels.forEach((t, at) => {
      const anchor = at === 0 ? "start" : at === labels.length - 1 ? "end" : "middle";
      svg.appendChild(s("text", { class: "chart__tick", x: x(t), y: HEIGHT - 4, "text-anchor": anchor }, fmt.time(t)));
    });
    if (fmt.isNumber(ceiling)) {
      svg.appendChild(s("line", { class: "chart__limit", x1: MARGIN.left, x2: MARGIN.left + plotWidth, y1: y(ceiling), y2: y(ceiling) }));
    }
    shown.forEach((one, at) => {
      const points = one.values.filter(([, v]) => fmt.isNumber(v));
      const d = points.map(([t, v], index) => `${index ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`).join("");
      if (at === 0 && shown.length === 1 && points.length > 1) {
        svg.appendChild(s("path", { class: "chart__area", d: `${d}L${x(points.at(-1)[0]).toFixed(1)},${y(0)}L${x(points[0][0]).toFixed(1)},${y(0)}Z` }));
      }
      svg.appendChild(s("path", { class: ["chart__line", `chart__line--${at + 1}`], d }));
      if (points.length) {
        const [t, v] = points.at(-1);
        svg.appendChild(s("circle", { class: ["chart__end", `chart__end--${at + 1}`], cx: x(t), cy: y(v), r: 3 }));
      }
    });

    const cross = s("g", { class: "chart__cross", visibility: "hidden" });
    const crossLine = s("line", { class: "chart__crossline", y1: MARGIN.top, y2: MARGIN.top + plotHeight });
    const dots = shown.map((_, at) => s("circle", { class: ["chart__dot", `chart__dot--${at + 1}`], r: 4 }));
    cross.append(crossLine, ...dots);
    svg.appendChild(cross);
    const hit = s("rect", { class: "chart__hit", x: MARGIN.left, y: MARGIN.top, width: plotWidth, height: plotHeight });
    svg.appendChild(hit);

    let index = -1;
    const show = (at) => {
      index = Math.max(0, Math.min(times.length - 1, at));
      const t = times[index];
      pointed = t;
      crossLine.setAttribute("x1", x(t));
      crossLine.setAttribute("x2", x(t));
      shown.forEach((_, which) => {
        const v = valueAt[which].get(t);
        dots[which].setAttribute("visibility", fmt.isNumber(v) ? "visible" : "hidden");
        if (fmt.isNumber(v)) {
          dots[which].setAttribute("cx", x(t));
          dots[which].setAttribute("cy", y(v));
        }
      });
      cross.setAttribute("visibility", "visible");
      replace(
        tip,
        h("div", { class: "tooltip__title" }, fmt.time(t)),
        shown.map((one, which) =>
          h("div", { class: "tooltip__row" }, h("span", { class: ["legend-swatch", `legend-swatch--${which + 1}`], "aria-hidden": "true" }), h("span", { class: "tooltip__name" }, one.name), h("span", { class: "tooltip__value" }, format(valueAt[which].get(t)))),
        ),
        fmt.isNumber(ceiling) ? h("div", { class: "tooltip__row tooltip__row--muted" }, h("span", { class: "legend-swatch legend-swatch--limit", "aria-hidden": "true" }), h("span", { class: "tooltip__name" }, limitLabel), h("span", { class: "tooltip__value" }, format(ceiling))) : null,
      );
      tip.hidden = false;
      const left = x(t);
      tip.classList.toggle("tooltip--left", left > width * 0.6);
      tip.style.setProperty("--tip-x", `${left}px`);
    };
    const hide = () => {
      cross.setAttribute("visibility", "hidden");
      tip.hidden = true;
      index = -1;
      pointed = null;
    };
    const nearest = (clientX) => {
      const box = svg.getBoundingClientRect();
      const scale = width / box.width;
      const t = first + (((clientX - box.left) * scale - MARGIN.left) / plotWidth) * span;
      let best = 0;
      for (let at = 1; at < times.length; at += 1) if (Math.abs(times[at] - t) < Math.abs(times[best] - t)) best = at;
      return best;
    };
    hit.addEventListener("pointermove", (event) => show(nearest(event.clientX)));
    hit.addEventListener("pointerleave", hide);
    plot = { show, hide, index: () => index, count: times.length };

    const old = wrap.querySelector("svg");
    if (old) wrap.replaceChild(svg, old);
    else wrap.insertBefore(svg, tip);
    if (body.firstChild !== wrap) replace(body, wrap);
    // The crosshair stays on the time it was on, or the nearest after
    if (pointed !== null) {
      const again = times.findIndex((t) => t >= pointed);
      show(again < 0 ? times.length - 1 : again);
    }
  };

  wrap.addEventListener("blur", () => plot && plot.hide());
  wrap.addEventListener("keydown", (event) => {
    if (!plot) return;
    const moves = { ArrowLeft: -1, ArrowRight: 1, Home: -Infinity, End: Infinity };
    if (event.key === "Escape") return plot.hide();
    if (!(event.key in moves)) return;
    event.preventDefault();
    const step = moves[event.key];
    const index = plot.index();
    plot.show(Number.isFinite(step) ? (index < 0 ? plot.count - 1 : index + step) : step < 0 ? 0 : plot.count - 1);
  });

  const draw = () => {
    if (!data) {
      replace(body, h("div", { class: "chart__empty" }, empty));
      return;
    }
    if (asTable) drawTable();
    else if (width) drawPlot();
  };

  const observer = new ResizeObserver((entries) => {
    const next = Math.floor(entries[0].contentRect.width);
    if (next > 0 && next !== width) {
      width = next;
      if (data && !asTable) drawPlot();
    }
  });
  if (scope) scope.observe(observer, body);
  else observer.observe(body);
  toggle.addEventListener("click", () => {
    asTable = !asTable;
    toggle.setAttribute("aria-pressed", String(asTable));
    replace(toggle, asTable ? "chart" : "table");
    toggle.setAttribute("aria-label", `${title}: show as ${asTable ? "a chart" : "a table"}`);
    toggle.title = asTable ? "Show the values as a chart" : "Show the values as a table";
    if (!asTable) width = width || Math.floor(body.getBoundingClientRect().width) || 600;
    draw();
  });

  const update = (next, ceiling, said) => {
    data = measure(next, ceiling);
    if (said !== undefined) empty = said;
    toggle.disabled = !data;
    drawLegend();
    draw();
  };
  update(series, limit);
  return { element: root, update };
}

// The largest of a list, a line each: its name, a bar of its share of the
// largest, and its figure, as a terminal histogram draws them. Past most,
// the rest come on a click of the line that counts them, and go again on
// another. open: whether they are shown, onOpen(open) told of a click,
// for a list drawn again to keep them as they were. all: how many there
// are, of a list given cut, those past it said at its end.
export function rankedBars(items, { format = fmt.count, label, most = 8, tone, open = false, onOpen, all = items.length } = {}) {
  // Of the whole list, for a bar not to change as the rest come
  const top = Math.max(1, ...items.map((item) => item.value));
  const line = (item) =>
    h(
      "li",
      { class: "ranked__item", title: item.title || item.name },
      h("span", { class: "ranked__name" }, item.name),
      h("span", { class: "ranked__track", "aria-hidden": "true" }, h("span", { class: ["ranked__fill", tone && `ranked__fill--${tone}`], style: { width: `${Math.max(2, (item.value / top) * 100).toFixed(1)}%` } })),
      h("span", { class: "ranked__value" }, format(item.value)),
    );
  const list = h("ol", { class: "ranked", "aria-label": label }, items.slice(0, most).map(line));
  const unlisted = all - items.length;
  const note = unlisted > 0 ? h("span", null, `${fmt.count(unlisted)} not listed`) : null;
  if (items.length <= most) {
    if (note) list.appendChild(h("li", { class: "ranked__more" }, note));
    return list;
  }
  const toggle = h("button", { class: "btn btn--sm", type: "button" });
  const end = h("li", { class: "ranked__more" }, toggle, note);
  // Made on the first click alone, and kept
  let rest = null;
  const show = (on) => {
    if (on) {
      rest ??= items.slice(most).map(line);
      end.before(...rest);
    } else if (rest) rest.forEach((one) => one.remove());
    toggle.setAttribute("aria-expanded", String(on));
    toggle.textContent = on ? "fewer" : `+${fmt.count(items.length - most)} more`;
  };
  toggle.addEventListener("click", () => {
    const on = toggle.getAttribute("aria-expanded") !== "true";
    show(on);
    // Folded, the button comes up the page: kept in view
    if (!on) toggle.scrollIntoView({ block: "nearest" });
    if (onOpen) onOpen(on);
  });
  list.appendChild(end);
  show(open);
  return list;
}

// Memory is read in the binary units its limits are set in
const memoryUnit = (top) => (top >= 2 ** 30 ? 2 ** 30 : top >= 2 ** 20 ? 2 ** 20 : 1);

// The health of a session, as charts: memory, CPU and processes, each
// against its limit. update(points, empty) gives them new samples, and
// what each says without any.
export function healthBoard(points, { empty, scope } = {}) {
  const charts = [
    lineChart({ title: "memory", series: [], format: fmt.memory, unit: memoryUnit, empty, scope }),
    lineChart({ title: "cpu", series: [], limitLabel: "quota", format: (value) => fmt.percent(value), empty, scope }),
    lineChart({ title: "processes", series: [], format: fmt.count, empty, scope }),
  ];
  const update = (given, said) => {
    const latest = (name) => given.map((point) => point[name]).filter(fmt.isNumber).at(-1);
    const cpus = latest("cpus");
    const [memory, cpu, pids] = charts;
    memory.update([{ name: "used", values: given.map((point) => [point.t, point.memory]) }], latest("memory_limit"), said);
    cpu.update([{ name: "cpu", values: given.map((point) => [point.t, point.cpu]) }], fmt.isNumber(cpus) ? cpus * 100 : undefined, said);
    pids.update([{ name: "processes", values: given.map((point) => [point.t, point.pids]) }], latest("pids_limit"), said);
  };
  update(points, empty);
  return { element: h("div", { class: "chart-grid" }, charts.map((chart) => chart.element)), update };
}

// The same, drawn once
export function healthCharts(points, options = {}) {
  return healthBoard(points, options).element;
}
