import {
  EnvironmentId,
  MessageId,
  type OrchestrationV2Run,
  type OrchestrationV2ThreadProjection,
  type OrchestrationV2TurnItem,
  ProviderInstanceId,
  RunId,
  TurnItemId,
} from "@nabla-engine/contracts";
import * as Option from "effect/Option";
import { AsyncResult, Atom, AtomRegistry } from "effect/reactivity";
import { describe, expect, it } from "vite-plus/test";

import { withoutContinuedRestartRows } from "./nablaRestartRows.ts";
import { v2Now, v2Projection, v2ThreadId } from "./orchestrationV2TestFixtures.ts";
import { createEnvironmentThreadDetailAtoms } from "./threadDetail.ts";
import { EMPTY_ENVIRONMENT_THREAD_STATE } from "./threadState.ts";

type Row = OrchestrationV2ThreadProjection["visibleTurnItems"][number];

const instance = ProviderInstanceId.make("claudeAgent");

const run = (
  ordinal: number,
  status: OrchestrationV2Run["status"],
  options: { readonly continues?: number; readonly began?: boolean } = {},
): OrchestrationV2Run => ({
  id: RunId.make(`run-${ordinal}`),
  threadId: v2ThreadId,
  ordinal,
  providerInstanceId: instance,
  modelSelection: { instanceId: instance, model: "claude" },
  providerThreadId: null,
  userMessageId: MessageId.make(`message-${ordinal}`),
  rootNodeId: null,
  activeAttemptId: null,
  status,
  requestedAt: v2Now,
  startedAt: options.began === false ? null : v2Now,
  completedAt: null,
  checkpointId: null,
  contextHandoffId: null,
  ...(options.continues === undefined
    ? {}
    : { restartContinuationOfRunId: RunId.make(`run-${options.continues}`) }),
});

const base = (ordinal: number, id: string) => ({
  id: TurnItemId.make(id),
  threadId: v2ThreadId,
  runId: RunId.make(`run-${ordinal}`),
  nodeId: null,
  providerThreadId: null,
  providerTurnId: null,
  nativeItemRef: null,
  parentItemId: null,
  ordinal,
  status: "completed" as const,
  title: null,
  startedAt: v2Now,
  completedAt: v2Now,
  updatedAt: v2Now,
});

const row = (item: OrchestrationV2TurnItem): Row => ({
  item,
  position: item.ordinal,
  visibility: "local",
  sourceThreadId: v2ThreadId,
  sourceItemId: item.id,
});

const cancelled = (ordinal: number, title: string): Row =>
  row({
    ...base(ordinal, `turn-item:run:run-${ordinal}:signal:server-recovery`),
    title,
    type: "system_notice",
    message: "Cancelled because the server restarted before the provider work completed.",
  });

const resumed = (ordinal: number): Row =>
  row({
    ...base(ordinal, `turn-item:message:message-${ordinal}`),
    type: "notification",
    source: { kind: "system" },
    outcome: "updated",
    summary: `Nabla restarted and resumed this turn (${ordinal})`,
    detail: "Continue where you left off.",
  });

const shown = (rows: ReadonlyArray<Row>) =>
  rows.map(({ item }) => (item.type === "notification" ? item.summary : item.title));

describe("the rows of a chat that went on after a restart", () => {
  it("say it once, also when the app paused the chat before it restarted", () => {
    const rows = [
      cancelled(1, "Server restarted"),
      resumed(2),
      cancelled(2, "Server shut down"),
      resumed(3),
    ];
    const runs = [
      run(1, "cancelled"),
      run(2, "cancelled", { continues: 1, began: false }),
      run(3, "running", { continues: 2 }),
    ];
    expect(shown(withoutContinuedRestartRows(rows, runs))).toEqual([
      "Nabla restarted and resumed this turn (3)",
    ]);
  });

  it("keep a line for every restart its turn lived through", () => {
    const rows = [cancelled(1, "Server restarted"), resumed(2), cancelled(2, "Server restarted")];
    const runs = [run(1, "cancelled"), run(2, "cancelled", { continues: 1 })];
    // Nothing went on with the second run, so why it ended has to stay.
    expect(shown(withoutContinuedRestartRows(rows, runs))).toEqual([
      "Nabla restarted and resumed this turn (2)",
      "Server restarted",
    ]);
    expect(
      shown(
        withoutContinuedRestartRows(
          [...rows, resumed(3)],
          [...runs, run(3, "running", { continues: 2 })],
        ),
      ),
    ).toEqual([
      "Nabla restarted and resumed this turn (2)",
      "Nabla restarted and resumed this turn (3)",
    ]);
  });

  it("stay as they are where no turn went on", () => {
    const rows = [cancelled(1, "Server restarted")];
    expect(withoutContinuedRestartRows(rows, [run(1, "cancelled")])).toBe(rows);
  });

  it("reach the chat without those lines, and hold still while other runs change", () => {
    const projection = {
      ...v2Projection,
      runs: [run(1, "cancelled"), run(2, "starting", { continues: 1 })],
      visibleTurnItems: [cancelled(1, "Server restarted"), resumed(2)],
    };
    const state = Atom.make(
      AsyncResult.success({
        ...EMPTY_ENVIRONMENT_THREAD_STATE,
        data: Option.some<OrchestrationV2ThreadProjection>(projection),
      }),
    );
    const ref = { environmentId: EnvironmentId.make("environment-1"), threadId: v2ThreadId };
    const rowsAtom = createEnvironmentThreadDetailAtoms(() => state).visibleTurnItemsAtom(ref);
    const registry = AtomRegistry.make();
    registry.mount(rowsAtom);
    const before = registry.get(rowsAtom);
    expect(shown(before)).toEqual(["Nabla restarted and resumed this turn (2)"]);

    registry.set(
      state,
      AsyncResult.success({
        ...EMPTY_ENVIRONMENT_THREAD_STATE,
        data: Option.some({
          ...projection,
          runs: [run(1, "cancelled"), run(2, "running", { continues: 1 })],
        }),
      }),
    );
    expect(registry.get(rowsAtom)).toBe(before);
    registry.dispose();
  });
});
