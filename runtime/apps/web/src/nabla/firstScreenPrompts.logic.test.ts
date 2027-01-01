import { ProviderInstanceId } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import {
  allowsPromptSuggestion,
  canOfferFirstPrompt,
  isNewChatUser,
  rotateFirstPrompts,
} from "./firstScreenPrompts.logic";

const chat = {
  source: { createdBy: "user", creationSource: "web" },
  lineage: { relationshipToParent: null },
  delegatedFrom: null,
  linkOrigin: null,
} as const;
const four = Array.from({ length: 4 }, () => chat);
const draft = {
  insideNabla: true,
  draft: true,
  idle: true,
  empty: true,
  recipient: null,
  selectedInstanceId: ProviderInstanceId.make("claudeAgent"),
  modelCount: 1,
};

describe("first screen prompts", () => {
  it("waits for every reachable computer and counts human chats across their combined list", () => {
    expect(isNewChatUser(false, [])).toBe(false);
    expect(isNewChatUser(true, [])).toBe(true);
    expect(
      isNewChatUser(true, [
        ...four,
        { ...chat, source: { createdBy: "user", creationSource: "server" } },
        { ...chat, source: { createdBy: "agent", creationSource: "mcp" } },
        { ...chat, lineage: { relationshipToParent: "subagent" } },
        { ...chat, delegatedFrom: {} },
        { ...chat, linkOrigin: {} },
      ]),
    ).toBe(true);
    expect(
      isNewChatUser(true, [
        ...four,
        { ...chat, source: { createdBy: "user", creationSource: "mobile" } },
      ]),
    ).toBe(false);
  });

  it("yields to other placeholders, attachments, and named recipients even before lookup", () => {
    expect(canOfferFirstPrompt(draft)).toBe(true);
    for (const change of [
      { insideNabla: false },
      { draft: false },
      { idle: false },
      { empty: false },
      { recipient: {} },
      { selectedInstanceId: ProviderInstanceId.make("nabla-team--research") },
      { selectedInstanceId: ProviderInstanceId.make("nabla-reviewer") },
      { modelCount: 2 },
    ]) {
      expect(canOfferFirstPrompt({ ...draft, ...change })).toBe(false);
    }
  });

  it("leaves the placeholder to an approval, question, project choice or connection request", () => {
    const idle = {
      running: false,
      busy: false,
      freshSession: false,
      frozen: false,
      hasContext: false,
      approval: false,
      question: false,
      needsProject: false,
      unavailable: false,
    };
    expect(allowsPromptSuggestion(idle)).toBe(true);
    for (const key of Object.keys(idle)) {
      expect(allowsPromptSuggestion({ ...idle, [key]: true }), key).toBe(false);
    }
  });

  it("turns only while visible and motion is welcome", () => {
    expect(rotateFirstPrompts(false, "visible")).toBe(true);
    expect(rotateFirstPrompts(true, "visible")).toBe(false);
    expect(rotateFirstPrompts(false, "hidden")).toBe(false);
  });
});
