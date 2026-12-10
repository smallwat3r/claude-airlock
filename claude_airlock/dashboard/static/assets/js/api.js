// The dashboard's API and its stream of events. Same origin only, with the
// cookie the first page set: a request never carries the key itself. Each
// route is a function of its own, its answer typed as the server makes it
// (see types.d.ts).

/** @import { ActivityItem, CommandsPage, ConversationsPage, EventAnswer, EventsPage, IndexAnswer, Meta, Note, OverviewAnswer, PlacesPage, ProjectAnswer, ProjectsAnswer, RunAnswer, RunsPage, RunsPayload, TraceAnswer } from "./types" */

const API = "/api/v1";
// How long the stream waits to open again once closed for good, as when
// too many pages are open
const REOPEN_MS = 5000;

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

/**
 * The answer of the API to a path, as JSON
 * @param {string} path
 * @param {AbortSignal} [signal]
 * @returns {Promise<unknown>}
 */
async function get(path, signal) {
  let response;
  try {
    response = await fetch(API + path, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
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
    throw new ApiError(response.status, said || `The dashboard answered ${response.status}`);
  }
  if (body === null)
    throw new ApiError(response.status, "The dashboard's answer could not be read");
  return body;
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
  /** @param {AbortSignal} [signal] */
  projects: (signal) => /** @type {Promise<ProjectsAnswer>} */ (get("/projects", signal)),
  /**
   * @param {string} slug
   * @param {AbortSignal} [signal]
   */
  project: (slug, signal) => /** @type {Promise<ProjectAnswer>} */ (get(projectPath(slug), signal)),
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
 */
export function openWhileShown(stream, missed, page = document) {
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
      since = Date.now() / 1000;
    }
  };
  page.addEventListener("visibilitychange", follow);
  follow();
}
