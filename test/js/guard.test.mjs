// The page's last word on what a session's value can become (guard.js):
// whatever a slip gives Preact, an element that loads, runs or sends
// something, a link out of the dashboard, markup or a listener that is
// no function is refused as it is made. Each case is an element such a
// slip could make of a value a session chose.

import assert from "node:assert/strict";
import { test } from "node:test";
import { h, options } from "preact";
import "/assets/js/guard.js";

const OUT = "https://evil.example/";
const SCRIPT = "javascript:alert(1)";

// What is refused, by what the guard says of it
const REFUSED = {
  "a link that runs a script": [() => h("a", { href: SCRIPT }, "x"), /a link out/],
  "the same in capitals, with a tab and a line break": [
    () => h("a", { href: " \tJaVa\nScRiPt:alert(1)" }, "x"),
    /a link out/,
  ],
  "a link to another site": [() => h("a", { href: OUT }, "x"), /a link out/],
  "a link to another site by its host alone": [
    () => h("a", { href: "//evil.example/" }, "x"),
    /a link out/,
  ],
  "a link of data": [
    () => h("a", { href: "data:text/html,<script>alert(1)</script>" }, "x"),
    /a link out/,
  ],
  "a link to a path of the dashboard's own server": [
    () => h("a", { href: "/api/v1/meta" }, "x"),
    /a link out/,
  ],
  "a route after a space": [() => h("a", { href: " #/runs" }, "x"), /a link out/],
  "a link by its attribute in capitals": [() => h("a", { HREF: SCRIPT }, "x"), /a link out/],
  "a link that is an object": [
    () => h("a", { href: { toString: () => SCRIPT } }, "x"),
    /a link out/,
  ],
  "a link of SVG by its old name": [() => h("a", { "xlink:href": SCRIPT }), /a link out/],
  "a link of SVG as Preact names it": [() => h("a", { xlinkHref: SCRIPT }), /a link out/],
  "what SVG draws from elsewhere": [() => h("use", { href: `${OUT}x.svg#a` }), /a link out/],
  "an image of SVG": [() => h("image", { href: `${OUT}x.png` }), /a link out/],
  "a link of MathML": [() => h("mtext", { href: SCRIPT }, "x"), /a link out/],
  "what changes an attribute once drawn": [
    () => h("animate", { attributeName: "href", to: SCRIPT }),
    /refused <animate>/,
  ],
  "the same, set at once": [() => h("set", { attributeName: "href", to: SCRIPT }), /refused <set>/],
  "a script": [() => h("script", null, "alert(1)"), /refused <script>/],
  "a script in capitals": [() => h("SCRIPT", null, "alert(1)"), /refused <SCRIPT>/],
  "a script of SVG by its prefix": [
    () => h("svg:script", null, "alert(1)"),
    /refused <svg:script>/,
  ],
  "a frame of markup": [
    () => h("iframe", { srcdoc: "<script>alert(1)</script>" }),
    /refused <iframe>/,
  ],
  "an image": [() => h("img", { src: `${OUT}x.png` }), /refused src/],
  "an image by its set": [() => h("img", { srcset: `${OUT}x.png 1x` }), /refused srcset/],
  "the poster of a video": [() => h("video", { poster: `${OUT}x.png` }), /refused poster/],
  "a sound": [() => h("audio", { src: `${OUT}x.mp3` }), /refused src/],
  "an object": [() => h("object", { data: OUT }), /refused <object>/],
  "what is embedded": [() => h("embed", { src: OUT }), /refused <embed>/],
  "a form": [() => h("form", { action: OUT }), /refused <form>/],
  "where a button sends": [() => h("button", { formAction: OUT }, "x"), /refused formAction/],
  "the same in small letters": [
    () => h("input", { type: "submit", formaction: OUT }),
    /refused formaction/,
  ],
  "a stylesheet": [() => h("link", { rel: "stylesheet", href: `${OUT}x.css` }), /refused <link>/],
  "a refresh": [
    () => h("meta", { "http-equiv": "refresh", content: `0;url=${OUT}` }),
    /refused <meta>/,
  ],
  "another base for the links": [() => h("base", { href: OUT }), /refused <base>/],
  "a style of its own": [() => h("style", null, "body{display:none}"), /refused <style>/],
  "markup, as Preact takes it": [
    () => h("div", { dangerouslySetInnerHTML: { __html: "<img src=x onerror=alert(1)>" } }),
    /refused dangerouslySetInnerHTML/,
  ],
  "markup, as the DOM takes it": [
    () => h("div", { innerHTML: "<img src=x onerror=alert(1)>" }),
    /refused innerHTML/,
  ],
  "markup in the place of the element": [
    () => h("div", { outerHTML: "<img src=x onerror=alert(1)>" }),
    /refused outerHTML/,
  ],
  "a listener that is text": [() => h("div", { onclick: "alert(1)" }, "x"), /not a function/],
  "a listener that is text, as Preact names it": [
    () => h("div", { onClick: "alert(1)" }, "x"),
    /not a function/,
  ],
  "a listener that is text, in capitals": [
    () => h("div", { ONCLICK: "alert(1)" }, "x"),
    /not a function/,
  ],
  "where a link tells of a click": [() => h("a", { href: "#/", ping: OUT }, "x"), /refused ping/],
  "a background": [() => h("div", { background: `${OUT}x.png` }), /refused background/],
};

for (const [name, [make, said]] of Object.entries(REFUSED)) {
  test(`refused: ${name}`, () => {
    assert.throws(make, said);
  });
}

test("an element refused inside another is refused all the same", () => {
  assert.throws(
    () => h("svg", null, h("a", { href: "#/" }, h("animate", { to: SCRIPT }))),
    /refused/,
  );
  assert.throws(() => h("p", null, ["text", h("img", { src: "x" })]), /refused src/);
});

test("a link of the dashboard's own is drawn: a route of its hash, or a place in the page", () => {
  for (const href of ["#/", "#/runs/x", "#/projects/a/conversations/b?q=x", "#main"]) {
    assert.equal(h("a", { href }, "x").props.href, href);
  }
});

test("what a session wrote is drawn as the text and the values it is", () => {
  const markup = '"><img src=x onerror=alert(1)>';
  assert.equal(h("span", { title: markup }, markup).props.children, markup);
  assert.equal(h("input", { value: markup }).props.value, markup);
  assert.doesNotThrow(() => h("details", { onToggle: () => {} }, "x"));
  assert.doesNotThrow(() => h("a", { href: null }, "no link"));
  assert.doesNotThrow(() => h("button", { onClick: undefined }, "x"));
});

test("a component is not the guard's to refuse, what it draws is", () => {
  const Slip = () => h("script", null, "alert(1)");
  const vnode = h(Slip, { href: OUT });
  assert.throws(() => vnode.type(vnode.props), /refused <script>/);
});

test("the guard is the hook Preact calls for every element it is asked for", () => {
  assert.equal(typeof options.vnode, "function");
});
