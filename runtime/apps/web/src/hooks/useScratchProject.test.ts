import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { type EnvironmentId, ProjectId } from "@nabla-engine/contracts";
import { AtomRegistry } from "effect/reactivity";
import { describe, expect, it, vi } from "vite-plus/test";

import type { NablaChatScope } from "~/nabla/openEnvironment.logic";
import { createScratchProjectActions } from "./useScratchProject";

const command = vi.hoisted(() => ({ run: vi.fn() }));
vi.mock(import("@nabla-engine/client-runtime/state/runtime"), async (original) => ({
  ...(await original()),
  runAtomCommand: command.run,
}));

const local = "local" as EnvironmentId;
const remote = "remote" as EnvironmentId;
const other = "other" as EnvironmentId;

function scratchEnvironment(environmentId: EnvironmentId, scratchWorkspaceRoot: string | null) {
  return {
    environmentId,
    connection: { phase: "connected" },
    serverConfig: { scratchWorkspaceRoot },
  } as never;
}

function actions(
  primary: EnvironmentId | null,
  localRoot: string | null,
  remoteRoot: string | null = "/remote/scratch",
  overrides: {
    readonly chatScope?: () => NablaChatScope;
    readonly routeKey?: () => string;
    readonly handleNewThread?: () => Promise<null>;
  } = {},
) {
  const environments = [
    scratchEnvironment(local, localRoot),
    scratchEnvironment(remote, remoteRoot),
    scratchEnvironment(other, "/other/scratch"),
  ];
  return createScratchProjectActions({
    environments: () => environments,
    primaryEnvironmentId: () => primary,
    registry: AtomRegistry.make(),
    handleNewThread: overrides.handleNewThread ?? (async () => null),
    chatScope: overrides.chatScope ?? (() => null),
    routeKey: overrides.routeKey ?? (() => "/"),
  });
}

describe("scratchEnvironmentId", () => {
  it("prefers the primary environment over the one on screen", () => {
    expect(actions(local, "/local/scratch").scratchEnvironmentId(remote)).toBe(local);
    expect(actions(local, "/local/scratch").scratchEnvironmentId(null)).toBe(local);
  });

  it("falls back when the primary environment offers no scratch root", () => {
    expect(actions(local, null).scratchEnvironmentId(remote)).toBe(remote);
    expect(actions(null, null).scratchEnvironmentId(remote)).toBe(remote);
    expect(actions(null, null, null).scratchEnvironmentId(remote)).toBe(other);
    expect(actions(local, null).scratchEnvironmentId(null)).toBeNull();
  });

  it("regression: after Nabla opened a computer, starts only there and never on this one", () => {
    const scoped = (scope: NablaChatScope, remoteRoot: string | null = "/remote/scratch") =>
      actions(local, "/local/scratch", remoteRoot, { chatScope: () => scope }).scratchEnvironmentId(
        local,
      );
    expect(scoped({ environmentId: remote })).toBe(remote);
    expect(scoped({ environmentId: remote }, null)).toBeNull();
    expect(scoped({ environmentId: null })).toBeNull();
  });
});

describe("startScratchThread", () => {
  it.each([
    ["starts the chat when the Chat stayed where it was asked", false, 1],
    ["drops it when another computer was picked while its project opened", true, 0],
  ])("%s", async (_, moved, starts) => {
    let finish: (result: unknown) => void = () => undefined;
    command.run.mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    const handleNewThread = vi.fn(async () => null);
    let location = "/nabla/environment/remote";
    const scratch = actions(local, "/local/scratch", "/remote/scratch", {
      handleNewThread,
      routeKey: () => location,
    });

    const started = scratch.startScratchThread(remote);
    if (moved) location = "/nabla/environment/other";
    finish({ _tag: "Success", value: { environmentId: remote, id: ProjectId.make("scratch") } });
    await started;

    expect(handleNewThread).toHaveBeenCalledTimes(starts);
    if (starts > 0) {
      expect(handleNewThread).toHaveBeenCalledWith(
        scopeProjectRef(remote, ProjectId.make("scratch")),
      );
    }
  });

  it("regression: the draft picker's No project gets its project only while the Chat stays put", async () => {
    let key = "/draft/a *";
    const scratch = actions(local, "/local/scratch", "/remote/scratch", { routeKey: () => key });
    const opening = (moveTo?: string) => {
      let finish: (result: unknown) => void = () => undefined;
      command.run.mockReturnValueOnce(
        new Promise((resolve) => {
          finish = resolve;
        }),
      );
      const opened = scratch.openScratchProjectHere(local);
      if (moveTo !== undefined) key = moveTo;
      finish({ _tag: "Success", value: { environmentId: local, id: ProjectId.make("scratch") } });
      return opened;
    };

    expect(await opening()).toMatchObject({ environmentId: local });
    // Connect opened the remote computer's conversation while the project opened: no new draft.
    expect(await opening("/remote/thread-remote remote")).toBeNull();
  });
});
