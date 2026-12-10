// What the pages share, as signals a page reads and is drawn again by as
// they change: the runs as the stream last said them, the latest activity
// of the running sessions, the notes of following them, whether the
// stream is open, and the name of each project.

import { batch, signal } from "@preact/signals";

/** @import { Connection } from "./api.js" */
/** @import { ActivityItem, Note, ProjectRef, RunsPayload } from "./types" */

/**
 * An event of activity as it is kept: with its number in the order the
 * stream told of it, which is its key
 * @typedef {ActivityItem & { seq: number }} Activity
 */

/**
 * A note as it is kept, with when it came
 * @typedef {Note & { at: number }} KeptNote
 */

// The most events of activity kept for the feed, and of notes
const MOST_ACTIVITY = 300;
const MOST_NOTES = 50;

export const runs = signal(/** @type {RunsPayload | null} */ (null));
// The latest first, see addActivity
export const activity = signal(/** @type {readonly Activity[]} */ ([]));
export const notes = signal(/** @type {readonly KeptNote[]} */ ([]));
export const connection = signal(/** @type {Connection} */ ("connecting"));
// The name of each project by its slug, as the runs and the list of
// projects said it
export const names = signal(/** @type {ReadonlyMap<string, string>} */ (new Map()));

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

let told = 0;

// The latest first by when each happened, not by when the stream told
// of it: what is read of a sandbox, its health, can come after what
// its transcript said later. Of those of the same time, the last told
// first. One older than all those kept, when they are as many as are
// kept, is not.
/** @param {ActivityItem} item */
export function addActivity(item) {
  told += 1;
  const kept = activity.value;
  const at = kept.findIndex((one) => !(happened(one) > happened(item)));
  const place = at < 0 ? kept.length : at;
  if (place >= MOST_ACTIVITY) return;
  const next = [...kept.slice(0, place), { ...item, seq: told }, ...kept.slice(place)];
  activity.value = next.length > MOST_ACTIVITY ? next.slice(0, MOST_ACTIVITY) : next;
}

/** @param {Note} note */
export function addNote(note) {
  notes.value = [{ ...note, at: Date.now() / 1000 }, ...notes.value].slice(0, MOST_NOTES);
}
