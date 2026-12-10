// The pages, each at a route of the hash: #/runs/ID is a run's page, and
// what follows a ? its query (#/runs?q=status:running), which a page
// keeps in step with its filter so a search can be linked to. What a
// route takes from the hash is decoded and checked against what an id can
// be, anything else is the page that says there is no such page.

const SEGMENT = "([A-Za-z0-9_.~-]{1,400})";

const ROUTES = [
  ["overview", /^\/?$/],
  ["runs", /^\/runs\/?$/],
  ["run", new RegExp(`^/runs/${SEGMENT}/?$`)],
  ["projects", /^\/projects\/?$/],
  ["project", new RegExp(`^/projects/${SEGMENT}/?$`)],
  ["projectNetwork", new RegExp(`^/projects/${SEGMENT}/network/?$`)],
  ["network", /^\/network\/?$/],
  ["conversation", new RegExp(`^/projects/${SEGMENT}/conversations/${SEGMENT}/?$`)],
  ["locked", /^\/locked\/?$/],
];

const PARAMS = {
  run: ["run"],
  project: ["project"],
  projectNetwork: ["project"],
  conversation: ["project", "conversation"],
};

// The longest query a page takes from its link
const MOST_QUERY = 400;

function decoded(part) {
  try {
    return decodeURIComponent(part);
  } catch {
    return null;
  }
}

function parts(hash) {
  const raw = hash.replace(/^#/, "");
  const at = raw.indexOf("?");
  return at < 0 ? [raw, ""] : [raw.slice(0, at), raw.slice(at + 1)];
}

function resolve(hash) {
  const [rawPath, rawQuery] = parts(hash);
  const path = decoded(rawPath);
  const q = (new URLSearchParams(rawQuery).get("q") || "").slice(0, MOST_QUERY);
  // A path that is not encoded as a link is, is no page there is
  if (path === null) return { name: "missing", params: { q }, path: rawPath };
  for (const [name, pattern] of ROUTES) {
    const matched = pattern.exec(path);
    if (!matched) continue;
    const params = { q };
    (PARAMS[name] || []).forEach((key, at) => {
      params[key] = matched[at + 1];
    });
    return { name, params, path };
  }
  return { name: "missing", params: { q }, path };
}

// The link to a page, each part encoded, with a query where one is given
const withQuery = (path, q) => (q ? `#${path}?${new URLSearchParams({ q })}` : `#${path}`);

export const link = {
  overview: (q) => withQuery("/", q),
  runs: (q) => withQuery("/runs", q),
  run: (id) => `#/runs/${encodeURIComponent(id)}`,
  projects: (q) => withQuery("/projects", q),
  project: (slug, q) => withQuery(`/projects/${encodeURIComponent(slug)}`, q),
  projectNetwork: (slug, q) => withQuery(`/projects/${encodeURIComponent(slug)}/network`, q),
  network: (q) => withQuery("/network", q),
  conversation: (slug, id, q) => withQuery(`/projects/${encodeURIComponent(slug)}/conversations/${encodeURIComponent(id)}`, q),
};

// The query of the page as its link holds it now, as typed since it opened
export function currentQuery() {
  return resolve(location.hash).params.q;
}

// The query of the page as its link, set without going anywhere: the
// history keeps one entry for the page, whatever was typed
export function keepQuery(q) {
  const [path] = parts(location.hash);
  const next = withQuery(path || "/", q.trim());
  if (next !== (location.hash || "#/")) history.replaceState(history.state, "", next);
}

export class Router {
  constructor(onRoute) {
    this.onRoute = onRoute;
    this.current = null;
    window.addEventListener("hashchange", () => this.go());
  }

  go() {
    this.current = resolve(location.hash);
    this.onRoute(this.current);
  }
}
