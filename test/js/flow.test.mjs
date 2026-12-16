// The flows from the projects to the hosts (components/flow.js): which
// nodes are shown and which are summed as one, how thick each band is and
// how much of it is red, what a label says in the room it has, and a
// click on a node of the page of the network (views/network.js), drawn in
// node's stand-in for a page (drawing.mjs).

import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { h, render } from "preact";
import {
  FlowChart,
  flowLayout,
  labelOf,
  MOST,
  nodeTitle,
  SHAPE,
  shownOf,
  valueSaid,
} from "/assets/js/components/flow.js";
import { toggledWord } from "/assets/js/views/network.js";
import { drawing, found, hasClass } from "./drawing.mjs";

/** @import { Flowed, Flows } from "../../claude_airlock/dashboard/static/assets/js/types" */

/**
 * What was carried, nothing but what is given
 * @param {Partial<Flowed>} given
 * @returns {Flowed}
 */
const carried = (given = {}) => ({
  connections: 1,
  bytes_out: 0,
  bytes_in: 0,
  failed: 0,
  denied: 0,
  sessions: 1,
  ...given,
});

/**
 * Flows of projects to hosts, each link [project, host, what it carried],
 * each project and host what its links carried in all
 * @param {string[]} projects
 * @param {string[]} hosts
 * @param {[number, number, Partial<Flowed>][]} links
 * @returns {Flows}
 */
function flowsOf(projects, hosts, links, left = { projects: 0, hosts: 0 }) {
  const made = links.map(([project, host, given]) => ({ project, host, ...carried(given) }));
  /** @param {(one: (typeof made)[number]) => boolean} of */
  const sum = (of) =>
    made.filter(of).reduce(
      (all, one) => ({
        connections: all.connections + one.connections,
        bytes_out: all.bytes_out + one.bytes_out,
        bytes_in: all.bytes_in + one.bytes_in,
        failed: all.failed + one.failed,
        denied: all.denied + one.denied,
        sessions: all.sessions + one.sessions,
      }),
      carried({ connections: 0, sessions: 0 }),
    );
  return {
    projects: projects.map((name, at) => ({
      slug: `${name}-1`,
      name,
      ...sum((one) => one.project === at),
    })),
    hosts: hosts.map((host, at) => ({
      host,
      named: true,
      ports: [443],
      ports_left_out: 0,
      ...sum((one) => one.host === at),
    })),
    links: made,
    projects_left_out: left.projects,
    hosts_left_out: left.hosts,
  };
}

test("all of a side are shown while they fit, else the wrong first, then the most", () => {
  const list = [carried({ bytes_in: 5 }), carried({ bytes_in: 9 }), carried({ bytes_in: 1 })];
  /** @param {Flowed} one */
  const bytes = (one) => one.bytes_in;
  assert.deepEqual(shownOf(list, 0, 3, 0, bytes), [0, 1, 2]);
  // The node of the others the server summed takes a place
  assert.deepEqual(shownOf(list, 2, 3, 0, bytes), [1, 0]);
  const wrong = [...list, carried({ denied: 1 })];
  assert.deepEqual(shownOf(wrong, 0, 3, 1, bytes), [3, 1]);
  // Never more of the wrong than leaves room for the node of the others
  const allWrong = list.map((one) => ({ ...one, failed: 1 }));
  assert.deepEqual(shownOf(allWrong, 1, 2, 4, bytes), [1]);
});

test("a label cuts its name and keeps its value where the name keeps a few letters", () => {
  assert.deepEqual(labelOf("pypi.org", "2 MB", 13), { name: "pypi.org", value: "2 MB" });
  assert.deepEqual(labelOf("files.pythonhosted.org", "2 MB", 13), {
    name: "files.p…",
    value: "2 MB",
  });
  // Too little room for both: the name alone
  assert.deepEqual(labelOf("files.pythonhosted.org", "122 MB", 9), {
    name: "files.py…",
    value: "",
  });
  assert.equal(valueSaid(1, "connections"), "1 conn");
  assert.equal(valueSaid(2048, "bytes"), "2 kB");
});

