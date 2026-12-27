// The dashboard's API and its stream of events. Same origin only, with the
// cookie the first page set: a request never carries the key itself. Each
// route is a function of its own, its answer typed as the server makes it
// (see types.d.ts).

/** @import { ActivityItem, CodeAnswer, CodeFile, CommandsPage, ConversationBrief, ConversationRecords, ConversationsPage, EventAnswer, EventsPage, IndexAnswer, Meta, Note, OverviewAnswer, PlacesPage, ProcessesAnswer, ProjectAnswer, ProjectsAnswer, ProjectStats, ReviewAnswer, ReviewedAnswer, RunAnswer, RunRecords, RunsPage, RunsPayload, StartAnswer, TimelineAnswer, TraceAnswer, TroublesAnswer, TurnsAnswer } from "./types" */

const API = "/api/v1";
// How long the stream waits to open again once closed for good, as when
// too many pages are open
const REOPEN_MS = 5000;
// The status of an answer that says what was asked for is still being
// read, how many times it is asked for again, a minute or so of a trace
// that takes long, and the seconds waited before each: what the answer
// names, within bounds a wrong one cannot hold a page by or spin it
const READING_STATUS = 503;
const READING_TRIES = 12;
const RETRY_SECONDS = { usual: 2, least: 1, most: 30 };

// What a request is refused with when the browser has not the key
export class Locked extends Error {
  constructor() {
    super("locked");
    this.name = "Locked";
  }
}

