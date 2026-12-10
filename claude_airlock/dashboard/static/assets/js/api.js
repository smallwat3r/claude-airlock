// The dashboard's API and its stream of events. Same origin only, with the
// cookie the first page set: a request never carries the key itself.

const API = "/api/v1";

export class Locked extends Error {}

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export async function get(path, { signal } = {}) {
  let response;
  try {
    response = await fetch(API + path, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal,
    });
  } catch (problem) {
    if (problem.name === "AbortError") throw problem;
    throw new ApiError(0, "The dashboard is not answering. Is it still running?");
  }
  if (response.status === 401) throw new Locked("locked");
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (!response.ok) {
    throw new ApiError(response.status, (body && body.error) || `The dashboard answered ${response.status}`);
  }
  return body;
}

// The query of a request: a list is its name once for each value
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

// The stream of what the running sessions do. The browser opens it again
// by itself when it drops, after the wait the server asks for; status
// says whether it is open, connecting or closed for good (locked).
export class Stream {
  constructor({ onMessage, onStatus }) {
    this.onMessage = onMessage;
    this.onStatus = onStatus;
    this.source = null;
  }

  open() {
    this.close();
    this.onStatus("connecting");
    const source = new EventSource(`${API}/stream`);
    this.source = source;
    source.addEventListener("open", () => this.onStatus("live"));
    for (const kind of ["runs", "activity", "note"]) {
      source.addEventListener(kind, (event) => {
        let data;
        try {
          data = JSON.parse(event.data);
        } catch {
          return;
        }
        this.onMessage(kind, data);
      });
    }
    source.addEventListener("error", async () => {
      if (source.readyState === EventSource.CLOSED) {
        // Closed for good: locked, or too many pages open. Ask which.
        this.onStatus("closed");
        try {
          await get("/meta");
          setTimeout(() => this.open(), 5000);
        } catch (problem) {
          if (problem instanceof Locked) this.onStatus("locked");
          else setTimeout(() => this.open(), 5000);
        }
      } else {
        this.onStatus("connecting");
      }
    });
  }

  close() {
    if (this.source) this.source.close();
    this.source = null;
  }
}
