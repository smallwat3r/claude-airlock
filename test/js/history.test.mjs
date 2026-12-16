// The history of the projects in the page's own time (views/history/days.js):
// the hours the server sums gathered into the local days of a calendar
// that starts on a Monday and runs to today, a month at the least, the
// hours of the week, the groups a day's bar is split by, and the shades
// of the cells by the quarters of those that did something.

import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import {
  daysOf,
  LEAST_DAYS,
  MOST_GROUPS,
  OTHERS,
  ranked,
  shadeOf,
  shadesOf,
  shiftOf,
  weeksOf,
} from "/assets/js/views/history/days.js";
import { cellFor, monthNames } from "/assets/js/views/history/calendar.js";
import { dayNames, partsOf } from "/assets/js/views/history/spent.js";

const ZONE = process.env.TZ;
afterEach(() => {
  process.env.TZ = ZONE;
});

/**
 * An answer of the server with work and use rows as given
 * @param {{ shift?: number, work?: number[][], used?: number[][], projects?: string[], models?: string[] }} given
 */
function answerOf({ shift = 0, work = [], used = [], projects = ["api"], models = ["opus"] }) {
  return /** @type {any} */ ({
    schema: 1,
    at: 0,
    shift,
    since: 0,
    projects: projects.map((name) => ({ slug: `${name}-1`, name, path: `/p/${name}` })),
    models,
    work,
    used,
    conversations: 1,
    unpriced: 0,
    pending: 0,
  });
}

/** @param {string} iso */
const hourOf = (iso) => Date.parse(iso) / 3_600_000;

test("the shift is how far past a whole hour the time zone is, by quarters", () => {
  for (const [zone, shift] of [
    ["UTC", 0],
    ["Europe/London", 0],
    ["Asia/Kolkata", 30],
    ["America/St_Johns", 30],
    ["Asia/Kathmandu", 45],
  ]) {
    process.env.TZ = zone;
    assert.equal(shiftOf(new Date(Date.UTC(2026, 11, 1))), shift, zone);
  }
});

test("each hour falls on the local day it is in, the calendar from a Monday to today", () => {
  process.env.TZ = "Asia/Kolkata";
  // 20:00 UTC is 01:30 the next day in India: the hour shifted by half an
  // hour, as the page asked, starts at 19:30 UTC
  const hour = (Date.parse("2026-12-01T19:30:00Z") + 1800_000) / 3_600_000;
  const answer = answerOf({
    shift: 1800,
    work: [[hour, 0, 3600, 1200, 2, 10, 1]],
    used: [[hour, 0, 0, 4, 100, 10, 1000, 9000, 1.5, 3.25, 0]],
  });
  const days = daysOf(answer, new Date(Date.parse("2026-12-10T12:00:00Z")));
  const busy = days.days.filter((day) => day.did.worked > 0);
  assert.deepEqual(
    busy.map((day) => day.key),
    ["2026-12-02"],
  );
  assert.equal(days.first?.key, "2026-12-02");
  assert.equal(days.days[0]?.weekday, 0);
  assert.equal(days.days.at(-1)?.key, "2026-12-10");
  assert.ok(days.days.length >= LEAST_DAYS);
  // Wednesday, 01:00
  assert.equal(days.week[2]?.[1]?.worked, 1200);
  assert.equal(days.total.cost, 1.5);
  assert.equal(days.total.saved, 3.25);
  assert.equal(days.total.cached, 9000);
  assert.equal(days.projects[0]?.total.cost, 1.5);
  assert.equal(days.models[0]?.name, "opus");
});

test("a calendar of older records goes back to their first week", () => {
  process.env.TZ = "UTC";
  const answer = answerOf({ work: [[hourOf("2026-09-01T10:00:00Z"), 0, 60, 60, 1, 0, 0]] });
  const days = daysOf(answer, new Date(Date.parse("2026-12-10T12:00:00Z")));
  // Tuesday the first, from Monday the 31st of August
  assert.equal(days.days[0]?.key, "2026-08-31");
  const weeks = weeksOf(days.days);
  assert.ok(weeks.slice(0, -1).every((week) => week.length === 7));
  assert.equal(weeks.flat().length, days.days.length);
});

test("past the most groups, those that spent least are summed as the others", () => {
  process.env.TZ = "UTC";
  const names = ["a", "b", "c", "d", "e", "f", "g"];
  const hour = hourOf("2026-12-09T10:00:00Z");
  const answer = answerOf({
    projects: names,
    used: names.map((_, at) => [hour, at, 0, 1, 1, 1, 1, 1, at + 1, 0, 0]),
  });
  const days = daysOf(answer, new Date(Date.parse("2026-12-10T12:00:00Z")));
  const groups = ranked(new Map(days.projects.map((one) => [one.name, one])), (did) => did.cost);
  assert.equal(groups.length, MOST_GROUPS);
  assert.deepEqual(
    groups.map((one) => one.name),
    ["g", "f", "e", "d", OTHERS],
  );
  // a, b and c: 1 + 2 + 3
  assert.equal(groups.at(-1)?.total.cost, 6);
  const parts = partsOf(groups, (did) => did.cost);
  assert.deepEqual(
    parts.map((part) => part.swatch),
    [1, 2, 3, 4, "others"],
  );
  const day = days.days.find((one) => one.key === "2026-12-09");
  assert.ok(day);
  assert.equal(parts[0]?.of(day), 7);
});

test("a cell's shade is its quarter among the cells that did something", () => {
  const shades = shadesOf([0, 0, 1, 2, 3, 4, 5, 6, 7, 8]);
  assert.deepEqual(shades, [1, 3, 5, 7]);
  assert.equal(shadeOf(0, shades), 0);
  assert.equal(shadeOf(1, shades), 1);
  assert.equal(shadeOf(4, shades), 2);
  assert.equal(shadeOf(100, shades), 4);
  assert.deepEqual(shadesOf([0, 0]), []);
  assert.equal(shadeOf(1, []), 1);
});

test("the two grids sit side by side where they fit and one over the other where not", () => {
  assert.deepEqual(cellFor(1400, 5), { cell: 22, apart: false });
  const year = cellFor(1400, 53);
  assert.equal(year.apart, false);
  assert.ok(year.cell >= 11 && year.cell < 22);
  assert.equal(cellFor(420, 13).apart, true);
});

test("months and Mondays are named as far apart as there is room", () => {
  process.env.TZ = "UTC";
  const answer = answerOf({ work: [[hourOf("2026-09-01T10:00:00Z"), 0, 60, 60, 1, 0, 0]] });
  const days = daysOf(answer, new Date(Date.parse("2026-12-10T12:00:00Z")));
  const months = monthNames(weeksOf(days.days), 20);
  assert.deepEqual(
    months.map(([, name]) => name),
    ["sep", "oct", "nov", "dec"],
  );
  const named = dayNames(days.days, 4);
  assert.ok(named.every(([at]) => days.days[at]?.weekday === 0));
  assert.ok(
    named.every(([at], place) => place === 0 || (at - (named[place - 1]?.[0] ?? 0)) * 4 >= 56),
  );
});
