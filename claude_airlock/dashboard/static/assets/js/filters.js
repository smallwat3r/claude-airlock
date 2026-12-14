// The filters the pages lead into a conversation's events with (see
// EventQuery of queries.py): what follows an event to what is tied to
// it, the events of turns, of what they are and around one, and those a
// page finds by what went wrong, was flagged or was told.

// The flags of an event that is: finds it by, as the trace sets them on
// the event itself, never by what its text says, which is the session's
// to write: signs of planted instructions in what a call read (see FLAG
// of planted.py), a call on a file of secrets, one that acted outside the
// sandbox (the flags of outcomes.py), and an entry taken out of the
// transcript, or put in it, after the launcher copied it (REMOVED and
// PUT_IN of session_trace.py)
export const EVENT_FLAGS = Object.freeze(["planted", "secret", "outside", "removed", "put-in"]);

/**
 * The filter that follows an event to what is tied to it (see ties.py)
 * @param {string} value
 */
export const followQuery = (value) => `link:${value}`;

/**
 * Turns by their numbers, those that follow each other as a range from
 * the first to the last of them: 1-3 and 5 of 1, 2, 3 and 5. A zoom over
 * a thousand turns is one range, which the server takes as one value
 * (see MOST_NAMES of web/params.py).
 * @param {readonly number[]} numbers
 * @returns {string[]}
 */
export function turnRanges(numbers) {
  const sorted = [...new Set(numbers)].sort((one, other) => one - other);
  /** @type {[number, number][]} */
  const runs = [];
  for (const number of sorted) {
    const last = runs.at(-1);
    if (last && number === last[1] + 1) last[1] = number;
    else runs.push([number, number]);
  }
  return runs.map(([first, last]) => (first === last ? String(first) : `${first}-${last}`));
}

/**
 * The filter of the events of turns, by their numbers (see turns.py):
 * turn:3 of one, turn:1-3,5 of several, see turnRanges
 * @param {...number} numbers
 */
export const turnQuery = (...numbers) => `turn:${turnRanges(numbers).join(",")}`;

/**
 * The filter of the events around one, by its place (see NEAR_EVENTS of
 * views.py): what led to it and what came of it
 * @param {number} place
 */
export const nearQuery = (place) => `near:${place}`;

/**
 * The filter of the events of what they are, by name: what:hook of one,
 * what:mode,model of several
 * @param {...string} whats
 */
export const whatQuery = (...whats) => `what:${whats.join(",")}`;

// The filters the pages lead into the events with, by what they find:
// all that went wrong and the calls that failed; what was flagged, by
// the flag of each (see EVENT_FLAGS); and what a conversation was told
// and how it was set, by what each event is (see told.py)
export const EVENT_QUERY = Object.freeze({
  wrong: "is:wrong",
  failedCalls: "is:call is:wrong",
  planted: "is:planted",
  outsideSandbox: "is:outside",
  secrets: "is:secret",
  removed: "is:removed",
  putIn: "is:put-in",
  context: whatQuery("context"),
  skills: `${whatQuery("context")} "skills:"`,
  hooks: whatQuery("hook"),
  switches: whatQuery("mode", "model"),
  api: whatQuery("api"),
  memory: whatQuery("memory"),
  published: whatQuery("published"),
  remote: whatQuery("remote"),
});
