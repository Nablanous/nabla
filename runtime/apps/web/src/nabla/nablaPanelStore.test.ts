import { scopeThreadRef } from "@nabla-engine/client-runtime/environment";
import { ThreadId, type EnvironmentId } from "@nabla-engine/contracts";
import { beforeEach, expect, it, vi } from "vite-plus/test";

import { useClosedViewStore } from "../closedViewStore";
import { reopenClosedView } from "../reopenClosedView";
import { selectThreadRightPanelState, useRightPanelStore } from "../rightPanelStore";

const chat = scopeThreadRef("env-1" as EnvironmentId, ThreadId.make("lead"));
const agent = ThreadId.make("agent-1");

beforeEach(() => {
  useClosedViewStore.setState({ entries: [] });
  useRightPanelStore.setState(useRightPanelStore.getInitialState());
});

const panel = () => selectThreadRightPanelState(useRightPanelStore.getState().byThreadKey, chat);
const views = () =>
  panel().surfaces.map((surface) => (surface.kind === "nabla" ? surface.view : surface.kind));

it("points the open tab of a thread's agents at the one that was picked", () => {
  const { open, openNabla } = useRightPanelStore.getState();
  openNabla(chat, { kind: "agents", threadId: null });
  open(chat, "diff");
  openNabla(chat, { kind: "agents", threadId: agent });
  expect(views()).toEqual([{ kind: "agents", threadId: agent }, "diff"]);
  expect(panel()).toMatchObject({ isOpen: true, activeSurfaceId: "nabla:agents" });
  openNabla(chat, { kind: "run", runId: "run-1", title: "Bug fix", step: null });
  expect(panel().surfaces).toHaveLength(3);
});

it("has the tab again after a reload and after it was closed", async () => {
  const view = { kind: "agents", threadId: agent } as const;
  useRightPanelStore.getState().openNabla(chat, view);
  const { storage, name } = useRightPanelStore.persist.getOptions();
  const saved = await storage!.getItem(name!);
  useRightPanelStore.setState(useRightPanelStore.getInitialState());
  await storage!.setItem(name!, saved!);
  await useRightPanelStore.persist.rehydrate();
  expect(views()).toEqual([view]);

  useRightPanelStore.getState().closeSurface(chat, "nabla:agents");
  expect(views()).toEqual([]);
  await useClosedViewStore.persist.rehydrate();
  const [closed] = useClosedViewStore.getState().entries;
  await reopenClosedView(closed!, { openPreview: vi.fn(), workspaceAvailable: true });
  expect(views()).toEqual([view]);
});
