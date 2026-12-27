import {
  type NablaInstalledAgent,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { deriveProviderInstanceEntries } from "../providerInstances";
import { goesOnElsewhere, keepSignedOut, nablaSignIns } from "./nablaSignIns";
import { nablaProviderNotice } from "./providerTrouble";

const row = (agentId: string, driver: string | null, code: string | null, instance = driver) =>
  ({
    agentId,
    name: agentId,
    instanceId: instance === null ? null : ProviderInstanceId.make(instance),
    driver: driver === null ? null : ProviderDriverKind.make(driver),
    refusal: code === null ? null : { code, message: code },
  }) as NablaInstalledAgent;

describe("nablaSignIns", () => {
  it("names the programs that only wait for their sign-in", () => {
    const installed = [
      row("claude", "claudeAgent", null),
      row("codex", "codex", "signed_out"),
      row("agy", "antigravity", "disabled"),
      row("gemini", null, "signed_out"),
    ];
    expect(nablaSignIns(installed, [])).toEqual([
      { agentId: "codex", name: "codex", driver: "codex", instanceId: "codex" },
    ]);
  });

  it("leaves out a provider that works, and an account named before", () => {
    const codex = ProviderInstanceId.make("codex");
    const installed = [
      row("codex", "codex", "signed_out"),
      row("codex-too", "codex", "signed_out"),
      row("codex-work", "codex", "signed_out", "hub-codex-work"),
    ];
    expect(nablaSignIns(installed, []).map((one) => one.agentId)).toEqual(["codex", "codex-work"]);
    expect(nablaSignIns(installed, [{ instanceId: codex }]).map((one) => one.agentId)).toEqual([
      "codex-work",
    ]);
  });
});

describe("keepSignedOut", () => {
  const provider = (driver: string, enabled: boolean): ServerProvider => ({
    instanceId: ProviderInstanceId.make(driver),
    driver: ProviderDriverKind.make(driver),
    enabled,
    installed: enabled,
    version: null,
    status: enabled ? "ready" : "disabled",
    auth: { status: enabled ? "authenticated" : "unknown" },
    checkedAt: "2026-01-01T00:00:00.000Z",
    message: enabled ? undefined : "Codex is disabled in Nabla settings.",
    models: [],
    slashCommands: [],
    skills: [],
  });
  const codex = ProviderInstanceId.make("codex");
  const claude = ProviderInstanceId.make("claudeAgent");
  const entries = deriveProviderInstanceEntries([
    provider("codex", false),
    provider("claudeAgent", true),
  ]);

  it("shows the chat's own provider as signed out, not as switched off", () => {
    const [kept, other] = keepSignedOut(entries, [codex], codex);
    expect(kept).toMatchObject({ instanceId: "codex", enabled: true, status: "error" });
    expect(kept?.snapshot).toMatchObject({ enabled: true, auth: { status: "unauthenticated" } });
    expect(kept?.snapshot.message).toBeUndefined();
    expect(nablaProviderNotice(kept!.snapshot)?.title).toBe("Codex is signed out");
    expect(other).toBe(entries[1]);
  });

  it("ends its notice when the person picks a provider that can answer", () => {
    expect(goesOnElsewhere(entries, claude, codex)).toBe(true);
    expect(goesOnElsewhere(entries, codex, codex)).toBe(false);
    expect(goesOnElsewhere(entries, null, codex)).toBe(false);
    expect(goesOnElsewhere(entries, codex, claude)).toBe(false);
  });

  it("changes nothing for a provider the person switched off, or another chat's", () => {
    expect(keepSignedOut(entries, [], codex)).toBe(entries);
    expect(keepSignedOut(entries, [codex], claude)).toBe(entries);
    expect(keepSignedOut(entries, [codex], null)).toBe(entries);
    expect(keepSignedOut(entries, [claude], claude)).toBe(entries);
  });
});