export class ApiError extends Error {
  /**
   * @param {number} status 0 when the dashboard did not answer
   * @param {string} message
   */
  constructor(status, message) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * Whether a problem is a request aborted, as by a page that went
 * @param {unknown} problem
 */
export const isAbort = (problem) =>
  problem instanceof DOMException && problem.name === "AbortError";

/**
 * Whether what went wrong is the dashboard saying there is no such thing
 * @param {unknown} problem
 */
export const isMissing = (problem) => problem instanceof ApiError && problem.status === 404;

// The status the dashboard refuses with what was asked of a trace it
// made again since
const STALE = 409;

// What the page itself finds to be of another trace than the one asked of
export class Stale extends ApiError {
  constructor() {
    super(STALE, "The trace was read again since its events were listed");
    this.name = "Stale";
  }
}

/**
 * Whether what went wrong is that what was asked for is of a trace made
 * again since: nothing wrong, the list it was taken from is to be read
 * again
 * @param {unknown} problem
 */
export const isStale = (problem) => problem instanceof ApiError && problem.status === STALE;

// Past these the server refuses a query: the names a key is given, and
// the free words (see MOST_NAMES of web/params.py, MOST_TEXTS of
// queries.py)
export const MOST_NAMES = 50;
export const MOST_TEXTS = 20;

/** @typedef {Record<string, string | number | boolean | null | undefined | readonly (string | number)[]>} Query */

/**
 * The query of a request: a list is its name once for each value, what
 * is empty or false is left out
 * @param {Query} params
 */
export function query(params) {
  const search = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "" || value === false) continue;
    if (Array.isArray(value)) for (const each of value) search.append(name, String(each));
    else search.set(name, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

// What a route of a conversation is refused with while its trace is still
// being read (see being_read of web/responses.py): not a failure, the
// answer comes to who asks again after the wait it names
class Reading extends ApiError {
  /**
   * @param {string} message
   * @param {number} wait In milliseconds
   */
  constructor(message, wait) {
    super(READING_STATUS, message);
    this.name = "Reading";
    this.wait = wait;
  }
}

/**
 * How long an answer says to wait before asking again, in milliseconds:
 * its Retry-After in seconds, within bounds, RETRY_SECONDS.usual where
 * it names none that can be read
 * @param {Response} response
 */
function retryAfter(response) {
  const seconds = Number(response.headers.get("Retry-After") ?? "");
  const within = Number.isFinite(seconds) && seconds > 0 ? seconds : RETRY_SECONDS.usual;
  return Math.min(RETRY_SECONDS.most, Math.max(RETRY_SECONDS.least, within)) * 1000;
}

/**
 * Wait so long, or until the request is aborted, as it is told then
 * @param {number} ms
 * @param {AbortSignal} [signal]
 */
const waited = (ms, signal) =>
  new Promise((resolve, reject) => {
    const aborted = () => {
      clearTimeout(timer);
      reject(signal?.reason);
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", aborted);
      resolve(undefined);
    }, ms);
    if (signal?.aborted) aborted();
    else signal?.addEventListener("abort", aborted, { once: true });
  });

/**
 * What the API answers to a path once, as JSON
 * @param {string} path
 * @param {AbortSignal} [signal]
 * @param {object} [sent] What is asked of a route that does something
 * @returns {Promise<unknown>}
 */
async function asked(path, signal, sent) {
  let response;
  try {
    response = await fetch(API + path, {
      credentials: "same-origin",
      ...(sent
        ? {
            method: "POST",
            headers: { Accept: "application/json", "Content-Type": "application/json" },
            body: JSON.stringify(sent),
          }
        : { headers: { Accept: "application/json" } }),
      cache: "no-store",
      signal,
    });
  } catch (problem) {
    if (isAbort(problem)) throw problem;
    throw new ApiError(0, "The dashboard is not answering. Is it still running?");
  }
  if (response.status === 401) throw new Locked();
  /** @type {unknown} */
  let body = null;
  try {
    body = await response.json();
  } catch (problem) {
    // Aborted as the answer came, as any request is: not an answer
    if (isAbort(problem)) throw problem;
  }
  if (!response.ok) {
    const said =
      body && typeof body === "object" && "error" in body && typeof body.error === "string"
        ? body.error
        : null;
    const message = said || `The dashboard answered ${response.status}`;
    const reading =
      response.status === READING_STATUS &&
      body !== null &&
      typeof body === "object" &&
      "reading" in body &&
      body.reading === true;
    throw reading
      ? new Reading(message, retryAfter(response))
      : new ApiError(response.status, message);
  }
  if (body === null)
    throw new ApiError(response.status, "The dashboard's answer could not be read");
  return body;
}

/**
 * The answer of the API to a path, as JSON. What is still being read is
 * asked for again by itself, after the wait its answer names, READING_TRIES
 * times: the page that asked shows it as being read all the while, then
 * what the dashboard said, to be tried again.
 * @param {string} path
 * @param {AbortSignal} [signal]
 * @returns {Promise<unknown>}
 */
async function get(path, signal) {
  for (let tries = 0; ; tries += 1) {
    try {
      return await asked(path, signal);
    } catch (problem) {
      if (!(problem instanceof Reading) || tries >= READING_TRIES) throw problem;
      await waited(problem.wait, signal);
    }
  }
}

/** @param {string} slug */
const projectPath = (slug) => `/projects/${encodeURIComponent(slug)}`;

/**
 * @param {string} slug
 * @param {string} id
 */
const conversationPath = (slug, id) =>
  `${projectPath(slug)}/conversations/${encodeURIComponent(id)}`;

// The routes of the API, each as the server answers it
export const api = {
  /** @param {AbortSignal} [signal] */
  meta: (signal) => /** @type {Promise<Meta>} */ (get("/meta", signal)),
  /** @param {AbortSignal} [signal] */
  overview: (signal) => /** @type {Promise<OverviewAnswer>} */ (get("/overview", signal)),
  /** @param {AbortSignal} [signal] */
  index: (signal) => /** @type {Promise<IndexAnswer>} */ (get("/index", signal)),
  /**
   * @param {Query} asked
   * @param {AbortSignal} [signal]
   */
  runs: (asked, signal) => /** @type {Promise<RunsPage>} */ (get(`/runs${query(asked)}`, signal)),
  /**
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  run: (id, signal) =>
    /** @type {Promise<RunAnswer>} */ (get(`/runs/${encodeURIComponent(id)}`, signal)),
  /**
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  runRecords: (id, signal) =>
    /** @type {Promise<RunRecords>} */ (get(`/runs/${encodeURIComponent(id)}/records`, signal)),
  /**
   * Start a session in a project, by the key of the terminals
   * @param {string} slug
   */
  start: (slug) =>
    /** @type {Promise<StartAnswer>} */ (asked("/sessions", undefined, { start: slug })),
  /** @param {AbortSignal} [signal] */
  projects: (signal) => /** @type {Promise<ProjectsAnswer>} */ (get("/projects", signal)),
  /**
   * @param {string} slug
   * @param {AbortSignal} [signal]
   */
  project: (slug, signal) => /** @type {Promise<ProjectAnswer>} */ (get(projectPath(slug), signal)),
  /**
   * @param {string} slug
   * @param {AbortSignal} [signal]
   */
  projectStats: (slug, signal) =>
    /** @type {Promise<ProjectStats>} */ (get(`${projectPath(slug)}/stats`, signal)),
  /**
   * The files of a project as they are on disk
   * @param {string} slug
   * @param {AbortSignal} [signal]
   */
  code: (slug, signal) =>
    /** @type {Promise<CodeAnswer>} */ (get(`${projectPath(slug)}/code`, signal)),
  /**
   * What one of them holds, by its path below the project
   * @param {string} slug
   * @param {string} path
   * @param {AbortSignal} [signal]
   */
  codeFile: (slug, path, signal) =>
    /** @type {Promise<CodeFile>} */ (
      get(`${projectPath(slug)}/code/file${query({ path })}`, signal)
    ),
  /**
   * @param {string} slug
   * @param {Query} asked
   * @param {AbortSignal} [signal]
   */
  conversations: (slug, asked, signal) =>
    /** @type {Promise<ConversationsPage>} */ (
      get(`${projectPath(slug)}/conversations${query(asked)}`, signal)
    ),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  trace: (slug, id, signal) =>
    /** @type {Promise<TraceAnswer>} */ (get(conversationPath(slug, id), signal)),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  brief: (slug, id, signal) =>
    /** @type {Promise<ConversationBrief>} */ (get(`${conversationPath(slug, id)}/brief`, signal)),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  conversationRecords: (slug, id, signal) =>
    /** @type {Promise<ConversationRecords>} */ (
      get(`${conversationPath(slug, id)}/records`, signal)
    ),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {Query} asked
   * @param {AbortSignal} [signal]
   */
  events: (slug, id, asked, signal) =>
    /** @type {Promise<EventsPage>} */ (
      get(`${conversationPath(slug, id)}/events${query(asked)}`, signal)
    ),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {Query} asked
   * @param {AbortSignal} [signal]
   */
  commands: (slug, id, asked, signal) =>
    /** @type {Promise<CommandsPage>} */ (
      get(`${conversationPath(slug, id)}/commands${query(asked)}`, signal)
    ),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  processes: (slug, id, signal) =>
    /** @type {Promise<ProcessesAnswer>} */ (
      get(`${conversationPath(slug, id)}/processes`, signal)
    ),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  turns: (slug, id, signal) =>
    /** @type {Promise<TurnsAnswer>} */ (get(`${conversationPath(slug, id)}/turns`, signal)),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  timeline: (slug, id, signal) =>
    /** @type {Promise<TimelineAnswer>} */ (get(`${conversationPath(slug, id)}/timeline`, signal)),
  /**
   * The files a conversation changed, or that a turn of it did
   * @param {string} slug
   * @param {string} id
   * @param {number | null} turn
   * @param {AbortSignal} [signal]
   */
  review: (slug, id, turn, signal) =>
    /** @type {Promise<ReviewAnswer>} */ (
      get(`${conversationPath(slug, id)}/review${query({ turn })}`, signal)
    ),
  /**
   * What was changed in one of them, by its place, refused as stale as an
   * event is
   * @param {string} slug
   * @param {string} id
   * @param {number} place
   * @param {{ turn: number | null, made: number }} asked
   * @param {AbortSignal} [signal]
   */
  reviewed: (slug, id, place, asked, signal) =>
    /** @type {Promise<ReviewedAnswer>} */ (
      get(`${conversationPath(slug, id)}/review/${place}${query(asked)}`, signal)
    ),
  /**
   * @param {string} slug
   * @param {string} id
   * @param {AbortSignal} [signal]
   */
  troubles: (slug, id, signal) =>
    /** @type {Promise<TroublesAnswer>} */ (get(`${conversationPath(slug, id)}/troubles`, signal)),
  /**
   * The event at a place of the trace made then, as the list it was
   * taken from said: refused as stale (see isStale) once the trace was
   * made again, where the place may be another event's
   * @param {string} slug
   * @param {string} id
   * @param {number} index
   * @param {number | null} made
   * @param {AbortSignal} [signal]
   */
  event: (slug, id, index, made, signal) =>
    /** @type {Promise<EventAnswer>} */ (
      get(`${conversationPath(slug, id)}/events/${index}${query({ made })}`, signal)
    ),
  /**
   * @param {Query} asked
   * @param {AbortSignal} [signal]
   */
  network: (asked, signal) =>
    /** @type {Promise<PlacesPage>} */ (get(`/network${query(asked)}`, signal)),
};

// One request at a time, as a list makes them: a newer one aborts the
// one before, and the answer of one that is no longer the latest is
// dropped, so rows of an earlier query, sort or page never land on those
// of the latest
export class Latest {
  /** @type {AbortController | null} */
  #controller = null;
  #generation = 0;
  // Whether the latest is still waiting for its answer
  busy = false;

