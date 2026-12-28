import { expect, it, vi } from "vite-plus/test";
import {
  MessageId,
  ThreadId,
  TurnItemId,
  NABLA_STUDIO_SAVE_TOOLS,
  type NablaCapabilityDecision,
} from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import { nablaCapabilityActions } from "./nablaCapabilityActions.ts";

it("connects selected apps only once and waits for a separate launch click", async () => {
  const suggestion = {
    version: 1,
    type: "capability_suggestion",
    id: "draft",
    question: "Connect?",
    reason: "List issues",
    agent: {
      id: "reviewer",
      name: "Reviewer",
      description: "Reviews issues",
      instructions: "Read issues.",
    },
    items: [
      {
        kind: "app",
        mode: "attach",
        id: "issues",
        title: "Issues",
        description: "Read issues",
        icon: "inbox",
        status: "pending",
      },
    ],
  } as const;
  const input: NablaCapabilityDecision = {
    action: "accept",
    threadId: "t",
    messageId: "m",
    suggestion,
    baseAgent: "base",
    selected_ids: ["issues"],
  };
  let state = "idle";
  const openAgent = vi.fn();
  const connect = vi.fn(async () => {
    state = "connected";
  });
  const post = vi.fn(async () => ({
    id: "draft",
    version: 1,
    status: "applied",
    agentId: "reviewer",
    items: [{ id: "issues", status: "accepted" }],
    launch: { action: "openAgent", agentId: "reviewer", instanceId: "nabla-reviewer" },
    connections: [{ id: "issues", agentId: "reviewer", action: "connect" }],
  }));
  const actions = nablaCapabilityActions({
    post,
    canWrite: () => true,
    exposed: () => new Set(),
    openAgent,
    apps: {
      connect,
      catalog: { current: () => [{ id: "issues", agents: { reviewer: { state } } }] },
    },
  });
  const [result] = await Promise.all([actions.decide(input), actions.decide(input)]);
  expect(post).toHaveBeenCalledTimes(1);
  await actions.decide(input);
  expect(connect).toHaveBeenCalledExactlyOnceWith([{ appId: "issues", agentId: "reviewer" }]);
  expect(result.items[0]?.status).toBe("applied");
  expect(openAgent).not.toHaveBeenCalled();
  expect(actions.tryNow({ ...result })).toBe(false);
  expect(actions.proposal(input).current().requires?.apps).toEqual(["issues"]);
  expect(actions.tryNow(result)).toBe(true);
  expect(openAgent).toHaveBeenCalledWith("reviewer");
});

function decision(
  kind: "skill" | "tool" | "app" | "plugin" | "oss_program",
  provider?: "app" | "mcp" | "manual",
): NablaCapabilityDecision {
  return {
    threadId: "chat",
    messageId: "message",
    target_agent_id: "editor",
    selected_ids: ["docs"],
    action: "accept",
    suggestion: {
      version: 1,
      type: "capability_suggestion",
      id: "plan",
      question: "Add?",
      reason: "Review",
      items: [
        {
          kind,
          mode: "attach",
          id: "docs",
          title: "Docs",
          description: "Read documents",
          icon: "book",
          status: "pending",
          ...(provider ? { provider } : {}),
        },
      ],
    },
  };
}

function setup() {
  let writable = true;
  let exposed: ReadonlySet<string> | undefined = new Set();
  let state = "idle";
  const listeners = new Set<() => void>();
  const change = (next: string) => {
    state = next;
    for (const notify of listeners) notify();
  };
  const connect = vi.fn(async () => {
    change("needs_sign_in");
  });
  const post = vi.fn(async (_path: string, d: NablaCapabilityDecision) => {
    const status = d.action === "dismiss" ? "dismissed" : "applied";
    return {
      id: d.suggestion.id,
      version: 1,
      status,
      items: [{ id: "docs", status }],
      agentId: "editor",
      attached_ids: ["docs"],
    };
  });
  const saveStudio = vi.fn(async (_name: string, input: { id: string }) => ({
    id: input.id,
    version: "a".repeat(64),
    published: false,
    target_agent_id: "editor",
  }));
  const actions = nablaCapabilityActions({
    threadId: "chat",
    canWrite: () => writable,
    exposed: () => exposed,
    post,
    saveStudio,
    openAgent: vi.fn(),
    apps: {
      connect,
      catalog: {
        current: () => [
          { id: "docs", agents: { other: { state: "connected" }, editor: { state } } },
        ],
        subscribe: (notify) => {
          listeners.add(notify);
          return () => listeners.delete(notify);
        },
      },
    },
  });
  return {
    actions,
    post,
    connect,
    change,
    saveStudio,
    listeners,
    lock: () => {
      writable = false;
    },
    tools: (names?: string[]) => {
      exposed = names ? new Set(names) : undefined;
    },
  };
}

