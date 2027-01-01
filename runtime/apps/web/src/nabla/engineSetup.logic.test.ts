import {
  asksByItsOwnRules,
  ProviderDriverKind,
  ProviderInstanceId,
  type ServerProvider,
} from "@nabla-engine/contracts";
import { describe, expect, it } from "vite-plus/test";

import { resolveRuntimeModeOptions } from "../components/chat/runtimeModeConfig";
import routeTreeSource from "../routeTree.gen.ts?raw";
import {
  canResetEngine,
  engineInstanceKind,
  engineSetupNavigationAllowed,
  engineSetupView,
  keepNablaSwitch,
  resetKeepingNablaSwitch,
} from "./engineSetup.logic";
import { isNablaFramedPagePath } from "./nablaFramedPages";

const provider = (overrides: Partial<ServerProvider> = {}): ServerProvider => ({
  instanceId: ProviderInstanceId.make("cursor"),
  driver: ProviderDriverKind.make("cursor"),
  enabled: true,
  installed: true,
  version: "1.0.0",
  status: "warning",
  auth: { status: "unauthenticated" },
  checkedAt: "2026-11-19T00:00:00.000Z",
  models: [],
  slashCommands: [],
  skills: [],
  ...overrides,
});
const driver = ProviderDriverKind.make;

describe("engineSetupView", () => {
  it("never sets up a Nabla agent or an instance the engine does not have", () => {
    expect(
      engineSetupView({
        instanceId: "nabla-del",
        instance: { driver: driver("claudeAgent"), enabled: true },
        provider: provider(),
      }),
    ).toEqual({ kind: "agent" });
    expect(
      engineSetupView({ instanceId: "gone", instance: undefined, provider: undefined }),
    ).toEqual({ kind: "missing" });
  });

  it("offers no switch: an instance that is off points to Agent Hub", () => {
    expect(
      engineSetupView({
        instanceId: "cursor",
        // Off by default and never configured.
        instance: { driver: driver("cursor") },
        provider: provider({ setup: { canAuthenticate: true, canInstall: false } }),
      }),
    ).toEqual({ kind: "off" });
  });

  it("signs in what the engine can sign in, and says where the rest signs in", () => {
    const on = (name: string, config?: unknown) => ({
      driver: driver(name),
      enabled: true,
      ...(config === undefined ? {} : { config }),
    });
    expect(
      engineSetupView({
        instanceId: "antigravity",
        instance: on("antigravity"),
        provider: undefined,
      }),
    ).toEqual({ kind: "antigravity" });
    expect(
      engineSetupView({
        instanceId: "codex",
        instance: on("codex", { setupMode: "managed" }),
        provider: undefined,
      }),
    ).toEqual({ kind: "codex-managed" });
    expect(
      engineSetupView({
        instanceId: "cursor",
        instance: on("cursor"),
        provider: provider({ setup: { canAuthenticate: true, canInstall: false } }),
      }),
    ).toEqual({ kind: "sign-in" });
    expect(
      engineSetupView({
        instanceId: "kimi_acp",
        instance: on("acpRegistry"),
        provider: provider({ driver: driver("acpRegistry"), installed: true }),
      }),
    ).toEqual({ kind: "sign-in" });
    expect(
      engineSetupView({
        instanceId: "cursor",
        instance: on("cursor"),
        provider: provider({ setup: { canAuthenticate: false, canInstall: false } }),
      }),
    ).toEqual({ kind: "cursor-api-key" });
    // A build without the Cursor SDK (the public tree, interface 2a.1): the sign-in says so, with
    // the provider's own text, instead of pointing at a sign-in that cannot work.
    const absent = provider({
      installed: false,
      version: null,
      status: "error",
      auth: { status: "unknown" },
      message: "Cursor is not available in this build.",
    });
    expect(
      engineSetupView({ instanceId: "cursor", instance: on("cursor"), provider: absent }),
    ).toEqual({ kind: "not-in-build", message: "Cursor is not available in this build." });
    const { message: _message, ...silent } = absent;
    expect(
      engineSetupView({ instanceId: "cursor", instance: on("cursor"), provider: silent }),
    ).toEqual({ kind: "not-in-build", message: "Cursor is not available in this build." });
    // A harness that Nabla starts gets its key and its install in Agent Hub.
    expect(
      engineSetupView({
        instanceId: "hub-deepseek",
        instance: on("acpRegistry", { source: "local", harness: "dsh" }),
        provider: provider({
          instanceId: ProviderInstanceId.make("hub-deepseek"),
          driver: driver("acpRegistry"),
          installed: true,
        }),
      }),
    ).toEqual({ kind: "outside" });
    // Claude and Codex on the person's own CLI sign in with Nabla's terminal sign-in.
    for (const instance of [on("claudeAgent"), on("codex", { setupMode: "existing" })]) {
      expect(
        engineSetupView({
          instanceId: String(instance.driver),
          instance,
          provider: provider({ driver: instance.driver }),
        }),
      ).toEqual({ kind: "outside" });
    }
  });
});

