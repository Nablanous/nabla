import "~/index.css";

import { ConnectionTransientError } from "@nabla-engine/client-runtime/connection";
import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import {
  ORCHESTRATION_V2_WS_METHODS,
  RunId,
  ThreadId,
  TurnItemId,
  type NablaBuildAgentInput,
  type NablaEngineAgent,
  type OrchestrationV2TurnItem,
  ProviderInstanceId,
} from "@nabla-engine/contracts";
import { DEFAULT_CLIENT_SETTINGS } from "@nabla-engine/contracts/settings";
import { createMemoryHistory } from "@tanstack/react-router";
import type * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import { describe, expect, it, vi } from "vite-plus/test";
import { page, userEvent } from "vite-plus/test/browser";

import { AppRoot } from "~/AppRoot";
import "./BuildCard";
import { __setClientSettingsForTests, getClientSettings } from "~/hooks/useSettings";
import { getRouter, type AppRouter } from "~/router";
import { appAtomRegistry } from "~/rpc/atomRegistry";
import { environmentThreadDetails } from "~/state/threads";
import {
  CLAUDE_PROVIDER,
  ENVIRONMENT_ID,
  answerRpc,
  dispatchedCommands,
  emitThreadEvent,
  installFakeEnvironment,
  threadWithHistory,
  userItem,
  type FakeDriver,
  type FakeThread,
} from "../../../test/fakeEnvironment";
import { makeTestNablaHost } from "../../../test/nablaHost";
import { render } from "../../../test/render";
import { setNablaEmbedded } from "../nablaEmbedded";
import { setNablaHost } from "../native/host";
import { setChatRouter } from "../native/chatRouter";
import { replyPrefix } from "./buildCard.logic";
import type { BuilderBase, NablaBuilder } from "./builderHost";
import { cardProgressAtom } from "./useBuildCard";

const fakes = vi.hoisted(() => ({
  /** Ends the connection under the page. The next one opens once `wait` is over. */
  drop: () => {},
  wait: Promise.resolve(),
}));

// The socket is the only fake layer; see test/appScenarios.renders.tsx.
vi.mock(
  "../../../../../packages/client-runtime/src/connection/driver.ts",
  async (importOriginal) => {
    const [actual, { fakeDriver }, Layer, Deferred] = await Promise.all([
      importOriginal<{ readonly ConnectionDriver: Context.Key<unknown, FakeDriver> }>(),
      import("../../../test/fakeEnvironment"),
      import("effect/Layer"),
      import("effect/Deferred"),
    ]);
    const connect: FakeDriver["connect"] = (entry) =>
      Effect.promise(() => fakes.wait).pipe(
        Effect.andThen(fakeDriver.connect(entry)),
        Effect.map((lease) => {
          const closed = Deferred.makeUnsafe<never, ConnectionTransientError>();
          fakes.drop = () => {
            Deferred.doneUnsafe(
              closed,
              Effect.fail(
                new ConnectionTransientError({ reason: "transport", detail: "Session closed." }),
              ),
            );
          };
          return { ...lease, session: { ...lease.session, closed: Deferred.await(closed) } };
        }),
      );
    return {
      ...actual,
      layer: Layer.succeed(actual.ConnectionDriver, { ...fakeDriver, connect }),
    };
  },
);
vi.mock(import("~/rpc/requestLatencyState"), async (original) => ({
  ...(await original()),
  trackRpcRequestSent: () => {},
}));

const AT = DateTime.makeUnsafe("2026-12-31T10:00:00.000Z");

const AGENT_PLAN: NablaBuildAgentInput = {
  agents: [
    {
      id: "cad_designer",
      name: "CAD Designer",
      description: "Designs printable brackets and checks tolerances.",
      instructions: "Write all dimensions in millimeters.",
      access: "edits",
    },
  ],
};

/** The planned agent as the engine lists it once it is saved. */
const MADE = {
  agentId: "cad_designer",
  instanceId: ProviderInstanceId.make("nabla-cad_designer"),
  name: "CAD Designer",
  description: "",
  accentColor: null,
  baseDriver: "claudeAgent",
  homePath: null,
  model: "claude-opus-4-6",
  allowedModels: [],
  effort: null,
  runtimeModeCeiling: "auto-accept-edits",
  delegatable: false,
  enabled: true,
  builtIn: false,
  revision: 1,
  refusal: null,
} satisfies NablaEngineAgent;

