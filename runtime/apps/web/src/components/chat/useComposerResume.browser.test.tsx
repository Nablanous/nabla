import { EnvironmentId, ProviderInstanceId, RunId, ThreadId } from "@nabla-engine/contracts";
import type { AtomCommandResult } from "@nabla-engine/client-runtime/state/runtime";
import * as Cause from "effect/Cause";
import { AsyncResult } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

const state = vi.hoisted(() => ({
  startedTurn: null as ReturnType<typeof deferred<unknown>> | null,
  turnFailure: null as Error | null,
  turnsStarted: 0,
}));

vi.mock(import("../../state/use-orchestration-command"), async (importOriginal) => ({
  ...(await importOriginal()),
  useOrchestrationCommand: (() => async (value: { readonly input: unknown }) => {
    state.turnsStarted += 1;
    state.startedTurn?.resolve(value.input);
    return state.turnFailure
      ? AsyncResult.failure(Cause.fail(state.turnFailure))
      : AsyncResult.success(undefined);
  }) as never,
}));

import { render } from "../../../test/render";
import type { ComposerHandleRef } from "../../composerHandleContext";
import { useComposerResume } from "./useComposerResume";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}

function setup() {
  const startedTurn = deferred<unknown>();
  state.startedTurn = startedTurn;
  state.turnFailure = null;
  state.turnsStarted = 0;
  return { startedTurn };
}

const threadA = ThreadId.make("thread:a");
const threadAModel = { instanceId: ProviderInstanceId.make("codex"), model: "gpt-5.5" };
const threadBModel = { instanceId: ProviderInstanceId.make("claudeAgent"), model: "claude-opus" };

function composerShowing(
  selectedModelSelection: typeof threadAModel,
  providerSendBlockReason: string | null = null,
) {
  return { getSendContext: () => ({ selectedModelSelection, providerSendBlockReason }) } as never;
}

function ResumeButton(props: {
  readonly composerRef: ComposerHandleRef;
  readonly persistSettings: () => Promise<AtomCommandResult<void, unknown>>;
  readonly setThreadError?: (threadId: ThreadId | null, error: string | null) => void;
}) {
  const { onResume } = useComposerResume({
    environmentId: EnvironmentId.make("environment:test"),
    routeThreadKey: "environment:test:thread:a",
    currentRouteThreadKeyRef: { current: "environment:test:thread:a" },
    activeThread: { id: threadA } as never,
    resumableRunId: RunId.make("run:interrupted"),
    hasHeldQueuedRuns: false,
    canResume: true,
    isSendBusy: false,
    isRevertingCheckpoint: false,
    threadDetailLoading: false,
    activeEnvironmentUnavailable: false,
    runtimeMode: "full-access",
    localCheckoutBranchMismatch: null,
    composerRef: props.composerRef,
    persistThreadSettingsForNextTurn: props.persistSettings,
    clearUsageLimitsFor: () => undefined,
    scrollToEnd: () => undefined,
    setThreadError: props.setThreadError ?? (() => undefined),
  });
  return (
    <button type="button" onClick={() => void onResume()}>
      Resume
    </button>
  );
}

it("asks for a model instead of resuming on one the composer cannot send to", async () => {
  setup();
  const persistSettings = vi.fn(async () => AsyncResult.success(undefined));
  const setThreadError = vi.fn();
  const gone = { instanceId: ProviderInstanceId.make("localModel"), model: "helper@r1@labs" };
  await using screen = await render(
    <ResumeButton
      composerRef={{ current: composerShowing(gone, "Choose a model to continue.") }}
      persistSettings={persistSettings}
      setThreadError={setThreadError}
    />,
  );

  await screen.getByRole("button", { name: "Resume" }).click();

  expect(setThreadError.mock.calls).toEqual([[threadA, "Choose a model to continue."]]);
  expect(persistSettings).not.toHaveBeenCalled();
  expect(state.turnsStarted).toBe(0);
});

it("says only that the thread could not resume when the turn fails", async () => {
  setup();
  state.turnFailure = new Error("Model labs:ep_1111111111111111@r1 is not available");
  const reported = deferred<unknown>();
  await using screen = await render(
    <ResumeButton
      composerRef={{ current: composerShowing(threadAModel) }}
      persistSettings={async () => AsyncResult.success(undefined)}
      setThreadError={(threadId, error) => {
        if (error !== null) reported.resolve([threadId, error]);
      }}
    />,
  );

  await screen.getByRole("button", { name: "Resume" }).click();

  expect(await reported.promise).toEqual([threadA, "Could not resume thread."]);
});

it("continues on the resumed thread's model after the composer moves to another thread", async () => {
  const { startedTurn } = setup();
  const settingsPersisted = deferred<AtomCommandResult<void, unknown>>();
  // ChatView keeps one composer across thread routes, so its ref follows navigation.
  const composerRef: ComposerHandleRef = { current: composerShowing(threadAModel) };
  await using screen = await render(
    <ResumeButton composerRef={composerRef} persistSettings={() => settingsPersisted.promise} />,
  );

  await screen.getByRole("button", { name: "Resume" }).click();
  composerRef.current = composerShowing(threadBModel);
  settingsPersisted.resolve(AsyncResult.success(undefined));

  expect(await startedTurn.promise).toMatchObject({
    threadId: threadA,
    manualContinuationOfRunId: "run:interrupted",
    modelSelection: threadAModel,
  });
});
