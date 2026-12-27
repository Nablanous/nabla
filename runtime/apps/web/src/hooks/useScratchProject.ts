import { RegistryContext } from "@effect/atom-react";
import { scopeProjectRef } from "@nabla-engine/client-runtime/environment";
import { availableScratchWorkspaceRoot } from "@nabla-engine/client-runtime/operations/projects";
import {
  isAtomCommandInterrupted,
  runAtomCommand,
  squashAtomCommandFailure,
} from "@nabla-engine/client-runtime/state/runtime";
import type { EnvironmentProject } from "@nabla-engine/client-runtime/state/shell";
import type { EnvironmentId } from "@nabla-engine/contracts";
import { useRouter } from "@tanstack/react-router";
import type { AtomRegistry } from "effect/reactivity";
import { useContext } from "react";

import { stackedThreadToast, toastManager } from "~/components/ui/toast";
import {
  type EnvironmentPresentation,
  useEnvironments,
  usePrimaryEnvironmentId,
} from "~/state/environments";
import { projectEnvironment } from "~/state/projects";
import { readChatStartKey, useNablaChatScope } from "~/nabla/openEnvironment";
import type { NablaChatScope } from "~/nabla/openEnvironment.logic";
import { type NewThreadHandler, useNewThreadHandler } from "./useHandleNewThread";

function reportScratchFailure(title: string, error: unknown) {
  toastManager.add(
    stackedThreadToast({
      type: "error",
      title,
      description: error instanceof Error ? error.message : "An error occurred.",
    }),
  );
}

type ScratchEnvironment = Pick<EnvironmentPresentation, "connection" | "serverConfig"> & {
  readonly environmentId: EnvironmentId;
};

export function createScratchProjectActions(input: {
  readonly environments: () => Iterable<ScratchEnvironment>;
  readonly primaryEnvironmentId: () => EnvironmentId | null;
  readonly registry: AtomRegistry.AtomRegistry;
  readonly handleNewThread: NewThreadHandler;
  /** Nabla: the computer Nabla opened, where a chat without a project starts (interface 6). */
  readonly chatScope: () => NablaChatScope;
  /** Where the Chat is (`readChatStartKey`): a start whose key changed while it waited is dropped. */
  readonly routeKey: () => string;
}) {
  const scratchWorkspaceRootFor = (environmentId: EnvironmentId | null): string | null => {
    let environment: ScratchEnvironment | undefined;
    for (const entry of input.environments()) {
      if (entry.environmentId === environmentId) environment = entry;
    }
    return availableScratchWorkspaceRoot(environment?.connection.phase, environment?.serverConfig);
  };

  // The primary (local) environment wins; `fallback` only applies when it offers no scratch root.
  const scratchEnvironmentId = (fallback: EnvironmentId | null): EnvironmentId | null => {
    const scope = input.chatScope();
    if (scope !== null) {
      const scoped = scope.environmentId;
      return scoped !== null && scratchWorkspaceRootFor(scoped) !== null ? scoped : null;
    }
    const primary = input.primaryEnvironmentId();
    if (primary !== null && scratchWorkspaceRootFor(primary) !== null) return primary;
    if (fallback !== null && scratchWorkspaceRootFor(fallback) !== null) return fallback;
    const offering = [...input.environments()].filter(
      (entry) => scratchWorkspaceRootFor(entry.environmentId) !== null,
    );
    return offering.length === 1 ? (offering[0]?.environmentId ?? null) : null;
  };

  const openScratchProject = async (
    environmentId: EnvironmentId,
    failureTitle = "Could not start without a project",
  ): Promise<EnvironmentProject | null> => {
    const command = projectEnvironment.openScratch;
    const result = await runAtomCommand(
      input.registry,
      command,
      { environmentId, input: {} },
      { label: command.label, reportFailure: false, reportDefect: true },
    );
    if (result._tag === "Success") return result.value;
    if (!isAtomCommandInterrupted(result)) {
      reportScratchFailure(failureTitle, squashAtomCommandFailure(result));
    }
    return null;
  };

  // Null when the Chat moved while it opened, such as to a computer Nabla opened meanwhile.
  const openScratchProjectHere = async (
    environmentId: EnvironmentId,
  ): Promise<EnvironmentProject | null> => {
    const requestedAt = input.routeKey();
    const project = await openScratchProject(environmentId);
    return project !== null && input.routeKey() === requestedAt ? project : null;
  };

  const startScratchThread = async (environmentId: EnvironmentId) => {
    const project = await openScratchProjectHere(environmentId);
    if (project) {
      await input
        .handleNewThread(scopeProjectRef(project.environmentId, project.id))
        .catch((error: unknown) =>
          reportScratchFailure("Could not start without a project", error),
        );
    }
  };

  return {
    scratchWorkspaceRootFor,
    scratchEnvironmentId,
    openScratchProject,
    openScratchProjectHere,
    startScratchThread,
  };
}

export function useScratchProject() {
  const { environments } = useEnvironments();
  const primaryEnvironmentId = usePrimaryEnvironmentId();
  const registry = useContext(RegistryContext);
  const router = useRouter();
  const handleNewThread = useNewThreadHandler();
  const chatScope = useNablaChatScope();
  return createScratchProjectActions({
    environments: () => environments,
    primaryEnvironmentId: () => primaryEnvironmentId,
    registry,
    handleNewThread,
    chatScope: () => chatScope,
    routeKey: () => readChatStartKey(router),
  });
}