function hostValue<T>(first: T) {
  let value = first;
  const listeners = new Set<() => void>();
  return {
    current: () => value,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    set: (next: T) => {
      value = next;
      for (const listener of listeners) listener();
    },
  };
}

function makeBuilder(): NablaBuilder {
  const bases = hostValue<{
    readonly phase: "ready";
    readonly data: ReadonlyArray<BuilderBase>;
  }>({
    phase: "ready",
    data: [
      {
        id: "claude",
        name: "Claude Code",
        kind: "engine",
        driver: "claudeAgent",
        ready: true,
        models: [{ id: "claude-opus-4-6", name: "Claude Opus 4.6" }],
      },
    ],
  });
  return {
    bases: { ...bases, retry: () => undefined },
    saveAgent: async (agent: { readonly id: string }) => ({
      agentId: agent.id,
      instanceId: `nabla-${agent.id}`,
      defaultProjectId: null,
      chatAvailable: true,
    }),
    matchesAgent: async () => false,
    saveTeam: async () => ({ id: "team", name: "Team" }),
    matchesStructure: async () => false,
    savedStructure: () => ({
      ...hostValue({ phase: "ready" as const, data: { team: undefined, workflow: undefined } }),
      retry: () => undefined,
    }),
    checkTool: async () => ({ ok: true, results: [] }),
    saveTool: async () => ({ id: "tool" }),
    saveEvals: async () => undefined,
    apps: {
      catalog: hostValue([]),
      connect: async () => undefined,
      detach: async () => undefined,
      openMarketplace: () => undefined,
      tools: async () => null,
    },
  } as unknown as NablaBuilder;
}

function agentCardItem(
  threadId: ThreadId,
  itemId: string,
  ordinal: number,
  runId: RunId,
): OrchestrationV2TurnItem {
  return {
    id: TurnItemId.make(itemId),
    threadId,
    runId,
    nodeId: null,
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal,
    status: "completed",
    title: null,
    startedAt: AT,
    completedAt: AT,
    updatedAt: AT,
    type: "dynamic_tool",
    toolName: "mcp__nabla-engine__nabla_build_agent",
    input: AGENT_PLAN,
    output: { shown: true, next: "wait" },
  };
}

function cardPath(threadId: string, itemId: string): string {
  return `/nabla/card/${encodeURIComponent(threadId)}/${encodeURIComponent(itemId)}`;
}

function setup(
  stack: DisposableStack,
  fixtures: ReadonlyArray<FakeThread>,
  cardKeys: ReadonlyArray<readonly [string, string]>,
) {
  stack.use(
    installFakeEnvironment(fixtures, {
      acceptCommands: true,
      // The page's one connection outlives a test, and so does what it said first.
      providers: [CLAUDE_PROVIDER, { ...CLAUDE_PROVIDER, instanceId: MADE.instanceId }],
      settings: {
        // Without it a new chat first reads the project's file, which this fake never answers.
        defaultThreadEnvMode: "local",
        providerInstances: { [MADE.instanceId]: { driver: "claudeAgent", enabled: true } },
      },
      nablaAgents: { revision: "1", agents: [MADE], installed: [] },
    }),
  );
  const previousSettings = getClientSettings();
  stack.defer(() => __setClientSettingsForTests(previousSettings));
  __setClientSettingsForTests({
    ...DEFAULT_CLIENT_SETTINGS,
    onboardingCompletedAt: "2026-01-01T00:00:00.000Z",
  });
  const reset = () => {
    setNablaHost(null);
    setNablaEmbedded(false);
    for (const [threadId, itemId] of cardKeys) {
      appAtomRegistry.refresh(cardProgressAtom(JSON.stringify([ENVIRONMENT_ID, threadId, itemId])));
    }
  };
  reset();
  stack.defer(reset);
  setNablaHost(makeTestNablaHost({ builder: makeBuilder() }));
  setNablaEmbedded(true);
}

async function openCardPage(path: string, width = 900, height = 700): Promise<AppRouter> {
  await page.viewport(width, height);
  const router = getRouter(createMemoryHistory({ initialEntries: [path] }));
  await router.load();
  return router;
}

