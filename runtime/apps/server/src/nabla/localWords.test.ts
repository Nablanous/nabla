import { ProviderDriverKind, ProviderInstanceId } from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { branchNameFromWords, runsLocalModel } from "./localWords.ts";

const id = ProviderInstanceId.make;
const settings = {
  providerInstances: {
    [id("nabla-qwen")]: { driver: ProviderDriverKind.make("localModel") },
    [id("nabla-reviewer")]: { driver: ProviderDriverKind.make("claudeAgent") },
  },
};

describe("runsLocalModel", () => {
  it("knows Local Models and an agent on one, and no other instance", () => {
    for (const [instanceId, expected] of [
      ["localModel", true],
      ["nabla-qwen", true],
      ["nabla-reviewer", false],
      ["codex", false],
      ["toString", false],
    ] as const) {
      expect([instanceId, runsLocalModel(settings, id(instanceId))]).toEqual([
        instanceId,
        expected,
      ]);
    }
  });
});

describe("branchNameFromWords", () => {
  const semantic = { mode: "semantic", prefix: "", instructions: "" } as const;

  it("keeps the first six words, without a slash a branch could nest under", () => {
    expect(
      branchNameFromWords("Fix the total in public/basket.js, please, before Monday", semantic),
    ).toBe("fix-the-total-in-public-basket-js");
    expect(branchNameFromWords("shop 페이지의 버튼을 고쳐줘", semantic)).toBe("shop");
  });

  it("follows a fixed prefix, but not instructions written for a model", () => {
    expect(
      branchNameFromWords("Fix the total", { ...semantic, mode: "static", prefix: "team" }),
    ).toBe("team/fix-the-total");
    expect(
      branchNameFromWords("Fix the total!", {
        ...semantic,
        mode: "custom",
        instructions: "Start with the ticket number",
      }),
    ).toBe("fix-the-total");
  });

  it("names nothing from words without a Latin letter or digit", () => {
    expect(branchNameFromWords("가게 페이지를 고쳐줘", semantic)).toBeUndefined();
    expect(branchNameFromWords("", semantic)).toBeUndefined();
  });
});
