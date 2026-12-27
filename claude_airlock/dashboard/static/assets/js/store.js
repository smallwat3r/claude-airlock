// What the pages share, as signals a page reads and is drawn again by as
// they change: the runs as the stream last said them, the latest activity
// of the running sessions, the notes of following them, whether the
// stream is open, the name of each project, the overlay open over the
// page, and how the reader chose to see events, kept for the pages opened
// after.

import { batch, signal } from "@preact/signals";
import { serverNow, toldAt } from "./clock.js";
import { keep, kept } from "./dom.js";

/** @import { Connection } from "./api.js" */
/** @import { ActivityItem, Note, ProjectRef, RunsPayload } from "./types" */

/**
 * An event of activity as it is kept: with its number in the order the
 * stream told of it, which is its key
 * @typedef {ActivityItem & { seq: number }} Activity
 */

/**
 * What can be open over a page: what is searched, the keys, or the
 * projects a session can be started in
 * @typedef {"palette" | "help" | "start"} Overlay
 */

/**
 * A note as it is kept, with when it came
 * @typedef {Note & { at: number }} KeptNote
 */

// The most events of activity kept for the feed, and of notes
const MOST_ACTIVITY = 300;
const MOST_NOTES = 50;
// How long the events the stream tells are gathered before the log
// changes for them, in milliseconds: no longer than goes unseen
const GATHER_MS = 100;

// Where the reader's choice of how events are drawn is kept, as the
// theme is: kept only where it is not the default
const GAPS_KEY = "airlock-event-gaps";

export const runs = signal(/** @type {RunsPayload | null} */ (null));
// The latest first, see withActivity
export const activity = signal(/** @type {readonly Activity[]} */ ([]));
export const notes = signal(/** @type {readonly KeptNote[]} */ ([]));
export const connection = signal(/** @type {Connection} */ ("connecting"));
// The name of each project by its slug, as the runs and the list of
// projects said it
export const names = signal(/** @type {ReadonlyMap<string, string>} */ (new Map()));

// The overlay open, one at a time
export const overlay = signal(/** @type {Overlay | null} */ (null));

// Whether each event says the time since the event before it, as it does
// once the reader asked for that (d)
export const gaps = signal(kept(GAPS_KEY) === "on");

/**
 * The address the sessions are typed into and started from, where that is
 * another than this page's: the browser of the host itself is at the
 * loopback, which has no key to them. Empty where it is this one, or none.
 */
export function elsewhere() {
  const at = runs.value?.host.terminals_at;
  return at && new URL(at).origin !== location.origin ? at : "";
}

// Say the time since the event before each, or no longer, for this page
// and those after
export function switchGaps() {
  const next = !gaps.value;
  gaps.value = next;
  keep(GAPS_KEY, next ? "on" : null);
}

/** @param {readonly Pick<ProjectRef, "slug" | "name">[]} projects */
export function nameProjects(projects) {
  const named = new Map(names.value);
  for (const project of projects) named.set(project.slug, project.name);
  if (
    named.size !== names.value.size ||
    projects.some((one) => names.value.get(one.slug) !== one.name)
  ) {
    names.value = named;
  }
}

/** @param {RunsPayload} payload */
export function setRuns(payload) {
  toldAt(payload.at);
  batch(() => {
    runs.value = payload;
    nameProjects(payload.runs.map((run) => run.project));
    if (payload.projects) nameProjects(payload.projects);
  });
}

// When an event of activity happened, one that does not say taken for
// the latest
/** @param {ActivityItem} item */
const happened = (item) => (Number.isFinite(item.event.t) ? item.event.t : Infinity);

/**
 * The activity kept with more of it, told in that order. The latest first
 * by when each happened, not by when the stream told of it: what is read
 * of a sandbox, its health, can come after what its transcript said
 * later. Of those of the same time, the last told first. One older than
 * all those kept, when they are as many as are kept, is not. Nor is one
 * that is kept already, from another following of its project: each
 * begins with the last events from before it. Two alike of the same
 * following are two events. The list given when nothing of the more is
 * kept.
 * @param {readonly Activity[]} kept
 * @param {readonly Activity[]} more
 * @returns {readonly Activity[]}
 */
export function withActivity(kept, more) {
  const next = [...kept];
  const tellers = new Map(kept.map((item) => [item.id, item.following]));
  let added = false;
  for (const item of more) {
    const teller = tellers.get(item.id);
    if (teller !== undefined && teller !== item.following) continue;
    const at = next.findIndex((one) => !(happened(one) > happened(item)));
    const place = at < 0 ? next.length : at;
    if (place >= MOST_ACTIVITY) continue;
    next.splice(place, 0, item);
    next.length = Math.min(next.length, MOST_ACTIVITY);
    tellers.set(item.id, item.following);
    added = true;
  }
  return added ? next : kept;
}

let told = 0;
// What the stream told since the log last changed, and whether it is
// due to change
/** @type {Activity[]} */
let gathered = [];
let due = false;
// Who is told of each event of activity as the stream tells it
/** @type {Set<(item: ActivityItem) => void>} */
const listeners = new Set();

/**
 * Be told of each event of activity as the stream tells it, not once the
 * log has it: until the function given back is called
 * @param {(item: ActivityItem) => void} listener
 * @returns {() => void}
 */
export function onActivity(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// The log changes once for all the stream told within GATHER_MS, not
// once for each event: the page draws its lines again at each change,
// and the server hands a page up to two thousand events at once, which
// drawn one by one would hold the page still for as many drawings.
/** @param {ActivityItem} item */
export function addActivity(item) {
  told += 1;
  for (const listener of listeners) listener(item);
  gathered.push({ ...item, seq: told });
  if (due) return;
  due = true;
  setTimeout(() => {
    const more = gathered;
    gathered = [];
    due = false;
    activity.value = withActivity(activity.value, more);
  }, GATHER_MS);
}

/** @param {Note} note */
export function addNote(note) {
  notes.value = [{ ...note, at: serverNow() }, ...notes.value].slice(0, MOST_NOTES);
}

// The note of when the page was last out of sight
/** @type {KeptNote | undefined} */
let absence;

/**
 * Note that the page was out of sight for a while, for what the log has
 * nothing of. One note of it, the latest in the place of the one before:
 * one for each return to the page pushed out what the server says once.
 * None for a moment, no longer than what the stream tells is gathered.
 * @param {Note} note
 * @param {number} seconds
 */
export function addAbsence(note, seconds) {
  if (seconds * 1000 <= GATHER_MS) return;
  notes.value = notes.value.filter((kept) => kept !== absence);
  addNote(note);
  absence = notes.value[0];
}