describe("the access menu", () => {
  it("says that an agent a person added decides itself when to ask, unless Nabla makes it", () => {
    const words = (instanceId: string, of: string, asksFirst = false) =>
      resolveRuntimeModeOptions(
        ["approval-required", "auto-accept-edits", "full-access"],
        undefined,
        asksByItsOwnRules(
          provider({
            instanceId: ProviderInstanceId.make(instanceId),
            driver: driver(of),
            asksFirst,
          }),
        ),
      ).map(({ description }) => description);
    const usual = words("claudeAgent", "claudeAgent");
    // Nabla starts DeepSeek and the agents built on it, with rules that make them ask.
    expect(words("hub-dsh", "acpRegistry")).toEqual(usual);
    expect(words("nabla-bug_finder", "acpRegistry")).toEqual(usual);
    expect(words("kimi_acp", "acpRegistry", true)).toEqual(usual);
    expect(words("qwen_acp", "acpRegistry")).toEqual([
      "This agent decides when to ask, and may read files or go online without asking.",
      "Auto-approve edits; this agent may also read files or go online without asking.",
      usual[2],
    ]);
  });
});

describe("editing an engine on its setup page", () => {
  it("tells defaults, second accounts and added instances apart", () => {
    expect(engineInstanceKind("codex", "codex")).toBe("default");
    expect(engineInstanceKind("hub-claude_work", "claudeAgent")).toBe("second");
    expect(engineInstanceKind("kimi_acp", "acpRegistry")).toBe("added");
    expect(engineInstanceKind("hub-deepseek", "acpRegistry")).toBe("harness");
    expect(engineInstanceKind("codex_two", "codex")).toBe("added");
  });

  it("never switches the instance or changes its driver with an edit", () => {
    const off = { driver: driver("cursor"), enabled: false, config: { enabled: false } };
    // An edit that tries to switch it on, by either flag, and to move it to another driver.
    expect(
      keepNablaSwitch(off, {
        driver: driver("codex"),
        enabled: true,
        config: { enabled: true, binaryPath: "C:/tools/cursor-agent.exe" },
      }),
    ).toEqual({
      driver: "cursor",
      enabled: false,
      config: { enabled: false, binaryPath: "C:/tools/cursor-agent.exe" },
    });
    // A default nobody configured is on by its driver's default; the saved edit says so.
    expect(
      keepNablaSwitch(
        { driver: driver("claudeAgent") },
        { driver: driver("claudeAgent"), config: { launchArgs: "--chrome" } },
      ),
    ).toEqual({ driver: "claudeAgent", enabled: true, config: { launchArgs: "--chrome" } });
    // An edit that switches it off keeps it on.
    expect(
      keepNablaSwitch(
        { driver: driver("grok"), enabled: true },
        { driver: driver("grok"), enabled: false },
      ),
    ).toEqual({ driver: "grok", enabled: true });
  });

  it("resets to the driver's defaults with Use in Chat as it was", () => {
    const configured = {
      driver: driver("codex"),
      enabled: false,
      environment: [{ name: "CODEX_HOME", value: "C:/codex", sensitive: false }],
      config: { binaryPath: "C:/tools/codex.exe" },
    };
    expect(resetKeepingNablaSwitch(configured)).toEqual({ driver: "codex", enabled: false });
    expect(canResetEngine(configured)).toBe(true);
    expect(canResetEngine({ driver: driver("codex"), enabled: false })).toBe(false);
    expect(canResetEngine(undefined)).toBe(false);
  });
});

describe("framed engine pages", () => {
  it("draws the setup, card and framed settings pages without the thread sidebar, and nothing else", () => {
    expect(isNablaFramedPagePath("/nabla/engines/codex")).toBe(true);
    expect(isNablaFramedPagePath("/nabla/engines/add")).toBe(true);
    expect(isNablaFramedPagePath("/nabla/settings/chat")).toBe(true);
    expect(isNablaFramedPagePath("/nabla/card/thread-1/item-1")).toBe(true);
    expect(isNablaFramedPagePath("/nabla/card")).toBe(false);
    expect(isNablaFramedPagePath("/nabla/card-x")).toBe(false);
    expect(isNablaFramedPagePath("/nabla/settings")).toBe(false);
    expect(isNablaFramedPagePath("/nabla/inbox")).toBe(false);
    expect(isNablaFramedPagePath("/nabla/engines-x")).toBe(false);
    expect(isNablaFramedPagePath("/")).toBe(false);
  });

  it("has the framed routes in the generated route tree", () => {
    expect(routeTreeSource).toContain("'/_chat/nabla/engines/$instanceId'");
    expect(routeTreeSource).toContain("'/_chat/nabla/engines/add'");
    expect(routeTreeSource).toContain("'/_chat/nabla/card/$threadId/$itemId'");
  });
});

describe("navigation from a setup page", () => {
  it("stays on the page Agent Hub opened, and lets the add page go on to the agent it created", () => {
    expect(engineSetupNavigationAllowed("/nabla/engines/codex", "/nabla/engines/codex")).toBe(true);
    expect(engineSetupNavigationAllowed("/nabla/engines/add", "/nabla/engines/opencode")).toBe(
      true,
    );
    for (const to of [
      "/",
      "/new",
      "/environment-1/thread-1",
      "/settings/providers",
      "/usage",
      "/nabla/settings/chat",
      "/nabla/engines/claudeAgent",
      "/nabla/engines/add",
      "/nabla/engines/codex/extra",
    ]) {
      expect(engineSetupNavigationAllowed("/nabla/engines/codex", to), to).toBe(false);
    }
    expect(engineSetupNavigationAllowed("/nabla/engines/add", "/")).toBe(false);
    expect(engineSetupNavigationAllowed("/nabla/engines/add", "/nabla/settings/chat")).toBe(false);
    expect(engineSetupNavigationAllowed("/", "/nabla/engines/codex")).toBe(false);
  });
});
