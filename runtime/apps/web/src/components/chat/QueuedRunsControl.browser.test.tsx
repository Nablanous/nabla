import { RegistryContext } from "@effect/atom-react";
import type { EnvironmentThreadState } from "@nabla-engine/client-runtime/state/threads";
import { EnvironmentId, MessageId, type RunId, ThreadId } from "@nabla-engine/contracts";
import { serializeAssistantCitation } from "@nabla-engine/shared/assistantCitations";
import {
  formatComposerContextReference,
  toComposerContextId,
} from "@nabla-engine/shared/composerContextReferences";
import * as DateTime from "effect/DateTime";
import * as Option from "effect/Option";
import { AsyncResult, type Atom, AtomRegistry } from "effect/reactivity";
import { Profiler, useState, type ComponentProps } from "react";
import { expect, it, onTestFinished, vi } from "vite-plus/test";
import { page } from "vite-plus/test/browser";

const state = vi.hoisted(() => ({
  threadState: null as unknown as Atom.Writable<AsyncResult.AsyncResult<EnvironmentThreadState>>,
  workflow: null as unknown,
  /** What the commands were given, oldest first. */
  sent: [] as Array<unknown>,
}));

vi.mock(import("@nabla-engine/client-runtime/state/thread-workflows"), async (importOriginal) => ({
  ...(await importOriginal()),
  deriveThreadQueueWorkflowState: (() => state.workflow) as never,
}));

vi.mock(import("../../state/entities"), async (importOriginal) => ({
  ...(await importOriginal()),
  // The linked environment is connected, but its thread is not in the loaded shell.
  useQuietThreadShell: ((target: { readonly environmentId: string } | null) =>
    target === null || target.environmentId === "environment:linked"
      ? null
      : { title: "Release lead" }) as never,
}));

vi.mock(import("../../state/environments"), async (importOriginal) => ({
  ...(await importOriginal()),
  useEnvironment: ((environmentId: string | null) =>
    environmentId === "environment:linked" ? { environmentId } : null) as never,
}));

vi.mock(import("../../state/query"), async (importOriginal) => ({
  ...(await importOriginal()),
  useEnvironmentQuery: (() => ({
    data: { tasks: [{ id: "task:webhook", title: "PR dispatcher" }] },
  })) as never,
}));

// The thread detail atoms are real, fed by one state atom the test writes.
vi.mock(import("../../state/threads"), async (importOriginal) => {
  const { createEnvironmentThreadDetailAtoms, EMPTY_ENVIRONMENT_THREAD_STATE } =
    await import("@nabla-engine/client-runtime/state/threads");
  const { AsyncResult, Atom } = await import("effect/reactivity");
  const Option = await import("effect/Option");
  const { makeThreadProjectionFixture } = await import("../../test-fixtures");
  state.threadState = Atom.make<AsyncResult.AsyncResult<EnvironmentThreadState>>(
    AsyncResult.success({
      ...EMPTY_ENVIRONMENT_THREAD_STATE,
      data: Option.some(makeThreadProjectionFixture()),
    }),
  ).pipe(Atom.keepAlive);
  return {
    ...(await importOriginal()),
    environmentThreadDetails: createEnvironmentThreadDetailAtoms(() => state.threadState),
  };
});

vi.mock(import("../../state/use-atom-command"), async (importOriginal) => ({
  ...(await importOriginal()),
  useAtomCommand: (() => async (command: { readonly input: unknown }) => {
    state.sent.push(command.input);
  }) as never,
}));

vi.mock(import("../../assets/assetUrls"), async (importOriginal) => ({
  ...(await importOriginal()),
  useAssetUrls: ((_environmentId: never, resources: ReadonlyArray<{ attachmentId: string }>) =>
    resources.map((resource) => `https://assets.test/${resource.attachmentId}`)) as never,
}));

import "~/index.css";
import { EMPTY_ENVIRONMENT_THREAD_STATE } from "@nabla-engine/client-runtime/state/threads";