  /**
   * What the work came to, null for work aborted or overtaken by newer
   * work. Its problems are thrown, but an abort.
   * @template T
   * @param {(signal: AbortSignal) => Promise<T>} work
   * @returns {Promise<{ value: T } | null>}
   */
  async run(work) {
    this.#controller?.abort();
    const controller = new AbortController();
    this.#controller = controller;
    this.#generation += 1;
    const mine = this.#generation;
    this.busy = true;
    try {
      const value = await work(controller.signal);
      return mine === this.#generation ? { value } : null;
    } catch (problem) {
      if (isAbort(problem) || mine !== this.#generation) return null;
      throw problem;
    } finally {
      if (mine === this.#generation) this.busy = false;
    }
  }

  // No answer of what was asked so far is taken
  stop() {
    this.#generation += 1;
    this.#controller?.abort();
    this.#controller = null;
    this.busy = false;
  }
}

/** @typedef {"connecting" | "live" | "closed" | "locked"} Connection */

/**
 * @typedef {object} StreamHandlers
 * @property {(payload: RunsPayload) => void} onRuns
 * @property {(item: ActivityItem) => void} onActivity
 * @property {(note: Note) => void} onNote
 * @property {(connection: Connection) => void} onConnection
 */

// The stream of what the running sessions do. The browser opens it again
// by itself when it drops, after the wait the server asks for; the
// connection says whether it is open, connecting or closed for good
// (locked).
export class Stream {
  /** @type {EventSource | null} */
  #source = null;
  // Opening it again, once it closed
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  #timer = undefined;
  #handlers;

  /** @param {StreamHandlers} handlers */
  constructor(handlers) {
    this.#handlers = handlers;
  }

  open() {
    this.close();
    const handlers = this.#handlers;
    handlers.onConnection("connecting");
    const source = new EventSource(`${API}/stream`);
    this.#source = source;
    source.addEventListener("open", () => handlers.onConnection("live"));
    /**
     * @template T
     * @param {string} kind
     * @param {(data: T) => void} take
     */
    const on = (kind, take) =>
      source.addEventListener(kind, (event) => {
        let data;
        try {
          data = JSON.parse(event.data);
        } catch {
          return;
        }
        take(data);
      });
    on("runs", handlers.onRuns);
    on("activity", handlers.onActivity);
    on("note", handlers.onNote);
    source.addEventListener("error", async () => {
      if (source.readyState !== EventSource.CLOSED) {
        handlers.onConnection("connecting");
        return;
      }
      // Closed, the browser no longer tries again by itself: locked, or
      // too many pages open. Ask which, and open it again unless locked
      handlers.onConnection("closed");
      let locked = false;
      try {
        await api.meta();
      } catch (problem) {
        locked = problem instanceof Locked;
      }
      // Let go of meanwhile, or opened anew: no longer this one's to say
      if (this.#source !== source) return;
      if (locked) handlers.onConnection("locked");
      else this.#timer = setTimeout(() => this.open(), REOPEN_MS);
    });
  }

  close() {
    clearTimeout(this.#timer);
    this.#source?.close();
    this.#source = null;
  }
}

/**
 * Keep a stream open while its page is shown, and no longer. A browser
 * gives a host six connections and a stream holds one for as long as it
 * is open: six tabs left open, each with its stream, left none for a
 * request of any of them. A page out of sight lets go of its stream, and
 * opens it again as it is shown, when the server says the runs again at
 * once. missed(since): told as it opens again, with when it was let go
 * of, for the page to say what it did not follow.
 * @param {Pick<Stream, "open" | "close">} stream
 * @param {(since: number) => void} missed
 * @param {Pick<Document, "hidden" | "addEventListener">} [page]
 * @param {() => number} [clock] The time it is, the browser's unless given
 */
export function openWhileShown(stream, missed, page = document, clock = () => Date.now() / 1000) {
  // When the stream was let go of, null while it is open or was never
  let since = /** @type {number | null} */ (null);
  let open = false;
  const follow = () => {
    if (page.hidden === !open) return;
    open = !page.hidden;
    if (open) {
      stream.open();
      if (since !== null) missed(since);
      since = null;
    } else {
      stream.close();
      since = clock();
    }
  };
  page.addEventListener("visibilitychange", follow);
  follow();
}
