import type { EnvironmentThreadShell } from "@nabla-engine/client-runtime/state/models";
import { EnvironmentId, type ScopedThreadRef, ThreadId } from "@nabla-engine/contracts";
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from "@tanstack/react-router";
import { Atom, AtomRegistry } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

import { act, render } from "../../../test/render";
import { DraftId, useComposerDraftStore } from "../../composerDraftStore";
import { makeThreadFixture, type ThreadFixtureOverrides } from "../../test-fixtures";
import { hasUnsentMessage, shownChatSource } from "./shownChat";

const HERE = EnvironmentId.make("here");

const thread = (id: string, overrides: ThreadFixtureOverrides = {}) =>
  makeThreadFixture({ id: ThreadId.make(id), environmentId: HERE, title: id, ...overrides });

const working = {
  runtime: {
    status: "running",
    activeRunId: null,
    providerInstanceId: "codex",
    providerName: "codex",
    lastError: null,
    updatedAt: "2026-01-02T00:00:00.000Z",
  },
} as ThreadFixtureOverrides;

async function chatAt(path: string) {
  const root = createRootRoute();
  const router = createRouter({
    routeTree: root.addChildren([
      createRoute({ getParentRoute: () => root, path: "/draft/$draftId" }),
      createRoute({ getParentRoute: () => root, path: "/$environmentId/$threadId" }),
    ]),
    history: createMemoryHistory({ initialEntries: [path] }),
  });
  // The router tells that a page is shown only once React has drawn it.
  const screen = await render(<RouterProvider router={router} />, { router: false });
  const registry = AtomRegistry.make();
  const shells = Atom.family((_threadId: string) =>
    Atom.make<EnvironmentThreadShell | null>(null).pipe(Atom.keepAlive),
  );
  const shown = shownChatSource(router, registry, (ref: ScopedThreadRef) => shells(ref.threadId));
  return {
    router,
    shown,
    [Symbol.asyncDispose]: () => screen[Symbol.asyncDispose](),
    put: (shell: EnvironmentThreadShell) => registry.set(shells(shell.id), shell),
  };
}

it("tells the conversation on screen, its title and whether its agent is at work", async () => {
  await using chat = await chatAt("/here/first");
  chat.put(thread("first"));
  chat.put(thread("second", working));
  const heard = vi.fn(() => chat.shown.current());
  const stop = chat.shown.subscribe(heard);

  const first = chat.shown.current();
  expect(first).toEqual({ threadId: "first", title: "first", running: false });
  expect(chat.shown.current()).toBe(first);

  chat.put(thread("first", { title: "Orders", ...working }));
  expect(heard).toHaveLastReturnedWith({ threadId: "first", title: "Orders", running: true });

  await act(() =>
    chat.router.navigate({
      to: "/$environmentId/$threadId",
      params: { environmentId: "here", threadId: "second" },
    }),
  );
  expect(heard).toHaveLastReturnedWith({ threadId: "second", title: "second", running: true });

  heard.mockClear();
  chat.put(thread("first", { title: "Not on screen" }));
  expect(heard).not.toHaveBeenCalled();
  stop();
  chat.put(thread("second", { title: "Not heard" }));
  expect(heard).not.toHaveBeenCalled();
});

it("tells nothing for a conversation nobody has sent", async () => {
  await using chat = await chatAt("/draft/draft-1");
  expect(chat.shown.current()).toBeNull();
});

it("tells whether the message on screen holds something unsent", async () => {
  await using sent = await chatAt("/here/unsent-1");
  await using fresh = await chatAt("/draft/unsent-draft");
  expect([hasUnsentMessage(sent.router), hasUnsentMessage(fresh.router)]).toEqual([false, false]);

  const { setPrompt } = useComposerDraftStore.getState();
  setPrompt({ environmentId: HERE, threadId: ThreadId.make("unsent-1") }, "And tomorrow?");
  expect([hasUnsentMessage(sent.router), hasUnsentMessage(fresh.router)]).toEqual([true, false]);
  setPrompt(DraftId.make("unsent-draft"), "Hello");
  expect(hasUnsentMessage(fresh.router)).toBe(true);
  setPrompt({ environmentId: HERE, threadId: ThreadId.make("unsent-1") }, "  ");
  expect(hasUnsentMessage(sent.router)).toBe(false);
});