it("shows only final local proposals and consults live exposure without invoking tools", () => {
  const h = setup();
  const draft = decision("skill").suggestion;
  const suggestion = {
    ...draft,
    items: draft.items.map((entry) => ({ ...entry, target_agent_id: "editor" })),
  };
  const item = {
    id: TurnItemId.make("item:plan"),
    threadId: ThreadId.make("chat"),
    messageId: MessageId.make("message"),
    nodeId: null,
    runId: null,
    providerThreadId: null,
    providerTurnId: null,
    nativeItemRef: null,
    parentItemId: null,
    ordinal: 1,
    title: null,
    startedAt: null,
    completedAt: null,
    updatedAt: DateTime.makeUnsafe(0),
    type: "assistant_message",
    status: "completed",
    streaming: false,
    text: ["```nabla-capability", JSON.stringify(suggestion), "```"].join("\n"),
  } as const;
  expect(h.actions.cardsFor(item)[0]).toEqual(h.actions.proposal(decision("skill")).current());
  expect(h.actions.cardsFor({ ...item, threadId: ThreadId.make("other") })).toEqual([]);
  expect(h.actions.cardsFor({ ...item, streaming: true })).toEqual([]);
  expect(h.actions.cardsFor({ ...item, phase: "commentary" })).toEqual([]);
  expect(h.actions.cardsFor({ ...item, phase: "partial_answer" })).toEqual([]);
  h.tools([NABLA_STUDIO_SAVE_TOOLS.skill]);
  expect(h.actions.cardsFor(item)[0]?.action).toBe("unsupported");
  expect(h.post).not.toHaveBeenCalled();
  expect(h.connect).not.toHaveBeenCalled();
  expect(h.saveStudio).not.toHaveBeenCalled();
});

it.each(["tool", "skill"] as const)(
  "uses the %s save tool with reviewed input and never falls back after failure",
  async (kind) => {
    const h = setup();
    const name = NABLA_STUDIO_SAVE_TOOLS[kind];
    h.tools([name]);
    const input = {
      id: "docs",
      name: "Docs",
      description: "Read documents",
      target_agent_id: "editor",
      ...(kind === "skill"
        ? { instructions: "Check each document." }
        : { operation: "template" as const, expression: "{{input}}" }),
    };
    const card = h.actions.studio(input);
    expect(card.current()).toMatchObject({ kind: kind + "_add", action: name });
    expect(JSON.stringify(card.current())).not.toContain("{{input}}");
    expect(h.actions.proposal(decision(kind)).current().action).toBe("unsupported");
    await expect(h.actions.decide(decision(kind))).rejects.toThrow();
    h.saveStudio.mockRejectedValueOnce(new Error("private provider detail"));
    const first = card.approve();
    expect(card.current().status).toBe("running");
    expect(card.approve()).toBe(first);
    expect((await first).status).toBe("failed");
    expect(card.current().error_message).not.toContain("private");
    expect(h.post).not.toHaveBeenCalled();
    expect((await card.approve()).status).toBe("succeeded");
    await card.approve();
    await card.decline();
    expect(h.saveStudio).toHaveBeenCalledTimes(2);
    expect(h.saveStudio).toHaveBeenCalledWith(name, input);
    expect(h.post).not.toHaveBeenCalled();
  },
);

it.each(["tool", "skill", "plugin", "oss_program"] as const)(
  "applies only the reviewed %s selection with one browser decision",
  async (kind) => {
    const h = setup();
    const d = decision(kind, kind === "plugin" || kind === "oss_program" ? "mcp" : undefined);
    const card = h.actions.proposal(d);
    expect(card.current().action).toBe("capability");
    await Promise.all([card.approve(), card.approve()]);
    expect(card.current()).toMatchObject({
      status: "succeeded",
      result: { agentId: "editor", id: "docs" },
    });
    expect(h.post).toHaveBeenCalledExactlyOnceWith("/api/engine/capability-suggestions", {
      ...d,
      item_id: "docs",
    });
    expect(h.saveStudio).not.toHaveBeenCalled();
  },
);