test("each band is as thick as its share, no thinner than the least, and nodes as their bands", () => {
  const flows = flowsOf(
    ["api", "web"],
    ["pypi.org", "github.com"],
    [
      [0, 0, { bytes_in: 300 }],
      [1, 0, { bytes_in: 100 }],
      [0, 1, { bytes_in: 0 }],
    ],
  );
  const layout = flowLayout(flows, "bytes", 900);
  assert.equal(layout.by, "bytes");
  const thick = new Map(
    layout.bands.map((band) => [`${band.from.name} ${band.to.name}`, band.width]),
  );
  const span = Math.max(SHAPE.leastSpan, 2 * SHAPE.perNode);
  assert.equal(thick.get("api pypi.org"), 300 * (span / 400));
  assert.equal(thick.get("web pypi.org"), 100 * (span / 400));
  assert.equal(thick.get("api github.com"), SHAPE.leastBand);
  const [api, web] = layout.left;
  assert.equal(api?.name, "api");
  assert.equal(api?.height, 300 * (span / 400) + SHAPE.leastBand);
  assert.equal(web?.name, "web");
  // The thickest drawn first
  assert.deepEqual(
    layout.bands.map((band) => band.width),
    [...layout.bands.map((band) => band.width)].sort((a, b) => b - a),
  );
  // Each node's bands leave it one under the other, from its top
  const fromApi = layout.bands.filter((band) => band.from === api).sort((a, b) => a.y0 - b.y0);
  assert.equal(fromApi[0]?.y0, api?.y);
  assert.equal(fromApi[1]?.y0, (api?.y ?? 0) + (fromApi[0]?.width ?? 0));
});

test("what failed or was denied is red at the foot of its band, by its share", () => {
  const flows = flowsOf(
    ["api"],
    ["db.test", "pypi.org"],
    [
      [0, 0, { connections: 3, failed: 3 }],
      [0, 1, { connections: 4, bytes_in: 400, denied: 1 }],
    ],
  );
  const layout = flowLayout(flows, "bytes", 900);
  const db = layout.bands.find((band) => band.to.name === "db.test");
  const pypi = layout.bands.find((band) => band.to.name === "pypi.org");
  // Of nothing carried, as thick as the least of one gone wrong, all red
  assert.equal(db?.width, SHAPE.leastWrong);
  assert.equal(db?.wrong, SHAPE.leastWrong);
  assert.equal(pypi?.wrong, (pypi?.width ?? 0) / 4);
  assert.ok(pypi?.wrongPath);
});

test("by the connections where no bytes were seen carried", () => {
  const flows = flowsOf(["api"], ["proxy.test"], [[0, 0, { connections: 4 }]]);
  assert.equal(flowLayout(flows, "bytes", 900).by, "connections");
});

test("past the most hosts the others are one node, and the server's others with them", () => {
  const hosts = Array.from({ length: MOST.hosts + 3 }, (_, at) => `h${at}.test`);
  const links = /** @type {[number, number, Partial<Flowed>][]} */ (
    hosts.map((_, at) => [0, at, { bytes_in: 100 - at }])
  );
  links.push([0, -1, { bytes_in: 7, connections: 2 }]);
  const flows = flowsOf(["api"], hosts, links, { projects: 0, hosts: 5 });
  const layout = flowLayout(flows, "bytes", 900);
  assert.equal(layout.right.length, MOST.hosts);
  const others = layout.right.at(-1);
  assert.equal(others?.more, 4 + 5);
  assert.equal(nodeTitle(/** @type {NonNullable<typeof others>} */ (others)), "9 more hosts");
  // The four hosts not shown and what the server summed
  const smallest = [11, 12, 13, 14].reduce((sum, at) => sum + 100 - at, 0);
  assert.equal(others?.flowed.bytes_in, smallest + 7);
  // Whose sessions are not known: a session can be of several
  assert.equal(others?.flowed.sessions, -1);
  const band = layout.bands.find((one) => one.to === others);
  assert.equal(band?.value, smallest + 7);
});