describe("framed NablaCardPage (/nabla/card/$threadId/$itemId)", () => {
  it("renders a waiting card and Cancel sends the card reply to its thread", async () => {
    using stack = new DisposableStack();
    const base = threadWithHistory("thread-card", 1);
    const runId = base.runs[0]!.id;
    const cardId = "card-open-1";
    const thread: FakeThread = {
      ...base,
      items: [...base.items, agentCardItem(base.id, cardId, 5, runId)],
    };
    setup(stack, [thread], [[base.id, cardId]]);

    const router = await openCardPage(cardPath(base.id, cardId));
    await using _app = await render(<AppRoot router={router} />, { router: false });

    await expect.element(page.getByText("CAD Designer")).toBeVisible();
    const cancel = page.getByRole("button", { name: /^Cancel/ });
    await expect.element(cancel).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Create" })).toBeVisible();
    await userEvent.click(cancel);

    await vi.waitFor(() => {
      const sent = dispatchedCommands().find((command) => command.type === "message.dispatch");
      expect(sent).toBeDefined();
      expect(sent?.threadId).toBe(base.id);
      if (sent?.type === "message.dispatch") {
        expect(sent.messageId.startsWith(replyPrefix(cardId))).toBe(true);
        expect(sent.text).toBe("Cancelled");
      }
    });
  });

  it("requires Open again first when a later message arrived in the chat", async () => {
    using stack = new DisposableStack();
    const base = threadWithHistory("thread-later", 1);
    const runId = base.runs[0]!.id;
    const cardId = "card-later-1";
    const thread: FakeThread = {
      ...base,
      items: [
        ...base.items,
        agentCardItem(base.id, cardId, 5, runId),
        userItem(base.id, runId, "later-msg", 6, "Wait, let us adjust the prompt"),
      ],
    };
    setup(stack, [thread], [[base.id, cardId]]);

    const router = await openCardPage(cardPath(base.id, cardId), 390, 700);
    await using _app = await render(<AppRoot router={router} />, { router: false });

    const reopen = page.getByRole("button", { name: "Open again" });
    await expect.element(reopen).toBeVisible();
    expect(document.documentElement.scrollWidth).toBeLessThanOrEqual(390);
    await userEvent.click(reopen);
    await expect.element(page.getByRole("button", { name: /^Cancel/ })).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Create" })).toBeVisible();
  });

  it("fetches a card outside the loaded timeline window via turnItem and keeps Open again", async () => {
    using stack = new DisposableStack();
    const base = threadWithHistory("thread-paged", 2);
    const runId = base.runs[0]!.id;
    const oldCardId = "card-paged-out";
    const oldCard = agentCardItem(base.id, oldCardId, 0, runId);
    setup(stack, [base], [[base.id, oldCardId]]);

    stack.use(
      answerRpc(
        ORCHESTRATION_V2_WS_METHODS.getTurnItem,
        (input: { readonly threadId: ThreadId; readonly itemId: TurnItemId }) =>
          input.threadId === base.id && input.itemId === oldCard.id
            ? Effect.succeed({ item: oldCard })
            : Effect.fail("Not found"),
      ),
    );

    const router = await openCardPage(cardPath(base.id, oldCardId));
    await using _app = await render(<AppRoot router={router} />, { router: false });

    // Loaded timeline has user messages after the paged-out card, so Open again shows first.
    await expect.element(page.getByText("CAD Designer")).toBeVisible();
    await expect.element(page.getByRole("button", { name: "Open again" })).toBeVisible();
  });

  it("keeps the card on screen while the connection comes back", async () => {
    using stack = new DisposableStack();
    const base = threadWithHistory("thread-reconnect", 1);
    const cardId = "card-reconnect-1";
    const thread: FakeThread = {
      ...base,
      items: [...base.items, agentCardItem(base.id, cardId, 5, base.runs[0]!.id)],
    };
    setup(stack, [thread], [[base.id, cardId]]);
    const status = () =>
      appAtomRegistry.get(
        environmentThreadDetails.statusAtom(scopeThreadRef(ENVIRONMENT_ID, base.id)),
      );

    const router = await openCardPage(cardPath(base.id, cardId));
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await expect.element(page.getByText("CAD Designer")).toBeVisible();
    const shown = page.getByText("CAD Designer").element();

    let comeBack = () => {};
    fakes.wait = new Promise((resolve) => (comeBack = resolve));
    stack.defer(() => (fakes.wait = Promise.resolve()));
    fakes.drop();
    await vi.waitFor(() => expect(status()).not.toBe("live"));
    // The same element: what the person did on the card is still on it.
    await expect.element(page.getByText("CAD Designer")).toBeVisible();
    expect(page.getByText("CAD Designer").element()).toBe(shown);

    comeBack();
    await vi.waitFor(() => expect(status()).toBe("live"));
    expect(page.getByText("CAD Designer").element()).toBe(shown);
    await expect.element(page.getByRole("button", { name: "Create" })).toBeVisible();
  });

  it("opens the agent it made in the chat, not on the page the card stands on", async () => {
    using stack = new DisposableStack();
    const base = threadWithHistory("thread-try", 1);
    const cardId = "card-try-1";
    const thread: FakeThread = {
      ...base,
      items: [...base.items, agentCardItem(base.id, cardId, 5, base.runs[0]!.id)],
    };
    setup(stack, [thread], [[base.id, cardId]]);

    const chat = getRouter(createMemoryHistory({ initialEntries: ["/nabla/inbox"] }));
    await chat.load();
    setChatRouter(chat);
    stack.defer(() => setChatRouter(null));

    const path = cardPath(base.id, cardId);
    const router = await openCardPage(path);
    await using _app = await render(<AppRoot router={router} />, { router: false });
    await userEvent.click(page.getByRole("button", { name: "Create" }));
    await vi.waitFor(() => expect(dispatchedCommands()).toHaveLength(1));
    // What the chat hears after the reply, which the card waits for.
    await emitThreadEvent(base.id, { type: "turn-item.updated", payload: thread.items.at(-1)! });
    await userEvent.click(page.getByRole("button", { name: /^Try it/ }));
    // Nothing draws the chat here, so it only shows in its history.
    await vi.waitFor(() => expect(chat.history.location.pathname).toMatch(/^\/draft\//), {
      timeout: 10_000,
    });
    expect(router.state.location.pathname).toBe(path);
  });

  it("shows NablaErrorState with Retry for a missing card id", async () => {
    using stack = new DisposableStack();
    const base = threadWithHistory("thread-missing", 1);
    setup(stack, [base], [[base.id, "does-not-exist"]]);

    let attempts = 0;
    stack.use(
      answerRpc(ORCHESTRATION_V2_WS_METHODS.getTurnItem, () =>
        Effect.suspend(() => {
          attempts += 1;
          return Effect.fail("Item not found");
        }),
      ),
    );

    const router = await openCardPage(cardPath(base.id, "does-not-exist"));
    await using _app = await render(<AppRoot router={router} />, { router: false });

    await expect.element(page.getByText("Couldn't load this card")).toBeVisible();
    const retry = page.getByRole("button", { name: "Retry" });
    await expect.element(retry).toBeVisible();
    const beforeRetry = attempts;
    await userEvent.click(retry);
    await vi.waitFor(() => expect(attempts).toBeGreaterThan(beforeRetry));
  });

  it("preserves literal colons and %3A sequences in thread and item ids", async () => {
    using stack = new DisposableStack();
    const encodedThreadId = "thread:delegated%3Atask:1";
    const encodedItemId = "item:tool%3Acard:9";
    const base = threadWithHistory(encodedThreadId, 1);
    const runId = base.runs[0]!.id;
    const thread: FakeThread = {
      ...base,
      items: [...base.items, agentCardItem(base.id, encodedItemId, 5, runId)],
    };
    setup(stack, [thread], [[encodedThreadId, encodedItemId]]);

    const path = cardPath(encodedThreadId, encodedItemId);
    expect(path).toBe("/nabla/card/thread%3Adelegated%253Atask%3A1/item%3Atool%253Acard%3A9");

    const router = await openCardPage(path);
    await using _app = await render(<AppRoot router={router} />, { router: false });

    await expect.element(page.getByText("CAD Designer")).toBeVisible();
    await userEvent.click(page.getByRole("button", { name: /^Cancel/ }));
    await vi.waitFor(() => {
      const sent = dispatchedCommands().find((command) => command.type === "message.dispatch");
      expect(sent?.threadId).toBe(encodedThreadId);
      if (sent?.type === "message.dispatch") {
        expect(sent.messageId.startsWith(replyPrefix(encodedItemId))).toBe(true);
      }
    });
  });
});
