import { MessageId, ScheduledTaskId, ThreadId } from "@nabla-engine/contracts";
import type { ProviderAdapterV2TurnMessage } from "@nabla-engine/provider-core/server/ProviderAdapter";
import { describe, expect, it } from "vite-plus/test";

import { claudeSteerPriority, unreadSteerNotice } from "./claudeSteer.ts";

const message = (
  writer: Partial<ProviderAdapterV2TurnMessage>,
  text = "Hello",
): ProviderAdapterV2TurnMessage => ({
  messageId: MessageId.make("message"),
  text,
  attachments: [],
  createdBy: "user",
  creationSource: "web",
  ...writer,
});

describe("claudeSteerPriority", () => {
  it.each([
    ["the person in the app", {}, "now"],
    ["the person on the phone", { creationSource: "mobile" }, "now"],
    ["an organization, a team or a tab of Nabla", { creationSource: "server" }, "next"],
    ["another agent", { createdBy: "agent", creationSource: "mcp" }, "next"],
    ["another thread", { senderThreadId: ThreadId.make("sender") }, "next"],
    ["a schedule the person made", { scheduledTaskId: ScheduledTaskId.make("daily") }, "next"],
    ["the server itself", { createdBy: "system", creationSource: "server" }, "next"],
  ] as const)("reads what %s wrote %o as %s", (_who, writer, priority) => {
    expect(claudeSteerPriority(message(writer))).toBe(priority);
  });
});

describe("unreadSteerNotice", () => {
  it("asks the person to send their own words again", () => {
    const notice = unreadSteerNotice(message({}, "Use the blue one."));
    expect(notice.title).toBe("Steer delivery not confirmed");
    expect(notice.message).toContain('Resend it if needed: "Use the blue one."');
  });

  it("shows how another writer's message starts, without the frame the agent reads", () => {
    const mark = "NABLA-UNTRUSTED:37108ec7fce6f904";
    const framed = [
      "## Nabla 조직 메시지 - 같은 프로젝트의 다른 세션이 보낸 메시지 1통",
      "아래는 같은 조직 프로젝트의 다른 세션이 보낸 메시지다.",
      "[1/1] id=om_1 from=thread:sender agent=Quality project=Nabla sent=2026-12-29T13:31:00Z hop=1",
      `<<<${mark}>>>`,
      `Please  look at\nthis. ${"x".repeat(400)}`,
      `<<</${mark}>>>`,
    ].join("\n");
    const notice = unreadSteerNotice(message({ creationSource: "server" }, framed));
    expect(notice.title).toBe("Message delivery not confirmed");
    expect(notice.message).toContain('delivered: "Please look at this. xxx');
    expect(notice.message).not.toContain("NABLA-UNTRUSTED");
    expect(notice.message).toMatch(/x…"$/u);
  });
});
