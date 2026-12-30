import type { OrchestrationV2TurnItem } from "@nabla-engine/contracts";
import { afterEach, beforeEach, describe, expect, it } from "vite-plus/test";

import { setNablaEmbedded } from "./nablaEmbedded";
import { orgMessageSession, orgMessageThread, sentOrgMessageOf } from "./orgMessage.logic";

const call = (over: object = {}) =>
  ({
    type: "dynamic_tool",
    status: "completed",
    toolName: "mcp__nabla-engine__nabla_org_message_send",
    input: { to: " thread:quality ", text: "Is #1714 ready?\n", requestId: "r1" },
    output: { id: "om_1", to: "thread:quality", state: "delivered", note: "Delivered." },
    ...over,
  }) as unknown as OrchestrationV2TurnItem;

describe("a message an agent sent to another session", () => {
  beforeEach(() => setNablaEmbedded(true));
  afterEach(() => setNablaEmbedded(false));

  it("reads who it went to, its words and what became of it", () => {
    expect(sentOrgMessageOf(call())).toEqual({
      to: "thread:quality",
      words: "Is #1714 ready?",
      state: "delivered",
      note: "Delivered.",
    });
    const output = { state: "refused", code: "loop_limit", note: "Wait for a person." };
    expect(sentOrgMessageOf(call({ output }))).toMatchObject({
      state: "refused",
      note: "Wait for a person.",
    });
  });

  it("leaves any other call a step of the work", () => {
    for (const over of [
      { type: "command_execution" },
      { status: "running" },
      { status: "failed" },
      { toolName: "mcp__nabla-engine__nabla_network_send" },
      { toolName: "mcp__other__nabla_org_message_send" },
      // The call failed on the way, or its input was too long to come to the page.
      { output: { error: "Nabla is not running." } },
      { output: undefined },
      { input: undefined },
      { input: { to: "thread:quality" } },
      { input: { to: "thread:quality", text: "  " } },
    ]) {
      expect(sentOrgMessageOf(call(over)), JSON.stringify(over)).toBeUndefined();
    }
    setNablaEmbedded(false);
    expect(sentOrgMessageOf(call())).toBeUndefined();
  });

  it("tells a chat of this computer from a member's session", () => {
    expect([orgMessageThread("thread:q1"), orgMessageSession("thread:q1")]).toEqual(["q1", null]);
    expect([orgMessageThread("shared:s1"), orgMessageSession("shared:s1")]).toEqual([null, "s1"]);
    for (const address of [null, "thread:", "shared:", "q1"]) {
      expect([orgMessageThread(address), orgMessageSession(address)]).toEqual([null, null]);
    }
  });
});