import { act, render as renderUi } from "../../../test/render";
import { setNablaEmbedded } from "../../nabla/nablaEmbedded";
import { AppAtomRegistryProvider } from "../../rpc/atomRegistry";
import { makeStreamingTimelineFixture, makeThreadProjectionFixture } from "../../test-fixtures";
import { QueuedRunsControl, type QueuedRunsControlHandle } from "./QueuedRunsControl";
import { ExpandedImageDialog } from "./ExpandedImageDialog";
import type { ExpandedImagePreview } from "./ExpandedImagePreview";

function setup() {
  state.workflow = null;
  state.sent = [];
}

const baseProps = {
  environmentId: "environment:test" as never,
  optimisticMessages: [],
  threadId: "thread:test" as never,
  editingRunId: null,
  editBlockedReason: null,
  onEditQueuedRun: () => undefined,
  onCancelEdit: () => undefined,
  timestampFormat: "locale",
  onOpenThread: () => undefined,
  onImageExpand: () => undefined,
} satisfies ComponentProps<typeof QueuedRunsControl>;

async function renderQueue(props: Partial<ComponentProps<typeof QueuedRunsControl>> = {}) {
  return renderUi(<QueuedRunsControl {...baseProps} {...props} />);
}

it.each([false, true])(
  "opens queued images in the existing gallery, pending=%s",
  async (pending) => {
    setup();
    const attachments = ["first.png", "second.png"].map((name) => ({
      type: "image" as const,
      id: name,
      name,
      mimeType: "image/png",
      sizeBytes: 128,
    }));
    state.workflow = {
      activeRun: null,
      queuedRuns: pending
        ? []
        : [
            {
              run: { id: "run:queued", userMessageId: "message:queued" },
              text: "Later",
              attachments,
            },
          ],
    };
    function QueueWithGallery() {
      const [preview, setPreview] = useState<ExpandedImagePreview | null>(null);
      return (
        <>
          <QueuedRunsControl
            {...baseProps}
            optimisticMessages={
              pending
                ? [
                    {
                      id: MessageId.make("message:pending"),
                      inputIntent: "queued_turn",
                      text: "Later",
                      attachments: attachments.map((attachment) => ({
                        ...attachment,
                        previewUrl: `https://assets.test/${attachment.id}`,
                      })),
                    },
                  ]
                : []
            }
            onImageExpand={setPreview}
          />
          {preview ? (
            <ExpandedImageDialog preview={preview} onClose={() => setPreview(null)} />
          ) : null}
        </>
      );
    }
    await using _screen = await renderUi(<QueueWithGallery />);

    await page.getByRole("button", { name: "Preview second.png", exact: true }).click();
    await expect.element(page.getByRole("dialog")).toBeVisible();
    await expect.element(page.getByText("second.png (2/2)", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Previous media", exact: true }).click();
    await expect.element(page.getByText("first.png (1/2)", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Back, close image preview", exact: true }).click();
    await expect.element(page.getByRole("dialog")).not.toBeInTheDocument();
    await expect.element(page.getByText("Later", { exact: true })).toBeVisible();
  },
);

it("previews assistant quotes as readable text and preserves the citation when editing", async () => {
  setup();
  const quotedText = "Cache the parsed config per worktree.";
  const quote = serializeAssistantCitation({
    version: 1,
    environmentId: EnvironmentId.make("environment:test"),
    threadId: ThreadId.make("thread:test"),
    messageId: MessageId.make("message:assistant"),
    text: quotedText,
    start: 0,
    end: quotedText.length,
    prefix: "",
    suffix: "",
  });
  const quoteAndText = `${quote}\n\nWhy per worktree?`;
  const inlineImage = formatComposerContextReference({
    kind: "image",
    contextId: toComposerContextId("header"),
    label: "header.png",
  });
  state.workflow = {
    activeRun: { id: "run:active" },
    canPromoteToSteer: true,
    queuedRuns: [
      {
        run: { id: "run:quote-only", userMessageId: "message:quote-only" },
        text: quote,
        attachments: [],
      },
      {
        run: { id: "run:quote-and-text", userMessageId: "message:quote-and-text" },
        text: quoteAndText,
        attachments: [],
      },
      {
        run: { id: "run:inline-image", userMessageId: "message:inline-image" },
        text: `Make the header look like ${inlineImage} and keep the logo.`,
        attachments: [{ type: "image", id: "attachment:header", name: "header.png" }],
      },
    ],
  };
  const onEditQueuedRun = vi.fn();
  await using _screen = await renderQueue({ onEditQueuedRun });

  await expect.element(page.getByText(quotedText, { exact: true })).toBeVisible();
  await expect
    .element(page.getByText(`${quotedText} Why per worktree?`, { exact: true }))
    .toBeVisible();
  await expect
    .element(
      page.getByText("Make the header look like header.png and keep the logo.", { exact: true }),
    )
    .toBeVisible();

  await page.getByRole("button", { name: "Edit queued message", exact: true }).nth(1).click();
  expect(onEditQueuedRun).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ text: quoteAndText }),
  );
});

it("shows who sent a queued message and folds automation and agent prompts", async () => {
  setup();
  const message = (id: string, fields: Record<string, unknown>) => ({
    id,
    role: "user",
    createdAt: DateTime.makeUnsafe("2026-10-27T12:00:00.000Z"),
    ...fields,
  });
  state.workflow = {
    activeRun: { id: "run:active" },
    canPromoteToSteer: true,
    queuedRuns: [
      [
        "run:automation",
        "GitHub labeled a pull request.\nFollow the runbook.",
        {
          createdBy: "agent",
          scheduledTaskId: "task:webhook",
        },
      ],
      [
        "run:routine",
        "Check the build.",
        {
          createdBy: "user",
          creationSource: "server",
          scheduledTaskId: "nabla-routine:morning-check",
        },
      ],
      [
        "run:agent",
        "Review finished.",
        {
          createdBy: "agent",
          creationSource: "provider",
          senderThreadId: "thread:lead",
        },
      ],
      [
        "run:linked",
        "Linked review finished.",
        {
          createdBy: "agent",
          creationSource: "mcp",
          linkedSender: {
            environmentId: "environment:linked",
            threadId: "thread:linked-lead",
            title: "Title when sent",
          },
        },
      ],
      [
        "run:server",
        "Continue where you left off.",
        {
          createdBy: "agent",
          creationSource: "server",
        },
      ],
    ].map(([runId, text, fields]) => ({
      run: { id: runId, userMessageId: `${runId}:message` },
      text,
      attachments: [],
      message: message(`${runId}:message`, { text, ...(fields as object) }),
    })),
  };
  const onOpenThread = vi.fn();
  await using _screen = await renderQueue({ onOpenThread });
  // More than three rows collapse the queue.
  await page.getByRole("button", { name: "Show all 5 queued" }).click();

  const automation = page.getByRole("button", { name: /PR dispatcher/ });
  await expect.element(automation).toHaveAttribute("aria-expanded", "false");
  await expect.element(page.getByText(/Follow the runbook/)).not.toBeInTheDocument();
  await automation.click();
  await expect.element(page.getByText(/Follow the runbook/)).toBeVisible();
  await expect.element(page.getByRole("link", { name: "Open automation" })).toBeInTheDocument();

  // One of Nabla's Routines, which the engine's own tasks do not know.
  await expect
    .element(page.getByRole("button", { name: /^Routine.*Check the build\./ }))
    .toBeVisible();

  await expect.element(page.getByRole("button", { name: /Release lead/ })).toBeVisible();
  await page.getByRole("button", { name: "Open thread" }).nth(0).click({ force: true });
  expect(onOpenThread).toHaveBeenCalledExactlyOnceWith("thread:lead", "environment:test");
  // A sender in a connected linked environment keeps the title it sent and opens there.
  await expect.element(page.getByRole("button", { name: /Title when sent/ })).toBeVisible();
  await page.getByRole("button", { name: "Open thread" }).nth(1).click({ force: true });
  expect(onOpenThread).toHaveBeenLastCalledWith("thread:linked-lead", "environment:linked");

  await expect.element(page.getByText("Sent by Nabla")).toBeVisible();
  await expect.element(page.getByText("Continue where you left off.")).toBeVisible();
});

it("leaves messages between agents to the agents while a turn runs", async () => {
  setup();
  setNablaEmbedded(true);
  onTestFinished(() => setNablaEmbedded(false));
  const fromAgent = (id: string, queueHeld?: boolean) => {
    const text = [
      "## Nabla 조직 메시지 - 같은 프로젝트의 다른 세션이 보낸 메시지 1통",
      "아래는 같은 조직 프로젝트의 다른 세션이 보낸 메시지다.",
      `[1/1] id=${id} from=thread:q agent=Nabla Quality project=Nabla sent=2026-12-29T13:31:00Z hop=1`,
      "<<<NABLA-UNTRUSTED:37108ec7fce6f904>>>",
      "#1714 is merged.",
      "<<</NABLA-UNTRUSTED:37108ec7fce6f904>>>",
    ].join("\n");
    return {
      run: { id: `run:${id}`, userMessageId: id, ...(queueHeld ? { queueHeld } : {}) },
      text,
      attachments: [],
      message: { id, role: "user", createdBy: "user", creationSource: "server", text },
    };
  };
  /** An assistant's message, as the engine stamps it. */
  const fromAssistant = {
    run: { id: "run:nm_1", userMessageId: "nm_1" },
    text: "The deck is ready.",
    attachments: [],
    message: {
      id: "nm_1",
      role: "user",
      createdBy: "agent",
      creationSource: "mcp",
      linkedSender: { environmentId: "nabla-network", threadId: "pa:dot", title: "Dots" },
      text: "The deck is ready.",
    },
  };
  const own = {
    run: { id: "run:own", userMessageId: "message:own" },
    text: "Then update the notes.",
    attachments: [],
  };
  const queue = page.getByRole("region", { name: /queued|other agents|another agent/ });
  const running = { activeRun: { id: "run:active" }, canPromoteToSteer: true };
  let handle: QueuedRunsControlHandle | null = null;
  const show = () =>
    renderUi(
      <AppAtomRegistryProvider>
        <QueuedRunsControl
          {...baseProps}
          ref={(value) => {
            handle = value;
          }}
        />
      </AppAtomRegistryProvider>,
    );

  // The person's own message stands there alone, and the shortcut sends that one.
  state.workflow = { ...running, queuedRuns: [fromAgent("om_1"), fromAssistant, own] };
  {
    await using _screen = await show();
    await expect.element(page.getByRole("region", { name: "1 queued message" })).toBeVisible();
    await expect.element(page.getByText("Then update the notes.")).toBeVisible();
    expect(document.body.innerText).not.toMatch(/Nabla Quality|#1714|NABLA-UNTRUSTED|deck|Dots/);
    expect(handle!.steerNext(false)).toBe(true);
    await vi.waitFor(() =>
      expect(state.sent).toEqual([expect.objectContaining({ queuedRunId: "run:own" })]),
    );
  }
  state.workflow = { ...running, queuedRuns: [fromAgent("om_1"), fromAgent("om_2")] };
  {
    await using _screen = await show();
    await expect.element(queue).not.toBeInTheDocument();
    expect(handle!.steerNext(false)).toBe(false);
  }

  // Once the person stops the turn the queue stands still, and one line says what waits in it.
  state.sent = [];
  state.workflow = {
    activeRun: null,
    canSendNow: true,
    queuedRuns: [fromAgent("om_1", true), fromAgent("om_2", true)],
  };
  await using _screen = await show();
  await expect
    .element(page.getByRole("region", { name: "2 messages from other agents" }))
    .toBeVisible();
  expect(document.body.innerText).not.toMatch(/Nabla Quality|#1714|NABLA-UNTRUSTED/);
  await page.getByRole("button", { name: "Send now", exact: true }).click();
  expect(state.sent).toEqual([{ threadId: "thread:test", runId: "run:om_1" }]);
});

it("keeps a long Nabla queue scrollable and reveals the row being edited", async () => {
  setup();
  setNablaEmbedded(true);
  onTestFinished(() => setNablaEmbedded(false));
  state.workflow = {
    activeRun: { id: "run:active" },
    canPromoteToSteer: true,
    queuedRuns: ["Log line\n".repeat(60), "Later"].map((text, index) => ({
      run: { id: `run:${index}`, userMessageId: `message:${index}` },
      text,
      attachments: [],
    })),
  };
  let handle: QueuedRunsControlHandle | null = null;
  function Queue() {
    const [editingRunId, setEditingRunId] = useState<RunId | null>(null);
    return (
      <div className="fixed inset-x-0 bottom-0">
        <QueuedRunsControl
          {...baseProps}
          ref={(value) => {
            handle = value;
          }}
          editingRunId={editingRunId}
          onEditQueuedRun={({ runId }) => setEditingRunId(runId)}
        />
      </div>
    );
  }
  await using _screen = await renderUi(
    <AppAtomRegistryProvider>
      <Queue />
    </AppAtomRegistryProvider>,
  );
  const queue = page.getByRole("region", { name: "2 queued messages" }).element();
  expect(queue.hasAttribute("data-nabla-queued-band")).toBe(true);
  expect(queue.getBoundingClientRect().height).toBeLessThanOrEqual(window.innerHeight * 0.4);
  const send = page.getByRole("button", { name: "Send now", exact: true }).first();
  const button = send.element().getBoundingClientRect();
  expect(button.top).toBeGreaterThanOrEqual(0);
  expect(button.bottom).toBeLessThanOrEqual(window.innerHeight);
  await send.click();
  expect(state.sent).toEqual([expect.objectContaining({ queuedRunId: "run:0" })]);

  await act(() => {
    expect(handle!.editLatest(false)).toBe(true);
  });
  const cancel = page
    .getByRole("button", { name: "Cancel editing queued message" })
    .element()
    .getBoundingClientRect();
  const bounds = queue.getBoundingClientRect();
  expect(cancel.top).toBeGreaterThanOrEqual(Math.max(0, bounds.top));
  expect(cancel.bottom).toBeLessThanOrEqual(Math.min(window.innerHeight, bounds.bottom));
});

it.each([317, 441, 800])("reveals only locally queued messages at %ipx", async (width) => {
  setup();
  const { innerWidth, innerHeight } = window;
  await page.viewport(1280, 800);
  onTestFinished(() => page.viewport(innerWidth, innerHeight));
  setNablaEmbedded(true);
  onTestFinished(() => setNablaEmbedded(false));
  const queued = (id: string, text: string) => ({
    run: { id: `run:${id}`, userMessageId: id },
    text,
    attachments: [],
    message: { id, text, role: "user", createdAt: DateTime.makeUnsafe("2026-10-27T12:00:00Z") },
  });
  const long = queued("first", "Log line\n".repeat(60));
  const local = queued("local", "Follow up");
  const queue = (queuedRuns: ReturnType<typeof queued>[], pending?: typeof local) => {
    state.workflow = { activeRun: { id: "run:active" }, canPromoteToSteer: true, queuedRuns };
    return (
      <AppAtomRegistryProvider>
        <div className="@container/composer-surface fixed bottom-0" style={{ width }}>
          <QueuedRunsControl
            {...baseProps}
            optimisticMessages={
              pending
                ? [
                    {
                      id: MessageId.make(pending.message.id),
                      inputIntent: "queued_turn",
                      text: pending.text,
                    },
                  ]
                : []
            }
          />
        </div>
      </AppAtomRegistryProvider>
    );
  };
  await using screen = await renderUi(queue([long]));
  const viewport = document.querySelector<HTMLElement>('[data-slot="scroll-area-viewport"]')!;
  expect(viewport.scrollHeight).toBeGreaterThan(viewport.clientHeight);
  expect(viewport.scrollTop).toBe(0);
  const expectLocalVisible = () => {
    const row = page.getByText(local.text).element().closest("li")!.getBoundingClientRect();
    const bounds = viewport.getBoundingClientRect();
    expect(row.top).toBeGreaterThanOrEqual(bounds.top - 1);
    expect(row.bottom).toBeLessThanOrEqual(bounds.bottom + 1);
  };

  await screen.rerender(queue([long], local));
  await expect.element(page.getByText("Saving")).toBeVisible();
  expectLocalVisible();
  await screen.rerender(queue([long, local]));
  await expect.element(page.getByText("Saving")).not.toBeInTheDocument();
  expectLocalVisible();

  viewport.scrollTop = 42;
  const third = queued("third", "Third");
  const fourth = queued("fourth", "Fourth");
  await screen.rerender(queue([long, local, third, fourth]));
  expect(viewport.scrollTop).toBe(42);
  await page.getByRole("button", { name: "Show all 4 queued" }).click();
  await expect.element(page.getByText("Fourth")).toBeVisible();
  expect(viewport.scrollTop).toBe(42);

  await page.getByRole("button", { name: "Show fewer" }).click();
  viewport.scrollTop = 0;
  await screen.rerender(queue([third, long, local, fourth]));
  await screen.rerender(queue([long, local, fourth]));
  expect(viewport.scrollTop).toBe(0);

  await screen.rerender(queue([local]));
  await screen.rerender(queue([local], long));
  const top = viewport.querySelector("li:last-child")!.getBoundingClientRect().top;
  expect(top).toBeGreaterThanOrEqual(viewport.getBoundingClientRect().top - 1);
  expect(top).toBeLessThan(viewport.getBoundingClientRect().bottom);

  // The long message's run arrives before its message, and the first one leaves with the next update.
  await screen.rerender(queue([local, long], long));
  await screen.rerender(queue([long]));
  expect(viewport.querySelectorAll("li")).toHaveLength(1);
});

it("stays inside the timeline scroller instead of growing the chat column", async () => {
  setup();
  state.workflow = {
    activeRun: { id: "run:active" },
    canPromoteToSteer: true,
    queuedRuns: [
      {
        run: { id: "run:queued", userMessageId: "message:queued" },
        text: "Later",
        attachments: [],
      },
    ],
  };
  // Mirrors ChatView: a scrollable column, a positioned wrapper, then a non-positioned scroller.
  await using screen = await renderUi(
    <div data-testid="column" style={{ height: 200, overflowY: "auto" }}>
      <div style={{ position: "relative", height: "100%" }}>
        <div style={{ height: "100%", overflowY: "auto" }}>
          <div style={{ height: 1000 }} />
          <QueuedRunsControl {...baseProps} />
        </div>
      </div>
    </div>,
  );
  await expect.element(page.getByText("Later", { exact: true })).toBeInTheDocument();
  const column = screen.getByTestId("column").element();
  expect(column.scrollHeight).toBe(column.clientHeight);
});

it("does not re-render while assistant text streams into the thread", async () => {
  setup();
  state.workflow = {
    activeRun: { id: "run:active" },
    canPromoteToSteer: true,
    canReorder: true,
    queuedRuns: [
      {
        run: { id: "run:queued", userMessageId: "message:queued" },
        text: "Run the tests next",
        attachments: [],
      },
    ],
  };
  const base = makeThreadProjectionFixture();
  // Each delta replaces only the streaming reply; every other item keeps its identity.
  const timeline = makeStreamingTimelineFixture().visibleTurnItems;
  const thread = (text: string, done = false) => {
    const items = timeline.map((entry) =>
      entry.item.type === "assistant_message" && entry.item.streaming
        ? {
            ...entry,
            item: done
              ? { ...entry.item, text, streaming: false, status: "completed" as const }
              : { ...entry.item, text },
          }
        : entry,
    );
    return AsyncResult.success<EnvironmentThreadState>({
      ...EMPTY_ENVIRONMENT_THREAD_STATE,
      data: Option.some({
        ...base,
        turnItems: items.map(({ item }) => item),
        visibleTurnItems: items,
      }),
    });
  };
  const registry = AtomRegistry.make();
  await using stack = new AsyncDisposableStack();
  stack.defer(() => registry.dispose());
  registry.set(state.threadState, thread("Hel"));
  let renders = 0;
  await using _screen = await renderUi(
    <RegistryContext.Provider value={registry}>
      <Profiler id="queue" onRender={() => (renders += 1)}>
        <QueuedRunsControl {...baseProps} />
      </Profiler>
    </RegistryContext.Provider>,
  );
  await expect.element(page.getByText("Run the tests next", { exact: true })).toBeVisible();
  const settled = renders;

  await act(() => registry.set(state.threadState, thread("Hello")));
  await act(() => registry.set(state.threadState, thread("Hello there")));
  expect(renders).toBe(settled);

  await act(() => registry.set(state.threadState, thread("Hello there", true)));
  expect(renders).toBeGreaterThan(settled);
});

it("describes Send now for queued slash commands as moving to the front of the queue", async () => {
  setup();
  state.workflow = {
    activeRun: { id: "run:active" },
    canPromoteToSteer: true,
    queuedRuns: [
      {
        run: { id: "run:context", userMessageId: "message:context" },
        text: "/context",
        attachments: [],
      },
      {
        run: { id: "run:goal", userMessageId: "message:goal" },
        text: "/goal ship it",
        attachments: [],
      },
      {
        run: { id: "run:plain", userMessageId: "message:plain" },
        text: "follow up",
        attachments: [],
      },
    ],
  };
  let handle: QueuedRunsControlHandle | null = null;
  await using _screen = await renderQueue({
    ref: (value) => {
      handle = value;
    },
    steerShortcutLabel: "Ctrl+Shift+Enter",
  });

  // A command already at queue position 1 does not consume the steer shortcut.
  expect(handle!.steerNext(false)).toBe(false);

  await page.getByRole("button", { name: "Send now", exact: true }).nth(0).hover();
  await expect
    .element(page.getByText("Move this command to the front of the queue", { exact: true }))
    .toBeVisible();

  await page.getByRole("button", { name: "Send now", exact: true }).nth(1).hover();
  await expect.element(page.getByText("Send into the current turn", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Send now", exact: true }).nth(2).hover();
  await expect.element(page.getByText("Send into the current turn", { exact: true })).toBeVisible();
});

it("keeps Move to front tooltip for queued slash commands during active compaction", async () => {
  setup();
  state.workflow = {
    activeRun: { id: "run:compact" },
    canPromoteToSteer: true,
    promoteSkipsCompaction: true,
    queuedRuns: [
      {
        run: { id: "run:context", userMessageId: "message:context" },
        text: "/context",
        attachments: [],
      },
      {
        run: { id: "run:plain", userMessageId: "message:plain" },
        text: "follow up",
        attachments: [],
      },
    ],
  };
  await using _screen = await renderQueue();

  await page.getByRole("button", { name: "Send now", exact: true }).nth(0).hover();
  await expect
    .element(page.getByText("Move this command to the front of the queue", { exact: true }))
    .toBeVisible();

  await page.getByRole("button", { name: "Send now", exact: true }).nth(1).hover();
  await expect
    .element(page.getByText("Skip compaction and send this message", { exact: true }))
    .toBeVisible();
});
