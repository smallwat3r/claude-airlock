// What of a running session calls for a look at once (components/alerts.js):
// which alerts the stream tells are said, a few at a time and the same
// not again for a while, and the page each leads to. And of the requests
// the egress proxy denied, the hosts a conversation's network says to add
// to its allowlist (AllowHint of views/conversation/net.js).

import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AlertGate,
  alertHref,
  BURST_MS,
  MOST_SAID,
  RECENT_SECONDS,
  SAID_AGAIN_MS,
  TONE,
} from "/assets/js/components/alerts.js";
import { AllowHint } from "/assets/js/views/conversation/net.js";

const NOW = 1796900000;

const told = (text, { t = NOW, kind = "denied", run = "r1", project = "web-1" } = {}) => ({
  project,
  conversation: null,
  run,
  event: { i: -1, t, who: "sandbox", what: "net", lines: [text] },
  alert: { kind, text },
});

/**
 * What a gate says of alerts, each the given milliseconds after the first
 * @param {AlertGate} gate
 * @param {[number, object][]} items
 */
const said = (gate, items) =>
  items.map(([after, item]) => gate.take(item, 1000 + after, NOW)?.text ?? null);

test("an event that calls for no look says nothing", () => {
  const gate = new AlertGate();
  assert.equal(gate.take({ ...told("x"), alert: null }, 1000, NOW), null);
  assert.equal(gate.held, 0);
});

test("what happened long before the stream told of it says nothing", () => {
  const gate = new AlertGate();
  assert.deepEqual(
    said(gate, [
      [0, told("old", { t: NOW - RECENT_SECONDS - 1 })],
      [0, told("lately", { t: NOW - RECENT_SECONDS })],
      [0, told("no time", { t: Number.NaN })],
    ]),
    [null, "lately", null],
  );
});

test("the same alert of the same session is said again only after a while", () => {
  const gate = new AlertGate();
  assert.deepEqual(
    said(gate, [
      [0, told("denied: a.test")],
      [1, told("denied: a.test")],
      [2, told("denied: a.test", { run: "r2" })],
      [3, told("denied: a.test", { kind: "health" })],
      [SAID_AGAIN_MS + 2, told("denied: a.test")],
    ]),
    ["denied: a.test", null, "denied: a.test", "denied: a.test", "denied: a.test"],
  );
  // The same again is no more held back: it is in the log
  assert.equal(gate.release(), 0);
});

test("past a few within a while the rest are counted, and said again after", () => {
  const gate = new AlertGate();
  const burst = Array.from({ length: MOST_SAID + 2 }, (_, at) => [at, told(`denied: h${at}`)]);
  const first = said(gate, burst);
  assert.deepEqual(first.slice(0, MOST_SAID), ["denied: h0", "denied: h1", "denied: h2"]);
  assert.deepEqual(first.slice(MOST_SAID), [null, null]);
  assert.equal(gate.release(), 2);
  assert.equal(gate.release(), 0);
  // Once the while is over, one more is said
  assert.deepEqual(said(gate, [[BURST_MS + 1, told("denied: later")]]), ["denied: later"]);
});

test("each alert leads to its conversation, its run, or its project", () => {
  const item = told("x");
  assert.equal(
    alertHref({ ...item, conversation: "0a1b" }),
    "#/projects/web-1/conversations/0a1b?q=is%3Awrong&tab=events",
  );
  assert.equal(alertHref(item), "#/runs/r1");
  assert.equal(alertHref({ ...item, run: null }), "#/projects/web-1");
});

test("a denial and a file of secrets are critical, the health a warning", () => {
  assert.deepEqual(TONE, { denied: "critical", secret: "critical", health: "warning" });
});

/**
 * The text of what a component draws, but of the components it draws,
 * which are not drawn here (findProps finds what they are given)
 * @param {unknown} node
 * @returns {string}
 */
function textOf(node) {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  const { type, props } = /** @type {{ type: unknown, props: Record<string, unknown> }} */ (node);
  if (typeof type === "function") return "";
  return textOf(props.children);
}

/**
 * The props of the elements and components a component draws that are
 * found so, the components it draws not drawn in turn
 * @param {unknown} node
 * @param {(props: Record<string, unknown>) => boolean} found
 */
function findProps(node, found) {
  if (node === null || typeof node !== "object") return [];
  if (Array.isArray(node)) return node.flatMap((one) => findProps(one, found));
  const { props } = /** @type {{ props: Record<string, unknown> }} */ (node);
  return [...(found(props) ? [props] : []), ...findProps(props.children, found)];
}

const network = (allowable, unlistable = 0) => ({ allowable, unlistable });

test("of no request denied the network says nothing of the allowlist", () => {
  assert.equal(AllowHint({ network: network([]) }), null);
});

test("the hosts the allowlist would let through are copied a line each", () => {
  const hint = AllowHint({ network: network(["files.pythonhosted.org", "pypi.org"], 2) });
  const text = textOf(hint);
  assert.match(text, /denied by the egress proxy, 2 hosts its allowlist would let through/);
  assert.match(text, /files\.pythonhosted\.org\npypi\.org/);
  assert.match(text, /docker\/allowed-domains\.txt/);
  assert.match(text, /2 requests denied that it would not let through/);
  const copied = findProps(hint, (props) => typeof props.text === "string").map((one) => one.text);
  assert.deepEqual(copied, ["files.pythonhosted.org\npypi.org\n", "claude-airlock --net-reload"]);
});

test("of denials it would not let through alone, those are said", () => {
  const text = textOf(AllowHint({ network: network([], 1) }));
  assert.match(text, /^! denied by the egress proxy1 request denied that it would not/);
  assert.doesNotMatch(text, /net-reload/);
});