test("the hosts follow the projects they were reached from", () => {
  const flows = flowsOf(
    ["api", "web"],
    ["web.test", "api.test"],
    [
      [0, 1, { bytes_in: 500 }],
      [1, 0, { bytes_in: 400 }],
    ],
  );
  const layout = flowLayout(flows, "bytes", 900);
  assert.deepEqual(
    layout.left.map((node) => node.name),
    ["api", "web"],
  );
  assert.deepEqual(
    layout.right.map((node) => node.name),
    ["api.test", "web.test"],
  );
});

test("a project keeps its colour whichever the bands are drawn by", () => {
  const flows = flowsOf(
    ["api", "web"],
    ["pypi.org"],
    [
      [0, 0, { bytes_in: 500, connections: 1 }],
      [1, 0, { bytes_in: 400, connections: 9 }],
    ],
  );
  /** @param {"bytes" | "connections"} by */
  const colours = (by) =>
    flowLayout(flows, by, 900).left.map((node) => `${node.name} ${node.colour}`);
  assert.deepEqual(colours("bytes"), ["api 1", "web 2"]);
  assert.deepEqual(colours("connections"), ["web 2", "api 1"]);
});

test("a host is named with its ports", () => {
  const flows = flowsOf(["api"], ["pypi.org"], [[0, 0, { bytes_in: 1 }]]);
  const host = flows.hosts[0];
  assert.ok(host);
  host.ports = [80, 443];
  host.ports_left_out = 2;
  const [node] = flowLayout(flows, "bytes", 900).right;
  assert.ok(node);
  assert.equal(nodeTitle(node), "pypi.org:80,443,+2");
});

test("a word of the filter goes in once and out again, the others as typed", () => {
  assert.equal(toggledWord("port:443", "pypi.org"), "port:443 pypi.org");
  assert.equal(toggledWord("port:443 PyPI.org", "pypi.org"), "port:443");
  assert.equal(toggledWord("", "project:api-1"), "project:api-1");
});

/** @type {ReturnType<typeof drawing>} */
let page;
beforeEach(() => {
  page = drawing();
});
afterEach(() => {
  render(null, page.root);
  page.end();
});

test("a click on a node picks it, the others of a side picked by nothing", () => {
  const flows = flowsOf(
    ["api"],
    ["pypi.org", "github.com"],
    [
      [0, 0, { bytes_in: 9 }],
      [0, 1, { bytes_in: 1 }],
    ],
    { projects: 0, hosts: MOST.hosts },
  );
  /** @type {string[]} */
  const picked = [];
  render(
    h(FlowChart, {
      flows,
      picking: {
        can: (node) => node.side === "host",
        picked: (node) => node.name === "github.com",
        title: () => "a click lists its places alone",
        onPick: (node) => picked.push(node.name),
      },
    }),
    page.root,
  );
  const nodes = found(page.root, (element) => hasClass(element, "flow__node"));
  const named = (/** @type {string} */ name) =>
    nodes.find((node) => node.textContent.startsWith(name));
  // The project cannot be picked here, nor the others of the hosts
  assert.equal(named("api")?.getAttribute("role"), null);
  assert.equal(named(`${MOST.hosts} more`)?.getAttribute("role"), null);
  const pypi = named("pypi.org");
  assert.equal(pypi?.getAttribute("role"), "button");
  assert.equal(pypi?.getAttribute("aria-pressed"), "false");
  assert.equal(named("github.com")?.getAttribute("aria-pressed"), "true");
  pypi?.click();
  assert.deepEqual(picked, ["pypi.org"]);
});
