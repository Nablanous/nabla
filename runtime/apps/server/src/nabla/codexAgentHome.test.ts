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
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Layer from "effect/Layer";
import * as Path from "effect/Path";
import * as PlatformError from "effect/PlatformError";
import * as Schema from "effect/Schema";
import { describe, vi } from "vite-plus/test";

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
import { finish } from "./finish.testkit.ts";

const services = Layer.mergeAll(NodeServices.layer, NodeCrypto.layer);
const decodeCodexSettings = Schema.decodeSync(CodexSettings);

vi.mock("node:fs/promises", async (importOriginal) => {
  const fs = await importOriginal<typeof NodeFSP>();
  return {
    ...fs,
    symlink: async (...args: Parameters<typeof fs.symlink>) => {
      if (args[2] === "file" && String(args[1]).includes("no-symlinks-")) {
        throw Object.assign(new Error("File symlinks unavailable"), { code: "EPERM" });
      }
      return fs.symlink(...args);
    },
    link: async (...args: Parameters<typeof fs.link>) => {
      if (String(args[1]).includes("cross-volume")) {
        throw Object.assign(new Error("Different volumes"), { code: "EXDEV" });
      }
      return fs.link(...args);
    },
  };
});

const signIn = (revision: number, account = "builder") =>
  JSON.stringify({
    revision,
    tokens: { account_id: account },
    last_refresh: `2026-12-01T00:00:0${revision}Z`,
  });

const windowsHomes = Effect.fn("windowsHomes")(function* (
  volume: string,
  initial = '{"revision":1}',
) {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const root = yield* fs.makeTempDirectoryScoped({ prefix: "no-symlinks-" });
  const account = path.join(root, "account");
  yield* fs.makeDirectory(account);
  yield* fs.writeFileString(path.join(account, "auth.json"), initial);
  yield* fs.writeFileString(path.join(account, "AGENTS.md"), "Personal instructions");
  const resolve = Effect.fn("resolve")(function* (name: string, homePath = account) {
    return yield* resolveCodexAgentHomeLayout({
      stateDir: path.join(root, volume),
      instanceId: NablaInstanceId.make(name),
      baseLayout: yield* resolveCodexHomeLayout(decodeCodexSettings({ homePath })),
    });
  });
  const a = yield* resolve("nabla-builder");
  const b = yield* resolve("nabla-reviewer");
  const prepare = (layout: typeof a) => materializeCodexAgentHome(layout, { userHome: root });
  yield* Effect.all([prepare(a), prepare(b)], { concurrency: "unbounded" });
  return { account, a, b, prepare, resolve, root };
});

