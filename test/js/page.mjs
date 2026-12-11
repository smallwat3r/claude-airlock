// What the dashboard's scripts need of a page for node to load them, for
// their tests: the import map of index.html, read from the page itself
// and resolved to the files the server gives for it, the scripts by the
// addresses the page loads them from (/assets/js/...), and what they read
// of a browser as they are loaded. Given to node before the tests:
//   node --import ./test/js/page.mjs --test test/js/*.test.mjs

import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";

// Where the server serves / from
const STATIC = new URL("../../claude_airlock/dashboard/static/", import.meta.url);
const IMPORT_MAP = /<script type="importmap">([\s\S]*?)<\/script>/;

/**
 * The file an address of the page is, as the server maps it
 * @param {string} address
 */
const served = (address) => new URL(`.${address}`, STATIC).href;

function importMap() {
  const page = readFileSync(new URL("index.html", STATIC), "utf8");
  const found = IMPORT_MAP.exec(page);
  if (!found?.[1]) throw new Error("index.html has no import map");
  /** @type {Record<string, string>} */
  const imports = JSON.parse(found[1]).imports;
  return new Map(Object.entries(imports));
}

const MAPPED = importMap();

registerHooks({
  resolve(specifier, context, nextResolve) {
    const address = MAPPED.get(specifier) ?? (specifier.startsWith("/assets/") ? specifier : null);
    if (address === null) return nextResolve(specifier, context);
    return { url: served(address), format: "module", shortCircuit: true };
  },
});

// The router reads where the page is as it is loaded
globalThis.location = /** @type {Location} */ ({ hash: "" });
// The store reads what the reader chose as it is loaded: a browser that
// refuses its storage, as node's has no file to keep it in, without a
// warning at each test file that it has none
Object.defineProperty(globalThis, "localStorage", {
  get() {
    throw new Error("no storage");
  },
  configurable: true,
});
// The reader's clock, for a day to start when the tests say wherever
// they run
process.env.TZ = "UTC";
