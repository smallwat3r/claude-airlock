// A table read from the API a page at a time. What it shows is filtered
// and put in order on the server (see queries.py), so a filter or a sort
// is of all there is, not of the rows shown. More rows come with the
// button under it, or, where it is the page's one list, as the end of it
// scrolls into view.

import { Locked, get, query } from "../api.js";
import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { dataTable, errorState, loading } from "./ui.js";

// The most rows the API gives at once, see MOST_PAGE of api.py
const MOST_PAGE = 500;
// How often a list is read again while the server still reads what its
// rows are made of
const PENDING_EVERY = 2500;

// How many rows of how many a list shows, all of them as one count, and
// of how many there are when a query left some out: "100/873 sessions,
// of 1,204". Without a name for them, the counts alone.
export function shownOf(shown, total, all, one = "", many = one ? `${one}s` : "") {
  const name = one ? ` ${total === 1 ? one : many}` : "";
  const counted = shown >= total ? `${fmt.count(total)}${name}` : `${fmt.count(shown)}/${fmt.count(total)}${name}`;
  return total === all ? counted : `${counted}, of ${fmt.count(all)}`;
}

// path: the route of the list. ask(): what the page asks of it now, its
// query as the API takes it. rowsOf(answer): the rows of an answer.
// onAnswer(answer, shown, reading): told of each answer, with how many
// rows are shown and whether it is still being read. endless: more rows
// as the end of the list comes into view. pending: of a list the server
// fills in as it reads in the background, count(answer) how many of what
// it is made of are not read yet, label what an empty list says then,
// and tries how many times a query is read again for them. The rest is
// the table's, see dataTable.
//
// One request at a time is the list's: a newer one aborts the one before
// and an answer that comes late is dropped, so rows of an earlier query,
// sort or page never land on those of the latest. More rows are not asked
// for while the list is read anew.
export function pagedTable({ path, ask, rowsOf, onAnswer, scope, page = 100, endless = false, pending = null, ...table }) {
  let rows = [];
  let next = 0;
  let total = 0;
  let sort = table.sortBy;
  let descending = table.descending ?? true;
  let controller = null;
  let generation = 0;
  let busy = false;
  let drawn = false;
  // Whether the latest answer is still being read, and how many times the
  // query was read again for it
  let reading = false;
  let tries = 0;
  let timer = 0;
  const keyOf = table.rowKey || ((row) => row.id);

  const body = h("div", null, loading("reading"));
  const problem = h("div", { class: "paged__problem" });
  const moreButton = h("button", { class: "btn btn--sm paged__more", type: "button", hidden: true }, "more");
  const sentinel = endless ? h("div", { class: "log-sentinel", "aria-hidden": "true" }) : null;

  const fetchPage = (offset, limit, signal) => get(`${path}${query({ ...ask(), sort, order: descending ? "desc" : "asc", offset, limit })}`, { signal });

  // Rows not shown twice: one that moved to a later page as others came
  const unique = (list, seen = new Set()) =>
    list.filter((row) => {
      const id = String(keyOf(row));
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    });

  // Whether the end of the list is in view, or as near as the observer
  // asks for more at
  const nearEnd = () => {
    if (!sentinel || !sentinel.isConnected || sentinel.offsetParent === null) return false;
    const box = sentinel.getBoundingClientRect();
    return box.top < window.innerHeight * 2 && box.bottom > 0;
  };

  const shown = (answer, got, offset, fresh) => {
    rows = fresh ? unique(got) : rows.concat(unique(got, new Set(rows.map((row) => String(keyOf(row))))));
    next = offset + got.length;
    total = answer.total;
    reading = Boolean(pending) && pending.count(answer) > 0 && tries < pending.tries;
    grid.update(rows);
    if (!drawn) {
      drawn = true;
      replace(body, grid.element);
    }
    moreButton.hidden = next >= total;
    replace(problem);
    if (onAnswer) onAnswer(answer, rows.length, reading);
    clearTimeout(timer);
    if (reading) {
      tries += 1;
      timer = setTimeout(reload, PENDING_EVERY);
    }
    // The end still in view after the rows came, as when a reload took
    // the place of a scroll, asks for more again
    if (endless) requestAnimationFrame(() => !busy && next < total && nearEnd() && more());
  };

  const run = async (work) => {
    if (controller) controller.abort();
    controller = new AbortController();
    generation += 1;
    const mine = generation;
    const latest = () => mine === generation;
    busy = true;
    try {
      await work(controller.signal, latest);
    } catch (error) {
      if (error.name === "AbortError" || !latest()) return;
      if (error instanceof Locked) {
        location.hash = "/locked";
        return;
      }
      replace(problem, errorState(error, () => run(work)));
    } finally {
      if (latest()) busy = false;
    }
  };

  // A new query: its first page, read again for what is still being read
  // as many times as the first query was
  const refresh = () => {
    tries = 0;
    clearTimeout(timer);
    return run(async (signal, latest) => {
      const answer = await fetchPage(0, page, signal);
      if (latest()) shown(answer, rowsOf(answer), 0, true);
    });
  };

  // The page after those shown, unless the list is being read
  const more = () => {
    if (busy || next >= total) return;
    run(async (signal, latest) => {
      const offset = next;
      const answer = await fetchPage(offset, page, signal);
      if (latest()) shown(answer, rowsOf(answer), offset, false);
    });
  };

  // The same query, as many rows as are shown, a page of MOST_PAGE at a
  // time, and put in their place at once: of a list that changed
  const reload = () =>
    run(async (signal, latest) => {
      const want = Math.max(page, next);
      let answer = await fetchPage(0, Math.min(MOST_PAGE, want), signal);
      let got = rowsOf(answer);
      while (got.length < want && got.length < answer.total) {
        const further = await fetchPage(got.length, Math.min(MOST_PAGE, want - got.length), signal);
        const extra = rowsOf(further);
        if (!extra.length) break;
        got = got.concat(extra);
        answer = further;
      }
      if (latest()) shown(answer, got, 0, true);
    });

  const grid = dataTable({
    ...table,
    empty: () => (reading ? loading(pending.label) : typeof table.empty === "function" ? table.empty() : table.empty),
    rows: [],
    onSort: (key, down) => {
      sort = key;
      descending = down;
      reload();
    },
  });

  moreButton.addEventListener("click", more);
  if (sentinel) {
    const observer = new IntersectionObserver((entries) => entries.some((entry) => entry.isIntersecting) && more(), { rootMargin: "0px 0px 100% 0px" });
    scope.observe(observer, sentinel);
  }
  scope.add(() => {
    generation += 1;
    clearTimeout(timer);
    if (controller) controller.abort();
  });
  refresh();
  return {
    element: h("div", { class: "paged" }, body, problem, sentinel, moreButton),
    refresh,
    reload,
  };
}
