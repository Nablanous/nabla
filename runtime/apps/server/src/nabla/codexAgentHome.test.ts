// @effect-diagnostics-next-line nodeBuiltinImport:off - verifies symlinks/junctions and mtimes directly in test fixtures.
import * as NodeFSP from "node:fs/promises";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import {
  CodexSettings,
  NablaInstanceId,
  ProviderInstanceId,
  type ServerProviderSkill,
} from "@nabla-engine/contracts";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import { describe } from "vite-plus/test";

import { resolveCodexHomeLayout } from "../provider/Drivers/CodexHomeLayout.ts";
import {
  buildCodexAgentConfigToml,
  discoverHostAgentSkillPaths,
  filterCodexAgentSkills,
  materializeCodexAgentHome,
  resolveCodexAgentHomeLayout,
  syncCodexAgentAuth,
  usesIsolatedCodexAgentHome,
} from "./codexAgentHome.ts";

const services = Layer.mergeAll(NodeServices.layer, NodeCrypto.layer);
const decodeCodexSettings = Schema.decodeSync(CodexSettings);

describe("codexAgentHome", () => {
  it("isolates specialized Codex agents except Del's backend-managed relay home", () => {
    expect(usesIsolatedCodexAgentHome(NablaInstanceId.make("nabla-builder"))).toBe(true);
    expect(usesIsolatedCodexAgentHome(NablaInstanceId.make("nabla-team--ops"))).toBe(true);
    expect(usesIsolatedCodexAgentHome(NablaInstanceId.make("nabla-del"))).toBe(false);
    expect(usesIsolatedCodexAgentHome(ProviderInstanceId.make("codex"))).toBe(false);
    expect(usesIsolatedCodexAgentHome(ProviderInstanceId.make("hub-work"))).toBe(false);
  });

  it("filters user-scope skills only for specialized Nabla agents", () => {
    const skills: ReadonlyArray<ServerProviderSkill> = [
      {
        name: "owner-personal",
        path: "/home/.agents/skills/owner/SKILL.md",
        scope: "user",
        enabled: true,
      },
      {
        name: "repo-skill",
        path: "/repo/.agents/skills/repo/SKILL.md",
        scope: "repo",
        enabled: true,
      },
      { name: "system-skill", path: "/sys/SKILL.md", scope: "system", enabled: true },
    ];
    expect(filterCodexAgentSkills(ProviderInstanceId.make("codex"), skills)).toEqual(skills);
    expect(
      filterCodexAgentSkills(NablaInstanceId.make("nabla-builder"), skills).map((s) => s.name),
    ).toEqual(["repo-skill", "system-skill"]);
    expect(
      filterCodexAgentSkills(NablaInstanceId.make("nabla-del"), skills).map((s) => s.name),
    ).toEqual(["repo-skill", "system-skill"]);
  });

  it.effect("materializes an isolated CODEX_HOME with shared sessions/auth and clean config", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-codex-agent-home-" });
      const stateDir = path.join(root, "state");
      const ownerCodexHome = path.join(root, "owner-codex");
      const fakeUserHome = path.join(root, "user-home");

      yield* fs.makeDirectory(path.join(ownerCodexHome, "sessions"), { recursive: true });
      yield* fs.makeDirectory(path.join(ownerCodexHome, "skills", "personal"), { recursive: true });
      yield* fs.makeDirectory(path.join(ownerCodexHome, "plugins", "my-plugin"), {
        recursive: true,
      });
      yield* fs.makeDirectory(path.join(fakeUserHome, ".agents", "skills", "owner-skill"), {
        recursive: true,
      });
      yield* fs.writeFileString(
        path.join(ownerCodexHome, "config.toml"),
        '[mcp_servers.personal]\ncommand = "npx"\n',
      );
      yield* fs.writeFileString(path.join(ownerCodexHome, "AGENTS.md"), "Owner private rules");
      yield* fs.writeFileString(
        path.join(ownerCodexHome, "auth.json"),
        JSON.stringify({ tokens: { access_token: "synthetic-token-1" } }),
      );
      yield* fs.writeFileString(
        path.join(ownerCodexHome, "sessions", "existing.jsonl"),
        '{"type":"session"}\n',
      );
      yield* fs.writeFileString(
        path.join(fakeUserHome, ".agents", "skills", "owner-skill", "SKILL.md"),
        "---\nname: owner-skill\n---\n",
      );

      const instanceId = NablaInstanceId.make("nabla-builder");
      const baseLayout = yield* resolveCodexHomeLayout(
        decodeCodexSettings({ homePath: ownerCodexHome }),
      );
      const agentHome = yield* resolveCodexAgentHomeLayout({
        stateDir,
        instanceId,
        baseLayout,
      });

      expect(agentHome.continuationKey).toBe(baseLayout.continuationKey);
      expect(agentHome.isolatedHomePath).not.toBe(ownerCodexHome);
      expect(agentHome.sourceAuthHomePath).toBe(ownerCodexHome);

      const { authMode } = yield* materializeCodexAgentHome(agentHome, { userHome: fakeUserHome });
      expect(["symlink", "copy"]).toContain(authMode);

      // Existing sessions remain reachable, while owner MCP config, skills, plugins, and AGENTS.md stay out.
      expect(
        yield* fs.readFileString(
          path.join(agentHome.isolatedHomePath, "sessions", "existing.jsonl"),
        ),
      ).toContain("session");
      expect(yield* fs.exists(path.join(agentHome.isolatedHomePath, "skills"))).toBe(false);
      expect(yield* fs.exists(path.join(agentHome.isolatedHomePath, "plugins"))).toBe(false);
      expect(yield* fs.exists(path.join(agentHome.isolatedHomePath, "AGENTS.md"))).toBe(false);

      const configToml = yield* fs.readFileString(
        path.join(agentHome.isolatedHomePath, "config.toml"),
      );
      expect(configToml).not.toContain("mcp_servers.personal");
      expect(configToml).toContain("apps = false");
      expect(configToml).toContain("plugins = false");
      expect(configToml).toContain("remote_plugin = false");
      expect(configToml).toContain("plugin_sharing = false");
      expect(configToml).toContain("hooks = false");
      expect(configToml).toContain("skip_host_skill_discovery = true");
      expect(configToml).toContain("skill_mcp_dependency_install = false");
      expect(configToml).toContain("owner-skill/SKILL.md");
      expect(configToml).toContain("enabled = false");

      // Auth is shared and reflects logout when the source auth.json is removed.
      expect(
        yield* fs.readFileString(path.join(agentHome.isolatedHomePath, "auth.json")),
      ).toContain("synthetic-token-1");
      yield* fs.remove(path.join(ownerCodexHome, "auth.json"));
      expect(yield* syncCodexAgentAuth(agentHome)).toBe("none");
      expect(yield* fs.exists(path.join(agentHome.isolatedHomePath, "auth.json"))).toBe(false);
    }).pipe(Effect.scoped, Effect.provide(services)),
  );

  it.effect(
    "uses the shadow home as auth source when the default Codex instance uses authOverlay",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const path = yield* Path.Path;
        const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-codex-agent-shadow-" });
        const sharedHome = path.join(root, "shared");
        const shadowHome = path.join(root, "shadow");
        const stateDir = path.join(root, "state");
        yield* fs.makeDirectory(sharedHome, { recursive: true });
        yield* fs.makeDirectory(shadowHome, { recursive: true });
        yield* fs.writeFileString(
          path.join(shadowHome, "auth.json"),
          JSON.stringify({ tokens: { access_token: "synthetic-shadow-token" } }),
        );

        const baseLayout = yield* resolveCodexHomeLayout(
          decodeCodexSettings({ homePath: sharedHome, shadowHomePath: shadowHome }),
        );
        const agentHome = yield* resolveCodexAgentHomeLayout({
          stateDir,
          instanceId: NablaInstanceId.make("nabla-reviewer"),
          baseLayout,
        });

        expect(agentHome.sharedStateHomePath).toBe(path.resolve(sharedHome));
        expect(agentHome.sourceAuthHomePath).toBe(path.resolve(shadowHome));

        yield* materializeCodexAgentHome(agentHome, { userHome: root });
        expect(
          yield* fs.readFileString(path.join(agentHome.isolatedHomePath, "auth.json")),
        ).toContain("synthetic-shadow-token");
      }).pipe(Effect.scoped, Effect.provide(services)),
  );

  it.effect("preserves a newer token refresh written to the isolated auth copy", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-codex-auth-sync-" });
      const sourceHome = path.join(root, "source");
      const isolatedHome = path.join(root, "isolated");
      yield* fs.makeDirectory(sourceHome, { recursive: true });
      yield* fs.makeDirectory(isolatedHome, { recursive: true });

      const sourceAuth = path.join(sourceHome, "auth.json");
      const isolatedAuth = path.join(isolatedHome, "auth.json");
      yield* fs.writeFileString(sourceAuth, '{"token":"synthetic-older"}');
      yield* fs.writeFileString(isolatedAuth, '{"token":"synthetic-newer"}');
      yield* Effect.promise(async () => {
        await NodeFSP.utimes(sourceAuth, 1_700_000_000, 1_700_000_000);
        await NodeFSP.utimes(isolatedAuth, 1_700_000_060, 1_700_000_060);
      });

      const layout = {
        instanceId: NablaInstanceId.make("nabla-builder"),
        isolatedHomePath: isolatedHome,
        sharedStateHomePath: sourceHome,
        sourceAuthHomePath: sourceHome,
        continuationKey: `codex:home:${sourceHome}`,
      };
      yield* syncCodexAgentAuth(layout);
      expect(yield* fs.readFileString(sourceAuth)).toBe('{"token":"synthetic-newer"}');
      expect(yield* fs.readFileString(isolatedAuth)).toBe('{"token":"synthetic-newer"}');
    }).pipe(Effect.scoped, Effect.provide(services)),
  );

  it.effect("discovers host .agents/skills SKILL.md paths and encodes TOML entries safely", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-codex-host-skills-" });
      yield* fs.makeDirectory(path.join(root, ".agents", "skills", "alpha"), { recursive: true });
      yield* fs.makeDirectory(path.join(root, ".agents", "skills", "nested", "beta"), {
        recursive: true,
      });
      yield* fs.writeFileString(path.join(root, ".agents", "skills", "alpha", "SKILL.md"), "a");
      yield* fs.writeFileString(
        path.join(root, ".agents", "skills", "nested", "beta", "skill.md"),
        "b",
      );

      const discovered = yield* discoverHostAgentSkillPaths(root);
      expect(discovered).toHaveLength(2);
      expect(discovered.every((entry) => !entry.includes("\\"))).toBe(true);
      const toml = buildCodexAgentConfigToml(discovered);
      expect(toml).toContain("[[skills.config]]");
      expect(toml).toContain("alpha/SKILL.md");
      expect(toml).toContain("nested/beta/skill.md");
    }).pipe(Effect.scoped, Effect.provide(services)),
  );
});
