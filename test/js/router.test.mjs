// The links of the pages (router.js): each part encoded, and none to a
// conversation no page opens.

import assert from "node:assert/strict";
import { test } from "node:test";
import { conversationHref, link } from "/assets/js/router.js";

test("a conversation that opens leads to its page, its id encoded", () => {
  assert.equal(
    conversationHref("web-1", { id: "70c0f35a", opens: true }),
    "#/projects/web-1/conversations/70c0f35a",
  );
  assert.equal(
    conversationHref("web-1", { id: "a b", opens: true }),
    link.conversation("web-1", "a b"),
  );
});

test("a conversation no page opens leads nowhere", () => {
  assert.equal(conversationHref("web-1", { id: "$(sh x)", opens: false }), null);
});