describe("codexAgentHome", () => {
  it.effect("starts twelve agents together after each skill change with one config update", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { a, root, prepare, resolve } = yield* windowsHomes("same-volume");
      const homes = yield* Effect.forEach(
        Array.from({ length: 12 }, (_, i) => i),
        (i) => resolve(`nabla-agent-${i}`),
      );
      const config = path.join(a.isolatedHomePath, "config.toml");
      let writes = 0;
      let busy = true;
      const observed = FileSystem.make({
        ...fs,
        readFile: (file) => {
          if (file !== config || !busy) return fs.readFile(file);
          busy = false;
          return Effect.fail(
            PlatformError.systemError({
              _tag: "PermissionDenied",
              module: "FileSystem",
              method: "readFile",
              cause: Object.assign(new Error("Busy"), { code: "EACCES" }),
            }),
          );
        },
        rename: (from, to) =>
          fs.rename(from, to).pipe(
            Effect.tap(
              Effect.sync(() => {
                if (to === config) writes++;
              }),
            ),
          ),
      });
      yield* prepare(a).pipe(Effect.provideService(FileSystem.FileSystem, observed), finish);
      expect(writes).toBe(0);
      for (let round = 1; round <= 4; round++) {
        const skill = path.join(root, ".agents", "skills", `skill-${round}`);
        yield* fs.makeDirectory(skill, { recursive: true });
        yield* fs.writeFileString(path.join(skill, "SKILL.md"), "test");
        const started = yield* Effect.forEach(homes, prepare, { concurrency: "unbounded" }).pipe(
          Effect.provideService(FileSystem.FileSystem, observed),
          finish,
        );
        expect(started.filter((result) => result.authMode === "shared")).toHaveLength(12);
        expect(yield* fs.readFileString(config)).toContain(`skill-${round}/SKILL.md`);
        expect(writes).toBe(round);
      }
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("keeps the shared home when a later lock link probe would fail", () =>
    Effect.gen(function* () {
      const { a, resolve } = yield* windowsHomes("same-volume");
      expect(a.sharedWindowsHome).toBeDefined();
      using _locked = vi
        .spyOn(NodeFSP, "link")
        .mockRejectedValue(Object.assign(new Error("Lock busy"), { code: "EBUSY" }));
      expect(yield* resolve("nabla-builder")).toEqual(a);
      expect((yield* resolve("nabla-worker")).isolatedHomePath).toBe(a.isolatedHomePath);
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("retries a transient Windows lock on the shared sign-in", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, a, prepare } = yield* windowsHomes("same-volume", signIn(1));
      yield* fs.writeFileString(path.join(account, "auth.json"), signIn(2));
      using _locked = vi
        .spyOn(NodeFSP, "rename")
        .mockRejectedValueOnce(Object.assign(new Error("Scanner reading"), { code: "EPERM" }));
      expect((yield* finish(prepare(a))).authMode).toBe("shared");
      expect(yield* fs.readFileString(path.join(a.isolatedHomePath, "auth.json"))).toBe(signIn(2));
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("follows an account sign-in symlink and preserves it on refresh", (ctx) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, a, root, prepare } = yield* windowsHomes("same-volume", signIn(1));
      const target = path.join(root, "linked.json");
      const owner = path.join(account, "auth.json");
      const shared = path.join(a.isolatedHomePath, "auth.json");
      yield* fs.writeFileString(target, signIn(2));
      yield* fs.remove(owner);
      const linked = yield* fs.symlink(target, owner).pipe(
        Effect.as(true),
        Effect.catchIf(
          (error) => error.reason._tag === "PermissionDenied",
          () => Effect.succeed(false),
        ),
      );
      if (!linked) return ctx.skip("Requires permission to create file symlinks.");
      yield* prepare(a);
      expect(yield* fs.readFileString(shared)).toBe(signIn(2));
      yield* fs.writeFileString(shared, signIn(3));
      yield* syncCodexAgentAuth(a);
      expect(yield* fs.readFileString(target)).toBe(signIn(3));
      expect((yield* Effect.promise(() => NodeFSP.lstat(owner))).isSymbolicLink()).toBe(true);
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("shares Windows agent refreshes even when Codex replaces auth.json", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, a, b, prepare, resolve, root } = yield* windowsHomes("same-volume");
      const auth = (home: string) => path.join(home, "auth.json");
      const replace = (home: string, revision: number) =>
        Effect.gen(function* () {
          const temp = path.join(home, ".auth-tmp");
          yield* fs.writeFileString(temp, JSON.stringify({ revision }));
          yield* fs.rename(temp, auth(home));
        });

      yield* replace(a.isolatedHomePath, 2);
      expect(yield* fs.readFileString(auth(b.isolatedHomePath))).toBe('{"revision":2}');
      expect(yield* syncCodexAgentAuth(a)).toBe("shared");
      expect(yield* fs.readFileString(auth(account))).toBe('{"revision":2}');
      yield* replace(b.isolatedHomePath, 3);
      expect(yield* fs.readFileString(auth(a.isolatedHomePath))).toBe('{"revision":3}');
      yield* syncCodexAgentAuth(b);
      expect(yield* fs.readFileString(auth(account))).toBe('{"revision":3}');
      for (const home of [a.isolatedHomePath, b.isolatedHomePath]) {
        expect(yield* fs.exists(path.join(home, "AGENTS.md"))).toBe(false);
        for (const lock of ["auth.lock", "auth.json.lock"]) {
          const identity = (dir: string) =>
            Effect.promise(() => NodeFSP.stat(path.join(dir, lock), { bigint: true }));
          expect((yield* identity(home)).ino).toBe((yield* identity(account)).ino);
        }
        // Codex refuses to replace a multiply linked credential file.
        expect((yield* Effect.promise(() => NodeFSP.stat(auth(home)))).nlink).toBe(1);
      }

      // A refresh left in the agent home must never replace a new account sign-in.
      yield* replace(a.isolatedHomePath, 9);
      yield* replace(account, 4);
      yield* Effect.promise(() => NodeFSP.utimes(auth(account), 1_700_000_000, 1_700_000_000));
      yield* syncCodexAgentAuth(a);
      expect(yield* fs.readFileString(auth(b.isolatedHomePath))).toBe('{"revision":4}');
      const other = yield* resolve("nabla-builder", path.join(root, "other"));
      expect((yield* prepare(other)).authMode).toBe("none");
      expect(yield* fs.exists(auth(other.isolatedHomePath))).toBe(false);
      yield* replace(other.sourceAuthHomePath, 5);
      expect(yield* syncCodexAgentAuth(other)).toBe("shared");
      expect(yield* fs.readFileString(auth(other.isolatedHomePath))).toBe('{"revision":5}');
      expect(yield* fs.readFileString(auth(account))).toBe('{"revision":4}');

      yield* replace(b.isolatedHomePath, 6);
      yield* fs.remove(auth(account));
      expect(yield* syncCodexAgentAuth(b)).toBe("none");
      expect(yield* fs.exists(auth(a.isolatedHomePath))).toBe(false);
      expect(yield* fs.exists(auth(b.isolatedHomePath))).toBe(false);
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("retires an old agent copy without importing it into a different account", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, prepare, resolve } = yield* windowsHomes("same-volume");
      const legacy = yield* resolve("nabla-worker").pipe(
        Effect.provideService(HostProcess.Platform, "linux"),
      );
      yield* fs.makeDirectory(legacy.isolatedHomePath, { recursive: true });
      const old = path.join(legacy.isolatedHomePath, "auth.json");
      yield* fs.writeFileString(old, '{"revision":9}');
      yield* prepare(yield* resolve("nabla-worker"));
      expect(yield* fs.exists(old)).toBe(false);
      expect(yield* fs.readFileString(path.join(account, "auth.json"))).toBe('{"revision":1}');
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("keeps the latest same-account refresh when retiring a legacy copy", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, a, prepare } = yield* windowsHomes("same-volume", signIn(1));
      const legacy = a.sharedWindowsHome!.legacyHome;
      const old = path.join(legacy, "auth.json");
      const owner = path.join(account, "auth.json");
      const shared = path.join(a.isolatedHomePath, "auth.json");
      yield* fs.makeDirectory(legacy, { recursive: true });
      yield* fs.writeFileString(old, signIn(3));
      yield* Effect.promise(() => NodeFSP.utimes(old, 1_700_000_000, 1_700_000_000));
      yield* prepare(a);
      expect(yield* fs.readFileString(owner)).toBe(signIn(3));
      expect(yield* fs.readFileString(shared)).toBe(signIn(3));
      expect(yield* fs.exists(old)).toBe(false);
      for (const stale of [signIn(2), signIn(4, "other"), signIn(5, "")]) {
        yield* fs.writeFileString(old, stale);
        yield* prepare(a);
        expect(yield* fs.readFileString(owner)).toBe(signIn(3));
        expect(yield* fs.exists(old)).toBe(false);
      }
      yield* fs.remove(owner);
      yield* fs.writeFileString(old, signIn(6));
      expect((yield* prepare(a)).authMode).toBe("none");
      expect(yield* fs.exists(owner)).toBe(false);
      expect(yield* fs.exists(old)).toBe(false);
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("starts with a locked legacy copy and retires it on the next start", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { a, prepare } = yield* windowsHomes("same-volume", signIn(2));
      const legacy = a.sharedWindowsHome!.legacyHome;
      const old = path.join(legacy, "auth.json");
      yield* fs.makeDirectory(legacy, { recursive: true });
      for (const code of ["EBUSY", "EPERM", "EACCES"]) {
        yield* fs.writeFileString(old, signIn(1));
        {
          const { unlink } = yield* Effect.promise(() =>
            vi.importActual<typeof NodeFSP>("node:fs/promises"),
          );
          using _locked = vi.spyOn(NodeFSP, "unlink").mockImplementation(async (file) => {
            if (file === old) throw Object.assign(new Error("Scanner reading"), { code });
            return unlink(file);
          });
          expect((yield* finish(prepare(a))).authMode).toBe("shared");
          expect(yield* fs.exists(old)).toBe(true);
        }
        yield* prepare(a);
        expect(yield* fs.exists(old)).toBe(false);
      }
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("preserves a newer agent refresh across an account rewrite but respects a switch", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, a } = yield* windowsHomes("same-volume", signIn(1));
      const owner = path.join(account, "auth.json");
      const shared = path.join(a.isolatedHomePath, "auth.json");
      for (const [current, expected] of [
        [signIn(1), signIn(3)],
        [signIn(4), signIn(4)],
        [signIn(1, "other"), signIn(1, "other")],
        [signIn(1, ""), signIn(1, "")],
      ] as const) {
        const temp = path.join(account, "replacement");
        yield* fs.writeFileString(temp, current);
        yield* fs.rename(temp, owner);
        yield* fs.writeFileString(shared, signIn(3));
        yield* syncCodexAgentAuth(a);
        expect(yield* fs.readFileString(owner)).toBe(expected);
        expect(yield* fs.readFileString(shared)).toBe(expected);
      }
      // The account file is still the one this home was given, so only its own refresh can follow.
      // The line break changes the size: two writes within a millisecond can share a file time.
      const refreshed = `${signIn(5, "")}\n`;
      yield* fs.writeFileString(shared, refreshed);
      yield* syncCodexAgentAuth(a);
      expect(yield* fs.readFileString(owner)).toBe(refreshed);
      yield* fs.writeFileString(shared, signIn(6, "other"));
      yield* syncCodexAgentAuth(a);
      expect(yield* fs.readFileString(owner)).toBe(refreshed);
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("waits for an older Codex to finish writing, then gives up on a broken file", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, a } = yield* windowsHomes("same-volume", signIn(1));
      const owner = path.join(account, "auth.json");
      const shared = path.join(a.isolatedHomePath, "auth.json");
      yield* fs.writeFileString(shared, "");
      const { readFile } = yield* Effect.promise(() =>
        vi.importActual<typeof NodeFSP>("node:fs/promises"),
      );
      {
        let reads = 0;
        using _writing = vi.spyOn(NodeFSP, "readFile").mockImplementation((async (
          ...args: Parameters<typeof readFile>
        ) => {
          const before = await readFile(...args);
          if (args[0] === shared && ++reads === 1) await NodeFSP.writeFile(shared, signIn(2));
          return before;
        }) as typeof NodeFSP.readFile);
        yield* syncCodexAgentAuth(a);
      }
      expect(yield* fs.readFileString(owner)).toBe(signIn(2));
      expect(yield* fs.readFileString(shared)).toBe(signIn(2));
      yield* fs.writeFileString(shared, '{"tokens":');
      yield* syncCodexAgentAuth(a);
      expect(yield* fs.readFileString(owner)).toBe(signIn(2));
      expect(yield* fs.readFileString(shared)).toBe(signIn(2));
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect.each(["account", "agent"])("recovers a refresh after a failed %s sync stamp", (side) =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { account, a } = yield* windowsHomes("same-volume", signIn(1));
      const owner = path.join(account, "auth.json");
      const shared = path.join(a.isolatedHomePath, "auth.json");
      const changed = side === "account" ? owner : shared;
      yield* fs.writeFileString(`${changed}.new`, signIn(2));
      yield* fs.rename(`${changed}.new`, changed);
      const stamp = `${shared}.sync`;
      const previous = yield* fs.readFileString(stamp);
      {
        const { rename } = yield* Effect.promise(() =>
          vi.importActual<typeof NodeFSP>("node:fs/promises"),
        );
        using _locked = vi.spyOn(NodeFSP, "rename").mockImplementation(async (from, to) => {
          if (to === stamp) throw Object.assign(new Error("Stamp busy"), { code: "EPERM" });
          return rename(from, to);
        });
        yield* finish(Effect.exit(syncCodexAgentAuth(a)));
        expect(yield* fs.readFileString(stamp)).toBe(previous);
        expect(yield* fs.readFileString(owner)).toBe(signIn(2));
        expect(yield* fs.readFileString(shared)).toBe(signIn(2));
      }
      yield* fs.writeFileString(shared, signIn(3));
      yield* syncCodexAgentAuth(a);
      expect(yield* fs.readFileString(owner)).toBe(signIn(3));
      expect(yield* fs.readFileString(shared)).toBe(signIn(3));
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

  it.effect("retains isolated copy sync when the Windows account is on another volume", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const path = yield* Path.Path;
      const { a, b } = yield* windowsHomes("cross-volume");
      expect(a.isolatedHomePath).not.toBe(b.isolatedHomePath);
      expect(yield* syncCodexAgentAuth(a)).toBe("copy");
      expect(yield* fs.readFileString(path.join(b.isolatedHomePath, "auth.json"))).toBe(
        '{"revision":1}',
      );
    }).pipe(
      Effect.scoped,
      Effect.provideService(HostProcess.Platform, "win32"),
      Effect.provide(services),
    ),
  );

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
      expect(["symlink", "shared", "copy"]).toContain(authMode);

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
