import type { EnvironmentId } from "@nabla-engine/contracts";
import { expect, it, vi } from "vite-plus/test";

import { render } from "../../test/render";

const engine = vi.hoisted(() => ({
  bootstrapped: true,
  offers: null as EnvironmentId | null,
  start: vi.fn<() => Promise<void>>(),
}));

vi.mock(import("../state/entities"), async (original) => ({
  ...(await original()),
  useAllEnvironmentShellsBootstrapped: () => engine.bootstrapped,
}));
vi.mock(import("../hooks/useScratchProject"), async (original) => ({
  ...(await original()),
  useScratchProject: () => ({
    scratchWorkspaceRootFor: () => null,
    scratchEnvironmentId: () => engine.offers,
    openScratchProject: async () => null,
    openScratchProjectHere: async () => null,
    startScratchThread: async () => {},
  }),
}));
vi.mock("./quickChat", () => ({ createQuickChatStarter: () => engine.start }));

import { QuickWindowLanding } from "./QuickWindowLanding";

const landing = <QuickWindowLanding otherwise={<p>First page</p>} />;

it("starts one conversation without a project and shows Chat's first page only when that fails", async () => {
  let settle!: () => void;
  engine.offers = "here" as EnvironmentId;
  engine.start.mockReset().mockReturnValue(
    new Promise<void>((resolve) => {
      settle = resolve;
    }),
  );
  await using screen = await render(landing);
  expect(engine.start).toHaveBeenCalledOnce();
  await expect.element(screen.getByText("First page")).not.toBeInTheDocument();
  settle();
  await expect.element(screen.getByText("First page")).toBeVisible();
  expect(engine.start).toHaveBeenCalledOnce();
});

it("waits for the engine before it takes Chat's first page", async () => {
  engine.bootstrapped = false;
  engine.offers = null;
  engine.start.mockReset();
  await using screen = await render(landing);
  await expect.element(screen.getByText("First page")).not.toBeInTheDocument();
  engine.bootstrapped = true;
  await screen.rerender(<QuickWindowLanding otherwise={<p>First page</p>} />);
  await expect.element(screen.getByText("First page")).toBeVisible();
  expect(engine.start).not.toHaveBeenCalled();
});
