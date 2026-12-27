import type { ChildThreadApproval } from "@nabla-engine/client-runtime/state/thread-requests";
import {
  EnvironmentId,
  ProviderInstanceId,
  RuntimeRequestId,
  ThreadId,
} from "@nabla-engine/contracts";
import * as Cause from "effect/Cause";
import { AsyncResult, Atom } from "effect/reactivity";
import { expect, it, vi } from "vite-plus/test";

import { render } from "../../../test/render";
import { setNablaEmbedded } from "../../nabla/nablaEmbedded";
import { AppAtomRegistryProvider } from "../../rpc/atomRegistry";

const state = vi.hoisted(() => ({
  respond: vi.fn(),
  approvalsAtom: null as unknown,
  providers: new Map<string, ReadonlyArray<{ instanceId: string; displayName: string }>>(),
}));

vi.mock("../../state/environments", () => ({ useEnvironmentProviders: () => state.providers }));
vi.mock("../../state/session", () => ({ useEnvironmentScope: () => true }));
vi.mock("../../state/use-atom-command", () => ({ useAtomCommand: () => state.respond }));
vi.mock("../../state/threads", () => ({
  childThreadApprovalsAtom: () => state.approvalsAtom,
  threadEnvironment: { respondToApproval: {} },
}));

import { ChildThreadApprovals } from "./ChildThreadApprovals";

function setup() {
  state.respond.mockReset();
  state.respond
    .mockResolvedValueOnce(AsyncResult.failure(Cause.fail(new Error("Child environment offline"))))
    .mockResolvedValueOnce(AsyncResult.success(undefined));
  const thread = {
    environmentId: EnvironmentId.make("child-env"),
    threadId: ThreadId.make("child"),
  };
  state.approvalsAtom = Atom.make<ReadonlyArray<ChildThreadApproval>>([
    {
      thread,
      title: "Compile task",
      approval: {
        requestId: RuntimeRequestId.make("approval"),
        requestKind: "command",
        detail: "Run compiler",
        createdAt: "2026-11-01T00:00:00.000Z",
        responseCapability: "live",
      },
    },
  ]);
  return thread;
}

it("shows a failed decision and clears the error when the user retries", async () => {
  const thread = setup();
  await using screen = await render(<ChildThreadApprovals threadRef={thread} />);
  await screen.getByRole("button", { name: "Approve", exact: true }).click();
  await expect.element(screen.getByRole("alert")).toHaveTextContent("Child environment offline");
  await screen.getByRole("button", { name: "Approve", exact: true }).click();
  await expect.element(screen.getByRole("alert")).not.toBeInTheDocument();
});

it("inside Nabla, uses the shared card and a short line when a decision fails", async () => {
  const thread = setup();
  using stack = new DisposableStack();
  stack.defer(() => setNablaEmbedded(false));
  setNablaEmbedded(true);
  await using screen = await render(
    <AppAtomRegistryProvider>
      <ChildThreadApprovals threadRef={thread} />
    </AppAtomRegistryProvider>,
  );
  await expect.element(screen.getByText("Run this?")).toBeVisible();
  await expect.element(screen.getByText("Compile task")).toBeVisible();
  await screen.getByRole("button", { name: "Allow once", exact: true }).click();
  await expect
    .element(screen.getByRole("alert"))
    .toHaveTextContent("Couldn't send your answer. Try again.");
  expect(screen.container.textContent).not.toContain("Child environment offline");
});

it("labels delegated Nabla team member approvals with the member name and responds to the child thread", async () => {
  const thread = setup();
  state.providers = new Map([
    [
      thread.environmentId,
      [{ instanceId: ProviderInstanceId.make("nabla-coder"), displayName: "Coder" }],
    ],
  ]);
  state.approvalsAtom = Atom.make<ReadonlyArray<ChildThreadApproval>>([
    {
      thread,
      title: "Run tests",
      providerInstanceId: ProviderInstanceId.make("nabla-coder"),
      approval: {
        requestId: RuntimeRequestId.make("approval-member"),
        requestKind: "command",
        detail: "npm test",
        createdAt: "2026-11-01T00:00:00.000Z",
        responseCapability: "live",
      },
    },
  ]);
  state.respond.mockReset();
  state.respond.mockResolvedValueOnce(AsyncResult.success(undefined));
  using stack = new DisposableStack();
  stack.defer(() => setNablaEmbedded(false));
  setNablaEmbedded(true);
  await using screen = await render(
    <AppAtomRegistryProvider>
      <ChildThreadApprovals threadRef={thread} />
    </AppAtomRegistryProvider>,
  );
  await expect.element(screen.getByText("Coder (Run tests)")).toBeVisible();
  await screen.getByRole("button", { name: "Allow once", exact: true }).click();
  expect(state.respond).toHaveBeenCalledWith({
    environmentId: thread.environmentId,
    input: {
      threadId: thread.threadId,
      requestId: RuntimeRequestId.make("approval-member"),
      decision: "accept",
    },
  });
});