it("refuses changes in scope, unknown inventory and manual installs", async () => {
  const h = setup();
  const pending = h.actions.proposal(decision("tool"));
  h.tools([NABLA_STUDIO_SAVE_TOOLS.tool]);
  expect((await pending.approve()).status).toBe("failed");
  expect(h.actions.proposal(decision("skill")).current().action).toBe("capability");
  h.tools();
  expect(h.actions.proposal(decision("tool")).current().action).toBe("unsupported");
  const manual = h.actions.proposal(decision("plugin", "manual"));
  expect((await manual.approve()).action).toBe("unsupported");
  const plugin = h.actions.proposal(decision("plugin", "mcp"));
  h.lock();
  await plugin.approve();
  expect(h.post).not.toHaveBeenCalled();
  expect(h.connect).not.toHaveBeenCalled();
});

it("cannot switch a failed dismissal to an approval", async () => {
  const h = setup();
  const card = h.actions.proposal(decision("skill"));
  h.post.mockRejectedValueOnce(new Error("Offline"));
  expect((await card.decline()).status).toBe("failed");
  expect((await card.approve()).status).toBe("failed");
  expect((await card.decline()).status).toBe("declined");
  expect(h.post.mock.calls.map(([, request]) => request.action)).toEqual(["dismiss", "dismiss"]);
});

it("says why another computer of the person's wasn't reached, and nothing else it is told", async () => {
  const off = "That computer is off or not connected";
  const fixed = "Couldn't complete this action.";
  const shut = (cause: unknown) =>
    Object.assign(new Error("Couldn't apply it", { cause }), { unreached: true });
  for (const [failure, line] of [
    [shut(off), off],
    [shut("See https://example.invalid/log"), fixed],
    [shut("password: hunter"), fixed],
    [shut("x".repeat(161)), fixed],
    [shut({ detail: off }), fixed],
    // That computer heard it, and its own words may hold more than a card should show.
    [new Error("Couldn't apply it", { cause: off }), fixed],
    [{ cause: off, unreached: true }, fixed],
  ] as const) {
    const h = setup();
    const card = h.actions.proposal(decision("skill"));
    h.post.mockRejectedValueOnce(failure);
    expect(await card.approve()).toMatchObject({ status: "failed", error_message: line });
    // Nothing was decided there, so the same approval can be sent again.
    expect((await card.approve()).status).toBe("succeeded");
    expect(h.post.mock.calls[1]).toEqual(h.post.mock.calls[0]);
  }
});

it("persists one dismissal for an item and never applies it afterwards", async () => {
  const h = setup();
  const card = h.actions.proposal(decision("skill"));
  await Promise.all([card.decline(), card.decline()]);
  expect((await card.approve()).status).toBe("declined");
  expect(h.post).toHaveBeenCalledExactlyOnceWith(
    "/api/engine/capability-suggestions",
    expect.objectContaining({ action: "dismiss", item_id: "docs" }),
  );
});

it.each(["app", "plugin"] as const)(
  "uses the per-agent catalog and host login for %s, handles retry and unsubscribes",
  async (kind) => {
    const h = setup();
    const card = h.actions.proposal(decision(kind, "app"));
    expect(card.current()).toMatchObject({ status: "pending", action: "connect_app" });
    const updates: string[] = [];
    const stop = card.subscribe(() => updates.push(card.current().status));
    await card.approve();
    expect(card.current().status).toBe("running");
    h.change("failed");
    expect(card.current()).toMatchObject({ status: "failed", error_message: expect.any(String) });
    expect(h.listeners.size).toBe(0);
    await card.approve();
    h.change("connected");
    await card.approve();
    expect(h.connect).toHaveBeenCalledTimes(2);
    expect(h.connect).toHaveBeenCalledWith([{ appId: "docs", agentId: "editor" }]);
    expect(h.post).not.toHaveBeenCalled();
    expect(updates.at(-1)).toBe("succeeded");
    expect(h.listeners.size).toBe(0);
    stop();
  },
);

it("rejects unreviewed fields and unverified Studio receipts without leaking request material", async () => {
  const h = setup();
  h.tools([NABLA_STUDIO_SAVE_TOOLS.skill]);
  const input = {
    id: "docs",
    name: "Docs",
    description: "Read documents",
    target_agent_id: "editor",
    instructions: "Check each document.",
  };
  const extra = { ...input, credentials: "unexpected" };
  expect(() => h.actions.studio(extra)).toThrow("Invalid Studio input");
  expect(() => h.actions.studio({ ...input, instructions: "Authorization: omitted" })).toThrow(
    "Invalid Studio input",
  );
  h.saveStudio.mockResolvedValueOnce({
    id: "docs",
    version: "b".repeat(64),
    published: false,
    target_agent_id: "other",
  });
  const failed = await h.actions.studio(input).approve();
  expect(failed.status).toBe("failed");
  expect(failed.result).toBeUndefined();
  expect(h.post).not.toHaveBeenCalled();
});
